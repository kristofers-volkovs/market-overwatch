"""ss.lv pages as HTML text: cookieless through SslvClient, or with one scan's cookies in an SslvSession."""

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx

from src.scrapers.sslv.exceptions import SslvError
from src.scrapers.sslv.request_sender import SpacedRequestSender

HTML_MEDIA_TYPE = "text/html"


class SslvClient:
    """Fetches ss.lv pages one at a time, spaced, without redirects; cookies only in a session."""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient,
        min_delay_seconds: float,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.__sender = SpacedRequestSender(
            http_client=http_client,
            min_delay_seconds=min_delay_seconds,
            sleep=sleep,
            clock=clock,
        )

    async def fetch(self, *, url: str) -> str:
        """GET an ss.lv page without cookies and return its HTML text, or raise SslvError."""

        async def attempt() -> str:
            response = await self.__sender.send(url=url)
            return html_or_raise(url=url, response=response)

        return await self.__sender.with_retries(method="GET", url=url, attempt=attempt)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[SslvSession]:
        """Cookie session for one filtered scan's listing; its cookies end with the block."""
        session = SslvSession(sender=self.__sender)
        try:
            yield session
        finally:
            session.close()


class SslvSession:
    """One scan's cookies, sent as a Cookie header on its own requests only."""

    def __init__(self, *, sender: SpacedRequestSender) -> None:
        self.__sender = sender
        self.__cookies: dict[str, str] = {}
        self.__closed = False

    async def fetch(self, *, url: str) -> str:
        """GET an ss.lv page with the session's cookies and return its HTML text."""
        self.__require_open(url=url)

        async def attempt() -> str:
            response = await self.__send_with_cookies(url=url, form=None)
            return html_or_raise(url=url, response=response)

        return await self.__sender.with_retries(method="GET", url=url, attempt=attempt)

    async def redirect_location(
        self, *, url: str, form: dict[str, str] | None = None
    ) -> str:
        """GET, or POST `form`; return the Location header. SslvError when the answer is no redirect."""
        self.__require_open(url=url)

        async def attempt() -> str:
            response = await self.__send_with_cookies(url=url, form=form)
            return location_or_raise(url=url, response=response)

        return await self.__sender.with_retries(
            method="GET" if form is None else "POST", url=url, attempt=attempt
        )

    def close(self) -> None:
        self.__cookies.clear()
        self.__closed = True

    async def __send_with_cookies(
        self, *, url: str, form: dict[str, str] | None
    ) -> httpx.Response:
        """One request; the cookies its response sets are kept even when the attempt fails."""
        cookie_header = "; ".join(
            f"{name}={value}" for name, value in self.__cookies.items()
        )
        response = await self.__sender.send(
            url=url, form=form, cookie_header=cookie_header or None
        )
        self.__cookies.update(read_set_cookies(response=response))
        return response

    def __require_open(self, *, url: str) -> None:
        if self.__closed:
            raise SslvError("session is closed", url=url, retryable=False)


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
