from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from click.testing import CliRunner
from test_index_source_preflight import EVENT, STREAM, _digest, _snapshot

from auditctl import index_source_material as material
from auditctl.cli import cli
from auditctl.index_source_preflight import preflight


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical(value):
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def _report(path, positions, directory):
    report = preflight(path, _digest(path), positions)
    report_path = directory / "report.json"
    raw = json.dumps(report, ensure_ascii=False, sort_keys=True).encode() + b"\n"
    report_path.write_bytes(raw)
    return report_path, raw, report


def _prepare(path, report_path, raw, positions=None):
    return material.prepare_material(
        path, _digest(path), positions or [(STREAM, 1)], report_path, _sha(raw)
    )


def _output_dir(tmp_path):
    path = tmp_path / "private"
    path.mkdir(mode=0o700)
    return path


def _argv(snapshot, report, output, raw):
    return [
        "index-source-material",
        "--snapshot",
        str(snapshot),
        "--sha256",
        _digest(snapshot),
        "--position",
        f"{STREAM}:1",
        "--report",
        str(report),
        "--report-sha256",
        _sha(raw),
        "--output",
        str(output),
    ]


@pytest.mark.parametrize("version", [2, 4])
@pytest.mark.parametrize("empty_session", [False, True])
def test_exact_typed_cells_reverify_owner_digest_and_no_authored_claim(
    tmp_path, monkeypatch, version, empty_session
):
    source = _snapshot(tmp_path, version, monkeypatch, empty_session=empty_session)
    with closing(sqlite3.connect(source)) as conn:
        conn.execute(
            "UPDATE audit_event SET metadata=?, detail=NULL",
            (sqlite3.Binary(b" { } "),),
        )
        if version == 4:
            conn.execute("UPDATE audit_event SET stream_class='fixture'")
        conn.commit()
    snapshot_raw = source.read_bytes()
    report_path, report_raw, report = _report(source, [(STREAM, 1)], tmp_path)
    emitted = _prepare(source, report_path, report_raw)
    value = json.loads(emitted)
    [entry] = value["rows"]
    assert entry["report_row"] == report["covered_positions"][0]
    assert value["source_report_sha256"] == _sha(report_raw)
    assert value["snapshot_sha256"] == _digest(source)
    assert value["audit_schema_version"] == version
    row = entry["row_material"]
    assert _sha(_canonical(row)) == entry["report_row"]["index_row_sha256"]
    fields = dict(zip(row["columns"], row["values"], strict=True))
    assert fields["id"] == ["text", EVENT]
    assert fields["summary"] == ["text", "private café"]
    assert fields["metadata"] == ["blob", "IHsgfSA="]
    assert fields["detail"] == ["null", None]
    assert fields["origin_seq"] == ["integer", "1"]
    assert fields["runtime_session_id"] == (
        ["text", ""] if empty_session else ["null", None]
    )
    assert ("stream_class" in fields) is (version == 4)
    if version == 4:
        assert fields["stream_class"] == ["text", "fixture"]
    assert value["raw_line_available"] is False and value["raw_line_sha256"] is None
    for k in (
        "s4_authority_established",
        "cutover_authorized",
        "stream_completeness_established",
    ):
        assert value[k] is False
    assert material.verify_material(emitted, report_raw, _sha(report_raw)) == _sha(
        emitted
    )
    assert emitted == _prepare(source, report_path, report_raw)
    assert source.read_bytes() == snapshot_raw
    assert report_path.read_bytes() == report_raw
    assert "private" not in json.dumps(report)
    assert "row_material" not in json.dumps(report)


def test_exact_real_sqlite_type_and_rejected_current_not_reconstructed(
    tmp_path, monkeypatch
):
    source = _snapshot(tmp_path, 4, monkeypatch)
    with closing(sqlite3.connect(source)) as conn:
        conn.execute("UPDATE audit_event SET schema_version=1.5, metadata=' { } '")
        conn.commit()
    report_path, report_raw, _ = _report(source, [(STREAM, 1)], tmp_path)
    emitted = _prepare(source, report_path, report_raw)
    [entry] = json.loads(emitted)["rows"]
    fields = dict(
        zip(
            entry["row_material"]["columns"],
            entry["row_material"]["values"],
            strict=True,
        )
    )
    assert fields["schema_version"] == ["real", (1.5).hex()]
    assert fields["metadata"] == ["text", " { } "]
    assert entry["report_row"]["validation"] == "historical-rejected-current"


