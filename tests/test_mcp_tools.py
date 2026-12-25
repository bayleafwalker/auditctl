"""Generated MCP tool definitions for the served audit observation sink."""
from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from auditctl import contract
from auditctl.central import prepare_observation
from auditctl.validation import validate_event_object, validate_refs
from auditctl.vuoro_adapter import (
    READ_AUTHORITY,
    SUBMIT_AUTHORITY,
    catalog_operation_specs,
)

ROOT = Path(__file__).parents[1]
BUNDLE = ROOT / "auditctl/evidence_contract"
SOURCE = json.loads((ROOT / "contracts/evidence/contract.json").read_text())
TOOLSET = json.loads((BUNDLE / "mcp-tools.json").read_text())
MANIFEST = json.loads((BUNDLE / "operation-manifest.json").read_text())
RETAINED = json.loads(
    (ROOT / "contracts/retained/auditctl-evidence-1.0.0/mcp-tools.json").read_text()
)
FLAKE = json.loads((ROOT / "tests/fixtures/flake-observation.json").read_text())
CATALOG = {spec["name"]: spec for spec in catalog_operation_specs()}

EXPECTED = {
    "submitObservation": {
        "name": "audit_observation_submit",
        "intent": "proposal",
        "path": "/audit.observation.submit",
        "catalog": "audit.observation.submit",
        "authority": SUBMIT_AUTHORITY,
        "handler": "submit_observation",
    },
    "lookupReceipt": {
        "name": "audit_receipt_lookup",
        "intent": "read",
        "path": "/audit.receipt.lookup",
        "catalog": "audit.receipt.lookup",
        "authority": READ_AUTHORITY,
        "handler": "lookup_receipt",
    },
    "listObservations": {
        "name": "audit_observation_list",
        "intent": "read",
        "path": "/audit.observation.list",
        "catalog": "audit.observation.list",
        "authority": READ_AUTHORITY,
        "handler": "read_observations",
    },
    "streamStatus": {
        "name": "audit_stream_status",
        "intent": "read",
        "path": "/audit.stream.status",
        "catalog": "audit.stream.status",
        "authority": READ_AUTHORITY,
        "handler": "stream_status",
    },
    "schemaCompatibility": {
        "name": "audit_schema_compatibility",
        "intent": "read",
        "path": "/audit.schema.compatibility",
        "catalog": "audit.schema.compatibility",
        "authority": READ_AUTHORITY,
        "handler": "schema_compatibility",
    },
}

PROPOSED_CLOUD_SCOPES = {
    "audit_observation_submit": "vuoro:audit.observation.submit",
    "audit_receipt_lookup": "vuoro:audit.read",
    "audit_observation_list": "vuoro:audit.read",
    "audit_stream_status": "vuoro:audit.read",
    "audit_schema_compatibility": "vuoro:audit.read",
}


def test_retained_1_0_0_sidecar_records_the_historical_empty_tool_list() -> None:
    assert RETAINED["contractVersion"] == "1.0.0"
    assert RETAINED["tools"] == []


def test_source_maps_every_public_operation_to_one_mcp_tool() -> None:
    assert SOURCE["contractVersion"] == "1.1.0"
    assert set(SOURCE["exposures"]) == set(EXPECTED)
    assert set(SOURCE["mcpTools"]) == set(EXPECTED)
    assert all(exposure == "public" for exposure in SOURCE["exposures"].values())
    names = [mapping["name"] for mapping in SOURCE["mcpTools"].values()]
    assert len(names) == len(set(names))
    for operation, expected in EXPECTED.items():
        mapping = SOURCE["mcpTools"][operation]
        assert mapping["name"] == expected["name"]
        assert mapping["intent"] == expected["intent"]


