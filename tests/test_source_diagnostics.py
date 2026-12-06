from __future__ import annotations

import hashlib
import json

import pytest

from auditctl.source_diagnostics import diagnose_manifest
from auditctl.source_preflight import SourcePreflightError, preflight
from test_source_preflight import STREAM, _enveloped, _write_manifest


IDS = [f"ad:01M0000000000000000000000{i}" for i in range(1, 5)]


def test_diagnoses_incompatible_row_and_gap_without_rewriting_source(tmp_path):
    first = _enveloped(IDS[0], 1)
    incompatible = _enveloped(IDS[1], 2)
    incompatible["runtime_session_id"] = ""
    fourth = _enveloped(IDS[3], 4)
    path, digest = _write_manifest(tmp_path, [("frozen", [first, incompatible, fourth])])
    original = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(SourcePreflightError):
        preflight(path, digest)
    report = diagnose_manifest(path, digest)
    assert report["qualification"] == "diagnostic-only"
    assert report["cutover_authorized"] is report["s4_authority_established"] is False
    assert report["line_count"] == 3
    assert report["validation_counts"] == {"current-valid": 2, "empty-runtime-session": 1}
    assert report["stream_gaps"] == [{"origin_stream_id": STREAM, "after": 2, "before": 4}]
    original_line = next(raw for name, raw in original.items() if name.endswith(".ndjson")).splitlines(keepends=True)[1]
    refused = report["records"][1]
    assert refused["raw_line_sha256"] == hashlib.sha256(original_line).hexdigest()
    assert refused["validation"] == "empty-runtime-session"
    assert "summary" not in refused and "payload" not in refused
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == original


def test_conflicting_ids_and_tuples_are_not_counted_as_exact_replays(tmp_path):
    first = _enveloped(IDS[0], 1)
    conflicting = _enveloped(IDS[1], 1)
    path, digest = _write_manifest(tmp_path, [("one", [first]), ("two", [first, conflicting])])
    report = diagnose_manifest(path, digest)
    assert report["exact_duplicate_copies"] == 1
    assert report["producer_tuple_conflicts"] == 1
    assert report["event_identity_conflicts"] == 0
    assert report["line_count"] == 3


def test_diagnostic_keeps_hash_and_framing_guards(tmp_path):
    path, digest = _write_manifest(tmp_path, [("one", [_enveloped(IDS[0], 1)])])
    with pytest.raises(SourcePreflightError, match="frozen SHA-256"):
        diagnose_manifest(path, "0" * 64)
    shard = next(tmp_path.glob("*.ndjson"))
    shard.write_bytes(shard.read_bytes().replace(b"cafe", b"xxxx") + b"x")
    with pytest.raises(SourcePreflightError):
        diagnose_manifest(path, digest)


def test_invalid_json_is_bound_without_disclosing_payload(tmp_path):
    raw = b'{"secret":"do not print",}\n[]\n'
    shard = tmp_path / "fixture.ndjson"
    shard.write_bytes(raw)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({
        "schema_version": "auditctl-source-snapshot-manifest/v1",
        "sources": [{"source_id": "one", "source_repo_id": "fixture", "scope": "committed-shard",
                     "path": shard.name, "byte_count": len(raw), "line_count": 2,
                     "sha256": hashlib.sha256(raw).hexdigest()}],
    }))
    report = diagnose_manifest(manifest, hashlib.sha256(manifest.read_bytes()).hexdigest())
    assert report["validation_counts"] == {"invalid-json": 1, "not-an-object": 1}
    assert report["observed_distinct_event_ids"] == 0
    assert all(record["event_id"] is None for record in report["records"])
    assert "do not print" not in json.dumps(report)
    assert report["records"][0]["raw_line_sha256"] == hashlib.sha256(raw.splitlines(keepends=True)[0]).hexdigest()


def test_diagnostic_cli_never_uses_configured_ledger(tmp_path, monkeypatch):
    from click.testing import CliRunner
    from auditctl.cli import cli

    path, digest = _write_manifest(tmp_path, [("one", [_enveloped(IDS[0], 1)])])
    absent = tmp_path / "absent-ledger.sqlite"
    monkeypatch.setenv("AUDITCTL_DB", str(absent))
    result = CliRunner().invoke(cli, ["source-diagnostics", "--manifest", str(path), "--manifest-sha256", digest])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["qualification"] == "diagnostic-only"
    assert not absent.exists()
