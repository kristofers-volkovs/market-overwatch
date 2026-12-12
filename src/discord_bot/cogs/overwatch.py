"""/overwatch add and list: watched ss.lv targets, scanned into the database."""

import discord
from discord import app_commands
from discord.ext import commands

from src.app import DuplicateTargetError, OverwatchService, OverwatchTargetAdded
from src.configs import handle_error
from src.discord_bot.filter_view import FilterPrompt
from src.discord_bot.formatting import (
    FILTERS_NOT_APPLIED_MESSAGE,
    FILTERS_NOT_READ_MESSAGE,
    UNEXPECTED_ERROR_MESSAGE,
    link_without_preview,
    scrape_error_reply,
    search_and_filter_parts,
)
from src.discord_bot.overwatch_view import EMPTY_LIST_MESSAGE, OverwatchListView
from src.products import FilterValue

ADD_LABEL = "Add"
ALREADY_ADDED_MESSAGE = "Already added."
DUPLICATE_TARGET_MESSAGE = "That target is already watched."


def format_target_added(*, added: OverwatchTargetAdded) -> str:
    parts = [
        link_without_preview(url=added.target_url),
        *search_and_filter_parts(search=added.search, filter_lines=added.filter_lines),
    ]
    return (
        f"Target added: {', '.join(parts)}. A deep scan of up to {added.pages} pages"
        " is queued; its data will be under /overwatch list."
    )


def add_error_reply(
    *, error: Exception, url: str | None, filter_error_reply: str
) -> str:
    if isinstance(error, DuplicateTargetError):
        return DUPLICATE_TARGET_MESSAGE
    return scrape_error_reply(
        error=error, url=url, filter_error_reply=filter_error_reply
    )


class OverwatchCog(commands.Cog):
    overwatch = app_commands.Group(
        name="overwatch",
        description="Watch ss.lv categories and searches over time.",
    )

    def __init__(self, *, overwatch_service: OverwatchService) -> None:
        self.__overwatch_service = overwatch_service

    @overwatch.command(
        name="add",
        description="Watch an ss.lv category or search; a deep scan is queued at once.",
    )
    async def add_target(
        self,
        interaction: discord.Interaction[discord.Client],
        url: str | None = None,
        search: str | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            form = await self.__overwatch_service.describe_filters(
                url=url, search=search
            )
        except Exception as exc:
            await interaction.edit_original_response(
                content=add_error_reply(
                    error=exc, url=url, filter_error_reply=FILTERS_NOT_READ_MESSAGE
                )
            )
            return

        async def add_reply(*, filters: tuple[FilterValue, ...]) -> str:
            """Add the target; the confirmation, or the reply for why it was not added."""
            try:
                added = await self.__overwatch_service.add_target(
                    url=url, search=search, filters=filters
                )
            except Exception as exc:
                return add_error_reply(
                    error=exc, url=url, filter_error_reply=FILTERS_NOT_APPLIED_MESSAGE
                )
            return format_target_added(added=added)

        if not form.fields:
            await interaction.edit_original_response(
                content=await add_reply(filters=())
            )
            return

        async def add_with_filters(
            *,
            interaction: discord.Interaction[discord.Client],
            filters: tuple[FilterValue, ...],
        ) -> None:
            reply = await add_reply(filters=filters)
            await interaction.response.edit_message(
                content=reply, view=None, suppress_embeds=True
            )

        prompt = FilterPrompt(
            form=form,
            confirm_label=ADD_LABEL,
            on_confirm=add_with_filters,
            already_confirmed_reply=ALREADY_ADDED_MESSAGE,
        )
        await interaction.edit_original_response(content=prompt.render(), view=prompt)

    @overwatch.command(
        name="list",
        description="List watched targets with CSV, Scan and Remove buttons.",
    )
    async def list_targets(
        self, interaction: discord.Interaction[discord.Client]
    ) -> None:
        try:
            page = await self.__overwatch_service.list_targets(page=1)
        except Exception as exc:
            handle_error(exc)
            await interaction.response.send_message(
                UNEXPECTED_ERROR_MESSAGE, ephemeral=True
            )
            return
        if not page.targets:
            await interaction.response.send_message(EMPTY_LIST_MESSAGE, ephemeral=True)
            return
        view = OverwatchListView(overwatch_service=self.__overwatch_service, page=page)
        await interaction.response.send_message(
            view.render(), view=view, ephemeral=True
        )
