"""What went wrong at the fake Discord, and which of it the scenario expected."""

import re
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass

from scenarios.harness.errors import ScenarioHarnessError


@dataclass(slots=True, kw_only=True)
class ExpectedProblem:
    match: str
    seen: bool = False


class ProblemList:
    def __init__(self) -> None:
        self.__all: list[str] = []
        self.__unexpected: list[str] = []
        self.__expected_now: list[ExpectedProblem] = []

    @property
    def all(self) -> list[str]:
        return list(self.__all)

    @property
    def unexpected(self) -> list[str]:
        return list(self.__unexpected)

    def report(self, problem: str) -> None:
        self.__all.append(problem)
        matching = [
            expected
            for expected in self.__expected_now
            if re.search(expected.match, problem)
        ]
        for expected in matching:
            expected.seen = True
        if not matching:
            self.__unexpected.append(problem)

    @contextmanager
    def expecting(self, *, match: str) -> Generator[None]:
        """Expect problems matching the pattern inside the block, at least one."""
        expected = ExpectedProblem(match=match)
        self.__expected_now.append(expected)
        try:
            yield
        finally:
            self.__expected_now.remove(expected)
        if not expected.seen:
            raise ScenarioHarnessError(
                f"no problem matched {match!r}; problems: {self.__all}"
            )
