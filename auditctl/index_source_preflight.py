"""Read-only qualification of selected rows in a frozen historical SQLite index.

The index is not the authored NDJSON shard. This report describes exact stored
SQLite values and current-validation results, never a replacement source line.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

from . import db
from .central import prepare_observation
from .source_preflight import SourcePreflightError, _read_regular_file
from .validation import EVENT_ID_RE

_MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
_MAX_POSITIONS = 100_000
_TABLES = frozenset({"schema_version", "audit_event", "producer_stream"})
_SUPPORTED_VERSIONS = {2, 4}
_ROW_DOMAIN = "auditctl-index-row/v1"
_HEX = re.compile(r"[0-9a-f]{64}")


class IndexSourcePreflightError(ValueError):
    """The explicitly bound index or selection is not admissible for inspection."""


def _positions(positions: list[tuple[str, int]]) -> list[tuple[str, int]]:
    if not isinstance(positions, (list, tuple)) or not 1 <= len(positions) <= _MAX_POSITIONS:
        raise IndexSourcePreflightError("selection must contain a bounded nonempty position list")
    out: set[tuple[str, int]] = set()
    for position in positions:
        if not isinstance(position, (list, tuple)) or len(position) != 2:
            raise IndexSourcePreflightError("invalid selected position")
        stream, seq = position
        if not isinstance(stream, str) or type(seq) is not int or not 1 <= seq <= 2**63 - 1:
            raise IndexSourcePreflightError("invalid selected origin stream or sequence")
        try:
            if str(uuid.UUID(stream)) != stream:
                raise ValueError
        except ValueError as exc:
            raise IndexSourcePreflightError("selected origin stream must be a canonical UUID") from exc
        if (stream, seq) in out:
            raise IndexSourcePreflightError("duplicate selected position")
        out.add((stream, seq))
    return sorted(out)


def parse_position(value: str) -> tuple[str, int]:
    """Parse the CLI's explicit UUID:positive-decimal selection syntax."""
    stream, separator, seq = value.rpartition(":")
    if not separator or not re.fullmatch(r"[1-9][0-9]{0,18}", seq):
        raise IndexSourcePreflightError("position must be UUID:positive-decimal-sequence")
    return _positions([(stream, int(seq))])[0]


def _schema_objects(conn: sqlite3.Connection) -> set[tuple[str, str, str]]:
    rows = conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_schema").fetchall()
    if any(
        row[0] not in {"table", "index"}
        or (row[0] == "table" and (not isinstance(row[3], str) or not row[3].upper().startswith("CREATE TABLE")))
        for row in rows
    ):
        raise IndexSourcePreflightError("unsupported index source schema objects")
    if {row[1] for row in rows if row[0] == "table"} != _TABLES:
        raise IndexSourcePreflightError("unsupported index source schema tables")
    return {(row[0], row[1], row[2]) for row in rows}


def _schema_shape(conn: sqlite3.Connection) -> tuple[Any, ...]:
    objects = _schema_objects(conn)
    tables = []
    for table in sorted(_TABLES):
        columns = tuple(tuple(row) for row in conn.execute(f'PRAGMA table_xinfo("{table}")'))
        indexes = []
        for row in conn.execute(f'PRAGMA index_list("{table}")'):
            _, name, unique, origin, partial = tuple(row)
            # The name is first checked against the known objects in _schema.
            escaped = name.replace('"', '""')
            fields = tuple(tuple(field) for field in conn.execute(f'PRAGMA index_xinfo("{escaped}")'))
            indexes.append((name, unique, origin, partial, fields))
        tables.append((table, columns, sorted(indexes)))
    # A partial unique index needs its actual predicate, not just the flag.
    index_sql = tuple(sorted(
        (row[0], " ".join(row[1].lower().split()) if row[1] is not None else None)
        for row in conn.execute("SELECT name,sql FROM sqlite_schema WHERE type='index'")
    ))
    return (sorted(objects), tables, index_sql)


def _schema(conn: sqlite3.Connection) -> int:
    actual_objects = _schema_objects(conn)
    versions = conn.execute("SELECT version FROM schema_version LIMIT 2").fetchall()
    if len(versions) != 1 or type(versions[0][0]) is not int or versions[0][0] not in _SUPPORTED_VERSIONS:
        raise IndexSourcePreflightError("unsupported index source schema version")
    version = versions[0][0]
    # Compare metadata with the owner's actual historical migrations in a fresh
    # throwaway reference database, never by migrating or altering the snapshot.
    with closing(sqlite3.connect(":memory:")) as reference:
        reference.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        reference.execute("INSERT INTO schema_version VALUES (?)", (version,))
        for migration in db._MIGRATIONS[:version]:
            migration(reference)
        if actual_objects != _schema_objects(reference) or _schema_shape(conn) != _schema_shape(reference):
            raise IndexSourcePreflightError("unsupported index source schema or index shape")
    return version


def _cell(value: Any) -> list[Any]:
    """Bind the SQLite storage type and its value, not parsed field semantics."""
    if value is None:
        return ["null", None]
    if type(value) is str:
        return ["text", value]
    if type(value) is bytes:
        return ["blob", base64.b64encode(value).decode("ascii")]
    if type(value) is int:
        return ["integer", str(value)]
    if type(value) is float:
        return ["real", value.hex()]
    raise IndexSourcePreflightError("unsupported SQLite stored value type")


