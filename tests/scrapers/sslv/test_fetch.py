import asyncio
import logging

import httpx
import pytest

from src.scrapers import ScraperError
from src.scrapers.sslv import SslvClient, SslvError
from tests.scrapers.sslv.conftest import (
    HTML_BODY,
    MIN_DELAY_SECONDS,
    FakeClock,
    ScriptedSslvReplies,
    html_response,
    sslv_client_over,
)

LIST_URL = "https://www.ss.lv/lv/real-estate/flats/riga/sell/"
PAGE_TWO_URL = f"{LIST_URL}page2.html"
ATTEMPT_COUNT = 4  # one try plus three retries


class TestFetch:
    async def test_returns_html_text(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(html_response())

        assert await sslv_client.fetch(url=LIST_URL) == HTML_BODY
        assert [str(request.url) for request in scripted_sslv.requests] == [LIST_URL]
        assert scripted_sslv.requests[0].method == "GET"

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
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies, url: str
    ) -> None:
        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=url)

        assert exc_info.value.retryable is False
        assert scripted_sslv.requests == []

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
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies, url: str
    ) -> None:
        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=url)

        assert exc_info.value.retryable is False
        assert exc_info.value.url == url
        assert scripted_sslv.requests == []

    async def test_rejects_soft_200_with_wrong_content_type(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(httpx.Response(200, json={"error": "not found"}))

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
        scripted_sslv: ScriptedSslvReplies,
        status_code: int,
        retryable: bool,
    ) -> None:
        # Queued once per attempt, so retryable codes still fail after every retry.
        scripted_sslv.queue(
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
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(
            *(httpx.ConnectError("connection refused") for _ in range(ATTEMPT_COUNT))
        )

        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=LIST_URL)

        assert str(exc_info.value) == "transport error"
        assert exc_info.value.retryable is True
        assert exc_info.value.status_code is None
        assert isinstance(exc_info.value.__cause__, httpx.ConnectError)

    async def test_other_request_error_is_not_retryable(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(httpx.DecodingError("bad gzip"))

        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=LIST_URL)

        assert str(exc_info.value) == "request failed"
        assert exc_info.value.retryable is False
        assert isinstance(exc_info.value.__cause__, httpx.DecodingError)

    async def test_rejects_redirect_without_following_it(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(
            httpx.Response(302, headers={"Location": LIST_URL}),
            html_response(),
        )

        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=LIST_URL + "page9.html")

        assert exc_info.value.status_code == 302
        assert exc_info.value.retryable is False
        assert len(scripted_sslv.requests) == 1

    async def test_back_to_back_requests_wait_the_full_delay(
        self,
        sslv_client: SslvClient,
        scripted_sslv: ScriptedSslvReplies,
        fake_clock: FakeClock,
    ) -> None:
        scripted_sslv.queue(html_response(), html_response())

        await sslv_client.fetch(url=LIST_URL)
        await sslv_client.fetch(url=LIST_URL)

        assert fake_clock.sleeps == pytest.approx([MIN_DELAY_SECONDS])

    async def test_time_since_previous_request_counts_towards_the_delay(
        self,
        sslv_client: SslvClient,
        scripted_sslv: ScriptedSslvReplies,
        fake_clock: FakeClock,
    ) -> None:
        scripted_sslv.queue(html_response(), html_response(), html_response())

        await sslv_client.fetch(url=LIST_URL)
        fake_clock.now += 1.5
        await sslv_client.fetch(url=LIST_URL)
        fake_clock.now += 10.0
        await sslv_client.fetch(url=LIST_URL)

        assert fake_clock.sleeps == pytest.approx([MIN_DELAY_SECONDS - 1.5])

    async def test_request_after_a_failed_one_waits_the_full_delay(
        self,
        sslv_client: SslvClient,
        scripted_sslv: ScriptedSslvReplies,
        fake_clock: FakeClock,
    ) -> None:
        scripted_sslv.queue(httpx.DecodingError("bad gzip"), html_response())

        with pytest.raises(SslvError):
            await sslv_client.fetch(url=LIST_URL)
        await sslv_client.fetch(url=LIST_URL)

        assert fake_clock.sleeps == pytest.approx([MIN_DELAY_SECONDS])

    async def test_cookies_are_not_sent_on_later_requests(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(
            html_response(headers={"Set-Cookie": "PHPSESSID=abc123; Path=/"}),
            html_response(),
        )

        await sslv_client.fetch(url=LIST_URL)
        await sslv_client.fetch(url=LIST_URL)

        assert "cookie" not in scripted_sslv.requests[1].headers

    async def test_concurrent_fetches_reach_ss_lv_one_at_a_time(
        self, fake_clock: FakeClock
    ) -> None:
        transport_log: list[str] = []

        async def respond(request: httpx.Request) -> httpx.Response:
            transport_log.append(f"start {request.url}")
            # Still in flight when the other fetch gets its turn on the event loop.
            await asyncio.sleep(0)
            transport_log.append(f"end {request.url}")
            return html_response()

        async with sslv_client_over(respond=respond, clock=fake_clock) as client:
            await asyncio.gather(
                client.fetch(url=LIST_URL), client.fetch(url=PAGE_TWO_URL)
            )

        assert transport_log == [
            f"start {LIST_URL}",
            f"end {LIST_URL}",
            f"start {PAGE_TWO_URL}",
            f"end {PAGE_TWO_URL}",
        ]


class TestFetchRetries:
    async def test_retries_retryable_failure_then_succeeds(
        self,
        sslv_client: SslvClient,
        scripted_sslv: ScriptedSslvReplies,
        fake_clock: FakeClock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        scripted_sslv.queue(httpx.Response(503), httpx.Response(503), html_response())

        assert await sslv_client.fetch(url=LIST_URL) == HTML_BODY
        assert len(scripted_sslv.requests) == 3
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
        self,
        sslv_client: SslvClient,
        scripted_sslv: ScriptedSslvReplies,
        fake_clock: FakeClock,
    ) -> None:
        scripted_sslv.queue(*(httpx.Response(503) for _ in range(ATTEMPT_COUNT)))

        with pytest.raises(SslvError) as exc_info:
            await sslv_client.fetch(url=LIST_URL)

        assert exc_info.value.status_code == 503
        assert len(scripted_sslv.requests) == ATTEMPT_COUNT
        assert fake_clock.sleeps == [5.0, 15.0, 45.0]

    async def test_retries_transport_error(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(httpx.ConnectError("boom"), html_response())

        assert await sslv_client.fetch(url=LIST_URL) == HTML_BODY
        assert len(scripted_sslv.requests) == 2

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
        scripted_sslv: ScriptedSslvReplies,
        fake_clock: FakeClock,
        reply: httpx.Response,
    ) -> None:
        scripted_sslv.queue(reply)

        with pytest.raises(SslvError):
            await sslv_client.fetch(url=LIST_URL)

        assert len(scripted_sslv.requests) == 1
        assert fake_clock.sleeps == []

    async def test_retry_wait_does_not_hold_the_gate(
        self, scripted_sslv: ScriptedSslvReplies, fake_clock: FakeClock
    ) -> None:
        retry_wait_reached = asyncio.Event()
        release_retry_wait = asyncio.Event()

        async def sleep(seconds: float) -> None:
            if seconds == 5.0:
                retry_wait_reached.set()
                await release_retry_wait.wait()
            await fake_clock.sleep(seconds)

        scripted_sslv.queue(httpx.Response(503), html_response(), html_response())
        async with sslv_client_over(
            respond=scripted_sslv.respond, clock=fake_clock, sleep=sleep
        ) as client:
            fetch_a = asyncio.create_task(client.fetch(url=LIST_URL))
            await asyncio.wait_for(retry_wait_reached.wait(), timeout=1)

            assert (
                await asyncio.wait_for(client.fetch(url=LIST_URL), timeout=1)
                == HTML_BODY
            )

            release_retry_wait.set()
            assert await fetch_a == HTML_BODY
        assert len(scripted_sslv.requests) == 3

    async def test_retry_keeps_its_distance_from_a_request_made_meanwhile(
        self, scripted_sslv: ScriptedSslvReplies, fake_clock: FakeClock
    ) -> None:
        async def sleep(seconds: float) -> None:
            await fake_clock.sleep(seconds)
            if seconds == 5.0:
                await asyncio.wait_for(client.fetch(url=PAGE_TWO_URL), timeout=1)

        scripted_sslv.queue(httpx.Response(503), html_response(), html_response())
        async with sslv_client_over(
            respond=scripted_sslv.respond, clock=fake_clock, sleep=sleep
        ) as client:
            await client.fetch(url=LIST_URL)

        assert [str(request.url) for request in scripted_sslv.requests] == [
            LIST_URL,
            PAGE_TWO_URL,
            LIST_URL,
        ]
        assert fake_clock.sleeps == pytest.approx([5.0, MIN_DELAY_SECONDS])


def test_sslv_error_is_a_scraper_error() -> None:
    assert issubclass(SslvError, ScraperError)
