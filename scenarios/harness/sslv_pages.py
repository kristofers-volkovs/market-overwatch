"""Saved ss.lv pages the scenarios serve, and the ads read from them without the parser."""

import re
from dataclasses import dataclass
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser

FIXTURES_DIRECTORY = (
    Path(__file__).resolve().parents[2] / "tests/scrapers/sslv/fixtures"
)
SSLV_ORIGIN = "https://www.ss.lv"
LIST_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
DETAIL_URL_PREFIX = "https://www.ss.lv/msg/lv/"
VIDEO_CATEGORY_PATH = "electronics/computers/completing-pc/video"
AD_ROW_ID = re.compile(r"tr_(\d+)")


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


LIST_HTML = read_fixture("video_list.html")
DETAIL_HTML = read_fixture("video_detail.html")
