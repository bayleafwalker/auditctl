"""Check from a JUnit report that the tests written in one module ran.

    python verification/check_tests_ran.py report.xml tests.test_central_pg_integration

pytest exits 0 when tests are skipped or deselected. This fails unless every test
function in the module's current source has at least one case in the report, and
every reported case of the module, including those in classes, neither failed nor
was skipped. An expected failure counts as skipped.

It cannot see a test that was removed from the source or renamed so that pytest no
longer collects it, a deselected parameter of a test whose other parameters ran, or
that a passing test was marked as an expected failure. Those show in the diff.
"""
import ast
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def written_tests(source: str) -> set[str]:
    body = ast.parse(source).body
    classes = [node for node in body if isinstance(node, ast.ClassDef) and node.name.startswith("Test")]
    return {
        node.name
        for block in (body, *(cls.body for cls in classes))
        for node in block
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test")
    }


def problem(report: str, module: str) -> str | None:
    source = Path(*module.split(".")).with_suffix(".py")
    if not source.is_file():
        return f"{module}: no such file: {source}"
    cases = [
        case
        for case in ET.parse(report).iter("testcase")
        # A module skipped during collection is one case named after the module.
        if case.get("name") == module
        or f"{case.get('classname')}.".startswith(f"{module}.")
    ]
    not_passed = [
        case.get("name")
        for case in cases
        if any(child.tag in ("skipped", "failure", "error") for child in case)
    ]
    if not_passed:
        return f"{module}: {len(not_passed)} of {len(cases)} did not pass: {not_passed[0]}"
    written = written_tests(source.read_text(encoding="utf-8"))
    not_run = sorted(written - {case.get("name", "").split("[")[0] for case in cases})
    if not written or not_run:
        return f"{module}: {len(not_run)} of {len(written)} test functions did not run: {not_run[:1]}"
    print(f"{module}: all {len(written)} test functions ran, {len(cases)} cases passed")
    return None


if __name__ == "__main__":
    sys.exit(problem(*sys.argv[1:3]))
