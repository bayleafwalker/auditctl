from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from click.testing import CliRunner

from auditctl import db
from auditctl.cli import cli
from auditctl.index_source_preflight import IndexSourcePreflightError, preflight
from auditctl.validation import with_observation_envelope

STREAM = "40b89732-b2c7-4f60-98c2-199a960c2a20"
EVENT = "ad:01K5M0C6Z5ABCDEFGHJKMNPQRS"
NOW = "2026-10-17T12:00:00Z"


def _snapshot(tmp_path: Path, version: int, monkeypatch: pytest.MonkeyPatch, *, empty_session=False):
    """Create only synthetic stand-alone historical index bytes."""
    path = tmp_path / "index.sqlite"
    monkeypatch.setattr(db, "_MIGRATIONS", db._MIGRATIONS[:version])
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        db.init_db(conn)
        event = with_observation_envelope(
            {"id": EVENT, "ts": NOW, "type": "session.started", "actor": "fixture:private",
             "summary": "private café", "detail": None, "refs": [], "source": "fixture",
             "metadata": {}, "created_at": NOW}, origin_stream_id=STREAM, origin_seq=1,
        )
        if empty_session:
            event["runtime_session_id"] = ""
        # Insert exact values into each historical shape; no live writer.
        values = {
            "id": event["id"], "ts": event["ts"], "type": event["type"], "actor": event["actor"],
            "summary": event["summary"], "detail": event["detail"], "refs": "[]", "source": event["source"],
            "metadata": "{}", "created_at": event["created_at"], "origin_stream_id": STREAM,
            "origin_seq": 1, "schema_version": 1, "record_class": event["record_class"],
            "runtime_session_id": event["runtime_session_id"], "basis_revision": None,
            "correlation_id": None, "causation_id": None, "payload_sha256": event["payload_sha256"],
        }
        fields = ",".join(values)
        conn.execute(f"INSERT INTO audit_event ({fields}) VALUES ({','.join('?' for _ in values)})", tuple(values.values()))
        conn.commit()
    return path


