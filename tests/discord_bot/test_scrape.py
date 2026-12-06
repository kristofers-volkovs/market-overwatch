import logging
from collections.abc import Awaitable, Callable
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pytest_mock import MockerFixture

from src.app import (
    MAX_PAGES,
    FilterForm,
    FilterFormError,
    InvalidScrapeTargetError,
    ScrapeAlreadyRunningError,
    ScrapeService,
    ScrapeStarted,
)
from src.discord_bot.cogs import ScrapeCog
from src.discord_bot.filter_view import FilterPrompt
from src.products import FilterChoice, FilterField, FilterKind, FilterValue
from tests.discord_bot.conftest import CHANNEL_ID

type ScrapeCallback = Callable[
    [ScrapeCog, discord.Interaction[discord.Client], str | None, str | None, int],
    Awaitable[None],
]

URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
SEARCH_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
DISCORD_MESSAGE_LIMIT = 2000
ALREADY_RUNNING_REPLY = "A scrape is already running. Wait for its CSV, then try again."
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


@pytest.fixture
def scrape_service_mock(mocker: MockerFixture) -> AsyncMock:
    """ScrapeService stand-in; a category without filters unless a test says otherwise."""
    mock: AsyncMock = mocker.AsyncMock(spec=ScrapeService)
    mock.describe_filters.return_value = FilterForm(target_url=URL, fields=())
    return mock


@pytest.fixture
def cog(scrape_service_mock: AsyncMock) -> ScrapeCog:
    return ScrapeCog(scrape_service=scrape_service_mock)


@pytest.fixture
def component_interaction(mocker: MockerFixture) -> MagicMock:
    """A second interaction: a press on the filter prompt."""
    mock: MagicMock = mocker.MagicMock(spec=discord.Interaction)
    mock.response = mocker.AsyncMock(spec=discord.InteractionResponse)
    return mock


def with_fields(*, scrape_service_mock: AsyncMock) -> None:
    scrape_service_mock.describe_filters.return_value = FilterForm(
        target_url=URL, fields=(PRICE, CONDITION)
    )


async def invoke_scrape(
    *,
    cog: ScrapeCog,
    interaction: MagicMock,
    url: str | None = URL,
    search: str | None = None,
    pages: int = 2,
) -> None:
    """Await the /scrape callback the way discord.py would, minus the gateway."""
    callback = cast(ScrapeCallback, cog.scrape.callback)
    await callback(cog, interaction, url, search, pages)


def sent_reply(*, interaction: MagicMock) -> str:
    """The one immediate reply, after checking it was ephemeral and nothing was deferred."""
    interaction.response.send_message.assert_awaited_once()
    interaction.response.defer.assert_not_awaited()
    args, kwargs = interaction.response.send_message.await_args
    assert kwargs["ephemeral"] is True
    content: str = args[0]
    return content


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
    """The text the prompt was edited to on Start, after checking the view is gone."""
    interaction.response.edit_message.assert_awaited_once()
    kwargs = interaction.response.edit_message.await_args.kwargs
    assert kwargs["view"] is None
    content: str = kwargs["content"]
    return content


class TestCommand:
    def test_pages_option_is_capped_at_service_maximum(self, cog: ScrapeCog) -> None:
        pages_parameter = cog.scrape.get_parameter("pages")

        assert pages_parameter is not None
        assert pages_parameter.max_value == MAX_PAGES

    def test_url_and_search_are_optional(self, cog: ScrapeCog) -> None:
        parameters = {parameter.name: parameter for parameter in cog.scrape.parameters}

        assert list(parameters) == ["url", "search", "pages"]
        assert parameters["url"].required is False
        assert parameters["search"].required is False

    async def test_defers_ephemerally_before_asking_the_service(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        async def describe_filters(**_: str | None) -> FilterForm:
            interaction.response.defer.assert_awaited_once_with(
                ephemeral=True, thinking=True
            )
            return FilterForm(target_url=URL, fields=())

        scrape_service_mock.describe_filters.side_effect = describe_filters
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=URL, pages=2, estimated_seconds=124.0, search="3060"
        )

        await invoke_scrape(cog=cog, interaction=interaction, search="3060")

        scrape_service_mock.describe_filters.assert_awaited_once_with(
            url=URL, search="3060"
        )


