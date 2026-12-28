"""/overwatch add and list: watched ss.lv targets, scanned into the database."""

import discord
from discord import app_commands
from discord.ext import commands

from src.app import MAX_PAGES, OverwatchService, OverwatchTargetAdded
from src.configs import handle_error
from src.discord_bot.filter_view import submit_or_prompt_for_filters
from src.discord_bot.formatting import (
    FILTERS_NOT_APPLIED_MESSAGE,
    FILTERS_NOT_READ_MESSAGE,
    UNEXPECTED_ERROR_MESSAGE,
    describe_target,
    target_error_reply,
)
from src.discord_bot.overwatch_view import EMPTY_LIST_MESSAGE, OverwatchListView
from src.products import FilterValue

ADD_LABEL = "Add"
ALREADY_ADDED_MESSAGE = "Already added."


def format_target_added(*, added: OverwatchTargetAdded) -> str:
    target_description = describe_target(
        url=added.target_url, search=added.search, filter_lines=added.filter_lines
    )
    return (
        f"Target added: {target_description}. A deep scan of up to {MAX_PAGES} pages"
        " is queued; its data will be under /overwatch list."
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
            form = await self.__overwatch_service.read_filter_form(
                url=url, search=search
            )
        except Exception as error:
            await interaction.edit_original_response(
                content=target_error_reply(
                    error=error, url=url, filter_error_reply=FILTERS_NOT_READ_MESSAGE
                )
            )
            return

        async def add_target_with_filters(*, filters: tuple[FilterValue, ...]) -> str:
            """Add the target; the confirmation, or the reply for why it was not added."""
            try:
                added = await self.__overwatch_service.add_target(
                    url=url, search=search, filters=filters
                )
            except Exception as error:
                return target_error_reply(
                    error=error, url=url, filter_error_reply=FILTERS_NOT_APPLIED_MESSAGE
                )
            return format_target_added(added=added)

        await submit_or_prompt_for_filters(
            interaction=interaction,
            form=form,
            confirm_label=ADD_LABEL,
            submit_filters=add_target_with_filters,
            already_confirmed_reply=ALREADY_ADDED_MESSAGE,
        )

    @overwatch.command(
        name="list",
        description="List watched targets with CSV, Scan and Remove buttons.",
    )
    async def list_targets(
        self, interaction: discord.Interaction[discord.Client]
    ) -> None:
        try:
            page = await self.__overwatch_service.list_targets(page_number=1)
        except Exception as error:
            handle_error(error)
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
