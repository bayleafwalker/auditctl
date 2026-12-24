from __future__ import annotations

import json
import hashlib
import re
import uuid
from datetime import datetime, timezone
from typing import Any

VALID_REF_PREFIXES = ("wi:", "ka:", "ad:", "sha:", "pr:", "sprint:", "capsule:", "baseline:")
EVENT_ID_RE = re.compile(r"ad:[0-9A-HJKMNP-TV-Z]{26}\Z")
# Releases up to 0.2.0 also admitted one trailing newline. Shards are append-only,
# so what was admitted once must stay readable; nothing new may use it.
RECORDED_EVENT_ID_RE = re.compile(r"ad:[0-9A-HJKMNP-TV-Z]{26}\n?\Z")
SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
# The form for everything new. Python also parses other separators and shortened
# forms, and PostgreSQL reads some of those as a time-zone letter.
TIMESTAMP_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z\Z"
)
IMMUTABLE_RESULT_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
IMMUTABLE_RESULT_REF_RE = re.compile(r"^artifact:sha256:[0-9a-f]{64}$")
ACTIONQ_SESSION_EXIT_BOUNDS = {
    "phase": 32,
    "terminal_status": 64,
    "terminal_reason": 256,
    "dispatch_result_ref": 128,
    "dispatch_result_digest": 71,
}
#: How a dispatched unit ended. Shared vocabulary, not an ActionQ-owned one.
#:
#: It was written for the ActionQ daemon's `session.exit` projection and named after it.
#: That daemon was retired on 2026-08-22 and the vocabulary outlived it, so the name now
#: describes the first writer rather than the contract. Producers of `dispatch.exit` --
#: today the SubagentStop hook -- use the same codes, and must be validated against them.
TERMINAL_REASON_CODES = frozenset(
    {
        "completed",
        "process-exit",
        "start-failed",
        "cancelled",
        "timeout",
        "usage-limit",
        "crash-inferred",
    }
)
#: Retained name for the ActionQ result projection and its existing callers.
ACTIONQ_TERMINAL_REASON_CODES = TERMINAL_REASON_CODES
ACTIONQ_SESSION_ID_MAX_BYTES = 128

#: Bounds for the harness-sourced dispatch-exit record.
#:
#: Deliberately smaller in scope than ACTIONQ_SESSION_EXIT_BOUNDS: a hook observes that a
#: dispatched unit ended and why. It has no action id, no immutable result artifact, and no
#: authority to claim one. Requiring ActionQ's result-identity binding here would either
#: reject every honest hook record or invite a fabricated digest.
DISPATCH_EXIT_BOUNDS = {
    "terminal_reason": 256,
    "session": 128,
    "agent_id": 128,
    "project": 256,
}

#: The resolver's own account of the write, attached by `auditctl add` and by nothing else.
#:
#: Deliberately NOT part of ENVELOPE_FIELDS. That set is validated all-or-nothing -- if any
#: member is present every member must be -- so adding a field to it would invalidate every
#: event written before today, including the 1593 already on disk. This one is optional by
#: construction: absent on historical events, complete when present.
RESOLVED_CONTEXT_FIELDS = (
    "repo_id",
    "repo_root",
    "artifacts_root",
    "published_from",
    "resolution_source",
)

#: Whether a write belongs to the real stream or to a test one.
#:
#: Optional, and for the same reason RESOLVED_CONTEXT_FIELDS is optional as a whole:
#: events already carry the five-field form, so requiring a sixth would reject every
#: one of them. Required-when-present is the wrong rule here -- absent means `live`,
#: which is what every historical event was.
#:
#: A store that cannot tell its test data from its real data cannot make results
#: reconstructible, and until this existed nothing could: fixture and real events were
#: byte-structurally identical, so the only discriminator was the accidental shape of a
#: session id. The resolver attaches this; a publisher cannot forge it through a payload.
RESOLVED_CONTEXT_OPTIONAL_FIELDS = ("stream_class",)

STREAM_CLASSES = ("live", "fixture")
DEFAULT_STREAM_CLASS = "live"

#: What kind of statement a record makes.
#:
#: This store was observation-only by design: `as_record` states the rule as
#: "auditctl records conformance, it does not state desired state", and a single
#: permitted value enforced it. `decision` is admitted by an explicit owner ruling
#: (2026-09-01) making this the home of the settlement spine's Decision alongside
#: EvidenceSet.
#:
#: The vocabulary stays CLOSED, and record_class stays a queryable column rather
#: than a fact buried in a payload, because the reason for the original constraint
#: survives the ruling: a reader must still be able to separate what happened from
#: what someone concluded about it. Mixing the two irreversibly is the failure the
#: single value was preventing; being unable to tell them apart is what would
#: actually cost something.
RECORD_CLASSES = ("observation", "decision")
DEFAULT_RECORD_CLASS = "observation"
ENVELOPE_FIELDS = {
    "event_id",
    "schema_version",
    "record_class",
    "origin_stream_id",
    "origin_seq",
    "event_type",
    "runtime_session_id",
    "occurred_at",
    "basis_revision",
    "correlation_id",
    "causation_id",
    "payload",
    "payload_sha256",
}


