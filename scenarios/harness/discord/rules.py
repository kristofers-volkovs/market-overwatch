"""What Discord refuses, and how it answers.

A broken rule whose answer is known raises `DiscordRefusal`; one whose answer is not
known raises `ScenarioHarnessError` naming the rule. Each group of rules names its
source; documentation pages are under docs.discord.com/developers, read 2026-12-24.
"""

from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from typing import Any

from scenarios.harness.errors import ScenarioHarnessError

# Error bodies as Discord nests them: field name or list index -> errors below it.
type FieldErrors = dict[str, Any]

BAD_REQUEST = 400
INVALID_FORM_BODY = 50035
EMPTY_MESSAGE = 50006

ACTION_ROW = 1
BUTTON = 2
STRING_SELECT = 3
TEXT_INPUT = 4
TEXT_DISPLAY = 10
FILE = 13
SEPARATOR = 14
CONTAINER = 17

# Documented: interactions/receiving-and-responding (Interaction Type, Callback Type)
COMMAND_INTERACTION = 2
COMPONENT_INTERACTION = 3
MODAL_INTERACTION = 5
SEND_MESSAGE = 4
DEFER_MESSAGE = 5
DEFER_UPDATE = 6
UPDATE_MESSAGE = 7
OPEN_MODAL = 9
CALLBACK_TYPES = (
    SEND_MESSAGE,
    DEFER_MESSAGE,
    DEFER_UPDATE,
    UPDATE_MESSAGE,
    OPEN_MODAL,
)
# Documented: interactions/receiving-and-responding, for the first reply.
REPLY_DEADLINE_SECONDS = 3.0
# Documented: interactions/receiving-and-responding, which type answers what.
ALLOWED_CALLBACKS = {
    COMMAND_INTERACTION: (SEND_MESSAGE, DEFER_MESSAGE, OPEN_MODAL),
    COMPONENT_INTERACTION: CALLBACK_TYPES,
    MODAL_INTERACTION: (SEND_MESSAGE, DEFER_MESSAGE, DEFER_UPDATE, UPDATE_MESSAGE),
}

# Documented: resources/message (Create Message, Message Flags)
SUPPRESS_EMBEDS = 1 << 2
SUPPRESS_NOTIFICATIONS = 1 << 12
IS_VOICE_MESSAGE = 1 << 13
IS_COMPONENTS_V2 = 1 << 15
CHANNEL_MESSAGE_FLAGS = (
    SUPPRESS_EMBEDS | SUPPRESS_NOTIFICATIONS | IS_VOICE_MESSAGE | IS_COMPONENTS_V2
)
# Documented: interactions/receiving-and-responding (Interaction Callback Data)
EPHEMERAL = 1 << 6
REPLY_FLAGS = CHANNEL_MESSAGE_FLAGS | EPHEMERAL
DEFERRED_REPLY_FLAGS = EPHEMERAL
# Documented: resources/message (Message Flags); "thinking", set by Discord alone.
LOADING = 1 << 7
# Documented: resources/message (Edit Message); flags the message already has may be
# sent again, and of all flags only SUPPRESS_EMBEDS can be taken away.
EDIT_FLAGS = SUPPRESS_EMBEDS | IS_COMPONENTS_V2
# Allowed by Discord, but they bring rules of their own that are not written here.
UNSUPPORTED_FLAGS = IS_VOICE_MESSAGE

# Documented: resources/message
MAX_CONTENT_LENGTH = 2000
# Documented: components/reference
MAX_ROWS = 5
MAX_ROW_COMPONENTS = 5
MAX_CUSTOM_ID_LENGTH = 100
# Documented: components/reference, for a message with the flag IS_COMPONENTS_V2.
MAX_LAYOUT_COMPONENTS = 40
MAX_LAYOUT_TEXT_LENGTH = 4000
ATTACHMENT_PREFIX = "attachment://"
MAX_BUTTON_LABEL_LENGTH = 80
MAX_SELECT_OPTIONS = 25
MAX_SELECT_PLACEHOLDER_LENGTH = 150
MAX_SELECT_VALUES = 25
MAX_OPTION_TEXT_LENGTH = 100
MAX_INPUT_PLACEHOLDER_LENGTH = 100
MAX_INPUT_TEXT_LENGTH = 4000
# Documented: components/reference, for the Label component that replaces an input's label
MAX_INPUT_LABEL_LENGTH = 45
# Documented: interactions/receiving-and-responding
MAX_MODAL_TITLE_LENGTH = 45
MAX_MODAL_COMPONENTS = 5

