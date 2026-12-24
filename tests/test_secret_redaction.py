"""A fake credential planted in any record field must not reach a report or an error.

`list`, `render` and the central read operation return record content by design and
are not covered here. The rebuild refusal for index-only rows names the publisher
(`source`) and event ids, also by design.
"""
from __future__ import annotations

import hashlib
import json
import traceback
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from auditctl import db
from auditctl.cli import cli
from auditctl.validation import with_observation_envelope
from auditctl.vuoro_adapter import VuoroAuditAdapter

CANARY = "FAKE-CREDENTIAL-planted-by-a-test"
STREAM = "40b89732-b2c7-4f60-98c2-199a960c2a20"


def _event(**changed) -> dict:
    return {
        "id": "ad:00000000000000000000000001",
        "ts": "2026-07-21T12:00:00Z",
        "type": "t",
        "actor": "a",
        "summary": "s",
        "detail": None,
        "refs": [],
        "source": "x",
        "metadata": {},
        "created_at": "2026-07-21T12:00:01Z",
        **changed,
    }


def _planted() -> dict[str, dict]:
    context = {
        "repo_id": "r", "repo_root": "/r", "artifacts_root": "/r",
        "published_from": "/r", "resolution_source": "git",
    }
    dispatch = {
        "action_id": 1, "session_id": CANARY, "runtime_session_id": CANARY,
        "phase": "p", "terminal_status": "s", "terminal_reason": "completed",
        "dispatch_result_ref": "artifact:sha256:" + "0" * 64,
        "dispatch_result_digest": "sha256:" + "0" * 64,
    }
    bases = {
        **{key: _event(**{key: CANARY}) for key in ("type", "actor", "summary", "detail", "source")},
        "metadata": _event(metadata={"token": CANARY, CANARY: 1}),
        "runtime-session": _event(metadata={"runtime_session_id": CANARY}),
    }
    planted = {
        name: with_observation_envelope(event, origin_stream_id=STREAM, origin_seq=1)
        for name, event in bases.items()
    }
    valid = with_observation_envelope(_event(), origin_stream_id=STREAM, origin_seq=1)
    for key in valid:
        planted[f"invalid-{key}"] = {**valid, key: CANARY}
    planted["invalid-ref-item"] = _event(refs=["wi:1", CANARY])
    planted["invalid-timestamp-z"] = _event(ts=CANARY + "Z")
    planted["unknown-context-key"] = _event(resolved_context={**context, CANARY: "v"})
    planted["unknown-context-class"] = _event(resolved_context={**context, "stream_class": CANARY})
    planted["context-values"] = {**valid, "resolved_context": {key: CANARY for key in context}}
    planted["unknown-version"] = {**valid, "schema_version": CANARY, "summary": CANARY}
    planted["unknown-field"] = {**valid, CANARY: CANARY}
    planted["dispatch-reason"] = _event(type="dispatch.exit", metadata={"terminal_reason": CANARY})
    planted["dispatch-actor"] = _event(
        type="session.exit", source="actionq-daemon", metadata=dispatch
    )
    planted["semantic"] = _event(type="semantic.observation", metadata={"semantic_observation": CANARY})
    return planted


PLANTED = _planted()


def _assert_absent(result) -> None:
    text = result.output
    if result.exception is not None:
        text += "".join(traceback.format_exception(result.exception))
    assert CANARY not in text


def _digest_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "0" * 64


