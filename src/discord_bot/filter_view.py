"""The one-at-a-time filter message: pick a field, set its value, repeat, then confirm."""

import logging
from collections.abc import Awaitable, Callable
from typing import Protocol

import discord

from src.app import (
    ChoiceMatch,
    FilterForm,
    FilterInputError,
    build_choice_value,
    build_range_value,
    build_text_value,
    filter_line,
    match_choice,
)
from src.discord_bot.formatting import link_without_preview, shorten
from src.products import FilterField, FilterKind, FilterValue

logger = logging.getLogger(__name__)

type ConfirmFilters = Callable[
    [discord.Interaction[discord.Client], tuple[FilterValue, ...]], Awaitable[None]
]

MAX_SELECT_OPTIONS = 25
FILTER_PROMPT_TIMEOUT_SECONDS = 900.0
MAX_OPTION_LABEL_LENGTH = 100
MAX_BUTTON_LABEL_LENGTH = 80
MAX_MODAL_TITLE_LENGTH = 45
MAX_INPUT_LABEL_LENGTH = 45
MAX_PLACEHOLDER_LENGTH = 150
# 25 lines of this length plus the heading stay under Discord's 2000 characters.
MAX_FILTER_LINE_LENGTH = 70


class FilterPrompt(discord.ui.View):
    """Ephemeral filter message; `on_confirm` gets the chosen filters and answers the interaction."""

    def __init__(
        self,
        *,
        form: FilterForm,
        pages: int,
        confirm_label: str,
        on_confirm: ConfirmFilters,
    ) -> None:
        super().__init__(timeout=FILTER_PROMPT_TIMEOUT_SECONDS)
        self.__form = form
        self.__pages = pages
        self.__on_confirm = on_confirm
        self.__fields_by_key = {field.key: field for field in form.fields}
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
        self.add_item(ActionButton(label="Clear", action=self.clear))
        self.add_item(
            ActionButton(
                label=shorten(text=confirm_label, limit=MAX_BUTTON_LABEL_LENGTH),
                action=self.confirm,
                style=discord.ButtonStyle.primary,
            )
        )
        self.add_item(ActionButton(label="Cancel", action=self.cancel))

    @property
    def chosen(self) -> tuple[FilterValue, ...]:
        return tuple(self.__chosen.values())

    def render(self) -> str:
        target_url = link_without_preview(url=self.__form.target_url)
        heading = f"Filters for {target_url}, {self.__pages} page(s)"
        if not self.__chosen:
            return f"{heading}\nNo filters yet."
        lines = [
            "  " + shorten(text=filter_line(value=value), limit=MAX_FILTER_LINE_LENGTH)
            for value in self.__chosen.values()
        ]
        return "\n".join([heading, *lines])

    async def field_picked(
        self, *, interaction: discord.Interaction[discord.Client], key: str
    ) -> None:
        field = self.__fields_by_key[key]
        if field.kind == FilterKind.RANGE_TEXT:
            await interaction.response.send_modal(RangeModal(prompt=self, field=field))
        elif field.kind == FilterKind.TEXT or (
            field.kind == FilterKind.CHOICE and len(field.choices) > MAX_SELECT_OPTIONS
        ):
            await interaction.response.send_modal(TextModal(prompt=self, field=field))
        elif field.kind == FilterKind.CHOICE:
            await interaction.response.edit_message(
                view=ChoicePicker(prompt=self, field=field)
            )
        else:
            await interaction.response.edit_message(
                view=RangeChoicePicker(prompt=self, field=field)
            )

    async def range_submitted(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        key: str,
        minimum: str,
        maximum: str,
    ) -> None:
        field = self.__fields_by_key[key]
        try:
            value = build_range_value(field=field, minimum=minimum, maximum=maximum)
        except FilterInputError as error:
            await interaction.response.send_message(error.msg, ephemeral=True)
            return
        await self.__set(interaction=interaction, value=value)

    async def text_submitted(
        self, *, interaction: discord.Interaction[discord.Client], key: str, text: str
    ) -> None:
        """A `text` field's value, or typed text matched against a long `choice` field."""
        field = self.__fields_by_key[key]
        try:
            if field.kind == FilterKind.TEXT:
                value = build_text_value(field=field, text=text)
            else:
                match = match_choice(field=field, text=text)
                if match.choice is None:
                    await interaction.response.send_message(
                        no_single_match_reply(field=field, text=text, match=match),
                        ephemeral=True,
                    )
                    return
                value = build_choice_value(field=field, value=match.choice.value)
        except FilterInputError as error:
            await interaction.response.send_message(error.msg, ephemeral=True)
            return
        await self.__set(interaction=interaction, value=value)

    async def choice_picked(
        self, *, interaction: discord.Interaction[discord.Client], key: str, value: str
    ) -> None:
        field = self.__fields_by_key[key]
        try:
            filter_value = build_choice_value(field=field, value=value)
        except FilterInputError as error:
            await interaction.response.send_message(error.msg, ephemeral=True)
            return
        await self.__set(interaction=interaction, value=filter_value)

    async def back(self, *, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__redraw(interaction=interaction)

    async def clear(self, *, interaction: discord.Interaction[discord.Client]) -> None:
        self.__chosen.clear()
        await self.__redraw(interaction=interaction)

    async def confirm(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        if self.__confirmed:
            await interaction.response.send_message("Already started.", ephemeral=True)
            return
        self.__confirmed = True
        for child in self.children:
            if isinstance(child, discord.ui.Select | discord.ui.Button):
                child.disabled = True
        self.stop()
        await self.__on_confirm(interaction, self.chosen)

    async def cancel(self, *, interaction: discord.Interaction[discord.Client]) -> None:
        self.stop()
        await interaction.response.edit_message(content="Cancelled.", view=None)

    async def __set(
        self, *, interaction: discord.Interaction[discord.Client], value: FilterValue
    ) -> None:
        self.__chosen[value.key] = value
        await self.__redraw(interaction=interaction)

    async def __redraw(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        await interaction.response.edit_message(content=self.render(), view=self)


def no_single_match_reply(*, field: FilterField, text: str, match: ChoiceMatch) -> str:
    no_match = f"{field.label}: no option matches {text.strip()!r}"
    if not match.suggestions:
        return no_match
    suggestions = ", ".join(match.suggestions)
    if match.near_misses:
        return f"{no_match}; did you mean: {suggestions}"
    return f"{field.label}: several options match: {suggestions}"


class InteractionAction(Protocol):
    def __call__(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> Awaitable[None]: ...


class ActionButton(discord.ui.Button[discord.ui.View]):
    def __init__(
        self,
        *,
        label: str,
        action: InteractionAction,
        style: discord.ButtonStyle = discord.ButtonStyle.secondary,
    ) -> None:
        super().__init__(label=label, style=style)
        self.__action = action

    async def callback(self, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__action(interaction=interaction)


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

    async def callback(self, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__prompt.field_picked(interaction=interaction, key=self.values[0])


class RangeModal(discord.ui.Modal):
    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(
            title=shorten(text=field.label, limit=MAX_MODAL_TITLE_LENGTH),
            timeout=prompt.timeout,
        )
        self.__prompt = prompt
        self.__key = field.key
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
            key=self.__key,
            minimum=self.__minimum.value,
            maximum=self.__maximum.value,
        )


class TextModal(discord.ui.Modal):
    """One input: a `text` field's value or part of a long `choice` field's option."""

    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(
            title=shorten(text=field.label, limit=MAX_MODAL_TITLE_LENGTH),
            timeout=prompt.timeout,
        )
        self.__prompt = prompt
        self.__key = field.key
        self.__text: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(
            label=shorten(text=field.label, limit=MAX_INPUT_LABEL_LENGTH)
        )
        self.add_item(self.__text)

    async def on_submit(
        self, interaction: discord.Interaction[discord.Client], /
    ) -> None:
        await self.__prompt.text_submitted(
            interaction=interaction, key=self.__key, text=self.__text.value
        )


class ChoicePicker(discord.ui.View):
    """A dropdown of a small `choice` field's options that applies on pick, with Back."""

    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(timeout=prompt.timeout)
        self.add_item(ChoiceSelect(prompt=prompt, field=field))
        self.add_item(ActionButton(label="Back", action=prompt.back))


class ChoiceSelect(discord.ui.Select[discord.ui.View]):
    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(
            placeholder=shorten(text=field.label, limit=MAX_PLACEHOLDER_LENGTH),
            options=choice_options(field=field),
        )
        self.__prompt = prompt
        self.__key = field.key

    async def callback(self, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__prompt.choice_picked(
            interaction=interaction, key=self.__key, value=self.values[0]
        )


class RangeChoicePicker(discord.ui.View):
    """Minimum and maximum dropdowns of a `range_choice` field, applied on Set, with Back."""

    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(timeout=prompt.timeout)
        self.__prompt = prompt
        self.__key = field.key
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
            ActionButton(
                label="Set", action=self.__set, style=discord.ButtonStyle.primary
            )
        )
        self.add_item(ActionButton(label="Back", action=prompt.back))

    async def __set(self, *, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__prompt.range_submitted(
            interaction=interaction,
            key=self.__key,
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