def validate_timestamp(value: str) -> str:
    """Validate a timestamp that is about to be written or used as a query bound."""
    validate_recorded_timestamp(value)
    if TIMESTAMP_RE.match(value) is None:
        raise ValueError("invalid timestamp: expected YYYY-MM-DDTHH:MM:SS[.fraction]Z")
    return value


def validate_recorded_timestamp(value: str) -> str:
    """Accept every spelling that an existing shard line may already carry."""
    if not value.endswith("Z"):
        raise ValueError("timestamp must be an ISO UTC value ending in Z")
    try:
        datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        # Refusals name the field, never its content, and drop the cause because
        # datetime's own message quotes the value. A misplaced credential would
        # otherwise reach stderr, hook logs, adapter rejections and traces.
        raise ValueError("invalid timestamp: not an ISO UTC value") from None
    return value


def parse_timestamp(value: str) -> datetime:
    """Parse a recorded UTC timestamp, including optional fractional seconds."""
    parsed = datetime.fromisoformat(validate_recorded_timestamp(value)[:-1] + "+00:00")
    # In a date without a time Python reads the "+" as the separator, not an offset.
    return parsed.replace(tzinfo=timezone.utc)


def validate_event_id(value: str) -> str:
    if not RECORDED_EVENT_ID_RE.match(value):
        raise ValueError("invalid audit event id: expected ad:<26-character ULID>")
    return value


def validate_refs(refs: list[str]) -> list[str]:
    for position, ref in enumerate(refs, start=1):
        if not ref.startswith(VALID_REF_PREFIXES):
            prefixes = ", ".join(VALID_REF_PREFIXES)
            raise ValueError(f"invalid ref at position {position}; expected one of: {prefixes}")
    return refs


def parse_metadata(raw: str | None) -> dict[str, Any]:
    if raw is None:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"metadata must be a JSON object: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise ValueError("metadata must be a JSON object")
    return value


def validate_actionq_session_exit_metadata(event: dict[str, Any]) -> None:
    """Validate the activated, bounded ActionQ session-exit result projection."""
    if event.get("type") != "session.exit" or event.get("source") != "actionq-daemon":
        return

    metadata = event["metadata"]
    result_keys = ("dispatch_result_ref", "dispatch_result_digest")
    # Older session.exit publishers and shards may use any metadata shape,
    # including nulls under names introduced by this additive contract.  A
    # non-null result field is the explicit activation boundary.
    if not any(metadata.get(key) is not None for key in result_keys):
        return

    required = {
        "action_id",
        "session_id",
        "runtime_session_id",
        "phase",
        "terminal_status",
        "terminal_reason",
        *result_keys,
    }
    missing = sorted(key for key in required if metadata.get(key) is None)
    if missing:
        raise ValueError(
            "activated dispatch-result metadata is missing: " + ", ".join(missing)
        )

    action_id = metadata["action_id"]
    if isinstance(action_id, bool) or not isinstance(action_id, int) or action_id < 1:
        raise ValueError("action_id must be a positive integer when dispatch-result metadata is active")

    session_id = metadata["session_id"]
    runtime_session_id = metadata["runtime_session_id"]
    for key, value in (("session_id", session_id), ("runtime_session_id", runtime_session_id)):
        if not isinstance(value, str) or not value:
            raise ValueError(f"{key} must be a non-empty string when dispatch-result metadata is active")
        if len(value.encode("utf-8")) > ACTIONQ_SESSION_ID_MAX_BYTES:
            raise ValueError(f"{key} exceeds the {ACTIONQ_SESSION_ID_MAX_BYTES}-byte bound")
    if session_id != runtime_session_id:
        raise ValueError("session_id and runtime_session_id must match when dispatch-result metadata is active")
    if "event_id" in event and event.get("runtime_session_id") != runtime_session_id:
        raise ValueError(
            "metadata.runtime_session_id must match the observation-envelope runtime_session_id"
        )
    expected_actor = f"actionq:{runtime_session_id}"
    if event.get("actor") != expected_actor:
        raise ValueError("actor must equal actionq:<runtime_session_id> for activated dispatch-result metadata")

    for key, limit in ACTIONQ_SESSION_EXIT_BOUNDS.items():
        value = metadata[key]
        if not isinstance(value, str) or not value:
            raise ValueError(f"{key} must be a non-empty string")
        if len(value.encode("utf-8")) > limit:
            raise ValueError(f"{key} exceeds the {limit}-byte bound")

    terminal_reason = metadata["terminal_reason"]
    if terminal_reason not in ACTIONQ_TERMINAL_REASON_CODES:
        allowed = ", ".join(sorted(ACTIONQ_TERMINAL_REASON_CODES))
        raise ValueError(f"terminal_reason must be a recognized safe reason code: {allowed}")

    result_ref = metadata["dispatch_result_ref"]
    result_digest = metadata["dispatch_result_digest"]
    if not IMMUTABLE_RESULT_REF_RE.fullmatch(result_ref):
        raise ValueError(
            "dispatch_result_ref must be an artifact:sha256:<64 lowercase hex> reference"
        )
    if not IMMUTABLE_RESULT_DIGEST_RE.fullmatch(result_digest):
        raise ValueError(
            "dispatch_result_digest must be a sha256:<64 lowercase hex> digest"
        )
    if result_ref.removeprefix("artifact:") != result_digest:
        raise ValueError("dispatch result reference and digest must identify the same result")


