"""Named scenario steps, and what a scenario leaves behind to look at."""

import json
import logging
import re
import shutil
from collections.abc import AsyncGenerator, Generator, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Protocol

import pytest

from scenarios.harness.discord.state import RecordedMessage
from scenarios.harness.video import SILENT_NARRATOR, Narrator

logger = logging.getLogger(__name__)

ARTIFACTS_DIRECTORY = Path(__file__).resolve().parents[1] / "artifacts"
SCREENSHOT_SUFFIX = ".png"
SCREENSHOT_NAME_MAX_LENGTH = 80


class TakeScreenshot(Protocol):
    async def __call__(self, *, path: Path) -> None: ...


@contextmanager
def named_step(title: str) -> Generator[None]:
    """A step without a screenshot: a failure in it names it."""
    logger.info("scenario step: %s", title)
    try:
        yield
    # pytest's own failures (pytest.fail, pytest.raises) are no Exception.
    except (Exception, pytest.fail.Exception) as exc:
        exc.add_note(f"scenario step failed: {title}")
        raise


class ScenarioSteps:
    """Named steps that each end with a screenshot, also when they fail."""

    def __init__(
        self,
        *,
        directory: Path,
        take_screenshot: TakeScreenshot,
        narrator: Narrator = SILENT_NARRATOR,
    ) -> None:
        self.__directory = directory
        self.__take_screenshot = take_screenshot
        self.__narrator = narrator
        self.__count = 0

    @asynccontextmanager
    async def step(self, title: str) -> AsyncGenerator[None]:
        self.__count += 1
        path = self.__directory / screenshot_name(number=self.__count, title=title)
        await self.__narrator.show_step(title)
        try:
            with named_step(title):
                yield
        except (Exception, pytest.fail.Exception) as exc:
            try:
                await self.__take_screenshot(path=path)
            except Exception as screenshot_error:
                told = f"{type(screenshot_error).__name__}: {screenshot_error}"
                notes = getattr(screenshot_error, "__notes__", [])
                exc.add_note("\n".join([f"at its screenshot: {told}", *notes]))
            raise
        try:
            await self.__take_screenshot(path=path)
        except Exception as screenshot_error:
            screenshot_error.add_note(f"at the screenshot after scenario step: {title}")
            raise


def screenshot_name(*, number: int, title: str) -> str:
    """The title as a plain file name; a step number it starts with is dropped."""
    unnumbered = re.sub(r"^\d+\.\s", "", title)
    words = [f"{number:02}", *re.findall(r"[^\W_]+", unnumbered)]
    stem = "-".join(words)[: SCREENSHOT_NAME_MAX_LENGTH - len(SCREENSHOT_SUFFIX)]
    return stem.rstrip("-") + SCREENSHOT_SUFFIX


def empty_directory(directory: Path) -> None:
    """Leave the directory there with nothing in it."""
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(parents=True)


def write_recorded_messages(
    *, directory: Path, messages: Sequence[RecordedMessage]
) -> None:
    """Leave what the bot sent, for the check against real Discord."""
    (directory / "messages.json").write_text(
        json.dumps(
            [asdict(message) for message in messages], ensure_ascii=False, indent=2
        ),
        encoding="utf-8",
    )
