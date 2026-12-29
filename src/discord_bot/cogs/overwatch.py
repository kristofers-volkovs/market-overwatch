"""/overwatch add and list: watched ss.lv targets, scanned into the database."""

import discord
from discord import app_commands
from discord.ext import commands

from src.app import (
    MAX_PAGES,
    ErrorService,
    OverwatchService,
    OverwatchTargetAdded,
)
from src.discord_bot.error_reply import (
    FILTERS_NOT_APPLIED_MESSAGE,
    FILTERS_NOT_READ_MESSAGE,
    target_error_reply,
)
from src.discord_bot.filter_view import submit_or_prompt_for_filters
from src.discord_bot.formatting import describe_target
from src.discord_bot.overwatch_view import EMPTY_LIST_MESSAGE, OverwatchListView
from src.products import FilterValue

ADD_LABEL = "Add"
ALREADY_ADDED_MESSAGE = "Already added."


def format_target_added(*, added: OverwatchTargetAdded) -> str:
    target_description = describe_target(
        url=added.target_url, search=added.search, filter_lines=added.filter_lines
    )
    if not added.scan_queued:
        return (
            f"Target added: {target_description}. Its first scan could not be queued,"
            " see the log. Press 🔄 below it in /overwatch list."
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

    def __init__(
        self, *, overwatch_service: OverwatchService, error_service: ErrorService
    ) -> None:
        self.__overwatch_service = overwatch_service
        self.__error_service = error_service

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
                content=await target_error_reply(
                    error=error,
                    url=url,
                    filter_error_reply=FILTERS_NOT_READ_MESSAGE,
                    error_service=self.__error_service,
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
                return await target_error_reply(
                    error=error,
                    url=url,
                    filter_error_reply=FILTERS_NOT_APPLIED_MESSAGE,
                    error_service=self.__error_service,
                )
            return format_target_added(added=added)

        await submit_or_prompt_for_filters(
            interaction=interaction,
            form=form,
            confirm_label=ADD_LABEL,
            submit_filters=add_target_with_filters,
            already_confirmed_reply=ALREADY_ADDED_MESSAGE,
            error_service=self.__error_service,
        )

    @overwatch.command(
        name="list",
        description="See the watched targets: get their ads, scan them now or stop watching.",
    )
    async def list_targets(
        self, interaction: discord.Interaction[discord.Client]
    ) -> None:
        page = await self.__overwatch_service.list_targets(page_number=1)
        if not page.targets:
            await interaction.response.send_message(EMPTY_LIST_MESSAGE, ephemeral=True)
            return
        view = OverwatchListView(
            overwatch_service=self.__overwatch_service,
            error_service=self.__error_service,
            page=page,
        )
        await interaction.response.send_message(view=view, ephemeral=True)
