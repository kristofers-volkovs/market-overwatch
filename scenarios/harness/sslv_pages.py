"""Saved ss.lv pages the scenarios serve, and the ads read from them without the parser."""

import re
from dataclasses import dataclass
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser

from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.fake_sslv import FILTER_SEGMENT, FakeSslvSite

FIXTURES_DIRECTORY = (
    Path(__file__).resolve().parents[2] / "tests/scrapers/sslv/fixtures"
)
SSLV_ORIGIN = "https://www.ss.lv"
LIST_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
DETAIL_URL_PREFIX = "https://www.ss.lv/msg/lv/"
VIDEO_CATEGORY_PATH = "electronics/computers/completing-pc/video"
AD_ROW_ID = re.compile(r"tr_(\d+)")
DATA_CELL_START = '<td class="msga2-o'
# The synthetic description in video_detail.html, its `<br>` breaks as newlines.
DETAIL_DESCRIPTION = (
    "Pārdodu video karti, strādā bez problēmām.\n"
    "Spēlēm vairs nelietoju, kastītes nav.\n"
    "Apskate pēc vienošanās."
)


@dataclass(frozen=True, slots=True, kw_only=True)
class FixtureAd:
    source_id: str
    url: str
    title: str


def read_fixture(name: str) -> str:
    return (FIXTURES_DIRECTORY / name).read_text(encoding="utf-8")


def fixture_list_rows(*, html: str) -> tuple[list[FixtureAd], int]:
    """The ad rows of a saved list page, read without the parser under test,
    and how many other `tr_` rows (banners) the page has."""
    ads: list[FixtureAd] = []
    other_rows = 0
    for row in LexborHTMLParser(html).css("tr[id^=tr_]"):
        id_match = AD_ROW_ID.fullmatch(row.attributes.get("id") or "")
        title_link = row.css_first("a.am")
        if id_match is None or title_link is None:
            other_rows += 1
            continue
        ads.append(
            FixtureAd(
                source_id=id_match.group(1),
                url=SSLV_ORIGIN + (title_link.attributes.get("href") or ""),
                # Same text the list parser yields: whitespace runs collapsed to one space.
                title=" ".join(title_link.text(separator=" ", strip=True).split()),
            )
        )
    return ads, other_rows


def with_row_price(*, html: str, source_id: str, price_text: str) -> str:
    """The saved list page with ad row `tr_<source_id>`'s price cell (its last data
    cell, `Cena` on a video card list) holding `price_text` instead."""
    row_start = html.find(f'<tr id="tr_{source_id}"')
    if row_start == -1:
        raise ScenarioHarnessError(f"no ad row tr_{source_id} in the page")
    row_end = html.index("</tr>", row_start)
    price_cell = html.rfind(DATA_CELL_START, row_start, row_end)
    if price_cell == -1:
        raise ScenarioHarnessError(f"ad row tr_{source_id} has no data cells")
    content_start = html.index(">", price_cell) + 1
    content_end = html.index("</td>", content_start)
    return html[:content_start] + price_text + html[content_end:]


LIST_HTML = read_fixture("video_list.html")
DETAIL_HTML = read_fixture("video_detail.html")
FILTER_URL = LIST_URL + FILTER_SEGMENT
FILTERED_HTML = read_fixture("video_list_filtered.html")
FILTERED_ADS, _ = fixture_list_rows(html=FILTERED_HTML)
SEARCH_HTML = read_fixture("search_list.html")
SITE_WIDE_SEARCH_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"


def serve_filtered_video_category(site: FakeSslvSite) -> None:
    """The video list, its filter session and every ad's detail page."""
    site.serve(url=LIST_URL, html=LIST_HTML)
    site.serve_filter(list_url=LIST_URL, html=FILTERED_HTML)
    site.serve_prefix(url_prefix=DETAIL_URL_PREFIX, html=DETAIL_HTML)