@pytest.mark.parametrize(
    "mutation",
    ["cell", "column", "position", "raw-line", "authority", "extra", "report", "order"],
)
def test_tampered_carrier_refuses_against_independent_report(
    tmp_path, monkeypatch, mutation
):
    source = _snapshot(tmp_path, 2, monkeypatch)
    report_path, report_raw, _ = _report(source, [(STREAM, 1)], tmp_path)
    value = json.loads(_prepare(source, report_path, report_raw))
    [entry] = value["rows"]
    row = entry["row_material"]
    if mutation == "cell":
        row["values"][row["columns"].index("summary")] = ["text", "changed"]
    elif mutation == "column":
        row["columns"][0] = "unexpected"
    elif mutation == "position":
        entry["report_row"]["origin_seq"] = 2
    elif mutation == "raw-line":
        value["raw_line_available"] = True
    elif mutation == "authority":
        value["s4_authority_established"] = True
    elif mutation == "extra":
        entry["authored_event"] = {}
    elif mutation == "report":
        value["source_report_sha256"] = "0" * 64
    else:
        row["columns"].reverse()
        row["values"].reverse()
    with pytest.raises(ValueError):
        material.verify_material(_canonical(value), report_raw, _sha(report_raw))


def test_wrong_reviewed_report_digest_snapshot_and_selection_stop_before_file(
    tmp_path, monkeypatch
):
    source = _snapshot(tmp_path, 2, monkeypatch)
    report_path, report_raw, _ = _report(source, [(STREAM, 1)], tmp_path)
    output = _output_dir(tmp_path) / "material.json"
    args = _argv(source, report_path, output, report_raw)
    bad = args.copy()
    bad[bad.index("--report-sha256") + 1] = "0" * 64
    assert CliRunner().invoke(cli, bad).exit_code != 0
    wrong = args.copy()
    wrong[wrong.index("--position") + 1] = f"{STREAM}:2"
    assert CliRunner().invoke(cli, wrong).exit_code != 0
    with closing(sqlite3.connect(source)) as conn:
        conn.execute("UPDATE audit_event SET summary='different'")
        conn.commit()
    # Even providing the new correct snapshot hash cannot substitute a reviewed report.
    wrong = _argv(source, report_path, output, report_raw)
    assert CliRunner().invoke(cli, wrong).exit_code != 0
    assert not output.exists() and list(output.parent.iterdir()) == []


def test_missing_position_not_hidden_by_material(tmp_path, monkeypatch):
    source = _snapshot(tmp_path, 2, monkeypatch)
    report_path, report_raw, _ = _report(source, [(STREAM, 1), (STREAM, 2)], tmp_path)
    with pytest.raises(material.IndexSourceMaterialError, match="missing"):
        _prepare(source, report_path, report_raw, [(STREAM, 1), (STREAM, 2)])


def test_report_digest_even_if_reformatted_is_exact(tmp_path, monkeypatch):
    source = _snapshot(tmp_path, 2, monkeypatch)
    report_path, report_raw, report = _report(source, [(STREAM, 1)], tmp_path)
    report_path.write_bytes(_canonical(report))
    with pytest.raises(material.IndexSourceMaterialError, match="digest"):
        _prepare(source, report_path, report_raw)


@pytest.mark.parametrize(
    "shape", ["nonprivate", "symlink-parent", "existing", "symlink-output"]
)
def test_output_path_refuses_unsafe_or_existing_without_replacement(
    tmp_path, monkeypatch, shape
):
    source = _snapshot(tmp_path, 2, monkeypatch)
    report_path, report_raw, _ = _report(source, [(STREAM, 1)], tmp_path)
    directory = _output_dir(tmp_path)
    target = directory / "material.json"
    existing = tmp_path / "existing.txt"
    existing.write_bytes(b"untouched")
    if shape == "nonprivate":
        directory.chmod(0o750)
    elif shape == "symlink-parent":
        link = tmp_path / "link"
        link.symlink_to(directory, target_is_directory=True)
        target = link / target.name
    elif shape == "existing":
        target.write_bytes(b"untouched")
    else:
        target.symlink_to(existing)
    result = CliRunner().invoke(cli, _argv(source, report_path, target, report_raw))
    assert result.exit_code != 0
    assert "private café" not in result.output
    assert existing.read_bytes() == b"untouched"
    assert not list(directory.glob(".index-material-*"))
    if shape == "existing":
        assert target.read_bytes() == b"untouched"
    elif shape == "symlink-output":
        assert target.is_symlink()
    else:
        assert not target.exists()


def test_cli_opt_in_private_output_receipt_only(tmp_path, monkeypatch):
    source = _snapshot(tmp_path, 4, monkeypatch)
    report_path, report_raw, _ = _report(source, [(STREAM, 1)], tmp_path)
    output = _output_dir(tmp_path) / "material.json"
    unreachable = tmp_path / "never-open"
    monkeypatch.setenv("AUDITCTL_DB", str(unreachable))
    result = CliRunner().invoke(cli, _argv(source, report_path, output, report_raw))
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"material_sha256": _digest(output)}
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert list(output.parent.iterdir()) == [output]
    assert not unreachable.exists()
    assert material.verify_material(
        output.read_bytes(), report_raw, _sha(report_raw)
    ) == _digest(output)


def test_material_bound_fails_no_output(tmp_path, monkeypatch):
    source = _snapshot(tmp_path, 2, monkeypatch)
    report_path, report_raw, _ = _report(source, [(STREAM, 1)], tmp_path)
    output = _output_dir(tmp_path) / "material.json"
    monkeypatch.setattr(material, "_MAX_MATERIAL_BYTES", 50)
    result = CliRunner().invoke(cli, _argv(source, report_path, output, report_raw))
    assert result.exit_code != 0
    assert not output.exists() and not list(output.parent.iterdir())