# Documented: interactions/application-commands
CHAT_INPUT_COMMAND = 1
SUBCOMMAND = 1
SUBCOMMAND_GROUP = 2
MAX_COMMAND_NAME_LENGTH = 32
MAX_COMMAND_DESCRIPTION_LENGTH = 100
MAX_COMMAND_OPTIONS = 25
MAX_COMMAND_CHARACTERS = 8000


class DiscordRefusal(Exception):
    """A request Discord refuses, with the status and JSON body it answers."""

    def __init__(
        self,
        *,
        status: int,
        code: int,
        message: str,
        errors: FieldErrors | None = None,
    ) -> None:
        self.status = status
        self.body: dict[str, Any] = {"code": code, "message": message}
        if errors:
            self.body["errors"] = errors
        super().__init__(f"{status} {self.body}")

    def under(self, field: str) -> DiscordRefusal:
        """The same refusal of a body that holds what was checked at `field`."""
        errors: FieldErrors | None = self.body.get("errors")
        return DiscordRefusal(
            status=self.status,
            code=self.body["code"],
            message=self.body["message"],
            errors={field: errors} if errors else None,
        )


def check_message(
    *, payload: Mapping[str, Any], filenames: Collection[str] = ()
) -> None:
    """Refuse a message as Discord does; every field error is listed at once.

    An edit is checked as the whole message it would leave.
    """
    if (payload.get("flags") or 0) & IS_COMPONENTS_V2:
        check_layout(payload=payload, filenames=filenames)
        return
    content = payload.get("content") or ""
    rows = payload.get("components") or []
    refuse_field_errors(
        errors=without_empty(
            {
                "content": max_length_errors(
                    length=len(content), limit=MAX_CONTENT_LENGTH
                ),
                "components": message_rows_errors(rows),
            }
        )
    )
    # Observed 2026-12-23: whitespace alone is empty.
    # Assumed: an edit that would leave an empty message is refused like a new one.
    has_body = bool(content.strip() or rows or filenames)
    if not has_body:
        raise DiscordRefusal(
            status=BAD_REQUEST,
            code=EMPTY_MESSAGE,
            message="Cannot send an empty message",
        )


def check_layout(*, payload: Mapping[str, Any], filenames: Collection[str]) -> None:
    """A message of components only; Discord's answers to a broken rule are unknown."""
    # Documented: components/using-message-components, components/reference
    # Assumed: components inside others count toward the limit.
    if payload.get("content"):
        raise ScenarioHarnessError("a layout has no content")
    components = payload.get("components") or []
    if not components:
        raise ScenarioHarnessError("a layout has at least one component")
    every_component = list(with_nested(components))
    require_at_most(
        name="the number of a layout's components",
        number=len(every_component),
        limit=MAX_LAYOUT_COMPONENTS,
    )
    require_at_most(
        name="the length of a layout's texts",
        number=sum(len(text) for text in layout_texts(every_component)),
        limit=MAX_LAYOUT_TEXT_LENGTH,
    )
    shown_files = {
        attached_filename(component)
        for component in every_component
        if component["type"] == FILE
    }
    if shown_files != set(filenames):
        # Documented: a layout shows only the files its components name.
        raise ScenarioHarnessError(
            f"the layout shows the files {sorted(shown_files)},"
            f" but {sorted(filenames)} are attached"
        )
    seen_custom_ids: set[str] = set()
    for component in components:
        is_container = component["type"] == CONTAINER
        parts = component["components"] if is_container else [component]
        if not parts:
            raise ScenarioHarnessError("a container has at least one component")
        for part in parts:
            require_component_type(
                component=part,
                known_types=[TEXT_DISPLAY, FILE, SEPARATOR, ACTION_ROW],
            )
            if part["type"] == ACTION_ROW and (
                errors := message_row_errors(row=part, seen_custom_ids=seen_custom_ids)
            ):
                raise ScenarioHarnessError(f"a row Discord refuses: {errors}")


def attached_filename(component: Mapping[str, Any]) -> str:
    """Documented: components/reference (File), only an attachment can be named."""
    url = required_text(source=component["file"], field="url")
    if not url.startswith(ATTACHMENT_PREFIX):
        raise ScenarioHarnessError(f"a file component names an attachment, not {url}")
    return url.removeprefix(ATTACHMENT_PREFIX)


def with_nested(
    components: Iterable[Mapping[str, Any]],
) -> Iterator[Mapping[str, Any]]:
    for component in components:
        yield component
        yield from with_nested(component.get("components") or [])


