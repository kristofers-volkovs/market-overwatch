from urllib.parse import parse_qs

import httpx
import pytest

from src.scrapers.sslv import SslvClient, SslvError
from tests.scrapers.sslv.conftest import (
    HTML_BODY,
    MIN_DELAY_SECONDS,
    FakeClock,
    ScriptedSslvReplies,
    html_response,
    redirect_response,
)

LIST_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
FILTER_URL = f"{LIST_URL}filter/"
FILTER_LOCATION = "/lv/electronics/computers/completing-pc/video/sell/filter/"


class TestSessionCookies:
    async def test_cookies_set_in_the_session_are_sent_on_its_next_request(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(
            redirect_response(
                location=FILTER_LOCATION, set_cookie="PHPSESSID=abc; path=/; HttpOnly"
            ),
            redirect_response(location=FILTER_LOCATION, set_cookie="sid=xyz; path=/"),
            html_response(),
        )

        async with sslv_client.session() as session:
            await session.redirect_location(url=FILTER_URL)
            location = await session.redirect_location(
                url=FILTER_URL, form={"topt[8][max]": "300"}
            )
            html = await session.fetch(url=FILTER_URL)

        assert location == FILTER_LOCATION
        assert html == HTML_BODY
        first, second, third = scripted_sslv.requests
        assert first.method == "GET"
        assert "cookie" not in first.headers
        assert second.method == "POST"
        assert second.headers["cookie"] == "PHPSESSID=abc"
        assert parse_qs(second.content.decode()) == {"topt[8][max]": ["300"]}
        assert third.method == "GET"
        assert third.headers["cookie"] == "PHPSESSID=abc; sid=xyz"

    async def test_plain_fetch_between_session_requests_carries_no_cookie(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(
            redirect_response(
                location=FILTER_LOCATION, set_cookie="PHPSESSID=abc; path=/"
            ),
            html_response(),
            html_response(),
        )

        async with sslv_client.session() as session:
            await session.redirect_location(url=FILTER_URL)
            assert await sslv_client.fetch(url=LIST_URL) == HTML_BODY
            await session.fetch(url=FILTER_URL)

        plain_request = scripted_sslv.requests[1]
        assert "cookie" not in plain_request.headers
        assert scripted_sslv.requests[2].headers["cookie"] == "PHPSESSID=abc"

    async def test_two_sessions_do_not_share_cookies(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(
            redirect_response(
                location=FILTER_LOCATION, set_cookie="PHPSESSID=first; path=/"
            ),
            redirect_response(
                location=FILTER_LOCATION, set_cookie="PHPSESSID=second; path=/"
            ),
            html_response(),
            html_response(),
        )

        async with (
            sslv_client.session() as first_session,
            sslv_client.session() as second_session,
        ):
            await first_session.redirect_location(url=FILTER_URL)
            await second_session.redirect_location(url=FILTER_URL)
            await first_session.fetch(url=FILTER_URL)
            await second_session.fetch(url=FILTER_URL)

        assert "cookie" not in scripted_sslv.requests[1].headers
        assert scripted_sslv.requests[2].headers["cookie"] == "PHPSESSID=first"
        assert scripted_sslv.requests[3].headers["cookie"] == "PHPSESSID=second"

    async def test_closed_session_refuses_requests_and_has_dropped_its_cookies(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(
            redirect_response(
                location=FILTER_LOCATION, set_cookie="PHPSESSID=abc; path=/"
            ),
            html_response(),
        )

        async with sslv_client.session() as session:
            await session.redirect_location(url=FILTER_URL)

        with pytest.raises(SslvError, match="session is closed") as exc_info:
            await session.fetch(url=FILTER_URL)
        assert exc_info.value.retryable is False
        with pytest.raises(SslvError, match="session is closed"):
            await session.redirect_location(url=FILTER_URL)
        assert len(scripted_sslv.requests) == 1

        await sslv_client.fetch(url=LIST_URL)

        assert "cookie" not in scripted_sslv.requests[1].headers


class TestSessionResponses:
    async def test_redirect_location_raises_on_200(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(html_response())

        async with sslv_client.session() as session:
            with pytest.raises(SslvError) as exc_info:
                await session.redirect_location(url=FILTER_URL)

        assert exc_info.value.status_code == 200
        assert exc_info.value.retryable is False
        assert exc_info.value.url == FILTER_URL

    async def test_redirect_location_raises_on_redirect_without_location(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(httpx.Response(302))

        async with sslv_client.session() as session:
            with pytest.raises(SslvError) as exc_info:
                await session.redirect_location(url=FILTER_URL)

        assert exc_info.value.status_code == 302
        assert exc_info.value.retryable is False
        assert exc_info.value.url == FILTER_URL

    async def test_fetch_in_session_raises_on_redirect(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(redirect_response(location=FILTER_LOCATION))

        async with sslv_client.session() as session:
            with pytest.raises(SslvError) as exc_info:
                await session.fetch(url=FILTER_URL)

        assert exc_info.value.redirected is True
        assert exc_info.value.retryable is False
        assert len(scripted_sslv.requests) == 1

    async def test_session_requests_keep_the_spacing(
        self,
        sslv_client: SslvClient,
        scripted_sslv: ScriptedSslvReplies,
        fake_clock: FakeClock,
    ) -> None:
        scripted_sslv.queue(
            redirect_response(location=FILTER_LOCATION),
            html_response(),
            html_response(),
        )

        async with sslv_client.session() as session:
            await session.redirect_location(url=FILTER_URL)
            await sslv_client.fetch(url=LIST_URL)
            await session.fetch(url=FILTER_URL)

        assert fake_clock.sleeps == pytest.approx(
            [MIN_DELAY_SECONDS, MIN_DELAY_SECONDS]
        )

    async def test_session_retries_a_retryable_failure(
        self,
        sslv_client: SslvClient,
        scripted_sslv: ScriptedSslvReplies,
        fake_clock: FakeClock,
    ) -> None:
        scripted_sslv.queue(
            httpx.Response(503), redirect_response(location=FILTER_LOCATION)
        )

        async with sslv_client.session() as session:
            location = await session.redirect_location(
                url=FILTER_URL, form={"topt[8][max]": "300"}
            )

        assert location == FILTER_LOCATION
        assert len(scripted_sslv.requests) == 2
        assert [request.method for request in scripted_sslv.requests] == [
            "POST",
            "POST",
        ]
        assert fake_clock.sleeps == [5.0]

    async def test_retry_sends_the_cookies_the_failed_attempt_set(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        scripted_sslv.queue(
            httpx.Response(503, headers={"Set-Cookie": "PHPSESSID=abc; path=/"}),
            redirect_response(location=FILTER_LOCATION),
        )

        async with sslv_client.session() as session:
            await session.redirect_location(url=FILTER_URL)

        assert scripted_sslv.requests[1].headers["cookie"] == "PHPSESSID=abc"

    async def test_session_refuses_a_non_sslv_url_before_any_request(
        self, sslv_client: SslvClient, scripted_sslv: ScriptedSslvReplies
    ) -> None:
        url = "https://example.com/lv/filter/"
        async with sslv_client.session() as session:
            with pytest.raises(SslvError) as fetch_error:
                await session.fetch(url=url)
            with pytest.raises(SslvError) as redirect_error:
                await session.redirect_location(url=url, form={"topt[8][max]": "300"})

        assert fetch_error.value.retryable is False
        assert redirect_error.value.retryable is False
        assert scripted_sslv.requests == []