class TestPermissions:
    @pytest.mark.parametrize(
        ("permissions", "missing_names"),
        [
            (discord.Permissions(attach_files=True), "Send Messages"),
            (discord.Permissions(send_messages=True), "Attach Files"),
            (discord.Permissions.none(), "Send Messages, Attach Files"),
        ],
    )
    async def test_refuses_without_channel_permissions(
        self,
        cog: ScrapeCog,
        scrape_service_mock: AsyncMock,
        interaction: MagicMock,
        permissions: discord.Permissions,
        missing_names: str,
    ) -> None:
        interaction.app_permissions = permissions

        await invoke_scrape(cog=cog, interaction=interaction)

        assert sent_reply(interaction=interaction) == (
            f"I cannot post the CSV here: missing permission {missing_names}."
        )
        scrape_service_mock.describe_filters.assert_not_awaited()
        scrape_service_mock.start_scrape.assert_not_awaited()

    @pytest.mark.parametrize(
        ("permissions", "missing_names"),
        [
            (
                discord.Permissions(send_messages=True, attach_files=True),
                "Send Messages in Threads",
            ),
            (
                discord.Permissions(send_messages=True),
                "Send Messages in Threads, Attach Files",
            ),
        ],
    )
    async def test_thread_needs_send_messages_in_threads(
        self,
        mocker: MockerFixture,
        cog: ScrapeCog,
        scrape_service_mock: AsyncMock,
        interaction: MagicMock,
        permissions: discord.Permissions,
        missing_names: str,
    ) -> None:
        interaction.channel = mocker.MagicMock(spec=discord.Thread)
        interaction.app_permissions = permissions

        await invoke_scrape(cog=cog, interaction=interaction)

        assert sent_reply(interaction=interaction) == (
            f"I cannot post the CSV here: missing permission {missing_names}."
        )
        scrape_service_mock.start_scrape.assert_not_awaited()

    async def test_thread_with_thread_permission_starts_scrape(
        self,
        mocker: MockerFixture,
        cog: ScrapeCog,
        scrape_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        interaction.channel = mocker.MagicMock(spec=discord.Thread)
        interaction.app_permissions = discord.Permissions(
            send_messages_in_threads=True, attach_files=True
        )
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=URL, pages=2, estimated_seconds=124.0
        )

        await invoke_scrape(cog=cog, interaction=interaction)

        scrape_service_mock.start_scrape.assert_awaited_once()
        assert original_reply(interaction=interaction).startswith("Scrape started:")


class TestStartWithoutPrompt:
    async def test_category_without_fields_starts_at_once(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=URL, pages=2, estimated_seconds=124.0
        )

        await invoke_scrape(cog=cog, interaction=interaction, url=URL, pages=2)

        scrape_service_mock.start_scrape.assert_awaited_once_with(
            url=URL, search=None, pages=2, channel_id=CHANNEL_ID, filters=()
        )
        assert original_reply(interaction=interaction) == (
            f"Scrape started: <{URL}>, 2 page(s), about 2 min."
            " The CSV will be posted in this channel."
        )

    async def test_search_starts_at_once_without_a_prompt(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.describe_filters.return_value = FilterForm(
            target_url=SEARCH_URL, fields=()
        )
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=SEARCH_URL, pages=1, estimated_seconds=62.0, search="rtx 3060"
        )

        await invoke_scrape(
            cog=cog, interaction=interaction, url=None, search="rtx 3060", pages=1
        )

        scrape_service_mock.start_scrape.assert_awaited_once_with(
            url=None, search="rtx 3060", pages=1, channel_id=CHANNEL_ID, filters=()
        )
        assert original_reply(interaction=interaction) == (
            f"Scrape started: <{SEARCH_URL}>, search rtx 3060, 1 page(s), about 1 min."
            " The CSV will be posted in this channel."
        )

    async def test_search_words_show_as_typed(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=SEARCH_URL, pages=1, estimated_seconds=62.0, search="spēļu & co"
        )

        await invoke_scrape(
            cog=cog, interaction=interaction, url=None, search="spēļu & co"
        )

        assert ", search spēļu & co, 1 page(s)," in original_reply(
            interaction=interaction
        )

    async def test_started_reply_stays_within_discord_limit(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        long_url = URL + "a/" * 1500
        long_search = "w" * 1500
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=long_url,
            pages=20,
            estimated_seconds=1240.0,
            search=long_search,
            filter_lines=tuple("F" * 100 for _ in range(25)),
        )

        await invoke_scrape(cog=cog, interaction=interaction, url=long_url)

        reply = original_reply(interaction=interaction)
        assert len(long_url) > DISCORD_MESSAGE_LIMIT
        assert len(reply) <= DISCORD_MESSAGE_LIMIT
        assert reply.startswith(f"Scrape started: <{URL}")
        # Shortened first, then wrapped, so the closing bracket survives.
        assert "…>, search " in reply
        assert reply.endswith(
            ", 20 page(s), about 21 min. The CSV will be posted in this channel."
        )

    async def test_estimate_is_at_least_one_minute(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=URL, pages=1, estimated_seconds=0.0
        )

        await invoke_scrape(cog=cog, interaction=interaction, pages=1)

        assert "1 page(s), about 1 min." in original_reply(interaction=interaction)


