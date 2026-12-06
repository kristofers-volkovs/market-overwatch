import pytest

from src.app import (
    FilterInputError,
    build_choice_value,
    build_range_value,
    build_text_value,
    filter_line,
    match_choice,
)
from src.app.filter_input import MAX_SUGGESTIONS
from src.products import FilterChoice, FilterField, FilterKind, FilterValue
from src.scrapers.sslv.filter_form import parse_filter_form
from tests.scrapers.sslv.conftest import read_fixture

FLATS_URL = "https://www.ss.lv/lv/real-estate/flats/riga/centre/sell/"
PRICE = FilterField(key="price", label="Cena", kind=FilterKind.RANGE_TEXT)
MODEL = FilterField(key="model", label="Modelis", kind=FilterKind.TEXT)
CONDITION = FilterField(
    key="condition",
    label="Stāv.",
    kind=FilterKind.CHOICE,
    choices=(
        FilterChoice(value="6751", label="jaun."),
        FilterChoice(value="6752", label="lietota"),
    ),
)


@pytest.fixture(scope="module")
def flats_fields() -> dict[str, FilterField]:
    """The saved flats page's filter fields by label."""
    form = parse_filter_form(html=read_fixture("flats_list.html"), page_url=FLATS_URL)
    return {field.label: field for field in form.fields}


@pytest.fixture
def rooms(flats_fields: dict[str, FilterField]) -> FilterField:
    field = flats_fields["Istabas"]
    assert field.kind == FilterKind.RANGE_CHOICE
    return field


@pytest.fixture
def street(flats_fields: dict[str, FilterField]) -> FilterField:
    field = flats_fields["Iela"]
    assert len(field.choices) == 114
    return field


def choice_filter_labelled(*, field: FilterField, label: str) -> FilterValue:
    [choice] = [choice for choice in field.choices if choice.label == label]
    return FilterValue(
        key=field.key, label=field.label, value=choice.value, display=choice.label
    )


class TestBuildRangeValue:
    @pytest.mark.parametrize(
        ("minimum", "maximum", "expected_minimum", "expected_maximum", "display"),
        [
            ("", "300", None, "300", "max 300"),
            ("100", "", "100", None, "min 100"),
            (" 100 ", "0300", "100", "300", "100 to 300"),
        ],
    )
    def test_range_text(
        self,
        minimum: str,
        maximum: str,
        expected_minimum: str | None,
        expected_maximum: str | None,
        display: str,
    ) -> None:
        value = build_range_value(field=PRICE, minimum=minimum, maximum=maximum)

        assert value == FilterValue(
            key="price",
            label="Cena",
            minimum=expected_minimum,
            maximum=expected_maximum,
            display=display,
        )
        assert filter_line(filter_value=value) == f"Cena: {display}"

    @pytest.mark.parametrize(
        ("minimum", "maximum", "message"),
        [
            ("", "", "give a minimum, a maximum or both"),
            ("  ", " ", "give a minimum, a maximum or both"),
            ("abc", "", "whole numbers only"),
            ("-5", "", "whole numbers only"),
            ("", "300,5", "whole numbers only"),
            ("400", "300", "minimum is above maximum"),
        ],
    )
    def test_range_text_refuses(self, minimum: str, maximum: str, message: str) -> None:
        with pytest.raises(FilterInputError) as raised:
            build_range_value(field=PRICE, minimum=minimum, maximum=maximum)

        assert message in raised.value.msg

    def test_range_choice_shows_option_labels(self, rooms: FilterField) -> None:
        value = build_range_value(field=rooms, minimum="2", maximum="4")

        assert value == FilterValue(
            key=rooms.key, label="Istabas", minimum="2", maximum="4", display="2 to 4"
        )
        assert build_range_value(field=rooms, minimum="", maximum="Citi") == (
            FilterValue(
                key=rooms.key, label="Istabas", maximum="Citi", display="max Citi"
            )
        )
        with pytest.raises(FilterInputError) as raised:
            build_range_value(field=rooms, minimum="9", maximum="")
        assert "not one of the options" in raised.value.msg

    def test_range_choice_refuses_minimum_after_maximum(
        self, rooms: FilterField
    ) -> None:
        with pytest.raises(FilterInputError) as raised:
            build_range_value(field=rooms, minimum="4", maximum="2")

        assert raised.value.msg == "Istabas: minimum is above maximum"
        assert build_range_value(field=rooms, minimum="3", maximum="3").display == (
            "3 to 3"
        )

    def test_range_choice_needs_a_side(self, rooms: FilterField) -> None:
        with pytest.raises(FilterInputError) as raised:
            build_range_value(field=rooms, minimum="", maximum="")

        assert "give a minimum, a maximum or both" in raised.value.msg


