import asyncio
import logging
from collections.abc import AsyncIterator

import httpx
import pytest

from src.scrapers import ScraperError
from src.scrapers.sslv import SslvClient, SslvError

LIST_URL = "https://www.ss.lv/lv/real-estate/flats/riga/sell/"
MIN_DELAY_SECONDS = 2.0
REQUEST_DURATION_SECONDS = 0.5
HTML_BODY = "<html><body>listing</body></html>"
ATTEMPT_COUNT = 4  # one try plus three retries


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

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.ss.lv/lv/../w_inc/calc/sell/",
            "https://www.ss.lv/lv/./real-estate/flats/sell/",
            "https://www.ss.lv/lv/real-estate/flats/..",
            "https://www.ss.lv/lv/%2e%2e/w_inc/calc/sell/",
            "https://www.ss.lv/msg/lv/electronics/%2E%2E/%2E%2E/en/abcde.html",
        ],
    )
    async def test_rejects_dot_segment_before_any_request(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv, url: str
    ) -> None:
        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=url)

        assert exc_info.value.retryable is False
        assert exc_info.value.url == url
        assert fake_sslv.requests == []

    @pytest.mark.parametrize(
        "url",
        [
            LIST_URL,
            f"{LIST_URL}page2.html",
            "https://www.ss.lv/msg/lv/electronics/computers/completing-pc/video/abcde.html",
        ],
    )
    async def test_fetches_list_and_detail_url_as_given(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv, url: str
    ) -> None:
        fake_sslv.queue(html_response())

        assert await sslv_client.fetch(url=url) == HTML_BODY
        assert [str(request.url) for request in fake_sslv.requests] == [url]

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
        # Queued once per attempt, so retryable codes still fail after every retry.
        fake_sslv.queue(
            *(
                httpx.Response(status_code, html="<html>error</html>")
                for _ in range(ATTEMPT_COUNT)
            )
        )

        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=LIST_URL)

        assert exc_info.value.status_code == status_code
        assert exc_info.value.retryable is retryable
        assert exc_info.value.url == LIST_URL

    async def test_transport_error_is_retryable(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv
    ) -> None:
        fake_sslv.queue(
            *(httpx.ConnectError("connection refused") for _ in range(ATTEMPT_COUNT))
        )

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


class TestFetchRetries:
    async def test_retries_retryable_failure_then_succeeds(
        self,
        sslv_client: SslvClient,
        fake_sslv: FakeSsLv,
        fake_clock: FakeClock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        fake_sslv.queue(httpx.Response(503), httpx.Response(503), html_response())

        assert await sslv_client.fetch(url=LIST_URL) == HTML_BODY
        assert len(fake_sslv.requests) == 3
        assert fake_clock.sleeps == [5.0, 15.0]
        assert [
            record.getMessage()
            for record in caplog.records
            if record.levelno == logging.WARNING
        ] == [
            f"GET {LIST_URL} failed on attempt 1 (HTTP 503), retrying in 5 s",
            f"GET {LIST_URL} failed on attempt 2 (HTTP 503), retrying in 15 s",
        ]

    async def test_gives_up_after_three_retries(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv, fake_clock: FakeClock
    ) -> None:
        fake_sslv.queue(*(httpx.Response(503) for _ in range(ATTEMPT_COUNT)))

        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=LIST_URL)

        assert exc_info.value.status_code == 503
        assert len(fake_sslv.requests) == ATTEMPT_COUNT
        assert fake_clock.sleeps == [5.0, 15.0, 45.0]

    async def test_retries_transport_error(
        self, sslv_client: SslvClient, fake_sslv: FakeSsLv
    ) -> None:
        fake_sslv.queue(httpx.ConnectError("boom"), html_response())

        assert await sslv_client.fetch(url=LIST_URL) == HTML_BODY
        assert len(fake_sslv.requests) == 2

    @pytest.mark.parametrize(
        "reply",
        [
            httpx.Response(404),
            httpx.Response(302, headers={"location": LIST_URL}),
            httpx.Response(
                200, headers={"content-type": "application/json"}, content=b"{}"
            ),
        ],
    )
    async def test_does_not_retry_non_retryable(
        self,
        sslv_client: SslvClient,
        fake_sslv: FakeSsLv,
        fake_clock: FakeClock,
        reply: httpx.Response,
    ) -> None:
        fake_sslv.queue(reply)

        with pytest.raises(SslvError):
            await sslv_client.fetch(url=LIST_URL)

        assert len(fake_sslv.requests) == 1
        assert fake_clock.sleeps == []

    async def test_retry_wait_does_not_hold_the_gate(
        self, fake_sslv: FakeSsLv, fake_clock: FakeClock
    ) -> None:
        retry_wait_reached = asyncio.Event()
        release_retry_wait = asyncio.Event()

        async def sleep(seconds: float) -> None:
            if seconds == 5.0:
                retry_wait_reached.set()
                await release_retry_wait.wait()
            await fake_clock.sleep(seconds)

        fake_sslv.queue(httpx.Response(503), html_response(), html_response())
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake_sslv.handle), follow_redirects=False
        ) as http_client:
            client = SslvClient(
                client=http_client,
                min_delay_seconds=MIN_DELAY_SECONDS,
                sleep=sleep,
                clock=fake_clock.monotonic,
            )
            fetch_a = asyncio.create_task(client.fetch(url=LIST_URL))
            await asyncio.wait_for(retry_wait_reached.wait(), timeout=1)

            assert (
                await asyncio.wait_for(client.fetch(url=LIST_URL), timeout=1)
                == HTML_BODY
            )

            release_retry_wait.set()
            assert await fetch_a == HTML_BODY
        assert len(fake_sslv.requests) == 3


def test_sslv_error_is_a_scraper_error() -> None:
    assert issubclass(SslvError, ScraperError)