def validate_dispatch_exit_metadata(event: dict[str, Any]) -> None:
    """Validate the harness-sourced record that a dispatched unit ended.

    Binds on the event type alone, not on a source name. The predecessor contract keyed on
    `source == "actionq-daemon"`, so when that daemon was retired the validation stopped
    applying while the vocabulary stayed live -- a rule that describes its first writer
    rather than its subject stops being enforced the moment the writer changes. The subject
    here is "a dispatched unit ended", whoever observed it.

    `terminal_reason` is required, because a dispatch-exit record without one answers that
    something ended and not what happened, which is the record the loss predicate cannot
    use. Everything else is optional-when-absent and bounded when present: a hook can be
    handed an event with no transcript and must still be able to say so.
    """
    if event.get("type") != "dispatch.exit":
        return

    metadata = event["metadata"]

    terminal_reason = metadata.get("terminal_reason")
    if not isinstance(terminal_reason, str) or not terminal_reason:
        raise ValueError("dispatch.exit requires a non-empty terminal_reason")
    if terminal_reason not in TERMINAL_REASON_CODES:
        allowed = ", ".join(sorted(TERMINAL_REASON_CODES))
        raise ValueError(f"terminal_reason must be a recognized safe reason code: {allowed}")

    for key, limit in DISPATCH_EXIT_BOUNDS.items():
        value = metadata.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise ValueError(f"{key} must be a string when present")
        if len(value.encode("utf-8")) > limit:
            raise ValueError(f"{key} exceeds the {limit}-byte bound")

    siblings = metadata.get("sibling_transcripts")
    if siblings is not None:
        if not isinstance(siblings, list) or not all(isinstance(s, str) for s in siblings):
            raise ValueError("sibling_transcripts must be a list of strings when present")


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def canonical_payload_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def observation_payload(event: dict[str, Any]) -> dict[str, Any]:
    """Return the audit-specific body carried by the shared observation envelope."""
    return {
        "summary": event["summary"],
        "detail": event.get("detail"),
        "refs": event["refs"],
        "source": event["source"],
        "metadata": event["metadata"],
    }


def with_observation_envelope(
    event: dict[str, Any],
    *,
    origin_stream_id: str,
    origin_seq: int,
    record_class: str = DEFAULT_RECORD_CLASS,
) -> dict[str, Any]:
    """Add the producer-outbox envelope without replacing auditctl's stable ID.

    `record_class` defaults to `observation`, so every existing producer keeps
    writing exactly what it wrote before. A caller recording a judgement rather
    than a conformance observation passes `decision` deliberately -- there is no
    inference from event type or payload shape, because guessing which of the two
    a record is would reintroduce the ambiguity the closed vocabulary exists to
    prevent.
    """
    if record_class not in RECORD_CLASSES:
        raise ValueError(f"record_class must be one of: {', '.join(RECORD_CLASSES)}")
    metadata = event["metadata"]
    payload = observation_payload(event)
    return {
        **event,
        "event_id": event["id"],
        "schema_version": 1,
        "record_class": record_class,
        "origin_stream_id": origin_stream_id,
        "origin_seq": origin_seq,
        "event_type": event["type"],
        "runtime_session_id": metadata.get("runtime_session_id"),
        "occurred_at": event["ts"],
        "basis_revision": metadata.get("basis_revision"),
        "correlation_id": metadata.get("correlation_id"),
        "causation_id": metadata.get("causation_id"),
        "payload": payload,
        "payload_sha256": hashlib.sha256(
            canonical_payload_json(payload).encode("utf-8")
        ).hexdigest(),
    }


