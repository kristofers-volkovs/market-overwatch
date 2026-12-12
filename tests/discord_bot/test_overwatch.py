import logging
from collections.abc import Awaitable, Callable
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands
from pytest_mock import MockerFixture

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
from src.discord_bot.filter_view import FilterPrompt
from src.discord_bot.overwatch_view import OverwatchListView
from src.products import FilterChoice, FilterField, FilterKind, FilterValue

type AddCallback = Callable[
    [OverwatchCog, discord.Interaction[discord.Client], str | None, str | None],
    Awaitable[None],
]
type ListCallback = Callable[
    [OverwatchCog, discord.Interaction[discord.Client]], Awaitable[None]
]

URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
SEARCH_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
PRICE = FilterField(key="price", label="Cena", kind=FilterKind.RANGE_TEXT)
CONDITION = FilterField(
    key="condition",
    label="Stāv.",
    kind=FilterKind.CHOICE,
    choices=(
        FilterChoice(value="new", label="jauna"),
        FilterChoice(value="used", label="lietota"),
    ),
)
PRICE_MAX_300 = FilterValue(key="price", label="Cena", maximum="300", display="max 300")
CONDITION_USED = FilterValue(
    key="condition", label="Stāv.", value="used", display="lietota"
)
URL_ADDED = OverwatchTargetAdded(
    target_id=7, target_url=URL, search="", filter_lines=(), pages=20, scans_ahead=0
)
URL_ADDED_TEXT = (
    f"Target added: <{URL}>. A deep scan of up to 20 pages is queued;"
    " its data will be under /overwatch list."
)
DUPLICATE_TEXT = "That target is already watched."
UNEXPECTED_TEXT = "Something went wrong. See the log."


@pytest.fixture
def cog(overwatch_service_mock: AsyncMock) -> OverwatchCog:
    overwatch_service_mock.describe_filters.return_value = FilterForm(
        target_url=URL, fields=()
    )
    overwatch_service_mock.add_target.return_value = URL_ADDED
    return OverwatchCog(overwatch_service=overwatch_service_mock)


@pytest.fixture
def component_interaction(mocker: MockerFixture) -> MagicMock:
    """A second interaction: a press on the filter prompt."""
    mock: MagicMock = mocker.MagicMock(spec=discord.Interaction)
    mock.response = mocker.AsyncMock(spec=discord.InteractionResponse)
    return mock


def with_fields(*, overwatch_service_mock: AsyncMock) -> None:
    overwatch_service_mock.describe_filters.return_value = FilterForm(
        target_url=URL, fields=(PRICE, CONDITION)
    )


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


def original_reply(*, interaction: MagicMock) -> str:
    """The text the deferred reply was edited to, after checking it carries no view."""
    interaction.edit_original_response.assert_awaited_once()
    kwargs = interaction.edit_original_response.await_args.kwargs
    assert "view" not in kwargs
    content: str = kwargs["content"]
    return content


def shown_prompt(*, interaction: MagicMock) -> FilterPrompt:
    interaction.edit_original_response.assert_awaited_once()
    kwargs = interaction.edit_original_response.await_args.kwargs
    prompt = kwargs["view"]
    assert isinstance(prompt, FilterPrompt)
    assert kwargs["content"] == prompt.render()
    return prompt


def confirm_reply(*, interaction: MagicMock) -> str:
    """The text the prompt was edited to on Add, after checking the view is gone."""
    interaction.response.edit_message.assert_awaited_once()
    kwargs = interaction.response.edit_message.await_args.kwargs
    assert kwargs["view"] is None
    content: str = kwargs["content"]
    return content


def sent_reply(*, interaction: MagicMock) -> str:
    interaction.response.send_message.assert_awaited_once()
    args, kwargs = interaction.response.send_message.await_args
    assert kwargs["ephemeral"] is True
    assert "view" not in kwargs
    content: str = args[0]
    return content


class TestCommands:
    def test_group_and_its_commands(self, cog: OverwatchCog) -> None:
        [group] = cog.get_app_commands()

        assert isinstance(group, app_commands.Group)
        assert group.name == "overwatch"
        assert group.description == "Watch ss.lv categories and searches over time."
        assert [command.name for command in group.commands] == ["add", "list"]

    def test_add_takes_optional_url_and_search(self, cog: OverwatchCog) -> None:
        parameters = {
            parameter.name: parameter for parameter in cog.add_target.parameters
        }

        assert list(parameters) == ["url", "search"]
        assert parameters["url"].required is False
        assert parameters["search"].required is False

    def test_list_takes_no_options(self, cog: OverwatchCog) -> None:
        assert cog.list_targets.parameters == []


