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
# Synthetic text written for the fixture; no real seller text in the repository.
FIXTURE_DESCRIPTION = (
    "Pārdodu video karti, strādā bez problēmām.\n"
    "Spēlēm vairs nelietoju, kastītes nav.\n"
    "Apskate pēc vienošanās."
)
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


def message_div(*, description: str, price_text: str = "290 €") -> str:
    # Real nesting: an empty system div, the ad text, then the options and price tables.
    return (
        '<div id="msg_div_msg">\n'
        '<div style="float:right;" id="content_sys_div_msg"></div>'
        f"{description}<br><br>{OPTIONS_TABLE}"
        f"{price_table(price_text=price_text)}</div>"
    )


def synthetic_page(
    *,
    price_text: str = "290 €",
    contacts_rows: str = LOCATION_ROW,
    footer: str = DATE_FOOTER,
    description: str = "Labā stāvoklī.",
    message_html: str | None = None,
) -> str:
    message = (
        message_html
        if message_html is not None
        else message_div(description=description, price_text=price_text)
    )
    return (
        f"<html><body>{message}"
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

    def test_reads_description_with_line_breaks(self) -> None:
        parsed = parse_detail_page(
            html=read_fixture("video_detail.html"), page_url=VIDEO_DETAIL_URL
        )

        assert parsed.description == FIXTURE_DESCRIPTION

    def test_description_is_not_a_raw_field(self) -> None:
        parsed = parse_detail_page(
            html=read_fixture("video_detail.html"), page_url=VIDEO_DETAIL_URL
        )

        for field in parsed.raw_fields:
            assert parsed.description not in field.value
            for line in parsed.description.splitlines():
                assert line not in field.value

    def test_no_table_text_in_description(self) -> None:
        parsed = parse_detail_page(
            html=read_fixture("video_detail.html"), page_url=VIDEO_DETAIL_URL
        )

        for table_text in (
            "Marka:",
            "Gigabyte",
            "3072",
            "PCI-E",
            "lietota",
            "Cena:",
            "55",
            "€",
            "Vieta:",
            "Rīga",
        ):
            assert table_text not in parsed.description


class TestDescription:
    def test_text_around_and_between_tables_kept_table_text_left_out(self) -> None:
        message_html = (
            '<div id="msg_div_msg">Pirms tabulas.<br>'
            f"{OPTIONS_TABLE}Starp tabulām."
            f"{price_table(price_text='290 €')}Pēc tabulām.</div>"
        )
        html = synthetic_page(message_html=message_html)

        parsed = parse_detail_page(html=html, page_url=SYNTHETIC_URL)

        # A table is a block: the text on either side of it is on its own line.
        assert parsed.description == "Pirms tabulas.\n\nStarp tabulām.\nPēc tabulām."

    def test_line_breaks_spaces_and_blank_lines(self) -> None:
        description = (
            "  Pirmā   rinda \n turpinājums <br>Otrā\trinda<br><br><br><br>"
            "Pēc tukšām rindām<br><br>Beigas <br><br>"
        )
        html = synthetic_page(description=description)

        parsed = parse_detail_page(html=html, page_url=SYNTHETIC_URL)

        assert parsed.description == (
            "Pirmā rinda turpinājums\nOtrā rinda\n\nPēc tukšām rindām\n\nBeigas"
        )

    def test_inline_markup_text_kept_scripts_styles_comments_dropped(self) -> None:
        description = (
            "Ļoti <b>labā</b> stāvoklī<script>var x = 1;</script>"
            "<style>.a{}</style><!-- komentārs -->."
        )
        html = synthetic_page(description=description)

        parsed = parse_detail_page(html=html, page_url=SYNTHETIC_URL)

        assert parsed.description == "Ļoti labā stāvoklī."

    def test_system_div_text_left_out(self) -> None:
        message_html = (
            '<div id="msg_div_msg"><div id="content_sys_div_msg">Sistēma</div>'
            f"Apraksts.<br>{OPTIONS_TABLE}{price_table(price_text='290 €')}</div>"
        )
        html = synthetic_page(message_html=message_html)

        parsed = parse_detail_page(html=html, page_url=SYNTHETIC_URL)

        assert parsed.description == "Apraksts."

    def test_empty_description_is_empty_string(self) -> None:
        html = synthetic_page(description="")

        parsed = parse_detail_page(html=html, page_url=SYNTHETIC_URL)

        assert parsed.description == ""

    def test_page_without_message_div_has_empty_description(self) -> None:
        html = synthetic_page(
            message_html=f"{OPTIONS_TABLE}{price_table(price_text='290 €')}"
        )

        parsed = parse_detail_page(html=html, page_url=SYNTHETIC_URL)

        assert parsed.description == ""
        assert parsed.price == Decimal("290")
        assert [field.key for field in parsed.raw_fields] == [
            "tdo_127",
            "location",
            "posted_at",
        ]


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
    # The description is stored as the seller wrote it; contacts never join it.
    assert parsed.description == "zvani 26000000"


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
