"""The browser the look-alike page is opened in: Chromium, headless, offline."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import pytest
from playwright.async_api import Browser, Page, Route, async_playwright
from playwright.async_api import Error as PlaywrightError

LOCAL_HOST = "127.0.0.1"
MISSING_BROWSER = "Executable doesn't exist"
# A guard: whatever is acted on is known to be there.
ACTION_TIMEOUT_MILLISECONDS = 5000
# Nobody watches: a click waits for two frames, which need not be 1/60 second apart.
BROWSER_ARGUMENTS = ["--disable-frame-rate-limit"]

SCROLL_TO_NEWEST_MESSAGE = """
() => { const log = document.getElementById("log"); log.scrollTop = log.scrollHeight; }
"""


@asynccontextmanager
async def launch_browser() -> AsyncGenerator[Browser]:
    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch(args=BROWSER_ARGUMENTS)
        except PlaywrightError as error:
            if MISSING_BROWSER not in error.message:
                raise
            pytest.fail("Chromium is not installed. Run `make browser`.", pytrace=False)
        try:
            yield browser
        finally:
            await browser.close()


def is_remote(url: str) -> bool:
    return urlsplit(url).hostname != LOCAL_HOST


async def refuse(route: Route) -> None:
    await route.abort("blockedbyclient")


@asynccontextmanager
async def open_local_page(
    *, browser: Browser, allow_inline_styles: bool = False
) -> AsyncGenerator[Page]:
    """A page with nothing remembered, that reaches this machine only.

    The page's own policy refuses inline styles; what is drawn over a video needs them.
    """
    context = await browser.new_context(
        viewport={"width": 1100, "height": 900},
        locale="en-US",
        timezone_id="Europe/Riga",
        color_scheme="dark",
        service_workers="block",
        bypass_csp=allow_inline_styles,
    )
    try:
        context.set_default_timeout(ACTION_TIMEOUT_MILLISECONDS)
        await context.route(is_remote, refuse)
        yield await context.new_page()
    finally:
        await context.close()


async def scroll_to_newest_message(page: Page) -> None:
    await page.evaluate(SCROLL_TO_NEWEST_MESSAGE)
