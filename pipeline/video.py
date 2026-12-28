"""Step 5: a video of the scenario that shows the change."""

from pathlib import Path

from pipeline.checks import PYTEST, failure_messages_by_test
from pipeline.commands import CommandResult, last_lines, run_command
from pipeline.errors import ActionNeededError
from pipeline.git_repository import GitRepository, checkout_with_settings

AFTER_VIDEO = "after.webm"
BEFORE_VIDEO = "before.webm"
# What the new scenario needs beside the old `src`.
SCENARIO_PATHS = ("scenarios", "tests", "conftest.py", "pyproject.toml", "uv.lock")


class VideoRecorder:
    def __init__(
        self, *, repository: GitRepository, scenario: str, directory: Path
    ) -> None:
        self.__repository = repository
        self.__scenario = scenario
        self.__directory = directory

    def record_after(self) -> None:
        """The scenario passing on this branch."""
        result = self.__record(repository=self.__repository, filename=AFTER_VIDEO)
        if not result.succeeded:
            raise ActionNeededError(
                f"{self.__scenario} failed while it was recorded:\n"
                f"{last_lines(result.everything_printed)}"
            )

    def record_before(self, *, base_commit: str) -> None:
        """The scenario of this branch failing on the code without the fix."""
        with checkout_with_settings(
            repository=self.__repository,
            commit=base_commit,
            directory=self.__directory / "base",
        ) as base:
            base.take_files_from(
                commit=self.__repository.head_commit(), paths=SCENARIO_PATHS
            )
            result = self.__record(repository=base, filename=BEFORE_VIDEO)
        if self.__scenario not in failure_messages_by_test(result):
            raise ActionNeededError(
                f"{self.__scenario} has to fail without the fix, in one of its steps, to"
                f" show the bug. It did not:\n{last_lines(result.everything_printed)}"
            )

    def __record(self, *, repository: GitRepository, filename: str) -> CommandResult:
        path = self.__directory / filename
        path.unlink(missing_ok=True)
        self.__directory.mkdir(parents=True, exist_ok=True)
        result = run_command(
            [*PYTEST, self.__scenario, f"--record-video={path}"],
            directory=repository.directory,
        )
        if not path.exists():
            raise ActionNeededError(
                f"{self.__scenario} left no video:\n"
                f"{last_lines(result.everything_printed)}"
            )
        return result
