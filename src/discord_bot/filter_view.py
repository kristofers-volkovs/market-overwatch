"""The one-at-a-time filter message: pick a field, set its value, repeat, then confirm."""

import logging
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, Protocol, assert_never

import discord

from src.app import (
    ErrorService,
    FilterForm,
    FilterInputError,
    build_choice_value,
    build_matched_choice_value,
    build_range_value,
    build_text_value,
    filter_line,
)
from src.discord_bot.callback_button import CallbackButton
from src.discord_bot.error_reply import answer_unexpected_error
from src.discord_bot.formatting import (
    MAX_MESSAGE_LENGTH,
    link_without_preview,
    shorten,
)
from src.products import FilterField, FilterKind, FilterValue

logger = logging.getLogger(__name__)

MAX_SELECT_OPTIONS = 25
FILTER_PROMPT_TIMEOUT_SECONDS = 900.0
MAX_OPTION_LABEL_LENGTH = 100
MAX_BUTTON_LABEL_LENGTH = 80
MAX_MODAL_TITLE_LENGTH = 45
MAX_INPUT_LABEL_LENGTH = 45
MAX_PLACEHOLDER_LENGTH = 150
# 25 lines of this length plus the heading stay under Discord's 2000 characters.
MAX_FILTER_LINE_LENGTH = 70


class SubmitFilters(Protocol):
    """Runs the command with the chosen filters; returns the reply text, also when it fails."""

    def __call__(self, *, filters: tuple[FilterValue, ...]) -> Awaitable[str]: ...


