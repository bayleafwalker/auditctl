"""The frozen vectors, read by this package. The Go reader checks the same file in CI."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from auditctl import db
from auditctl.central import prepare_observation
from auditctl.cli import cli
from auditctl.source_preflight import SourcePreflightError, preflight
from auditctl.validation import canonical_payload_json

VECTORS = json.loads(
    (Path(__file__).parents[1] / "verification/vectors/auditctl-central-v1.json").read_text(
        encoding="utf-8"
    )
)
RECORDS = {item["name"]: item for item in VECTORS["records"]}


def _freeze(tmp_path: Path, line: str) -> tuple[Path, str, Path]:
    raw = line.encode("utf-8") + b"\n"
    source = tmp_path / "events-2026-07-21.ndjson"
    source.write_bytes(raw)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": "auditctl-source-snapshot-manifest/v1",
                "sources": [
                    {
                        "source_id": "vector",
                        "source_repo_id": "vector",
                        "scope": "committed-shard",
                        "path": source.name,
                        "byte_count": len(raw),
                        "line_count": 1,
                        "sha256": hashlib.sha256(raw).hexdigest(),
                    }
                ],
            }
        )
    )
    return manifest, hashlib.sha256(manifest.read_bytes()).hexdigest(), source


@pytest.mark.parametrize("name", RECORDS)
def test_record_vector_digests_and_relations(name: str) -> None:
    item = RECORDS[name]
    event = json.loads(item["line"])
    assert hashlib.sha256(item["line"].encode() + b"\n").hexdigest() == item["raw_line_sha256"]
    if item["record_sha256"] is None:
        assert "event_id" not in event
        return
    prepared = prepare_observation(event)
    assert canonical_payload_json(prepared.payload) == item["canonical_payload"]
    assert prepared.payload_sha256 == item["payload_sha256"]
    assert prepared.record_sha256 == item["record_sha256"]
    if "same_record_as" in item:
        other = RECORDS[item["same_record_as"]]
        assert item["record_sha256"] == other["record_sha256"]
        assert item["raw_line_sha256"] != other["raw_line_sha256"]
    if "differs_from" in item:
        assert item["record_sha256"] != RECORDS[item["differs_from"]]["record_sha256"]


@pytest.mark.parametrize(
    "name",
    [
        "legacy-without-envelope",
        "base",
        "resolved-context-five-fields",
        "resolved-context-stream-class",
        "decision-class",
        "unknown-top-level-field",
        "float-1e16",
        "float-negative-zero",
        "control-escapes",
        "unicode-escaped",
    ],
)
def test_old_record_shapes_decode_with_their_original_bytes_bound(
    name: str, repo_root: Path, tmp_path: Path
) -> None:
    """Preflight binds the authored line to its derived digest; rebuild adds nothing."""
    item = RECORDS[name]
    manifest, digest, source = _freeze(tmp_path, item["line"])
    before = source.read_bytes()

    [bound] = preflight(manifest, digest)["records"]
    assert bound["raw_line_sha256"] == item["raw_line_sha256"]
    assert bound["derived_auditctl_central_v1_record_sha256"] == item["record_sha256"]
    assert bound["source_payload_sha256"]["sha256"] == item["payload_sha256"]
    assert bound["source_record_sha256"]["status"] == "absent"

    result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(source)])
    assert result.exit_code == 0, result.output
    conn = db.connect(repo_root / ".auditctl" / "auditctl.db")
    try:
        [view] = db.query_events(conn)
    finally:
        conn.close()
    authored = json.loads(item["line"])
    # The index is a view: it may omit an unknown field but never invents one.
    assert set(authored) - set(view) <= {"future_field"}
    assert canonical_payload_json(view) == canonical_payload_json(
        {key: authored[key] for key in view}
    )
    assert source.read_bytes() == before


@pytest.mark.parametrize("item", VECTORS["refused"], ids=lambda item: item["name"])
def test_refusal_vector_is_not_admitted(item: dict, tmp_path: Path) -> None:
    manifest, digest, _ = _freeze(tmp_path, item["line"])
    with pytest.raises(SourcePreflightError):
        preflight(manifest, digest)
