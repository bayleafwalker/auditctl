"""Read-only, incompatible-record diagnostics for frozen Auditctl shards.

This is deliberately not a permissive variant of source preflight. It reports
all framed source bytes, observed identities and current validator refusals.
It cannot establish admission, sequence completeness, or S4 authority.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from typing import Any
import uuid

import click

from .central import prepare_observation
from .source_preflight import (
    SourcePreflightError, _MAX_MANIFEST_BYTES, _json, _load_manifest,
    _read_frozen_source, _read_regular_file, _source_lines,
)
from .validation import EVENT_ID_RE, validate_event_object


def _identity(event: dict[str, Any]) -> tuple[str | None, str | None, int | None]:
    eid = event.get("id")
    event_id = eid if isinstance(eid, str) and EVENT_ID_RE.fullmatch(eid) else None
    stream, sequence = event.get("origin_stream_id"), event.get("origin_seq")
    if not isinstance(stream, str) or type(sequence) is not int or sequence < 1:
        return event_id, None, None
    try:
        uuid.UUID(stream)
    except ValueError:
        return event_id, None, None
    return event_id, stream, sequence


def _validation(event: dict[str, Any]) -> str:
    try:
        validate_event_object(event)
        if "origin_stream_id" in event:
            prepare_observation(event)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        # Do not normalize, repair, or derive a central record from the row.
        if event.get("runtime_session_id") == "" and str(error) == "runtime_session_id must be a non-empty string":
            return "empty-runtime-session"
        return "current-validator-refused"
    return "current-valid"


def diagnose_manifest(manifest_path: Path, expected_manifest_sha256: str) -> dict[str, Any]:
    """Bind every raw line and report observed gaps/refusals; never admit rows."""
    manifest, digest = _load_manifest(
        _read_regular_file(manifest_path, _MAX_MANIFEST_BYTES), expected_manifest_sha256
    )
    ids: dict[str, tuple[str, str]] = {}
    tuples: dict[tuple[str, int], tuple[str, str]] = {}
    keys: dict[str, tuple[str, str]] = {}
    sequences: dict[str, set[int]] = defaultdict(set)
    validations: Counter[str] = Counter()
    records: list[dict[str, Any]] = []
    copies = identity_conflicts = tuple_conflicts = idempotency_conflicts = 0
    for source in manifest["sources"]:
        raw = _read_frozen_source(source, manifest_path)
        offset = 0
        for line, raw_line in enumerate(_source_lines(raw), 1):
            raw_digest = hashlib.sha256(raw_line).hexdigest()
            event_id = stream = sequence = None
            try:
                event = _json(raw_line.rstrip(b"\r\n"), label="event")
            except SourcePreflightError:
                event = None
                status = "invalid-json"
            else:
                status = "not-an-object"
                if isinstance(event, dict):
                    event_id, stream, sequence = _identity(event)
                    status = _validation(event)
            if event_id is not None:
                binding = (source["source_repo_id"], raw_digest)
                if event_id in ids:
                    if ids[event_id] == binding:
                        copies += 1
                    else:
                        identity_conflicts += 1
                else:
                    ids[event_id] = binding
                if stream is not None and sequence is not None:
                    sequences[stream].add(sequence)
                    prior = tuples.setdefault((stream, sequence), (event_id, raw_digest))
                    tuple_conflicts += prior != (event_id, raw_digest)
                key = event.get("idempotency_key")
                if isinstance(key, str) and key:
                    prior = keys.setdefault(key, (event_id, raw_digest))
                    idempotency_conflicts += prior != (event_id, raw_digest)
            validations[status] += 1
            records.append({
                "source_id": source["source_id"], "line": line,
                "byte_offset": offset, "raw_line_sha256": raw_digest,
                "event_id": event_id, "origin_stream_id": stream,
                "origin_seq": sequence, "validation": status,
            })
            offset += len(raw_line)
    gaps = []
    for stream, values in sorted(sequences.items()):
        ordered = [0, *sorted(values)]
        for before, after in zip(ordered, ordered[1:]):
            if after != before + 1:
                gaps.append({"origin_stream_id": stream, "after": before, "before": after})
    return {
        "schema_version": "auditctl-source-diagnostics/v1",
        "qualification": "diagnostic-only",
        "s4_authority_established": False,
        "cutover_authorized": False,
        "manifest_sha256": digest,
        "source_count": len(manifest["sources"]),
        "line_count": len(records),
        "observed_distinct_event_ids": len(ids),
        "exact_duplicate_copies": copies,
        "event_identity_conflicts": identity_conflicts,
        "producer_tuple_conflicts": tuple_conflicts,
        "idempotency_key_conflicts": idempotency_conflicts,
        "observed_producer_stream_count": len(sequences),
        "stream_gaps": gaps,
        "validation_counts": dict(validations),
        "records": records,
    }


@click.command()
@click.option("--manifest", "manifest_path", type=click.Path(path_type=Path), required=True)
@click.option("--manifest-sha256", required=True)
def main(manifest_path: Path, manifest_sha256: str) -> None:
    """Report source incompatibilities without repairing or admitting records."""
    try:
        result = diagnose_manifest(manifest_path, manifest_sha256)
    except SourcePreflightError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
