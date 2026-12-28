"""Steps 1 to 3: linters, unit tests and scenario tests."""

import re
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from pipeline.commands import CommandResult, last_lines, run_command
from pipeline.errors import ActionNeededError
from pipeline.git_repository import GitRepository, checkout_with_settings

# More failures than this are no old ones; looking each up on the base takes long.
MAXIMUM_TESTS_TRIED_ON_BASE = 10
# Without a wide terminal pytest cuts the messages of its summary short.
PYTEST = ("env", "COLUMNS=2000", "uv", "run", "pytest", "-q", "-rfE")
TESTS_FAILED_EXIT_CODE = 1
SUMMARY_HEADING = re.compile(r"^=+ short test summary info =+$", re.MULTILINE)
FAILED_TEST = re.compile(r"^FAILED (.+?)(?: - (.*))?$", re.MULTILINE)
TEST_ERROR = re.compile(r"^ERROR ", re.MULTILINE)


@dataclass(frozen=True, slots=True, kw_only=True)
class Check:
    name: str
    arguments: tuple[str, ...]


LINT = Check(name="lint", arguments=("make", "lint"))
# These may run at once: only `tests/scenarios` and `scenarios` share a database.
TEST_CHECKS = (
    Check(name="tests", arguments=(*PYTEST, "tests", "--ignore=tests/scenarios")),
    Check(name="scenarios", arguments=(*PYTEST, "tests/scenarios", "scenarios")),
)
CHECK_NAMES = (LINT.name, *(check.name for check in TEST_CHECKS))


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
            results = list(executor.map(self.__run, TEST_CHECKS))
        failed = [
            (check, result)
            for check, result in zip(TEST_CHECKS, results, strict=True)
            if not result.succeeded
        ]
        messages_per_check = [failure_messages_by_test(result) for _, result in failed]
        messages: dict[str, str] = {}
        for messages_of_check in messages_per_check:
            messages |= messages_of_check
        failing_on_base = self.__failing_on_base(messages)
        if all(messages_per_check) and len(failing_on_base) == len(messages):
            return failing_on_base
        problems = [
            self.__describe_failure(check, result=result) for check, result in failed
        ]
        if failing_on_base:
            problems.append(
                f"These fail on the base too, leave them: {', '.join(failing_on_base)}"
            )
        raise ActionNeededError("\n\n".join([*problems, "Fix the cause and commit."]))

    def __run_lint(self) -> None:
        result = self.__run(LINT)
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

    def __run(self, check: Check) -> CommandResult:
        result = run_command(check.arguments, directory=self.__repository.directory)
        self.__log_directory.mkdir(parents=True, exist_ok=True)
        self.__log_path(check).write_text(result.everything_printed, encoding="utf-8")
        return result

    def __describe_failure(self, check: Check, *, result: CommandResult) -> str:
        return (
            f"{check.name} FAIL, all of it in {self.__log_path(check)}:\n"
            f"{last_lines(result.everything_printed)}"
        )

    def __log_path(self, check: Check) -> Path:
        return self.__log_directory / f"{check.name}.log"

    def __failing_on_base(self, messages: Mapping[str, str]) -> list[str]:
        if not messages or len(messages) > MAXIMUM_TESTS_TRIED_ON_BASE:
            return []
        with checkout_with_settings(
            repository=self.__repository,
            commit=self.__base_commit,
            directory=self.__log_directory / "base",
        ) as base:
            return [
                test
                for test, message in messages.items()
                if failure_messages_by_test(
                    run_command([*PYTEST, test], directory=base.directory)
                )
                == {test: message}
            ]


def failure_messages_by_test(result: CommandResult) -> dict[str, str]:
    """Each failed test with its message; empty when anything but a test's own body failed."""
    *_, summary = SUMMARY_HEADING.split(result.output)
    if result.exit_code != TESTS_FAILED_EXIT_CODE or TEST_ERROR.search(summary):
        return {}
    return dict(FAILED_TEST.findall(summary))