def layout_texts(every_component: Iterable[Mapping[str, Any]]) -> list[str]:
    """The texts of a layout, from top to bottom; `every_component` as `with_nested` gives."""
    return [
        required_text(source=component, field="content")
        for component in every_component
        if component["type"] == TEXT_DISPLAY
    ]


def check_callback_type(*, interaction_type: int, callback_type: int) -> None:
    """Discord's answer to a callback that is not allowed is unknown."""
    if callback_type not in CALLBACK_TYPES:
        raise ScenarioHarnessError(f"unknown callback type {callback_type}")
    if callback_type not in ALLOWED_CALLBACKS[interaction_type]:
        raise ScenarioHarnessError(
            f"callback type {callback_type} cannot answer"
            f" an interaction of type {interaction_type}"
        )


def check_modal(*, data: Mapping[str, Any]) -> None:
    """Refuse a modal, the `data` of a type 9 callback.

    `make discord-contract` cannot reach these rules: a modal needs a real interaction.
    """
    # Documented: interactions/receiving-and-responding, components/reference
    # Assumed: the error codes, and that a row holds one text input.
    rows = data.get("components") or []
    if not 1 <= len(rows) <= MAX_MODAL_COMPONENTS:
        raise ScenarioHarnessError(
            f"a modal has 1 to {MAX_MODAL_COMPONENTS} components, not {len(rows)}"
        )
    seen_custom_ids: set[str] = set()
    refuse_field_errors(
        errors=without_empty(
            {
                "custom_id": bad_length_errors(
                    length=len(required_text(source=data, field="custom_id")),
                    limit=MAX_CUSTOM_ID_LENGTH,
                ),
                "title": bad_length_errors(
                    length=len(required_text(source=data, field="title")),
                    limit=MAX_MODAL_TITLE_LENGTH,
                ),
                "components": by_index(
                    modal_row_errors(row=row, seen_custom_ids=seen_custom_ids)
                    for row in rows
                ),
            }
        )
    )


def check_flags(*, flags: int, allowed: int) -> None:
    """`allowed` is one of the `*_FLAGS` masks; Discord's answer to others is unknown."""
    if refused := flags & ~allowed:
        raise ScenarioHarnessError(
            f"message flags {refused} may not be set here (allowed: {allowed})"
        )
    if unsupported := flags & UNSUPPORTED_FLAGS:
        raise ScenarioHarnessError(
            f"message flags {unsupported} are not supported by the look-alike"
        )


def check_commands(*, commands: Sequence[Mapping[str, Any]]) -> None:
    """Check the commands of a sync; Discord's exact answers are unknown."""
    # Documented: interactions/application-commands
    for command in commands:
        name = required_text(source=command, field="name")
        command_type = command.get("type", CHAT_INPUT_COMMAND)
        if command_type != CHAT_INPUT_COMMAND:
            raise ScenarioHarnessError(f"unknown command type {command_type}: {name}")
        check_command_texts(item=command, path=name)
        check_command_options(
            parent=command,
            path=name,
            nestable_types=[SUBCOMMAND, SUBCOMMAND_GROUP],
        )
        # Localizations, of which only the longest counts, are left out: the bot has none.
        characters = command_characters(command)
        if characters > MAX_COMMAND_CHARACTERS:
            raise ScenarioHarnessError(
                f"command {name}: {characters} characters, more than the"
                f" {MAX_COMMAND_CHARACTERS} characters a command may have in all"
            )


def field_error(*, code: str, message: str) -> FieldErrors:
    return {"_errors": [{"code": code, "message": message}]}


# Observed 2026-12-23: which code a limit answers with. A text that may be empty gives
# BASE_TYPE_MAX_LENGTH, one that may not gives BASE_TYPE_BAD_LENGTH.
# Assumed: length is counted in code points.
def max_length_errors(*, length: int, limit: int) -> FieldErrors:
    if length <= limit:
        return {}
    return field_error(
        code="BASE_TYPE_MAX_LENGTH", message=f"Must be {limit} or fewer in length."
    )


def bad_length_errors(*, length: int, limit: int) -> FieldErrors:
    if 1 <= length <= limit:
        return {}
    return field_error(
        code="BASE_TYPE_BAD_LENGTH",
        message=f"Must be between 1 and {limit} in length.",
    )


def without_empty(errors: Mapping[str, FieldErrors]) -> FieldErrors:
    return {field: error for field, error in errors.items() if error}


def by_index(errors: Iterable[FieldErrors]) -> FieldErrors:
    return without_empty({str(index): error for index, error in enumerate(errors)})


