import logging
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from pytest_mock import MockerFixture

from src.products import ListingRow
from src.scrapers.protocols import ListingPage, ScanTarget, ScraperProtocol
from src.scrapers.sslv import SslvError, SslvScraper
from src.scrapers.sslv.list_parser import SSLV_SOURCE, parse_total_pages
from src.scrapers.sslv.protocols import SslvClientProtocol
from src.scrapers.sslv.urls import list_page_url, resolve_target
from tests.scrapers.sslv.conftest import read_fixture

VIDEO_LIST_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
FLATS_LIST_URL = "https://www.ss.lv/lv/real-estate/flats/riga/centre/sell/"
VIDEO_DETAIL_URL = (
    "https://www.ss.lv/msg/lv/electronics/computers/completing-pc/video/bjboeb.html"
)
SINGLE_PAGE_HTML = (
    "<html><body><table>"
    '<tr id="head_line"><td>Sludinājumi</td><td>Cena</td></tr>'
    '<tr id="tr_1"><td class="msg2"><div class="d1">'
    '<a class="am" href="/msg/lv/x/one.html">Ad one</a></div></td>'
    '<td class="msga2-o pp6">10 €</td></tr>'
    "</table></body></html>"
)

# The saved search page has no nav links; this one gives it three pages.
SEARCH_LAST_PAGE_LINK = (
    '<a class="navi" rel="prev" href="/lv/search-result/sell/page3.html?q=rtx+3060">'
)


def client_serving(*, mocker: MockerFixture, pages: dict[str, str]) -> AsyncMock:
    async def fetch(*, url: str) -> str:
        return pages[url]

    client: AsyncMock = mocker.AsyncMock(spec=SslvClientProtocol)
    client.fetch.side_effect = fetch
    return client


def fetched_urls(*, client: AsyncMock) -> list[str]:
    return [call.kwargs["url"] for call in client.fetch.await_args_list]


async def collect_pages(
    *, scraper: ScraperProtocol, url: str, max_pages: int
) -> list[ListingPage]:
    target = scraper.resolve_target(url=url, search=None)
    return [
        page async for page in scraper.list_pages(target=target, max_pages=max_pages)
    ]


