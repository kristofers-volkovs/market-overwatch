"""Steps 1 to 3: linters, unit tests and scenario tests."""

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from pipeline.commands import CommandResult, last_lines, run_command
from pipeline.errors import ActionNeededError
from pipeline.git_repository import GitRepository, checkout_with_settings
from pipeline.pytest_run import PytestResult, run_pytest

# More failures than this are no old ones; looking each up on the base takes long.
MAXIMUM_TESTS_TRIED_ON_BASE = 10


@dataclass(frozen=True, slots=True, kw_only=True)
class TestGroup:
    __test__ = False

    name: str
    arguments: tuple[str, ...]


LINT = "lint"
# These may run at once: only `tests/scenarios` and `scenarios` share a database.
TEST_GROUPS = (
    TestGroup(name="tests", arguments=("tests", "--ignore=tests/scenarios")),
    TestGroup(name="scenarios", arguments=("tests/scenarios", "scenarios")),
)
CHECK_NAMES = (LINT, *(group.name for group in TEST_GROUPS))


class CheckRunner:
    def __init__(
        self, *, repository: GitRepository, base_commit: str, log_directory: Path
    ) -> None:
        self.__repository = repository
        self.__base_commit = base_commit
        self.__log_directory = log_directory

    def run_all(self) -> list[str]:
        """Run every check; the failing tests that fail on the base in the same way."""
        self.__run_lint()
        self.__start_database()
        with ThreadPoolExecutor() as executor:
            results = list(executor.map(self.__run_tests, TEST_GROUPS))
        failed = [
            (group, result)
            for group, result in zip(TEST_GROUPS, results, strict=True)
            if not result.command.succeeded
        ]
        messages: dict[str, str] = {}
        for _, result in failed:
            messages |= result.messages_by_failed_test
        failing_on_base = self.__failing_on_base(messages)
        every_failure_is_known = all(
            result.messages_by_failed_test for _, result in failed
        )
        if every_failure_is_known and len(failing_on_base) == len(messages):
            return failing_on_base
        problems = [
            self.__describe_failure(group.name, result=result.command)
            for group, result in failed
        ]
        if failing_on_base:
            problems.append(
                f"These fail on the base too, leave them: {', '.join(failing_on_base)}"
            )
        raise ActionNeededError("\n\n".join([*problems, "Fix the cause and commit."]))

    def __run_lint(self) -> None:
        result = run_command(["make", "lint"], directory=self.__repository.directory)
        self.__write_log(LINT, result=result)
        if not result.succeeded:
            raise ActionNeededError(
                f"{self.__describe_failure(LINT, result=result)}\n\n"
                "Fix it (`make check` fixes what can be fixed by itself) and commit."
            )

    def __start_database(self) -> None:
        result = run_command(["make", "run-db"], directory=self.__repository.directory)
        if not result.succeeded:
            raise ActionNeededError(
                f"the database did not start:\n{last_lines(result.errors)}"
            )

    def __run_tests(self, group: TestGroup) -> PytestResult:
        result = run_pytest(
            group.arguments,
            directory=self.__repository.directory,
            report_path=self.__log_directory / f"{group.name}.xml",
        )
        self.__write_log(group.name, result=result.command)
        return result

    def __write_log(self, check_name: str, *, result: CommandResult) -> None:
        self.__log_directory.mkdir(parents=True, exist_ok=True)
        self.__log_path(check_name).write_text(
            result.everything_printed, encoding="utf-8"
        )

    def __describe_failure(self, check_name: str, *, result: CommandResult) -> str:
        return (
            f"{check_name} FAIL, all of it in {self.__log_path(check_name)}:\n"
            f"{last_lines(result.everything_printed)}"
        )

    def __log_path(self, check_name: str) -> Path:
        return self.__log_directory / f"{check_name}.log"

    def __failing_on_base(self, messages: Mapping[str, str]) -> list[str]:
        if not messages or len(messages) > MAXIMUM_TESTS_TRIED_ON_BASE:
            return []
        with checkout_with_settings(
            repository=self.__repository, commit=self.__base_commit
        ) as base:
            return [
                test
                for test, message in messages.items()
                if run_pytest(
                    [test],
                    directory=base.directory,
                    report_path=self.__log_directory / "base.xml",
                ).messages_by_failed_test
                == {test: message}
            ]
