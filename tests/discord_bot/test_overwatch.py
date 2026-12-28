import logging
from collections.abc import Awaitable, Callable
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from src.app import (
    DuplicateTargetError,
    FilterForm,
    FilterFormError,
    InvalidScrapeTargetError,
    OverwatchTargetAdded,
    OverwatchTargetPage,
    OverwatchTargetSummary,
)
from src.discord_bot.cogs import OverwatchCog
from src.discord_bot.overwatch_view import OverwatchListView
from tests.discord_bot.conftest import (
    CONDITION,
    CONDITION_USED,
    PRICE,
    PRICE_MAXIMUM_300,
    URL,
    NewInteraction,
    confirm_reply,
    dispatch_press,
    original_reply,
    shown_prompt,
    with_fields,
)

type AddCallback = Callable[
    [OverwatchCog, discord.Interaction[discord.Client], str | None, str | None],
    Awaitable[None],
]
type ListCallback = Callable[
    [OverwatchCog, discord.Interaction[discord.Client]], Awaitable[None]
]

SEARCH_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
URL_ADDED = OverwatchTargetAdded(
    target_id=7, target_url=URL, search="", filter_lines=()
)
URL_ADDED_TEXT = (
    f"Target added: <{URL}>. A deep scan of up to 20 pages is queued;"
    " its data will be under /overwatch list."
)
DUPLICATE_TEXT = "That target is already watched."
UNEXPECTED_TEXT = "Something went wrong. See the log."


@pytest.fixture
def cog(overwatch_service_mock: AsyncMock) -> OverwatchCog:
    overwatch_service_mock.read_filter_form.return_value = FilterForm(
        target_url=URL, fields=()
    )
    overwatch_service_mock.add_target.return_value = URL_ADDED
    return OverwatchCog(overwatch_service=overwatch_service_mock)


async def invoke_add(
    *,
    cog: OverwatchCog,
    interaction: MagicMock,
    url: str | None = URL,
    search: str | None = None,
) -> None:
    callback = cast(AddCallback, cog.add_target.callback)
    await callback(cog, interaction, url, search)


async def invoke_list(*, cog: OverwatchCog, interaction: MagicMock) -> None:
    callback = cast(ListCallback, cog.list_targets.callback)
    await callback(cog, interaction)


def sent_reply(*, interaction: MagicMock) -> str:
    interaction.response.send_message.assert_awaited_once()
    positional_arguments, keyword_arguments = (
        interaction.response.send_message.await_args
    )
    assert keyword_arguments["ephemeral"] is True
    assert "view" not in keyword_arguments
    content: str = positional_arguments[0]
    return content


class TestCommands:
    def test_group_and_its_commands(self, cog: OverwatchCog) -> None:
        [group] = cog.get_app_commands()

        assert isinstance(group, app_commands.Group)
        assert group.name == "overwatch"
        assert [command.name for command in group.commands] == ["add", "list"]


