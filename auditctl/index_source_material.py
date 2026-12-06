"""Opt-in, source-only, private carrier for exact historical SQLite values.

The normal preflight remains summary-only. This carrier never converts an
index row to authored JSON/NDJSON, proves stream coverage, or grants authority.
"""

from __future__ import annotations

import base64
import hashlib
import math
import os
import re
import secrets
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import Any

from . import db
from .index_source_preflight import (
    _HEX,
    _MAX_SNAPSHOT_BYTES,
    _ROW_DOMAIN,
    _SUPPORTED_VERSIONS,
    _inspect,
    _positions,
    _row_material_bytes,
)
from .source_preflight import _json, _read_regular_file
from .validation import EVENT_ID_RE

_SCHEMA = "auditctl-index-source-material/v1"
_MAX_REPORT_BYTES = 64 * 1024 * 1024
_MAX_MATERIAL_BYTES = 64 * 1024 * 1024
_REPORT_FIELDS = {
    "schema_version",
    "qualification",
    "s4_authority_established",
    "cutover_authorized",
    "snapshot_sha256",
    "snapshot_byte_count",
    "audit_schema_version",
    "row_digest_domain",
    "requested_count",
    "covered_count",
    "missing_count",
    "historical_refusal_count",
    "covered_positions",
    "missing_positions",
}
_ROW_FIELDS = {
    "origin_stream_id",
    "origin_seq",
    "event_id",
    "index_row_sha256",
    "validation",
    "validation_reason",
    "raw_line_available",
    "raw_line_sha256",
}


class IndexSourceMaterialError(ValueError):
    """Refusal whose diagnostic must not expose stored values or local paths."""


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise IndexSourceMaterialError(reason)


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _canonical(value: Any) -> bytes:
    try:
        return _row_material_bytes(value)
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise IndexSourceMaterialError("invalid canonical material") from exc


def _digest(value: Any) -> bool:
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _report_bytes(raw: bytes, expected_sha256: str) -> dict:
    _require(
        type(raw) is bytes
        and 0 < len(raw) <= _MAX_REPORT_BYTES
        and _digest(expected_sha256)
        and _sha(raw) == expected_sha256,
        "reviewed report digest or bound mismatch",
    )
    try:
        report = _json(raw, label="index source report")
    except ValueError as exc:
        raise IndexSourceMaterialError("invalid reviewed report JSON") from exc
    _require(
        type(report) is dict and set(report) == _REPORT_FIELDS,
        "invalid reviewed report fields",
    )
    _require(
        report["schema_version"] == "auditctl-index-source-preflight/v1"
        and report["qualification"] == "index-only-observation-not-authored-shard"
        and report["s4_authority_established"] is False
        and report["cutover_authorized"] is False
        and report["row_digest_domain"] == _ROW_DOMAIN
        and type(report["audit_schema_version"]) is int
        and report["audit_schema_version"] in _SUPPORTED_VERSIONS
        and _digest(report["snapshot_sha256"])
        and type(report["snapshot_byte_count"]) is int
        and 0 < report["snapshot_byte_count"] <= _MAX_SNAPSHOT_BYTES,
        "unsupported reviewed index source report",
    )
    covered, missing = report["covered_positions"], report["missing_positions"]
    _require(
        type(covered) is list
        and type(missing) is list
        and not missing
        and report["missing_count"] == 0,
        "selected source positions are missing",
    )
    _require(
        bool(covered)
        and all(type(row) is dict and set(row) == _ROW_FIELDS for row in covered),
        "invalid reviewed row fields",
    )
    for name in (
        "requested_count",
        "covered_count",
        "missing_count",
        "historical_refusal_count",
    ):
        _require(type(report[name]) is int, "invalid report counts")
    _require(
        report["requested_count"] == report["covered_count"] == len(covered),
        "reviewed selection count mismatch",
    )
    positions = [(row["origin_stream_id"], row["origin_seq"]) for row in covered]
    _require(_positions(positions) == positions, "invalid reviewed position order")
    seen = set()
    refusals = 0
    for row in covered:
        event_id = row["event_id"]
        _require(
            isinstance(event_id, str)
            and EVENT_ID_RE.fullmatch(event_id) is not None
            and event_id not in seen,
            "invalid reviewed event identity",
        )
        seen.add(event_id)
        _require(
            _digest(row["index_row_sha256"])
            and row["raw_line_available"] is False
            and row["raw_line_sha256"] is None,
            "invalid index-only row binding",
        )
        status, reason = row["validation"], row["validation_reason"]
        _require(
            (status == "valid-current" and reason is None)
            or (
                status == "historical-rejected-current"
                and reason in ("empty-runtime-session-id", "current-validator-refused")
            ),
            "invalid reviewed validation status",
        )
        refusals += status == "historical-rejected-current"
    _require(
        report["historical_refusal_count"] == refusals,
        "reviewed refusal count mismatch",
    )
    return report