def test_fsync_fault_before_publish_leaves_no_output(tmp_path, monkeypatch):
    source = _snapshot(tmp_path, 2, monkeypatch)
    report_path, report_raw, _ = _report(source, [(STREAM, 1)], tmp_path)
    output = _output_dir(tmp_path) / "material.json"

    def fail(_fd):
        raise OSError("fixture injected fsync failure")

    monkeypatch.setattr(material.os, "fsync", fail)
    result = CliRunner().invoke(cli, _argv(source, report_path, output, report_raw))
    assert result.exit_code != 0
    assert not output.exists() and not list(output.parent.iterdir())


def test_separate_processes_same_output_never_overwrite(tmp_path, monkeypatch):
    source = _snapshot(tmp_path, 4, monkeypatch)
    report_path, report_raw, _ = _report(source, [(STREAM, 1)], tmp_path)
    output = _output_dir(tmp_path) / "material.json"
    code = "from auditctl.cli import cli; cli()"
    command = [
        sys.executable,
        "-c",
        code,
        *_argv(source, report_path, output, report_raw),
    ]
    env = {
        "PATH": os.defpath,
        "HOME": str(tmp_path),
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        "AUDITCTL_DB": str(tmp_path / "never-open"),
    }
    processes = [
        subprocess.Popen(
            command,
            env=env,
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for _ in range(2)
    ]
    outcomes = [(process, process.communicate(timeout=20)) for process in processes]
    assert sorted(process.returncode for process, _ in outcomes) == [0, 1]
    assert [p.name for p in output.parent.iterdir()] == [output.name]
    assert not (tmp_path / "never-open").exists()
    assert material.verify_material(
        output.read_bytes(), report_raw, _sha(report_raw)
    ) == _digest(output)
    for process, (stdout, stderr) in outcomes:
        assert b"private caf" not in stdout + stderr
        if process.returncode == 0:
            assert json.loads(stdout) == {"material_sha256": _digest(output)}


def test_directory_fsync_failure_keeps_complete_existing_output(tmp_path, monkeypatch):
    source = _snapshot(tmp_path, 2, monkeypatch)
    report_path, report_raw, _ = _report(source, [(STREAM, 1)], tmp_path)
    output = _output_dir(tmp_path) / "material.json"
    original_fsync = material.os.fsync

    def fail_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("fixture injected directory fsync failure")
        original_fsync(fd)

    monkeypatch.setattr(material.os, "fsync", fail_directory)
    result = CliRunner().invoke(cli, _argv(source, report_path, output, report_raw))
    assert result.exit_code != 0
    assert "durability unknown" in result.output
    assert material.verify_material(
        output.read_bytes(), report_raw, _sha(report_raw)
    ) == _digest(output)
    before = output.read_bytes()
    result = CliRunner().invoke(cli, _argv(source, report_path, output, report_raw))
    assert result.exit_code != 0
    assert output.read_bytes() == before
    assert list(output.parent.iterdir()) == [output]


def test_process_killed_after_file_fsync_before_publication(tmp_path, monkeypatch):
    import time

    source = _snapshot(tmp_path, 4, monkeypatch)
    report_path, report_raw, _ = _report(source, [(STREAM, 1)], tmp_path)
    directory = _output_dir(tmp_path)
    output = directory / "material.json"
    ready = directory / "ready"
    # A process-local barrier after file fsync, before the publication syscall.
    # The process is really killed; no graceful cleanup receives control.
    code = """import pathlib, signal, sys
from auditctl import index_source_material as m
from auditctl.cli import cli
def barrier(*a, **kw):
    pathlib.Path(sys.argv.pop(1)).touch()
    signal.pause()
m.os.link = barrier
cli(args=sys.argv[2:])
"""
    command = [
        sys.executable,
        "-c",
        code,
        str(ready),
        *_argv(source, report_path, output, report_raw),
    ]
    env = {
        "PATH": os.defpath,
        "HOME": str(tmp_path),
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        "AUDITCTL_DB": str(tmp_path / "never-open"),
    }
    process = subprocess.Popen(
        command, env=env, cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    try:
        deadline = time.monotonic() + 10
        while (
            not ready.exists()
            and process.poll() is None
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
        assert ready.exists(), "process did not reach pre-publication barrier"
    finally:
        process.kill()
        stdout, stderr = process.communicate(timeout=10)
    assert not output.exists()
    [leftover] = directory.glob(".index-material-*")
    assert stat.S_IMODE(leftover.stat().st_mode) == 0o600
    assert material.verify_material(
        leftover.read_bytes(), report_raw, _sha(report_raw)
    ) == _digest(leftover)
    assert b"private caf" not in stdout + stderr
    result = CliRunner().invoke(cli, _argv(source, report_path, output, report_raw))
    assert result.exit_code == 0, result.output
    assert output.read_bytes() == leftover.read_bytes()
    assert not (tmp_path / "never-open").exists()
