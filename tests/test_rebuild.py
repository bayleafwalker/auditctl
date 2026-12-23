from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from click.testing import CliRunner

from auditctl import db
from auditctl.cli import cli
from auditctl.validation import validate_event_object, with_observation_envelope


def test_rebuild_from_directory_round_trips(repo_root: Path, tmp_path: Path) -> None:
    runner = CliRunner()
    add = runner.invoke(
        cli,
        [
            "add",
            "--type",
            "decision",
            "--actor",
            "tester",
            "--summary",
            "Keep shards",
            "--ts",
            "2026-04-26T10:00:00Z",
        ],
    )
    assert add.exit_code == 0, add.output
    shard_dir = repo_root / "_artifacts" / "example-repo" / "audit"

    (repo_root / ".auditctl" / "auditctl.db").unlink()
    rebuild = runner.invoke(cli, ["rebuild", "--from-ndjson", str(shard_dir), "--replace"])
    assert rebuild.exit_code == 0, rebuild.output
    assert "1 imported" in rebuild.output

    listed = runner.invoke(cli, ["list", "--json"])
    assert listed.exit_code == 0, listed.output
    rebuilt_event = json.loads(listed.output)[0]
    assert rebuilt_event["summary"] == "Keep shards"
    assert rebuilt_event["origin_seq"] == 1

    next_add = runner.invoke(
        cli,
        [
            "add",
            "--type",
            "decision",
            "--actor",
            "tester",
            "--summary",
            "Continue stream",
            "--ts",
            "2026-04-26T10:00:02Z",
        ],
    )
    assert next_add.exit_code == 0, next_add.output
    events = [json.loads(line) for line in next(shard_dir.glob("events-*.ndjson")).read_text().splitlines()]
    assert [event["origin_seq"] for event in events] == [1, 2]
    assert len({event["origin_stream_id"] for event in events}) == 1


def test_rebuild_duplicate_lines_are_ignored(repo_root: Path, tmp_path: Path) -> None:
    shard = tmp_path / "events-2026-04-26.ndjson"
    event = {
        "id": "ad:01HWXYZ0000000000000000000",
        "ts": "2026-04-26T10:00:00Z",
        "type": "decision",
        "actor": "tester",
        "summary": "Duplicate",
        "detail": None,
        "refs": [],
        "source": "test",
        "metadata": {},
        "created_at": "2026-04-26T10:00:01Z",
    }
    shard.write_text(json.dumps(event) + "\n" + json.dumps(event) + "\n")
    result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(shard)])
    assert result.exit_code == 0, result.output
    assert "1 imported, 1 skipped" in result.output


def test_rebuild_dry_run_does_not_write(repo_root: Path, tmp_path: Path) -> None:
    shard = tmp_path / "events-2026-04-26.ndjson"
    event = {
        "id": "ad:01HWXYZ0000000000000000000",
        "ts": "2026-04-26T10:00:00Z",
        "type": "decision",
        "actor": "tester",
        "summary": "Dry",
        "detail": None,
        "refs": [],
        "source": "test",
        "metadata": {},
        "created_at": "2026-04-26T10:00:01Z",
    }
    shard.write_text(json.dumps(event) + "\n")
    result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(shard), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "Validated 1 shard" in result.output
    assert not (repo_root / ".auditctl" / "auditctl.db").exists()


def _base_event(*, event_id: str = "ad:01HWXYZ0000000000000000000") -> dict[str, object]:
    return {
        "id": event_id,
        "ts": "2026-04-26T10:00:00Z",
        "type": "decision",
        "actor": "tester",
        "summary": "Imported record",
        "detail": None,
        "refs": [],
        "source": "test",
        "metadata": {},
        "created_at": "2026-04-26T10:00:01Z",
    }


def _tree_bytes(root: Path) -> dict[Path, bytes]:
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


