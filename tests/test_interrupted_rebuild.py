"""Rebuild and import interrupted by a real SIGKILL, on a real filesystem."""
from __future__ import annotations

import hashlib
import json
import os
import signal
import sqlite3
import stat
import subprocess
import sys
import time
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
        ("os", "link", "before", "1"),
        ("os", "link", "after", "1"),
        ("db", "_write_backup", "after", "1"),
        ("db", "_import_in_transaction", "before", "1"),
        ("db", "_import_in_transaction", "after", "1"),
        ("db", "replace_events", "after", "1"),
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


# Opens the ledger, waits to be told, then commits one row the shards lack.
LATE_WRITER = """
import sys
from pathlib import Path
from auditctl import db
conn = db.connect(Path(sys.argv[1]))
print("open", flush=True)
sys.stdin.readline()
db.import_events(conn, [{
    "id": "ad:00000000000000000000000008", "ts": "2026-07-21T12:00:00Z",
    "type": "t", "actor": "a", "summary": "late", "detail": None, "refs": [],
    "source": "late-writer", "metadata": {}, "created_at": "2026-07-21T12:00:01Z",
}])
conn.close()
"""


@pytest.mark.parametrize("moment", ["during-the-backup", "after-the-old-rows-are-gone"])
def test_a_writer_arriving_mid_replace_commits_after_it(ledger, monkeypatch, moment) -> None:
    path, shards = ledger
    expected, _ = _state(path)
    writers = []
    step = {"during-the-backup": "_write_backup",
            "after-the-old-rows-are-gone": "_import_in_transaction"}[moment]
    original = getattr(db, step)

    def with_writer(*args, **kwargs):
        writer = subprocess.Popen(
            [sys.executable, "-c", LATE_WRITER, str(path)],
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        writers.append(writer)
        assert writer.stdout.readline() == "open\n"
        writer.stdin.write("go\n")
        writer.stdin.flush()
        time.sleep(0.5)  # Long enough to commit, if nothing held it back.
        assert writer.poll() is None, "the writer was not held back"
        return original(*args, **kwargs)

    monkeypatch.setattr(db, step, with_writer)
    try:
        result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(shards), "--replace"])
        assert result.exit_code == 0, result.output
        [writer] = writers
        output, _ = writer.communicate(timeout=30)
        assert writer.returncode == 0, output
    finally:
        for writer in writers:
            writer.kill()
            writer.wait()
    rows, _ = _state(path)
    assert [row["summary"] for row in rows if row["source"] == "late-writer"] == ["late"]
    assert [row for row in rows if row["source"] != "late-writer"] == expected
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    finally:
        conn.close()


def test_an_event_committed_after_the_preflight_stops_the_replace(ledger, monkeypatch) -> None:
    path, shards = ledger
    original = db.replace_events

    def after_a_writer(*args, **kwargs):
        _run_killed(KILLED_INDEX_ONLY_WRITER)
        return original(*args, **kwargs)

    monkeypatch.setattr(db, "replace_events", after_a_writer)
    result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(shards), "--replace"])
    assert result.exit_code != 0
    assert "rebuild rejected [destination_changed]" in result.output
    assert len(_state(path)[0]) == 4
    assert not list(path.parent.glob("*.bak-*"))


def test_replace_works_beside_a_reader_and_refuses_beside_a_stuck_writer(ledger) -> None:
    path, shards = ledger
    expected = _state(path)
    argv = ["rebuild", "--from-ndjson", str(shards), "--replace"]
    other = db.connect(path)
    try:
        other.execute("BEGIN")
        assert other.execute("SELECT count(*) FROM audit_event").fetchone()[0] == 3
        result = CliRunner().invoke(cli, argv)
        assert result.exit_code == 0, result.output
        assert other.execute("SELECT count(*) FROM audit_event").fetchone()[0] == 3
        other.rollback()
        other.execute("BEGIN IMMEDIATE")
        result = CliRunner().invoke(cli, argv)
        assert result.exit_code != 0
        assert "rebuild rejected [destination_busy]" in result.output
    finally:
        other.close()
    assert _state(path) == expected
    assert not list(path.parent.glob("*.partial-*"))


def test_a_symlinked_ledger_is_followed(ledger, repo_root: Path) -> None:
    link, shards = ledger
    # Inside the repository, because the ledger path also names the repository.
    real = repo_root / "elsewhere" / "real.db"
    real.parent.mkdir()
    link.rename(real)
    link.symlink_to(real)
    _run_killed(KILLED_INDEX_ONLY_WRITER)
    argv = ["rebuild", "--from-ndjson", str(shards), "--replace"]

    refused = CliRunner().invoke(cli, argv)
    assert refused.exit_code != 0
    assert "index_only_events" in refused.output

    accepted = CliRunner().invoke(cli, [*argv, "--allow-index-only"])
    assert accepted.exit_code == 0, accepted.output
    assert link.is_symlink() and link.resolve() == real
    assert len(_state(link)[0]) == 3
    [backup] = real.parent.glob("real.db.bak-*")
    assert not backup.is_symlink()
    assert len(_state(backup)[0]) == 4


def test_ledger_and_backup_modes(ledger) -> None:
    path, shards = ledger
    ordinary = stat.S_IMODE(path.stat().st_mode)
    argv = ["rebuild", "--from-ndjson", str(shards), "--replace"]
    path.unlink()
    assert CliRunner().invoke(cli, argv).exit_code == 0
    assert stat.S_IMODE(path.stat().st_mode) == ordinary

    path.chmod(0o640)
    assert CliRunner().invoke(cli, argv).exit_code == 0
    [backup] = path.parent.glob("auditctl.db.bak-*")
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert stat.S_IMODE(backup.stat().st_mode) == 0o640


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


def test_replace_without_hard_links_is_a_named_refusal(ledger, monkeypatch) -> None:
    path, shards = ledger
    expected = _state(path)

    def refuse(*_args):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "link", refuse)
    result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(shards), "--replace"])
    assert isinstance(result.exception, SystemExit)
    assert "rebuild rejected [backup_failed]" in result.output
    assert _state(path) == expected
    assert not [p for p in path.parent.iterdir() if ".partial-" in p.name or ".bak-" in p.name]
