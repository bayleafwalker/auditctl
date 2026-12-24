"""Read one authored shard line with the decoder that its own version selects.

The result links to the original by the digest of its exact bytes. Nothing is
repaired, defaulted or restamped: a derived digest is reported beside the line's own.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from . import contract
from .central import prepare_observation
from .source_preflight import SourcePreflightError, _json
from .validation import ENVELOPE_FIELDS, validate_event_object


class RecordRefused(ValueError):
    """Says why a line cannot be read, without quoting it."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(f"{code}: {detail}")


@dataclass(frozen=True)
class DecodedRecord:
    form: str
    schema: str
    event: dict[str, Any]
    raw_line_sha256: str
    #: None for a line from before the envelope: it never stated a class.
    record_class: str | None
    #: The auditctl-central-v1 digest, or None when that domain does not cover the line.
    record_sha256: str | None
    record_digest_problem: str | None


#: Retained for good. A new version adds a row and never changes one.
_FORMS = {0: ("auditctl-event/v0", "RecordedEventV0"), 1: ("auditctl-event/v1", "RecordedEventV1")}


def _version(event: dict[str, Any]) -> int:
    present = ENVELOPE_FIELDS & event.keys()
    if not present:
        return 0
    if present != ENVELOPE_FIELDS:
        raise RecordRefused("incomplete_envelope", f"{len(ENVELOPE_FIELDS - present)} field(s) missing")
    version = event["schema_version"]
    # Releases up to 0.2.0 compared in Python, where true and 1.0 are 1.
    if version == 1:
        return 1
    if type(version) is int:
        text = str(version)
        named = text if len(text) <= 20 else f"of {len(text.lstrip('-'))} digits"
    else:
        named = f"of type {type(version).__name__}"
    raise RecordRefused("unknown_version", f"schema_version {named}")


def decode_line(raw_line: bytes) -> DecodedRecord:
    """Decode exact line bytes. Pass the line ending too: the raw digest covers it."""
    try:
        event = _json(raw_line, label="record")
    except SourcePreflightError as exc:
        raise RecordRefused("not_json", str(exc)) from None
    if not isinstance(event, dict):
        raise RecordRefused("not_json", "a record must be a JSON object")
    version = _version(event)
    form, schema = _FORMS[version]
    try:
        contract.check(schema, event)
        validate_event_object(event)
    except (TypeError, ValueError) as exc:
        raise RecordRefused("invalid_record", str(exc)) from None
    record_sha256 = problem = None
    if version == 0:
        problem = "a record without an envelope has no record digest"
    else:
        try:
            record_sha256 = prepare_observation(event).record_sha256
        except ValueError as exc:
            problem = str(exc)
    return DecodedRecord(
        form=form,
        schema=schema,
        event=event,
        raw_line_sha256=hashlib.sha256(raw_line).hexdigest(),
        record_class=event.get("record_class"),
        record_sha256=record_sha256,
        record_digest_problem=problem,
    )