@pytest.mark.parametrize(
    "case, expected_code",
    [
        ("malformed_envelope", "malformed_envelope"),
        ("unsupported_schema", "unsupported_schema"),
        ("unsupported_class", "unsupported_record_class"),
        ("incompatible_duplicate", "incompatible_duplicate_identity"),
        ("origin_discontinuity", "origin_discontinuity"),
        ("corrupt_shard", "corrupt_shard"),
        ("missing_shard", "missing_shard"),
    ],
)
def test_rebuild_rejects_whole_batch_without_mutating_ledger_or_sources(
    repo_root: Path, tmp_path: Path, case: str, expected_code: str
) -> None:
    runner = CliRunner()
    seeded = runner.invoke(
        cli,
        [
            "add",
            "--type",
            "decision",
            "--actor",
            "tester",
            "--summary",
            "Seed ledger",
            "--ts",
            "2026-04-26T09:00:00Z",
        ],
    )
    assert seeded.exit_code == 0, seeded.output
    db_path = repo_root / ".auditctl" / "auditctl.db"
    audit_root = repo_root / "_artifacts" / "example-repo" / "audit"
    source = tmp_path / "events-2026-04-26.ndjson"
    persisted = json.loads(next(audit_root.glob("events-*.ndjson")).read_text().splitlines()[0])

    if case == "corrupt_shard":
        source.write_text('{"id":')
    elif case == "missing_shard":
        source = tmp_path / "missing.ndjson"
    else:
        candidate = _base_event(event_id="ad:01HWXYZ0000000000000000001")
        if case == "malformed_envelope":
            candidate["schema_version"] = 1
        elif case == "unsupported_schema":
            candidate = with_observation_envelope(
                candidate,
                origin_stream_id=persisted["origin_stream_id"],
                origin_seq=2,
            )
            candidate["schema_version"] = 99
        elif case == "unsupported_class":
            candidate = with_observation_envelope(
                candidate,
                origin_stream_id=persisted["origin_stream_id"],
                origin_seq=2,
            )
            candidate["record_class"] = "unknown"
        elif case == "incompatible_duplicate":
            conflicting = _base_event(event_id=candidate["id"])
            conflicting["summary"] = "Same ID, different payload"
            source.write_text(json.dumps(candidate) + "\n" + json.dumps(conflicting) + "\n")
            candidate = None
        elif case == "origin_discontinuity":
            candidate = with_observation_envelope(
                candidate,
                origin_stream_id=persisted["origin_stream_id"],
                origin_seq=3,
            )
        if candidate is not None:
            source.write_text(json.dumps(candidate) + "\n")

    before_db = db_path.read_bytes()
    before_sources = _tree_bytes(tmp_path)
    result = runner.invoke(cli, ["rebuild", "--from-ndjson", str(source), "--replace"])

    assert result.exit_code != 0
    assert f"rebuild rejected [{expected_code}]" in result.output
    assert db_path.read_bytes() == before_db
    assert _tree_bytes(tmp_path) == before_sources
    conn = db.connect(db_path)
    try:
        assert len(db.query_events(conn, limit=None)) == 1
        stream = conn.execute(
            "SELECT origin_stream_id, next_origin_seq FROM producer_stream WHERE singleton = 1"
        ).fetchone()
        assert stream["origin_stream_id"] == persisted["origin_stream_id"]
        assert stream["next_origin_seq"] == 2
    finally:
        conn.close()


