import pytest
from pydantic import ValidationError

from src.products import FilterField, FilterKind, FilterValue


def test_filter_value_needs_a_minimum_maximum_or_value() -> None:
    with pytest.raises(ValidationError):
        FilterValue(key="k", label="Cena", display="")


@pytest.mark.parametrize(
    ("minimum", "maximum", "value"),
    [("100", None, None), (None, "300", None), (None, None, "Asus")],
)
def test_filter_value_accepts_any_one_of_minimum_maximum_value(
    minimum: str | None, maximum: str | None, value: str | None
) -> None:
    filter_value = FilterValue(
        key="k",
        label="Cena",
        minimum=minimum,
        maximum=maximum,
        value=value,
        display="shown",
    )

    assert (filter_value.minimum, filter_value.maximum, filter_value.value) == (
        minimum,
        maximum,
        value,
    )


def test_filter_field_has_no_choices_by_default() -> None:
    assert FilterField(key="k", label="Cena", kind=FilterKind.RANGE_TEXT).choices == ()
