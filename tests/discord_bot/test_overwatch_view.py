import logging
import re
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from src.app import (
    CsvFile,
    OverwatchTargetPage,
    OverwatchTargetSummary,
    ScanAlreadyQueuedError,
    TargetCsv,
    TargetNotFoundError,
)
from src.discord_bot.overwatch_view import OverwatchListView
from tests.discord_bot.conftest import (
    CHANNEL_ID,
    NewInteraction,
    button_labeled,
    buttons,
)

URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
SEARCH_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
DISCORD_MESSAGE_LIMIT = 2000
EMPTY_TEXT = "No overwatch targets. Add one with /overwatch add."
REMOVED_TEXT = "That target was removed."
UNEXPECTED_TEXT = "Something went wrong. See the log."
VIDEO_TARGET = OverwatchTargetSummary(
    target_id=11,
    number=1,
    product_type="video_card",
    product_category="electronics",
    target_url=URL,
    search="3060",
    filter_lines=("Cena: max 300", "Stāv.: lietota"),
    last_scan_at=datetime(2025, 11, 28, 19, 40, tzinfo=UTC),
    product_count=37,
)
SEARCH_TARGET = OverwatchTargetSummary(
    target_id=12,
    number=2,
    product_type="generic",
    product_category="other",
    target_url=SEARCH_URL,
    search="rtx 3060",
    filter_lines=(),
    last_scan_at=None,
    product_count=0,
)
PAGE_ONE = OverwatchTargetPage(
    targets=(VIDEO_TARGET, SEARCH_TARGET), page_number=1, page_count=2
)
PAGE_TWO = OverwatchTargetPage(
    targets=(
        VIDEO_TARGET.model_copy(update={"target_id": 21, "number": 6}),
        SEARCH_TARGET.model_copy(update={"target_id": 22, "number": 7}),
    ),
    page_number=2,
    page_count=2,
)
EMPTY_PAGE = OverwatchTargetPage(targets=(), page_number=1, page_count=0)
PAGE_ONE_TEXT = (
    "Overwatch targets, page 1/2\n"
    f"1. video_card · electronics · <{URL}> · search 3060\n"
    "   filters Cena: max 300, Stāv.: lietota · last scan <t:1764358800:f>"
    " · products 37\n"
    f"2. generic · other · <{SEARCH_URL}> · search rtx 3060\n"
    "   no filters · last scan never · products 0"
)
CSV = CsvFile(filename="sslv-video-overwatch.csv", content=b"title\nRTX 3060\n")


@pytest.fixture
async def view(overwatch_service_mock: AsyncMock) -> OverwatchListView:
    """Page one of two; built inside the event loop, as discord.py needs."""
    overwatch_service_mock.list_targets.return_value = PAGE_ONE
    return OverwatchListView(overwatch_service=overwatch_service_mock, page=PAGE_ONE)


@pytest.fixture
def press(new_interaction: NewInteraction) -> MagicMock:
    """A button press in channel CHANNEL_ID, where the bot may post."""
    return new_interaction()


async def click(*, view: discord.ui.View, label: str, interaction: MagicMock) -> None:
    await button_labeled(view=view, label=label).callback(interaction)


def edited_content(*, interaction: MagicMock) -> str:
    interaction.response.edit_message.assert_awaited_once()
    content: str = interaction.response.edit_message.await_args.kwargs["content"]
    return content


def ephemeral_reply(*, interaction: MagicMock) -> str:
    """The one ephemeral text, sent as the answer or as a follow-up after it."""
    calls = [
        *interaction.response.send_message.await_args_list,
        *interaction.followup.send.await_args_list,
    ]
    assert len(calls) == 1
    positional_arguments, keyword_arguments = calls[0]
    assert keyword_arguments["ephemeral"] is True
    content: str = positional_arguments[0]
    return content


def channel_of(*, interaction: MagicMock) -> AsyncMock:
    channel: AsyncMock = interaction.client.get_partial_messageable.return_value
    return channel


