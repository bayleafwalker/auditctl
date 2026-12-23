"""The CI guard, against reports that pytest itself writes with exit status 0."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "verification/check_tests_ran.py"
PASSING = "def test_one():\n    pass\n"


@pytest.mark.parametrize(
    "body, options, accepted",
    [
        (PASSING, [], True),
        ("class TestGroup:\n    def test_two(self):\n        pass\n", [], True),
        ("import pytest\npytest.importorskip('no_such_driver')\n" + PASSING, [], False),
        (PASSING + "import pytest\n@pytest.mark.skip(reason='any words')\ndef test_two():\n    pass\n", [], False),
        ("import pytest\nclass TestGroup:\n    @pytest.mark.skip\n    def test_two(self):\n        pass\n" + PASSING, [], False),
        (PASSING + "def test_two():\n    pass\n", ["--deselect", "test_target.py::test_two"], False),
        (None, [], False),
    ],
    ids=["ran", "ran-in-a-class", "missing-driver", "one-skipped", "skipped-in-a-class",
         "deselected", "module-gone"],
)
def test_guard_requires_the_module_to_have_run(
    tmp_path: Path, body, options, accepted: bool
) -> None:
    (tmp_path / "test_other.py").write_text(PASSING)
    if body is not None:
        (tmp_path / "test_target.py").write_text(body)
    report = tmp_path / "report.xml"
    suite = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--rootdir", str(tmp_path),
         f"--junitxml={report}", *options, "."],
        cwd=tmp_path, capture_output=True, text=True,
    )
    assert suite.returncode == 0, suite.stdout
    guard = subprocess.run(
        [sys.executable, str(SCRIPT), str(report), "test_target"],
        cwd=tmp_path, capture_output=True, text=True,
    )
    assert (guard.returncode == 0) is accepted, guard.stdout + guard.stderr
