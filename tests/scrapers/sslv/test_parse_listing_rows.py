import re
from decimal import Decimal

import pytest

from src.scrapers.sslv import SslvError
from src.scrapers.sslv.list_parser import (
    SKIP_COLUMN_MISMATCH,
    SKIP_NO_PRICE,
    SKIP_NOT_AN_AD,
    SSLV_SOURCE,
    parse_listing_rows,
    parse_total_pages,
)
from tests.scrapers.sslv.conftest import read_fixture

VIDEO_LIST_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
FLATS_LIST_URL = "https://www.ss.lv/lv/real-estate/flats/riga/centre/sell/"
VIDEO_DETAIL_PREFIX = (
    "https://www.ss.lv/msg/lv/electronics/computers/completing-pc/video/"
)
VIDEO_LABELS = ["Marka", "Apjoms, Mb", "Slots", "Stāv.", "Cena"]
AD_ROW_ID = re.compile(r'id="tr_\d+"')
SEARCH_LIST_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
SEARCH_DETAIL_PREFIX = "https://www.ss.lv/msg/lv/"
BANNER_ROW_ID = re.compile(r'id="tr_(?!\d+")[^"]*"')

HEAD_LINE = '<tr id="head_line"><td>Sludinājumi</td><td>Marka</td><td>Cena</td></tr>'


def synthetic_row(*, ad_id: str, cells: list[str]) -> str:
    data_cells = "".join(f'<td class="msga2-o pp6">{cell}</td>' for cell in cells)
    return (
        f'<tr id="tr_{ad_id}"><td class="msg2"><div class="d1">'
        f'<a class="am" href="/msg/lv/x/{ad_id}.html">Ad {ad_id}</a>'
        f"</div></td>{data_cells}</tr>"
    )


def synthetic_page(*, rows: list[str]) -> str:
    return f"<html><body><table>{HEAD_LINE}{''.join(rows)}</table></body></html>"


class TestVideoList:
    def test_parses_every_ad_row(self) -> None:
        html = read_fixture("video_list.html")

        parsed = parse_listing_rows(html=html, page_url=VIDEO_LIST_URL)

        assert len(parsed.rows) == len(AD_ROW_ID.findall(html))
        assert parsed.skipped_rows.get(SKIP_NO_PRICE, 0) == 0
        for row in parsed.rows:
            assert row.source == SSLV_SOURCE
            assert row.source_id.isdigit()
            assert row.price > 0
            assert row.currency == "EUR"
            assert row.url.startswith(VIDEO_DETAIL_PREFIX)
            assert [field.label for field in row.row_fields] == VIDEO_LABELS

    def test_first_row_matches_saved_page(self) -> None:
        parsed = parse_listing_rows(
            html=read_fixture("video_list.html"), page_url=VIDEO_LIST_URL
        )

        first_row = parsed.rows[0]
        assert first_row.source_id == "58339876"
        assert first_row.title == "Pārdodu ejošā kārtībā video karti."
        assert first_row.url == VIDEO_DETAIL_PREFIX + "bjboeb.html"
        assert first_row.price == Decimal("55")
        assert first_row.row_fields[0].value == "Gigabyte Gtx 1060"

    def test_highlighted_row_title_is_one_line(self) -> None:
        parsed = parse_listing_rows(
            html=read_fixture("video_list.html"), page_url=VIDEO_LIST_URL
        )

        (highlighted_row,) = [row for row in parsed.rows if row.source_id == "58338234"]
        assert highlighted_row.title == (
            "Pārdodu, jo vairs neizmantoju. Plombas ir uz vietas. Uz zvaniem neatbild"
        )

    def test_counts_banner_rows_as_not_an_ad(self) -> None:
        html = read_fixture("video_list.html")

        parsed = parse_listing_rows(html=html, page_url=VIDEO_LIST_URL)

        assert parsed.skipped_rows[SKIP_NOT_AN_AD] == len(BANNER_ROW_ID.findall(html))


class TestFlatsList:
    def test_price_comes_from_cena_not_cena_m2(self) -> None:
        html = read_fixture("flats_list.html")

        parsed = parse_listing_rows(html=html, page_url=FLATS_LIST_URL)

        assert len(parsed.rows) == len(AD_ROW_ID.findall(html))
        for row in parsed.rows:
            labels = [field.label for field in row.row_fields]
            assert "Cena, m2" in labels
            assert "Cena" in labels
        assert parsed.rows[0].price == Decimal("48500")

    def test_counts_banner_rows_as_not_an_ad(self) -> None:
        html = read_fixture("flats_list.html")

        parsed = parse_listing_rows(html=html, page_url=FLATS_LIST_URL)

        assert parsed.skipped_rows[SKIP_NOT_AN_AD] == len(BANNER_ROW_ID.findall(html))


