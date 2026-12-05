"""Filter input from the owner to FilterValues, and typed text matched against long choice lists."""

import difflib
import re
import unicodedata

from src.app.dto import ChoiceMatch
from src.app.exceptions import FilterInputError
from src.products import FilterChoice, FilterField, FilterKind, FilterValue

MAX_SUGGESTIONS = 10
SUGGESTION_CUTOFF = 0.6
WHOLE_NUMBER = re.compile(r"\d+")


def build_range_value(*, field: FilterField, minimum: str, maximum: str) -> FilterValue:
    """A range from two sides, either may be empty; text ranges take whole numbers only.

    A minimum above the maximum is refused: by number for text, by option order for choices.
    """
    minimum_text = minimum.strip()
    maximum_text = maximum.strip()
    if not minimum_text and not maximum_text:
        raise FilterInputError(f"{field.label}: give a minimum, a maximum or both")
    if field.kind == FilterKind.RANGE_CHOICE:
        minimum_choice = range_choice(field=field, value=minimum_text)
        maximum_choice = range_choice(field=field, value=maximum_text)
        # Choice values are ids, so the options' order says which is higher.
        if (
            minimum_choice is not None
            and maximum_choice is not None
            and field.choices.index(minimum_choice)
            > field.choices.index(maximum_choice)
        ):
            raise FilterInputError(f"{field.label}: minimum is above maximum")
        return FilterValue(
            key=field.key,
            label=field.label,
            minimum=minimum_choice.value if minimum_choice else None,
            maximum=maximum_choice.value if maximum_choice else None,
            display=range_display(
                minimum=minimum_choice.label if minimum_choice else None,
                maximum=maximum_choice.label if maximum_choice else None,
            ),
        )
    minimum_number = whole_number(field=field, text=minimum_text)
    maximum_number = whole_number(field=field, text=maximum_text)
    if (
        minimum_number is not None
        and maximum_number is not None
        and minimum_number > maximum_number
    ):
        raise FilterInputError(f"{field.label}: minimum is above maximum")
    minimum_value = None if minimum_number is None else str(minimum_number)
    maximum_value = None if maximum_number is None else str(maximum_number)
    return FilterValue(
        key=field.key,
        label=field.label,
        minimum=minimum_value,
        maximum=maximum_value,
        display=range_display(minimum=minimum_value, maximum=maximum_value),
    )


def build_text_value(*, field: FilterField, text: str) -> FilterValue:
    trimmed_text = text.strip()
    if not trimmed_text:
        raise FilterInputError(f"{field.label}: give some text")
    return FilterValue(
        key=field.key, label=field.label, value=trimmed_text, display=trimmed_text
    )


def build_choice_value(*, field: FilterField, value: str) -> FilterValue:
    choice = offered_choice(field=field, value=value)
    return FilterValue(
        key=field.key, label=field.label, value=choice.value, display=choice.label
    )


def match_choice(*, field: FilterField, text: str) -> ChoiceMatch:
    """The one option whose label matches `text` ignoring case and diacritics, else labels to suggest."""
    folded_text = fold(text=text.strip())
    folded_labels = [fold(text=choice.label) for choice in field.choices]
    for choice, folded_label in zip(field.choices, folded_labels, strict=True):
        if folded_label == folded_text:
            return ChoiceMatch(choice=choice, suggestions=())
    containing = [
        choice
        for choice, folded_label in zip(field.choices, folded_labels, strict=True)
        if folded_text in folded_label
    ]
    if len(containing) == 1:
        return ChoiceMatch(choice=containing[0], suggestions=())
    if containing:
        return ChoiceMatch(
            choice=None,
            suggestions=tuple(choice.label for choice in containing[:MAX_SUGGESTIONS]),
        )
    labels_by_folded: dict[str, str] = {}
    for choice, folded_label in zip(field.choices, folded_labels, strict=True):
        labels_by_folded.setdefault(folded_label, choice.label)
    close_matches = difflib.get_close_matches(
        folded_text,
        list(labels_by_folded),
        n=MAX_SUGGESTIONS,
        cutoff=SUGGESTION_CUTOFF,
    )
    return ChoiceMatch(
        choice=None,
        suggestions=tuple(labels_by_folded[match] for match in close_matches),
        near_misses=True,
    )


def filter_line(*, value: FilterValue) -> str:
    return f"{value.label}: {value.display}"


def fold(*, text: str) -> str:
    """Casefolded, diacritics removed: 'Brīvības' becomes 'brivibas'."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(
        character for character in decomposed if not unicodedata.combining(character)
    )


def range_display(*, minimum: str | None, maximum: str | None) -> str:
    if minimum is not None and maximum is not None:
        return f"{minimum} to {maximum}"
    if minimum is not None:
        return f"min {minimum}"
    return f"max {maximum}"


def whole_number(*, field: FilterField, text: str) -> int | None:
    """None for an empty side."""
    if not text:
        return None
    if WHOLE_NUMBER.fullmatch(text) is None:
        raise FilterInputError(f"{field.label}: whole numbers only")
    return int(text)


def range_choice(*, field: FilterField, value: str) -> FilterChoice | None:
    """None for an empty side."""
    if not value:
        return None
    return offered_choice(field=field, value=value)


def offered_choice(*, field: FilterField, value: str) -> FilterChoice:
    for choice in field.choices:
        if choice.value == value:
            return choice
    raise FilterInputError(f"{field.label}: {value!r} is not one of the options")