def test_rebuild_refuses_to_drop_events_the_shards_do_not_carry(
    repo_root: Path, tmp_path: Path
) -> None:
    """Shards are authoritative, so a rebuild that would lose rows must stop.

    Measured on 2026-08-28 in the agentops ledger: the index held 493 events
    and its shards 468.  The 25-event difference survived a ledger retirement
    that carried rows into the new index without their shard lines, and
    ``rebuild --dry-run`` still reported "Validated 7 shard(s): 468 event(s)"
    -- a green gate over silent data loss.  The batch validation cannot see
    this: it only inspects the ids the batch itself names.
    """

    runner = CliRunner()
    for index, summary in enumerate(("Kept", "Lost"), start=1):
        added = runner.invoke(
            cli,
            [
                "add",
                "--type", "decision",
                "--actor", "tester",
                "--summary", summary,
                "--ts", f"2026-04-26T10:00:0{index}Z",
            ],
        )
        assert added.exit_code == 0, added.output

    shard_dir = repo_root / "_artifacts" / "example-repo" / "audit"
    shard = next(shard_dir.glob("events-*.ndjson"))
    lines = shard.read_text().splitlines()
    assert len(lines) == 2
    # Drop the second event from the shard, keeping it in the index: exactly
    # the shape a lost or unwritten shard leaves behind.
    shard.write_text(lines[0] + "\n")

    rejected = runner.invoke(cli, ["rebuild", "--from-ndjson", str(shard_dir), "--dry-run"])
    assert rejected.exit_code != 0
    assert "index_only_events" in rejected.output
    assert "1 event(s) that no shard carries" in rejected.output

    accepted = runner.invoke(
        cli,
        ["rebuild", "--from-ndjson", str(shard_dir), "--dry-run", "--allow-index-only"],
    )
    assert accepted.exit_code == 0, accepted.output
    assert "1 index-only event(s) will be lost" in accepted.output


def test_rebuild_reports_full_coverage_without_the_override(
    repo_root: Path, tmp_path: Path
) -> None:
    runner = CliRunner()
    added = runner.invoke(
        cli,
        [
            "add",
            "--type", "decision",
            "--actor", "tester",
            "--summary", "Covered",
            "--ts", "2026-04-26T10:00:00Z",
        ],
    )
    assert added.exit_code == 0, added.output
    shard_dir = repo_root / "_artifacts" / "example-repo" / "audit"

    result = runner.invoke(cli, ["rebuild", "--from-ndjson", str(shard_dir), "--dry-run"])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == "Validated 1 shard(s): 1 event(s)."


def test_allow_index_only_permits_the_gap_those_events_left(repo_root: Path) -> None:
    """The flag must not promise something the validator then refuses.

    `--allow-index-only` accepts that index-only events are lost. Those events hold
    origin_seq numbers, allocated at add time, that no shard carries -- so accepting
    the loss necessarily accepts a hole in the sequence. Rejecting the hole made the
    flag unusable with --replace, and permanently so: the numbers are gone, and no
    later append can reclaim them. Measured on the real agentops store 2026-08-29:
    588 shard events spanning origin_seq 1-624, 36 holes, unrebuildable since 08-26.
    """
    runner = CliRunner()
    for n in range(3):
        assert runner.invoke(cli, ["add", "--type", "decision", "--actor", "t",
                                   "--summary", f"kept {n}",
                                   "--ts", "2026-04-26T10:00:00Z"]).exit_code == 0
    shard = repo_root / "_artifacts" / "example-repo" / "audit" / "events-2026-04-26.ndjson"
    kept = shard.read_text(encoding="utf-8").splitlines()

    # Add one more, then remove only that line from the shard: an event that is
    # indexed but carried by no shard, exactly as a split write leaves things.
    assert runner.invoke(cli, ["add", "--type", "decision", "--actor", "t",
                               "--summary", "indexed only",
                               "--ts", "2026-04-26T10:00:00Z"]).exit_code == 0
    assert runner.invoke(cli, ["add", "--type", "decision", "--actor", "t",
                               "--summary", "after the hole",
                               "--ts", "2026-04-26T10:00:00Z"]).exit_code == 0
    lines = shard.read_text(encoding="utf-8").splitlines()
    shard.write_text("\n".join(kept + [lines[-1]]) + "\n", encoding="utf-8")

    without = runner.invoke(cli, ["rebuild", "--from-ndjson", str(shard.parent), "--replace"])
    assert without.exit_code != 0, "an unaccepted hole must still be a discontinuity"

    accepted = runner.invoke(
        cli, ["rebuild", "--from-ndjson", str(shard.parent), "--replace", "--allow-index-only"]
    )
    assert accepted.exit_code == 0, accepted.output
    assert "index-only" in accepted.output


