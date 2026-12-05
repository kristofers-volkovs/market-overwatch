from collections.abc import AsyncIterator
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


class FakeSsLv:
    """MockTransport handler: replies in queue order, records requests, advances the clock."""

    def __init__(self, *, clock: FakeClock) -> None:
        self.__clock = clock
        self.__replies: list[httpx.Response | httpx.RequestError] = []
        self.requests: list[httpx.Request] = []

    def queue(self, *replies: httpx.Response | httpx.RequestError) -> None:
        self.__replies.extend(replies)

    def handle(self, request: httpx.Request) -> httpx.Response:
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


@pytest.fixture
def fake_sslv(fake_clock: FakeClock) -> FakeSsLv:
    """Scripted stand-in for ss.lv; queue replies before calling fetch()."""
    return FakeSsLv(clock=fake_clock)


@pytest.fixture
async def sslv_client(
    fake_sslv: FakeSsLv, fake_clock: FakeClock
) -> AsyncIterator[SslvClient]:
    """The real SslvClient over a MockTransport. No request leaves the process."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(fake_sslv.handle), follow_redirects=False
    ) as http_client:
        yield SslvClient(
            client=http_client,
            min_delay_seconds=MIN_DELAY_SECONDS,
            sleep=fake_clock.sleep,
            clock=fake_clock.monotonic,
        )
