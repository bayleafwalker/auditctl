"""Fail unless every test of one module ran and passed, according to a JUnit report.

pytest exits 0 when a module is skipped, whatever the reason.

    python verification/check_tests_ran.py report.xml tests.test_central_pg_integration
"""
import sys
import xml.etree.ElementTree as ET


def problem(report: str, module: str) -> str | None:
    cases = [
        case
        for case in ET.parse(report).iter("testcase")
        # A module skipped during collection is one case named after the module.
        if module in (case.get("classname"), case.get("name"))
    ]
    if not cases:
        return f"{module}: no tests in the report"
    not_passed = [case.get("name") for case in cases if any(
        child.tag in ("skipped", "failure", "error") for child in case
    )]
    if not_passed:
        return f"{module}: {len(not_passed)} of {len(cases)} did not pass: {not_passed[0]}"
    print(f"{module}: {len(cases)} tests ran and passed")
    return None


if __name__ == "__main__":
    sys.exit(problem(*sys.argv[1:3]))