@pytest.mark.parametrize("name", PLANTED)
def test_reports_and_refusals_never_quote_record_content(
    name: str, repo_root: Path, tmp_path: Path
) -> None:
    raw = json.dumps(PLANTED[name]).encode() + b"\n"
    assert CANARY.encode() in raw
    source = tmp_path / "events-2026-07-21.ndjson"
    source.write_bytes(raw)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({
        "schema_version": "auditctl-source-snapshot-manifest/v1",
        "sources": [{
            "source_id": "s", "source_repo_id": "r", "scope": "committed-shard",
            "path": source.name, "byte_count": len(raw), "line_count": 1,
            "sha256": hashlib.sha256(raw).hexdigest(),
        }],
    }))
    frozen = ["--manifest", str(manifest), "--manifest-sha256",
              hashlib.sha256(manifest.read_bytes()).hexdigest()]
    runner = CliRunner()
    for argv in (
        ["source-preflight", *frozen],
        ["source-diagnostics", *frozen],
        ["semantic-replay", *frozen, "--result", str(source), "--result-sha256",
         hashlib.sha256(raw).hexdigest()],
        ["evidence-export", "--shard", str(source), "--stream", STREAM, "--include-streamless",
         "--repository", STREAM, "--output", str(tmp_path / "set")],
        ["evidence-verify", "--set", str(tmp_path / "set"), "--repository", STREAM,
         "--manifest-sha256", _digest_of(tmp_path / "set/manifest.json")],
        # A record of another stream than the admitted one.
        ["evidence-export", "--shard", str(source), "--stream", STREAM[::-1],
         "--repository", STREAM, "--output", str(tmp_path / "foreign")],
        ["rebuild", "--from-ndjson", str(source), "--dry-run"],
        ["rebuild", "--from-ndjson", str(source)],
        ["rebuild", "--from-ndjson", str(source), "--replace"],
    ):
        _assert_absent(runner.invoke(cli, argv))


@pytest.mark.parametrize("line", [f'{{"token": "{CANARY}"', f'"{CANARY}"', f'{{"{CANARY}": 1}}'])
def test_undecodable_lines_are_not_quoted(line: str, repo_root: Path, tmp_path: Path) -> None:
    source = tmp_path / "events-2026-07-21.ndjson"
    source.write_text(line + "\n")
    result = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(source)])
    assert result.exit_code != 0
    _assert_absent(result)


@pytest.mark.parametrize(
    "extra",
    [["--ref", CANARY], ["--ts", CANARY], ["--ts", CANARY + "Z"],
     ["--metadata", f'{{"token": "{CANARY}"'], ["--metadata", f'"{CANARY}"'],
     ["--detail", CANARY * 1000]],
    ids=["ref", "ts", "ts-z", "metadata-syntax", "metadata-shape", "oversized"],
)
def test_a_refused_add_does_not_quote_its_input(extra, repo_root: Path) -> None:
    result = CliRunner().invoke(
        cli, ["add", "--type", "t", "--actor", "a", "--summary", "s", *extra]
    )
    assert result.exit_code != 0
    _assert_absent(result)


def test_index_preflight_report_omits_stored_values(repo_root: Path, tmp_path: Path) -> None:
    snapshot = tmp_path / "index.sqlite"
    conn = db.connect(snapshot)
    db.init_db(conn)
    db.import_events(conn, [PLANTED["metadata"]])
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.close()
    result = CliRunner().invoke(
        cli,
        ["index-source-preflight", "--snapshot", str(snapshot), "--sha256",
         hashlib.sha256(snapshot.read_bytes()).hexdigest(), "--position", f"{STREAM}:1"],
    )
    assert result.exit_code == 0, result.output
    _assert_absent(result)


class _Rejected(Exception):
    pass


# Free-text fields accept any string, so planting one there is not a refusal.
# resolved_context is accepted, but no ledger row or result carries it.
FREE_TEXT = {"actor", "detail", "runtime_session_id", "basis_revision", "correlation_id", "causation_id"}


@pytest.mark.parametrize("name", [f"invalid-{key}" for key in PLANTED["metadata"] if key not in FREE_TEXT])
def test_adapter_rejection_and_its_trace_never_quote_the_observation(name: str) -> None:
    adapter = VuoroAuditAdapter(
        connection_factory=lambda: nullcontext(None),
        rejection_factory=lambda code, message, status: _Rejected(f"{code} {message} {status}"),
    )
    with pytest.raises(_Rejected) as rejected:
        adapter.submit_observation(
            {"observation": PLANTED[name]}, SimpleNamespace(idempotency_key="k")
        )
    assert CANARY not in "".join(traceback.format_exception(rejected.value))