class TestRender:
    async def test_two_targets(self, view: OverwatchListView) -> None:
        assert view.render() == PAGE_ONE_TEXT

    async def test_page_two_numbers_through_the_whole_list(
        self, overwatch_service_mock: AsyncMock
    ) -> None:
        view = OverwatchListView(
            overwatch_service=overwatch_service_mock, page=PAGE_TWO
        )

        lines = view.render().splitlines()

        assert lines[0] == "Overwatch targets, page 2/2"
        assert lines[1].startswith("6. video_card")
        assert lines[3].startswith("7. generic")
        assert [(button.label, button.row) for button in buttons(view=view)] == [
            ("CSV 6", 0),
            ("CSV 7", 0),
            ("Scan 6", 1),
            ("Scan 7", 1),
            ("Remove 6", 2),
            ("Remove 7", 2),
            ("◀ Prev", 3),
            ("Next ▶", 3),
        ]

    async def test_long_texts_stay_under_discords_limit(
        self, overwatch_service_mock: AsyncMock
    ) -> None:
        long_target = OverwatchTargetSummary(
            target_id=1,
            number=1,
            product_type="video_card",
            product_category="electronics",
            target_url=URL + "a" * 400,
            search="s" * 300,
            filter_lines=tuple("F" * 100 for _ in range(10)),
            last_scan_at=datetime(2025, 11, 28, 19, 40, tzinfo=UTC),
            product_count=1_000_000,
        )
        page = OverwatchTargetPage(
            targets=tuple(
                long_target.model_copy(update={"target_id": number, "number": number})
                for number in range(1, 6)
            ),
            page_number=1,
            page_count=1,
        )

        text = OverwatchListView(
            overwatch_service=overwatch_service_mock, page=page
        ).render()

        assert len(text) < DISCORD_MESSAGE_LIMIT
        assert len(re.findall(r"<https://\S*…>", text)) == 5


