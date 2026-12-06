import pytest

from src.products import FilterChoice, FilterKind, FilterValue
from src.scrapers.sslv import SslvError
from src.scrapers.sslv.filter_form import (
    ParsedFilterForm,
    filter_echo_mismatches,
    filter_post_data,
    parse_filter_form,
)
from tests.scrapers.sslv.conftest import read_fixture

VIDEO_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
FLATS_URL = "https://www.ss.lv/lv/real-estate/flats/riga/centre/sell/"
SEARCH_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
PAGE_WITHOUT_FORM = "<html><body><table><tr><td>Nav</td></tr></table></body></html>"
PRICE_MAXIMUM = FilterValue(
    key="topt[8]", label="Cena", maximum="300", display="max 300"
)
CONDITION_USED = FilterValue(
    key="opt[352]", label="Stāv.", value="6752", display="lietota"
)
LONE_MINIMUM_FORM = """<form id="filter_frm">
<input name="topt[8][min]" value="">
</form>"""
UNEQUAL_SIDES_FORM = """<form id="filter_frm">
<select name="topt[1][min]"><option value=""></option><option value="1">1</option></select>
<select name="topt[1][max]"><option value=""></option><option value="2">2</option></select>
</form>"""


@pytest.fixture
def video_form() -> ParsedFilterForm:
    return parse_filter_form(html=read_fixture("video_list.html"), page_url=VIDEO_URL)


@pytest.fixture
def flats_form() -> ParsedFilterForm:
    return parse_filter_form(html=read_fixture("flats_list.html"), page_url=FLATS_URL)


class TestParseFilterForm:
    def test_video_card_fields(self, video_form: ParsedFilterForm) -> None:
        assert [
            (field.key, field.label, field.kind) for field in video_form.fields
        ] == [
            ("topt[8]", "Cena", FilterKind.RANGE_TEXT),
            ("opt[127]", "Marka", FilterKind.CHOICE),
            ("topt[24]", "Modelis", FilterKind.TEXT),
            ("topt[41]", "Apjoms, Mb", FilterKind.RANGE_TEXT),
            ("opt[131]", "Slots", FilterKind.CHOICE),
            ("opt[352]", "Stāv.", FilterKind.CHOICE),
        ]
        assert tuple(video_form.echoed_values) == (
            "topt[8][min]",
            "topt[8][max]",
            "opt[127]",
            "topt[24]",
            "topt[41][min]",
            "topt[41][max]",
            "opt[131]",
            "opt[352]",
        )
        assert set(video_form.echoed_values.values()) == {""}
        condition = video_form.fields[5]
        assert condition.choices == (
            FilterChoice(value="6751", label="jaun."),
            FilterChoice(value="6752", label="lietota"),
        )
        # The empty option is not a choice.
        assert len(video_form.fields[1].choices) == 33

    def test_flats_fields(self, flats_form: ParsedFilterForm) -> None:
        assert [
            (field.key, field.label, field.kind, len(field.choices))
            for field in flats_form.fields
        ] == [
            ("topt[8]", "Cena", FilterKind.RANGE_TEXT, 0),
            ("topt[1]", "Istabas", FilterKind.RANGE_CHOICE, 7),
            ("topt[3]", "Platība", FilterKind.RANGE_TEXT, 0),
            ("topt[4]", "Stāvs", FilterKind.RANGE_TEXT, 0),
            ("opt[6]", "Sērija", FilterKind.CHOICE, 10),
            ("opt[11]", "Iela", FilterKind.CHOICE, 114),
        ]
        assert "sid" not in flats_form.echoed_values
        assert "mid[]" not in flats_form.echoed_values

    def test_filtered_page_echoes_what_was_sent(self) -> None:
        form = parse_filter_form(
            html=read_fixture("video_list_filtered.html"), page_url=VIDEO_URL
        )

        assert form.echoed_values["topt[8][max]"] == "300"
        assert form.echoed_values["opt[352]"] == "6752"
        assert form.echoed_values["topt[8][min]"] == ""
        assert form.echoed_values["opt[127]"] == ""

    def test_no_match_page_still_echoes(self) -> None:
        form = parse_filter_form(
            html=read_fixture("video_list_filtered_empty.html"), page_url=VIDEO_URL
        )

        assert form.echoed_values["topt[8][max]"] == "1"
        assert len(form.fields) == 6

    def test_search_page_has_no_fields(self) -> None:
        form = parse_filter_form(
            html=read_fixture("search_list.html"), page_url=SEARCH_URL
        )

        assert form.fields == ()
        assert form.echoed_values == {}

    def test_page_without_the_form_raises(self) -> None:
        with pytest.raises(SslvError, match="no filter form") as error_info:
            parse_filter_form(html=PAGE_WITHOUT_FORM, page_url=VIDEO_URL)

        assert error_info.value.url == VIDEO_URL

    def test_unknown_field_shape_raises(self) -> None:
        with pytest.raises(SslvError, match=r"topt\[8\] has an unknown shape"):
            parse_filter_form(html=LONE_MINIMUM_FORM, page_url=VIDEO_URL)

    def test_range_choice_with_different_side_options_raises(self) -> None:
        with pytest.raises(
            SslvError, match=r"topt\[1\] has different minimum and maximum choices"
        ):
            parse_filter_form(html=UNEQUAL_SIDES_FORM, page_url=FLATS_URL)


