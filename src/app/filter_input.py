"""Filter input from the owner to FilterValues, typed text matched against long choice lists, and filter text."""

import difflib
import re
import unicodedata
from typing import NamedTuple

from src.app.exceptions import FilterInputError
from src.products import FilterChoice, FilterField, FilterKind, FilterValue
from src.scrapers.protocols import ScanTarget

MAX_SUGGESTIONS = 10
SUGGESTION_CUTOFF = 0.6
WHOLE_NUMBER = re.compile(r"\d+")


class RangeSide(NamedTuple):
    """One side of a range: what the source gets, what the owner sees, and its rank."""

    sent: str
    shown: str
    rank: int


def build_range_value(*, field: FilterField, minimum: str, maximum: str) -> FilterValue:
    """A range from two sides, either may be empty; text ranges take whole numbers only.

    A minimum above the maximum is refused: by number for text, by choice order for choices.
    """
    minimum_side = parse_range_side(field=field, text=minimum.strip())
    maximum_side = parse_range_side(field=field, text=maximum.strip())
    if minimum_side is None and maximum_side is None:
        raise FilterInputError(f"{field.label}: give a minimum, a maximum or both")
    if (
        minimum_side is not None
        and maximum_side is not None
        and minimum_side.rank > maximum_side.rank
    ):
        raise FilterInputError(f"{field.label}: minimum is above maximum")
    return FilterValue(
        key=field.key,
        label=field.label,
        minimum=minimum_side.sent if minimum_side else None,
        maximum=maximum_side.sent if maximum_side else None,
        display=range_display(
            minimum=minimum_side.shown if minimum_side else None,
            maximum=maximum_side.shown if maximum_side else None,
        ),
    )


def build_text_value(*, field: FilterField, text: str) -> FilterValue:
    trimmed_text = text.strip()
    if not trimmed_text:
        raise FilterInputError(f"{field.label}: give some text")
    return FilterValue(
        key=field.key, label=field.label, value=trimmed_text, display=trimmed_text
    )


def build_choice_value(*, field: FilterField, choice_value: str) -> FilterValue:
    return choice_filter_value(
        field=field, choice=find_offered_choice(field=field, choice_value=choice_value)
    )


def build_matched_choice_value(*, field: FilterField, text: str) -> FilterValue:
    """The one choice whose label matches `text` ignoring case and diacritics.

    FilterInputError when none or several match, naming labels to try instead.
    """
    trimmed_text = text.strip()
    if not trimmed_text:
        raise FilterInputError(f"{field.label}: give some text")
    folded_text = fold_case_and_diacritics(text=trimmed_text)
    folded_labels_and_choices = [
        (fold_case_and_diacritics(text=choice.label), choice)
        for choice in field.choices
    ]
    first_choice_by_folded_label: dict[str, FilterChoice] = {}
    for folded_label, choice in folded_labels_and_choices:
        first_choice_by_folded_label.setdefault(folded_label, choice)
    exact_choice = first_choice_by_folded_label.get(folded_text)
    if exact_choice is not None:
        return choice_filter_value(field=field, choice=exact_choice)
    containing = [
        choice
        for folded_label, choice in folded_labels_and_choices
        if folded_text in folded_label
    ]
    if len(containing) == 1:
        return choice_filter_value(field=field, choice=containing[0])
    if containing:
        labels = ", ".join(choice.label for choice in containing[:MAX_SUGGESTIONS])
        raise FilterInputError(f"{field.label}: several options match: {labels}")
    no_match = f"{field.label}: no option matches {trimmed_text!r}"
    near_misses = difflib.get_close_matches(
        folded_text,
        list(first_choice_by_folded_label),
        n=MAX_SUGGESTIONS,
        cutoff=SUGGESTION_CUTOFF,
    )
    if not near_misses:
        raise FilterInputError(no_match)
    labels = ", ".join(
        first_choice_by_folded_label[near_miss].label for near_miss in near_misses
    )
    raise FilterInputError(f"{no_match}; did you mean: {labels}")


def filter_line(*, filter_value: FilterValue) -> str:
    return f"{filter_value.label}: {filter_value.display}"


def filter_lines(*, target: ScanTarget) -> tuple[str, ...]:
    return tuple(
        filter_line(filter_value=filter_value) for filter_value in target.filters
    )


def filters_log_text(*, target: ScanTarget) -> str:
    lines = filter_lines(target=target)
    return f"[{'; '.join(lines)}]" if lines else "none"


def search_log_text(*, target: ScanTarget) -> str:
    return repr(target.search) if target.search else "none"


def fold_case_and_diacritics(*, text: str) -> str:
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


def parse_range_side(*, field: FilterField, text: str) -> RangeSide | None:
    """None for an empty side; choices rank by their order, since their values are ids."""
    if not text:
        return None
    if field.kind == FilterKind.RANGE_CHOICE:
        choice = find_offered_choice(field=field, choice_value=text)
        return RangeSide(
            sent=choice.value, shown=choice.label, rank=field.choices.index(choice)
        )
    number = parse_whole_number(field=field, text=text)
    return RangeSide(sent=str(number), shown=str(number), rank=number)


def parse_whole_number(*, field: FilterField, text: str) -> int:
    if WHOLE_NUMBER.fullmatch(text) is None:
        raise FilterInputError(f"{field.label}: whole numbers only")
    return int(text)


def find_offered_choice(*, field: FilterField, choice_value: str) -> FilterChoice:
    for choice in field.choices:
        if choice.value == choice_value:
            return choice
    raise FilterInputError(f"{field.label}: {choice_value!r} is not one of the options")


def choice_filter_value(*, field: FilterField, choice: FilterChoice) -> FilterValue:
    return FilterValue(
        key=field.key, label=field.label, value=choice.value, display=choice.label
    )
