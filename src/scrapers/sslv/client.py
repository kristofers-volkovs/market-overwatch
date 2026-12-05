"""Rate-gated, cookieless HTTP access to ss.lv. The only module that talks to ss.lv."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from urllib.parse import unquote, urlsplit

import httpx

from src.scrapers.sslv.exceptions import SslvError

logger = logging.getLogger(__name__)

SSLV_SCHEME = "https"
SSLV_HOST = "www.ss.lv"
HTML_MEDIA_TYPE = "text/html"
RETRY_WAITS_SECONDS: tuple[float, ...] = (5.0, 15.0, 45.0)
DOT_SEGMENTS = frozenset({".", ".."})


class SslvClient:
    """Fetches ss.lv pages one at a time, spaced, without cookies or redirects."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        min_delay_seconds: float,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.__client = client
        self.__min_delay_seconds = min_delay_seconds
        self.__sleep = sleep
        self.__clock = clock
        self.__lock = asyncio.Lock()
        self.__last_request_ended_at: float | None = None

    async def fetch(self, *, url: str) -> str:
        """GET an ss.lv page and return its HTML text, or raise SslvError.

        Retryable failures are retried after each wait in RETRY_WAITS_SECONDS.
        """
        self.__require_sslv_url(url=url)
        for attempt, retry_wait_seconds in enumerate(RETRY_WAITS_SECONDS, start=1):
            try:
                return await self.__fetch_once(url=url)
            except SslvError as exc:
                if not exc.retryable:
                    raise
                logger.warning(
                    "GET %s failed on attempt %d (%s), retrying in %.0f s",
                    url,
                    attempt,
                    exc,
                    retry_wait_seconds,
                )
            # Outside the lock, so other fetches are not blocked by this wait.
            await self.__sleep(retry_wait_seconds)
        return await self.__fetch_once(url=url)

    async def __fetch_once(self, *, url: str) -> str:
        async with self.__lock:
            await self.__wait_for_turn()
            try:
                response = await self.__client.get(url, follow_redirects=False)
            except httpx.TransportError as exc:
                raise SslvError("transport error", url=url, retryable=True) from exc
            except httpx.RequestError as exc:
                raise SslvError("request failed", url=url, retryable=False) from exc
            finally:
                self.__last_request_ended_at = self.__clock()
                self.__client.cookies.clear()
        logger.debug("GET %s -> %d", url, response.status_code)
        return self.__html_or_raise(url=url, response=response)

    def __require_sslv_url(self, *, url: str) -> None:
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

    async def __wait_for_turn(self) -> None:
        if self.__last_request_ended_at is None:
            return
        elapsed = self.__clock() - self.__last_request_ended_at
        remaining = self.__min_delay_seconds - elapsed
        if remaining > 0:
            await self.__sleep(remaining)

    def __html_or_raise(self, *, url: str, response: httpx.Response) -> str:
        status_code = response.status_code
        if response.is_redirect:
            location = response.headers.get("location", "<missing>")
            raise SslvError(
                f"redirected to {location}",
                url=url,
                status_code=status_code,
                retryable=False,
            )
        if status_code != httpx.codes.OK:
            raise SslvError(
                f"HTTP {status_code}",
                url=url,
                status_code=status_code,
                retryable=status_code == httpx.codes.TOO_MANY_REQUESTS
                or status_code >= httpx.codes.INTERNAL_SERVER_ERROR,
            )
        content_type = response.headers.get("content-type", "")
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type != HTML_MEDIA_TYPE:
            raise SslvError(
                f"expected {HTML_MEDIA_TYPE}, got {content_type or '<none>'}",
                url=url,
                status_code=status_code,
                retryable=False,
            )
        return response.text
