import re
from decimal import Decimal

import pytest

from src.scrapers.sslv import SslvError
from src.scrapers.sslv.detail_parser import parse_detail_page
from tests.scrapers.sslv.conftest import read_fixture

VIDEO_DETAIL_URL = (
    "https://www.ss.lv/msg/lv/electronics/computers/completing-pc/video/bjboeb.html"
)
SYNTHETIC_URL = "https://www.ss.lv/msg/lv/x/abc.html"
FIXTURE_DESCRIPTION = "Description removed from fixture."
POSTED_AT_FORMAT = re.compile(r"^\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}$")

OPTIONS_TABLE = (
    '<table class="options_list"><tr><td><table>'
    '<tr><td class="ads_opt_name">Marka:</td>'
    '<td class="ads_opt" id="tdo_127"><b>Gigabyte</b></td></tr>'
    "</table></td></tr></table>"
)
LOCATION_ROW = (
    '<tr><td class="ads_contacts_name">Vieta:</td>'
    '<td class="ads_contacts">Rīga</td></tr>'
)
DATE_FOOTER = (
    '<table><tr><td class="msg_footer">Datums: 29.11.2026 15:55</td></tr></table>'
)


def price_table(*, price_text: str) -> str:
    return (
        '<table><tr><td class="ads_opt_name_big">Cena:</td>'
        f'<td class="ads_price" id="tdo_8">{price_text}</td></tr></table>'
    )


def synthetic_page(
    *,
    price_text: str = "290 €",
    contacts_rows: str = LOCATION_ROW,
    footer: str = DATE_FOOTER,
    description: str = "Labā stāvoklī.",
) -> str:
    # Real nesting: the options and price tables sit inside #msg_div_msg after the ad text.
    return (
        "<html><body>"
        f'<div id="msg_div_msg">{description}<br>{OPTIONS_TABLE}'
        f"{price_table(price_text=price_text)}</div>"
        f'<table class="contacts_table">{contacts_rows}</table>'
        f"{footer}</body></html>"
    )


class TestVideoDetail:
    def test_reads_fields_in_page_order(self) -> None:
        parsed = parse_detail_page(
            html=read_fixture("video_detail.html"), page_url=VIDEO_DETAIL_URL
        )

        assert [field.key for field in parsed.raw_fields] == [
            "tdo_127",
            "tdo_41",
            "tdo_131",
            "tdo_352",
            "location",
            "posted_at",
        ]
        assert [field.label.removesuffix(":") for field in parsed.raw_fields] == [
            "Marka",
            "Atmiņas apjoms, Mb",
            "Slots",
            "Stāvoklis",
            "Vieta",
            "Datums",
        ]

    def test_values_match_saved_page(self) -> None:
        parsed = parse_detail_page(
            html=read_fixture("video_detail.html"), page_url=VIDEO_DETAIL_URL
        )
        values = {field.key: field.value for field in parsed.raw_fields}

        assert parsed.price == Decimal("55")
        assert parsed.currency == "EUR"
        assert values["tdo_127"] == "Gigabyte Gtx 1060"
        assert values["tdo_41"] == "3072"
        assert values["location"] == "Rīga"
        assert values["posted_at"] == "29.11.2026 15:55"
        assert POSTED_AT_FORMAT.fullmatch(values["posted_at"])

    def test_description_stays_out(self) -> None:
        parsed = parse_detail_page(
            html=read_fixture("video_detail.html"), page_url=VIDEO_DETAIL_URL
        )

        for field in parsed.raw_fields:
            assert FIXTURE_DESCRIPTION not in field.value


def test_reads_nothing_personal() -> None:
    contacts_rows = (
        '<tr><td class="ads_contacts_name">Tālrunis:</td>'
        '<td class="ads_contacts" id="phone_td_1">27-78-***</td></tr>'
        '<tr><td class="ads_contacts_name">Vārds:</td>'
        '<td class="ads_contacts">Jānis</td></tr>' + LOCATION_ROW
    )
    html = synthetic_page(contacts_rows=contacts_rows, description="zvani 26000000")

    parsed = parse_detail_page(html=html, page_url=SYNTHETIC_URL)

    assert [field.key for field in parsed.raw_fields] == [
        "tdo_127",
        "location",
        "posted_at",
    ]
    for field in parsed.raw_fields:
        for personal_text in ("27-78", "Jānis", "26000000"):
            assert personal_text not in field.value


def test_price_with_unit_price_in_parentheses() -> None:
    html = synthetic_page(price_text="429 000 € (3 698.28 €/m²)")

    parsed = parse_detail_page(html=html, page_url=SYNTHETIC_URL)

    assert parsed.price == Decimal("429000")
    assert parsed.currency == "EUR"


def test_page_without_price_cell_raises() -> None:
    homepage = (
        '<html><body><div id="main_table"><h2>Sludinājumi</h2>'
        '<a href="/lv/electronics/">Elektronika</a></div></body></html>'
    )

    with pytest.raises(SslvError) as raised:
        parse_detail_page(html=homepage, page_url="https://www.ss.lv/")

    assert raised.value.retryable is False
    assert raised.value.url == "https://www.ss.lv/"


def test_price_cell_without_number_raises() -> None:
    html = synthetic_page(price_text="maiņai")

    with pytest.raises(SslvError) as raised:
        parse_detail_page(html=html, page_url=SYNTHETIC_URL)

    assert raised.value.retryable is False


def test_missing_location_and_date_are_left_out() -> None:
    html = synthetic_page(contacts_rows="", footer="")

    parsed = parse_detail_page(html=html, page_url=SYNTHETIC_URL)

    assert [field.key for field in parsed.raw_fields] == ["tdo_127"]
