"""The generated contract, and the small validator that reads it at run time."""
from __future__ import annotations

import copy
import hashlib
import json
import random
import re
import tomllib
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from auditctl import contract
from auditctl.central import prepare_observation
from auditctl.vuoro_adapter import catalog_operation_specs

ROOT = Path(__file__).parents[1]
BUNDLE = ROOT / "auditctl/evidence_contract"
CATALOG = {spec["name"]: spec for spec in catalog_operation_specs()}
OLD_CATALOG = {
    spec["name"]: spec
    for spec in json.loads((ROOT / "tests/fixtures/catalog-0.3.0.json").read_text())
}
HEX = "0123456789abcdef" * 4
UUID = "40b89732-b2c7-4f60-98c2-199a960c2a20"
EVENT_ID = "ad:01HWXYZ0000000000000000001"


def test_committed_bundle_is_the_generated_one() -> None:
    raw = (BUNDLE / "integrity.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == contract.INTEGRITY_SHA256
    recorded = json.loads(raw)["files"]
    present = {
        path.relative_to(BUNDLE).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in BUNDLE.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.name != "integrity.json"
    } | {
        path.relative_to(BUNDLE).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in BUNDLE.glob("clients/python/*/data/integrity.json")
    }
    assert present == recorded


def test_loading_refuses_changed_schema_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contract, "INTEGRITY_SHA256", "0" * 64)
    with pytest.raises(RuntimeError, match="integrity"):
        contract._load()


# --- keywords ---------------------------------------------------------------

@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "format": "uuid"},
        {"type": "integer", "multipleOf": 2},
        {"properties": {"a": {"oneOf": [{"type": "string"}]}}},
        {"type": "array", "prefixItems": []},
        {"type": "array", "items": {"uniqueItems": True}},
        {"type": "imaginary"},
        {"additionalProperties": {"exclusiveMinimum": 1}},
        {"$ref": "missing.json"},
        {"$ref": "#/$defs/x"},
        # Here another keyword could evaluate properties, so "unevaluated" would mean more.
        {"properties": {}, "anyOf": [{"type": "object"}], "unevaluatedProperties": {"not": {}}},
        {"$ref": "Known.json", "unevaluatedProperties": {"not": {}}},
        True,
    ],
    ids=str,
)
def test_a_schema_the_validator_cannot_honour_is_refused_when_loading(schema) -> None:
    known = {"$id": "Known.json", "type": "object"}
    with pytest.raises(contract.UnsupportedSchema):
        contract.Validator({"Known": known, "Bad": {"$id": "Bad.json", "properties": {"x": schema}}})


def test_a_new_keyword_in_the_bundle_stops_loading() -> None:
    bundle = json.loads((BUNDLE / "schema/contract.schema.json").read_text())
    contract.Validator(bundle["$defs"])
    bundle["$defs"]["Text"]["format"] = "uuid"
    with pytest.raises(contract.UnsupportedSchema, match="format"):
        contract.Validator(bundle["$defs"])


# --- agreement with jsonschema ----------------------------------------------

def _reference(schema: dict, defs: dict) -> Draft202012Validator:
    """The same schema for jsonschema: resource names become local definitions."""
    def local(node):
        if isinstance(node, dict):
            return {
                key: f"#/$defs/{value.removesuffix('.json')}" if key == "$ref" else local(value)
                for key, value in node.items() if key not in ("$id", "$schema")
            }
        return [local(item) for item in node] if isinstance(node, list) else node
    return Draft202012Validator({**local(schema), "$defs": {k: local(v) for k, v in defs.items()}})


def _agree(name_or_schema, defs, value) -> bool:
    validator = contract.Validator(defs) if defs is not contract.DEFINITIONS else contract.VALIDATOR
    schema = defs[name_or_schema] if isinstance(name_or_schema, str) else name_or_schema
    expected = _reference(schema, defs).is_valid(value)
    actual = validator.problem(schema, value) is None
    assert actual is expected, (name_or_schema, value, validator.problem(schema, value))
    return expected