class TestAddAtOnce:
    async def test_search_is_added_at_once(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.read_filter_form.return_value = FilterForm(
            target_url=SEARCH_URL, fields=()
        )
        overwatch_service_mock.add_target.return_value = OverwatchTargetAdded(
            target_id=7,
            target_url=SEARCH_URL,
            search="rtx 3060",
            filter_lines=(),
        )

        await invoke_add(cog=cog, interaction=interaction, url=None, search="rtx 3060")

        interaction.response.defer.assert_awaited_once_with(
            ephemeral=True, thinking=True
        )
        overwatch_service_mock.add_target.assert_awaited_once_with(
            url=None, search="rtx 3060", filters=()
        )
        assert original_reply(interaction=interaction) == (
            f"Target added: <{SEARCH_URL}>, search rtx 3060. A deep scan of up to"
            " 20 pages is queued; its data will be under /overwatch list."
        )

    async def test_form_without_fields_is_added_at_once(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        await invoke_add(cog=cog, interaction=interaction)

        overwatch_service_mock.add_target.assert_awaited_once_with(
            url=URL, search=None, filters=()
        )
        assert original_reply(interaction=interaction) == URL_ADDED_TEXT

    async def test_duplicate_is_refused(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.add_target.side_effect = DuplicateTargetError(
            "already watched"
        )

        await invoke_add(cog=cog, interaction=interaction)

        assert original_reply(interaction=interaction) == DUPLICATE_TEXT


class TestAddRefusedBeforeThePrompt:
    async def test_a_refusal_of_a_long_url_fits_a_message(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.read_filter_form.side_effect = InvalidScrapeTargetError(
            f"not supported (url={'x' * 3000})"
        )

        await invoke_add(cog=cog, interaction=interaction)

        assert len(original_reply(interaction=interaction)) == 2000

    async def test_bad_url_gets_scrapes_reply(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.read_filter_form.side_effect = InvalidScrapeTargetError(
            "detail pages are not supported"
        )

        await invoke_add(cog=cog, interaction=interaction)

        assert original_reply(interaction=interaction) == (
            "Cannot scrape that URL: detail pages are not supported"
        )
        overwatch_service_mock.add_target.assert_not_awaited()

    async def test_unreadable_form_gets_scrapes_reply_and_is_logged(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        overwatch_service_mock.read_filter_form.side_effect = FilterFormError(
            "could not read the filter form"
        )

        with caplog.at_level(logging.ERROR):
            await invoke_add(cog=cog, interaction=interaction)

        assert original_reply(interaction=interaction) == (
            "Could not read the filters for that category. See the log."
        )
        assert "FilterFormError: could not read the filter form" in [
            record.getMessage() for record in caplog.records
        ]
        overwatch_service_mock.add_target.assert_not_awaited()

    async def test_unexpected_error_has_no_internals(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.read_filter_form.side_effect = RuntimeError("secret")

        await invoke_add(cog=cog, interaction=interaction)

        assert original_reply(interaction=interaction) == UNEXPECTED_TEXT


class TestAddWithPrompt:
    async def test_form_with_fields_shows_the_prompt_with_add_and_no_pages(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        with_fields(service_mock=overwatch_service_mock)

        await invoke_add(cog=cog, interaction=interaction)

        prompt = shown_prompt(interaction=interaction)
        assert "Add" in [
            child.label
            for child in prompt.children
            if isinstance(child, discord.ui.Button)
        ]
        overwatch_service_mock.add_target.assert_not_awaited()

    async def test_add_passes_the_picked_filters_and_confirms(
        self,
        new_interaction: NewInteraction,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        with_fields(service_mock=overwatch_service_mock)
        overwatch_service_mock.add_target.return_value = OverwatchTargetAdded(
            target_id=7,
            target_url=URL,
            search="",
            filter_lines=("Cena: max 300", "Stāv.: lietota"),
        )
        await invoke_add(cog=cog, interaction=interaction)
        prompt = shown_prompt(interaction=interaction)
        edit_interaction = new_interaction()
        await prompt.range_submitted(
            interaction=edit_interaction, field=PRICE, minimum="", maximum="300"
        )
        await prompt.choice_picked(
            interaction=edit_interaction, field=CONDITION, choice_value="used"
        )

        await prompt.confirm(interaction=component_interaction)

        overwatch_service_mock.add_target.assert_awaited_once_with(
            url=URL, search=None, filters=(PRICE_MAXIMUM_300, CONDITION_USED)
        )
        assert confirm_reply(interaction=component_interaction) == (
            f"Target added: <{URL}>, filters Cena: max 300, Stāv.: lietota."
            " A deep scan of up to 20 pages is queued;"
            " its data will be under /overwatch list."
        )

    @pytest.mark.parametrize("label", ["Add", "Cancel", "Clear"])
    async def test_a_press_while_the_target_is_added_only_gets_told_so(
        self,
        new_interaction: NewInteraction,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
        label: str,
    ) -> None:
        with_fields(service_mock=overwatch_service_mock)
        await invoke_add(cog=cog, interaction=interaction)
        prompt = shown_prompt(interaction=interaction)
        second_interaction = new_interaction()

        async def press_again(**_: object) -> OverwatchTargetAdded:
            await dispatch_press(
                view=prompt, label=label, interaction=second_interaction
            )
            return URL_ADDED

        overwatch_service_mock.add_target.side_effect = press_again
        await dispatch_press(
            view=prompt, label="Add", interaction=component_interaction
        )

        overwatch_service_mock.add_target.assert_awaited_once()
        second_interaction.response.send_message.assert_awaited_once_with(
            "Already added.", ephemeral=True
        )
        second_interaction.response.edit_message.assert_not_awaited()
        assert confirm_reply(interaction=component_interaction) == URL_ADDED_TEXT
        assert prompt.is_finished()

    async def test_an_input_opened_before_add_changes_nothing_any_more(
        self,
        new_interaction: NewInteraction,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        with_fields(service_mock=overwatch_service_mock)
        await invoke_add(cog=cog, interaction=interaction)
        prompt = shown_prompt(interaction=interaction)
        modal_interaction = new_interaction()

        async def submit_modal(**_: object) -> OverwatchTargetAdded:
            await prompt.range_submitted(
                interaction=modal_interaction, field=PRICE, minimum="", maximum="300"
            )
            return URL_ADDED

        overwatch_service_mock.add_target.side_effect = submit_modal
        await dispatch_press(
            view=prompt, label="Add", interaction=component_interaction
        )

        assert prompt.chosen == ()
        modal_interaction.response.edit_message.assert_not_awaited()
        modal_interaction.response.send_message.assert_awaited_once_with(
            "Already added.", ephemeral=True
        )

    @pytest.mark.parametrize(
        ("error", "reply"),
        [
            (DuplicateTargetError("already watched"), DUPLICATE_TEXT),
            (
                FilterFormError("the filters could not be applied"),
                "Could not apply those filters. See the log.",
            ),
            (RuntimeError("secret"), UNEXPECTED_TEXT),
        ],
    )
    async def test_refusals_on_add_replace_the_prompt(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
        error: Exception,
        reply: str,
    ) -> None:
        with_fields(service_mock=overwatch_service_mock)
        overwatch_service_mock.add_target.side_effect = error
        await invoke_add(cog=cog, interaction=interaction)

        await shown_prompt(interaction=interaction).confirm(
            interaction=component_interaction
        )

        assert confirm_reply(interaction=component_interaction) == reply


class TestList:
    async def test_no_targets(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.list_targets.return_value = OverwatchTargetPage(
            targets=(), page_number=1, page_count=0
        )

        await invoke_list(cog=cog, interaction=interaction)

        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=1)
        assert sent_reply(interaction=interaction) == (
            "No overwatch targets. Add one with /overwatch add."
        )

    async def test_a_page_sends_the_rendered_list_and_its_view_ephemerally(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.list_targets.return_value = OverwatchTargetPage(
            targets=(
                OverwatchTargetSummary(
                    target_id=11,
                    number=1,
                    product_type="video_card",
                    product_category="electronics",
                    target_url=URL,
                    search="",
                    filter_lines=(),
                    last_scan_at=None,
                    product_count=0,
                ),
            ),
            page_number=1,
            page_count=1,
        )

        await invoke_list(cog=cog, interaction=interaction)

        interaction.response.send_message.assert_awaited_once()
        positional_arguments, keyword_arguments = (
            interaction.response.send_message.await_args
        )
        view = keyword_arguments["view"]
        assert isinstance(view, OverwatchListView)
        assert keyword_arguments["ephemeral"] is True
        assert positional_arguments[0] == view.render()
        assert positional_arguments[0].startswith(
            "Overwatch targets, page 1/1\n1. video_card"
        )

    async def test_unexpected_error_has_no_internals(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.list_targets.side_effect = RuntimeError("secret")

        await invoke_list(cog=cog, interaction=interaction)

        assert sent_reply(interaction=interaction) == UNEXPECTED_TEXT