class TestListPages:
    async def test_list_pages_stops_at_max_pages(self, mocker: MockerFixture) -> None:
        html = read_fixture("video_list.html")
        client = client_serving(mocker=mocker, pages={VIDEO_LIST_URL: html})
        scraper: ScraperProtocol = SslvScraper(client=client)

        pages = await collect_pages(scraper=scraper, url=VIDEO_LIST_URL, max_pages=1)

        assert fetched_urls(client=client) == [VIDEO_LIST_URL]
        assert len(pages) == 1
        assert pages[0].page_number == 1
        assert pages[0].total_pages == parse_total_pages(html=html) == 3
        assert len(pages[0].rows) == 30

    async def test_list_pages_stops_at_fixture_last_page(
        self, mocker: MockerFixture
    ) -> None:
        html = read_fixture("video_list.html")
        page_urls = [
            VIDEO_LIST_URL,
            f"{VIDEO_LIST_URL}page2.html",
            f"{VIDEO_LIST_URL}page3.html",
        ]
        client = client_serving(mocker=mocker, pages=dict.fromkeys(page_urls, html))
        scraper = SslvScraper(client=client)

        pages = await collect_pages(scraper=scraper, url=VIDEO_LIST_URL, max_pages=20)

        assert [page.page_number for page in pages] == [1, 2, 3]
        assert fetched_urls(client=client) == page_urls
        assert f"{VIDEO_LIST_URL}page4.html" not in fetched_urls(client=client)

    async def test_list_pages_stops_at_last_page(self, mocker: MockerFixture) -> None:
        client = client_serving(mocker=mocker, pages={VIDEO_LIST_URL: SINGLE_PAGE_HTML})
        scraper = SslvScraper(client=client)

        pages = await collect_pages(scraper=scraper, url=VIDEO_LIST_URL, max_pages=20)

        assert len(pages) == 1
        assert pages[0].total_pages == 1
        assert client.fetch.await_count == 1

    async def test_list_pages_requests_page_urls_in_order(
        self, mocker: MockerFixture
    ) -> None:
        html = read_fixture("flats_list.html")
        client: AsyncMock = mocker.AsyncMock(spec=SslvClientProtocol)
        client.fetch.return_value = html
        scraper = SslvScraper(client=client)

        pages = await collect_pages(scraper=scraper, url=FLATS_LIST_URL, max_pages=3)

        assert fetched_urls(client=client) == [
            FLATS_LIST_URL,
            f"{FLATS_LIST_URL}page2.html",
            f"{FLATS_LIST_URL}page3.html",
        ]
        assert [page.page_number for page in pages] == [1, 2, 3]
        assert all(page.total_pages == 30 for page in pages)

    async def test_list_page_failure_propagates(self, mocker: MockerFixture) -> None:
        html = read_fixture("video_list.html")
        failing_url = f"{VIDEO_LIST_URL}page2.html"

        async def fetch(*, url: str) -> str:
            if url == failing_url:
                raise SslvError("server error", url=url, retryable=True)
            return html

        client: AsyncMock = mocker.AsyncMock(spec=SslvClientProtocol)
        client.fetch.side_effect = fetch
        scraper = SslvScraper(client=client)
        target = scraper.resolve_target(url=VIDEO_LIST_URL, search=None)
        yielded_pages: list[ListingPage] = []

        with pytest.raises(SslvError) as error_info:
            async for page in scraper.list_pages(target=target, max_pages=20):
                yielded_pages.append(page)

        assert [page.page_number for page in yielded_pages] == [1]
        assert error_info.value.url == failing_url

    async def test_redirect_on_later_page_ends_the_list(
        self, mocker: MockerFixture, caplog: pytest.LogCaptureFixture
    ) -> None:
        # The list shrank after page 1 was read (sslv_site.md "Pagination").
        html = read_fixture("video_list.html")
        redirected_url = f"{VIDEO_LIST_URL}page3.html"

        async def fetch(*, url: str) -> str:
            if url == redirected_url:
                raise SslvError(
                    f"redirected to {VIDEO_LIST_URL}",
                    url=url,
                    status_code=302,
                    retryable=False,
                )
            return html

        client: AsyncMock = mocker.AsyncMock(spec=SslvClientProtocol)
        client.fetch.side_effect = fetch
        scraper = SslvScraper(client=client)
        caplog.set_level(logging.INFO, logger="src.scrapers.sslv.scraper")

        pages = await collect_pages(scraper=scraper, url=VIDEO_LIST_URL, max_pages=20)

        assert [page.page_number for page in pages] == [1, 2]
        assert fetched_urls(client=client) == [
            VIDEO_LIST_URL,
            f"{VIDEO_LIST_URL}page2.html",
            redirected_url,
        ]
        [record] = [
            record
            for record in caplog.records
            if record.name == "src.scrapers.sslv.scraper"
        ]
        assert record.levelno == logging.INFO
        assert redirected_url in record.getMessage()

    async def test_redirect_on_first_page_propagates(
        self, mocker: MockerFixture
    ) -> None:
        async def fetch(*, url: str) -> str:
            raise SslvError(
                "redirected to https://www.ss.lv/",
                url=url,
                status_code=301,
                retryable=False,
            )

        client: AsyncMock = mocker.AsyncMock(spec=SslvClientProtocol)
        client.fetch.side_effect = fetch
        scraper = SslvScraper(client=client)

        with pytest.raises(SslvError) as error_info:
            await collect_pages(scraper=scraper, url=VIDEO_LIST_URL, max_pages=20)

        assert error_info.value.status_code == 301
        assert fetched_urls(client=client) == [VIDEO_LIST_URL]

    @pytest.mark.parametrize("status_code", [None, 304, 404, 503])
    async def test_non_redirect_failure_on_later_page_propagates(
        self, mocker: MockerFixture, status_code: int | None
    ) -> None:
        html = read_fixture("video_list.html")
        failing_url = f"{VIDEO_LIST_URL}page2.html"

        async def fetch(*, url: str) -> str:
            if url == failing_url:
                raise SslvError("failed", url=url, status_code=status_code)
            return html

        client: AsyncMock = mocker.AsyncMock(spec=SslvClientProtocol)
        client.fetch.side_effect = fetch
        scraper = SslvScraper(client=client)

        with pytest.raises(SslvError) as error_info:
            await collect_pages(scraper=scraper, url=VIDEO_LIST_URL, max_pages=20)

        assert error_info.value.url == failing_url


