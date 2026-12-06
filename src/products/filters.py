"""Source-neutral filter models: the fields a source offers and the values chosen for them."""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator


class FilterKind(StrEnum):
    RANGE_TEXT = "range_text"
    RANGE_CHOICE = "range_choice"
    CHOICE = "choice"
    TEXT = "text"


class FilterChoice(BaseModel):
    model_config = ConfigDict(frozen=True)

    value: str
    label: str


class FilterField(BaseModel):
    """One filter a source offers; key is opaque outside that source."""

    model_config = ConfigDict(frozen=True)

    key: str
    label: str
    kind: FilterKind
    choices: tuple[FilterChoice, ...] = ()


class FilterValue(BaseModel):
    """A filter set by the owner; display is the text shown for it."""

    model_config = ConfigDict(frozen=True)

    key: str
    label: str
    minimum: str | None = None
    maximum: str | None = None
    value: str | None = None
    display: str

    @model_validator(mode="after")
    def require_a_bound_or_value(self) -> Self:
        if self.minimum is None and self.maximum is None and self.value is None:
            raise ValueError("a filter needs a minimum, a maximum or a value")
        return self
