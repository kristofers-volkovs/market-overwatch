"""Rate-gated HTTP access to ss.lv, cookieless outside a session. The only module that talks to ss.lv."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Protocol
from urllib.parse import unquote, urlsplit

import httpx

from src.scrapers.sslv.exceptions import SslvError
from src.scrapers.sslv.origin import SSLV_HOST, SSLV_SCHEME

logger = logging.getLogger(__name__)

HTML_MEDIA_TYPE = "text/html"
RETRY_WAITS_SECONDS: tuple[float, ...] = (5.0, 15.0, 45.0)
DOT_SEGMENTS = frozenset({".", ".."})


class SendRequest(Protocol):
    async def __call__(
        self, *, url: str, form: dict[str, str] | None, cookie_header: str | None
    ) -> httpx.Response: ...


class SendWithRetries(Protocol):
    async def __call__(
        self, *, method: str, url: str, attempt: Callable[[], Awaitable[str]]
    ) -> str: ...


class SslvClient:
    """Fetches ss.lv pages one at a time, spaced, without redirects; cookies only in a session."""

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
        """GET an ss.lv page without cookies and return its HTML text, or raise SslvError.

        Retryable failures are retried after each wait in RETRY_WAITS_SECONDS.
        """
        return await self.__send_with_retries(
            method="GET", url=url, attempt=lambda: self.__fetch_once(url=url)
        )

    @asynccontextmanager
    async def session(self) -> AsyncIterator[SslvSession]:
        """Cookie session for one filtered scan's listing; its cookies end with the block."""
        session = SslvSession(
            send=self.__send, send_with_retries=self.__send_with_retries
        )
        try:
            yield session
        finally:
            session.close()

    async def __fetch_once(self, *, url: str) -> str:
        response = await self.__send(url=url, form=None, cookie_header=None)
        return html_or_raise(url=url, response=response)

    async def __send_with_retries(
        self, *, method: str, url: str, attempt: Callable[[], Awaitable[str]]
    ) -> str:
        require_sslv_url(url=url)
        for attempt_number, retry_wait_seconds in enumerate(
            RETRY_WAITS_SECONDS, start=1
        ):
            try:
                return await attempt()
            except SslvError as exc:
                if not exc.retryable:
                    raise
                logger.warning(
                    "%s %s failed on attempt %d (%s), retrying in %.0f s",
                    method,
                    url,
                    attempt_number,
                    exc,
                    retry_wait_seconds,
                )
            # Outside the lock, so other requests are not blocked by this wait.
            await self.__sleep(retry_wait_seconds)
        return await attempt()

    async def __send(
        self, *, url: str, form: dict[str, str] | None, cookie_header: str | None
    ) -> httpx.Response:
        """GET, or POST `form`, through the gate; the shared client's jar is left empty."""
        method = "GET" if form is None else "POST"
        headers = {} if cookie_header is None else {"cookie": cookie_header}
        async with self.__lock:
            await self.__wait_for_turn()
            try:
                response = await self.__client.request(
                    method, url, data=form, headers=headers, follow_redirects=False
                )
            except httpx.TransportError as exc:
                raise SslvError("transport error", url=url, retryable=True) from exc
            except httpx.RequestError as exc:
                raise SslvError("request failed", url=url, retryable=False) from exc
            finally:
                self.__last_request_ended_at = self.__clock()
                self.__client.cookies.clear()
        logger.debug("%s %s -> %d", method, url, response.status_code)
        return response

    async def __wait_for_turn(self) -> None:
        if self.__last_request_ended_at is None:
            return
        elapsed = self.__clock() - self.__last_request_ended_at
        remaining = self.__min_delay_seconds - elapsed
        if remaining > 0:
            await self.__sleep(remaining)


class SslvSession:
    """One scan's cookies over the client's gate and retries, sent as a Cookie header only."""

    def __init__(
        self, *, send: SendRequest, send_with_retries: SendWithRetries
    ) -> None:
        self.__send = send
        self.__send_with_retries = send_with_retries
        self.__cookies: dict[str, str] = {}
        self.__closed = False

    async def fetch(self, *, url: str) -> str:
        """GET an ss.lv page with the session's cookies and return its HTML text."""
        self.__require_open(url=url)
        return await self.__send_with_retries(
            method="GET", url=url, attempt=lambda: self.__fetch_once(url=url)
        )

    async def redirect_location(
        self, *, url: str, form: dict[str, str] | None = None
    ) -> str:
        """GET, or POST `form`; return the Location header. SslvError when the answer is no redirect."""
        self.__require_open(url=url)
        return await self.__send_with_retries(
            method="GET" if form is None else "POST",
            url=url,
            attempt=lambda: self.__redirect_location_once(url=url, form=form),
        )

    def close(self) -> None:
        self.__cookies.clear()
        self.__closed = True

    async def __fetch_once(self, *, url: str) -> str:
        response = await self.__send_with_cookies(url=url, form=None)
        return html_or_raise(url=url, response=response)

    async def __redirect_location_once(
        self, *, url: str, form: dict[str, str] | None
    ) -> str:
        response = await self.__send_with_cookies(url=url, form=form)
        return location_or_raise(url=url, response=response)

    async def __send_with_cookies(
        self, *, url: str, form: dict[str, str] | None
    ) -> httpx.Response:
        cookie_header = "; ".join(
            f"{name}={value}" for name, value in self.__cookies.items()
        )
        response = await self.__send(
            url=url, form=form, cookie_header=cookie_header or None
        )
        self.__cookies.update(read_set_cookies(response=response))
        return response

    def __require_open(self, *, url: str) -> None:
        if self.__closed:
            raise SslvError("session is closed", url=url, retryable=False)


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


def read_set_cookies(*, response: httpx.Response) -> dict[str, str]:
    """Name and value of each Set-Cookie header; attributes are dropped."""
    cookies: dict[str, str] = {}
    for set_cookie in response.headers.get_list("set-cookie"):
        name, separator, value = set_cookie.split(";", 1)[0].partition("=")
        if separator and name.strip():
            cookies[name.strip()] = value.strip()
    return cookies


def is_retryable_status(status_code: int) -> bool:
    return (
        status_code == httpx.codes.TOO_MANY_REQUESTS
        or status_code >= httpx.codes.INTERNAL_SERVER_ERROR
    )


def location_or_raise(*, url: str, response: httpx.Response) -> str:
    """Location header of a redirect, as sent: ss.lv sends a path, not a full URL."""
    if response.has_redirect_location:
        return response.headers["location"]
    status_code = response.status_code
    raise SslvError(
        f"expected a redirect with a Location, got HTTP {status_code}",
        url=url,
        status_code=status_code,
        retryable=is_retryable_status(status_code),
    )


def html_or_raise(*, url: str, response: httpx.Response) -> str:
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
            retryable=is_retryable_status(status_code),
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
