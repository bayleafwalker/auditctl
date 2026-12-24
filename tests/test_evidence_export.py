"""Artifact references, and an evidence set that can be rebuilt somewhere else."""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest
from click.testing import CliRunner

from auditctl import evidence
from auditctl.cli import cli
from auditctl.evidence import EvidenceRefused, _citations, open_artifact, verify_export, write_export
from auditctl.validation import canonical_json, with_observation_envelope

NOW = datetime(2026, 8, 1, tzinfo=timezone.utc)
SCOPE = {"workspace_id": None, "authority_repo_uuid": "11111111-1111-4111-8111-111111111111"}
OTHER = {"workspace_id": None, "authority_repo_uuid": "22222222-2222-4222-8222-222222222222"}
STREAM = "40b89732-b2c7-4f60-98c2-199a960c2a20"
FOREIGN = "50b89732-b2c7-4f60-98c2-199a960c2a20"
SECRET = "FAKE-CREDENTIAL-planted-by-a-test"
CONTENT = b"made-up result\n"
DIGEST = hashlib.sha256(CONTENT).hexdigest()
CITED = f"artifact:sha256:{DIGEST}"


def _event(seq: int, *, stream: str | None = STREAM, cites=(), summary="s") -> dict:
    event = {
        "id": f"ad:{seq:026d}" if stream != FOREIGN else f"ad:9{seq:025d}",
        "ts": "2026-07-21T12:00:00Z", "type": "t", "actor": "a", "summary": summary, "detail": None,
        "refs": [], "source": "x", "metadata": {"results": list(cites)}, "created_at": "2026-07-21T12:00:01Z",
    }
    if stream is None:
        return event
    return with_observation_envelope(event, origin_stream_id=stream, origin_seq=seq)


def _shard(folder: Path, events, day: str = "2026-07-21") -> Path:
    folder.mkdir(exist_ok=True)
    path = folder / f"events-{day}.ndjson"
    path.write_bytes(b"".join(canonical_json(event).encode() + b"\n" for event in events))
    return path


def _export(tmp_path: Path, events=None, **changed) -> tuple[Path, str]:
    artifact = tmp_path / "result.txt"
    artifact.write_bytes(CONTENT)
    options = {
        "shards": [_shard(tmp_path / "source", events or [_event(1), _event(2, cites=[CITED])])],
        "artifacts": [evidence.ArtifactSource(artifact, "text/plain", None)],
        "streams": {STREAM}, "scope": SCOPE, "now": NOW, **changed,
    }
    return tmp_path / "set", write_export(tmp_path / "set", **options)


def _reference(**changed) -> dict:
    return {
        "artifact": {"kind": "artifact", "scope": SCOPE, "artifact_id": CITED},
        "byte_count": len(CONTENT), "media_type": None, "expires_at": None, **changed,
    }


@pytest.fixture
def store(tmp_path: Path) -> Path:
    (tmp_path / "store/sha256").mkdir(parents=True)
    (tmp_path / "store/sha256" / DIGEST).write_bytes(CONTENT)
    return tmp_path / "store"


# --- one reference ----------------------------------------------------------

def test_a_reference_opens_only_the_bytes_it_names(store: Path) -> None:
    assert open_artifact(_reference(), store, scope=SCOPE, now=NOW) == CONTENT
    later = _reference(expires_at="2026-08-01T00:00:00.000001Z")
    assert open_artifact(later, store, scope=SCOPE, now=NOW) == CONTENT


