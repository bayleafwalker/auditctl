"""Exact output of each digest domain in use. An expected value here never changes.

A different rule is a new domain with a new name; docs/contracts/evidence-contract.md
lists them. auditctl-central-v1 and payload_sha256 have their own vector file.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from auditctl.index_source_preflight import _row_material_bytes
from auditctl.semantic import interpretation_key
from auditctl.source_preflight import preflight
from auditctl.validation import canonical_payload_json

VECTORS = json.loads(
    (Path(__file__).parents[1] / "verification/vectors/auditctl-central-v1.json").read_text(encoding="utf-8")
)
BASE = VECTORS["records"][0]
INTENT = {
    "analysis_generation": 1, "case_id": "case", "kind": "outcome", "producer_model": "model",
    "profile": "profile", "prompt_or_recipe_digest": "sha256:" + "1" * 64,
    "source_basis_ref": "artifact:sha256:" + "2" * 64, "source_basis_sha256": "2" * 64,
    "work_ref": "wi:1", "observed_work_revision": None,
}


def _outputs(tmp_path: Path) -> dict[str, str]:
    raw = BASE["line"].encode() + b"\n"
    (tmp_path / "events-2026-07-21.ndjson").write_bytes(raw)
    manifest = json.dumps({
        "schema_version": "auditctl-source-snapshot-manifest/v1",
        "sources": [{
            "source_id": "s", "source_repo_id": "r", "scope": "committed-shard",
            "path": "events-2026-07-21.ndjson", "byte_count": len(raw), "line_count": 1,
            "sha256": hashlib.sha256(raw).hexdigest(),
        }],
    }).encode()
    (tmp_path / "manifest.json").write_bytes(manifest)
    frozen = hashlib.sha256(manifest).hexdigest()
    report = json.dumps(preflight(tmp_path / "manifest.json", frozen))
    [fingerprint] = {
        part.split('"')[0] for part in report.split('"import_fingerprint_sha256": "')[1:]
    }
    return {
        "source manifest": frozen,
        "auditctl-s4-import-fingerprint/v1": fingerprint,
        "auditctl-semantic-interpretation-key/v1": interpretation_key(INTENT),
        "semantic result": hashlib.sha256(canonical_payload_json(INTENT).encode()).hexdigest(),
        "index row material": hashlib.sha256(
            _row_material_bytes({"\U0001f600": 1.0, "\uffff": [None, True, 2**60], "a": "\u00e9\x7f"})
        ).hexdigest(),
    }


EXPECTED = {
    "source manifest": "c6ac3524dd7ce65a687c9e8fbbc354377f29bb690cb0cc34e5a0ba2ebdf5c0f4",
    "auditctl-s4-import-fingerprint/v1": "b3acab97ff5ad30acb973e59ecd4719c88beb93844992c9110e1f4f2d6448855",
    "auditctl-semantic-interpretation-key/v1": (
        "sha256:74d1ef2c8604b8a2c0de4e48d60fb110c587d9007140ee3b84d370047165be93"
    ),
    "semantic result": "d22a5df440b36a706400ca32620fab3fe3c2f668c11a1d9c9642af3e0574859a",
    "index row material": "a7ac23df1465bed090756810a67f1924b18a6b819e689e3c72878411190f968d",
}


def test_each_domain_keeps_its_exact_output(tmp_path: Path) -> None:
    assert _outputs(tmp_path) == EXPECTED

