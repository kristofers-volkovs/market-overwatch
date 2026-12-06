from urllib.parse import parse_qs, urlsplit

import pytest

from src.scrapers.protocols import ScanTarget
from src.scrapers.sslv import SslvError
from src.scrapers.sslv.list_parser import SSLV_SOURCE
from src.scrapers.sslv.urls import (
    category_path_from_detail_url,
    list_page_url,
    resolve_target,
)

VIDEO_PREFIX = "https://www.ss.lv/lv/electronics/computers/completing-pc"
VIDEO_CATEGORY_PATH = "electronics/computers/completing-pc/video"
VIDEO_LIST_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
VIDEO = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/"


class TestResolveTarget:
    @pytest.mark.parametrize(
        "url",
        [
            f"{VIDEO_PREFIX}/video/",
            f"{VIDEO_PREFIX}/video",
            f"{VIDEO_PREFIX}/video/sell/",
            f"{VIDEO_PREFIX}/video/buy/",
            f"{VIDEO_PREFIX}/video/sell/page2.html",
            f"{VIDEO_PREFIX}/video/sell/filter/",
            f"{VIDEO_PREFIX}/video/today-5/sell/",
            f"{VIDEO_PREFIX}/video/today/",
            f"  {VIDEO_PREFIX}/video/sell/  ",
        ],
    )
    def test_accepts_category_list_url(self, url: str) -> None:
        target = resolve_target(url=url, search=None)

        assert target == ScanTarget(
            source=SSLV_SOURCE,
            category_path=VIDEO_CATEGORY_PATH,
            display_url=VIDEO_LIST_URL,
            payload={"list_url": VIDEO_LIST_URL},
        )

    def test_replaces_action_with_sell(self) -> None:
        target = resolve_target(
            url="https://www.ss.lv/lv/real-estate/flats/riga/centre/hand_over/",
            search=None,
        )

        assert target.category_path == "real-estate/flats/riga/centre"
        assert (
            target.display_url
            == "https://www.ss.lv/lv/real-estate/flats/riga/centre/sell/"
        )

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.ss.lv/msg/lv/electronics/computers/completing-pc/video/abcde.html",
            "https://www.ss.lv/lv/search-result/?q=rtx",
            "https://www.ss.lv/lv/electronics/search-result/sell/?q=rtx",
            "https://www.ss.lv/lv/electronics/computers/riga_f/",
            "https://www.ss.lv/lv/real-estate/flats/riga/centre/photo/",
            "https://www.ss.lv/lv/real-estate/flats/riga/centre/fDgSeF4S.html",
            "https://www.ss.lv/lv/real-estate/flats/rss/",
            "https://www.ss.lv/lv/",
            "https://www.ss.lv/ru/real-estate/flats/",
            "https://www.ss.lv/en/real-estate/flats/",
            "http://www.ss.lv/lv/real-estate/flats/",
            "https://ss.lv/lv/real-estate/flats/",
            "https://example.com/lv/real-estate/flats/",
            "not a url",
            "",
        ],
    )
    def test_refuses_non_category_url(self, url: str) -> None:
        with pytest.raises(SslvError) as error_info:
            resolve_target(url=url, search=None)

        assert error_info.value.retryable is False
        assert error_info.value.url == url

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.ss.lv/lv/contacts/",
            "https://www.ss.lv/lv/delete/",
            "https://www.ss.lv/lv/octa/",
            "https://www.ss.lv/lv/a/inbox/",
            "https://www.ss.lv/lv/a/abuse/",
            "https://www.ss.lv/lv/a/reminder/",
            "https://www.ss.lv/lv/a/add-confirm/",
            "https://www.ss.lv/lv/a/add_confirm/",
            "https://www.ss.lv/lv/a/new-step-2/",
            "https://www.ss.lv/lv/a/new_step_3/",
            "https://www.ss.lv/lv/a/eur/",
            "https://www.ss.lv/lv/a/ls/",
            "https://www.ss.lv/lv/a/frame/",
            "https://www.ss.lv/lv/test-frame/",
            "https://www.ss.lv/lv/a/stripper/",
            "https://www.ss.lv/lv/go/",
            "https://www.ss.lv/lv/c/",
        ],
    )
    def test_refuses_robots_disallowed_shape(self, url: str) -> None:
        with pytest.raises(SslvError) as error_info:
            resolve_target(url=url, search=None)

        assert error_info.value.retryable is False
        assert error_info.value.url == url

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.ss.lv/lv/a/b/sell/today/",
            "https://www.ss.lv/lv/a/b/sell/sell/",
            "https://www.ss.lv/lv/a/b/today/today-5/",
            "https://www.ss.lv/lv/a/filter/b/",
            "https://www.ss.lv/lv/a/page2.html/sell/",
        ],
    )
    def test_refuses_list_modifier_inside_category(self, url: str) -> None:
        with pytest.raises(SslvError) as error_info:
            resolve_target(url=url, search=None)

        assert error_info.value.retryable is False
        assert error_info.value.url == url

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.ss.lv/lv/../w_inc/calc/",
            "https://www.ss.lv/lv/../en/real-estate/flats/",
            "https://www.ss.lv/lv/./real-estate/flats/",
            "https://www.ss.lv/lv/%2e%2e/w_inc/calc/",
            "https://www.ss.lv/lv/%2E%2E/w_inc/calc/",
            "https://www.ss.lv/lv/Electronics/",
            "https://www.ss.lv/lv/real-estate/../../w_inc/calc/",
            "https://www.ss.lv/lv/real-estate/./flats/",
            "https://www.ss.lv/lv/real-estate/%2e%2e/flats/",
            "https://www.ss.lv/lv/real-estate/%2E%2E/flats/",
            "https://www.ss.lv/lv/real-estate/Flats/",
            "https://www.ss.lv/lv/real-estate/flats/..",
            "https://www.ss.lv/lv/real-estate/fl%61ts/",
            "https://www.ss.lv/lv/real-estate/fl ats/",
            "https://www.ss.lv/lv/real-estate/flats%20/",
            "https://www.ss.lv/lv/real-estate/-flats/",
            "https://www.ss.lv/lv/real-estate/flats-/",
        ],
    )
    def test_refuses_segment_not_shaped_like_a_category(self, url: str) -> None:
        with pytest.raises(SslvError) as error_info:
            resolve_target(url=url, search=None)

        assert error_info.value.retryable is False
        assert error_info.value.url == url

    def test_url_and_search_words_search_inside_the_category(self) -> None:
        target = resolve_target(url=VIDEO, search="3060")

        assert target.category_path == "electronics/computers/completing-pc/video"
        assert target.search == "3060"
        assert target.display_url == VIDEO + "search-result/sell/?q=3060"
        assert (
            list_page_url(target=target, page_number=2)
            == VIDEO + "search-result/sell/page2.html?q=3060"
        )

    def test_search_only_searches_the_whole_site(self) -> None:
        target = resolve_target(url=None, search="  rtx   3060 ")

        assert target.category_path == ""
        assert target.search == "rtx 3060"
        assert (
            target.display_url == "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
        )

    def test_search_is_encoded_as_one_parameter(self) -> None:
        target = resolve_target(url=None, search="spēļu & co #1 ?+")

        assert parse_qs(urlsplit(target.display_url).query) == {
            "q": ["spēļu & co #1 ?+"]
        }
        assert urlsplit(target.display_url).fragment == ""

    @pytest.mark.parametrize(("url", "search"), [(None, None), ("", "  "), (None, "")])
    def test_refuses_when_neither_is_given(
        self, url: str | None, search: str | None
    ) -> None:
        with pytest.raises(SslvError, match="give a url, search words or both"):
            resolve_target(url=url, search=search)

    def test_search_url_is_still_refused_with_search_words(self) -> None:
        with pytest.raises(SslvError):
            resolve_target(
                url="https://www.ss.lv/lv/search-result/?q=rtx", search="rtx"
            )


class TestListPageUrl:
    def test_first_page_is_list_url(self) -> None:
        target = resolve_target(url=VIDEO_LIST_URL, search=None)

        assert list_page_url(target=target, page_number=1) == VIDEO_LIST_URL

    def test_later_page_appends_page_file(self) -> None:
        target = resolve_target(url=VIDEO_LIST_URL, search=None)

        assert (
            list_page_url(target=target, page_number=3) == f"{VIDEO_LIST_URL}page3.html"
        )

    def test_first_search_page_has_no_page_file(self) -> None:
        target = resolve_target(url=None, search="rtx 3060")

        assert (
            list_page_url(target=target, page_number=1)
            == "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
        )


class TestCategoryPathFromDetailUrl:
    def test_drops_msg_prefix_and_ad_file(self) -> None:
        category_path = category_path_from_detail_url(
            url="https://www.ss.lv/msg/lv/real-estate/flats/riga/centre/abcde.html"
        )

        assert category_path == "real-estate/flats/riga/centre"
