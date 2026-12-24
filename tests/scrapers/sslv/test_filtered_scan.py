from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from pytest_mock import MockerFixture

from src.products import FilterValue
from src.scrapers.protocols import ListingPage, ScanTarget
from src.scrapers.sslv import SslvClient, SslvError, SslvScraper
from src.scrapers.sslv.protocols import SslvClientProtocol, SslvSessionProtocol
from tests.scrapers.sslv.conftest import (
    FakeClock,
    read_fixture,
    redirect_response,
    request_cookies,
    sslv_client_over,
)

VIDEO = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
VIDEO_PATH = urlsplit(VIDEO).path
FILTER_PATH = f"{VIDEO_PATH}filter/"
PAGE_TWO_PATH = f"{FILTER_PATH}page2.html"
SESSION_ID = "abc"
FILTER_SID = "xyz"
SCRAPED_AT = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
PRICE_AT_MOST_300 = FilterValue(
    key="topt[8]", label="Cena", maximum="300", display="Cena: līdz 300"
)
USED_CONDITION = FilterValue(
    key="opt[352]", label="Stāv.", value="6752", display="Stāv.: lietota"
)
PRICE_AT_MOST_1 = FilterValue(
    key="topt[8]", label="Cena", maximum="1", display="Cena: līdz 1"
)
VIDEO_LIST_HTML = read_fixture("video_list.html")
VIDEO_DETAIL_HTML = read_fixture("video_detail.html")
FILTERED_HTML = read_fixture("video_list_filtered.html")
FILTERED_EMPTY_HTML = read_fixture("video_list_filtered_empty.html")
# The saved filtered page is one page; this link gives it two.
PAGE_TWO_LINK = f'<a class="navi" rel="prev" href="{PAGE_TWO_PATH}">2</a>'


def with_second_page(*, html: str) -> str:
    return html.replace("</form>", f"{PAGE_TWO_LINK}</form>", 1)


class FakeFilterSite:
    """ss.lv filter steps as sslv_site.md "Category Filters" describes; records every request."""

    def __init__(
        self,
        *,
        filtered_html: str,
        store_posts: bool = True,
        page_two_html: str | None = None,
        post_location: str = FILTER_PATH,
    ) -> None:
        self.__filtered_html = filtered_html
        self.__store_posts = store_posts
        self.__page_two_html = page_two_html
        self.__post_location = post_location
        self.__stored_form: dict[str, str] | None = None
        self.requests: list[httpx.Request] = []
        self.posted_forms: list[dict[str, str]] = []

    def respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        has_session = request_cookies(request=request).get("PHPSESSID") == SESSION_ID
        if path == VIDEO_PATH:
            return httpx.Response(200, html=VIDEO_LIST_HTML)
        if path.startswith("/msg/"):
            return httpx.Response(200, html=VIDEO_DETAIL_HTML)
        if path == FILTER_PATH and request.method == "POST":
            return self.__store(request=request, has_session=has_session)
        if path == FILTER_PATH and not has_session:
            return redirect_response(
                location=VIDEO_PATH,
                set_cookie=f"PHPSESSID={SESSION_ID}; path=/; HttpOnly",
            )
        if self.__stored_form is not None:
            if path == FILTER_PATH:
                return httpx.Response(200, html=self.__filtered_html)
            if path == PAGE_TWO_PATH and self.__page_two_html is not None:
                return httpx.Response(200, html=self.__page_two_html)
        if path in (FILTER_PATH, PAGE_TWO_PATH):
            return redirect_response(location=VIDEO_PATH)
        return httpx.Response(404)

    def __store(self, *, request: httpx.Request, has_session: bool) -> httpx.Response:
        form = dict(parse_qsl(request.content.decode(), keep_blank_values=True))
        self.posted_forms.append(form)
        if has_session and self.__store_posts:
            self.__stored_form = form
        return redirect_response(
            location=self.__post_location, set_cookie=f"sid={FILTER_SID}; path=/"
        )


@asynccontextmanager
async def scraper_on(*, site: FakeFilterSite) -> AsyncIterator[SslvScraper]:
    """The real SslvScraper on the real SslvClient over the fake site; nothing sleeps."""
    async with sslv_client_over(respond=site.respond, clock=FakeClock()) as client:
        yield SslvScraper(client=client)


