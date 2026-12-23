"""Rebuild and import interrupted by a real SIGKILL, on a real filesystem."""
from __future__ import annotations

import hashlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from auditctl import db
from auditctl.cli import cli

# Runs the CLI and kills its own process immediately before or after the N-th call of
# one step. Nothing in the process gets to clean up.
KILL_AT = """
import os, signal, sys
from auditctl import db
from auditctl.cli import cli
owner, name, moment, count = sys.argv[1:5]
target = {"db": db, "os": os}[owner]
original, calls = getattr(target, name), 0
def step(*args, **kwargs):
    global calls
    calls += 1
    if calls == int(count) and moment == "before":
        os.kill(os.getpid(), signal.SIGKILL)
    result = original(*args, **kwargs)
    if calls == int(count):
        os.kill(os.getpid(), signal.SIGKILL)
    return result
setattr(target, name, step)
cli(args=sys.argv[5:])
"""

# Commits one row that no shard carries, then dies with it only in the WAL.
KILLED_INDEX_ONLY_WRITER = """
import os, signal
from pathlib import Path
from auditctl import db
conn = db.connect(Path(os.environ["AUDITCTL_DB"]))
db.insert_event(conn, {
    "id": "ad:00000000000000000000000009", "ts": "2026-07-21T12:00:00Z",
    "type": "t", "actor": "a", "summary": "index only", "detail": None,
    "refs": [], "source": "index-only-publisher", "metadata": {},
    "created_at": "2026-07-21T12:00:01Z",
})
conn.commit()
os.kill(os.getpid(), signal.SIGKILL)
"""


@pytest.fixture
def ledger(repo_root: Path) -> tuple[Path, Path]:
    for number in range(3):
        result = CliRunner().invoke(
            cli,
            ["add", "--type", "t", "--actor", "a", "--summary", f"event {number}",
             "--ts", "2026-07-21T12:00:00Z"],
        )
        assert result.exit_code == 0, result.output
    return (
        repo_root / ".auditctl" / "auditctl.db",
        repo_root / "_artifacts" / "example-repo" / "audit",
    )


def _run_killed(code: str, *args: str) -> None:
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    process = subprocess.run(
        [sys.executable, "-c", code, *args], env=env, capture_output=True, text=True, timeout=60
    )
    assert process.returncode == -signal.SIGKILL, process.stderr


def _state(path: Path) -> tuple[list[dict], tuple | None]:
    conn = db.connect(path)
    try:
        cursor = conn.execute(
            "SELECT origin_stream_id, next_origin_seq FROM producer_stream"
        ).fetchone()
        rows = db.query_events(conn, limit=None, ascending=True)
        return rows, tuple(cursor) if cursor else None
    finally:
        conn.close()


def _sources(shards: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in shards.iterdir()}


@pytest.mark.parametrize(
    "step",
    [
        ("db", "insert_event_ignore", "after", "2"),
        ("db", "import_events", "after", "1"),
        ("os", "link", "before", "1"),
        ("os", "link", "after", "1"),
        ("os", "replace", "before", "1"),
        ("os", "replace", "after", "1"),
    ],
    ids="-".join,
)
def test_killed_replace_leaves_a_whole_ledger_and_retry_converges(ledger, step) -> None:
    path, shards = ledger
    expected, sources = _state(path), _sources(shards)
    argv = ["rebuild", "--from-ndjson", str(shards), "--replace"]

    _run_killed(KILL_AT, *step, *argv)

    # A reader between the kill and the retry never sees an absent or partial ledger.
    assert path.exists()
    assert _state(path) == expected
    for _ in range(2):
        retry = CliRunner().invoke(cli, argv)
        assert retry.exit_code == 0, retry.output
        assert _state(path) == expected
    assert _sources(shards) == sources


