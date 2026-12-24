from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import traceback
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator
from uuid import uuid4

import pytest
from click.testing import CliRunner

from auditctl import central, contract, db
from auditctl.central import (
    IngestConflictError,
    IngestGapError,
    IngestUnstorableError,
    get_receipt,
    get_stream_status,
    ingest_observation,
    list_observations,
    prepare_observation,
)
from auditctl.cli import cli
from auditctl.central_schema import (
    MigrationDriftError,
    SchemaCompatibilityError,
    check_compatibility,
    migrate,
)
from auditctl.validation import canonical_payload_json, with_observation_envelope
from auditctl.vuoro_adapter import VuoroAuditAdapter

psycopg = pytest.importorskip("psycopg")
from psycopg import errors  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

MIGRATION_ROLE = "audit_migration"
RUNTIME_ROLE = "audit_runtime"
ROTATED_RUNTIME_ROLE = "audit_runtime_rotated"


@pytest.fixture(scope="module")
def postgres_dsn() -> Iterator[str]:
    if not all(shutil.which(command) for command in ("initdb", "pg_ctl")):
        pytest.skip(
            "PostgreSQL server binaries are required for central integration tests"
        )
    root = Path(tempfile.mkdtemp(prefix="auditctl-pg-"))
    data = root / "data"
    socket_dir = root / "socket"
    socket_dir.mkdir()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    initdb = Path(shutil.which("initdb") or "initdb").resolve()
    pg_ctl = Path(shutil.which("pg_ctl") or "pg_ctl").resolve()
    initdb_args = [
        str(initdb),
        "--no-locale",
        "--encoding=UTF8",
        "--auth=trust",
        "-D",
        str(data),
    ]
    adjacent_share = initdb.parents[1] / "share" / "postgresql"
    if (adjacent_share / "postgres.bki").exists():
        initdb_args.extend(["-L", str(adjacent_share)])
    subprocess.run(
        initdb_args,
        check=True,
        capture_output=True,
        text=True,
    )
    options = f"-F -h '' -k {socket_dir} -p {port}"
    subprocess.run(
        [
            str(pg_ctl),
            "-D",
            str(data),
            "-l",
            str(root / "postgres.log"),
            "-o",
            options,
            "-w",
            "start",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    admin_dsn = (
        f"dbname=postgres user={getpass.getuser()} host={socket_dir} port={port}"
    )
    try:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(f"CREATE ROLE {MIGRATION_ROLE} LOGIN")
                cur.execute(f"CREATE ROLE {RUNTIME_ROLE} LOGIN")
                cur.execute(f"CREATE ROLE {ROTATED_RUNTIME_ROLE} LOGIN")
                cur.execute(f"GRANT CREATE ON DATABASE postgres TO {MIGRATION_ROLE}")
        yield f"dbname=postgres host={socket_dir} port={port}"
    finally:
        subprocess.run(
            [str(pg_ctl), "-D", str(data), "-m", "fast", "-w", "stop"],
            check=False,
            capture_output=True,
            text=True,
        )
        shutil.rmtree(root, ignore_errors=True)


@contextmanager
def _connect(dsn: str, role: str) -> Iterator[Any]:
    with psycopg.connect(
        f"{dsn} user={role}", autocommit=True, row_factory=dict_row
    ) as conn:
        yield conn


def _schema(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


def _event(
    *,
    origin_stream_id: str,
    origin_seq: int,
    number: int,
    summary: str | None = None,
    record_class: str = "observation",
) -> dict[str, Any]:
    event_id = f"ad:{number:026d}"
    return with_observation_envelope(
        {
            "id": event_id,
            "ts": "2026-07-21T12:00:00Z",
            "type": "session.started",
            "actor": "codex:integration",
            "summary": summary or f"Observation {number}",
            "detail": None,
            "refs": [],
            "source": "integration-test",
            "metadata": {"runtime_session_id": f"session-{number}"},
            "created_at": "2026-07-21T12:00:01Z",
        },
        record_class=record_class,
        origin_stream_id=origin_stream_id,
        origin_seq=origin_seq,
    )


def _migrate_current(dsn: str, schema: str) -> None:
    with _connect(dsn, MIGRATION_ROLE) as conn:
        result = migrate(
            conn,
            schema=schema,
            migration_role=MIGRATION_ROLE,
            runtime_role=RUNTIME_ROLE,
        )
    assert result.installed_version == 3


class AdapterRejected(RuntimeError):
    def __init__(self, code: str, message: str, http_status: int) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


def _adapter_rejection(code: str, message: str, http_status: int) -> BaseException:
    return AdapterRejected(code, message, http_status)


def _adapter(dsn: str, schema: str) -> VuoroAuditAdapter:
    return VuoroAuditAdapter(
        connection_factory=lambda: _connect(dsn, RUNTIME_ROLE),
        schema=schema,
        rejection_factory=_adapter_rejection,
    )


def test_vuoro_adapter_retries_local_outbox_across_service_restart(
    postgres_dsn: str, repo_root: Path, tmp_path: Path
) -> None:
    local_add = CliRunner().invoke(
        cli,
        [
            "add",
            "--type",
            "session.started",
            "--actor",
            "codex:adapter-integration",
            "--summary",
            "Buffered before central service availability",
            "--source",
            "adapter-integration",
            "--ts",
            "2026-07-21T12:00:00Z",
            "--json",
        ],
    )
    assert local_add.exit_code == 0, local_add.output
    shard = (
        repo_root
        / "_artifacts"
        / "example-repo"
        / "audit"
        / "events-2026-07-21.ndjson"
    )
    observation = json.loads(shard.read_text(encoding="utf-8").strip())

    schema = _schema("audit_adapter")
    _migrate_current(postgres_dsn, schema)
    context = SimpleNamespace(idempotency_key=observation["event_id"])
    first_adapter = _adapter(postgres_dsn, schema)

    # Treat the first return as a lost response. A fresh adapter instance uses
    # only the durable local observation and returns the original receipt.
    first_adapter.submit_observation({"observation": observation}, context)
    restarted_adapter = _adapter(postgres_dsn, schema)
    retried = restarted_adapter.submit_observation(
        {"observation": observation}, context
    )["receipt"]
    assert retried["duplicate"]
    assert retried["duplicate_count"] == 1

    lookup = restarted_adapter.lookup_receipt(
        {"event_id": observation["event_id"]}, SimpleNamespace()
    )["receipt"]
    assert lookup is not None
    assert lookup["receipt_id"] == retried["receipt_id"]
    rows = restarted_adapter.read_observations(
        {"after_offset": 0, "limit": 1}, SimpleNamespace()
    )
    assert rows["watermark"] == retried["ingest_offset"]
    assert rows["observations"][0]["event_id"] == observation["event_id"]
    assert rows["observations"][0]["ingested_at"].endswith("Z")

    status = restarted_adapter.stream_status(
        {"origin_stream_id": observation["origin_stream_id"]}, SimpleNamespace()
    )
    assert status["next_expected_seq"] == 2
    gap = _event(
        origin_stream_id=observation["origin_stream_id"],
        origin_seq=3,
        number=98,
    )
    with pytest.raises(AdapterRejected) as rejected:
        restarted_adapter.submit_observation(
            {"observation": gap},
            SimpleNamespace(idempotency_key=gap["event_id"]),
        )
    assert (rejected.value.code, rejected.value.http_status) == (
        "audit-origin-sequence-gap",
        409,
    )
    assert restarted_adapter.stream_status(
        {"origin_stream_id": observation["origin_stream_id"]}, SimpleNamespace()
    )["next_expected_seq"] == 2
    assert restarted_adapter.schema_compatibility({}, SimpleNamespace())[
        "compatible"
    ]

    # Local recovery remains independent of the central service and receipt.
    rebuild = CliRunner().invoke(
        cli, ["rebuild", "--from-ndjson", str(shard), "--replace"]
    )
    assert rebuild.exit_code == 0, rebuild.output
    local = db.connect(repo_root / ".auditctl" / "auditctl.db")
    try:
        assert [row["id"] for row in db.query_events(local, limit=None)] == [
            observation["id"]
        ]
    finally:
        local.close()


def test_empty_to_current_upgrade_backfills_receipts_and_is_idempotent(
    postgres_dsn: str,
) -> None:
    schema = _schema("audit_upgrade")
    stream_id = str(uuid4())
    event = _event(origin_stream_id=stream_id, origin_seq=1, number=10)
    prepared = prepare_observation(event)

    with _connect(postgres_dsn, MIGRATION_ROLE) as conn:
        first = migrate(
            conn,
            schema=schema,
            migration_role=MIGRATION_ROLE,
            runtime_role=RUNTIME_ROLE,
            target_version=1,
        )
        assert first.applied_versions == (1,)
        old = check_compatibility(conn, schema=schema, expected_role_kind="migration")
        assert not old.compatible
        assert "schema_too_old" in old.reasons
        with conn.cursor() as cur:
            cur.execute(
                f'INSERT INTO "{schema}".ingest_stream '
                "(origin_stream_id, highest_contiguous_seq) VALUES (%s, 1)",
                (stream_id,),
            )
            cur.execute(
                f"""
                INSERT INTO "{schema}".ingest_observation (
                    origin_stream_id, origin_seq, event_id, schema_version,
                    record_class, event_type, actor, occurred_at, payload,
                    payload_sha256, record_sha256, producer_created_at
                ) VALUES (%s, %s, %s, 1, 'observation', %s, %s, %s, %s::jsonb, %s, %s, %s)
                """,
                (
                    prepared.origin_stream_id,
                    prepared.origin_seq,
                    prepared.event_id,
                    prepared.event_type,
                    prepared.actor,
                    prepared.occurred_at,
                    psycopg.types.json.Jsonb(prepared.payload),
                    prepared.payload_sha256,
                    prepared.record_sha256,
                    prepared.producer_created_at,
                ),
            )
        upgraded = migrate(
            conn,
            schema=schema,
            migration_role=MIGRATION_ROLE,
            runtime_role=RUNTIME_ROLE,
        )
        repeated = migrate(
            conn,
            schema=schema,
            migration_role=MIGRATION_ROLE,
            runtime_role=RUNTIME_ROLE,
        )

    assert upgraded.applied_versions == (2, 3)
    assert repeated.applied_versions == ()
    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        current = check_compatibility(conn, schema=schema)
        receipt = get_receipt(conn, schema=schema, event_id=event["id"])
    assert current.compatible
    assert receipt is not None
    assert receipt.origin_stream_id == stream_id


def test_migrations_are_serialized_and_checksum_drift_fails_closed(
    postgres_dsn: str,
) -> None:
    schema = _schema("audit_parallel")
    barrier = threading.Barrier(2)
    results: list[tuple[int, ...]] = []
    failures: list[BaseException] = []

    def run() -> None:
        try:
            with _connect(postgres_dsn, MIGRATION_ROLE) as conn:
                barrier.wait()
                result = migrate(
                    conn,
                    schema=schema,
                    migration_role=MIGRATION_ROLE,
                    runtime_role=RUNTIME_ROLE,
                )
                results.append(result.applied_versions)
        except BaseException as exc:  # pragma: no cover - reported by assertion
            failures.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert not failures
    assert sorted(results, key=len) == [(), (1, 2, 3)]

    with _connect(postgres_dsn, MIGRATION_ROLE) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f'UPDATE "{schema}".schema_migration SET sha256 = %s WHERE version = 1',
                ("0" * 64,),
            )
        with pytest.raises(MigrationDriftError, match="checksum"):
            migrate(
                conn,
                schema=schema,
                migration_role=MIGRATION_ROLE,
                runtime_role=RUNTIME_ROLE,
            )


def test_compatibility_is_read_only_and_future_schemas_fail_closed(
    postgres_dsn: str,
) -> None:
    absent_schema = _schema("audit_absent")
    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        absent = check_compatibility(conn, schema=absent_schema)
    assert not absent.compatible
    assert absent.to_dict() == {
        "schema": absent_schema,
        "domain_api_version": "audit/v1",
        "installed_schema_version": None,
        "minimum_schema_version": 2,
        "maximum_schema_version": 3,
        "current_role": RUNTIME_ROLE,
        "expected_role_kind": "runtime",
        "configured_role": None,
        "compatible": False,
        "reasons": ["schema_not_initialized"],
    }

    future_schema = _schema("audit_future")
    _migrate_current(postgres_dsn, future_schema)
    with _connect(postgres_dsn, MIGRATION_ROLE) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f'INSERT INTO "{future_schema}".schema_migration (version, name, sha256) '
                "VALUES (4, 'future', %s)",
                ("4" * 64,),
            )
        with pytest.raises(MigrationDriftError, match="newer than this package"):
            migrate(
                conn,
                schema=future_schema,
                migration_role=MIGRATION_ROLE,
                runtime_role=RUNTIME_ROLE,
            )
    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        future = check_compatibility(conn, schema=future_schema)
    assert future.to_dict() == {
        "schema": future_schema,
        "domain_api_version": "audit/v1",
        "installed_schema_version": 4,
        "minimum_schema_version": 2,
        "maximum_schema_version": 3,
        "current_role": RUNTIME_ROLE,
        "expected_role_kind": "runtime",
        "configured_role": None,
        "compatible": False,
        "reasons": ["schema_too_new"],
    }


def test_runtime_role_rotation_revokes_the_previous_principal(
    postgres_dsn: str,
) -> None:
    schema = _schema("audit_rotation")
    _migrate_current(postgres_dsn, schema)
    with _connect(postgres_dsn, MIGRATION_ROLE) as conn:
        result = migrate(
            conn,
            schema=schema,
            migration_role=MIGRATION_ROLE,
            runtime_role=ROTATED_RUNTIME_ROLE,
        )
    assert result.applied_versions == ()

    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        old = check_compatibility(conn, schema=schema)
        assert not old.compatible
        assert old.reasons == ("schema_access_denied",)
        with pytest.raises(errors.InsufficientPrivilege):
            with conn.cursor() as cur:
                cur.execute(f'SELECT 1 FROM "{schema}".ingest_stream')
    with _connect(postgres_dsn, ROTATED_RUNTIME_ROLE) as conn:
        assert check_compatibility(conn, schema=schema).compatible


def test_runtime_ingest_deduplicates_exposes_gaps_and_bounds_reads(
    postgres_dsn: str,
) -> None:
    schema = _schema("audit_ingest")
    _migrate_current(postgres_dsn, schema)
    stream_id = str(uuid4())
    first_event = _event(origin_stream_id=stream_id, origin_seq=1, number=20)
    gap_event = _event(origin_stream_id=stream_id, origin_seq=3, number=22)
    second_event = _event(origin_stream_id=stream_id, origin_seq=2, number=21)

    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        first = ingest_observation(conn, first_event, schema=schema)
        retried = ingest_observation(conn, first_event, schema=schema)
        assert retried.receipt_id == first.receipt_id
        assert retried.duplicate
        assert retried.duplicate_count == 1

        changed = _event(
            origin_stream_id=stream_id,
            origin_seq=1,
            number=20,
            summary="Different content",
        )
        with pytest.raises(IngestConflictError, match="different content"):
            ingest_observation(conn, changed, schema=schema)
        with pytest.raises(IngestGapError) as gap:
            ingest_observation(conn, gap_event, schema=schema)
        assert (gap.value.expected, gap.value.received) == (2, 3)
        assert (
            get_stream_status(
                conn, schema=schema, origin_stream_id=stream_id
            ).next_expected_seq
            == 2
        )

        second = ingest_observation(conn, second_event, schema=schema)
        assert second.ingest_offset > first.ingest_offset
        rows = list_observations(conn, schema=schema, after_offset=0, limit=2)
        assert [row["event_id"] for row in rows] == [
            first_event["id"],
            second_event["id"],
        ]
        assert get_receipt(conn, schema=schema, receipt_id=first.receipt_id) is not None
        with pytest.raises(ValueError, match="between 1 and 100"):
            list_observations(conn, schema=schema, limit=101)


def test_concurrent_retry_returns_one_receipt_and_isolated_schemas_do_not_mix(
    postgres_dsn: str,
) -> None:
    schema_a = _schema("audit_dev_a")
    schema_b = _schema("audit_dev_b")
    _migrate_current(postgres_dsn, schema_a)
    _migrate_current(postgres_dsn, schema_b)
    stream_id = str(uuid4())
    event = _event(origin_stream_id=stream_id, origin_seq=1, number=30)
    barrier = threading.Barrier(2)
    receipts = []
    failures: list[BaseException] = []

    def ingest_a() -> None:
        try:
            with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
                barrier.wait()
                receipts.append(ingest_observation(conn, event, schema=schema_a))
        except BaseException as exc:  # pragma: no cover - reported by assertion
            failures.append(exc)

    threads = [threading.Thread(target=ingest_a) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert not failures
    assert len({receipt.receipt_id for receipt in receipts}) == 1
    assert sorted(receipt.duplicate for receipt in receipts) == [False, True]

    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        other = ingest_observation(conn, event, schema=schema_b)
        first = get_receipt(conn, schema=schema_a, event_id=event["id"])
    assert first is not None
    assert other.receipt_id != first.receipt_id
    assert other.duplicate_count == 0


def test_concurrent_streams_reusing_global_event_id_get_owner_conflict_without_residue(
    postgres_dsn: str,
) -> None:
    schema = _schema("audit_event_race")
    _migrate_current(postgres_dsn, schema)

    for attempt in range(12):
        streams = (str(uuid4()), str(uuid4()))
        events = [
            _event(
                origin_stream_id=stream_id,
                origin_seq=1,
                number=100 + attempt,
                summary=f"Competing stream {index}",
            )
            for index, stream_id in enumerate(streams)
        ]
        barrier = threading.Barrier(2)
        result_lock = threading.Lock()
        receipts: list[tuple[str, Any]] = []
        conflicts: list[tuple[str, IngestConflictError]] = []
        failures: list[BaseException] = []

        def ingest_competing(stream_id: str, event: dict[str, Any]) -> None:
            try:
                with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
                    barrier.wait()
                    receipt = ingest_observation(conn, event, schema=schema)
                with result_lock:
                    receipts.append((stream_id, receipt))
            except IngestConflictError as exc:
                with result_lock:
                    conflicts.append((stream_id, exc))
            except BaseException as exc:  # pragma: no cover - reported by assertion
                with result_lock:
                    failures.append(exc)

        threads = [
            threading.Thread(target=ingest_competing, args=(stream_id, event))
            for stream_id, event in zip(streams, events, strict=True)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)

        assert not failures
        assert not any(thread.is_alive() for thread in threads)
        assert len(receipts) == 1
        assert len(conflicts) == 1
        assert "event_id already identifies" in str(conflicts[0][1])
        winner_stream, receipt = receipts[0]
        loser_stream = conflicts[0][0]
        assert winner_stream != loser_stream

        with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
            persisted = get_receipt(conn, schema=schema, event_id=events[0]["id"])
            with conn.cursor() as cur:
                cur.execute(
                    f'SELECT origin_stream_id::text FROM "{schema}".ingest_stream '
                    "WHERE origin_stream_id IN (%s, %s)",
                    streams,
                )
                persisted_streams = {row["origin_stream_id"] for row in cur.fetchall()}
        assert persisted is not None
        assert persisted.receipt_id == receipt.receipt_id
        assert persisted_streams == {winner_stream}


def test_role_contract_denies_runtime_ddl_and_migration_role_serving(
    postgres_dsn: str,
) -> None:
    schema = _schema("audit_roles")
    _migrate_current(postgres_dsn, schema)
    event = _event(origin_stream_id=str(uuid4()), origin_seq=1, number=40)

    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        compatibility = check_compatibility(conn, schema=schema)
        assert compatibility.to_dict() == {
            "schema": schema,
            "domain_api_version": "audit/v1",
            "installed_schema_version": 3,
            "minimum_schema_version": 2,
            "maximum_schema_version": 3,
            "current_role": RUNTIME_ROLE,
            "expected_role_kind": "runtime",
            "configured_role": RUNTIME_ROLE,
            "compatible": True,
            "reasons": [],
        }
        with pytest.raises(errors.InsufficientPrivilege):
            with conn.cursor() as cur:
                cur.execute(
                    f'CREATE TABLE "{schema}".runtime_ddl_forbidden (id integer)'
                )

    with _connect(postgres_dsn, MIGRATION_ROLE) as conn:
        compatibility = check_compatibility(conn, schema=schema)
        assert not compatibility.compatible
        assert compatibility.reasons == ("role_kind_mismatch",)
        with pytest.raises(SchemaCompatibilityError, match="role_kind_mismatch"):
            ingest_observation(conn, event, schema=schema)


def test_a_decision_is_ingested_and_stays_distinguishable_from_an_observation(
    postgres_dsn: str,
) -> None:
    """The settlement spine's judgement reaches the shared store, and stays labelled.

    This store was observation-only, enforced by a single-value CHECK. An owner
    ruling on 2026-09-01 admitted `decision` so the Decision object has a home
    alongside EvidenceSet. What must not follow is the two becoming
    indistinguishable once they share a table: a reader has to be able to separate
    what happened from what someone concluded about it, which is why record_class is
    a checked column and part of each record's immutable hash rather than a payload
    field.
    """
    schema = _schema("audit_decision")
    _migrate_current(postgres_dsn, schema)
    stream_id = str(uuid4())
    observation = _event(origin_stream_id=stream_id, origin_seq=1, number=40)
    decision = _event(
        origin_stream_id=stream_id,
        origin_seq=2,
        number=41,
        record_class="decision",
    )

    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        ingest_observation(conn, observation, schema=schema)
        ingest_observation(conn, decision, schema=schema)
        with conn.cursor() as cur:
            cur.execute(
                f'SELECT event_id, record_class FROM "{schema}".ingest_observation '
                "ORDER BY origin_seq"
            )
            rows = cur.fetchall()

    assert [row["record_class"] for row in rows] == ["observation", "decision"]

    # The class reaches the immutable hash, so two records identical but for their
    # class are distinguishable at the layer whose job is telling records apart.
    same_but_observation = _event(
        origin_stream_id=stream_id,
        origin_seq=2,
        number=41,
        record_class="observation",
    )
    assert (
        prepare_observation(decision).record_sha256
        != prepare_observation(same_but_observation).record_sha256
    )


def _event_with(metadata: dict[str, Any], *, seq: int = 1, **changed: Any) -> dict[str, Any]:
    base = _event(origin_stream_id=str(uuid4()), origin_seq=seq, number=seq)
    fields = ("id", "ts", "type", "actor", "summary", "detail", "refs", "source", "created_at")
    return with_observation_envelope(
        {**{key: base[key] for key in fields}, "metadata": metadata, **changed},
        origin_stream_id=base["origin_stream_id"],
        origin_seq=seq,
    )


def _payload_digest(payload: Any) -> str:
    return hashlib.sha256(canonical_payload_json(payload).encode("utf-8")).hexdigest()


def test_golden_vectors_survive_the_ledger_and_a_dump_restore_or_are_refused(
    postgres_dsn: str, tmp_path: Path
) -> None:
    """What the ledger returns must still hash to the digest stored beside it."""
    if not all(shutil.which(command) for command in ("pg_dump", "pg_restore")):
        pytest.skip("PostgreSQL client binaries are required for the restore check")
    vectors = json.loads(
        (Path(__file__).parents[1] / "verification/vectors/auditctl-central-v1.json").read_text()
    )["records"]
    schema = _schema("audit_vectors")
    _migrate_current(postgres_dsn, schema)
    refused, receipts = set(), {}
    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        for number, vector in enumerate(vectors, start=1):
            source = json.loads(vector["line"])
            if "event_id" not in source:
                continue
            # One stream per vector: they deliberately share one producer position.
            event = {
                **source, "id": f"ad:{number:026d}", "event_id": f"ad:{number:026d}",
                "origin_stream_id": str(uuid4()), "origin_seq": 1,
            }
            try:
                receipts[vector["name"]] = ingest_observation(conn, event, schema=schema)
            except IngestUnstorableError:
                refused.add(vector["name"])
                status = get_stream_status(
                    conn, schema=schema, origin_stream_id=event["origin_stream_id"]
                )
                assert status.next_expected_seq == 1
        stored = list_observations(conn, schema=schema, limit=100)
    assert refused == {
        "float-1e16", "float-largest", "float-negative-zero", "control-escapes",
        "old-timestamp-without-seconds",
    }
    assert len(stored) == len(receipts)
    assert all(_payload_digest(row["payload"]) == row["payload_sha256"] for row in stored)

    archive = tmp_path / "audit.dump"
    database = f"restored_{uuid4().hex[:8]}"
    host = dict(part.split("=", 1) for part in postgres_dsn.split())
    server = ["-h", host["host"], "-p", host["port"], "-U", getpass.getuser()]
    subprocess.run(
        ["pg_dump", *server, "-Fc", "-n", schema, "-f", str(archive), "postgres"], check=True
    )
    admin = f"{postgres_dsn} user={getpass.getuser()}"
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {database}")
    try:
        subprocess.run(["pg_restore", *server, "-d", database, str(archive)], check=True)
        restored_dsn = postgres_dsn.replace("dbname=postgres", f"dbname={database}")
        with _connect(restored_dsn, RUNTIME_ROLE) as conn:
            assert check_compatibility(
                conn, schema=schema, expected_role_kind="runtime"
            ).compatible
            assert list_observations(conn, schema=schema, limit=100) == stored
            for receipt in receipts.values():
                again = get_receipt(conn, schema=schema, event_id=receipt.event_id)
                assert again is not None and again.receipt_id == receipt.receipt_id
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE {database} WITH (FORCE)")


@pytest.mark.parametrize("where", ["metadata", "actor"])
def test_database_refusal_never_quotes_the_payload(postgres_dsn: str, where: str) -> None:
    canary = "FAKE-CREDENTIAL-planted-by-a-test"
    schema = _schema("audit_redaction")
    _migrate_current(postgres_dsn, schema)
    if where == "metadata":
        event = _event_with({"token": canary, "z": "\x00"})
    else:
        event = _event_with({"token": canary}, actor=canary + "\x00")
    with pytest.raises(AdapterRejected) as rejected:
        _adapter(postgres_dsn, schema).submit_observation(
            {"observation": event}, SimpleNamespace(idempotency_key="k")
        )
    assert (rejected.value.code, rejected.value.http_status) == ("audit-observation-invalid", 422)
    trace = "".join(traceback.format_exception(rejected.value))
    assert "cannot store" in trace and canary not in trace


def test_record_larger_than_a_shard_line_is_refused_without_residue(postgres_dsn: str) -> None:
    schema = _schema("audit_oversize")
    _migrate_current(postgres_dsn, schema)
    event = _event_with({"blob": "x" * 16384})
    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        with pytest.raises(IngestUnstorableError, match="16384-byte"):
            ingest_observation(conn, event, schema=schema)
        assert list_observations(conn, schema=schema) == []


KILLED_INGEST = """
import json, os, signal, sys
import psycopg
from psycopg.rows import dict_row
from auditctl import central
dsn, schema, moment, event = sys.argv[1], sys.argv[2], sys.argv[3], json.loads(sys.argv[4])
if moment == "before-commit":
    central._receipt_from_row = lambda *a, **k: os.kill(os.getpid(), signal.SIGKILL)
with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as conn:
    central.ingest_observation(conn, event, schema=schema)
os.kill(os.getpid(), signal.SIGKILL)
"""


@pytest.mark.parametrize("moment, already_stored", [("before-commit", False), ("after-commit", True)])
def test_killed_import_client_converges_on_one_observation(
    postgres_dsn: str, moment: str, already_stored: bool
) -> None:
    schema = _schema("audit_killed")
    _migrate_current(postgres_dsn, schema)
    stream = str(uuid4())
    events = [_event(origin_stream_id=stream, origin_seq=n, number=n) for n in (1, 2, 3)]
    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        ingest_observation(conn, events[0], schema=schema)
    process = subprocess.run(
        [sys.executable, "-c", KILLED_INGEST, f"{postgres_dsn} user={RUNTIME_ROLE}", schema,
         moment, json.dumps(events[1])],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
        capture_output=True, text=True, timeout=60,
    )
    assert process.returncode == -signal.SIGKILL, process.stderr
    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        # The third record cannot jump the unknown outcome of the second.
        if not already_stored:
            with pytest.raises(IngestGapError):
                ingest_observation(conn, events[2], schema=schema)
        # The producer replays its whole shard, twice.
        first = [ingest_observation(conn, event, schema=schema) for event in events]
        second = [ingest_observation(conn, event, schema=schema) for event in events]
        assert [receipt.duplicate for receipt in first] == [True, already_stored, False]
        assert [r.receipt_id for r in first] == [r.receipt_id for r in second]
        assert [row["record_sha256"] for row in list_observations(conn, schema=schema)] == [
            prepare_observation(event).record_sha256 for event in events
        ]


@pytest.mark.parametrize(
    "old", [{"ts": "2026-07-21x12:00:00Z"}, {"created_at": "2026-07-21T12:00Z"},
            {"id": f"ad:{1:026d}\n"}], ids=["ts", "created_at", "id"],
)
def test_old_spellings_are_refused_centrally_but_keep_their_receipt(
    postgres_dsn: str, monkeypatch, old: dict[str, str]
) -> None:
    schema = _schema("audit_old_form")
    _migrate_current(postgres_dsn, schema)
    event = _event_with({}, **old)
    assert prepare_observation(event).record_sha256
    with _connect(postgres_dsn, RUNTIME_ROLE) as conn:
        with pytest.raises(IngestUnstorableError, match="old timestamp or event id form"):
            ingest_observation(conn, event, schema=schema)
        assert list_observations(conn, schema=schema) == []
        # Admitted by an earlier release: the retry still gets the original receipt.
        with monkeypatch.context() as earlier:
            anything = re.compile("")
            earlier.setattr(central, "TIMESTAMP_RE", anything)
            earlier.setattr(central, "EVENT_ID_RE", anything)
            receipt = ingest_observation(conn, event, schema=schema)
        again = ingest_observation(conn, event, schema=schema)
        assert again.duplicate and again.receipt_id == receipt.receipt_id


CANARY = "FAKE-CREDENTIAL-planted-by-a-test"
CONTEXT_FIELDS = ("repo_id", "repo_root", "artifacts_root", "published_from", "resolution_source")
KEY = SimpleNamespace(idempotency_key="k")


def test_a_decision_and_its_context_pass_the_adapter_without_widening_a_read(
    postgres_dsn: str,
) -> None:
    schema = _schema("audit_adapter_decision")
    _migrate_current(postgres_dsn, schema)
    adapter = _adapter(postgres_dsn, schema)
    stream_id = str(uuid4())
    events = [
        {
            **_event(origin_stream_id=stream_id, origin_seq=seq, number=50 + seq, record_class=kind),
            "resolved_context": {field: CANARY for field in CONTEXT_FIELDS},
        }
        for seq, kind in ((1, "observation"), (2, "decision"))
    ]
    receipts = [adapter.submit_observation({"observation": event}, KEY) for event in events]
    results = {
        "ReceiptResult": adapter.lookup_receipt({"event_id": events[1]["id"]}, None),
        "ObservationPage": adapter.read_observations({}, None),
        "StreamStatus": adapter.stream_status({"origin_stream_id": stream_id}, None),
        "Compatibility": adapter.schema_compatibility({}, None),
    }
    for receipt in receipts:
        contract.check("SubmitResult", receipt)
    for name, result in results.items():
        contract.check(name, result)
    page = results["ObservationPage"]["observations"]
    assert [row["record_class"] for row in page] == ["observation", "decision"]
    # The context can name paths and sessions. It is accepted and then left behind.
    assert not any("resolved_context" in row for row in page)
    assert CANARY not in json.dumps([receipts, results])
    with _connect(postgres_dsn, RUNTIME_ROLE) as conn, conn.cursor() as cur:
        cur.execute(f'SELECT to_jsonb(o)::text AS row FROM "{schema}".ingest_observation o')
        assert CANARY not in "".join(row["row"] for row in cur.fetchall())


def test_a_record_of_another_workspace_reaches_no_result_or_error(postgres_dsn: str) -> None:
    """One schema for each workspace is the boundary; see docs/contracts/evidence-contract.md."""
    theirs, ours = _schema("audit_theirs"), _schema("audit_ours")
    _migrate_current(postgres_dsn, theirs)
    _migrate_current(postgres_dsn, ours)
    stream_id = str(uuid4())
    event = _event(origin_stream_id=stream_id, origin_seq=1, number=60, summary=CANARY)
    receipt = _adapter(postgres_dsn, theirs).submit_observation({"observation": event}, KEY)["receipt"]
    adapter = _adapter(postgres_dsn, ours)

    seen = [
        adapter.lookup_receipt({"receipt_id": receipt["receipt_id"]}, None),
        adapter.lookup_receipt({"event_id": event["id"]}, None),
        adapter.read_observations({}, None),
        adapter.read_observations({"origin_stream_id": stream_id}, None),
        adapter.stream_status({"origin_stream_id": stream_id}, None),
    ]
    assert seen[0] == seen[1] == {"receipt": None, "state": "unknown"}
    assert seen[2] == {"observations": [], "watermark": 0, "missing_observations": "unknown"}
    assert seen[4]["state"] == "unknown"
    assert receipt["receipt_id"] not in json.dumps(seen) and CANARY not in json.dumps(seen)
    # The same event id with other content is a conflict only where the first one is stored.
    other = _event(origin_stream_id=stream_id, origin_seq=1, number=60, summary="other")
    assert not adapter.submit_observation({"observation": other}, KEY)["receipt"]["duplicate"]
    with pytest.raises(AdapterRejected) as conflict:
        adapter.submit_observation({"observation": event}, KEY)
    trace = "".join(traceback.format_exception(conflict.value))
    assert conflict.value.code == "audit-observation-conflict" and CANARY not in trace


def test_a_revoked_reader_gets_no_content(postgres_dsn: str) -> None:
    schema = _schema("audit_revoked")
    _migrate_current(postgres_dsn, schema)
    stream_id = str(uuid4())
    event = _event(origin_stream_id=stream_id, origin_seq=1, number=70, summary=CANARY)
    adapter = _adapter(postgres_dsn, schema)
    adapter.submit_observation({"observation": event}, KEY)
    with _connect(postgres_dsn, MIGRATION_ROLE) as conn:
        migrate(conn, schema=schema, migration_role=MIGRATION_ROLE, runtime_role=ROTATED_RUNTIME_ROLE)
    for call, arguments in (
        (adapter.lookup_receipt, {"event_id": event["id"]}),
        (adapter.read_observations, {}),
        (adapter.stream_status, {"origin_stream_id": stream_id}),
        (adapter.submit_observation, {"observation": event}),
    ):
        with pytest.raises(AdapterRejected) as refused:
            call(arguments, KEY)
        assert refused.value.http_status == 503
        trace = "".join(traceback.format_exception(refused.value))
        assert CANARY not in trace and "permission denied" not in trace


def test_a_submission_whose_commit_answer_is_lost_can_be_sent_again(postgres_dsn: str) -> None:
    schema = _schema("audit_lost_answer")
    _migrate_current(postgres_dsn, schema)
    adapter = _adapter(postgres_dsn, schema)

    @contextmanager
    def loses_the_answer() -> Iterator[Any]:
        with adapter.connection_factory() as conn:
            yield conn
        raise psycopg.OperationalError(CANARY)

    stream_id = str(uuid4())
    event = _event(origin_stream_id=stream_id, origin_seq=1, number=80)
    with pytest.raises(AdapterRejected) as refused:
        replace(adapter, connection_factory=loses_the_answer).submit_observation({"observation": event}, KEY)
    assert (refused.value.code, refused.value.http_status) == ("audit-database-unavailable", 503)
    assert "may have been stored" in str(refused.value) and CANARY not in str(refused.value)
    assert adapter.stream_status({"origin_stream_id": stream_id}, None)["state"] == "received"
    assert adapter.submit_observation({"observation": event}, KEY)["receipt"]["duplicate"]
    assert len(adapter.read_observations({}, None)["observations"]) == 1


def test_a_request_the_database_cannot_read_is_not_called_an_outage(postgres_dsn: str) -> None:
    schema = _schema("audit_odd_requests")
    _migrate_current(postgres_dsn, schema)
    stream_id = str(uuid4())
    event = _event(origin_stream_id=stream_id, origin_seq=1, number=81)
    adapter = _adapter(postgres_dsn, schema)
    receipt = adapter.submit_observation({"observation": event}, KEY)["receipt"]

    with pytest.raises(AdapterRejected) as refused:
        adapter.read_observations({"event_type": "a\0b"}, None)
    assert (refused.value.code, refused.value.http_status) == ("audit-read-invalid", 422)
    assert len(adapter.read_observations({"event_type": None, "origin_stream_id": None}, None)["observations"]) == 1

    # The digest covers the spelling, so one that cannot be stored is refused, not rewritten.
    # Reading such a record still gives its digest.
    for number, (spelled, stored) in enumerate(
        (("{{{}}}", True), ("urn:uuid:{}", False), ("{{{}", False), ("{}}}", False), ("-{}", False)), start=82
    ):
        event = _event(origin_stream_id=spelled.format(uuid4()), origin_seq=1, number=number)
        assert prepare_observation(event).record_sha256
        if stored:
            assert adapter.submit_observation({"observation": event}, KEY)["receipt"]["origin_seq"] == 1
            continue
        with pytest.raises(AdapterRejected) as refused:
            adapter.submit_observation({"observation": event}, KEY)
        assert (refused.value.code, refused.value.http_status) == ("audit-observation-invalid", 422)
    for spelled in ("urn:uuid:{}", "{{{}}}"):
        same = spelled.format(stream_id)
        assert adapter.stream_status({"origin_stream_id": same}, None)["state"] == "received"
        assert len(adapter.read_observations({"origin_stream_id": same}, None)["observations"]) == 1
        found = adapter.lookup_receipt({"receipt_id": spelled.format(receipt["receipt_id"])}, None)
        assert found["state"] == "received"
