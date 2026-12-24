from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest

from src.scrapers.sslv import SslvClient

FIXTURES_DIRECTORY = Path(__file__).parent / "fixtures"
MIN_DELAY_SECONDS = 2.0
REQUEST_DURATION_SECONDS = 0.5
HTML_BODY = "<html><body>listing</body></html>"


def read_fixture(name: str) -> str:
    """Return a saved ss.lv page from fixtures/ as text."""
    return (FIXTURES_DIRECTORY / name).read_text(encoding="utf-8")


def html_response(*, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(200, headers=headers, html=HTML_BODY)


def redirect_response(
    *, location: str, set_cookie: str | None = None
) -> httpx.Response:
    """A 302 to location, setting set_cookie when given."""
    headers = {"Location": location}
    if set_cookie is not None:
        headers["Set-Cookie"] = set_cookie
    return httpx.Response(302, headers=headers)


def request_cookies(*, request: httpx.Request) -> dict[str, str]:
    """Name and value of each cookie in the request's Cookie header."""
    header = request.headers.get("cookie", "")
    pairs = (pair.strip().partition("=") for pair in header.split(";") if pair)
    return {name: value for name, _, value in pairs}


class FakeClock:
    """Monotonic clock whose sleep() records the delay and jumps time forward."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class ScriptedSslvReplies:
    """MockTransport handler: replies in queue order, records requests, advances the clock."""

    def __init__(self, *, clock: FakeClock) -> None:
        self.__clock = clock
        self.__replies: list[httpx.Response | httpx.RequestError] = []
        self.requests: list[httpx.Request] = []

    def queue(self, *replies: httpx.Response | httpx.RequestError) -> None:
        self.__replies.extend(replies)

    def respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.__clock.now += REQUEST_DURATION_SECONDS
        reply = self.__replies.pop(0)
        if isinstance(reply, httpx.RequestError):
            raise reply
        return reply


@pytest.fixture
def fake_clock() -> FakeClock:
    """Replaces time.monotonic and asyncio.sleep inside SslvClient; nothing really sleeps."""
    return FakeClock()


@asynccontextmanager
async def sslv_client_over(
    *,
    respond: Callable[[httpx.Request], httpx.Response]
    | Callable[[httpx.Request], Coroutine[None, None, httpx.Response]],
    clock: FakeClock,
    sleep: Callable[[float], Awaitable[None]] | None = None,
) -> AsyncIterator[SslvClient]:
    """The real SslvClient over a MockTransport answering with respond; sleeps on clock unless sleep is given."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=False
    ) as http_client:
        yield SslvClient(
            http_client=http_client,
            min_delay_seconds=MIN_DELAY_SECONDS,
            sleep=clock.sleep if sleep is None else sleep,
            clock=clock.monotonic,
        )


@pytest.fixture
def scripted_sslv(fake_clock: FakeClock) -> ScriptedSslvReplies:
    """Scripted stand-in for ss.lv; queue replies before calling fetch()."""
    return ScriptedSslvReplies(clock=fake_clock)


@pytest.fixture
async def sslv_client(
    scripted_sslv: ScriptedSslvReplies, fake_clock: FakeClock
) -> AsyncIterator[SslvClient]:
    """The real SslvClient over a MockTransport. No request leaves the process."""
    async with sslv_client_over(
        respond=scripted_sslv.respond, clock=fake_clock
    ) as client:
        yield client