class SessionRecordingClient:
    """SslvClientProtocol over the real client; keeps every session it hands out."""

    def __init__(self, *, client: SslvClient) -> None:
        self.__client = client
        self.sessions: list[SslvSessionProtocol] = []

    async def fetch(self, *, url: str) -> str:
        return await self.__client.fetch(url=url)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[SslvSessionProtocol]:
        async with self.__client.session() as session:
            self.sessions.append(session)
            yield session


@asynccontextmanager
async def session_recording_scraper_on(
    *, site: FakeFilterSite
) -> AsyncIterator[tuple[SslvScraper, SessionRecordingClient]]:
    """scraper_on, with the client's sessions kept for the test to try after the listing."""
    async with sslv_client_over(respond=site.respond, clock=FakeClock()) as client:
        recording_client = SessionRecordingClient(client=client)
        yield SslvScraper(client=recording_client), recording_client


async def assert_every_session_closed(*, client: SessionRecordingClient) -> None:
    assert client.sessions
    for session in client.sessions:
        with pytest.raises(SslvError, match="session is closed"):
            await session.fetch(url=VIDEO + "filter/")


def video_target(*, scraper: SslvScraper, filters: list[FilterValue]) -> ScanTarget:
    target = scraper.resolve_target(url=VIDEO, search=None)
    return scraper.with_filters(target=target, filters=filters)


async def collect_pages(
    *, scraper: SslvScraper, filters: list[FilterValue], max_pages: int = 20
) -> list[ListingPage]:
    target = video_target(scraper=scraper, filters=filters)
    return [
        page async for page in scraper.list_pages(target=target, max_pages=max_pages)
    ]


def requested(*, site: FakeFilterSite) -> list[tuple[str, str]]:
    return [(request.method, str(request.url)) for request in site.requests]


@pytest.fixture
def offline_scraper(mocker: MockerFixture) -> SslvScraper:
    """A scraper whose client is never called."""
    client: AsyncMock = mocker.AsyncMock(spec=SslvClientProtocol)
    return SslvScraper(client=client)