class TestPaging:
    async def test_previous_button_disabled_on_the_first_page(
        self, view: OverwatchListView
    ) -> None:
        assert button_labeled(view=view, label="◀ Prev").disabled is True
        assert button_labeled(view=view, label="Next ▶").disabled is False

    async def test_next_disabled_on_the_last_page(
        self, overwatch_service_mock: AsyncMock
    ) -> None:
        view = OverwatchListView(
            overwatch_service=overwatch_service_mock, page=PAGE_TWO
        )

        assert button_labeled(view=view, label="◀ Prev").disabled is False
        assert button_labeled(view=view, label="Next ▶").disabled is True

    async def test_next_asks_for_the_next_page_and_redraws(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.list_targets.return_value = PAGE_TWO

        await click(view=view, label="Next ▶", interaction=press)

        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=2)
        press.response.edit_message.assert_awaited_once_with(
            content=view.render(), view=view
        )
        assert view.render().startswith("Overwatch targets, page 2/2\n6. ")
        assert "CSV 6" in [button.label for button in buttons(view=view)]

    async def test_previous_button_asks_for_the_previous_page(
        self, overwatch_service_mock: AsyncMock, press: MagicMock
    ) -> None:
        view = OverwatchListView(
            overwatch_service=overwatch_service_mock, page=PAGE_TWO
        )
        overwatch_service_mock.list_targets.return_value = PAGE_ONE

        await click(view=view, label="◀ Prev", interaction=press)

        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=1)
        assert edited_content(interaction=press) == PAGE_ONE_TEXT

    async def test_failed_redraw_raises_and_answers_nothing(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.list_targets.side_effect = RuntimeError("secret")

        with pytest.raises(RuntimeError):
            await click(view=view, label="Next ▶", interaction=press)

        press.response.edit_message.assert_not_awaited()
        press.response.send_message.assert_not_awaited()

    async def test_scan_after_next_acts_on_the_new_pages_target(
        self,
        new_interaction: NewInteraction,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.list_targets.return_value = PAGE_TWO
        overwatch_service_mock.request_scan.return_value = 0
        await click(view=view, label="Next ▶", interaction=press)
        scan_press = new_interaction()

        await click(view=view, label="Scan 6", interaction=scan_press)

        overwatch_service_mock.request_scan.assert_awaited_once_with(target_id=21)
        assert (
            ephemeral_reply(interaction=scan_press) == "Deep scan of target 6 queued."
        )


class TestScan:
    @pytest.mark.parametrize(
        ("scans_ahead", "reply"),
        [
            (0, "Deep scan of target 2 queued."),
            (2, "Deep scan of target 2 queued, behind 2 scan(s)."),
        ],
    )
    async def test_queued(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
        scans_ahead: int,
        reply: str,
    ) -> None:
        overwatch_service_mock.request_scan.return_value = scans_ahead

        await click(view=view, label="Scan 2", interaction=press)

        overwatch_service_mock.request_scan.assert_awaited_once_with(target_id=12)
        assert ephemeral_reply(interaction=press) == reply

    async def test_already_queued(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.request_scan.side_effect = ScanAlreadyQueuedError(
            "already queued"
        )

        await click(view=view, label="Scan 1", interaction=press)

        assert ephemeral_reply(interaction=press) == (
            "Target 1 already has a scan queued or running."
        )

    async def test_removed_target_raises_and_answers_nothing(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.request_scan.side_effect = TargetNotFoundError("gone")

        with pytest.raises(TargetNotFoundError):
            await click(view=view, label="Scan 1", interaction=press)

        press.response.send_message.assert_not_awaited()


class TestRemove:
    async def test_remove_asks_for_confirmation(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        await click(view=view, label="Remove 2", interaction=press)

        press.response.edit_message.assert_awaited_once_with(
            content=(
                "Remove target 2?\n"
                f"2. generic · other · <{SEARCH_URL}> · search rtx 3060\n"
                "   no filters · last scan never · products 0"
            ),
            view=view,
        )
        assert [button.label for button in buttons(view=view)] == ["Remove", "Back"]
        overwatch_service_mock.remove_target.assert_not_awaited()

    async def test_back_restores_the_list(
        self,
        new_interaction: NewInteraction,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        await click(view=view, label="Remove 2", interaction=press)
        back_press = new_interaction()

        await click(view=view, label="Back", interaction=back_press)

        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=1)
        assert edited_content(interaction=back_press) == PAGE_ONE_TEXT
        assert "Scan 1" in [button.label for button in buttons(view=view)]
        overwatch_service_mock.remove_target.assert_not_awaited()

    async def test_remove_removes_the_held_target_and_redraws(
        self,
        new_interaction: NewInteraction,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        await click(view=view, label="Remove 2", interaction=press)
        remaining = OverwatchTargetPage(
            targets=(VIDEO_TARGET,), page_number=1, page_count=1
        )
        overwatch_service_mock.list_targets.return_value = remaining
        confirm_press = new_interaction()

        await click(view=view, label="Remove", interaction=confirm_press)

        overwatch_service_mock.remove_target.assert_awaited_once_with(target_id=12)
        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=1)
        confirm_press.response.edit_message.assert_awaited_once_with(
            content=view.render(), view=view
        )
        assert view.render().startswith("Overwatch targets, page 1/1\n1. ")

    async def test_removing_the_last_target_shows_the_empty_text(
        self,
        new_interaction: NewInteraction,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        view = OverwatchListView(
            overwatch_service=overwatch_service_mock,
            page=OverwatchTargetPage(
                targets=(VIDEO_TARGET,), page_number=1, page_count=1
            ),
        )
        await click(view=view, label="Remove 1", interaction=press)
        overwatch_service_mock.list_targets.return_value = EMPTY_PAGE
        confirm_press = new_interaction()

        await click(view=view, label="Remove", interaction=confirm_press)

        confirm_press.response.edit_message.assert_awaited_once_with(
            content=EMPTY_TEXT, view=None
        )
        assert view.is_finished()

    async def test_remove_on_page_two_shows_the_page_the_service_returns(
        self,
        new_interaction: NewInteraction,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        view = OverwatchListView(
            overwatch_service=overwatch_service_mock, page=PAGE_TWO
        )
        await click(view=view, label="Remove 6", interaction=press)
        overwatch_service_mock.list_targets.return_value = OverwatchTargetPage(
            targets=(VIDEO_TARGET,), page_number=1, page_count=1
        )
        confirm_press = new_interaction()

        await click(view=view, label="Remove", interaction=confirm_press)

        overwatch_service_mock.remove_target.assert_awaited_once_with(target_id=21)
        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=2)
        assert edited_content(interaction=confirm_press).startswith(
            "Overwatch targets, page 1/1\n1. "
        )
        assert [button.label for button in buttons(view=view)] == [
            "CSV 1",
            "Scan 1",
            "Remove 1",
            "◀ Prev",
            "Next ▶",
        ]

    async def test_removed_target_raises_and_redraws_nothing(
        self,
        new_interaction: NewInteraction,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        await click(view=view, label="Remove 1", interaction=press)
        overwatch_service_mock.remove_target.side_effect = TargetNotFoundError("gone")
        confirm_press = new_interaction()

        with pytest.raises(TargetNotFoundError):
            await click(view=view, label="Remove", interaction=confirm_press)

        confirm_press.response.edit_message.assert_not_awaited()
        overwatch_service_mock.list_targets.assert_not_awaited()


class TestCsv:
    async def test_csv_redraws_then_posts_the_file_in_the_channel(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.build_csv.return_value = TargetCsv(
            csv_file=CSV, product_count=37, products_left_out=0
        )

        await click(view=view, label="CSV 1", interaction=press)

        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=1)
        press.response.edit_message.assert_awaited_once_with(
            content=PAGE_ONE_TEXT, view=view
        )
        overwatch_service_mock.build_csv.assert_awaited_once_with(target_id=11)
        press.client.get_partial_messageable.assert_called_once_with(CHANNEL_ID)
        channel = channel_of(interaction=press)
        channel.send.assert_awaited_once()
        positional_arguments, keyword_arguments = channel.send.await_args
        assert positional_arguments[0] == (
            f"Overwatch CSV, target 1: <{URL}>, search 3060,"
            " filters Cena: max 300, Stāv.: lietota | products 37"
        )
        assert keyword_arguments["suppress_embeds"] is True
        attachment = keyword_arguments["file"]
        assert isinstance(attachment, discord.File)
        assert attachment.filename == CSV.filename
        assert attachment.fp.read() == CSV.content
        press.followup.send.assert_not_awaited()

    async def test_products_left_out_are_reported(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.build_csv.return_value = TargetCsv(
            csv_file=CSV, product_count=34, products_left_out=3
        )

        await click(view=view, label="CSV 2", interaction=press)

        positional_arguments, _ = channel_of(interaction=press).send.await_args
        assert positional_arguments[0] == (
            f"Overwatch CSV, target 2: <{SEARCH_URL}>, search rtx 3060 | products 34"
            "\n3 row(s) could not be built. See the log."
        )

    async def test_no_products(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.build_csv.return_value = TargetCsv(
            csv_file=None, product_count=0, products_left_out=0
        )

        await click(view=view, label="CSV 2", interaction=press)

        press.response.edit_message.assert_awaited_once()
        assert ephemeral_reply(interaction=press) == "Target 2 has no products yet."
        channel_of(interaction=press).send.assert_not_awaited()

    async def test_no_product_that_could_be_built(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.build_csv.return_value = TargetCsv(
            csv_file=None, product_count=0, products_left_out=4
        )

        await click(view=view, label="CSV 2", interaction=press)

        assert ephemeral_reply(interaction=press) == (
            "4 row(s) could not be built. See the log."
        )
        channel_of(interaction=press).send.assert_not_awaited()

    async def test_missing_permission_builds_nothing(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        press.app_permissions = discord.Permissions(send_messages=True)

        await click(view=view, label="CSV 1", interaction=press)

        assert ephemeral_reply(interaction=press) == (
            "I cannot post the CSV here: missing permission Attach Files."
        )
        press.response.edit_message.assert_not_awaited()
        overwatch_service_mock.build_csv.assert_not_awaited()

    async def test_failed_build_raises_after_the_redraw_and_posts_nothing(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.build_csv.side_effect = TargetNotFoundError("gone")

        with pytest.raises(TargetNotFoundError):
            await click(view=view, label="CSV 1", interaction=press)

        press.response.edit_message.assert_awaited_once()
        channel_of(interaction=press).send.assert_not_awaited()

    async def test_failed_redraw_builds_no_csv(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.list_targets.side_effect = RuntimeError("secret")

        with pytest.raises(RuntimeError):
            await click(view=view, label="CSV 1", interaction=press)

        overwatch_service_mock.build_csv.assert_not_awaited()
        channel_of(interaction=press).send.assert_not_awaited()


class TestOnError:
    @pytest.mark.parametrize("already_answered", [False, True])
    async def test_removed_target(
        self, view: OverwatchListView, press: MagicMock, already_answered: bool
    ) -> None:
        press.response.is_done.return_value = already_answered

        await view.on_error(press, TargetNotFoundError("gone"), view.children[0])

        assert ephemeral_reply(interaction=press) == REMOVED_TEXT
        assert press.followup.send.await_count == int(already_answered)

    @pytest.mark.parametrize("already_answered", [False, True])
    async def test_unexpected_error_has_no_internals(
        self,
        view: OverwatchListView,
        press: MagicMock,
        already_answered: bool,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        press.response.is_done.return_value = already_answered

        with caplog.at_level(logging.ERROR):
            await view.on_error(press, RuntimeError("secret"), view.children[0])

        assert ephemeral_reply(interaction=press) == UNEXPECTED_TEXT
        assert press.followup.send.await_count == int(already_answered)
        assert "RuntimeError: secret" in [
            record.getMessage() for record in caplog.records
        ]