def validate_resolved_context(event: dict[str, Any]) -> None:
    """Optional when absent, complete when present.

    Partial context is worse than none: a reader who finds `published_from` missing from
    half the events cannot tell "this write did not record it" from "this write came from
    the repository itself", and that ambiguity is the whole defect this field exists to
    remove. So the field is either entirely absent or entirely there.
    """
    if "resolved_context" not in event:
        return
    context = event["resolved_context"]
    if not isinstance(context, dict):
        raise ValueError("resolved_context must be an object")
    missing = sorted(set(RESOLVED_CONTEXT_FIELDS) - set(context))
    if missing:
        raise ValueError(f"incomplete resolved_context; missing: {', '.join(missing)}")
    known = set(RESOLVED_CONTEXT_FIELDS) | set(RESOLVED_CONTEXT_OPTIONAL_FIELDS)
    unknown = sorted(set(context) - known)
    if unknown:
        raise ValueError(f"{len(unknown)} unknown resolved_context field(s)")
    for key in RESOLVED_CONTEXT_FIELDS:
        if not isinstance(context[key], str) or not context[key]:
            raise ValueError(f"resolved_context.{key} must be a non-empty string")
    if "stream_class" in context and context["stream_class"] not in STREAM_CLASSES:
        raise ValueError(f"resolved_context.stream_class must be one of: {', '.join(STREAM_CLASSES)}")


def validate_event_object(event: dict[str, Any]) -> dict[str, Any]:
    """Validate a recorded event, in any form that was ever admitted.

    Entry points for new events check ``validate_timestamp`` themselves.
    """
    required = {"id", "ts", "type", "actor", "summary", "refs", "source", "metadata", "created_at"}
    missing = sorted(required - set(event))
    if missing:
        raise ValueError(f"missing required field(s): {', '.join(missing)}")
    validate_event_id(str(event["id"]))
    validate_recorded_timestamp(str(event["ts"]))
    validate_recorded_timestamp(str(event["created_at"]))
    if not isinstance(event["refs"], list) or not all(isinstance(r, str) for r in event["refs"]):
        raise ValueError("refs must be a list of strings")
    validate_refs(event["refs"])
    if not isinstance(event["metadata"], dict):
        raise ValueError("metadata must be an object")
    validate_actionq_session_exit_metadata(event)
    validate_dispatch_exit_metadata(event)
    for key in ("type", "actor", "summary", "source"):
        if not isinstance(event[key], str) or not event[key]:
            raise ValueError(f"{key} must be a non-empty string")
    if event.get("detail") is not None and not isinstance(event["detail"], str):
        raise ValueError("detail must be a string or null")
    if event["type"] == "semantic.observation" or event["source"] == "semantic-consumer":
        from .semantic import validate_semantic_event

        validate_semantic_event(event)
    validate_resolved_context(event)
    present_envelope_fields = ENVELOPE_FIELDS & set(event)
    if present_envelope_fields:
        missing_envelope_fields = sorted(ENVELOPE_FIELDS - set(event))
        if missing_envelope_fields:
            raise ValueError(
                f"incomplete observation envelope; missing: {', '.join(missing_envelope_fields)}"
            )
        if event["event_id"] != event["id"]:
            raise ValueError("event_id must match the stable audit id")
        if event["event_type"] != event["type"]:
            raise ValueError("event_type must match the audit event type")
        if event["occurred_at"] != event["ts"]:
            raise ValueError("occurred_at must match the audit timestamp")
        # This and the payload comparison are Python equality, in which 1, 1.0 and
        # True are equal, because releases up to 0.2.0 admitted such lines. The
        # digest covers the event's own fields, and the index keeps those.
        # prepare_observation is exact.
        if event["schema_version"] != 1:
            raise ValueError("schema_version must be 1")
        if event["record_class"] not in RECORD_CLASSES:
            raise ValueError(f"record_class must be one of: {', '.join(RECORD_CLASSES)}")
        try:
            uuid.UUID(str(event["origin_stream_id"]))
        except (ValueError, AttributeError) as exc:
            raise ValueError("origin_stream_id must be a UUID") from exc
        if (
            isinstance(event["origin_seq"], bool)
            or not isinstance(event["origin_seq"], int)
            or event["origin_seq"] < 1
        ):
            raise ValueError("origin_seq must be a positive integer")
        for key in ("runtime_session_id", "basis_revision", "correlation_id", "causation_id"):
            if event[key] is not None and not isinstance(event[key], str):
                raise ValueError(f"{key} must be a string or null")
        if not isinstance(event["payload_sha256"], str) or not SHA256_RE.match(event["payload_sha256"]):
            raise ValueError("payload_sha256 must be a lowercase SHA-256 digest")
        expected_payload = observation_payload(event)
        if event["payload"] != expected_payload:
            raise ValueError("payload does not match the canonical audit payload mapping")
        expected_digest = hashlib.sha256(
            canonical_payload_json(expected_payload).encode("utf-8")
        ).hexdigest()
        if event["payload_sha256"] != expected_digest:
            raise ValueError("payload_sha256 does not match the canonical audit payload")
    return event