class TestBuildTextValue:
    def test_text_value_is_trimmed_and_must_not_be_empty(self) -> None:
        value = build_text_value(field=MODEL, text="  RTX 3060 ")

        assert value == FilterValue(
            key="model", label="Modelis", value="RTX 3060", display="RTX 3060"
        )
        assert filter_line(filter_value=value) == "Modelis: RTX 3060"
        with pytest.raises(FilterInputError):
            build_text_value(field=MODEL, text="   ")


class TestBuildChoiceValue:
    def test_choice_value_takes_the_option_label_as_display(self) -> None:
        value = build_choice_value(field=CONDITION, choice_value="6752")

        assert value == FilterValue(
            key="condition", label="Stāv.", value="6752", display="lietota"
        )
        assert filter_line(filter_value=value) == "Stāv.: lietota"

    def test_value_not_offered_is_refused(self) -> None:
        with pytest.raises(FilterInputError) as raised:
            build_choice_value(field=CONDITION, choice_value="9999")

        assert "not one of the options" in raised.value.msg


class TestMatchChoice:
    def test_match_ignores_case_and_diacritics(self, street: FilterField) -> None:
        match = match_choice(field=street, text="BRIVIBAS")

        assert match.filter_value == choice_filter_labelled(
            field=street, label="Brīvības"
        )
        assert match.suggestions == ()

    def test_single_partial_match_is_the_choice(self, street: FilterField) -> None:
        match = match_choice(field=street, text="  brivib ")

        assert match.filter_value == choice_filter_labelled(
            field=street, label="Brīvības"
        )

    def test_several_matches_are_suggested(self, street: FilterField) -> None:
        match = match_choice(field=street, text="br")

        assert match.filter_value is None
        assert set(match.suggestions) == {"Brīvības", "Bruņinieku", "Pulkv. Brieža"}
        assert match.suggestions_are_near_misses is False

    def test_no_match_gives_no_choice(self, street: FilterField) -> None:
        match = match_choice(field=street, text="zzzz")

        assert match.filter_value is None
        assert match.suggestions == ()

    def test_misspelling_gives_close_suggestions(self, street: FilterField) -> None:
        match = match_choice(field=street, text="brivbas")

        assert match.filter_value is None
        assert "Brīvības" in match.suggestions
        assert match.suggestions_are_near_misses is True

    def test_suggestions_are_capped_at_ten(self, street: FilterField) -> None:
        match = match_choice(field=street, text="a")

        assert MAX_SUGGESTIONS == 10
        assert match.filter_value is None
        assert len(match.suggestions) == 10

    @pytest.mark.parametrize("text", ["", "   "])
    def test_blank_text_is_refused(self, street: FilterField, text: str) -> None:
        with pytest.raises(FilterInputError) as raised:
            match_choice(field=street, text=text)

        assert raised.value.msg == "Iela: give some text"

    def test_exact_label_wins_over_longer_labels(self) -> None:
        field = FilterField(
            key="street",
            label="Iela",
            kind=FilterKind.CHOICE,
            choices=(
                FilterChoice(value="1", label="Avotu"),
                FilterChoice(value="2", label="Avotu 2"),
            ),
        )

        match = match_choice(field=field, text="avotu")

        assert match.filter_value == FilterValue(
            key="street", label="Iela", value="1", display="Avotu"
        )
        assert match.suggestions == ()