def test_an_unaccepted_hole_is_still_a_discontinuity(repo_root: Path) -> None:
    """Only the accepted sequence numbers are skipped, never an arbitrary gap."""
    runner = CliRunner()
    for n in range(3):
        assert runner.invoke(cli, ["add", "--type", "decision", "--actor", "t",
                                   "--summary", f"e{n}",
                                   "--ts", "2026-04-26T10:00:00Z"]).exit_code == 0
    shard = repo_root / "_artifacts" / "example-repo" / "audit" / "events-2026-04-26.ndjson"
    lines = shard.read_text(encoding="utf-8").splitlines()
    # Drop a middle line *and* its index row, so it is not index-only -- just missing.
    shard.write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")
    import sqlite3
    conn = sqlite3.connect(repo_root / ".auditctl" / "auditctl.db")
    conn.execute("DELETE FROM audit_event WHERE summary = 'e1'")
    conn.commit(); conn.close()

    result = runner.invoke(
        cli, ["rebuild", "--from-ndjson", str(shard.parent), "--replace", "--allow-index-only"]
    )
    assert result.exit_code != 0
    assert "origin_discontinuity" in result.output


@pytest.mark.parametrize("altered", [True, 1.0], ids=["true-for-1", "1.0-for-1"])
def test_rebuild_rejects_a_payload_that_only_compares_equal_in_python(
    repo_root: Path, tmp_path: Path, altered: object
) -> None:
    event = with_observation_envelope(
        {**_base_event(event_id="ad:01HWXYZ0000000000000000001"), "metadata": {"n": 1}},
        origin_stream_id="40b89732-b2c7-4f60-98c2-199a960c2a20",
        origin_seq=1,
        record_class="decision",
    )
    event["payload"] = {**event["payload"], "metadata": {"n": altered}}
    source = tmp_path / "events-2026-04-26.ndjson"
    source.write_text(json.dumps(event) + "\n")
    result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(source)])
    assert result.exit_code != 0
    assert "rebuild rejected [malformed_envelope]" in result.output


# Each was admitted by release 0.2.0, and a shard line cannot be repaired.
OLD_FORMS = {
    "no-seconds": {"ts": "2026-04-26T12:00Z"},
    "space": {"ts": "2026-04-26 12:00:00Z"},
    "other-separator": {"ts": "2026-04-26x12:00:00Z"},
    "basic": {"ts": "20260426T120000Z"},
    "date-only": {"ts": "2026-04-26Z"},
    "comma-fraction": {"ts": "2026-04-26T12:00:00,5Z"},
    "created-at": {"created_at": "2026-04-26T12:00Z"},
    "id-newline": {"id": "ad:01HWXYZ0000000000000000001\n"},
}