def _columns(version: int) -> list[str]:
    # The same owner migration set that recognizes the frozen schema.
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO schema_version VALUES (?)", (version,))
        for migration in db._MIGRATIONS[:version]:
            migration(conn)
        return sorted(row[1] for row in conn.execute("PRAGMA table_info(audit_event)"))


def _typed_cell(cell: Any) -> None:
    _require(type(cell) is list and len(cell) == 2, "invalid typed SQLite cell")
    tag, value = cell
    if tag == "null":
        _require(value is None, "invalid null cell")
    elif tag == "text":
        _require(type(value) is str, "invalid text cell")
    elif tag == "blob":
        _require(type(value) is str, "invalid blob cell")
        try:
            decoded = base64.b64decode(value, validate=True)
            _require(
                base64.b64encode(decoded).decode("ascii") == value,
                "noncanonical blob cell",
            )
        except (ValueError, UnicodeError) as exc:
            raise IndexSourceMaterialError("invalid blob cell") from exc
    elif tag == "integer":
        _require(
            type(value) is str
            and re.fullmatch(r"0|-?[1-9][0-9]{0,18}", value) is not None,
            "invalid integer cell",
        )
        _require(-(2**63) <= int(value) < 2**63, "integer cell out of range")
    elif tag == "real":
        _require(type(value) is str and len(value) <= 64, "invalid real cell")
        try:
            number = float.fromhex(value)
            _require(
                not math.isnan(number) and number.hex() == value,
                "noncanonical real cell",
            )
        except (ValueError, OverflowError) as exc:
            raise IndexSourceMaterialError("invalid real cell") from exc
    else:
        raise IndexSourceMaterialError("unknown SQLite cell type")


def _metadata(report: dict, report_sha256: str) -> dict:
    return {
        "schema_version": _SCHEMA,
        "qualification": "index-row-material-not-authored-shard",
        "source_report_sha256": report_sha256,
        "snapshot_sha256": report["snapshot_sha256"],
        "snapshot_byte_count": report["snapshot_byte_count"],
        "audit_schema_version": report["audit_schema_version"],
        "row_digest_domain": _ROW_DOMAIN,
        "raw_line_available": False,
        "raw_line_sha256": None,
        "s4_authority_established": False,
        "cutover_authorized": False,
        "stream_completeness_established": False,
    }