class TestFilteredListing:
    async def test_happy_path_requests_and_rows(self) -> None:
        site = FakeFilterSite(filtered_html=FILTERED_HTML)

        async with scraper_on(site=site) as scraper:
            pages = await collect_pages(
                scraper=scraper, filters=[PRICE_AT_MOST_300, USED_CONDITION]
            )

        assert requested(site=site) == [
            ("GET", VIDEO),
            ("GET", VIDEO + "filter/"),
            ("POST", VIDEO + "filter/"),
            ("GET", VIDEO + "filter/"),
        ]
        assert "cookie" not in site.requests[0].headers
        assert len(pages) == 1
        assert len(pages[0].rows) == 33
        assert all(row.price is not None and row.price <= 300 for row in pages[0].rows)
        assert site.posted_forms[-1]["topt[8][max]"] == "300"
        assert site.posted_forms[-1]["opt[352]"] == "6752"
        assert len(site.posted_forms[-1]) == 8

    async def test_post_that_stores_nothing_fails_the_scan(self) -> None:
        site = FakeFilterSite(filtered_html=FILTERED_HTML, store_posts=False)
        pages: list[ListingPage] = []

        async with scraper_on(site=site) as scraper:
            target = video_target(scraper=scraper, filters=[PRICE_AT_MOST_300])
            with pytest.raises(SslvError, match="filter was not stored") as exc_info:
                async for page in scraper.list_pages(target=target, max_pages=20):
                    pages.append(page)

        assert pages == []
        cause = exc_info.value.__cause__
        assert isinstance(cause, SslvError)
        assert cause.redirected is True

    async def test_location_outside_the_filter_path_fails_the_scan(self) -> None:
        site = FakeFilterSite(
            filtered_html=FILTERED_HTML,
            post_location=VIDEO_PATH,
        )

        async with scraper_on(site=site) as scraper:
            with pytest.raises(SslvError, match="filter was not stored"):
                await collect_pages(scraper=scraper, filters=[PRICE_AT_MOST_300])

        assert [method for method, _ in requested(site=site)] == ["GET", "GET", "POST"]

    async def test_echo_mismatch_fails_the_scan(self) -> None:
        site = FakeFilterSite(filtered_html=VIDEO_LIST_HTML)
        pages: list[ListingPage] = []

        async with scraper_on(site=site) as scraper:
            target = video_target(scraper=scraper, filters=[PRICE_AT_MOST_300])
            with pytest.raises(
                SslvError, match=r"filter did not apply.*topt\[8\]\[max\]"
            ):
                async for page in scraper.list_pages(target=target, max_pages=20):
                    pages.append(page)

        assert pages == []

    async def test_echo_is_checked_on_later_pages(self) -> None:
        site = FakeFilterSite(
            filtered_html=with_second_page(html=FILTERED_HTML),
            page_two_html=VIDEO_LIST_HTML,
        )
        pages: list[ListingPage] = []

        async with scraper_on(site=site) as scraper:
            target = video_target(
                scraper=scraper, filters=[PRICE_AT_MOST_300, USED_CONDITION]
            )
            with pytest.raises(SslvError, match="filter did not apply"):
                async for page in scraper.list_pages(target=target, max_pages=20):
                    pages.append(page)

        assert [page.page_number for page in pages] == [1]

    async def test_later_pages_use_the_filter_path_and_the_same_session(
        self,
    ) -> None:
        filtered_html = with_second_page(html=FILTERED_HTML)
        site = FakeFilterSite(filtered_html=filtered_html, page_two_html=filtered_html)

        async with scraper_on(site=site) as scraper:
            pages = await collect_pages(
                scraper=scraper, filters=[PRICE_AT_MOST_300, USED_CONDITION]
            )

        assert [(page.page_number, page.total_pages) for page in pages] == [
            (1, 2),
            (2, 2),
        ]
        page_two_request = site.requests[4]
        assert (page_two_request.method, str(page_two_request.url)) == (
            "GET",
            VIDEO + "filter/page2.html",
        )
        assert request_cookies(request=page_two_request) == {
            "PHPSESSID": SESSION_ID,
            "sid": FILTER_SID,
        }

    async def test_redirect_on_a_later_page_fails_the_scan_after_page_one(
        self,
    ) -> None:
        site = FakeFilterSite(filtered_html=with_second_page(html=FILTERED_HTML))
        pages: list[ListingPage] = []

        async with scraper_on(site=site) as scraper:
            target = video_target(
                scraper=scraper, filters=[PRICE_AT_MOST_300, USED_CONDITION]
            )
            with pytest.raises(
                SslvError, match="filter was lost or the list shrank"
            ) as exc_info:
                async for page in scraper.list_pages(target=target, max_pages=20):
                    pages.append(page)

        assert [page.page_number for page in pages] == [1]
        assert requested(site=site)[-1] == ("GET", VIDEO + "filter/page2.html")
        assert exc_info.value.retryable is False
        cause = exc_info.value.__cause__
        assert isinstance(cause, SslvError)
        assert cause.redirected is True

    @pytest.mark.parametrize(
        ("failing_path", "pages_before"), [(FILTER_PATH, []), (PAGE_TWO_PATH, [1])]
    )
    async def test_failure_that_is_no_redirect_propagates_as_it_is(
        self, failing_path: str, pages_before: list[int]
    ) -> None:
        site = FakeFilterSite(filtered_html=with_second_page(html=FILTERED_HTML))
        page_numbers: list[int] = []

        def respond(request: httpx.Request) -> httpx.Response:
            filter_posted = bool(site.posted_forms)
            if filter_posted and request.url.path == failing_path:
                return httpx.Response(404)
            return site.respond(request)

        async with sslv_client_over(respond=respond, clock=FakeClock()) as client:
            scraper = SslvScraper(client=client)
            target = video_target(
                scraper=scraper, filters=[PRICE_AT_MOST_300, USED_CONDITION]
            )
            with pytest.raises(SslvError, match="HTTP 404"):
                async for page in scraper.list_pages(target=target, max_pages=20):
                    page_numbers.append(page.page_number)

        assert page_numbers == pages_before

    async def test_list_stops_at_max_pages(self) -> None:
        site = FakeFilterSite(filtered_html=with_second_page(html=FILTERED_HTML))

        async with scraper_on(site=site) as scraper:
            pages = await collect_pages(
                scraper=scraper,
                filters=[PRICE_AT_MOST_300, USED_CONDITION],
                max_pages=1,
            )

        assert [(page.page_number, page.total_pages) for page in pages] == [(1, 2)]
        assert requested(site=site)[-1] == ("GET", VIDEO + "filter/")

    async def test_filter_matching_nothing_is_an_empty_list(self) -> None:
        site = FakeFilterSite(filtered_html=FILTERED_EMPTY_HTML)

        async with scraper_on(site=site) as scraper:
            pages = await collect_pages(scraper=scraper, filters=[PRICE_AT_MOST_1])

        assert [(page.page_number, page.rows) for page in pages] == [(1, ())]

    async def test_closing_the_generator_early_requests_no_later_page(self) -> None:
        filtered_html = with_second_page(html=FILTERED_HTML)
        site = FakeFilterSite(filtered_html=filtered_html, page_two_html=filtered_html)

        async with scraper_on(site=site) as scraper:
            target = video_target(
                scraper=scraper, filters=[PRICE_AT_MOST_300, USED_CONDITION]
            )
            pages = scraper.list_pages(target=target, max_pages=20)
            first_page = await anext(pages)
            await pages.aclose()
            await scraper.fetch_product(row=first_page.rows[0], scraped_at=SCRAPED_AT)

        assert len(site.requests) == 5
        assert site.requests[-1].url.path.startswith("/msg/")
        assert "cookie" not in site.requests[-1].headers

    async def test_listing_to_the_end_closes_its_session(self) -> None:
        site = FakeFilterSite(filtered_html=FILTERED_HTML)

        async with session_recording_scraper_on(site=site) as (scraper, client):
            await collect_pages(
                scraper=scraper, filters=[PRICE_AT_MOST_300, USED_CONDITION]
            )

            await assert_every_session_closed(client=client)

    async def test_closing_the_generator_early_closes_its_session(self) -> None:
        filtered_html = with_second_page(html=FILTERED_HTML)
        site = FakeFilterSite(filtered_html=filtered_html, page_two_html=filtered_html)

        async with session_recording_scraper_on(site=site) as (scraper, client):
            target = video_target(
                scraper=scraper, filters=[PRICE_AT_MOST_300, USED_CONDITION]
            )
            pages = scraper.list_pages(target=target, max_pages=20)
            await anext(pages)
            await pages.aclose()

            await assert_every_session_closed(client=client)

    async def test_unknown_filter_key_fails_before_the_filter_steps(self) -> None:
        site = FakeFilterSite(filtered_html=FILTERED_HTML)
        unknown = FilterValue(key="opt[999]", label="Nav", value="1", display="Nav: 1")

        async with scraper_on(site=site) as scraper:
            with pytest.raises(SslvError, match=r"no filter opt\[999\]"):
                await collect_pages(scraper=scraper, filters=[unknown])

        assert requested(site=site) == [("GET", VIDEO)]

    async def test_target_without_filters_is_listed_without_the_filter_steps(
        self,
    ) -> None:
        site = FakeFilterSite(filtered_html=FILTERED_HTML)

        async with scraper_on(site=site) as scraper:
            pages = await collect_pages(scraper=scraper, filters=[], max_pages=1)

        assert [page.page_number for page in pages] == [1]
        assert requested(site=site) == [("GET", VIDEO)]


class TestWithFilters:
    def test_with_filters_sets_them(self, offline_scraper: SslvScraper) -> None:
        target = offline_scraper.resolve_target(url=VIDEO, search=None)

        filtered = offline_scraper.with_filters(
            target=target, filters=[PRICE_AT_MOST_300, USED_CONDITION]
        )

        assert filtered.filters == (PRICE_AT_MOST_300, USED_CONDITION)
        assert filtered.model_copy(update={"filters": ()}) == target

    def test_with_no_filters_returns_a_search_target_unchanged(
        self, offline_scraper: SslvScraper
    ) -> None:
        target = offline_scraper.resolve_target(url=VIDEO, search="rtx 3060")

        assert offline_scraper.with_filters(target=target, filters=[]) == target

    def test_with_filters_refuses_a_search_target(
        self, offline_scraper: SslvScraper
    ) -> None:
        target = offline_scraper.resolve_target(url=VIDEO, search="rtx 3060")

        with pytest.raises(SslvError, match="a search cannot be filtered"):
            offline_scraper.with_filters(target=target, filters=[PRICE_AT_MOST_300])