SMALL = {
    "One": {"$id": "One.json", "const": 1},
    "True": {"$id": "True.json", "const": True},
    "Enum": {"$id": "Enum.json", "enum": [1, "1", None, [1], {"a": 1}]},
    "Integer": {"$id": "Integer.json", "type": "integer", "minimum": 1, "maximum": 100},
    "Number": {"$id": "Number.json", "type": "number"},
    "Bool": {"$id": "Bool.json", "type": "boolean"},
    "Text": {"$id": "Text.json", "type": "string", "minLength": 1, "maxLength": 2},
    "Line": {"$id": "Line.json", "type": "string", "pattern": "^a\\n?(?![\\s\\S])"},
    "List": {"$id": "List.json", "type": "array", "items": {"$ref": "Integer.json"}, "maxItems": 2},
    "Union": {"$id": "Union.json", "anyOf": [{"$ref": "One.json"}, {"$ref": "Text.json"}]},
    "Closed": {
        "$id": "Closed.json", "type": "object", "additionalProperties": False,
        "properties": {"a": {"$ref": "Integer.json"}, "b": {"$ref": "Union.json"}}, "required": ["a"],
    },
    "Sealed": {
        "$id": "Sealed.json", "type": "object", "unevaluatedProperties": {"not": {}},
        "properties": {"a": {"$ref": "Closed.json"}},
    },
    "Typed": {"$id": "Typed.json", "additionalProperties": {"type": "integer"}, "properties": {"s": {"type": "string"}}},
    "Open": {"$id": "Open.json", "type": "object", "properties": {}, "unevaluatedProperties": {}},
    "Not": {"$id": "Not.json", "not": {"type": "string"}},
    "Many": {"$id": "Many.json", "type": ["integer", "null"]},
}
ATOMS = [
    None, True, False, 0, 1, 1.0, 1.5, -1, 100, 100.0, 101, 2**53, 2**53 + 1, 1e300, "", "1", "a", "a\n", "a\nb",
    "ab", "abc", "\U0001f600\U0001f600", [], [1], [1.0], [True], [1, 2, 3], {}, {"a": 1}, {"a": 1.0}, {"a": True},
    {"a": 1, "b": "x"}, {"a": 1, "b": True}, {"a": 1, "c": 1}, {"b": 1}, {"a": {"a": 1}}, {"a": {"a": True}},
    {"s": "x", "t": 1}, {"s": 1}, {"t": True},
]


@pytest.mark.parametrize("name", SMALL)
def test_validator_agrees_with_jsonschema_on_edge_values(name: str) -> None:
    verdicts = {_agree(name, SMALL, value) for value in ATOMS}
    assert verdicts == {True, False} or name in {"Not"} and False in verdicts


def _sample(schema: dict, rng: random.Random):
    """A value that the schema should accept."""
    if "$ref" in schema:
        return _sample(contract.DEFINITIONS[schema["$ref"].removesuffix(".json")], rng)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return rng.choice(schema["enum"])
    if "anyOf" in schema:
        return _sample(rng.choice(schema["anyOf"]), rng)
    if "pattern" in schema:
        for text in SAMPLES:
            if _reference(schema, {}).is_valid(text):
                return text
        raise AssertionError(f"no sample for {schema['pattern']}")
    kind = schema["type"]
    if kind == "object":
        required = schema.get("required", ())
        value = {
            key: _sample(child, rng) for key, child in schema["properties"].items()
            if key in required or rng.random() < 0.5
        }
        if schema.get("unevaluatedProperties") == {}:
            value["unknown"] = rng.choice(ATOMS)
        return value
    if kind == "array":
        return [_sample(schema["items"], rng) for _ in range(rng.randint(0, 2))]
    return {
        "string": lambda: rng.choice(["x", "\u00e9", "\U0001f600 y"]),
        "integer": lambda: rng.randint(schema.get("minimum", -5), min(schema.get("maximum", 90), 90)),
        "number": lambda: rng.choice([1, 1.5]),
        "boolean": lambda: rng.random() < 0.5,
        "null": lambda: None,
    }[kind]()


SAMPLES = [
    HEX, UUID, EVENT_ID, "2026-07-21T12:00:00Z", "events-2026-07-21.ndjson", f"artifact:sha256:{HEX}",
    "01HWXYZ0000000000000000001", "0", "1.5", "aGk=", "req_01HWXYZ0000000000000000001",
    "run_01HWXYZ0000000000000000001", "inv_01HWXYZ0000000000000000001", "att_01HWXYZ0000000000000000001",
    "example.kind", "example/v1",
]