@pytest.mark.parametrize("enveloped", [False, True], ids=["legacy", "enveloped"])
@pytest.mark.parametrize("old", OLD_FORMS.values(), ids=OLD_FORMS)
def test_old_record_forms_stay_readable_and_do_not_block_new_events(
    repo_root: Path, old: dict[str, str], enveloped: bool
) -> None:
    record = {**_base_event(event_id="ad:01HWXYZ0000000000000000001"), **old}
    if enveloped:
        record = with_observation_envelope(
            record, origin_stream_id="40b89732-b2c7-4f60-98c2-199a960c2a20", origin_seq=1
        )
    shards = repo_root / "_artifacts" / "example-repo" / "audit"
    shards.mkdir(parents=True)
    shard = shards / "events-2026-04-26.ndjson"
    line = json.dumps(record).encode() + b"\n"
    shard.write_bytes(line)
    runner = CliRunner()
    add = ["add", "--type", "t", "--actor", "a", "--summary", "new", "--ts", "2026-04-27T09:00:00Z"]

    added = runner.invoke(cli, add)
    assert added.exit_code == 0, added.output
    for extra in ([], ["--replace"]):
        rebuilt = runner.invoke(cli, ["rebuild", "--from-ndjson", str(shards), *extra])
        assert rebuilt.exit_code == 0, rebuilt.output
    status = runner.invoke(cli, ["status", "--json"])
    assert status.exit_code == 0, status.output
    conn = db.connect(repo_root / ".auditctl" / "auditctl.db")
    try:
        stored = {row["summary"]: row for row in db.query_events(conn, limit=None)}
    finally:
        conn.close()
    assert stored["Imported record"] == record
    assert stored["new"]["origin_seq"] == (2 if enveloped else 1)
    assert shard.read_bytes() == line


@pytest.mark.parametrize("option", ["--ts", "--since", "--until"])
def test_old_timestamp_forms_are_refused_for_new_input(repo_root: Path, option: str) -> None:
    argv = {
        "--ts": ["add", "--type", "t", "--actor", "a", "--summary", "s"],
        "--since": ["list"],
        "--until": ["list"],
    }[option]
    result = CliRunner().invoke(cli, [*argv, option, "2026-04-26T12:00Z"])
    assert result.exit_code != 0
    assert "expected YYYY-MM-DDTHH:MM:SS" in result.output


def test_an_unreadable_line_is_located_without_being_quoted(repo_root: Path) -> None:
    runner = CliRunner()
    add = ["add", "--type", "t", "--actor", "a", "--summary", "s", "--ts", "2026-04-26T09:00:00Z"]
    assert runner.invoke(cli, add).exit_code == 0
    shards = repo_root / "_artifacts" / "example-repo" / "audit"
    shard = shards / "events-2026-04-26.ndjson"
    with shard.open("a") as handle:
        handle.write("\n" + json.dumps({**_base_event(), "ts": "FAKE-CREDENTIAL"}) + "\n")
    for argv in (add, ["rebuild", "--from-ndjson", str(shards)]):
        result = runner.invoke(cli, argv)
        assert result.exit_code != 0
        assert f"{shard}, line 3" in result.output
        assert "FAKE-CREDENTIAL" not in result.output


def test_a_damaged_ledger_can_be_moved_aside_as_the_error_says(
    repo_root: Path, tmp_path: Path
) -> None:
    runner = CliRunner()
    add = ["add", "--type", "t", "--actor", "a", "--summary", "s", "--ts", "2026-04-26T09:00:00Z"]
    assert runner.invoke(cli, add).exit_code == 0
    ledger = repo_root / ".auditctl" / "auditctl.db"
    conn = db.connect(ledger)
    page = conn.execute(
        "SELECT rootpage FROM sqlite_master WHERE name = 'idx_audit_event_source_ts'"
    ).fetchone()[0]
    size = conn.execute("PRAGMA page_size").fetchone()[0]
    conn.close()
    damaged = bytearray(ledger.read_bytes())
    damaged[(page - 1) * size : (page - 1) * size + 200] = b"\xff" * 200
    ledger.write_bytes(damaged)
    argv = ["rebuild", "--from-ndjson", str(repo_root / "_artifacts/example-repo/audit"), "--replace"]

    refused = runner.invoke(cli, argv)
    assert refused.exit_code != 0
    assert "rebuild rejected [destination_unwritable]" in refused.output
    assert "move it and any -wal and -shm files" in refused.output

    aside = tmp_path / "aside"
    aside.mkdir()
    for path in ledger.parent.glob("auditctl.db*"):
        path.rename(aside / path.name)
    rebuilt = runner.invoke(cli, argv)
    assert rebuilt.exit_code == 0, rebuilt.output
    assert "1 imported" in rebuilt.output
