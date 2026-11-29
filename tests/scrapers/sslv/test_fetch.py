import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from src.scrapers import ScraperError
from src.scrapers.sslv import SslvClient, SslvError

LIST_URL = "https://www.ss.lv/lv/real-estate/flats/riga/sell/"
MIN_DELAY_SECONDS = 2.0
REQUEST_DURATION_SECONDS = 0.5
HTML_BODY = "<html><body>listing</body></html>"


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


class TestFetch:
    async def test_returns_html_text(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv
    ) -> None:
        fake_sslv.queue(html_response())

        assert await sslv_client.fetch(url=LIST_URL) == HTML_BODY
        assert [str(request.url) for request in fake_sslv.requests] == [LIST_URL]
        assert fake_sslv.requests[0].method == "GET"

    @pytest.mark.parametrize(
        "url",
        [
            "http://www.ss.lv/lv/",
            "https://ss.lv/lv/",
            "https://www.ss.lv.example.com/lv/",
            "https://www.ss.lv:8443/lv/",
            "https://example.com/lv/",
            "https://www.ss.lv",
        ],
    )
    async def test_rejects_non_sslv_url_before_any_request(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv, url: str
    ) -> None:
        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=url)

        assert exc_info.value.retryable is False
        assert fake_sslv.requests == []

    async def test_rejects_soft_200_with_wrong_content_type(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv
    ) -> None:
        fake_sslv.queue(httpx.Response(200, json={"error": "not found"}))

        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=LIST_URL)

        assert exc_info.value.status_code == 200
        assert exc_info.value.retryable is False

    @pytest.mark.parametrize(
        ("status_code", "retryable"),
        [(404, False), (403, False), (429, True), (500, True), (503, True)],
    )
    async def test_non_200_raises_with_retryable_classification(
        self,
        sslv_client: SslvClient,
        fake_sslv: FakeSsLv,
        status_code: int,
        retryable: bool,
    ) -> None:
        fake_sslv.queue(httpx.Response(status_code, html="<html>error</html>"))

        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=LIST_URL)

        assert exc_info.value.status_code == status_code
        assert exc_info.value.retryable is retryable
        assert exc_info.value.url == LIST_URL

    async def test_transport_error_is_retryable(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv
    ) -> None:
        fake_sslv.queue(httpx.ConnectError("connection refused"))

        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=LIST_URL)

        assert str(exc_info.value) == "transport error"
        assert exc_info.value.retryable is True
        assert exc_info.value.status_code is None
        assert isinstance(exc_info.value.__cause__, httpx.ConnectError)

    async def test_other_request_error_is_not_retryable(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv
    ) -> None:
        fake_sslv.queue(httpx.DecodingError("bad gzip"))

        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=LIST_URL)

        assert str(exc_info.value) == "request failed"
        assert exc_info.value.retryable is False
        assert isinstance(exc_info.value.__cause__, httpx.DecodingError)

    async def test_rejects_redirect_without_following_it(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv
    ) -> None:
        fake_sslv.queue(
            httpx.Response(302, headers={"Location": LIST_URL}),
            html_response(),
        )

        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=LIST_URL + "page9.html")

        assert exc_info.value.status_code == 302
        assert exc_info.value.retryable is False
        assert len(fake_sslv.requests) == 1

    async def test_first_request_is_not_delayed(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv, fake_clock: FakeClock
    ) -> None:
        fake_sslv.queue(html_response())

        await sslv_client.fetch(url=LIST_URL)

        assert fake_clock.sleeps == []

    async def test_back_to_back_requests_wait_the_full_delay(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv, fake_clock: FakeClock
    ) -> None:
        fake_sslv.queue(html_response(), html_response())

        await sslv_client.fetch(url=LIST_URL)
        await sslv_client.fetch(url=LIST_URL)

        assert fake_clock.sleeps == pytest.approx([MIN_DELAY_SECONDS])

    async def test_time_since_previous_request_counts_towards_the_delay(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv, fake_clock: FakeClock
    ) -> None:
        fake_sslv.queue(html_response(), html_response(), html_response())

        await sslv_client.fetch(url=LIST_URL)
        fake_clock.now += 1.5
        await sslv_client.fetch(url=LIST_URL)
        fake_clock.now += 10.0
        await sslv_client.fetch(url=LIST_URL)

        assert fake_clock.sleeps == pytest.approx([MIN_DELAY_SECONDS - 1.5])

    async def test_concurrent_calls_are_serialised_and_spaced(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv, fake_clock: FakeClock
    ) -> None:
        fake_sslv.queue(html_response(), html_response())

        await asyncio.gather(
            sslv_client.fetch(url=LIST_URL), sslv_client.fetch(url=LIST_URL)
        )

        assert fake_clock.sleeps == pytest.approx([MIN_DELAY_SECONDS])

    async def test_cookies_are_not_sent_on_later_requests(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv
    ) -> None:
        fake_sslv.queue(
            html_response(headers={"Set-Cookie": "PHPSESSID=abc123; Path=/"}),
            html_response(),
        )

        await sslv_client.fetch(url=LIST_URL)
        await sslv_client.fetch(url=LIST_URL)

        assert "cookie" not in fake_sslv.requests[1].headers


def test_sslv_error_is_a_scraper_error() -> None:
    assert issubclass(SslvError, ScraperError)