def refuse_field_errors(*, errors: FieldErrors) -> None:
    if errors:
        raise DiscordRefusal(
            status=BAD_REQUEST,
            code=INVALID_FORM_BODY,
            message="Invalid Form Body",
            errors=errors,
        )


def required_text(*, source: Mapping[str, Any], field: str) -> str:
    """The field's text; Discord's answer when it is missing is unknown."""
    text = source.get(field)
    if not isinstance(text, str):
        raise ScenarioHarnessError(f"{field} is required: {dict(source)}")
    return text


def require_at_most(*, name: str, number: int, limit: int) -> None:
    """Hold a documented limit whose answer from Discord is unknown."""
    if number > limit:
        raise ScenarioHarnessError(f"{name} is at most {limit}, not {number}")


def require_component_type(
    *, component: Mapping[str, Any], known_types: Collection[int]
) -> None:
    if component.get("type") not in known_types:
        raise ScenarioHarnessError(f"unknown component type here: {dict(component)}")


# Documented: components/reference
# Observed 2026-12-23: the error codes, a row and a select needing one entry, option
# values not repeating.
# Assumed: a list of a wrong length is reported without the errors inside it.
def message_rows_errors(rows: Sequence[Mapping[str, Any]]) -> FieldErrors:
    seen_custom_ids: set[str] = set()
    errors = by_index(
        message_row_errors(row=row, seen_custom_ids=seen_custom_ids) for row in rows
    )
    return max_length_errors(length=len(rows), limit=MAX_ROWS) or errors


def message_row_errors(
    *, row: Mapping[str, Any], seen_custom_ids: set[str]
) -> FieldErrors:
    require_component_type(component=row, known_types=[ACTION_ROW])
    components = row.get("components") or []
    has_select = any(component.get("type") == STRING_SELECT for component in components)
    if has_select and len(components) > 1:
        raise ScenarioHarnessError("a select shares its row with nothing else")
    errors = by_index(
        message_component_errors(component=component, seen_custom_ids=seen_custom_ids)
        for component in components
    )
    return without_empty(
        {
            "components": bad_length_errors(
                length=len(components), limit=MAX_ROW_COMPONENTS
            )
            or errors
        }
    )


def message_component_errors(
    *, component: Mapping[str, Any], seen_custom_ids: set[str]
) -> FieldErrors:
    require_component_type(component=component, known_types=[BUTTON, STRING_SELECT])
    errors = {
        "custom_id": custom_id_errors(
            component=component, seen_custom_ids=seen_custom_ids
        )
    }
    if component["type"] == BUTTON:
        errors["label"] = max_length_errors(
            length=len(component.get("label") or ""), limit=MAX_BUTTON_LABEL_LENGTH
        )
    else:
        errors["placeholder"] = max_length_errors(
            length=len(component.get("placeholder") or ""),
            limit=MAX_SELECT_PLACEHOLDER_LENGTH,
        )
        errors["options"] = select_options_errors(component.get("options") or [])
        require_at_most(
            name="a select's max_values",
            number=component.get("max_values") or 0,
            limit=MAX_SELECT_VALUES,
        )
    return without_empty(errors)


def custom_id_errors(
    *, component: Mapping[str, Any], seen_custom_ids: set[str]
) -> FieldErrors:
    # Link and premium buttons, the only ones without a custom_id, are not supported.
    custom_id = required_text(source=component, field="custom_id")
    if custom_id in seen_custom_ids:
        return field_error(
            code="COMPONENT_CUSTOM_ID_DUPLICATED",
            message="Component custom id cannot be duplicated",
        )
    seen_custom_ids.add(custom_id)
    return bad_length_errors(length=len(custom_id), limit=MAX_CUSTOM_ID_LENGTH)


def select_options_errors(options: Sequence[Mapping[str, Any]]) -> FieldErrors:
    seen_values: set[str] = set()
    errors = by_index(
        select_option_errors(option=option, seen_values=seen_values)
        for option in options
    )
    return bad_length_errors(length=len(options), limit=MAX_SELECT_OPTIONS) or errors


def select_option_errors(
    *, option: Mapping[str, Any], seen_values: set[str]
) -> FieldErrors:
    label = required_text(source=option, field="label")
    value = required_text(source=option, field="value")
    if value in seen_values:
        return field_error(
            code="COMPONENT_OPTION_VALUE_DUPLICATED",
            message="The specified option value is already used",
        )
    seen_values.add(value)
    require_at_most(
        name="the length of a select option's description",
        number=len(option.get("description") or ""),
        limit=MAX_OPTION_TEXT_LENGTH,
    )
    # Observed 2026-12-24: an empty or over-long value answers as such a label does.
    return without_empty(
        {
            "label": bad_length_errors(length=len(label), limit=MAX_OPTION_TEXT_LENGTH),
            "value": bad_length_errors(length=len(value), limit=MAX_OPTION_TEXT_LENGTH),
        }
    )


