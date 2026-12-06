import pytest
from pydantic import ValidationError

from src.products import FilterValue


def test_filter_value_needs_a_minimum_maximum_or_value() -> None:
    with pytest.raises(ValidationError):
        FilterValue(key="k", label="Cena", display="")