class TestFilterPrompt:
    async def test_category_with_fields_shows_the_filter_prompt_and_starts_nothing(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        with_fields(scrape_service_mock=scrape_service_mock)

        await invoke_scrape(cog=cog, interaction=interaction)

        prompt = shown_prompt(interaction=interaction)
        assert prompt.render() == f"Filters for <{URL}>, 2 page(s)\nNo filters yet."
        assert "Start" in [
            child.label
            for child in prompt.children
            if isinstance(child, discord.ui.Button)
        ]
        scrape_service_mock.start_scrape.assert_not_awaited()

    async def test_start_without_filters_runs_the_plain_scrape(
        self,
        cog: ScrapeCog,
        scrape_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        with_fields(scrape_service_mock=scrape_service_mock)
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=URL, pages=2, estimated_seconds=124.0
        )
        await invoke_scrape(cog=cog, interaction=interaction)

        await shown_prompt(interaction=interaction).confirm(
            interaction=component_interaction
        )

        scrape_service_mock.start_scrape.assert_awaited_once_with(
            url=URL, search=None, pages=2, channel_id=CHANNEL_ID, filters=()
        )
        assert confirm_reply(interaction=component_interaction) == (
            f"Scrape started: <{URL}>, 2 page(s), about 2 min."
            " The CSV will be posted in this channel."
        )

    async def test_started_reply_on_start_suppresses_link_previews(
        self,
        cog: ScrapeCog,
        scrape_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        with_fields(scrape_service_mock=scrape_service_mock)
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=URL, pages=2, estimated_seconds=124.0
        )
        await invoke_scrape(cog=cog, interaction=interaction)

        await shown_prompt(interaction=interaction).confirm(
            interaction=component_interaction
        )

        confirm_reply(interaction=component_interaction)
        kwargs = component_interaction.response.edit_message.await_args.kwargs
        assert kwargs["suppress_embeds"] is True

    async def test_start_passes_the_chosen_filters(
        self,
        mocker: MockerFixture,
        cog: ScrapeCog,
        scrape_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        with_fields(scrape_service_mock=scrape_service_mock)
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=URL, pages=2, estimated_seconds=124.0
        )
        await invoke_scrape(cog=cog, interaction=interaction)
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

        scrape_service_mock.start_scrape.assert_awaited_once_with(
            url=URL,
            search=None,
            pages=2,
            channel_id=CHANNEL_ID,
            filters=(PRICE_MAX_300, CONDITION_USED),
        )

    async def test_started_text_lists_filters(
        self,
        cog: ScrapeCog,
        scrape_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        with_fields(scrape_service_mock=scrape_service_mock)
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=URL,
            pages=1,
            estimated_seconds=62.0,
            filter_lines=("Cena: max 300", "Stāv.: lietota"),
        )
        await invoke_scrape(cog=cog, interaction=interaction, pages=1)

        await shown_prompt(interaction=interaction).confirm(
            interaction=component_interaction
        )

        assert confirm_reply(interaction=component_interaction) == (
            f"Scrape started: <{URL}>, filters Cena: max 300, Stāv.: lietota,"
            " 1 page(s), about 1 min. The CSV will be posted in this channel."
        )

    async def test_already_running_at_start_is_reported_in_the_prompt(
        self,
        cog: ScrapeCog,
        scrape_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        with_fields(scrape_service_mock=scrape_service_mock)
        scrape_service_mock.start_scrape.side_effect = ScrapeAlreadyRunningError(
            "a scrape is already running"
        )
        await invoke_scrape(cog=cog, interaction=interaction)
        prompt = shown_prompt(interaction=interaction)

        await prompt.confirm(interaction=component_interaction)
        await prompt.confirm(interaction=component_interaction)

        scrape_service_mock.start_scrape.assert_awaited_once()
        component_interaction.response.edit_message.assert_awaited_once_with(
            content=ALREADY_RUNNING_REPLY, view=None, suppress_embeds=True
        )

    async def test_refused_filters_at_start_are_reported_in_the_prompt(
        self,
        cog: ScrapeCog,
        scrape_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        with_fields(scrape_service_mock=scrape_service_mock)
        scrape_service_mock.start_scrape.side_effect = FilterFormError(
            "the filters could not be applied"
        )
        await invoke_scrape(cog=cog, interaction=interaction)

        await shown_prompt(interaction=interaction).confirm(
            interaction=component_interaction
        )

        assert confirm_reply(interaction=component_interaction) == (
            "Could not read the filters for that category. See the log."
        )

    async def test_unexpected_error_at_start_has_no_internals(
        self,
        cog: ScrapeCog,
        scrape_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        with_fields(scrape_service_mock=scrape_service_mock)
        scrape_service_mock.start_scrape.side_effect = RuntimeError("secret detail")
        await invoke_scrape(cog=cog, interaction=interaction)

        await shown_prompt(interaction=interaction).confirm(
            interaction=component_interaction
        )

        assert confirm_reply(interaction=component_interaction) == (
            "Something went wrong. See the log."
        )


class TestRefusals:
    async def test_invalid_url_reply(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.describe_filters.side_effect = InvalidScrapeTargetError(
            "detail pages are not supported"
        )

        await invoke_scrape(cog=cog, interaction=interaction)

        assert (
            original_reply(interaction=interaction)
            == "Cannot scrape that URL: detail pages are not supported"
        )
        scrape_service_mock.start_scrape.assert_not_awaited()

    async def test_neither_url_nor_search_is_refused(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.describe_filters.side_effect = InvalidScrapeTargetError(
            "give a url, search words or both"
        )

        await invoke_scrape(cog=cog, interaction=interaction, url=None, search=None)

        assert original_reply(interaction=interaction) == (
            "Cannot scrape that: give a url, search words or both"
        )
        scrape_service_mock.start_scrape.assert_not_awaited()

    async def test_failed_form_gets_a_short_reply_and_starts_nothing(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.describe_filters.side_effect = FilterFormError(
            "could not read the filter form"
        )

        await invoke_scrape(cog=cog, interaction=interaction)

        assert original_reply(interaction=interaction) == (
            "Could not read the filters for that category. See the log."
        )
        scrape_service_mock.start_scrape.assert_not_awaited()

    async def test_failed_form_is_logged(
        self,
        cog: ScrapeCog,
        scrape_service_mock: AsyncMock,
        interaction: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        scrape_service_mock.describe_filters.side_effect = FilterFormError(
            "could not read the filter form"
        )

        with caplog.at_level(logging.ERROR):
            await invoke_scrape(cog=cog, interaction=interaction)

        assert "FilterFormError: could not read the filter form" in [
            record.getMessage() for record in caplog.records
        ]

    async def test_already_running_reply(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.describe_filters.side_effect = ScrapeAlreadyRunningError(
            "a scrape is already running"
        )

        await invoke_scrape(cog=cog, interaction=interaction)

        assert original_reply(interaction=interaction) == ALREADY_RUNNING_REPLY
        scrape_service_mock.start_scrape.assert_not_awaited()

    async def test_unexpected_error_reply_has_no_internals(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.describe_filters.side_effect = RuntimeError("secret detail")

        await invoke_scrape(cog=cog, interaction=interaction)

        reply = original_reply(interaction=interaction)
        assert reply == "Something went wrong. See the log."
        assert "secret detail" not in reply