def _damage(value, rng: random.Random):
    """One random change somewhere inside the value."""
    if isinstance(value, dict) and value and rng.random() < 0.85:
        key = rng.choice(list(value))
        roll = rng.random()
        if roll < 0.2:
            return {k: v for k, v in value.items() if k != key}
        if roll < 0.35:
            return {**value, "unexpected": rng.choice(ATOMS)}
        return {**value, key: _damage(value[key], rng)}
    if isinstance(value, list) and value and rng.random() < 0.7:
        index = rng.randrange(len(value))
        return [*value[:index], _damage(value[index], rng), *value[index + 1:]]
    if isinstance(value, str) and rng.random() < 0.5:
        return rng.choice([value + "\n", value + " ", value.upper(), value[:-1]])
    if type(value) is int and rng.random() < 0.5:
        return rng.choice([float(value), bool(value), -value, str(value)])
    return rng.choice(ATOMS)


@pytest.mark.parametrize("name", contract.DEFINITIONS)
def test_validator_agrees_with_jsonschema_on_generated_values(name: str) -> None:
    rng = random.Random(name)
    schema = contract.DEFINITIONS[name]
    reference = _reference(schema, contract.DEFINITIONS)
    refused = 0
    for _ in range(60):
        value = _sample(schema, rng)
        assert reference.is_valid(value), value
        assert contract.VALIDATOR.problem(schema, value) is None
        for _ in range(3):
            value = _damage(value, rng)
            expected = reference.is_valid(value)
            assert (contract.VALIDATOR.problem(schema, value) is None) is expected, value
            refused += not expected
    assert refused or schema.get("unevaluatedProperties") == {} and not schema["properties"]


def test_a_refusal_names_the_place_and_never_the_input() -> None:
    secret = "FAKE-CREDENTIAL-planted-by-a-test"
    event = _sample(contract.DEFINITIONS["SubmittedEvent"], random.Random(1))
    for changed, expected in (
        ({**event, "ts": secret}, "observation.ts: pattern"),
        ({**event, secret: 1}, "observation: unknown field"),
        ({**event, "payload": {**event["payload"], secret: 1}}, "observation.payload: unknown field"),
        ({**event, "refs": ["wi:1", {secret: secret}]}, "observation.refs[1]: type"),
        ({k: v for k, v in event.items() if k != "actor"}, "observation: missing actor"),
        ({**event, "detail": {secret: 1}}, "observation.detail: no alternative matches"),
    ):
        with pytest.raises(contract.ContractViolation) as refused:
            contract.check("SubmitRequest", {"observation": changed})
        assert str(refused.value) == expected


# --- the served catalog -----------------------------------------------------

def test_catalog_schemas_are_the_contract_and_nothing_else() -> None:
    manifest = json.loads((BUNDLE / "operation-manifest.json").read_text())["operations"]
    assert set(CATALOG) == set(OLD_CATALOG) == {op["path"][1:] for op in manifest.values()}
    rng = random.Random(7)
    for operation in manifest.values():
        spec = CATALOG[operation["path"][1:]]
        for side, name in (("input_schema", operation["request"]), ("result_schema", operation["responses"]["200"])):
            served = Draft202012Validator(spec[side])
            source = contract.DEFINITIONS[name.removesuffix(".json")]
            reference = _reference(source, contract.DEFINITIONS)
            for _ in range(80):
                value = _sample(source, rng)
                for _ in range(4):
                    assert served.is_valid(value) is reference.is_valid(value), (spec["name"], side, value)
                    value = _damage(value, rng)


def test_catalog_keeps_names_authority_and_transport_semantics() -> None:
    for name, old in OLD_CATALOG.items():
        for key in set(old) - {"input_schema", "result_schema"}:
            assert CATALOG[name][key] == old[key], (name, key)


