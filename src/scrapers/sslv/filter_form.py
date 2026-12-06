"""ss.lv category filter form to filter fields, POST data and echo checks."""

import re
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict
from selectolax.lexbor import LexborHTMLParser, LexborNode

from src.products import FilterChoice, FilterField, FilterKind, FilterValue
from src.scrapers.sslv.exceptions import SslvError

# Filter controls by name, wherever they sit in the form (sslv_site.md "Category Filters").
FILTER_NAME = re.compile(r"(?P<key>(?:topt|opt)\[\d+\])(?:\[(?P<side>min|max)\])?")
LABEL_CONTAINER_CLASSES = frozenset({"filter_name", "filter_opt_dv"})
MINIMUM_SIDE = "min"
MAXIMUM_SIDE = "max"
RANGE_KINDS = frozenset({FilterKind.RANGE_TEXT, FilterKind.RANGE_CHOICE})
CHOICE_KINDS = frozenset({FilterKind.RANGE_CHOICE, FilterKind.CHOICE})


class ParsedFilterForm(BaseModel):
    """Filter fields of a category page, and every POST name's echoed value in page order."""

    model_config = ConfigDict(frozen=True)

    fields: tuple[FilterField, ...]
    echoed_values: dict[str, str]


class FormControl(BaseModel):
    """One named filter control: an input or a select."""

    model_config = ConfigDict(frozen=True)

    name: str
    key: str
    side: str | None
    is_select: bool
    label: str
    choices: tuple[FilterChoice, ...]
    echoed: str


def parse_filter_form(*, html: str, page_url: str) -> ParsedFilterForm:
    """Read the filter controls of `#filter_frm`; raise SslvError when the page has no form."""
    form = LexborHTMLParser(html).css_first("#filter_frm")
    if form is None:
        raise SslvError("no filter form", url=page_url, retryable=False)
    controls = [
        control
        for node in form.css("input, select")
        if (control := read_control(node=node)) is not None
    ]
    controls_by_key: dict[str, list[FormControl]] = {}
    for control in controls:
        controls_by_key.setdefault(control.key, []).append(control)
    return ParsedFilterForm(
        fields=tuple(
            build_field(key=key, controls=key_controls, page_url=page_url)
            for key, key_controls in controls_by_key.items()
        ),
        echoed_values={control.name: control.echoed for control in controls},
    )


def read_control(*, node: LexborNode) -> FormControl | None:
    """A named filter control, or None for any other input or select."""
    name = node.attributes.get("name") or ""
    name_match = FILTER_NAME.fullmatch(name)
    if name_match is None:
        return None
    is_select = node.tag == "select"
    if is_select:
        options = node.css("option")
        selected = [option for option in options if "selected" in option.attributes]
        echoed = option_value(option=selected[0]) if selected else ""
    else:
        options = []
        echoed = node.attributes.get("value") or ""
    return FormControl(
        name=name,
        key=name_match.group("key"),
        side=name_match.group("side"),
        is_select=is_select,
        label=control_label(node=node),
        # The empty option means "not set", not a choice.
        choices=tuple(
            FilterChoice(value=value, label=option.text(strip=True))
            for option in options
            if (value := option_value(option=option))
        ),
        echoed=echoed,
    )


def control_label(*, node: LexborNode) -> str:
    """The text before the `<br>` of the control's label cell, without the colon."""
    container = node.parent
    while container is not None and not LABEL_CONTAINER_CLASSES.intersection(
        (container.attributes.get("class") or "").split()
    ):
        container = container.parent
    if container is None:
        return ""
    texts: list[str] = []
    for child in container.iter(include_text=True):
        if child.tag == "br":
            break
        texts.append(child.text(deep=True))
    return "".join(texts).strip().removesuffix(":").strip()


def option_value(*, option: LexborNode) -> str:
    return option.attributes.get("value") or ""


def build_field(
    *, key: str, controls: Sequence[FormControl], page_url: str
) -> FilterField:
    """A min/max pair is a range, a lone control a single field; any other shape fails."""
    sides = [control.side for control in controls]
    selects = {control.is_select for control in controls}
    if sides == [MINIMUM_SIDE, MAXIMUM_SIDE] and len(selects) == 1:
        if controls[0].choices != controls[1].choices:
            raise SslvError(
                f"filter {key} has different minimum and maximum choices",
                url=page_url,
                retryable=False,
            )
        kind = FilterKind.RANGE_CHOICE if selects == {True} else FilterKind.RANGE_TEXT
    elif sides == [None]:
        kind = FilterKind.CHOICE if controls[0].is_select else FilterKind.TEXT
    else:
        raise SslvError(
            f"filter {key} has an unknown shape", url=page_url, retryable=False
        )
    return FilterField(
        key=key, label=controls[0].label, kind=kind, choices=controls[0].choices
    )


def filter_post_data(
    *, form: ParsedFilterForm, filters: Sequence[FilterValue], page_url: str
) -> dict[str, str]:
    """Every form name, empty unless a filter sets it; raise SslvError on a filter the form cannot take."""
    post_data = dict.fromkeys(form.echoed_values, "")
    fields_by_key = {field.key: field for field in form.fields}
    for filter_value in filters:
        field = fields_by_key.get(filter_value.key)
        if field is None:
            raise SslvError(
                f"the form has no filter {filter_value.key}",
                url=page_url,
                retryable=False,
            )
        post_data.update(
            post_values_for_filter(
                field=field, filter_value=filter_value, page_url=page_url
            )
        )
    return post_data


def post_values_for_filter(
    *, field: FilterField, filter_value: FilterValue, page_url: str
) -> dict[str, str]:
    """The POST names and values one filter sets, by its field's kind."""
    if field.kind in RANGE_KINDS:
        if filter_value.value is not None:
            raise SslvError(
                f"filter {field.key} takes a minimum or maximum, not a value",
                url=page_url,
                retryable=False,
            )
        values_by_name = {
            f"{field.key}[{side}]": bound
            for side, bound in (
                (MINIMUM_SIDE, filter_value.minimum),
                (MAXIMUM_SIDE, filter_value.maximum),
            )
            if bound is not None
        }
    else:
        has_bound = filter_value.minimum is not None or filter_value.maximum is not None
        if filter_value.value is None or has_bound:
            raise SslvError(
                f"filter {field.key} takes a value, not a minimum or maximum",
                url=page_url,
                retryable=False,
            )
        values_by_name = {field.key: filter_value.value}
    # An empty value posts "", which echoes back as "" and filters nothing.
    if not all(value.strip() for value in values_by_name.values()):
        raise SslvError(
            f"filter {field.key} has an empty minimum, maximum or value",
            url=page_url,
            retryable=False,
        )
    if field.kind in CHOICE_KINDS:
        offered = {choice.value for choice in field.choices}
        if not offered.issuperset(values_by_name.values()):
            raise SslvError(
                f"filter {field.key} does not offer {sorted(values_by_name.values())}",
                url=page_url,
                retryable=False,
            )
    return values_by_name


def filter_echo_mismatches(
    *, posted: dict[str, str], echoed: dict[str, str]
) -> list[str]:
    """Posted names whose echoed value differs or is missing, compared after strip()."""
    return [
        name
        for name, value in posted.items()
        if name not in echoed or echoed[name].strip() != value.strip()
    ]
