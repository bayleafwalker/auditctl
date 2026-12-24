"""Artifact references, and evidence sets that can be checked and rebuilt elsewhere.

A set is a directory: ``manifest.json``, the original shard files under ``shards/``,
and the artifacts they cite under ``artifacts/sha256/``. Refusals name a file and a
line, never what a record says.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import contract
from .db import _canonical_import_record
from .records import RecordRefused, decode_line
from .source_preflight import SourcePreflightError, _json, _read_regular_file
from .validation import parse_timestamp

EXPORT_SCHEMA = "auditctl-evidence-export/v1"
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024
MAX_SHARD_BYTES = 512 * 1024 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
_CITATION = re.compile(r"artifact:sha256:[0-9a-f]{64}")


class EvidenceRefused(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(f"{code}: {detail}")


@dataclass(frozen=True)
class ArtifactSource:
    path: Path
    media_type: str | None
    expires_at: str | None


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _read(path: Path, limit: int, label: str) -> bytes:
    """Read one regular file. A link counts as missing: it is not part of the set."""
    if not path.is_file():
        raise EvidenceRefused("missing", label)
    if path.stat().st_size > limit:
        raise EvidenceRefused("too_large", f"{label} exceeds {limit} bytes")
    try:
        return _read_regular_file(path, limit)
    except SourcePreflightError as exc:
        raise EvidenceRefused("missing", f"{label}: {exc}") from None


def _admit(reference: Any, scope: Mapping[str, Any], now: datetime) -> str:
    """Return the digest of a reference that the caller may use now."""
    try:
        contract.check("ArtifactReference", reference)
        expires_at = reference["expires_at"]
        expired = expires_at is not None and parse_timestamp(expires_at) <= now
    except contract.ContractViolation as exc:
        raise EvidenceRefused("malformed_reference", str(exc)) from None
    except ValueError:
        raise EvidenceRefused("malformed_reference", "expires_at is not a date") from None
    # First, so that a foreign reference learns nothing about expiry or existence.
    if reference["artifact"]["scope"] != scope:
        raise EvidenceRefused("unauthorized", "the reference belongs to another scope")
    if expired:
        raise EvidenceRefused("expired", "the reference is past its expires_at")
    if reference["byte_count"] > MAX_ARTIFACT_BYTES:
        raise EvidenceRefused("too_large", f"an artifact may have {MAX_ARTIFACT_BYTES} bytes")
    return reference["artifact"]["artifact_id"].rpartition(":")[2]


def open_artifact(
    reference: Any, store: Path, *, scope: Mapping[str, Any], now: datetime
) -> bytes:
    """Return the referenced bytes, or refuse.

    ``scope`` is what the caller may read. The component that authenticated the caller
    supplies it; it must not come from the reference.
    """
    digest = _admit(reference, scope, now)
    raw = _read(store / "sha256" / digest, MAX_ARTIFACT_BYTES, f"artifact {digest}")
    if len(raw) != reference["byte_count"] or _sha256(raw) != digest:
        raise EvidenceRefused("corrupted", f"artifact {digest} differs from its reference")
    return raw


def _citations(record: Any) -> Iterable[str]:
    # Not recursive: a record may be nested as deep as the JSON reader allows.
    waiting = [record]
    while waiting:
        value = waiting.pop()
        if isinstance(value, str):
            if _CITATION.fullmatch(value):
                yield value
        elif isinstance(value, dict):
            waiting.extend(value.values())
        elif isinstance(value, list):
            waiting.extend(value)


@dataclass
class _Contents:
    """What the shard bytes themselves say, for the writer and for the checker."""

    line_counts: dict[str, int] = field(default_factory=dict)
    streams: dict[str, set[int]] = field(default_factory=dict)
    cited: set[str] = field(default_factory=set)

    def gaps(self) -> list[dict[str, Any]]:
        found = []
        for stream, sequences in sorted(self.streams.items()):
            previous = 0
            for sequence in sorted(sequences):
                if sequence > previous + 1:
                    found.append({"origin_stream_id": stream, "after": previous, "before": sequence})
                previous = sequence
        return found


def _inspect(shards: Mapping[str, bytes], admitted: Collection[str | None] | None) -> _Contents:
    contents = _Contents()
    seen: dict[Any, str] = {}
    for name, raw in shards.items():
        contents.line_counts[name] = 0
        for number, line in enumerate(raw.split(b"\n"), start=1):
            if not line.strip():
                continue
            contents.line_counts[name] += 1
            try:
                event = decode_line(line).event
            except RecordRefused as exc:
                raise EvidenceRefused(exc.code, f"{name}, line {number}") from None
            stream = event.get("origin_stream_id")
            if admitted is not None and stream not in admitted:
                raise EvidenceRefused(
                    "foreign_record", f"{name}, line {number} is not from an admitted stream"
                )
            identities = [event["id"]]
            if stream is not None:
                identities.append((stream, event["origin_seq"]))
                contents.streams.setdefault(stream, set()).add(event["origin_seq"])
            # A repeated line is a retry. Two records under one identity can't be rebuilt.
            digest = _sha256(_canonical_import_record(event).encode("utf-8", "surrogatepass"))
            if any(seen.setdefault(identity, digest) != digest for identity in identities):
                raise EvidenceRefused(
                    "conflicting_records", f"{name}, line {number} differs from an earlier record"
                )
            contents.cited.update(_citations(event))
    return contents


def write_export(
    destination: Path,
    *,
    shards: Iterable[Path],
    artifacts: Iterable[ArtifactSource],
    streams: Collection[str],
    scope: Mapping[str, Any],
    now: datetime,
    include_streamless: bool = False,
) -> str:
    """Write a new set and return the SHA-256 of its manifest.

    Shards are copied byte for byte, so a record cannot be left out: a shard that holds
    one from a stream outside ``streams`` is refused as a whole.
    """
    if destination.exists() or destination.is_symlink():
        raise EvidenceRefused("destination_exists", "the destination must not exist")
    raw_shards: dict[str, bytes] = {}
    for number, path in enumerate(shards, start=1):
        if path.name in raw_shards:
            raise EvidenceRefused("invalid_export", "two shards have the same name")
        raw_shards[path.name] = _read(path, MAX_SHARD_BYTES, f"shard {number}")
    if not raw_shards:
        raise EvidenceRefused("invalid_export", "at least one shard is required")
    contents = _inspect(raw_shards, {*streams, *([None] if include_streamless else [])})

    raw_artifacts: dict[str, bytes] = {}
    references = []
    for number, source in enumerate(artifacts, start=1):
        raw = _read(source.path, MAX_ARTIFACT_BYTES, f"artifact {number}")
        digest = _sha256(raw)
        identity = f"artifact:sha256:{digest}"
        if identity not in contents.cited:
            raise EvidenceRefused("uncited_artifact", f"no record cites artifact {number}")
        if digest in raw_artifacts:
            raise EvidenceRefused("invalid_export", f"artifact {number} is given twice")
        raw_artifacts[digest] = raw
        references.append(
            {
                "artifact": {"kind": "artifact", "scope": dict(scope), "artifact_id": identity},
                "byte_count": len(raw),
                "media_type": source.media_type,
                "expires_at": source.expires_at,
            }
        )
    manifest = {
        "schema_version": EXPORT_SCHEMA,
        "scope": dict(scope),
        "shards": [
            {
                "name": name,
                "byte_count": len(raw),
                "line_count": contents.line_counts[name],
                "sha256": _sha256(raw),
            }
            for name, raw in sorted(raw_shards.items())
        ],
        "artifacts": sorted(references, key=lambda item: item["artifact"]["artifact_id"]),
        "unresolved_artifacts": sorted(
            contents.cited - {f"artifact:sha256:{digest}" for digest in raw_artifacts}
        ),
        "stream_gaps": contents.gaps(),
        "missing_observations": "unknown",
    }
    try:
        contract.check("EvidenceExport", manifest)
    except contract.ContractViolation as exc:
        raise EvidenceRefused("invalid_export", str(exc)) from None
    for reference in references:
        _admit(reference, scope, now)
    raw_manifest = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()

    # The manifest is written last: a set that was interrupted has none and is refused.
    for folder in ("shards", "artifacts/sha256"):
        (destination / folder).mkdir(parents=True)
    for name, raw in raw_shards.items():
        _write(destination / "shards" / name, raw)
    for digest, raw in raw_artifacts.items():
        _write(destination / "artifacts/sha256" / digest, raw)
    _write(destination / "manifest.json", raw_manifest)
    return _sha256(raw_manifest)


def _write(path: Path, raw: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def verify_export(
    folder: Path, manifest_sha256: str, *, scope: Mapping[str, Any], now: datetime
) -> dict[str, Any]:
    """Check every byte of a set and return its manifest.

    ``manifest_sha256`` is the digest recorded when the set was made, kept elsewhere.
    """
    raw_manifest = _read(folder / "manifest.json", MAX_MANIFEST_BYTES, "manifest.json")
    if _sha256(raw_manifest) != manifest_sha256:
        raise EvidenceRefused("corrupted", "manifest.json differs from its recorded digest")
    try:
        manifest = _json(raw_manifest, label="manifest")
        if isinstance(manifest, dict) and manifest.get("schema_version") != EXPORT_SCHEMA:
            raise EvidenceRefused("unknown_version", f"this release reads {EXPORT_SCHEMA}")
        contract.check("EvidenceExport", manifest)
    except (SourcePreflightError, contract.ContractViolation) as exc:
        raise EvidenceRefused("invalid_export", str(exc)) from None
    if manifest["scope"] != scope:
        raise EvidenceRefused("unauthorized", "the set belongs to another scope")

    resolved = {item["artifact"]["artifact_id"] for item in manifest["artifacts"]}
    listed = {
        "manifest.json",
        *(f"shards/{item['name']}" for item in manifest["shards"]),
        *(f"artifacts/sha256/{identity.rpartition(':')[2]}" for identity in resolved),
    }
    present = {
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*")
        if path.is_symlink() or not path.is_dir()
    }
    if present - listed:
        raise EvidenceRefused("unlisted_file", f"{len(present - listed)} file(s) not in the manifest")

    shards = {}
    for item in manifest["shards"]:
        raw = _read(folder / "shards" / item["name"], MAX_SHARD_BYTES, item["name"])
        if len(raw) != item["byte_count"] or _sha256(raw) != item["sha256"]:
            raise EvidenceRefused("corrupted", f"{item['name']} differs from the manifest")
        shards[item["name"]] = raw
    for reference in manifest["artifacts"]:
        open_artifact(reference, folder / "artifacts", scope=scope, now=now)
    contents = _inspect(shards, None)
    if (
        contents.line_counts != {item["name"]: item["line_count"] for item in manifest["shards"]}
        or not resolved <= contents.cited
        or manifest["unresolved_artifacts"] != sorted(contents.cited - resolved)
        or manifest["stream_gaps"] != contents.gaps()
    ):
        raise EvidenceRefused("corrupted", "the manifest does not describe these records")
    return manifest
