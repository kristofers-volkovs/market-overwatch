"""Running pytest and reading which tests failed, and how, from its report."""

import xml.etree.ElementTree as ElementTree
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pipeline.commands import CommandResult, run_command

TESTS_FAILED_EXIT_CODE = 1
# The only report family that names each test's file.
REPORT_FAMILY = "junit_family=xunit1"


@dataclass(frozen=True, slots=True, kw_only=True)
class PytestResult:
    command: CommandResult
    # Each failed test with its message; empty when anything but a test's own body failed.
    messages_by_failed_test: dict[str, str]


def run_pytest(
    arguments: Sequence[str], *, directory: Path, report_path: Path
) -> PytestResult:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.unlink(missing_ok=True)
    result = run_command(
        [
            "uv",
            "run",
            "pytest",
            "-q",
            f"--override-ini={REPORT_FAMILY}",
            f"--junitxml={report_path}",
            *arguments,
        ],
        directory=directory,
    )
    messages = (
        read_failures(report_path)
        if result.exit_code == TESTS_FAILED_EXIT_CODE and report_path.exists()
        else {}
    )
    return PytestResult(command=result, messages_by_failed_test=messages)


def read_failures(report_path: Path) -> dict[str, str]:
    report = ElementTree.parse(report_path)
    if report.find(".//error") is not None:
        return {}
    return {
        id_of_test(test): failure.get("message", "")
        for test in report.iter("testcase")
        for failure in test.findall("failure")
    }


def id_of_test(test: ElementTree.Element) -> str:
    """As pytest takes it: `tests/test_a.py::TestThing::test_name`."""
    file = test.get("file", "")
    module = file.removesuffix(".py").replace("/", ".")
    classes = test.get("classname", "").removeprefix(module).split(".")
    return "::".join([file, *filter(None, classes), test.get("name", "")])