@pytest.mark.parametrize(
    "step",
    [("db", "insert_event_ignore", "after", "2"), ("db", "import_events", "after", "1")],
    ids="-".join,
)
def test_killed_import_is_all_or_nothing_and_retry_converges(ledger, step) -> None:
    path, shards = ledger
    expected, sources = _state(path), _sources(shards)
    path.unlink()

    _run_killed(KILL_AT, *step, "rebuild", "--from-ndjson", str(shards))

    rows, _ = _state(path)
    assert rows in ([], expected[0])
    for _ in range(2):
        retry = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(shards)])
        assert retry.exit_code == 0, retry.output
        assert _state(path) == expected
    assert _sources(shards) == sources


def test_rows_left_in_a_killed_writers_wal_count_as_index_only(ledger) -> None:
    path, shards = ledger
    _run_killed(KILLED_INDEX_ONLY_WRITER)
    assert path.with_name(path.name + "-wal").stat().st_size > 0
    argv = ["rebuild", "--from-ndjson", str(shards), "--replace"]

    refused = CliRunner().invoke(cli, argv)
    assert refused.exit_code != 0
    assert "index_only_events" in refused.output
    assert len(_state(path)[0]) == 4


def test_backup_keeps_wal_rows_whose_loss_was_accepted(ledger) -> None:
    path, shards = ledger
    _run_killed(KILLED_INDEX_ONLY_WRITER)

    accepted = CliRunner().invoke(
        cli, ["rebuild", "--from-ndjson", str(shards), "--replace", "--allow-index-only"]
    )
    assert accepted.exit_code == 0, accepted.output
    assert len(_state(path)[0]) == 3
    [backup] = path.parent.glob("auditctl.db.bak-*")
    conn = sqlite3.connect(f"file:{backup}?mode=ro&immutable=1", uri=True)
    try:
        assert conn.execute("SELECT count(*) FROM audit_event").fetchone() == (4,)
    finally:
        conn.close()


def test_replace_refuses_while_another_connection_holds_the_ledger(ledger) -> None:
    path, shards = ledger
    expected = _state(path)
    holder = db.connect(path)
    holder.execute("BEGIN")
    holder.execute("SELECT count(*) FROM audit_event").fetchone()
    try:
        result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(shards), "--replace"])
        assert result.exit_code != 0
        assert "rebuild rejected [destination_busy]" in result.output
    finally:
        holder.close()
    assert _state(path) == expected
    assert not list(path.parent.glob("*.bak-*")) and not list(path.parent.glob("*.rebuild-*"))


def test_repeated_backups_never_overwrite_each_other(ledger, monkeypatch) -> None:
    path, shards = ledger
    monkeypatch.setattr("auditctl.cli._now", lambda: "2026-07-21T12:00:00Z")
    for _ in range(2):
        result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(shards), "--replace"])
        assert result.exit_code == 0, result.output
    assert len(list(path.parent.glob("auditctl.db.bak-*"))) == 2


@pytest.mark.parametrize("missing", ["first", "middle"])
def test_missing_shard_refuses_rebuild_instead_of_claiming_coverage(
    repo_root: Path, tmp_path: Path, missing: str
) -> None:
    for day in ("21", "22", "23"):
        result = CliRunner().invoke(
            cli,
            ["add", "--type", "t", "--actor", "a", "--summary", day,
             "--ts", f"2026-07-{day}T12:00:00Z"],
        )
        assert result.exit_code == 0, result.output
    shards = repo_root / "_artifacts" / "example-repo" / "audit"
    lost = {"first": "21", "middle": "22"}[missing]
    (shards / f"events-2026-07-{lost}.ndjson").rename(tmp_path / "lost.ndjson")
    path = repo_root / ".auditctl" / "auditctl.db"

    # With the old index present the loss is named; without it the hole still refuses.
    result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(shards), "--replace"])
    assert result.exit_code != 0
    path.unlink()
    result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(shards)])
    assert result.exit_code != 0
    assert "rebuild rejected [origin_discontinuity]" in result.output
    assert not path.exists()
    status = CliRunner().invoke(cli, ["status", "--json"])
    assert json.loads(status.output)["drift"]["state"] == "mismatch"
