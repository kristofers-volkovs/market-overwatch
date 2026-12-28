"""A video of a scenario for a person: titles, what the owner does, time to read."""

import asyncio
import html
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from playwright.async_api import Page, ViewportSize

from scenarios.harness.browser import scroll_to_newest_message

STEP_TITLE_MILLISECONDS = 2000
ACTION_SECONDS = 0.7
READING_SECONDS = 1.2
# GitHub takes 10 MB a video; this keeps the longest scenario well below.
VIDEO_SIZE: ViewportSize = {"width": 880, "height": 720}
ACTION_CAPTION = """
<div style="position: absolute; top: 60px; right: 16px; padding: 8px 14px;
 border-radius: 8px; background: #5865f2; color: #fff; font: 18px sans-serif">{}</div>
"""


class Narrator:
    """Tells nothing and never waits: a scenario nobody watches."""

    async def show_step(self, title: str) -> None:
        pass

    async def show_action(self, action: str) -> None:
        pass

    async def show_newest_message(self) -> None:
        pass


SILENT_NARRATOR = Narrator()


class VideoNarrator(Narrator):
    def __init__(self, *, page: Page) -> None:
        self.__page = page

    async def show_step(self, title: str) -> None:
        await self.__page.screencast.show_chapter(
            title, duration=STEP_TITLE_MILLISECONDS
        )

    async def show_action(self, action: str) -> None:
        caption = ACTION_CAPTION.format(html.escape(action))
        async with await self.__page.screencast.show_overlay(caption):
            await asyncio.sleep(ACTION_SECONDS)

    async def show_newest_message(self) -> None:
        await scroll_to_newest_message(self.__page)
        await asyncio.sleep(READING_SECONDS)


@asynccontextmanager
async def record_video(*, page: Page, path: Path) -> AsyncGenerator[None]:
    await page.screencast.start(path=path, size=VIDEO_SIZE)
    try:
        yield
    finally:
        await page.screencast.stop()
