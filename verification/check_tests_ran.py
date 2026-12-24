"""Check from a JUnit report that the tests written in one module ran.

    python verification/check_tests_ran.py report.xml tests.test_central_pg_integration

pytest exits 0 when tests are skipped or deselected. This fails unless every test
function in the module's current source has at least one case in the report, and
every reported case of the module, including those in classes, neither failed nor
was skipped. An expected failure counts as skipped.

Tests count per class, and also when written inside an ``if``, ``try`` or ``with``.
A test under a condition that is false here did not run, so it fails the check.

It cannot see a test that was removed from the source or renamed so that pytest no
longer collects it, a deselected parameter of a test whose other parameters ran, a
deselected test that is inherited, generated or in a class not named ``Test...``, or
that a passing test was marked as an expected failure. Those show in the diff.
"""
import ast
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def written_tests(node: ast.AST, where: str) -> set[tuple[str, str]]:
    """Each test below ``node`` as JUnit names it: (module and classes, function)."""
    found: set[tuple[str, str]] = set()
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if child.name.startswith("test"):
                found.add((where, child.name))
        elif isinstance(child, ast.ClassDef):
            if child.name.startswith("Test"):
                found |= written_tests(child, f"{where}.{child.name}")
        else:
            found |= written_tests(child, where)
    return found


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
    written = written_tests(ast.parse(source.read_text(encoding="utf-8")), module)
    ran = {(case.get("classname"), case.get("name", "").split("[")[0]) for case in cases}
    not_run = sorted(".".join(test) for test in written - ran)
    if not written or not_run:
        return f"{module}: {len(not_run)} of {len(written)} test functions did not run: {not_run[:1]}"
    print(f"{module}: all {len(written)} test functions ran, {len(cases)} cases passed")
    return None


if __name__ == "__main__":
    sys.exit(problem(*sys.argv[1:3]))