def _old_inputs(rng: random.Random):
    """Requests written for the released 0.3.0 catalog, in the spellings it let through."""
    event = {
        "id": EVENT_ID, "ts": "2026-07-21x12:00Z", "type": "t", "actor": "a", "summary": "s",
        "refs": ["wi:1"], "source": "x", "metadata": {"n": 2**60, "f": 1e300, "deep": [{"a": None}]},
        "created_at": "2026-07-21Z", "event_id": EVENT_ID, "schema_version": 1, "record_class": "observation",
        "origin_stream_id": UUID.upper(), "origin_seq": 1, "event_type": "t", "runtime_session_id": None,
        "occurred_at": "2026-07-21x12:00Z", "basis_revision": "r", "correlation_id": None,
        "causation_id": None, "payload_sha256": HEX,
        "payload": {"summary": "s", "detail": None, "refs": ["wi:1"], "source": "x", "metadata": {}},
    }
    yield "audit.observation.submit", {"observation": event}
    yield "audit.observation.submit", {"observation": {**event, "id": EVENT_ID + "\n", "event_id": EVENT_ID + "\n"}}
    yield "audit.observation.submit", {"observation": {**event, "schema_version": 1.0, "detail": "d"}}
    yield "audit.receipt.lookup", {"receipt_id": f"urn:uuid:{UUID}"}
    yield "audit.receipt.lookup", {"event_id": EVENT_ID}
    for query in ({}, {"after_offset": 2**53 + 1}, {"limit": 100, "event_type": None}, {"limit": 1.0},
                  {"origin_stream_id": "{" + UUID + "}", "event_type": "t"}, {"origin_stream_id": None}):
        yield "audit.observation.list", query
    yield "audit.stream.status", {"origin_stream_id": UUID.replace("-", "")}
    yield "audit.schema.compatibility", {}


def test_every_request_the_released_catalog_accepts_is_still_accepted() -> None:
    rng, compared, refused_later = random.Random(3), 0, set()
    for name, request in _old_inputs(rng):
        old = Draft202012Validator(OLD_CATALOG[name]["input_schema"])
        new = Draft202012Validator(CATALOG[name]["input_schema"])
        assert old.is_valid(request), (name, request)
        for _ in range(400):
            value = _damage(copy.deepcopy(request), rng)
            if old.is_valid(value):
                compared += 1
                if not new.is_valid(value):
                    # Only what the handler then refused every time: a timestamp without
                    # its final Z, and a payload digest with a newline after it.
                    assert name == "audit.observation.submit", value
                    with pytest.raises(ValueError):
                        prepare_observation(value["observation"])
                    refused_later.add(contract.VALIDATOR.problem(
                        contract.DEFINITIONS["SubmitRequest"], value))
    assert compared > 500
    assert refused_later <= {
        "observation.ts: pattern", "observation.created_at: pattern", "observation.occurred_at: pattern",
        "observation.payload_sha256: pattern",
    }


def test_the_package_ships_the_schemas_and_not_the_generated_clients() -> None:
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]
    # The clients need packages that auditctl does not install.
    assert settings["include-package-data"] is False
    assert settings["packages"]["find"]["exclude"] == ["auditctl.evidence_contract*"]
    shipped = {
        path.relative_to(BUNDLE).as_posix()
        for pattern in settings["package-data"]["auditctl"] for path in (ROOT / "auditctl").glob(pattern)
    }
    assert shipped == {
        "integrity.json", "operation-manifest.json", "schema/contract.schema.json",
    }


def test_every_refusal_of_the_adapter_is_a_typed_error_of_the_contract() -> None:
    raised = set(re.findall(r'"(audit-[a-z-]+)"', (ROOT / "auditctl/vuoro_adapter.py").read_text()))
    typed = {
        code
        for operation in contract.OPERATIONS.values()
        for status, name in operation["responses"].items() if status != "200"
        for code in _codes(contract.DEFINITIONS[name.removesuffix(".json")]["properties"]["code"])
    }
    assert raised == typed


def _codes(schema: dict) -> list[str]:
    if "$ref" in schema:
        return _codes(contract.DEFINITIONS[schema["$ref"].removesuffix(".json")])
    if "anyOf" in schema:
        return [code for item in schema["anyOf"] for code in _codes(item)]
    return schema.get("enum") or [schema["const"]]


def test_a_changed_schema_file_is_not_loaded(tmp_path: Path, monkeypatch) -> None:
    copied = tmp_path / "evidence_contract"
    (copied / "schema").mkdir(parents=True)
    for name in ("integrity.json", "operation-manifest.json", "schema/contract.schema.json"):
        (copied / name).write_bytes((BUNDLE / name).read_bytes())
    monkeypatch.setattr(contract.resources, "files", lambda _: tmp_path)
    contract._load()
    for name in ("integrity.json", "operation-manifest.json", "schema/contract.schema.json"):
        original = (copied / name).read_bytes()
        (copied / name).write_bytes(original + b"\n")
        with pytest.raises(RuntimeError, match="integrity"):
            contract._load()
        (copied / name).write_bytes(original)
