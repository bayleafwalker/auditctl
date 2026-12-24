"""Old and new records, read by the decoder that their own version selects."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from click.testing import CliRunner

from auditctl import contract, db
from auditctl.cli import cli
from auditctl.records import RecordRefused, decode_line
from auditctl.validation import with_observation_envelope

ROOT = Path(__file__).parents[1]
VECTORS = json.loads((ROOT / "verification/vectors/auditctl-central-v1.json").read_text(encoding="utf-8"))
SECRET = "FAKE-CREDENTIAL-planted-by-a-test"
CONTEXT = {
    "repo_id": "r", "repo_root": "/r", "artifacts_root": "/r", "published_from": "/r",
    "resolution_source": "git",
}


def _event(**changed) -> dict:
    return {
        "id": "ad:00000000000000000000000001", "ts": "2026-07-21T12:00:00Z", "type": "t", "actor": "a",
        "summary": "s", "detail": None, "refs": [], "source": "x", "metadata": {"n": 1},
        "created_at": "2026-07-21T12:00:01Z", **changed,
    }


def _enveloped(base: dict | None = None, *, decision: bool = False, **changed) -> dict:
    return {
        **with_observation_envelope(
            base or _event(), origin_stream_id="40b89732-b2c7-4f60-98c2-199a960c2a20", origin_seq=1,
            record_class="decision" if decision else "observation",
        ),
        **changed,
    }


def _line(event) -> bytes:
    return json.dumps(event).encode() + b"\n"


OLD = {
    "ts-without-seconds": {"ts": "2026-07-21T12:00Z"},
    "ts-with-space": {"ts": "2026-07-21 12:00:00Z"},
    "ts-date-only": {"ts": "2026-07-21Z"},
    "id-with-newline": {"id": "ad:00000000000000000000000001\n"},
    "no-detail": {},
    "context-of-five": {"resolved_context": CONTEXT},
    "context-of-six": {"resolved_context": {**CONTEXT, "stream_class": "fixture"}},
    "unknown-field": {"later_field": {"keep": [1, 1.0, True]}},
}


@pytest.mark.parametrize("enveloped", [False, True], ids=["v0", "v1"])
@pytest.mark.parametrize("name", OLD)
def test_each_historical_form_decodes_with_its_retained_schema(name: str, enveloped: bool) -> None:
    event = _event(**OLD[name])
    if enveloped:
        event = _enveloped(event)
    if name == "no-detail":
        del event["detail"]
    raw = _line(event)
    record = decode_line(raw)
    assert record.form == ("auditctl-event/v1" if enveloped else "auditctl-event/v0")
    assert record.schema == ("RecordedEventV1" if enveloped else "RecordedEventV0")
    assert record.schema in contract.DEFINITIONS
    assert json.dumps(record.event) == json.dumps(event)
    assert record.raw_line_sha256 == hashlib.sha256(raw).hexdigest()
    assert record.record_class == ("observation" if enveloped else None)
    assert (record.record_sha256 is not None) is enveloped


@pytest.mark.parametrize("altered", [{"schema_version": True}, {"schema_version": 1.0}, "payload"], ids=str)
def test_old_lines_with_another_number_type_decode_without_a_record_digest(altered) -> None:
    event = _enveloped()
    event = {**event, "payload": {**event["payload"], "metadata": {"n": True}}} if altered == "payload" else {**event, **altered}
    record = decode_line(_line(event))
    assert json.dumps(record.event) == json.dumps(event)
    assert record.record_sha256 is None and record.record_digest_problem


def test_a_decision_stays_a_decision() -> None:
    record = decode_line(_line(_enveloped(decision=True)))
    assert record.record_class == "decision"


@pytest.mark.parametrize("item", VECTORS["records"], ids=lambda item: item["name"])
def test_every_golden_record_decodes_to_its_frozen_digests(item: dict) -> None:
    record = decode_line(item["line"].encode() + b"\n")
    assert record.raw_line_sha256 == item["raw_line_sha256"]
    assert record.record_sha256 == item["record_sha256"]


@pytest.mark.parametrize(
    "version, named",
    [(2, "schema_version 2"), (0, "schema_version 0"), (-1, "schema_version -1"), (1.5, "schema_version of type float"),
     (False, "schema_version of type bool"), ("1", "schema_version of type str"), (None, "schema_version of type NoneType"),
     (SECRET, "schema_version of type str"), ([SECRET], "schema_version of type list"),
     (10**60, "schema_version of 61 digits")],
    ids=lambda value: str(value)[:12],
)
def test_an_unknown_version_is_refused_by_name_and_not_guessed(version, named: str) -> None:
    # Everything else about the record is a valid version 1, so only a guess could accept it.
    with pytest.raises(RecordRefused) as refused:
        decode_line(_line(_enveloped(schema_version=version)))
    assert refused.value.code == "unknown_version"
    assert str(refused.value) == f"unknown_version: {named}"


@pytest.mark.parametrize(
    "raw, code",
    [
        (b"{", "not_json"), (b"[]\n", "not_json"), (b"\xff\n", "not_json"), (b"\n", "not_json"),
        (b'{"id":1,"id":2}\n', "not_json"), (b'{"a":NaN}\n', "not_json"),
        (_line({k: v for k, v in _enveloped().items() if k != "schema_version"}), "incomplete_envelope"),
        (_line({**_event(), "origin_seq": 1}), "incomplete_envelope"),
        (_line(_enveloped(payload_sha256="0" * 64)), "invalid_record"),
        (_line(_enveloped(record_class="command")), "invalid_record"),
        (_line(_event(ts=SECRET)), "invalid_record"),
        (_line(_event(resolved_context={"repo_id": "r"})), "invalid_record"),
        (_line(_enveloped()) * 2, "not_json"),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_a_damaged_record_is_refused_without_quoting_it(raw: bytes, code: str) -> None:
    with pytest.raises(RecordRefused) as refused:
        decode_line(raw)
    assert refused.value.code == code
    assert SECRET not in str(refused.value)


def test_a_number_too_long_for_python_is_refused() -> None:
    raw = _line(_event(metadata={"n": 7})).replace(b"7}", b"7" * 5000 + b"}")
    with pytest.raises(RecordRefused, match="not_json"):
        decode_line(raw)


def test_every_line_committed_in_this_repository_decodes() -> None:
    shards = sorted((ROOT / "_artifacts/auditctl/audit").glob("events-*.ndjson"))
    lines = [line for shard in shards for line in shard.read_bytes().splitlines(keepends=True)]
    assert lines
    for line in lines:
        record = decode_line(line)
        assert record.form == "auditctl-event/v1" and record.record_sha256


def test_a_new_event_is_a_published_event(repo_root: Path) -> None:
    added = CliRunner().invoke(cli, ["add", "--type", "t", "--actor", "a", "--summary", "s",
                                     "--ref", "wi:1", "--metadata", '{"n": 1.0}'])
    assert added.exit_code == 0, added.output
    [shard] = (repo_root / "_artifacts/example-repo/audit").iterdir()
    record = decode_line(shard.read_bytes())
    contract.check("PublishedEvent", record.event)
    contract.check("SubmitRequest", {"observation": record.event})


@pytest.mark.parametrize("version", range(1, len(db._MIGRATIONS) + 1))
def test_a_restored_old_ledger_reads_with_the_meaning_of_its_shard(repo_root: Path, version: int) -> None:
    """No storage migration is new here: the existing ones must keep every old value."""
    event = _event(detail="d", refs=["wi:1"], metadata={"n": 1, "f": 1.0, "t": True, "big": 2**60})
    if version >= 2:
        event = _enveloped(event, decision=True)
    if version >= 3:
        event["resolved_context"] = CONTEXT
    ledger = repo_root / ".auditctl/auditctl.db"
    ledger.parent.mkdir()
    conn = sqlite3.connect(ledger)
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (?)", (version,))
    for migrate in db._MIGRATIONS[:version]:
        migrate(conn)
    columns = [row[1] for row in conn.execute("PRAGMA table_info(audit_event)") if row[1] != "stream_class"]
    values = [event.get(name) for name in columns]
    conn.execute(
        f"INSERT INTO audit_event ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
        [json.dumps(value) if isinstance(value, (dict, list)) else value for value in values],
    )
    conn.commit()
    conn.close()

    listed = CliRunner().invoke(cli, ["list", "--json"])
    assert listed.exit_code == 0, listed.output
    [read] = json.loads(listed.output)
    record = decode_line(_line(event))
    assert {key: json.dumps(read[key], sort_keys=True) for key in event} == {
        key: json.dumps(value, sort_keys=True) for key, value in record.event.items()
    }
    # The restored row still gives the digest that the authored line had.
    assert decode_line(_line({key: read[key] for key in event})).record_sha256 == record.record_sha256


@pytest.mark.parametrize("version", [0, 1])
def test_the_retained_schema_decides(version: int, monkeypatch) -> None:
    event = {
        "id": "ad:01HWXYZ0000000000000000008", "ts": "2026-07-21T12:00:00Z", "type": "t", "actor": "a",
        "summary": "s", "detail": None, "refs": [], "source": "x", "metadata": {},
        "created_at": "2026-07-21T12:00:01Z",
    }
    if version:
        event = with_observation_envelope(
            event, origin_stream_id="40b89732-b2c7-4f60-98c2-199a960c2a20", origin_seq=1
        )
    line = json.dumps(event).encode()
    assert decode_line(line).schema == f"RecordedEventV{version}"
    asked = []

    def refuse(name: str, value: object) -> None:
        asked.append((name, value))
        raise contract.ContractViolation("by the schema")

    monkeypatch.setattr(contract, "check", refuse)
    with pytest.raises(RecordRefused, match="by the schema"):
        decode_line(line)
    assert asked == [(f"RecordedEventV{version}", event)]