class TestSearchList:
    def test_parses_every_ad_row(self) -> None:
        parsed = parse_listing_rows(
            html=read_fixture("search_list.html"), page_url=SEARCH_LIST_URL
        )

        assert len(parsed.rows) == 16
        assert parsed.skipped_rows == {SKIP_NOT_AN_AD: 1}
        for row in parsed.rows:
            assert row.price > 0
            assert row.url.startswith(SEARCH_DETAIL_PREFIX)
            assert [field.label for field in row.row_fields] == ["Cena"]

    def test_empty_search_page_has_no_rows(self) -> None:
        html = read_fixture("search_empty.html")

        parsed = parse_listing_rows(html=html, page_url=SEARCH_LIST_URL)

        assert parsed.rows == ()
        assert parsed.skipped_rows == {}
        assert parse_total_pages(html=html) == 1


class TestSyntheticRows:
    def test_banner_row_is_not_an_ad(self) -> None:
        banner = '<tr id="tr_bnr_712"><td colspan=12>banner</td></tr>'

        parsed = parse_listing_rows(
            html=synthetic_page(rows=[banner]), page_url=VIDEO_LIST_URL
        )

        assert parsed.rows == ()
        assert parsed.skipped_rows == {SKIP_NOT_AN_AD: 1}

    def test_title_whitespace_runs_become_one_space(self) -> None:
        row = (
            '<tr id="tr_5"><td class="msg2"><div class="d1">'
            '<a class="am" href="/msg/lv/x/5.html"><b>Two  lines,\n'
            "\tsecond </b> part</a></div></td>"
            '<td class="msga2-o pp6">MSI</td><td class="msga2-o pp6">10 €</td></tr>'
        )

        parsed = parse_listing_rows(
            html=synthetic_page(rows=[row]), page_url=VIDEO_LIST_URL
        )

        (kept_row,) = parsed.rows
        assert kept_row.title == "Two lines, second part"

    @pytest.mark.parametrize("price_cell", ["pērku", "maiņai", "-"])
    def test_row_without_euro_amount_is_no_price(self, price_cell: str) -> None:
        row = synthetic_row(ad_id="1", cells=["MSI", price_cell])

        parsed = parse_listing_rows(
            html=synthetic_page(rows=[row]), page_url=VIDEO_LIST_URL
        )

        assert parsed.rows == ()
        assert parsed.skipped_rows == {SKIP_NO_PRICE: 1}

    def test_price_with_exchange_is_kept(self) -> None:
        price_cell = '<span class="green bold">63,000</span>  €<br>maiņai'
        row = synthetic_row(ad_id="2", cells=["MSI", price_cell])

        parsed = parse_listing_rows(
            html=synthetic_page(rows=[row]), page_url=VIDEO_LIST_URL
        )

        assert parsed.skipped_rows == {}
        (kept_row,) = parsed.rows
        assert kept_row.price == Decimal("63000")
        assert kept_row.row_fields[1].value == "63,000 € maiņai"

    def test_row_with_missing_cell_is_column_mismatch(self) -> None:
        row = synthetic_row(ad_id="3", cells=["290  €"])

        parsed = parse_listing_rows(
            html=synthetic_page(rows=[row]), page_url=VIDEO_LIST_URL
        )

        assert parsed.rows == ()
        assert parsed.skipped_rows == {SKIP_COLUMN_MISMATCH: 1}

    def test_highlighted_row_parses_normally(self) -> None:
        row = synthetic_row(
            ad_id="4",
            cells=[
                "<b>MSI<br>Gtx 1660 super</b>",
                '<b><span class="green bold">1,725</span>  €</b>',
            ],
        )

        parsed = parse_listing_rows(
            html=synthetic_page(rows=[row]), page_url=VIDEO_LIST_URL
        )

        (kept_row,) = parsed.rows
        assert kept_row.source_id == "4"
        assert kept_row.title == "Ad 4"
        assert kept_row.url == "https://www.ss.lv/msg/lv/x/4.html"
        assert kept_row.price == Decimal("1725")
        assert [(field.label, field.value) for field in kept_row.row_fields] == [
            ("Marka", "MSI Gtx 1660 super"),
            ("Cena", "1,725 €"),
        ]


def test_page_without_head_line_raises() -> None:
    with pytest.raises(SslvError) as raised:
        parse_listing_rows(
            html="<html><body>home</body></html>", page_url=VIDEO_LIST_URL
        )

    assert raised.value.retryable is False
    assert raised.value.url == VIDEO_LIST_URL


class TestParseTotalPages:
    @pytest.mark.parametrize(
        ("fixture_name", "total_pages"),
        [("video_list.html", 3), ("flats_list.html", 30)],
    )
    def test_reads_total_from_prev_link(
        self, fixture_name: str, total_pages: int
    ) -> None:
        assert parse_total_pages(html=read_fixture(fixture_name)) == total_pages

    def test_page_without_nav_links_is_one_page(self) -> None:
        assert parse_total_pages(html=synthetic_page(rows=[])) == 1
