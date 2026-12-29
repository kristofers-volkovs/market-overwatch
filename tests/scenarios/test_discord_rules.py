from typing import Any

import pytest

from scenarios.discord_contract import REFUSED_MESSAGES
from scenarios.harness.discord.rules import (
    CHANNEL_MESSAGE_FLAGS,
    DEFERRED_REPLY_FLAGS,
    EDIT_FLAGS,
    IS_COMPONENTS_V2,
    IS_VOICE_MESSAGE,
    REPLY_FLAGS,
    SUBCOMMAND,
    SUBCOMMAND_GROUP,
    DiscordRefusal,
    check_commands,
    check_flags,
    check_message,
    check_modal,
)
from scenarios.harness.errors import ScenarioHarnessError

STRING_OPTION = 3


def button(number: int = 0, **changes: Any) -> dict[str, Any]:
    return {
        "type": 2,
        "style": 2,
        "label": f"button {number}",
        "custom_id": f"button-{number}",
    } | changes


def select(*, options: list[dict[str, Any]], **changes: Any) -> dict[str, Any]:
    return {"type": 3, "custom_id": "select", "options": options} | changes


def select_options(count: int) -> list[dict[str, Any]]:
    return [
        {"label": f"label {number}", "value": f"value {number}"}
        for number in range(count)
    ]


def text_input(number: int = 0, **changes: Any) -> dict[str, Any]:
    return {
        "type": 4,
        "style": 1,
        "label": f"input {number}",
        "custom_id": f"input-{number}",
    } | changes


def row(*components: dict[str, Any]) -> dict[str, Any]:
    return {"type": 1, "components": list(components)}


def message(*rows: dict[str, Any]) -> dict[str, Any]:
    return {"content": "text", "components": list(rows)}