def test_generated_sidecar_lists_the_five_audit_tools() -> None:
    assert TOOLSET["schemaVersion"] == "vuoro-mcp-toolset/v1"
    assert TOOLSET["contractId"] == "auditctl-evidence/v1"
    assert TOOLSET["contractVersion"] == "1.1.0"
    assert TOOLSET["projectionRequirementsVersion"] == "mcp-toolset-projection/v1"
    tools = {tool["binding"]["operationId"]: tool for tool in TOOLSET["tools"]}
    assert set(tools) == set(EXPECTED)
    assert {tool["name"] for tool in TOOLSET["tools"]} == {
        expected["name"] for expected in EXPECTED.values()
    }
    for operation, expected in EXPECTED.items():
        tool = tools[operation]
        manifest = MANIFEST["operations"][operation]
        catalog = CATALOG[expected["catalog"]]
        assert tool["name"] == expected["name"]
        assert tool["intent"] == expected["intent"]
        assert tool["binding"]["path"] == expected["path"] == manifest["path"]
        assert tool["binding"]["method"] == "POST"
        assert manifest["exposure"] == "public"
        assert catalog["required_authority"] == expected["authority"]
        assert catalog["execution_semantics"] == (
            "write" if expected["intent"] == "proposal" else "read"
        )
        schema = tool["inputSchema"]
        Draft202012Validator.check_schema(schema)
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        request = contract.DEFINITIONS[manifest["request"].removesuffix(".json")]
        assert set(schema["properties"]) == set(request.get("properties", {}))
        assert schema["required"] == sorted(request.get("required", []))


def test_submit_is_the_only_proposal_and_reads_stay_separate() -> None:
    intents = {tool["name"]: tool["intent"] for tool in TOOLSET["tools"]}
    assert intents["audit_observation_submit"] == "proposal"
    assert {name for name, intent in intents.items() if intent == "read"} == {
        "audit_receipt_lookup",
        "audit_observation_list",
        "audit_stream_status",
        "audit_schema_compatibility",
    }
    assert set(PROPOSED_CLOUD_SCOPES) == set(intents)
    assert PROPOSED_CLOUD_SCOPES["audit_observation_submit"] != PROPOSED_CLOUD_SCOPES[
        "audit_observation_list"
    ]
    submit = CATALOG["audit.observation.submit"]
    assert submit["idempotency"] == "required"
    assert all(
        CATALOG[expected["catalog"]]["idempotency"] == "not-allowed"
        for expected in EXPECTED.values()
        if expected["intent"] == "read"
    )


def test_flake_observation_fixture_is_an_admissible_submit_record() -> None:
    observation = FLAKE["observation"]
    contract.check("SubmitRequest", {"observation": observation})
    validate_event_object(observation)
    prepared = prepare_observation(observation)
    assert observation["record_class"] == "observation"
    assert observation["actor"] == "bot:kotona/flake"
    assert observation["source"] == "flake"
    assert observation["metadata"]["finding_id"] == "flake.recurring.mcp-audit-tools"
    assert observation["metadata"]["observed_on"] == "2026-12-25"
    assert observation["occurred_at"] == observation["ts"] == "2026-12-25T11:32:46Z"
    validate_refs(observation["refs"])
    assert observation["refs"] == [
        "sha:4d94fc01400c3f0106bdc69d372916a2d546aac6",
        "pr:10",
    ]
    assert FLAKE["idempotency_key"] == (
        f"{observation['origin_stream_id']}:{observation['origin_seq']}:{observation['event_id']}"
    )
    submit = next(
        tool for tool in TOOLSET["tools"] if tool["name"] == "audit_observation_submit"
    )
    Draft202012Validator(submit["inputSchema"]).validate({"observation": observation})
    assert prepared.event_id == observation["event_id"]
    assert prepared.origin_seq == 1


def test_a_bare_date_or_url_is_not_an_admissible_evidence_pointer() -> None:
    for ref in ("2026-12-25", "https://github.com/bayleafwalker/vuoro-cloud/pull/10"):
        try:
            validate_refs([ref])
        except ValueError as error:
            assert "invalid ref" in str(error)
        else:
            raise AssertionError(ref)