def _digest(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("version", [2, 4])
def test_coverage_binds_bytes_and_preserves_unavailable_raw_lines(tmp_path, monkeypatch, version):
    path = _snapshot(tmp_path, version, monkeypatch)
    original = path.read_bytes()
    report = preflight(path, _digest(path), [(STREAM, 2), (STREAM, 1)])
    assert report["snapshot_sha256"] == _digest(path)
    assert report["audit_schema_version"] == version
    assert report["requested_count"] == 2
    assert report["covered_count"] == 1
    assert report["missing_count"] == 1
    assert report["missing_positions"] == [{"origin_stream_id": STREAM, "origin_seq": 2}]
    row = report["covered_positions"][0]
    assert row["origin_seq"] == 1 and row["event_id"] == EVENT
    assert len(row["index_row_sha256"]) == 64
    assert row["raw_line_available"] is False and row["raw_line_sha256"] is None
    assert row["validation"] == "valid-current"
    assert report["cutover_authorized"] is report["s4_authority_established"] is False
    assert "private" not in json.dumps(report)
    assert original == path.read_bytes()
    assert sorted(p.name for p in tmp_path.iterdir()) == [path.name]
    assert report == preflight(path, _digest(path), [(STREAM, 1), (STREAM, 2)])


def test_historical_empty_session_is_preserved_but_refused(tmp_path, monkeypatch):
    path = _snapshot(tmp_path, 2, monkeypatch, empty_session=True)
    report = preflight(path, _digest(path), [(STREAM, 1)])
    assert report["historical_refusal_count"] == 1
    row = report["covered_positions"][0]
    assert row["validation"] == "historical-rejected-current"
    assert row["validation_reason"] == "empty-runtime-session-id"
    before = row["index_row_sha256"]
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("UPDATE audit_event SET runtime_session_id=NULL")
        conn.commit()
    after = preflight(path, _digest(path), [(STREAM, 1)])
    assert after["covered_positions"][0]["index_row_sha256"] != before
    assert after["historical_refusal_count"] == 0


def test_typed_digest_binds_stored_json_and_v4_stream_class(tmp_path, monkeypatch):
    path = _snapshot(tmp_path, 4, monkeypatch)
    def rowhash():
        return preflight(path, _digest(path), [(STREAM, 1)])["covered_positions"][0]["index_row_sha256"]
    original = rowhash()
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("UPDATE audit_event SET metadata=' { } '")
        conn.commit()
    changed = rowhash()
    assert changed != original
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("UPDATE audit_event SET stream_class='fixture'")
        conn.commit()
    assert rowhash() != changed


@pytest.mark.parametrize("selection", [[], [(STREAM, True)], [(STREAM, 0)], [(STREAM, -1)], [("not-uuid", 1)], [(STREAM, 1), (STREAM, 1)], [(STREAM, 2**63)]])
def test_invalid_selection_fails_closed(tmp_path, monkeypatch, selection):
    path = _snapshot(tmp_path, 2, monkeypatch)
    with pytest.raises(IndexSourcePreflightError, match="selection|position|sequence|origin stream"):
        preflight(path, _digest(path), selection)


@pytest.mark.parametrize("migration", ["UPDATE schema_version SET version=3", "CREATE TABLE unknown(x TEXT)", "ALTER TABLE audit_event ADD COLUMN unknown TEXT", "DROP INDEX idx_audit_event_origin"])
def test_unknown_source_shape_refuses(tmp_path, monkeypatch, migration):
    path = _snapshot(tmp_path, 2, monkeypatch)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(migration)
        conn.commit()
    with pytest.raises(IndexSourcePreflightError, match="schema|index"):
        preflight(path, _digest(path), [(STREAM, 1)])


def test_hash_and_file_boundaries(tmp_path, monkeypatch):
    path = _snapshot(tmp_path, 2, monkeypatch)
    digest = _digest(path)
    with pytest.raises(IndexSourcePreflightError, match="digest|SHA-256"):
        preflight(path, "0" * 64, [(STREAM, 1)])
    link = tmp_path / "link.sqlite"
    link.symlink_to(path)
    with pytest.raises(IndexSourcePreflightError, match="regular file"):
        preflight(link, digest, [(STREAM, 1)])
    from auditctl import index_source_preflight as module
    monkeypatch.setattr(module, "_MAX_SNAPSHOT_BYTES", path.stat().st_size - 1)
    with pytest.raises(IndexSourcePreflightError, match="byte bound"):
        preflight(path, digest, [(STREAM, 1)])


def test_wal_header_refusal_and_cli_no_ambient_state(tmp_path, monkeypatch):
    path = _snapshot(tmp_path, 2, monkeypatch)
    monkeypatch.setenv("AUDITCTL_DB", str(tmp_path / "must-not-create"))
    args = ["index-source-preflight", "--snapshot", str(path), "--sha256", _digest(path), "--position", f"{STREAM}:1"]
    result = CliRunner().invoke(cli, args)
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["covered_count"] == 1
    assert not (tmp_path / "must-not-create").exists()
    raw = bytearray(path.read_bytes())
    raw[18:20] = b"\x02\x02"
    path.write_bytes(raw)
    with pytest.raises(IndexSourcePreflightError, match="standalone"):
        preflight(path, _digest(path), [(STREAM, 1)])


def test_rejects_duplicate_origin_rows_in_unrecognized_index(tmp_path, monkeypatch):
    path = _snapshot(tmp_path, 2, monkeypatch)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("DROP INDEX idx_audit_event_origin")
        conn.execute("CREATE INDEX idx_audit_event_origin ON audit_event(origin_stream_id, origin_seq) WHERE origin_stream_id IS NOT NULL AND origin_seq IS NOT NULL")
        fields = [row[1] for row in conn.execute("PRAGMA table_info(audit_event)")]
        rest = ",".join(fields[1:])
        conn.execute(f"INSERT INTO audit_event (id,{rest}) SELECT ?,{rest} FROM audit_event", ("ad:01K5M0C6Z5ABCDEFGHJKMNPQRT",))
        conn.commit()
    with pytest.raises(IndexSourcePreflightError, match="schema|index"):
        preflight(path, _digest(path), [(STREAM, 1)])


def test_row_hash_distinguishes_sqlite_blob_from_equivalent_text(tmp_path, monkeypatch):
    path = _snapshot(tmp_path, 2, monkeypatch)
    before = preflight(path, _digest(path), [(STREAM, 1)])["covered_positions"][0]
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("UPDATE audit_event SET metadata=?", (sqlite3.Binary(b"{}"),))
        conn.commit()
    after = preflight(path, _digest(path), [(STREAM, 1)])["covered_positions"][0]
    assert before["index_row_sha256"] != after["index_row_sha256"]
    assert before["validation"] == after["validation"] == "valid-current"


def test_invalid_stable_event_identity_refused(tmp_path, monkeypatch):
    path = _snapshot(tmp_path, 2, monkeypatch)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("UPDATE audit_event SET id=?", (EVENT + "\n",))
        conn.commit()
    with pytest.raises(IndexSourcePreflightError, match="event identity"):
        preflight(path, _digest(path), [(STREAM, 1)])