def modal(*inputs: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {
        "custom_id": "modal",
        "title": "Price",
        "components": [row(component) for component in inputs],
    } | changes


def command(**changes: Any) -> dict[str, Any]:
    return {"type": 1, "name": "scrape", "description": "Scrape a page."} | changes


def option(name: str = "url", **changes: Any) -> dict[str, Any]:
    return {"type": STRING_OPTION, "name": name, "description": "An option."} | changes


def field_error(*, code: str, text: str) -> dict[str, Any]:
    return {"_errors": [{"code": code, "message": text}]}


def too_long(limit: int) -> dict[str, Any]:
    return field_error(
        code="BASE_TYPE_MAX_LENGTH", text=f"Must be {limit} or fewer in length."
    )


def bad_length(high: int) -> dict[str, Any]:
    return field_error(
        code="BASE_TYPE_BAD_LENGTH", text=f"Must be between 1 and {high} in length."
    )


def in_component(
    error: dict[str, Any], *, row_index: int = 0, index: int = 0
) -> dict[str, Any]:
    """The error at one component of one row."""
    return {
        "components": {str(row_index): {"components": {str(index): error}}},
    }


def invalid_form(errors: dict[str, Any]) -> dict[str, Any]:
    return {"code": 50035, "message": "Invalid Form Body", "errors": errors}


EMPTY_MESSAGE = {"code": 50006, "message": "Cannot send an empty message"}

# What Discord answers to each of REFUSED_MESSAGES.
REFUSAL_BODIES = {
    "content over 2000": invalid_form({"content": too_long(2000)}),
    "more than 5 rows": invalid_form({"components": too_long(5)}),
    "0 components in a row": invalid_form(
        {"components": {"0": {"components": bad_length(5)}}}
    ),
    "more than 5 components in a row": invalid_form(
        {"components": {"0": {"components": bad_length(5)}}}
    ),
    "button label over 80": invalid_form(in_component({"label": too_long(80)})),
    "empty custom id": invalid_form(in_component({"custom_id": bad_length(100)})),
    "custom id over 100": invalid_form(in_component({"custom_id": bad_length(100)})),
    "custom id used twice": invalid_form(
        in_component(
            {
                "custom_id": field_error(
                    code="COMPONENT_CUSTOM_ID_DUPLICATED",
                    text="Component custom id cannot be duplicated",
                )
            },
            row_index=1,
            index=1,
        )
    ),
    "0 options": invalid_form(in_component({"options": bad_length(25)})),
    "more than 25 options": invalid_form(in_component({"options": bad_length(25)})),
    "select placeholder over 150": invalid_form(
        in_component({"placeholder": too_long(150)})
    ),
    "empty option label": invalid_form(
        in_component({"options": {"0": {"label": bad_length(100)}}})
    ),
    "option label over 100": invalid_form(
        in_component({"options": {"0": {"label": bad_length(100)}}})
    ),
    "empty option value": invalid_form(
        in_component({"options": {"0": {"value": bad_length(100)}}})
    ),
    "option value over 100": invalid_form(
        in_component({"options": {"0": {"value": bad_length(100)}}})
    ),
    "option value used twice": invalid_form(
        in_component(
            {
                "options": {
                    "1": field_error(
                        code="COMPONENT_OPTION_VALUE_DUPLICATED",
                        text="The specified option value is already used",
                    )
                }
            }
        )
    ),
    "empty message": EMPTY_MESSAGE,
    "only whitespace": EMPTY_MESSAGE,
}


@pytest.mark.parametrize("rule", REFUSED_MESSAGES)
def test_refuses_as_discord_does(rule: str) -> None:
    with pytest.raises(DiscordRefusal) as refused:
        check_message(payload=REFUSED_MESSAGES[rule])
    assert refused.value.status == 400
    assert refused.value.body == REFUSAL_BODIES[rule]


def test_every_known_refusal_is_among_the_refused_messages() -> None:
    assert REFUSAL_BODIES.keys() == REFUSED_MESSAGES.keys()


def test_lists_every_field_error() -> None:
    payload = {
        "content": "x" * 2001,
        "components": [
            row(button(1, label="x" * 81), button(2, custom_id="")),
            row(select(options=select_options(26), placeholder="x" * 151)),
        ],
    }
    with pytest.raises(DiscordRefusal) as refused:
        check_message(payload=payload)
    assert refused.value.body["errors"] == {
        "content": too_long(2000),
        "components": {
            "0": {
                "components": {
                    "0": {"label": too_long(80)},
                    "1": {"custom_id": bad_length(100)},
                }
            },
            "1": {
                "components": {
                    "0": {"placeholder": too_long(150), "options": bad_length(25)}
                }
            },
        },
    }


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"content": "x" * 2000}, id="content"),
        pytest.param(
            message(
                *(
                    row(
                        *(
                            button(
                                custom_id=f"{row_number}-{number}".ljust(100, "x"),
                                label="x" * 80,
                            )
                            for number in range(5)
                        )
                    )
                    for row_number in range(5)
                )
            ),
            id="buttons",
        ),
        pytest.param(
            message(
                row(
                    select(
                        options=[
                            {
                                "label": "x" * 100,
                                "value": f"{number}".ljust(100, "x"),
                                "description": "x" * 100,
                            }
                            for number in range(25)
                        ],
                        placeholder="x" * 150,
                        max_values=25,
                    )
                )
            ),
            id="select",
        ),
    ],
)
def test_accepts_the_limits(payload: dict[str, Any]) -> None:
    check_message(payload=payload)


def test_file_without_content_is_accepted() -> None:
    check_message(payload={}, filenames=["ads.csv"])


def test_components_without_content_are_accepted() -> None:
    check_message(payload={"components": [row(button())]})


def test_refusal_of_a_nested_body_names_the_field_it_is_in() -> None:
    with pytest.raises(DiscordRefusal) as refused:
        check_message(payload={"content": "x" * 2001})
    assert refused.value.under("data").body == invalid_form(
        {"data": {"content": too_long(2000)}}
    )
    with pytest.raises(DiscordRefusal) as empty:
        check_message(payload={})
    assert empty.value.under("data").body == EMPTY_MESSAGE