class FilterPrompt(discord.ui.View):
    """Ephemeral filter message; confirming edits it into the reply of `submit_filters`."""

    def __init__(
        self,
        *,
        form: FilterForm,
        confirm_label: str,
        submit_filters: SubmitFilters,
        already_confirmed_reply: str,
        error_service: ErrorService,
        pages: int | None = None,
    ) -> None:
        super().__init__(timeout=FILTER_PROMPT_TIMEOUT_SECONDS)
        self.__error_service = error_service
        self.__target_url = form.target_url
        self.__pages = pages
        self.__submit_filters = submit_filters
        self.__already_confirmed_reply = already_confirmed_reply
        # Insertion order; setting a field again keeps its place.
        self.__chosen: dict[str, FilterValue] = {}
        self.__confirmed = False
        if len(form.fields) > MAX_SELECT_OPTIONS:
            logger.warning(
                "Filter form of %s has %d fields, offering the first %d",
                form.target_url,
                len(form.fields),
                MAX_SELECT_OPTIONS,
            )
        if form.fields:
            self.add_item(
                AddFilterSelect(prompt=self, fields=form.fields[:MAX_SELECT_OPTIONS])
            )
        self.add_item(CallbackButton(label="Clear", on_click=self.clear))
        self.add_item(
            CallbackButton(
                label=shorten(text=confirm_label, limit=MAX_BUTTON_LABEL_LENGTH),
                on_click=self.confirm,
                style=discord.ButtonStyle.primary,
            )
        )
        self.add_item(CallbackButton(label="Cancel", on_click=self.cancel))

    async def interaction_check(
        self, interaction: discord.Interaction[discord.Client], /
    ) -> bool:
        """Once confirmed, every further press only gets told so."""
        if self.__confirmed:
            await interaction.response.send_message(
                self.__already_confirmed_reply, ephemeral=True
            )
        return not self.__confirmed

    async def on_error(
        self,
        interaction: discord.Interaction[discord.Client],
        error: Exception,
        _item: discord.ui.Item[Any],
        /,
    ) -> None:
        await self.answer_error(interaction=interaction, error=error)

    async def answer_error(
        self, *, interaction: discord.Interaction[discord.Client], error: Exception
    ) -> None:
        """Also for the modals and pickers opened from here."""
        await answer_unexpected_error(
            interaction=interaction, error=error, error_service=self.__error_service
        )

    @property
    def chosen(self) -> tuple[FilterValue, ...]:
        return tuple(self.__chosen.values())

    def render(self) -> str:
        target_url = link_without_preview(url=self.__target_url)
        heading = f"Filters for {target_url}"
        if self.__pages is not None:
            heading = f"{heading}, {self.__pages} page(s)"
        if not self.__chosen:
            return f"{heading}\nNo filters yet."
        lines = [
            "  "
            + shorten(
                text=filter_line(filter_value=filter_value),
                limit=MAX_FILTER_LINE_LENGTH,
            )
            for filter_value in self.__chosen.values()
        ]
        return "\n".join([heading, *lines])

    async def open_field_input(
        self, *, interaction: discord.Interaction[discord.Client], field: FilterField
    ) -> None:
        match field.kind:
            case FilterKind.RANGE_TEXT:
                await interaction.response.send_modal(
                    RangeModal(prompt=self, field=field)
                )
            case FilterKind.TEXT:
                await interaction.response.send_modal(
                    TextModal(prompt=self, field=field)
                )
            case FilterKind.CHOICE if len(field.choices) > MAX_SELECT_OPTIONS:
                await interaction.response.send_modal(
                    TextModal(prompt=self, field=field)
                )
            case FilterKind.CHOICE:
                await interaction.response.edit_message(
                    view=ChoicePicker(prompt=self, field=field)
                )
            case FilterKind.RANGE_CHOICE:
                await interaction.response.edit_message(
                    view=RangeChoicePicker(prompt=self, field=field)
                )
            case _:
                assert_never(field.kind)

    async def range_submitted(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        field: FilterField,
        minimum: str,
        maximum: str,
    ) -> None:
        await self.__store_or_reject(
            interaction=interaction,
            build=partial(
                build_range_value, field=field, minimum=minimum, maximum=maximum
            ),
        )

    async def text_submitted(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        field: FilterField,
        text: str,
    ) -> None:
        """A `text` field's value, or text naming an option of a long `choice` field."""
        build_value = (
            build_text_value
            if field.kind == FilterKind.TEXT
            else build_matched_choice_value
        )
        await self.__store_or_reject(
            interaction=interaction, build=partial(build_value, field=field, text=text)
        )

    async def choice_picked(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        field: FilterField,
        choice_value: str,
    ) -> None:
        await self.__store_or_reject(
            interaction=interaction,
            build=partial(build_choice_value, field=field, choice_value=choice_value),
        )

    async def show_filters(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        """Redraw the message; also what Back in a picker does."""
        if await self.interaction_check(interaction):
            await interaction.response.edit_message(content=self.render(), view=self)

    async def clear(self, *, interaction: discord.Interaction[discord.Client]) -> None:
        self.__chosen.clear()
        await self.show_filters(interaction=interaction)

    async def confirm(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        self.__confirmed = True
        reply = await self.__submit_filters(filters=self.chosen)
        await interaction.response.edit_message(
            content=reply, view=None, suppress_embeds=True
        )
        # Not before: discord.py leaves a press on a stopped view without an answer.
        self.stop()

    async def cancel(self, *, interaction: discord.Interaction[discord.Client]) -> None:
        self.stop()
        await interaction.response.edit_message(content="Cancelled.", view=None)

    async def __store_or_reject(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        build: Callable[[], FilterValue],
    ) -> None:
        """Store the built filter and redraw; a FilterInputError is an ephemeral reply instead."""
        # A modal or picker opened before confirming answers here, not through this view.
        if not await self.interaction_check(interaction):
            return
        try:
            filter_value = build()
        except FilterInputError as error:
            # The error repeats what was typed, up to 4000 characters.
            await interaction.response.send_message(
                shorten(text=error.msg, limit=MAX_MESSAGE_LENGTH), ephemeral=True
            )
            return
        self.__chosen[filter_value.key] = filter_value
        await self.show_filters(interaction=interaction)


async def submit_or_prompt_for_filters(
    *,
    interaction: discord.Interaction[discord.Client],
    form: FilterForm,
    confirm_label: str,
    submit_filters: SubmitFilters,
    already_confirmed_reply: str,
    error_service: ErrorService,
    pages: int | None = None,
) -> None:
    """Submit at once when the form has no fields, else edit the deferred reply into the filter message."""
    if not form.fields:
        await interaction.edit_original_response(
            content=await submit_filters(filters=())
        )
        return
    prompt = FilterPrompt(
        form=form,
        pages=pages,
        confirm_label=confirm_label,
        submit_filters=submit_filters,
        already_confirmed_reply=already_confirmed_reply,
        error_service=error_service,
    )
    await interaction.edit_original_response(content=prompt.render(), view=prompt)


class AddFilterSelect(discord.ui.Select[discord.ui.View]):
    def __init__(
        self, *, prompt: FilterPrompt, fields: tuple[FilterField, ...]
    ) -> None:
        super().__init__(
            placeholder="Add filter",
            options=[
                discord.SelectOption(
                    label=shorten(text=field.label, limit=MAX_OPTION_LABEL_LENGTH),
                    value=field.key,
                )
                for field in fields
            ],
        )
        self.__prompt = prompt
        self.__fields_by_key = {field.key: field for field in fields}

    async def callback(self, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__prompt.open_field_input(
            interaction=interaction, field=self.__fields_by_key[self.values[0]]
        )


class FieldModal(discord.ui.Modal):
    """A window for one field's value, opened from the filter message."""

    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(
            title=shorten(text=field.label, limit=MAX_MODAL_TITLE_LENGTH),
            timeout=prompt.timeout,
        )
        self.__prompt = prompt

    async def on_error(
        self,
        interaction: discord.Interaction[discord.Client],
        error: Exception,
        _item: discord.ui.Item[Any] | None = None,
        /,
    ) -> None:
        await self.__prompt.answer_error(interaction=interaction, error=error)


class RangeModal(FieldModal):
    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(prompt=prompt, field=field)
        self.__prompt = prompt
        self.__field = field
        self.__minimum: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(
            label="Minimum", required=False
        )
        self.__maximum: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(
            label="Maximum", required=False
        )
        self.add_item(self.__minimum)
        self.add_item(self.__maximum)

    async def on_submit(
        self, interaction: discord.Interaction[discord.Client], /
    ) -> None:
        await self.__prompt.range_submitted(
            interaction=interaction,
            field=self.__field,
            minimum=self.__minimum.value,
            maximum=self.__maximum.value,
        )


class TextModal(FieldModal):
    """One input: a `text` field's value or part of a long `choice` field's option."""

    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(prompt=prompt, field=field)
        self.__prompt = prompt
        self.__field = field
        self.__text: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(
            label=shorten(text=field.label, limit=MAX_INPUT_LABEL_LENGTH)
        )
        self.add_item(self.__text)

    async def on_submit(
        self, interaction: discord.Interaction[discord.Client], /
    ) -> None:
        await self.__prompt.text_submitted(
            interaction=interaction, field=self.__field, text=self.__text.value
        )


class FieldPicker(discord.ui.View):
    """Dropdowns for one field's value, in place of the filter message."""

    def __init__(self, *, prompt: FilterPrompt) -> None:
        super().__init__(timeout=prompt.timeout)
        self.__prompt = prompt

    async def on_error(
        self,
        interaction: discord.Interaction[discord.Client],
        error: Exception,
        _item: discord.ui.Item[Any],
        /,
    ) -> None:
        await self.__prompt.answer_error(interaction=interaction, error=error)


class ChoicePicker(FieldPicker):
    """A dropdown of a small `choice` field's options that applies on pick, with Back."""

    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(prompt=prompt)
        self.add_item(ChoiceSelect(prompt=prompt, field=field))
        self.add_item(CallbackButton(label="Back", on_click=prompt.show_filters))


class ChoiceSelect(discord.ui.Select[discord.ui.View]):
    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(
            placeholder=shorten(text=field.label, limit=MAX_PLACEHOLDER_LENGTH),
            options=choice_options(field=field),
        )
        self.__prompt = prompt
        self.__field = field

    async def callback(self, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__prompt.choice_picked(
            interaction=interaction, field=self.__field, choice_value=self.values[0]
        )


class RangeChoicePicker(FieldPicker):
    """Minimum and maximum dropdowns of a `range_choice` field, applied on Set, with Back."""

    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(prompt=prompt)
        self.__prompt = prompt
        self.__field = field
        if len(field.choices) > MAX_SELECT_OPTIONS:
            logger.warning(
                "Filter %s has %d options, offering the first %d",
                field.label,
                len(field.choices),
                MAX_SELECT_OPTIONS,
            )
        self.__minimum = RangeSideSelect(
            placeholder=f"{field.label}: minimum", field=field
        )
        self.__maximum = RangeSideSelect(
            placeholder=f"{field.label}: maximum", field=field
        )
        self.add_item(self.__minimum)
        self.add_item(self.__maximum)
        self.add_item(
            CallbackButton(
                label="Set",
                on_click=self.__submit_picked_range,
                style=discord.ButtonStyle.primary,
            )
        )
        self.add_item(CallbackButton(label="Back", on_click=prompt.show_filters))

    async def __submit_picked_range(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        await self.__prompt.range_submitted(
            interaction=interaction,
            field=self.__field,
            minimum=self.__minimum.picked,
            maximum=self.__maximum.picked,
        )


class RangeSideSelect(discord.ui.Select[discord.ui.View]):
    """One side of a choice range; picking only acknowledges, Set reads `picked`."""

    def __init__(self, *, placeholder: str, field: FilterField) -> None:
        super().__init__(
            placeholder=shorten(text=placeholder, limit=MAX_PLACEHOLDER_LENGTH),
            options=choice_options(field=field),
            min_values=0,
        )

    @property
    def picked(self) -> str:
        """The picked option's value, empty when none is picked."""
        return self.values[0] if self.values else ""

    async def callback(self, interaction: discord.Interaction[discord.Client]) -> None:
        await interaction.response.defer()


def choice_options(*, field: FilterField) -> list[discord.SelectOption]:
    return [
        discord.SelectOption(
            label=shorten(text=choice.label, limit=MAX_OPTION_LABEL_LENGTH),
            value=choice.value,
        )
        for choice in field.choices[:MAX_SELECT_OPTIONS]
    ]
