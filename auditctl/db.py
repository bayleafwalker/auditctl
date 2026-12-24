from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

from .validation import canonical_json, observation_payload


class ImportValidationError(ValueError):
    """A typed, fail-closed rejection of an NDJSON import batch."""

    def __init__(
        self, code: str, message: str, *, damaged: bool = False, ledger_needed: bool = False
    ) -> None:
        self.code = code
        self.damaged = damaged
        self.ledger_needed = ledger_needed
        super().__init__(f"{code}: {message}")


def ledger_error(exc: sqlite3.Error, code: str) -> ImportValidationError:
    """Classify a SQLite failure, so that only a bad file is called damaged."""
    primary = (getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF
    if primary in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        code = "destination_busy"
    damaged = primary in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)
    return ImportValidationError(code, str(exc), damaged=damaged)


def _connect_read_only(db_path: Path) -> sqlite3.Connection:
    """Read committed state without creating sidecars or altering the ledger.

    ``immutable=1`` ignores a write-ahead log. A log is only left behind by a
    process that died or is still running, and then it holds committed rows that
    the main file lacks, so skipping it would report them as absent.
    """
    # SQLite follows a symlink and keeps the log beside the real file.
    db_path = Path(os.path.realpath(db_path))
    wal = db_path.with_name(db_path.name + "-wal")
    pending = wal.exists() and wal.stat().st_size > 0
    options = "mode=ro" if pending else "mode=ro&immutable=1"
    conn = sqlite3.connect(f"{db_path.as_uri()}?{options}", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _read_ledger(db_path: Path) -> sqlite3.Connection:
    """Open a ledger of any schema for reading, or name what the file is instead.

    An older schema is migrated in a copy in memory. The writer migrates the file.
    """
    conn = _connect_read_only(db_path)
    try:
        tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(audit_event)")}
        if not tables:
            raise ImportValidationError(
                "destination_unreadable", "the ledger file holds no tables", damaged=True
            )
        # The columns of schema 1. A ledger whose creation was cut off has no event table yet.
        if (columns or tables != {"schema_version"}) and not _FIRST_COLUMNS <= columns:
            raise ImportValidationError(
                "destination_not_a_ledger", "the file is a database but not an audit ledger"
            )
        if columns >= _CURRENT_COLUMNS and "producer_stream" in tables:
            return conn
        copy = sqlite3.connect(":memory:")
        copy.row_factory = sqlite3.Row
        conn.backup(copy)
        init_db(copy)
        conn.close()
        return copy
    except sqlite3.Error as exc:
        conn.close()
        raise ledger_error(exc, "destination_unreadable") from exc
    except ImportValidationError:
        conn.close()
        raise


_FIRST_COLUMNS = {
    "id", "ts", "type", "actor", "summary", "detail", "refs", "source", "metadata", "created_at",
}
_CURRENT_COLUMNS = _FIRST_COLUMNS | {"origin_stream_id", "origin_seq", "resolved_context", "stream_class"}


def _migration_1(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_event (
            id          TEXT PRIMARY KEY,
            ts          TEXT NOT NULL,
            type        TEXT NOT NULL,
            actor       TEXT NOT NULL,
            summary     TEXT NOT NULL,
            detail      TEXT,
            refs        TEXT NOT NULL DEFAULT '[]',
            source      TEXT NOT NULL,
            metadata    TEXT NOT NULL DEFAULT '{}',
            created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_event_ts_type ON audit_event(ts, type)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_event_type_ts ON audit_event(type, ts)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_event_source_ts ON audit_event(source, ts)"
    )


def _migration_2(conn: sqlite3.Connection) -> None:
    for column, column_type in (
        ("origin_stream_id", "TEXT"),
        ("origin_seq", "INTEGER"),
        ("schema_version", "INTEGER"),
        ("record_class", "TEXT"),
        ("runtime_session_id", "TEXT"),
        ("basis_revision", "TEXT"),
        ("correlation_id", "TEXT"),
        ("causation_id", "TEXT"),
        ("payload_sha256", "TEXT"),
    ):
        conn.execute(f"ALTER TABLE audit_event ADD COLUMN {column} {column_type}")
    conn.execute(
        "CREATE UNIQUE INDEX idx_audit_event_origin "
        "ON audit_event(origin_stream_id, origin_seq) "
        "WHERE origin_stream_id IS NOT NULL AND origin_seq IS NOT NULL"
    )
    conn.execute(
        """
        CREATE TABLE producer_stream (
            singleton        INTEGER PRIMARY KEY CHECK (singleton = 1),
            origin_stream_id TEXT NOT NULL UNIQUE,
            next_origin_seq  INTEGER NOT NULL CHECK (next_origin_seq > 0)
        )
        """
    )


def _migration_3(conn: sqlite3.Connection) -> None:
    """Carry the resolver's account of a write into sqlite as well as the shard.

    The shard already holds it -- it is the whole event, canonically serialised -- so this
    exists so that `list`, `render` and a rebuilt index can answer the same question the
    shard can. A field only the NDJSON knows is a field no query reaches.
    """
    conn.execute("ALTER TABLE audit_event ADD COLUMN resolved_context TEXT")


def _migration_4(conn: sqlite3.Connection) -> None:
    """Make the live/fixture split reachable by query, not just present in the blob.

    `stream_class` already rides inside `resolved_context`, but a field only the JSON
    knows is a field no `WHERE` clause reaches -- the same reasoning as migration 3.
    Historical rows are NULL, which reads as `live`: every event written before this
    column existed was a real one, or was a fixture nobody could distinguish anyway.
    """
    conn.execute("ALTER TABLE audit_event ADD COLUMN stream_class TEXT")


_MIGRATIONS = [_migration_1, _migration_2, _migration_3, _migration_4]

_WAL_BUSY_RETRY_DELAYS_SECONDS = (0.01, 0.02, 0.04, 0.08)


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(len(_WAL_BUSY_RETRY_DELAYS_SECONDS) + 1):
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except Exception as exc:
            conn.close()
            is_busy = (
                isinstance(exc, sqlite3.OperationalError)
                and getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY
            )
            if not is_busy or attempt == len(_WAL_BUSY_RETRY_DELAYS_SECONDS):
                raise
            time.sleep(_WAL_BUSY_RETRY_DELAYS_SECONDS[attempt])
            continue
        return conn
    raise AssertionError("unreachable WAL initialization retry state")


def init_db(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    conn.commit()

    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT version FROM schema_version").fetchone()
        if row is None:
            conn.execute("INSERT INTO schema_version VALUES (0)")
            current = 0
        else:
            current = int(row[0])
        for index, migration in enumerate(_MIGRATIONS, start=1):
            if current < index:
                migration(conn)
                conn.execute("UPDATE schema_version SET version = ?", (index,))
                current = index
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def insert_event(conn: sqlite3.Connection, event: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO audit_event
            (id, ts, type, actor, summary, detail, refs, source, metadata, created_at,
             origin_stream_id, origin_seq, schema_version, record_class,
             runtime_session_id, basis_revision, correlation_id, causation_id,
             payload_sha256, resolved_context, stream_class)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event["id"],
            event["ts"],
            event["type"],
            event["actor"],
            event["summary"],
            event.get("detail"),
            canonical_json(event["refs"]),
            event["source"],
            canonical_json(event["metadata"]),
            event["created_at"],
            event.get("origin_stream_id"),
            event.get("origin_seq"),
            event.get("schema_version"),
            event.get("record_class"),
            event.get("runtime_session_id"),
            event.get("basis_revision"),
            event.get("correlation_id"),
            event.get("causation_id"),
            event.get("payload_sha256"),
            canonical_json(event["resolved_context"]) if event.get("resolved_context") else None,
            (event.get("resolved_context") or {}).get("stream_class"),
        ),
    )


def insert_event_ignore(conn: sqlite3.Connection, event: dict[str, Any]) -> bool:
    cur = conn.execute(
        """
        INSERT INTO audit_event
            (id, ts, type, actor, summary, detail, refs, source, metadata, created_at,
             origin_stream_id, origin_seq, schema_version, record_class,
             runtime_session_id, basis_revision, correlation_id, causation_id,
             payload_sha256, resolved_context, stream_class)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO NOTHING
        """,
        (
            event["id"],
            event["ts"],
            event["type"],
            event["actor"],
            event["summary"],
            event.get("detail"),
            canonical_json(event["refs"]),
            event["source"],
            canonical_json(event["metadata"]),
            event["created_at"],
            event.get("origin_stream_id"),
            event.get("origin_seq"),
            event.get("schema_version"),
            event.get("record_class"),
            event.get("runtime_session_id"),
            event.get("basis_revision"),
            event.get("correlation_id"),
            event.get("causation_id"),
            event.get("payload_sha256"),
            canonical_json(event["resolved_context"]) if event.get("resolved_context") else None,
            (event.get("resolved_context") or {}).get("stream_class"),
        ),
    )
    return cur.rowcount == 1


def allocate_origin(conn: sqlite3.Connection) -> tuple[str, int]:
    """Allocate within the caller's SQLite writer transaction."""
    row = conn.execute(
        "SELECT origin_stream_id, next_origin_seq FROM producer_stream WHERE singleton = 1"
    ).fetchone()
    if row is None:
        origin_stream_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO producer_stream (singleton, origin_stream_id, next_origin_seq) "
            "VALUES (1, ?, 2)",
            (origin_stream_id,),
        )
        return origin_stream_id, 1
    origin_stream_id = str(row["origin_stream_id"])
    origin_seq = int(row["next_origin_seq"])
    conn.execute(
        "UPDATE producer_stream SET next_origin_seq = ? WHERE singleton = 1",
        (origin_seq + 1,),
    )
    return origin_stream_id, origin_seq


def observe_origin(conn: sqlite3.Connection, event: dict[str, Any]) -> None:
    origin_stream_id = event.get("origin_stream_id")
    origin_seq = event.get("origin_seq")
    if origin_stream_id is None or origin_seq is None:
        return
    row = conn.execute(
        "SELECT origin_stream_id, next_origin_seq FROM producer_stream WHERE singleton = 1"
    ).fetchone()
    next_origin_seq = int(origin_seq) + 1
    if row is None:
        conn.execute(
            "INSERT INTO producer_stream (singleton, origin_stream_id, next_origin_seq) "
            "VALUES (1, ?, ?)",
            (origin_stream_id, next_origin_seq),
        )
        return
    if row["origin_stream_id"] != origin_stream_id:
        raise ValueError(
            "NDJSON contains a different producer origin stream than the local audit ledger"
        )
    if int(row["next_origin_seq"]) < next_origin_seq:
        conn.execute(
            "UPDATE producer_stream SET next_origin_seq = ? WHERE singleton = 1",
            (next_origin_seq,),
        )


def _column(row: sqlite3.Row, name: str) -> Any:
    """A column that may predate its migration, read without assuming it is there."""
    try:
        return row[name]
    except (IndexError, KeyError):
        return None


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    event = {
        "id": row["id"],
        "ts": row["ts"],
        "type": row["type"],
        "actor": row["actor"],
        "summary": row["summary"],
        "detail": row["detail"],
        "refs": json.loads(row["refs"] or "[]"),
        "source": row["source"],
        "metadata": json.loads(row["metadata"] or "{}"),
        "created_at": row["created_at"],
    }
    resolved_context = _column(row, "resolved_context")
    if resolved_context:
        event["resolved_context"] = json.loads(resolved_context)
    if row["origin_stream_id"] is not None:
        event.update(
            {
                "event_id": row["id"],
                "schema_version": row["schema_version"],
                "record_class": row["record_class"],
                "origin_stream_id": row["origin_stream_id"],
                "origin_seq": row["origin_seq"],
                "event_type": row["type"],
                "runtime_session_id": row["runtime_session_id"],
                "occurred_at": row["ts"],
                "basis_revision": row["basis_revision"],
                "correlation_id": row["correlation_id"],
                "causation_id": row["causation_id"],
                "payload": {
                    "summary": row["summary"],
                    "detail": row["detail"],
                    "refs": json.loads(row["refs"] or "[]"),
                    "source": row["source"],
                    "metadata": json.loads(row["metadata"] or "{}"),
                },
                "payload_sha256": row["payload_sha256"],
            }
        )
    return event


def _canonical_import_record(event: dict[str, Any]) -> str:
    """The complete record representation that the local ledger persists."""
    record = {
        "id": event["id"],
        "ts": event["ts"],
        "type": event["type"],
        "actor": event["actor"],
        "summary": event["summary"],
        "detail": event.get("detail"),
        "refs": event["refs"],
        "source": event["source"],
        "metadata": event["metadata"],
        "created_at": event["created_at"],
    }
    # Provenance is persisted independently of the producer payload. Include it
    # in local retry identity without changing the central payload/digest domain.
    # Historical absence remains absence rather than an invented context.
    if "resolved_context" in event:
        record["resolved_context"] = event["resolved_context"]
    if event.get("origin_stream_id") is not None:
        record.update(
            {
                key: event[key]
                for key in (
                    "event_id",
                    "record_class",
                    "origin_stream_id",
                    "origin_seq",
                    "event_type",
                    "runtime_session_id",
                    "occurred_at",
                    "basis_revision",
                    "correlation_id",
                    "causation_id",
                    "payload_sha256",
                )
            },
            # As stored: an old line may spell the version, or a number in its
            # payload copy, as another JSON type (see validate_event_object).
            schema_version=int(event["schema_version"]),
            payload=observation_payload(event),
        )
    return canonical_json(record)


def _deduplicate_batch(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep only exact canonical retries; reject every identity collision."""
    unique: list[dict[str, Any]] = []
    by_id: dict[str, str] = {}
    for event in events:
        canonical = _canonical_import_record(event)
        previous = by_id.get(event["id"])
        if previous is None:
            by_id[event["id"]] = canonical
            unique.append(event)
        elif previous != canonical:
            raise ImportValidationError(
                "incompatible_duplicate_identity",
                f"event_id {event['id']} has more than one canonical record",
            )
    return unique


def _validate_import_batch(
    conn: sqlite3.Connection,
    events: Iterable[dict[str, Any]],
    accepted_missing_seqs: frozenset[int] | None = None,
) -> list[dict[str, Any]]:
    """Validate the complete import before inserting a row or advancing an origin."""
    accepted_missing_seqs = accepted_missing_seqs or frozenset()
    # Shards are read by day, but `add --ts` may record an earlier day later. The
    # sequence is the order of writing, and every number is still required once.
    unique = sorted(_deduplicate_batch(events), key=lambda event: event.get("origin_seq") or 0)
    existing: dict[str, dict[str, Any]] = {}
    for event in unique:
        row = conn.execute("SELECT * FROM audit_event WHERE id = ?", (event["id"],)).fetchone()
        if row is not None:
            existing[event["id"]] = _row_to_event(row)
            if _canonical_import_record(existing[event["id"]]) != _canonical_import_record(event):
                raise ImportValidationError(
                    "incompatible_duplicate_identity",
                    f"event_id {event['id']} does not match the persisted canonical record",
                )

    stream = conn.execute(
        "SELECT origin_stream_id, next_origin_seq FROM producer_stream WHERE singleton = 1"
    ).fetchone()
    stream_id = str(stream["origin_stream_id"]) if stream is not None else None
    expected_seq = int(stream["next_origin_seq"]) if stream is not None else 1
    for event in unique:
        if event.get("origin_stream_id") is None:
            continue  # Explicitly supported legacy, no-envelope records.
        if stream_id is not None and event["origin_stream_id"] != stream_id:
            raise ImportValidationError(
                "origin_discontinuity",
                "NDJSON origin stream differs from the local audit ledger",
            )
        if event["id"] in existing:
            continue  # Exact canonical retry; it cannot advance the cursor.
        if event["origin_seq"] != expected_seq:
            # An index-only event the caller has explicitly accepted losing left a
            # hole at exactly this sequence number. Without this, `--allow-index-only`
            # promises something the validator then refuses: the flag accepts the
            # loss, and continuity rejects the gap that loss necessarily created. A
            # store could therefore never be rebuilt once any event was indexed
            # without being appended -- permanently, since origin_seq is allocated at
            # add time and the number is gone. Only the accepted seqs are skipped;
            # any other hole is still a discontinuity.
            while (
                expected_seq in accepted_missing_seqs
                and expected_seq < event["origin_seq"]
            ):
                expected_seq += 1
        if event["origin_seq"] != expected_seq:
            raise ImportValidationError(
                "origin_discontinuity",
                f"expected origin_seq {expected_seq}, got {event['origin_seq']}",
                # Nothing but shards to read, and they lack part of the stream.
                ledger_needed=stream is None and event["origin_seq"] > expected_seq,
            )
        stream_id = str(event["origin_stream_id"])
        expected_seq += 1
    return unique


def validate_import_batch(
    db_path: Path,
    events: Iterable[dict[str, Any]],
    *,
    against_existing: bool = True,
    accepted_missing_seqs: frozenset[int] | None = None,
) -> None:
    """Read-only preflight used before rebuild may replace its destination DB."""
    unique = _deduplicate_batch(events)
    if not against_existing or not db_path.exists():
        # Validate against an empty ledger without creating the destination.
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        init_db(conn)
        try:
            _validate_import_batch(conn, unique, accepted_missing_seqs)
        finally:
            conn.close()
        return
    # The subsequent writer transaction revalidates to close the ordinary
    # local-writer race.
    conn = _read_ledger(db_path)
    try:
        _validate_import_batch(conn, unique, accepted_missing_seqs)
    except sqlite3.Error as exc:
        raise ledger_error(exc, "destination_unreadable") from exc
    finally:
        conn.close()


def index_only_events(
    db_path: Path, events: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Return persisted events the incoming shard batch does not carry.

    Shards are the authoritative record and the sqlite index is derived, so
    an event that exists only in the index is either a lost shard or a
    publisher that indexed without appending.  Both are silent data loss the
    moment anyone rebuilds, and neither is visible to the batch validation
    above, which only ever inspects the ids the batch itself names.
    """

    if not db_path.exists():
        return []
    batch_ids = {event["id"] for event in _deduplicate_batch(events)}
    conn = _read_ledger(db_path)
    try:
        rows = conn.execute(
            # origin_seq is selected because these events hold sequence numbers that
            # no shard carries; a caller accepting their loss must be able to accept
            # the holes they left, and cannot do that without knowing which.
            "SELECT id, ts, type, source, origin_seq FROM audit_event ORDER BY ts, id"
        ).fetchall()
    except sqlite3.Error as exc:
        raise ledger_error(exc, "destination_unreadable") from exc
    finally:
        conn.close()
    return [dict(row) for row in rows if row["id"] not in batch_ids]


def query_events(
    conn: sqlite3.Connection,
    *,
    type_: str | None = None,
    source: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int | None = 50,
    ascending: bool = False,
) -> list[dict[str, Any]]:
    where: list[str] = []
    params: list[Any] = []
    if type_:
        where.append("type = ?")
        params.append(type_)
    if source:
        where.append("source = ?")
        params.append(source)
    if since:
        where.append("ts >= ?")
        params.append(since)
    if until:
        where.append("ts <= ?")
        params.append(until)

    order = "ASC" if ascending else "DESC"
    sql = "SELECT * FROM audit_event"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += f" ORDER BY ts {order}, id {order}"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return [_row_to_event(row) for row in conn.execute(sql, params).fetchall()]


def find_semantic_observations_by_key(
    conn: sqlite3.Connection, interpretation_key: str
) -> list[dict[str, Any]]:
    """Find prior semantic outputs by payload key without a schema migration."""
    rows = conn.execute(
        "SELECT * FROM audit_event WHERE type = ? AND source = ? ORDER BY ts ASC, id ASC",
        ("semantic.observation", "semantic-consumer"),
    )
    matches: list[dict[str, Any]] = []
    for row in rows:
        metadata = json.loads(row["metadata"] or "{}")
        semantic = metadata.get("semantic_observation") if isinstance(metadata, dict) else None
        if isinstance(semantic, dict) and semantic.get("interpretation_key") == interpretation_key:
            matches.append(_row_to_event(row))
    return matches


def find_semantic_observation_by_id(
    conn: sqlite3.Connection, event_id: str
) -> dict[str, Any] | None:
    """Find one local semantic observation by its immutable Auditctl event ID."""
    row = conn.execute(
        "SELECT * FROM audit_event WHERE id = ? AND type = ? AND source = ?",
        (event_id, "semantic.observation", "semantic-consumer"),
    ).fetchone()
    return _row_to_event(row) if row is not None else None


def _import_in_transaction(
    conn: sqlite3.Connection,
    batch: list[dict[str, Any]],
    accepted_missing_seqs: frozenset[int] | None,
) -> tuple[int, int]:
    """Validate and insert a batch inside the caller's writer transaction."""
    imported = 0
    skipped = len(batch) - len(_deduplicate_batch(batch))
    # The writer revalidates to close the local-writer race, so it needs the same
    # accepted gaps as the preflight; without them it would refuse a batch that
    # the preflight had admitted.
    unique = _validate_import_batch(conn, batch, accepted_missing_seqs)
    existing_ids = {
        event["id"]
        for event in unique
        if conn.execute("SELECT 1 FROM audit_event WHERE id = ?", (event["id"],)).fetchone()
        is not None
    }
    for event in unique:
        if event["id"] in existing_ids:
            skipped += 1
            continue
        if insert_event_ignore(conn, event):
            imported += 1
        else:
            raise AssertionError("validated import unexpectedly lost an event identity race")
        observe_origin(conn, event)
    return imported, skipped


def import_events(
    conn: sqlite3.Connection,
    events: Iterable[dict[str, Any]],
    accepted_missing_seqs: frozenset[int] | None = None,
) -> tuple[int, int]:
    batch = list(events)
    conn.execute("BEGIN IMMEDIATE")
    try:
        counts = _import_in_transaction(conn, batch, accepted_missing_seqs)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return counts


def _write_backup(db_path: Path, stamp: str) -> Path:
    """Copy the committed ledger, log included, to a new standalone file."""
    descriptor, partial_name = tempfile.mkstemp(
        prefix=f"{db_path.name}.partial-", dir=db_path.parent
    )
    os.close(descriptor)
    partial = Path(partial_name)
    try:
        source, target = sqlite3.connect(str(db_path)), sqlite3.connect(partial_name)
        try:
            source.backup(target)
            target.execute("PRAGMA journal_mode = DELETE")
        finally:
            target.close()
            source.close()
        partial.chmod(db_path.stat().st_mode & 0o777)
        attempt = 0
        while True:
            suffix = f".bak-{stamp}" + (f"-{attempt}" if attempt else "")
            backup = db_path.with_name(db_path.name + suffix)
            try:
                os.link(partial, backup)
                return backup
            except FileExistsError:
                attempt += 1
    finally:
        partial.unlink(missing_ok=True)


def replace_events(
    db_path: Path,
    events: Iterable[dict[str, Any]],
    accepted_missing_seqs: frozenset[int] | None = None,
    *,
    accepted_index_only_ids: frozenset[str] = frozenset(),
    stamp: str,
) -> tuple[int, int]:
    """Back up the ledger, then replace its rows in one SQLite transaction.

    The database file itself is never swapped: another process may hold it open,
    and SQLite would then apply that process's write-ahead log to the wrong file.
    The writer lock covers the backup and the replacement, so a concurrent writer
    commits either before both or after both. A kill leaves all old or all new rows.
    """
    batch = list(events)
    db_path = Path(os.path.realpath(db_path))
    existed = db_path.exists()
    try:
        conn = connect(db_path)
        try:
            init_db(conn)
            conn.execute("BEGIN IMMEDIATE")
            stored = {row["id"] for row in conn.execute("SELECT id FROM audit_event")}
            if stored - {event["id"] for event in batch} - accepted_index_only_ids:
                raise ImportValidationError(
                    "destination_changed", "the ledger gained events after the preflight"
                )
            if existed:
                try:
                    _write_backup(db_path, stamp)
                except OSError as exc:  # For example, no hard links here.
                    raise ImportValidationError("backup_failed", str(exc)) from exc
            conn.execute("DELETE FROM audit_event")
            conn.execute("DELETE FROM producer_stream")
            counts = _import_in_transaction(conn, batch, accepted_missing_seqs)
            conn.commit()
            return counts
        finally:
            conn.close()  # Rolls back anything not committed.
    except sqlite3.DatabaseError as exc:
        raise ledger_error(exc, "destination_unwritable") from exc
