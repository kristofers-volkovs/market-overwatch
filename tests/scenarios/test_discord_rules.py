from typing import Any

import pytest

from scenarios.harness.discord.rules import (
    CHANNEL_MESSAGE_FLAGS,
    DEFERRED_REPLY_FLAGS,
    EDIT_FLAGS,
    REPLY_FLAGS,
    DiscordRefusal,
    check_commands,
    check_flags,
    check_message,
    check_modal,
)
from scenarios.harness.errors import ScenarioHarnessError

SUBCOMMAND = 1
SUBCOMMAND_GROUP = 2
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


@pytest.mark.parametrize(
    ("payload", "body"),
    [
        pytest.param(
            {"content": "x" * 2001},
            invalid_form({"content": too_long(2000)}),
            id="content over 2000",
        ),
        pytest.param(
            message(*(row(button(number)) for number in range(6))),
            invalid_form({"components": too_long(5)}),
            id="6 rows",
        ),
        pytest.param(
            message(row()),
            invalid_form({"components": {"0": {"components": bad_length(5)}}}),
            id="0 components in a row",
        ),
        pytest.param(
            message(row(*(button(number) for number in range(6)))),
            invalid_form({"components": {"0": {"components": bad_length(5)}}}),
            id="6 components in a row",
        ),
        pytest.param(
            message(row(button(label="x" * 81))),
            invalid_form(in_component({"label": too_long(80)})),
            id="button label over 80",
        ),
        pytest.param(
            message(row(button(custom_id="x" * 101))),
            invalid_form(in_component({"custom_id": bad_length(100)})),
            id="custom id over 100",
        ),
        pytest.param(
            message(row(button(1)), row(button(2), button(1))),
            invalid_form(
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
            id="custom id used twice",
        ),
        pytest.param(
            message(row(select(options=[]))),
            invalid_form(in_component({"options": bad_length(25)})),
            id="0 options",
        ),
        pytest.param(
            message(row(select(options=select_options(26)))),
            invalid_form(in_component({"options": bad_length(25)})),
            id="26 options",
        ),
        pytest.param(
            message(row(select(options=select_options(1), placeholder="x" * 151))),
            invalid_form(in_component({"placeholder": too_long(150)})),
            id="select placeholder over 150",
        ),
        pytest.param(
            message(row(select(options=[{"label": "x" * 101, "value": "a"}]))),
            invalid_form(
                in_component({"options": {"0": {"label": bad_length(100)}}}),
            ),
            id="option label over 100",
        ),
        pytest.param(
            message(
                row(
                    select(
                        options=[
                            {"label": "first", "value": "same"},
                            {"label": "second", "value": "same"},
                        ]
                    )
                )
            ),
            invalid_form(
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
            id="option value used twice",
        ),
        pytest.param({"content": ""}, EMPTY_MESSAGE, id="empty"),
        pytest.param({"content": " \n "}, EMPTY_MESSAGE, id="only whitespace"),
    ],
)
def test_refuses_as_discord_does(payload: dict[str, Any], body: dict[str, Any]) -> None:
    with pytest.raises(DiscordRefusal) as refused:
        check_message(payload=payload, has_files=False)
    assert refused.value.status == 400
    assert refused.value.body == body


def test_lists_every_field_error() -> None:
    payload = {
        "content": "x" * 2001,
        "components": [
            row(button(1, label="x" * 81), button(2, custom_id="")),
            row(select(options=select_options(26), placeholder="x" * 151)),
        ],
    }
    with pytest.raises(DiscordRefusal) as refused:
        check_message(payload=payload, has_files=False)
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
    check_message(payload=payload, has_files=False)


def test_file_without_content_is_accepted() -> None:
    check_message(payload={}, has_files=True)


def test_components_without_content_are_accepted() -> None:
    check_message(payload={"components": [row(button())]}, has_files=False)


def test_refusal_of_a_nested_body_names_the_field_it_is_in() -> None:
    with pytest.raises(DiscordRefusal) as refused:
        check_message(payload={"content": "x" * 2001}, has_files=False)
    assert refused.value.under("data").body == invalid_form(
        {"data": {"content": too_long(2000)}}
    )
    with pytest.raises(DiscordRefusal) as empty:
        check_message(payload={}, has_files=False)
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
            has_files=False,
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
        check_message(payload=message(component_row), has_files=False)


def test_button_without_custom_id() -> None:
    without_custom_id = button()
    del without_custom_id["custom_id"]
    with pytest.raises(ScenarioHarnessError, match="custom_id"):
        check_message(payload=message(row(without_custom_id)), has_files=False)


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
        {"data": {"title": bad_length(45)}}
    )


def test_modal_custom_id_over_100() -> None:
    assert refused_modal(modal(text_input(), custom_id="x" * 101)) == invalid_form(
        {"data": {"custom_id": bad_length(100)}}
    )


@pytest.mark.parametrize("label", ["", "x" * 46])
def test_modal_input_label_over_45(label: str) -> None:
    data = modal(text_input(1), text_input(2, label=label))
    assert refused_modal(data) == invalid_form(
        {"data": in_component({"label": bad_length(45)}, row_index=1)}
    )


def test_modal_input_placeholder_over_100() -> None:
    assert refused_modal(modal(text_input(placeholder="x" * 101))) == invalid_form(
        {"data": in_component({"placeholder": too_long(100)})}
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
        pytest.param(CHANNEL_MESSAGE_FLAGS, {4, 4096}, id="message"),
        pytest.param(REPLY_FLAGS, {4, 64, 4096}, id="reply"),
        pytest.param(DEFERRED_REPLY_FLAGS, {64}, id="deferred reply"),
        pytest.param(EDIT_FLAGS, {4}, id="edit"),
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


@pytest.mark.parametrize(
    ("flag", "allowed"),
    [
        pytest.param(8192, CHANNEL_MESSAGE_FLAGS, id="voice message"),
        pytest.param(32768, REPLY_FLAGS, id="components v2"),
        pytest.param(32768, EDIT_FLAGS, id="components v2 on an edit"),
    ],
)
def test_flags_discord_allows_but_the_look_alike_does_not_support(
    flag: int, allowed: int
) -> None:
    assert allowed & flag
    with pytest.raises(ScenarioHarnessError, match="not supported by the look-alike"):
        check_flags(flags=flag | 4, allowed=allowed)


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