@pytest.mark.parametrize(
    "components",
    [
        pytest.param([{"type": 17, "components": []}], id="container"),
        pytest.param([button()], id="button outside a row"),
        pytest.param([row({"type": 17})], id="container in a row"),
        pytest.param([row(text_input())], id="text input in a message"),
    ],
)
def test_unknown_component_type_is_a_harness_error(
    components: list[dict[str, Any]],
) -> None:
    with pytest.raises(ScenarioHarnessError, match="component type"):
        check_message(
            payload={"content": "text", "components": components},
        )


@pytest.mark.parametrize(
    ("component_row", "rule"),
    [
        pytest.param(
            row(select(options=select_options(1)), button()),
            "shares its row",
            id="select beside a button",
        ),
        pytest.param(
            row(select(options=[select_options(1)[0] | {"description": "x" * 101}])),
            "description",
            id="option description over 100",
        ),
        pytest.param(
            row(select(options=select_options(1), max_values=26)),
            "max_values",
            id="max_values over 25",
        ),
    ],
)
def test_rule_whose_answer_is_unknown_is_a_harness_error(
    component_row: dict[str, Any], rule: str
) -> None:
    with pytest.raises(ScenarioHarnessError, match=rule):
        check_message(payload=message(component_row))


def test_button_without_custom_id() -> None:
    without_custom_id = button()
    del without_custom_id["custom_id"]
    with pytest.raises(ScenarioHarnessError, match="custom_id"):
        check_message(payload=message(row(without_custom_id)))


def refused_modal(data: dict[str, Any]) -> dict[str, Any]:
    """The body Discord refuses the modal with."""
    with pytest.raises(DiscordRefusal) as refused:
        check_modal(data=data)
    assert refused.value.status == 400
    return refused.value.body


def test_modal_at_the_limits_is_accepted() -> None:
    inputs = (
        text_input(
            custom_id=f"{number}".ljust(100, "x"),
            label="x" * 45,
            placeholder="x" * 100,
            value="x" * 4000,
            max_length=4000,
        )
        for number in range(5)
    )
    check_modal(data=modal(*inputs, title="x" * 45, custom_id="x" * 100))


@pytest.mark.parametrize("title", ["", "x" * 46])
def test_modal_title_over_45(title: str) -> None:
    assert refused_modal(modal(text_input(), title=title)) == invalid_form(
        {"title": bad_length(45)}
    )


def test_modal_custom_id_over_100() -> None:
    assert refused_modal(modal(text_input(), custom_id="x" * 101)) == invalid_form(
        {"custom_id": bad_length(100)}
    )


@pytest.mark.parametrize("label", ["", "x" * 46])
def test_modal_input_label_over_45(label: str) -> None:
    data = modal(text_input(1), text_input(2, label=label))
    assert refused_modal(data) == invalid_form(
        in_component({"label": bad_length(45)}, row_index=1)
    )


def test_modal_input_placeholder_over_100() -> None:
    assert refused_modal(modal(text_input(placeholder="x" * 101))) == invalid_form(
        in_component({"placeholder": too_long(100)})
    )


@pytest.mark.parametrize(
    ("too_large", "rule"),
    [
        pytest.param({"value": "x" * 4001}, "value is at most 4000", id="value"),
        pytest.param(
            {"max_length": 4001}, "max_length is at most 4000", id="max_length"
        ),
    ],
)
def test_modal_input_text_over_4000(too_large: dict[str, Any], rule: str) -> None:
    with pytest.raises(ScenarioHarnessError, match=rule):
        check_modal(data=modal(text_input() | too_large))