def _row_material(row: sqlite3.Row) -> dict[str, Any]:
    columns = sorted(row.keys())
    return {"domain": _ROW_DOMAIN, "columns": columns, "values": [_cell(row[c]) for c in columns]}


def _row_material_bytes(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _row_hash(row: sqlite3.Row) -> str:
    return hashlib.sha256(_row_material_bytes(_row_material(row))).hexdigest()


def _validation(row: sqlite3.Row) -> tuple[str, str | None]:
    # This uses the owner's reconstructed event *only* as a validator input.
    # No reconstructed payload or digest is returned as authored bytes.
    try:
        prepare_observation(db._row_to_event(row))
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        reason = "current-validator-refused"
        if row["runtime_session_id"] == "" and str(exc) == "runtime_session_id must be a non-empty string":
            reason = "empty-runtime-session-id"
        return "historical-rejected-current", reason
    return "valid-current", None


def _report(conn: sqlite3.Connection, digest: str, byte_count: int, positions: list[tuple[str, int]], *, capture: Callable[[dict, dict], None] | None = None) -> dict[str, Any]:
    version = _schema(conn)
    if conn.execute("PRAGMA integrity_check(1)").fetchall() != [("ok",)]:
        raise IndexSourcePreflightError("index source failed SQLite integrity checking")
    conn.row_factory = sqlite3.Row
    covered, missing = [], []
    seen_ids: set[str] = set()
    for stream, seq in positions:
        pos = {"origin_stream_id": stream, "origin_seq": seq}
        rows = conn.execute("SELECT * FROM audit_event WHERE origin_stream_id=? AND origin_seq=? LIMIT 2", (stream, seq)).fetchall()
        if not rows:
            missing.append(pos)
            continue
        if len(rows) != 1:
            raise IndexSourcePreflightError("duplicate origin position in frozen index")
        row = rows[0]
        event_id = row["id"]
        if not isinstance(event_id, str) or event_id in seen_ids or row["origin_stream_id"] != stream or type(row["origin_seq"]) is not int or row["origin_seq"] != seq:
            raise IndexSourcePreflightError("invalid or duplicate event identity in frozen index")
        if not EVENT_ID_RE.fullmatch(event_id):
            raise IndexSourcePreflightError("invalid event identity in frozen index")
        seen_ids.add(event_id)
        validation, reason = _validation(row)
        covered.append({**pos, "event_id": event_id, "index_row_sha256": _row_hash(row),
                        "validation": validation, "validation_reason": reason,
                        "raw_line_available": False, "raw_line_sha256": None})
        if capture is not None:
            capture(covered[-1], _row_material(row))
    return {
        "schema_version": "auditctl-index-source-preflight/v1",
        "qualification": "index-only-observation-not-authored-shard",
        "s4_authority_established": False,
        "cutover_authorized": False,
        "snapshot_sha256": digest,
        "snapshot_byte_count": byte_count,
        "audit_schema_version": version,
        "row_digest_domain": _ROW_DOMAIN,
        "requested_count": len(positions),
        "covered_count": len(covered),
        "missing_count": len(missing),
        "historical_refusal_count": sum(row["validation"] == "historical-rejected-current" for row in covered),
        "covered_positions": covered,
        "missing_positions": missing,
    }


def _inspect(snapshot: Path, expected_sha256: str, positions: list[tuple[str, int]], *, capture: Callable[[dict, dict], None] | None = None) -> dict[str, Any]:
    """Bind exact standalone SQLite bytes and read only requested positions."""
    selected = _positions(positions)
    if not isinstance(expected_sha256, str) or not _HEX.fullmatch(expected_sha256):
        raise IndexSourcePreflightError("expected SHA-256 must be lowercase hex")
    try:
        raw = _read_regular_file(snapshot, _MAX_SNAPSHOT_BYTES)
    except SourcePreflightError as exc:
        raise IndexSourcePreflightError(str(exc)) from exc
    digest = hashlib.sha256(raw).hexdigest()
    if digest != expected_sha256:
        raise IndexSourcePreflightError("snapshot differs from its frozen SHA-256 digest")
    if len(raw) < 100 or not raw.startswith(b"SQLite format 3\0") or raw[18:20] != b"\x01\x01":
        raise IndexSourcePreflightError("prepare a standalone DELETE-journal SQLite snapshot")
    try:
        with closing(sqlite3.connect(":memory:")) as conn:
            if not hasattr(conn, "deserialize"):
                raise IndexSourcePreflightError("SQLite snapshot deserialization is unavailable")
            conn.deserialize(raw)
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA query_only=ON")
            return _report(conn, digest, len(raw), selected, capture=capture)
    except (sqlite3.Error, UnicodeError, RecursionError) as exc:
        raise IndexSourcePreflightError("invalid frozen index source schema or bytes") from exc


def preflight(snapshot: Path, expected_sha256: str, positions: list[tuple[str, int]]) -> dict[str, Any]:
    """Report selected positions without exposing any stored row material."""
    return _inspect(snapshot, expected_sha256, positions)
