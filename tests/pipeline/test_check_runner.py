from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from pipeline import checks
from pipeline.checks import CheckRunner
from pipeline.commands import CommandResult
from pipeline.errors import ActionNeededError
from tests.pipeline.conftest import ThrowawayRepository

SUMMARY = "== short test summary info ==\n"
FAILURE = f"{SUMMARY}FAILED tests/test_scan.py::test_stores - assert 1 == 2\n"
PASSED = CommandResult(exit_code=0, output="1 passed", errors="")
FAILED = CommandResult(exit_code=1, output=FAILURE, errors="")


@pytest.fixture
def results(mocker: MockerFixture) -> dict[str, CommandResult]:
    """What a command ends with, by its last argument; the others pass."""
    given: dict[str, CommandResult] = {}

    def run(arguments: list[str], *, directory: Path) -> CommandResult:
        del directory
        return given.get(arguments[-1], PASSED)

    mocker.patch.object(checks, "run_command", side_effect=run)
    return given


@pytest.fixture
def runner(repository: ThrowawayRepository, tmp_path: Path) -> CheckRunner:
    return CheckRunner(
        repository=repository,
        base_commit=repository.head_commit(),
        log_directory=tmp_path / "logs",
    )


class TestRunAll:
    @pytest.mark.usefixtures("results")
    def test_everything_passes(self, runner: CheckRunner) -> None:
        assert runner.run_all() == []

    def test_a_lint_failure_is_shown(
        self, runner: CheckRunner, results: dict[str, CommandResult]
    ) -> None:
        results["lint"] = CommandResult(exit_code=1, output="E501 too long", errors="")
        with pytest.raises(ActionNeededError, match=r"lint FAIL(.|\n)*E501 too long"):
            runner.run_all()

    def test_a_test_that_passes_on_the_base_is_to_be_fixed(
        self, runner: CheckRunner, results: dict[str, CommandResult]
    ) -> None:
        results["scenarios"] = FAILED
        with pytest.raises(ActionNeededError, match="scenarios FAIL") as raised:
            runner.run_all()
        assert "fail on the base too" not in str(raised.value)

    def test_a_test_that_fails_on_the_base_too_is_only_named(
        self, runner: CheckRunner, results: dict[str, CommandResult]
    ) -> None:
        results["scenarios"] = FAILED
        results["tests/test_scan.py::test_stores"] = FAILED
        assert runner.run_all() == ["tests/test_scan.py::test_stores"]

    @pytest.mark.parametrize(
        "on_base",
        [
            FAILURE.replace("1 == 2", "3 == 4"),
            f"{SUMMARY}ERROR tests/test_scan.py::test_stores - no database",
        ],
        ids=["another message", "an error around the test"],
    )
    def test_a_test_that_fails_otherwise_on_the_base_is_to_be_fixed(
        self, runner: CheckRunner, results: dict[str, CommandResult], on_base: str
    ) -> None:
        results["scenarios"] = FAILED
        results["tests/test_scan.py::test_stores"] = CommandResult(
            exit_code=1, output=on_base, errors=""
        )
        with pytest.raises(ActionNeededError, match="scenarios FAIL"):
            runner.run_all()

    def test_a_run_that_broke_without_a_failed_test_is_a_failure(
        self, runner: CheckRunner, results: dict[str, CommandResult]
    ) -> None:
        results["scenarios"] = CommandResult(exit_code=4, output="", errors="crashed")
        with pytest.raises(ActionNeededError, match="crashed"):
            runner.run_all()