def modal_row_errors(
    *, row: Mapping[str, Any], seen_custom_ids: set[str]
) -> FieldErrors:
    require_component_type(component=row, known_types=[ACTION_ROW])
    components = row.get("components") or []
    if len(components) != 1:
        raise ScenarioHarnessError(
            f"a modal row holds one text input, not {len(components)}"
        )
    [text_input] = components
    require_component_type(component=text_input, known_types=[TEXT_INPUT])
    require_at_most(
        name="the length of a text input's value",
        number=len(text_input.get("value") or ""),
        limit=MAX_INPUT_TEXT_LENGTH,
    )
    require_at_most(
        name="a text input's max_length",
        number=text_input.get("max_length") or 0,
        limit=MAX_INPUT_TEXT_LENGTH,
    )
    errors = without_empty(
        {
            "custom_id": custom_id_errors(
                component=text_input, seen_custom_ids=seen_custom_ids
            ),
            "label": bad_length_errors(
                length=len(required_text(source=text_input, field="label")),
                limit=MAX_INPUT_LABEL_LENGTH,
            ),
            "placeholder": max_length_errors(
                length=len(text_input.get("placeholder") or ""),
                limit=MAX_INPUT_PLACEHOLDER_LENGTH,
            ),
        }
    )
    return without_empty({"components": by_index([errors])})


# Documented: interactions/application-commands
def check_command_texts(*, item: Mapping[str, Any], path: str) -> None:
    """The name and description of a command or an option."""
    name = required_text(source=item, field="name")
    description = required_text(source=item, field="description")
    if not 1 <= len(name) <= MAX_COMMAND_NAME_LENGTH:
        raise ScenarioHarnessError(
            f"command {path}: a name has 1 to {MAX_COMMAND_NAME_LENGTH} characters"
        )
    if name != name.lower():
        raise ScenarioHarnessError(f"command {path}: a name is in lower case")
    if any(character.isspace() for character in name):
        raise ScenarioHarnessError(f"command {path}: a name has no spaces")
    if not 1 <= len(description) <= MAX_COMMAND_DESCRIPTION_LENGTH:
        raise ScenarioHarnessError(
            f"command {path}: a description has 1 to"
            f" {MAX_COMMAND_DESCRIPTION_LENGTH} characters"
        )


def check_command_options(
    *, parent: Mapping[str, Any], path: str, nestable_types: Collection[int]
) -> None:
    """`nestable_types`: which of subcommand and subcommand group the parent may hold."""
    options = parent.get("options") or []
    if len(options) > MAX_COMMAND_OPTIONS:
        raise ScenarioHarnessError(
            f"command {path}: at most {MAX_COMMAND_OPTIONS} options, not {len(options)}"
        )
    names = [required_text(source=option, field="name") for option in options]
    if len(set(names)) < len(names):
        raise ScenarioHarnessError(f"command {path}: option names are unique: {names}")
    required = [bool(option.get("required")) for option in options]
    if required != sorted(required, reverse=True):
        raise ScenarioHarnessError(f"command {path}: required options come first")
    for option in options:
        option_type = option["type"]
        option_path = f"{path} {option['name']}"
        check_command_texts(item=option, path=option_path)
        if (
            option_type in (SUBCOMMAND, SUBCOMMAND_GROUP)
            and option_type not in nestable_types
        ):
            raise ScenarioHarnessError(f"command {option_path}: nested too deep")
        if option_type == SUBCOMMAND_GROUP and any(
            nested["type"] != SUBCOMMAND for nested in option.get("options") or []
        ):
            raise ScenarioHarnessError(
                f"command {option_path}: a subcommand group holds only subcommands"
            )
        check_command_options(
            parent=option,
            path=option_path,
            nestable_types=[SUBCOMMAND] if option_type == SUBCOMMAND_GROUP else [],
        )


def command_characters(item: Mapping[str, Any]) -> int:
    """Characters of every name, description and choice value, options included."""
    return (
        len(item["name"])
        + len(item["description"])
        + sum(
            len(choice["name"]) + len(str(choice["value"]))
            for choice in item.get("choices") or []
        )
        + sum(command_characters(option) for option in item.get("options") or [])
    )
