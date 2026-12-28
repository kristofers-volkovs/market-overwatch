"""Sends requests to ss.lv one at a time, spaced and retried. The only module that talks to ss.lv."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from urllib.parse import unquote, urlsplit

import httpx

from src.scrapers.sslv.exceptions import SslvError
from src.scrapers.sslv.origin import SSLV_HOST, SSLV_SCHEME

logger = logging.getLogger(__name__)

RETRY_WAITS_SECONDS: tuple[float, ...] = (5.0, 15.0, 45.0)
DOT_SEGMENTS = frozenset({".", ".."})


class SpacedRequestSender:
    """The one gate every ss.lv request passes, a session's too; it keeps no cookies."""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient,
        min_delay_seconds: float,
        sleep: Callable[[float], Awaitable[None]],
        clock: Callable[[], float],
    ) -> None:
        self.__http_client = http_client
        self.__min_delay_seconds = min_delay_seconds
        self.__sleep = sleep
        self.__clock = clock
        self.__lock = asyncio.Lock()
        self.__last_request_ended_at: float | None = None

    async def with_retries(
        self, *, method: str, url: str, attempt: Callable[[], Awaitable[str]]
    ) -> str:
        """Run `attempt`, again after each wait in RETRY_WAITS_SECONDS while it fails retryably."""
        for attempt_number, retry_wait_seconds in enumerate(
            RETRY_WAITS_SECONDS, start=1
        ):
            try:
                return await attempt()
            except SslvError as error:
                if not error.retryable:
                    raise
                logger.warning(
                    "%s %s failed on attempt %d (%s), retrying in %.0f s",
                    method,
                    url,
                    attempt_number,
                    error,
                    retry_wait_seconds,
                )
            # Outside the lock, so other requests are not blocked by this wait.
            await self.__sleep(retry_wait_seconds)
        return await attempt()

    async def send(
        self,
        *,
        url: str,
        form: dict[str, str] | None = None,
        cookie_header: str | None = None,
    ) -> httpx.Response:
        """One GET, or POST of `form`, when its turn comes; the shared client's jar is left empty."""
        require_sslv_url(url=url)
        method = "GET" if form is None else "POST"
        headers = {} if cookie_header is None else {"cookie": cookie_header}
        async with self.__lock:
            await self.__wait_for_turn()
            try:
                response = await self.__http_client.request(
                    method, url, data=form, headers=headers, follow_redirects=False
                )
            except httpx.TransportError as error:
                raise SslvError("transport error", url=url, retryable=True) from error
            except httpx.RequestError as error:
                raise SslvError("request failed", url=url, retryable=False) from error
            finally:
                self.__last_request_ended_at = self.__clock()
                self.__http_client.cookies.clear()
        logger.debug("%s %s -> %d", method, url, response.status_code)
        return response

    async def __wait_for_turn(self) -> None:
        if self.__last_request_ended_at is None:
            return
        elapsed = self.__clock() - self.__last_request_ended_at
        remaining = self.__min_delay_seconds - elapsed
        if remaining > 0:
            await self.__sleep(remaining)


def require_sslv_url(*, url: str) -> None:
    parts = urlsplit(url)
    if (
        parts.scheme != SSLV_SCHEME
        or parts.netloc != SSLV_HOST
        or not parts.path.startswith("/")
    ):
        raise SslvError(
            f"refusing non-ss.lv URL (only {SSLV_SCHEME}://{SSLV_HOST}/...)",
            url=url,
            retryable=False,
        )
    # Decoded too: httpx sends %2e%2e as is, and the server may resolve it.
    if any(unquote(segment) in DOT_SEGMENTS for segment in parts.path.split("/")):
        raise SslvError(
            "refusing ss.lv URL with a dot segment in its path",
            url=url,
            retryable=False,
        )