@pytest.mark.parametrize("count", [0, 6])
def test_modal_with_no_or_six_components(count: int) -> None:
    with pytest.raises(ScenarioHarnessError, match="1 to 5 components"):
        check_modal(data=modal(*(text_input(number) for number in range(count))))


@pytest.mark.parametrize(
    ("allowed", "accepted"),
    [
        pytest.param(CHANNEL_MESSAGE_FLAGS, {4, 4096, 32768}, id="message"),
        pytest.param(REPLY_FLAGS, {4, 64, 4096, 32768}, id="reply"),
        pytest.param(DEFERRED_REPLY_FLAGS, {64}, id="deferred reply"),
        pytest.param(EDIT_FLAGS, {4, 32768}, id="edit"),
    ],
)
def test_flags(allowed: int, accepted: set[int]) -> None:
    check_flags(flags=0, allowed=allowed)
    check_flags(flags=sum(accepted), allowed=allowed)
    for flag in (1 << bit for bit in range(16)):
        if flag in accepted:
            check_flags(flags=flag, allowed=allowed)
        else:
            with pytest.raises(ScenarioHarnessError, match="flags"):
                check_flags(flags=flag, allowed=allowed)


def test_a_voice_message_is_not_supported_by_the_look_alike() -> None:
    assert CHANNEL_MESSAGE_FLAGS & IS_VOICE_MESSAGE
    with pytest.raises(ScenarioHarnessError, match="not supported by the look-alike"):
        check_flags(flags=IS_VOICE_MESSAGE | 4, allowed=CHANNEL_MESSAGE_FLAGS)


def layout(*components: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {"flags": IS_COMPONENTS_V2, "components": list(components)} | changes


def text_display(content: str = "text") -> dict[str, Any]:
    return {"type": 10, "content": content}


def container(*components: dict[str, Any]) -> dict[str, Any]:
    return {"type": 17, "components": list(components)}


def test_a_layout_of_texts_separators_and_buttons() -> None:
    check_message(
        payload=layout(
            text_display(), container(text_display(), {"type": 14}, row(button()))
        ),
    )


def file_component(url: str = "attachment://trace.txt") -> dict[str, Any]:
    return {"type": 13, "file": {"url": url}, "spoiler": False}


def test_a_layout_that_shows_its_file() -> None:
    check_message(
        payload=layout(container(text_display(), file_component())),
        filenames=["trace.txt"],
    )


@pytest.mark.parametrize(
    ("payload", "filenames", "match"),
    [
        (layout(file_component()), [], "shows the files .*trace.txt.* are attached"),
        (layout(text_display()), ["trace.txt"], r"shows the files \[\]"),
        (layout(file_component("https://x.lv/a.txt")), ["a.txt"], "an attachment, not"),
    ],
    ids=["not attached", "not shown", "a link"],
)
def test_a_layouts_files_are_those_its_components_name(
    payload: dict[str, Any], filenames: list[str], match: str
) -> None:
    with pytest.raises(ScenarioHarnessError, match=match):
        check_message(payload=payload, filenames=filenames)


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        (layout(text_display(), content="text"), "no content"),
        (layout(), "at least one component"),
        (layout(container(*[text_display()] * 40)), "components is at most 40"),
        (layout(*[text_display("x" * 2001)] * 2), "texts is at most 4000"),
        (layout(container(container(text_display()))), "unknown component type"),
        (layout(container()), "at least one component"),
        (layout(row(button(1)), container(row(button(1)))), "a row Discord refuses"),
    ],
    ids=[
        "content",
        "empty",
        "components",
        "texts",
        "nested containers",
        "empty container",
        "custom id",
    ],
)
def test_a_broken_layout(payload: dict[str, Any], match: str) -> None:
    with pytest.raises(ScenarioHarnessError, match=match):
        check_message(payload=payload)


