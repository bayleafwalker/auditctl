"""The CI guard, against reports that pytest itself writes with exit status 0."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "verification/check_tests_ran.py"
PASSING = "def test_one():\n    pass\n"


@pytest.mark.parametrize(
    "body, accepted",
    [
        (PASSING, True),
        ("import pytest\npytest.importorskip('no_such_driver')\n" + PASSING, False),
        (PASSING + "import pytest\n@pytest.mark.skip(reason='any words')\ndef test_two():\n    pass\n", False),
        (None, False),
    ],
    ids=["ran", "missing-driver", "one-skipped", "module-gone"],
)
def test_guard_requires_the_module_to_have_run(tmp_path: Path, body, accepted: bool) -> None:
    (tmp_path / "test_other.py").write_text(PASSING)
    if body is not None:
        (tmp_path / "test_target.py").write_text(body)
    report = tmp_path / "report.xml"
    suite = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--rootdir", str(tmp_path),
         f"--junitxml={report}", str(tmp_path)],
        cwd=tmp_path, capture_output=True, text=True,
    )
    assert suite.returncode == 0, suite.stdout
    guard = subprocess.run(
        [sys.executable, str(SCRIPT), str(report), "test_target"], capture_output=True, text=True
    )
    assert (guard.returncode == 0) is accepted, guard.stdout + guard.stderr