@pytest.mark.parametrize(
    "changed, code",
    [
        ({"expires_at": "2026-08-01T00:00:00Z"}, "expired"),
        ({"expires_at": "2026-02-31T00:00:00Z"}, "malformed_reference"),
        ({"byte_count": len(CONTENT) + 1}, "corrupted"),
        ({"byte_count": 10**12}, "too_large"),
        ({"content": SECRET}, "malformed_reference"),
        ({"artifact": {"kind": "artifact", "scope": SCOPE, "artifact_id": f"artifact:sha256:{SECRET}"}}, "malformed_reference"),
        ({"artifact": {"kind": "artifact", "scope": SCOPE, "artifact_id": "artifact:sha256:" + "0" * 64}}, "missing"),
        ({"artifact": {"kind": "artifact", "scope": OTHER, "artifact_id": CITED}}, "unauthorized"),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_a_reference_is_refused_with_its_reason(store: Path, changed: dict, code: str) -> None:
    with pytest.raises(EvidenceRefused) as refused:
        open_artifact(_reference(**changed), store, scope=SCOPE, now=NOW)
    assert refused.value.code == code
    assert SECRET not in str(refused.value)


def test_changed_bytes_are_corrupted_and_not_returned(store: Path) -> None:
    (store / "sha256" / DIGEST).write_bytes(CONTENT.swapcase())
    with pytest.raises(EvidenceRefused, match="^corrupted"):
        open_artifact(_reference(), store, scope=SCOPE, now=NOW)


def test_an_artifact_that_is_a_link_is_refused(store: Path, tmp_path: Path) -> None:
    (tmp_path / "elsewhere").write_bytes(CONTENT)
    (store / "sha256" / DIGEST).unlink()
    (store / "sha256" / DIGEST).symlink_to(tmp_path / "elsewhere")
    with pytest.raises(EvidenceRefused, match="^missing"):
        open_artifact(_reference(), store, scope=SCOPE, now=NOW)


def test_a_foreign_reference_does_not_reveal_whether_the_artifact_exists(store: Path) -> None:
    messages = set()
    for artifact_id, expires in ((CITED, None), ("artifact:sha256:" + "0" * 64, None), (CITED, "2020-01-01T00:00:00Z")):
        with pytest.raises(EvidenceRefused) as refused:
            open_artifact(
                _reference(artifact={"kind": "artifact", "scope": OTHER, "artifact_id": artifact_id}, expires_at=expires),
                store, scope=SCOPE, now=NOW,
            )
        messages.add(str(refused.value))
    assert messages == {"unauthorized: the reference belongs to another scope"}


# --- the set ----------------------------------------------------------------

def test_an_export_rebuilds_the_same_ledger_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, digest = _export(tmp_path)
    source = (tmp_path / "source/events-2026-07-21.ndjson").read_bytes()
    assert (folder / "shards/events-2026-07-21.ndjson").read_bytes() == source
    moved = tmp_path / "another-place" / "copy"
    moved.parent.mkdir()
    shutil.move(folder, moved)
    shutil.rmtree(tmp_path / "source")
    (tmp_path / "result.txt").unlink()

    manifest = verify_export(moved, digest, scope=SCOPE, now=NOW)
    [reference] = manifest["artifacts"]
    assert open_artifact(reference, moved / "artifacts", scope=SCOPE, now=NOW) == CONTENT
    assert manifest["unresolved_artifacts"] == manifest["stream_gaps"] == []
    assert manifest["missing_observations"] == "unknown"

    monkeypatch.setenv("AUDITCTL_DB", str(tmp_path / ".auditctl/auditctl.db"))
    monkeypatch.setenv("AUDITCTL_ARTIFACTS_ROOT", str(tmp_path))
    rebuilt = CliRunner().invoke(cli, ["rebuild", "--from-ndjson", str(moved / "shards")])
    assert rebuilt.exit_code == 0, rebuilt.output
    listed = CliRunner().invoke(cli, ["list", "--json"])
    events = json.loads(listed.output)
    assert {event["id"] for event in events} == {_event(1)["id"], _event(2)["id"]}
    assert [event["metadata"] for event in events if event["id"] == _event(2)["id"]] == [{"results": [CITED]}]


def _outcomes_by_cohort(events) -> dict:
    """Outcomes for each harness baseline, as a reader of the ledger would count them."""
    cohorts: dict = {}
    for event in events:
        if event["type"] == "session.start":
            attempt = event["metadata"]
            outcomes = [other["metadata"]["outcome"] for other in events
                        if other["type"] == "session.exit" and other["metadata"]["session_id"] == attempt["session_id"]]
            cohort = cohorts.setdefault(attempt["baseline_hash"], {"attempts": 0, "accepted": 0, "unknown": 0})
            cohort["attempts"] += 1
            cohort["accepted"] += outcomes == ["accepted"]
            cohort["unknown"] += not outcomes
    return cohorts


def test_accepted_outcomes_of_comparable_attempts_are_reconstructed(tmp_path: Path, monkeypatch) -> None:
    source, target = tmp_path / "from", tmp_path / "to"
    attempts = [("b1", "accepted"), ("b1", "rejected"), ("b1", None), ("b2", "accepted"), ("b2", None)]

    def run(place: Path, *arguments: str) -> str:
        monkeypatch.setenv("AUDITCTL_DB", str(place / ".auditctl/auditctl.db"))
        monkeypatch.setenv("AUDITCTL_ARTIFACTS_ROOT", str(place))
        done = CliRunner().invoke(cli, list(arguments))
        assert done.exit_code == 0, done.output
        return done.output

    for place in (source, target):
        place.mkdir()
    for number, (baseline, outcome) in enumerate(attempts):
        facts = [("session.start", {"baseline_hash": baseline})]
        if outcome is not None:
            facts.append(("session.exit", {"outcome": outcome}))
        for kind, metadata in facts:
            run(source, "add", "--type", kind, "--actor", "a", "--summary", "s",
                "--metadata", json.dumps({"session_id": str(number), **metadata}))
    original = json.loads(run(source, "list", "--json"))
    shards = sorted(source.rglob("*.ndjson"))
    stream = json.loads(shards[0].read_bytes().splitlines()[0])["origin_stream_id"]
    digest = write_export(tmp_path / "set", shards=shards, artifacts=[], streams={stream}, scope=SCOPE, now=NOW)
    assert verify_export(tmp_path / "set", digest, scope=SCOPE, now=NOW)["missing_observations"] == "unknown"

    run(target, "rebuild", "--from-ndjson", str(tmp_path / "set/shards"))
    rebuilt = json.loads(run(target, "list", "--json"))
    assert _outcomes_by_cohort(rebuilt) == _outcomes_by_cohort(original) == {
        "b1": {"attempts": 3, "accepted": 1, "unknown": 1},
        "b2": {"attempts": 2, "accepted": 1, "unknown": 1},
    }


def test_the_manifest_holds_no_content_and_no_path(tmp_path: Path) -> None:
    folder, _ = _export(tmp_path, [_event(1, summary=SECRET, cites=[CITED])])
    manifest = (folder / "manifest.json").read_text()
    assert SECRET not in manifest and CONTENT.decode().strip() not in manifest
    assert str(tmp_path) not in manifest


def test_what_is_absent_is_named_and_not_counted_as_nothing(tmp_path: Path) -> None:
    folder, digest = _export(tmp_path, [_event(3, cites=[CITED]), _event(7)], artifacts=[])
    manifest = verify_export(folder, digest, scope=SCOPE, now=NOW)
    # Also without a single reference whose scope could be compared.
    with pytest.raises(EvidenceRefused, match="^unauthorized"):
        verify_export(folder, digest, scope=OTHER, now=NOW)
    assert manifest["unresolved_artifacts"] == [CITED]
    assert manifest["stream_gaps"] == [
        {"origin_stream_id": STREAM, "after": 0, "before": 3},
        {"origin_stream_id": STREAM, "after": 3, "before": 7},
    ]


@pytest.mark.parametrize(
    "events, changed, code",
    [
        ([_event(1), _event(1, stream=FOREIGN, summary=SECRET)], {}, "foreign_record"),
        ([_event(1), _event(2, stream=None, summary=SECRET)], {}, "foreign_record"),
        ([_event(1, summary=SECRET)], {}, "uncited_artifact"),
        ([{**_event(1, summary=SECRET), "schema_version": 2}], {}, "unknown_version"),
        ([{**_event(1, summary=SECRET), "payload_sha256": "0" * 64}], {}, "invalid_record"),
        (None, {"scope": {"workspace_id": SECRET, "authority_repo_uuid": SECRET}}, "invalid_export"),
        (None, {"shards": []}, "invalid_export"),
    ],
    ids=["other-stream", "no-stream", "uncited", "version", "digest", "scope", "empty"],
)
def test_an_export_is_refused_without_output(tmp_path: Path, events, changed, code) -> None:
    with pytest.raises(EvidenceRefused) as refused:
        _export(tmp_path, events, **changed)
    assert refused.value.code == code
    assert SECRET not in str(refused.value) and FOREIGN not in str(refused.value)
    assert not (tmp_path / "set").exists()


def test_records_from_before_streams_need_an_explicit_choice(tmp_path: Path) -> None:
    folder, digest = _export(tmp_path, [_event(1, stream=None, cites=[CITED])], include_streamless=True)
    assert verify_export(folder, digest, scope=SCOPE, now=NOW)["stream_gaps"] == []


def test_an_export_never_writes_over_something(tmp_path: Path) -> None:
    folder, digest = _export(tmp_path)
    before = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
    with pytest.raises(EvidenceRefused, match="^destination_exists"):
        _export(tmp_path, [_event(1, cites=[CITED])])
    assert before == {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
    verify_export(folder, digest, scope=SCOPE, now=NOW)


def _rewrite(folder: Path, **changed) -> str:
    path = folder / "manifest.json"
    raw = json.dumps({**json.loads(path.read_bytes()), **changed}).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def test_a_damaged_set_is_refused(tmp_path: Path) -> None:
    folder, digest = _export(tmp_path)
    shard = folder / "shards/events-2026-07-21.ndjson"
    artifact = folder / "artifacts/sha256" / DIGEST

    def refusal(expected: str, sha: str = digest, scope=SCOPE, now=NOW) -> None:
        with pytest.raises(EvidenceRefused) as refused:
            verify_export(folder, sha, scope=scope, now=now)
        assert refused.value.code == expected

    refusal("corrupted", "0" * 64)
    refusal("unauthorized", scope=OTHER)

    original = shard.read_bytes()
    shard.write_bytes(original.replace(b'"summary":"s"', b'"summary":"z"', 1))
    refusal("corrupted")
    shard.unlink()
    refusal("missing")
    shard.write_bytes(original)

    artifact.unlink()
    refusal("missing")
    artifact.write_bytes(CONTENT.upper())
    refusal("corrupted")
    artifact.write_bytes(CONTENT)

    extra = folder / "shards/events-2026-07-22.ndjson"
    extra.write_bytes(original)
    refusal("unlisted_file")
    extra.unlink()

    manifest = (folder / "manifest.json").read_bytes()
    for changed, code in (
        ({"artifacts": []}, "unlisted_file"),
        ({"missing_observations": "none"}, "invalid_export"),
        ({"missing_observations": 0}, "invalid_export"),
        ({"schema_version": "auditctl-evidence-export/v2"}, "unknown_version"),
        ({"stream_gaps": [{"origin_stream_id": STREAM, "after": 2, "before": 4}]}, "corrupted"),
        ({"unresolved_artifacts": ["artifact:sha256:" + "0" * 64]}, "corrupted"),
        ({"shards": [{**json.loads(manifest)["shards"][0], "line_count": 1}]}, "corrupted"),
        ({"shards": [{**json.loads(manifest)["shards"][0], "name": "../manifest.json"}]}, "invalid_export"),
    ):
        refusal(code, _rewrite(folder, **changed))
        (folder / "manifest.json").write_bytes(manifest)
    verify_export(folder, digest, scope=SCOPE, now=NOW)


def test_an_expired_reference_stops_the_whole_set(tmp_path: Path) -> None:
    artifact = tmp_path / "result.txt"
    folder, digest = _export(
        tmp_path, artifacts=[evidence.ArtifactSource(artifact, None, "2026-08-02T00:00:00Z")]
    )
    verify_export(folder, digest, scope=SCOPE, now=NOW)
    with pytest.raises(EvidenceRefused, match="^expired"):
        verify_export(folder, digest, scope=SCOPE, now=datetime(2026, 8, 2, tzinfo=timezone.utc))


def test_commands_round_trip_and_refuse_without_quoting(tmp_path: Path) -> None:
    artifact = tmp_path / "result.txt"
    artifact.write_bytes(CONTENT)
    shard = _shard(tmp_path / "source", [_event(1, cites=[CITED])])
    scope = ["--repository", SCOPE["authority_repo_uuid"]]
    arguments = ["evidence-export", "--shard", str(shard), "--artifact", str(artifact), "--stream", STREAM,
                 *scope, "--output", str(tmp_path / "set")]
    made = CliRunner().invoke(cli, arguments)
    assert made.exit_code == 0, made.output
    digest = json.loads(made.output)["manifest_sha256"]
    verify = ["evidence-verify", "--set", str(tmp_path / "set"), "--manifest-sha256", digest]
    good = CliRunner().invoke(cli, [*verify, *scope])
    assert good.exit_code == 0, good.output
    assert json.loads(good.output)["missing_observations"] == "unknown"
    foreign = CliRunner().invoke(cli, [*verify, "--repository", OTHER["authority_repo_uuid"]])
    assert foreign.exit_code == 1 and "unauthorized" in foreign.output

    _shard(tmp_path / "source", [_event(1, stream=FOREIGN, summary=SECRET)])
    refused = CliRunner().invoke(cli, [*arguments[:-1], str(tmp_path / "second")])
    assert refused.exit_code == 1 and "foreign_record" in refused.output
    assert SECRET not in refused.output and FOREIGN not in refused.output


def _verdict(folder: Path, digest: str, now=NOW) -> str:
    with pytest.raises(EvidenceRefused) as refused:
        verify_export(folder, digest, scope=SCOPE, now=now)
    return refused.value.code


def test_a_gap_of_one_record_is_a_gap(tmp_path: Path) -> None:
    folder, digest = _export(tmp_path, [_event(1, cites=[CITED]), _event(3)])
    assert verify_export(folder, digest, scope=SCOPE, now=NOW)["stream_gaps"] == [
        {"origin_stream_id": STREAM, "after": 1, "before": 3}
    ]


def test_citations_are_found_at_any_depth() -> None:
    nested: object = CITED
    for _ in range(5000):
        nested = [{"in": nested}]
    assert list(_citations(nested)) == [CITED]


def test_a_deeply_nested_record_is_exported_like_any_other(tmp_path: Path) -> None:
    nested: object = CITED
    for _ in range(600):
        nested = [nested]
    folder, digest = _export(tmp_path, [_event(1, cites=[nested])])
    assert verify_export(folder, digest, scope=SCOPE, now=NOW)["unresolved_artifacts"] == []


def test_a_retry_is_kept_and_a_fork_is_refused(tmp_path: Path) -> None:
    folder, digest = _export(tmp_path, [_event(1, cites=[CITED]), _event(1, cites=[CITED])])
    assert verify_export(folder, digest, scope=SCOPE, now=NOW)["shards"][0]["line_count"] == 2

    same_id, same_number = (
        with_observation_envelope(_event(number, stream=None, summary=SECRET), origin_stream_id=STREAM, origin_seq=seq)
        for number, seq in ((1, 2), (9, 1))
    )
    for number, other in enumerate((same_id, same_number)):
        place = tmp_path / str(number)
        place.mkdir()
        with pytest.raises(EvidenceRefused, match="^conflicting_records") as refused:
            _export(place, [_event(1, cites=[CITED]), other])
        assert SECRET not in str(refused.value) and not (place / "set").exists()

        # A set made by something else is refused as well.
        shard = folder / "shards/events-2026-07-21.ndjson"
        original, manifest = shard.read_bytes(), (folder / "manifest.json").read_bytes()
        raw = b"".join(canonical_json(event).encode() + b"\n" for event in (_event(1, cites=[CITED]), other))
        shard.write_bytes(raw)
        entry = {**json.loads(manifest)["shards"][0], "byte_count": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        assert _verdict(folder, _rewrite(folder, shards=[entry])) == "conflicting_records"
        shard.write_bytes(original)
        (folder / "manifest.json").write_bytes(manifest)


def test_an_expired_artifact_is_not_exported(tmp_path: Path) -> None:
    source = evidence.ArtifactSource(tmp_path / "result.txt", None, "2026-08-01T00:00:00Z")
    with pytest.raises(EvidenceRefused, match="^expired"):
        _export(tmp_path, artifacts=[source])
    assert not (tmp_path / "set").exists()


def test_one_name_or_artifact_given_twice_is_refused(tmp_path: Path) -> None:
    shard = _shard(tmp_path / "one", [_event(1, cites=[CITED])])
    other = _shard(tmp_path / "two", [_event(2)])
    artifact = evidence.ArtifactSource(tmp_path / "result.txt", None, None)
    for changed in ({"shards": [shard, other]}, {"artifacts": [artifact, artifact]}):
        with pytest.raises(EvidenceRefused, match="^invalid_export"):
            _export(tmp_path, **changed)


def test_a_linked_folder_and_an_uncited_artifact_are_refused(tmp_path: Path) -> None:
    folder, digest = _export(tmp_path)
    (folder / "shards").rename(tmp_path / "elsewhere")
    (folder / "shards").symlink_to(tmp_path / "elsewhere")
    assert _verdict(folder, digest) == "unlisted_file"
    (folder / "shards").unlink()
    (tmp_path / "elsewhere").rename(folder / "shards")
    verify_export(folder, digest, scope=SCOPE, now=NOW)

    extra = b"nobody cites this"
    name = hashlib.sha256(extra).hexdigest()
    (folder / "artifacts/sha256" / name).write_bytes(extra)
    [kept] = json.loads((folder / "manifest.json").read_bytes())["artifacts"]
    added = _reference(
        artifact={"kind": "artifact", "scope": SCOPE, "artifact_id": f"artifact:sha256:{name}"}, byte_count=len(extra)
    )
    assert _verdict(folder, _rewrite(folder, artifacts=[kept, added])) == "corrupted"