@pytest.mark.parametrize(
    ("broken", "rule"),
    [
        pytest.param(command(name=""), "1 to 32", id="no name"),
        pytest.param(command(name="x" * 33), "1 to 32", id="name over 32"),
        pytest.param(command(name="Scrape"), "lower case", id="upper case"),
        pytest.param(command(name="scrape it"), "spaces", id="space in name"),
        pytest.param(command(description=""), "1 to 100", id="no description"),
        pytest.param(
            command(description="x" * 101), "1 to 100", id="description over 100"
        ),
        pytest.param(
            command(options=[option(f"option-{number}") for number in range(26)]),
            "25 options",
            id="26 options",
        ),
        pytest.param(
            command(options=[option("url"), option("url")]),
            "unique",
            id="option name used twice",
        ),
        pytest.param(
            command(options=[option("a"), option("b", required=True)]),
            "required",
            id="required option last",
        ),
        pytest.param(
            command(options=[option("Url")]), "lower case", id="option in upper case"
        ),
        pytest.param(
            command(options=[option(description="x" * 101)]),
            "1 to 100",
            id="option description over 100",
        ),
        pytest.param(
            command(
                options=[option("add", type=SUBCOMMAND, options=[option("Url")])],
            ),
            "lower case",
            id="subcommand's option in upper case",
        ),
        pytest.param(
            command(
                options=[
                    option(
                        "add",
                        type=SUBCOMMAND,
                        options=[option("url", type=SUBCOMMAND)],
                    )
                ]
            ),
            "nested",
            id="subcommand in a subcommand",
        ),
        pytest.param(
            command(
                options=[
                    option(
                        "outer",
                        type=SUBCOMMAND_GROUP,
                        options=[option("inner", type=SUBCOMMAND_GROUP)],
                    )
                ]
            ),
            "only subcommands",
            id="group in a group",
        ),
        pytest.param(
            command(
                options=[option("group", type=SUBCOMMAND_GROUP, options=[option()])]
            ),
            "only subcommands",
            id="plain option in a group",
        ),
        pytest.param({"type": 1, "description": "x"}, "name is", id="name left out"),
        pytest.param(
            {"type": 1, "name": "x"}, "description is", id="description left out"
        ),
        pytest.param(
            command(options=[{"type": STRING_OPTION, "description": "x"}]),
            "name is",
            id="option name left out",
        ),
        pytest.param(
            command(options=[{"type": STRING_OPTION, "name": "x"}]),
            "description is",
            id="option description left out",
        ),
    ],
)
def test_command_limits(broken: dict[str, Any], rule: str) -> None:
    with pytest.raises(ScenarioHarnessError, match=rule):
        check_commands(commands=[command(name="ping"), broken])


def test_accepts_commands_at_the_limits() -> None:
    subcommands = [
        option(
            f"subcommand-{number}",
            type=SUBCOMMAND,
            options=[option("a", required=True), option("b", required=False)],
        )
        for number in range(24)
    ]
    group = option(
        "group", type=SUBCOMMAND_GROUP, options=[option("add", type=SUBCOMMAND)]
    )
    check_commands(
        commands=[
            command(name="x" * 32, description="x" * 100),
            command(options=[*subcommands, group]),
        ]
    )


def test_command_characters_are_counted_in_all() -> None:
    def command_of(*, option_description: str) -> dict[str, Any]:
        # 100 + 100 + 39 * 200 characters with an option description of 99.
        choices = [{"name": "x" * 100, "value": "x" * 100} for _ in range(39)]
        only_option = option("o", description=option_description, choices=choices)
        return command(name="x" * 10, description="x" * 90, options=[only_option])

    check_commands(commands=[command_of(option_description="x" * 99)])
    with pytest.raises(ScenarioHarnessError, match="8000 characters"):
        check_commands(commands=[command_of(option_description="x" * 100)])


def test_unknown_command_type_is_a_harness_error() -> None:
    with pytest.raises(ScenarioHarnessError, match="command type 2"):
        check_commands(commands=[command(type=2, description="")])