class TestFilterPostData:
    def test_every_name_is_sent_with_the_filters_filled(
        self, video_form: ParsedFilterForm
    ) -> None:
        data = filter_post_data(
            form=video_form, filters=[PRICE_MAXIMUM, CONDITION_USED], page_url=VIDEO_URL
        )

        assert tuple(data) == tuple(video_form.echoed_values)
        assert data["topt[8][max]"] == "300"
        assert data["opt[352]"] == "6752"
        assert [
            value
            for name, value in data.items()
            if name not in {"topt[8][max]", "opt[352]"}
        ] == [""] * 6

    def test_text_field_is_sent_under_its_key(
        self, video_form: ParsedFilterForm
    ) -> None:
        model = FilterValue(
            key="topt[24]", label="Modelis", value="3060", display="3060"
        )

        data = filter_post_data(form=video_form, filters=[model], page_url=VIDEO_URL)

        assert data["topt[24]"] == "3060"

    def test_range_choice_sides_are_sent(self, flats_form: ParsedFilterForm) -> None:
        rooms = FilterValue(
            key="topt[1]",
            label="Istabas",
            minimum="2",
            maximum="Citi",
            display="2-Citi",
        )

        data = filter_post_data(form=flats_form, filters=[rooms], page_url=FLATS_URL)

        assert data["topt[1][min]"] == "2"
        assert data["topt[1][max]"] == "Citi"

    def test_unknown_key_raises(self, video_form: ParsedFilterForm) -> None:
        unknown = FilterValue(key="topt[99]", label="Nav", maximum="1", display="max 1")

        with pytest.raises(SslvError) as error_info:
            filter_post_data(form=video_form, filters=[unknown], page_url=VIDEO_URL)

        assert error_info.value.url == VIDEO_URL

    def test_choice_value_not_offered_raises(
        self, video_form: ParsedFilterForm
    ) -> None:
        not_offered = FilterValue(
            key="opt[352]", label="Stāv.", value="9999", display="9999"
        )

        with pytest.raises(SslvError):
            filter_post_data(form=video_form, filters=[not_offered], page_url=VIDEO_URL)

    def test_range_choice_side_not_offered_raises(
        self, flats_form: ParsedFilterForm
    ) -> None:
        rooms = FilterValue(
            key="topt[1]", label="Istabas", minimum="2", maximum="9", display="2-9"
        )

        with pytest.raises(SslvError):
            filter_post_data(form=flats_form, filters=[rooms], page_url=FLATS_URL)

    def test_value_on_a_range_field_raises(self, video_form: ParsedFilterForm) -> None:
        price = FilterValue(key="topt[8]", label="Cena", value="300", display="300")

        with pytest.raises(SslvError):
            filter_post_data(form=video_form, filters=[price], page_url=VIDEO_URL)

    @pytest.mark.parametrize(
        "empty_filter",
        [
            FilterValue(key="topt[8]", label="Cena", minimum="", display="min"),
            FilterValue(
                key="topt[8]", label="Cena", minimum="  ", maximum="300", display="x"
            ),
            FilterValue(key="topt[8]", label="Cena", maximum="", display="max"),
            FilterValue(key="topt[8]", label="Cena", maximum=" \t", display="max"),
            FilterValue(key="topt[24]", label="Modelis", value="", display=""),
            FilterValue(key="topt[24]", label="Modelis", value="   ", display=""),
        ],
        ids=[
            "empty minimum",
            "whitespace minimum beside a maximum",
            "empty maximum",
            "whitespace maximum",
            "empty value",
            "whitespace value",
        ],
    )
    def test_empty_bound_or_value_raises(
        self, video_form: ParsedFilterForm, empty_filter: FilterValue
    ) -> None:
        with pytest.raises(SslvError, match="empty") as error_info:
            filter_post_data(
                form=video_form, filters=[empty_filter], page_url=VIDEO_URL
            )

        assert error_info.value.retryable is False


class TestFilterEchoMismatches:
    def test_equal_values_match(self) -> None:
        posted = {"topt[8][max]": "300", "opt[352]": "6752"}

        assert filter_echo_mismatches(posted=posted, echoed=dict(posted)) == []

    def test_differing_and_missing_names_are_listed(self) -> None:
        posted = {"topt[8][min]": "", "topt[8][max]": "300", "opt[352]": "6752"}
        echoed = {"topt[8][min]": "", "topt[8][max]": "400"}

        assert filter_echo_mismatches(posted=posted, echoed=echoed) == [
            "topt[8][max]",
            "opt[352]",
        ]

    def test_values_are_compared_stripped(self) -> None:
        assert (
            filter_echo_mismatches(
                posted={"topt[24]": "3060 "}, echoed={"topt[24]": " 3060"}
            )
            == []
        )
