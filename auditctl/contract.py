"""The generated evidence contract, and a validator for exactly the schemas in it.

The schemas come from ``contracts/evidence/main.tsp``. This module adds no field and
no rule. It needs only the standard library, because local capture must not depend on
a validation package. A schema with a keyword that is not implemented here does not
load; tests compare the verdicts with ``jsonschema``.
"""
from __future__ import annotations

import hashlib
import json
import re
from importlib import resources
from typing import Any, Mapping

# Changes with each regeneration; contracts/generate.sh prints the new value.
INTEGRITY_SHA256 = "c7bd8aee5d3ead3c27b675be90ca87e40d84a987468733141a18f6b969fa7900"

_DIALECT = "https://json-schema.org/draft/2020-12/schema"
_ANNOTATIONS = {"$id", "$schema", "description"}
_KEYWORDS = _ANNOTATIONS | {
    "$ref", "type", "const", "enum", "anyOf", "not", "properties", "required",
    "additionalProperties", "unevaluatedProperties", "items", "maxItems", "minLength",
    "maxLength", "pattern", "minimum", "maximum",
}
_TYPES = {
    "object": lambda value: isinstance(value, dict),
    "array": lambda value: isinstance(value, list),
    "string": lambda value: isinstance(value, str),
    "boolean": lambda value: isinstance(value, bool),
    "null": lambda value: value is None,
    "number": lambda value: _number(value),
    "integer": lambda value: _number(value) and (isinstance(value, int) or value.is_integer()),
}


class UnsupportedSchema(ValueError):
    """A schema that this validator would not check completely."""


class ContractViolation(ValueError):
    """Names where a value departs from the contract, and never the value."""


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _same(left: Any, right: Any) -> bool:
    """JSON equality: 1 is 1.0, but true is not 1."""
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(map(_same, left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same(left[key], right[key]) for key in left)
    return left == right


class Validator:
    def __init__(self, definitions: Mapping[str, Any]) -> None:
        self._by_id = {schema["$id"]: schema for schema in definitions.values()}
        for schema in definitions.values():
            self._admit(schema)

    def _admit(self, schema: Any) -> None:
        if not isinstance(schema, dict):
            raise UnsupportedSchema("a schema must be an object")
        unknown = sorted(schema.keys() - _KEYWORDS)
        if unknown:
            raise UnsupportedSchema(f"keyword not implemented: {unknown[0]}")
        types = schema.get("type", [])
        if not set([types] if isinstance(types, str) else types) <= _TYPES.keys():
            raise UnsupportedSchema("unknown type")
        if "$ref" in schema and schema["$ref"] not in self._by_id:
            raise UnsupportedSchema("reference to an unknown schema")
        if "unevaluatedProperties" in schema and schema.keys() & {
            "$ref", "anyOf", "not", "additionalProperties"
        }:
            # Alone it means the same as additionalProperties.
            raise UnsupportedSchema("unevaluatedProperties beside a keyword that evaluates")
        for child in (*schema.get("properties", {}).values(), *schema.get("anyOf", [])):
            self._admit(child)
        for key in ("not", "items", "additionalProperties", "unevaluatedProperties"):
            if key in schema and not (key == "additionalProperties" and schema[key] is False):
                self._admit(schema[key])

    def problem(self, schema: Mapping[str, Any], value: Any, path: str = "") -> str | None:
        """The first departure as ``place: reason``, or None. Quotes only schema names."""
        def at(reason: str) -> str:
            return f"{path or 'value'}: {reason}"

        if "$ref" in schema:
            found = self.problem(self._by_id[schema["$ref"]], value, path)
            if found:
                return found
        if "type" in schema:
            types = schema["type"]
            if not any(_TYPES[kind](value) for kind in ([types] if isinstance(types, str) else types)):
                return at("type")
        if "const" in schema and not _same(schema["const"], value):
            return at("const")
        if "enum" in schema and not any(_same(item, value) for item in schema["enum"]):
            return at("enum")
        if "anyOf" in schema and all(self.problem(item, value, path) for item in schema["anyOf"]):
            return at("no alternative matches")
        if "not" in schema and self.problem(schema["not"], value, path) is None:
            return at("not allowed")
        if isinstance(value, str):
            if "pattern" in schema and re.search(schema["pattern"], value) is None:
                return at("pattern")
            if len(value) < schema.get("minLength", 0):
                return at("minLength")
            if len(value) > schema.get("maxLength", len(value)):
                return at("maxLength")
        elif _number(value):
            if value < schema.get("minimum", value):
                return at("minimum")
            if value > schema.get("maximum", value):
                return at("maximum")
        elif isinstance(value, list):
            if len(value) > schema.get("maxItems", len(value)):
                return at("maxItems")
            for index, item in enumerate(value if "items" in schema else ()):
                found = self.problem(schema["items"], item, f"{path}[{index}]")
                if found:
                    return found
        elif isinstance(value, dict):
            known = schema.get("properties", {})
            for key in schema.get("required", ()):
                if key not in value:
                    return at(f"missing {key}")
            for key, child in known.items():
                if key in value:
                    found = self.problem(child, value[key], f"{path}.{key}" if path else key)
                    if found:
                        return found
            others = schema.get("additionalProperties", schema.get("unevaluatedProperties", {}))
            for key in value.keys() - known.keys():
                if others is False or self.problem(others, value[key], path):
                    return at("unknown field")
        return None


def _load() -> tuple[dict[str, Any], dict[str, Any]]:
    root = resources.files("auditctl") / "evidence_contract"
    integrity = (root / "integrity.json").read_bytes()
    if hashlib.sha256(integrity).hexdigest() != INTEGRITY_SHA256:
        raise RuntimeError("evidence contract integrity record is not the reviewed one")
    files = json.loads(integrity)["files"]
    loaded = []
    for name in ("schema/contract.schema.json", "operation-manifest.json"):
        raw = root.joinpath(*name.split("/")).read_bytes()
        if hashlib.sha256(raw).hexdigest() != files[name]:
            raise RuntimeError(f"evidence contract integrity differs: {name}")
        loaded.append(json.loads(raw))
    return loaded[0]["$defs"], loaded[1]


DEFINITIONS, MANIFEST = _load()
VALIDATOR = Validator(DEFINITIONS)
OPERATIONS = {item["path"].removeprefix("/"): item for item in MANIFEST["operations"].values()}


def check(name: str, value: Any) -> None:
    """Raise ContractViolation unless ``value`` has the form of the named model."""
    found = VALIDATOR.problem(DEFINITIONS[name], value)
    if found:
        raise ContractViolation(found)


def _standalone(schema: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, child in schema.items():
        if key == "$ref":
            result = {**_standalone(DEFINITIONS[child.removesuffix(".json")]), **result}
        elif key == "properties":
            result[key] = {name: _standalone(item) for name, item in child.items()}
        elif key == "anyOf":
            result[key] = [_standalone(item) for item in child]
        elif key in ("not", "items"):
            result[key] = _standalone(child)
        elif key == "unevaluatedProperties":
            result["additionalProperties"] = child != {"not": {}}
        elif key not in ("$id", "$schema"):
            result[key] = child
    return result


def catalog_schemas(operation: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Request and result schemas in the reference-free form the served catalog takes."""
    entry = OPERATIONS[operation]
    return tuple(  # type: ignore[return-value]
        {"$schema": _DIALECT, **_standalone(DEFINITIONS[name.removesuffix(".json")])}
        for name in (entry["request"], entry["responses"]["200"])
    )