def verify_material(
    material: bytes, report_raw: bytes, expected_report_sha256: str
) -> str:
    """Verify exact type-tagged cells against the independently held report.

    Verification is a digest/material comparison, not proof that a report is
    trustworthy or that the values were once authored as an NDJSON record.
    """
    report = _report_bytes(report_raw, expected_report_sha256)
    _require(
        type(material) is bytes and 0 < len(material) <= _MAX_MATERIAL_BYTES,
        "invalid material bound",
    )
    try:
        value = _json(material, label="index row material")
    except ValueError as exc:
        raise IndexSourceMaterialError("invalid material JSON") from exc
    metadata = _metadata(report, expected_report_sha256)
    _require(
        type(value) is dict and set(value) == set(metadata) | {"rows"},
        "invalid material fields",
    )
    _require(
        _canonical({k: value[k] for k in metadata}) == _canonical(metadata),
        "material provenance mismatch",
    )
    entries = value["rows"]
    _require(
        type(entries) is list and len(entries) == len(report["covered_positions"]),
        "material selection mismatch",
    )
    columns = _columns(report["audit_schema_version"])
    for entry, expected in zip(entries, report["covered_positions"], strict=True):
        _require(
            type(entry) is dict and set(entry) == {"report_row", "row_material"},
            "invalid material entry",
        )
        _require(
            _canonical(entry["report_row"]) == _canonical(expected),
            "material position differs from reviewed report",
        )
        row = entry["row_material"]
        _require(
            type(row) is dict
            and set(row) == {"domain", "columns", "values"}
            and row["domain"] == _ROW_DOMAIN
            and row["columns"] == columns
            and type(row["values"]) is list
            and len(row["values"]) == len(columns),
            "invalid typed row schema",
        )
        for cell in row["values"]:
            _typed_cell(cell)
        cells = dict(zip(columns, row["values"], strict=True))
        _require(
            cells["id"] == ["text", expected["event_id"]]
            and cells["origin_stream_id"] == ["text", expected["origin_stream_id"]]
            and cells["origin_seq"] == ["integer", str(expected["origin_seq"])],
            "typed row identity mismatch",
        )
        _require(
            _sha(_canonical(row)) == expected["index_row_sha256"],
            "typed row digest differs from reviewed report",
        )
    _require(_canonical(value) == material, "material is not exact canonical bytes")
    return _sha(material)


def prepare_material(
    snapshot: Path,
    expected_snapshot_sha256: str,
    positions: list[tuple[str, int]],
    report_path: Path,
    expected_report_sha256: str,
) -> bytes:
    """Read only the frozen snapshot and report explicitly named by operator."""
    report_raw = _read_regular_file(report_path, _MAX_REPORT_BYTES)
    reviewed = _report_bytes(report_raw, expected_report_sha256)
    entries = []
    size = 0

    def capture(summary, material):
        nonlocal size
        entry = {"report_row": summary, "row_material": material}
        size += len(_canonical(entry)) + 1
        _require(size <= _MAX_MATERIAL_BYTES, "material exceeds byte bound")
        entries.append(entry)

    actual = _inspect(snapshot, expected_snapshot_sha256, positions, capture=capture)
    _require(
        _canonical(actual) == _canonical(reviewed),
        "frozen snapshot selection differs from reviewed report",
    )
    material = _canonical(
        {**_metadata(reviewed, expected_report_sha256), "rows": entries}
    )
    verify_material(material, report_raw, expected_report_sha256)
    return material


def write_private_material(output: Path, material: bytes) -> str:
    """Publish a complete new private file without replacement, then fsync."""
    _require(
        type(material) is bytes and 0 < len(material) <= _MAX_MATERIAL_BYTES,
        "invalid material bound",
    )
    _require(output.name not in ("", ".", ".."), "invalid private output filename")
    _require(
        all(
            hasattr(os, field)
            for field in ("O_NOFOLLOW", "O_DIRECTORY", "O_CLOEXEC", "getuid")
        ),
        "safe private output unavailable",
    )
    fd = None
    temporary = None
    published = False
    try:
        fd = os.open(
            output.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        info = os.fstat(fd)
        _require(
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o700,
            "output parent must be an owned mode-0700 directory",
        )
        name = ".index-material-" + secrets.token_hex(16)
        descriptor = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=fd,
        )
        temporary = name
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            _require(
                stream.write(material) == len(material), "short private material write"
            )
            stream.flush()
            os.fsync(stream.fileno())
        os.link(
            temporary, output.name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False
        )
        published = True
        os.unlink(temporary, dir_fd=fd)
        temporary = None
        os.fsync(fd)
    except IndexSourceMaterialError:
        raise
    except OSError as exc:
        raise IndexSourceMaterialError(
            "private material publication durability unknown; inspect existing output"
            if published
            else "private material output refused"
        ) from exc
    finally:
        if fd is not None:
            try:
                if temporary is not None:
                    os.unlink(temporary, dir_fd=fd)
            except OSError as exc:
                raise IndexSourceMaterialError(
                    "private temporary cleanup incomplete; inspect private directory"
                ) from exc
            finally:
                os.close(fd)
    return _sha(material)
