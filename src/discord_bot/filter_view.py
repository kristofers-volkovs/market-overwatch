"""The one-at-a-time filter message: pick a field, set its value, repeat, then confirm."""

import logging
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Protocol, assert_never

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

MAX_SELECT_OPTIONS = 25
FILTER_PROMPT_TIMEOUT_SECONDS = 900.0
MAX_OPTION_LABEL_LENGTH = 100
MAX_BUTTON_LABEL_LENGTH = 80
MAX_MODAL_TITLE_LENGTH = 45
MAX_INPUT_LABEL_LENGTH = 45
MAX_PLACEHOLDER_LENGTH = 150
# 25 lines of this length plus the heading stay under Discord's 2000 characters.
MAX_FILTER_LINE_LENGTH = 70


class ConfirmFilters(Protocol):
    def __call__(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        filters: tuple[FilterValue, ...],
    ) -> Awaitable[None]: ...


class ConfirmReply(Protocol):
    def __call__(self, *, filters: tuple[FilterValue, ...]) -> Awaitable[str]: ...


class OnClick(Protocol):
    def __call__(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> Awaitable[None]: ...


class FilterPrompt(discord.ui.View):
    """Ephemeral filter message; `on_confirm` gets the chosen filters and answers the interaction."""

    def __init__(
        self,
        *,
        form: FilterForm,
        confirm_label: str,
        on_confirm: ConfirmFilters,
        pages: int | None = None,
        already_confirmed_reply: str = "Already started.",
    ) -> None:
        super().__init__(timeout=FILTER_PROMPT_TIMEOUT_SECONDS)
        self.__target_url = form.target_url
        self.__pages = pages
        self.__on_confirm = on_confirm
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

    async def field_picked(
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
        await self.__store_or_reject(
            interaction=interaction,
            build=partial(typed_filter_value, field=field, text=text),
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

    async def back(self, *, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__redraw(interaction=interaction)

    async def clear(self, *, interaction: discord.Interaction[discord.Client]) -> None:
        self.__chosen.clear()
        await self.__redraw(interaction=interaction)

    async def confirm(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        if self.__confirmed:
            await interaction.response.send_message(
                self.__already_confirmed_reply, ephemeral=True
            )
            return
        self.__confirmed = True
        for child in self.children:
            if isinstance(child, discord.ui.Select | discord.ui.Button):
                child.disabled = True
        self.stop()
        await self.__on_confirm(interaction=interaction, filters=self.chosen)

    async def cancel(self, *, interaction: discord.Interaction[discord.Client]) -> None:
        self.stop()
        await interaction.response.edit_message(content="Cancelled.", view=None)

    async def __store_or_reject(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        build: Callable[[], FilterValue | str],
    ) -> None:
        """Store the built filter and redraw; a FilterInputError or returned text is an ephemeral reply instead."""
        try:
            built = build()
        except FilterInputError as error:
            built = error.msg
        if isinstance(built, str):
            await interaction.response.send_message(built, ephemeral=True)
            return
        self.__chosen[built.key] = built
        await self.__redraw(interaction=interaction)

    async def __redraw(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        await interaction.response.edit_message(content=self.render(), view=self)


async def confirm_or_prompt_for_filters(
    *,
    interaction: discord.Interaction[discord.Client],
    form: FilterForm,
    confirm_label: str,
    confirm_reply: ConfirmReply,
    pages: int | None = None,
    already_confirmed_reply: str = "Already started.",
) -> None:
    """Edit the deferred reply into `confirm_reply`'s text when the form has no fields, else into the filter message."""
    if not form.fields:
        await interaction.edit_original_response(
            content=await confirm_reply(filters=())
        )
        return

    async def confirm_with_filters(
        *,
        interaction: discord.Interaction[discord.Client],
        filters: tuple[FilterValue, ...],
    ) -> None:
        reply = await confirm_reply(filters=filters)
        await interaction.response.edit_message(
            content=reply, view=None, suppress_embeds=True
        )

    prompt = FilterPrompt(
        form=form,
        pages=pages,
        confirm_label=confirm_label,
        on_confirm=confirm_with_filters,
        already_confirmed_reply=already_confirmed_reply,
    )
    await interaction.edit_original_response(content=prompt.render(), view=prompt)


def typed_filter_value(*, field: FilterField, text: str) -> FilterValue | str:
    """A `text` field's value, or the long `choice` field's one option the text matches; else the reply why not."""
    if field.kind == FilterKind.TEXT:
        return build_text_value(field=field, text=text)
    match = match_choice(field=field, text=text)
    if match.filter_value is None:
        return no_single_match_reply(field=field, text=text, match=match)
    return match.filter_value


def no_single_match_reply(*, field: FilterField, text: str, match: ChoiceMatch) -> str:
    no_match = f"{field.label}: no option matches {text.strip()!r}"
    if not match.suggestions:
        return no_match
    suggestions = ", ".join(match.suggestions)
    if match.suggestions_are_near_misses:
        return f"{no_match}; did you mean: {suggestions}"
    return f"{field.label}: several options match: {suggestions}"


class CallbackButton(discord.ui.Button[discord.ui.View]):
    def __init__(
        self,
        *,
        label: str,
        on_click: OnClick,
        style: discord.ButtonStyle = discord.ButtonStyle.secondary,
        row: int | None = None,
    ) -> None:
        super().__init__(label=label, style=style, row=row)
        self.__on_click = on_click

    async def callback(self, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__on_click(interaction=interaction)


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
        await self.__prompt.field_picked(
            interaction=interaction, field=self.__fields_by_key[self.values[0]]
        )


class RangeModal(discord.ui.Modal):
    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(
            title=shorten(text=field.label, limit=MAX_MODAL_TITLE_LENGTH),
            timeout=prompt.timeout,
        )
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


class TextModal(discord.ui.Modal):
    """One input: a `text` field's value or part of a long `choice` field's option."""

    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(
            title=shorten(text=field.label, limit=MAX_MODAL_TITLE_LENGTH),
            timeout=prompt.timeout,
        )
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


class ChoicePicker(discord.ui.View):
    """A dropdown of a small `choice` field's options that applies on pick, with Back."""

    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(timeout=prompt.timeout)
        self.add_item(ChoiceSelect(prompt=prompt, field=field))
        self.add_item(CallbackButton(label="Back", on_click=prompt.back))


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


class RangeChoicePicker(discord.ui.View):
    """Minimum and maximum dropdowns of a `range_choice` field, applied on Set, with Back."""

    def __init__(self, *, prompt: FilterPrompt, field: FilterField) -> None:
        super().__init__(timeout=prompt.timeout)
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
        self.add_item(CallbackButton(label="Back", on_click=prompt.back))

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
