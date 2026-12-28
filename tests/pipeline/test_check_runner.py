from collections.abc import Sequence
from pathlib import Path

import pytest

from pipeline import checks
from pipeline.checks import CheckRunner
from pipeline.commands import CommandResult
from pipeline.errors import ActionNeededError
from pipeline.pytest_run import PytestResult
from tests.pipeline.conftest import ThrowawayRepository

TEST = "tests/test_scan.py::test_stores"
PASSED = CommandResult(exit_code=0, output="", errors="")


def failed_run(*, messages: dict[str, str], output: str = "") -> PytestResult:
    return PytestResult(
        command=CommandResult(exit_code=1, output=output, errors=""),
        messages_by_failed_test=messages,
    )


class FakeRuns:
    """What `make` and pytest end with, pytest by its last argument; all pass at first."""

    def __init__(self) -> None:
        self.make = PASSED
        self.by_last_argument: dict[str, PytestResult] = {}

    def run_command(self, arguments: list[str], *, directory: Path) -> CommandResult:
        del arguments, directory
        return self.make

    def run_pytest(
        self, arguments: Sequence[str], *, directory: Path, report_path: Path
    ) -> PytestResult:
        del directory, report_path
        passed = PytestResult(command=PASSED, messages_by_failed_test={})
        return self.by_last_argument.get(arguments[-1], passed)


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch) -> FakeRuns:
    fake = FakeRuns()
    monkeypatch.setattr(checks, "run_command", fake.run_command)
    monkeypatch.setattr(checks, "run_pytest", fake.run_pytest)
    return fake


@pytest.fixture
def runner(
    repository: ThrowawayRepository, tmp_path: Path, runs: FakeRuns
) -> CheckRunner:
    del runs
    return CheckRunner(
        repository=repository,
        base_commit=repository.head_commit(),
        log_directory=tmp_path / "logs",
    )


class TestRunAll:
    def test_everything_passes(self, runner: CheckRunner) -> None:
        assert runner.run_all() == []

    def test_a_lint_failure_is_shown(self, runner: CheckRunner, runs: FakeRuns) -> None:
        runs.make = CommandResult(exit_code=1, output="E501 too long", errors="")
        with pytest.raises(ActionNeededError, match=r"lint FAIL(.|\n)*E501 too long"):
            runner.run_all()

    def test_a_test_that_passes_on_the_base_is_to_be_fixed(
        self, runner: CheckRunner, runs: FakeRuns
    ) -> None:
        runs.by_last_argument["scenarios"] = failed_run(messages={TEST: "1 == 2"})
        with pytest.raises(ActionNeededError, match="scenarios FAIL") as raised:
            runner.run_all()
        assert "fail on the base too" not in str(raised.value)

    def test_a_test_that_fails_on_the_base_too_is_only_named(
        self, runner: CheckRunner, runs: FakeRuns
    ) -> None:
        runs.by_last_argument["scenarios"] = failed_run(messages={TEST: "1 == 2"})
        runs.by_last_argument[TEST] = failed_run(messages={TEST: "1 == 2"})
        assert runner.run_all() == [TEST]

    @pytest.mark.parametrize(
        "messages_on_base",
        [{TEST: "3 == 4"}, {}],
        ids=["another message", "an error around the test"],
    )
    def test_a_test_that_fails_otherwise_on_the_base_is_to_be_fixed(
        self, runner: CheckRunner, runs: FakeRuns, messages_on_base: dict[str, str]
    ) -> None:
        runs.by_last_argument["scenarios"] = failed_run(messages={TEST: "1 == 2"})
        runs.by_last_argument[TEST] = failed_run(messages=messages_on_base)
        with pytest.raises(ActionNeededError, match="scenarios FAIL"):
            runner.run_all()

    def test_a_run_that_broke_without_a_failed_test_is_a_failure(
        self, runner: CheckRunner, runs: FakeRuns
    ) -> None:
        runs.by_last_argument["scenarios"] = failed_run(messages={}, output="crashed")
        with pytest.raises(ActionNeededError, match="crashed"):
            runner.run_all()