class TestAddAtOnce:
    async def test_search_is_added_at_once(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.describe_filters.return_value = FilterForm(
            target_url=SEARCH_URL, fields=()
        )
        overwatch_service_mock.add_target.return_value = OverwatchTargetAdded(
            target_id=7,
            target_url=SEARCH_URL,
            search="rtx 3060",
            filter_lines=(),
            pages=20,
            scans_ahead=0,
        )

        await invoke_add(cog=cog, interaction=interaction, url=None, search="rtx 3060")

        interaction.response.defer.assert_awaited_once_with(
            ephemeral=True, thinking=True
        )
        overwatch_service_mock.describe_filters.assert_awaited_once_with(
            url=None, search="rtx 3060"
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

    async def test_bad_target_without_url_gets_scrapes_reply(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.add_target.side_effect = InvalidScrapeTargetError(
            "give a url, search words or both"
        )

        await invoke_add(cog=cog, interaction=interaction, url=None, search=None)

        assert original_reply(interaction=interaction) == (
            "Cannot scrape that: give a url, search words or both"
        )


class TestAddRefusedBeforeThePrompt:
    async def test_bad_url_gets_scrapes_reply(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.describe_filters.side_effect = InvalidScrapeTargetError(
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
        overwatch_service_mock.describe_filters.side_effect = FilterFormError(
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
        overwatch_service_mock.describe_filters.side_effect = RuntimeError("secret")

        await invoke_add(cog=cog, interaction=interaction)

        assert original_reply(interaction=interaction) == UNEXPECTED_TEXT


class TestAddWithPrompt:
    async def test_form_with_fields_shows_the_prompt_with_add_and_no_pages(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        with_fields(overwatch_service_mock=overwatch_service_mock)

        await invoke_add(cog=cog, interaction=interaction)

        prompt = shown_prompt(interaction=interaction)
        assert prompt.render() == f"Filters for <{URL}>\nNo filters yet."
        assert "Add" in [
            child.label
            for child in prompt.children
            if isinstance(child, discord.ui.Button)
        ]
        overwatch_service_mock.add_target.assert_not_awaited()

    async def test_add_passes_the_picked_filters_and_confirms(
        self,
        mocker: MockerFixture,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        with_fields(overwatch_service_mock=overwatch_service_mock)
        overwatch_service_mock.add_target.return_value = OverwatchTargetAdded(
            target_id=7,
            target_url=URL,
            search="",
            filter_lines=("Cena: max 300", "Stāv.: lietota"),
            pages=20,
            scans_ahead=1,
        )
        await invoke_add(cog=cog, interaction=interaction)
        prompt = shown_prompt(interaction=interaction)
        edit_interaction = mocker.MagicMock(spec=discord.Interaction)
        edit_interaction.response = mocker.AsyncMock(spec=discord.InteractionResponse)
        await prompt.range_submitted(
            interaction=edit_interaction, field=PRICE, minimum="", maximum="300"
        )
        await prompt.choice_picked(
            interaction=edit_interaction, field=CONDITION, choice_value="used"
        )

        await prompt.confirm(interaction=component_interaction)

        overwatch_service_mock.add_target.assert_awaited_once_with(
            url=URL, search=None, filters=(PRICE_MAX_300, CONDITION_USED)
        )
        assert confirm_reply(interaction=component_interaction) == (
            f"Target added: <{URL}>, filters Cena: max 300, Stāv.: lietota."
            " A deep scan of up to 20 pages is queued;"
            " its data will be under /overwatch list."
        )

    async def test_second_add_press_says_already_added(
        self,
        mocker: MockerFixture,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        with_fields(overwatch_service_mock=overwatch_service_mock)
        await invoke_add(cog=cog, interaction=interaction)
        prompt = shown_prompt(interaction=interaction)
        second_interaction = mocker.MagicMock(spec=discord.Interaction)
        second_interaction.response = mocker.AsyncMock(spec=discord.InteractionResponse)

        await prompt.confirm(interaction=component_interaction)
        await prompt.confirm(interaction=second_interaction)

        overwatch_service_mock.add_target.assert_awaited_once()
        second_interaction.response.send_message.assert_awaited_once_with(
            "Already added.", ephemeral=True
        )

    @pytest.mark.parametrize(
        ("error", "reply"),
        [
            (DuplicateTargetError("already watched"), DUPLICATE_TEXT),
            (
                InvalidScrapeTargetError("detail pages are not supported"),
                "Cannot scrape that URL: detail pages are not supported",
            ),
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
        with_fields(overwatch_service_mock=overwatch_service_mock)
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
            targets=(), page=1, page_count=0
        )

        await invoke_list(cog=cog, interaction=interaction)

        overwatch_service_mock.list_targets.assert_awaited_once_with(page=1)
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
            page=1,
            page_count=1,
        )

        await invoke_list(cog=cog, interaction=interaction)

        interaction.response.send_message.assert_awaited_once()
        args, kwargs = interaction.response.send_message.await_args
        view = kwargs["view"]
        assert isinstance(view, OverwatchListView)
        assert kwargs["ephemeral"] is True
        assert args[0] == view.render()
        assert args[0].startswith("Overwatch targets, page 1/1\n1. video_card")

    async def test_unexpected_error_has_no_internals(
        self,
        cog: OverwatchCog,
        overwatch_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        overwatch_service_mock.list_targets.side_effect = RuntimeError("secret")

        await invoke_list(cog=cog, interaction=interaction)

        assert sent_reply(interaction=interaction) == UNEXPECTED_TEXT