class TestSearchListing:
    @pytest.fixture
    def search_target(self) -> ScanTarget:
        return resolve_target(url=None, search="rtx 3060")

    async def test_empty_first_search_page_is_an_empty_list(
        self, mocker: MockerFixture, search_target: ScanTarget
    ) -> None:
        client: AsyncMock = mocker.AsyncMock(spec=SslvClientProtocol)
        client.fetch.return_value = read_fixture("search_empty.html")
        scraper = SslvScraper(client=client)

        pages = [
            page async for page in scraper.list_pages(target=search_target, max_pages=3)
        ]

        assert [(page.page_number, page.total_pages, page.rows) for page in pages] == [
            (1, 1, ())
        ]
        assert client.fetch.await_count == 1

    async def test_empty_later_search_page_ends_the_list(
        self,
        mocker: MockerFixture,
        caplog: pytest.LogCaptureFixture,
        search_target: ScanTarget,
    ) -> None:
        first_html = read_fixture("search_list.html") + SEARCH_LAST_PAGE_LINK
        second_url = list_page_url(target=search_target, page_number=2)
        client = client_serving(
            mocker=mocker,
            pages={
                list_page_url(target=search_target, page_number=1): first_html,
                second_url: read_fixture("search_empty.html"),
            },
        )
        scraper = SslvScraper(client=client)
        caplog.set_level(logging.INFO, logger="src.scrapers.sslv.scraper")

        pages = [
            page
            async for page in scraper.list_pages(target=search_target, max_pages=20)
        ]

        assert [page.page_number for page in pages] == [1]
        assert client.fetch.await_count == 2
        [record] = [
            record
            for record in caplog.records
            if record.name == "src.scrapers.sslv.scraper"
        ]
        assert record.levelno == logging.INFO
        assert second_url in record.getMessage()

    async def test_search_pages_are_requested_with_the_query(
        self, mocker: MockerFixture, search_target: ScanTarget
    ) -> None:
        html = read_fixture("search_list.html") + SEARCH_LAST_PAGE_LINK
        client: AsyncMock = mocker.AsyncMock(spec=SslvClientProtocol)
        client.fetch.return_value = html
        scraper = SslvScraper(client=client)

        pages = [
            page
            async for page in scraper.list_pages(target=search_target, max_pages=20)
        ]

        assert [page.page_number for page in pages] == [1, 2, 3]
        assert fetched_urls(client=client) == [
            list_page_url(target=search_target, page_number=page_number)
            for page_number in (1, 2, 3)
        ]


class TestDescribeFilters:
    async def test_category_target_reads_the_first_page_form(
        self, mocker: MockerFixture
    ) -> None:
        target = resolve_target(url=VIDEO_LIST_URL, search=None)
        first_url = list_page_url(target=target, page_number=1)
        client = client_serving(
            mocker=mocker, pages={first_url: read_fixture("video_list.html")}
        )
        scraper: ScraperProtocol = SslvScraper(client=client)

        fields = await scraper.describe_filters(target=target)

        assert fetched_urls(client=client) == [first_url]
        assert [field.key for field in fields] == [
            "topt[8]",
            "opt[127]",
            "topt[24]",
            "topt[41]",
            "opt[131]",
            "opt[352]",
        ]

    async def test_search_target_has_no_filters(self, mocker: MockerFixture) -> None:
        client: AsyncMock = mocker.AsyncMock(spec=SslvClientProtocol)
        scraper = SslvScraper(client=client)
        target = resolve_target(url=VIDEO_LIST_URL, search="rtx 3060")

        fields = await scraper.describe_filters(target=target)

        assert fields == []
        client.fetch.assert_not_awaited()


class TestFetchProduct:
    async def test_bad_detail_url_raises_before_fetching(
        self, mocker: MockerFixture
    ) -> None:
        client: AsyncMock = mocker.AsyncMock(spec=SslvClientProtocol)
        scraper = SslvScraper(client=client)
        row = ListingRow(
            source=SSLV_SOURCE,
            source_id="12345",
            url="https://www.ss.lv/lv/electronics/bjboeb.html",
            title="Row with a list URL",
            price=Decimal(1),
            currency="EUR",
            row_fields=(),
        )

        with pytest.raises(SslvError) as error_info:
            await scraper.fetch_product(
                row=row, scraped_at=datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
            )

        assert error_info.value.url == row.url
        client.fetch.assert_not_awaited()

    async def test_fetch_product_merges_row_and_detail(
        self, mocker: MockerFixture
    ) -> None:
        client = client_serving(
            mocker=mocker, pages={VIDEO_DETAIL_URL: read_fixture("video_detail.html")}
        )
        scraper = SslvScraper(client=client)
        row = ListingRow(
            source=SSLV_SOURCE,
            source_id="12345",
            url=VIDEO_DETAIL_URL,
            title="Hand-built row",
            price=Decimal(1),
            currency="EUR",
            row_fields=(),
        )
        scraped_at = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)

        product = await scraper.fetch_product(row=row, scraped_at=scraped_at)

        assert fetched_urls(client=client) == [VIDEO_DETAIL_URL]
        assert product.source == SSLV_SOURCE
        assert product.title == "Hand-built row"
        assert product.description == (
            "Pārdodu video karti, strādā bez problēmām.\n"
            "Spēlēm vairs nelietoju, kastītes nav.\n"
            "Apskate pēc vienošanās."
        )
        assert product.source_id == "12345"
        assert product.url == VIDEO_DETAIL_URL
        assert product.price == Decimal(55)
        assert product.currency == "EUR"
        assert product.category_path == "electronics/computers/completing-pc/video"
        assert product.scraped_at == scraped_at
        assert product.raw_fields
