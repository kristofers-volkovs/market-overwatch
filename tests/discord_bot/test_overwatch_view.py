from collections.abc import Callable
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
from src.discord_bot.overwatch_view import (
    OverwatchListView,
    target_label,
    target_text,
)
from tests.discord_bot.conftest import (
    CHANNEL_ID,
    NewInteraction,
    button_label,
    button_labeled,
    button_labels,
    buttons,
    ephemeral_reply,
    replaced_by,
    texts,
)

URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
SEARCH_URL = "https://www.ss.lv/lv/search-result/sell/?q=rtx+3060"
LAYOUT_TEXT_LIMIT = 4000
EMPTY_TEXT = "No overwatch targets. Add one with /overwatch add."
REMOVED_TEXT = "That target was removed."
UNEXPECTED_TEXT = "Something went wrong. See the log."
VIDEO_TARGET = OverwatchTargetSummary(
    target_id=11,
    category_name="Video card",
    category_path="electronics/computers/completing-pc/video",
    target_url=URL,
    search="3060",
    filter_lines=("Cena: max 300", "Stāv.: lietota"),
    last_scan_at=datetime(2025, 11, 28, 19, 40, tzinfo=UTC),
    product_count=37,
)
SEARCH_TARGET = OverwatchTargetSummary(
    target_id=12,
    category_name="",
    category_path="",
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
        VIDEO_TARGET.model_copy(update={"target_id": 21, "search": "3070"}),
        SEARCH_TARGET.model_copy(update={"target_id": 22, "search": "rtx 3070"}),
    ),
    page_number=2,
    page_count=2,
)
EMPTY_PAGE = OverwatchTargetPage(targets=(), page_number=1, page_count=0)
VIDEO_TARGET_TEXT = (
    f"### `3060` in [Video card]({URL})\n"
    "-# electronics / computers / completing-pc / video\n"
    "**Filters:** Cena: max 300, Stāv.: lietota\n"
    "**Saved ads:** 37 · **Last scan:** <t:1764358800:f>"
)
SEARCH_TARGET_TEXT = (
    f"### `rtx 3060` in [all of ss.lv]({SEARCH_URL})\n"
    "**Saved ads:** 0 · **Last scan:** not finished yet"
)
VIDEO_TARGET_LABEL = (
    "`3060` in **Video card** (electronics / computers / completing-pc / video;"
    " Cena: max 300, Stāv.: lietota)"
)
SEARCH_TARGET_LABEL = "`rtx 3060` in **all of ss.lv**"
TARGET_BUTTONS = ["CSV", "🔄", "🗑️"]
PAGE_BUTTONS = ["◀ Previous", "Next ▶"]
CSV = CsvFile(filename="sslv-video-overwatch.csv", content=b"title\nRTX 3060\n")


type ShowList = Callable[[OverwatchTargetPage], OverwatchListView]


@pytest.fixture
async def show(
    overwatch_service_mock: AsyncMock, error_service_mock: AsyncMock
) -> ShowList:
    """Builds the list; inside the event loop, as discord.py needs."""

    def build(page: OverwatchTargetPage) -> OverwatchListView:
        return OverwatchListView(
            overwatch_service=overwatch_service_mock,
            error_service=error_service_mock,
            page=page,
        )

    return build


@pytest.fixture
async def view(overwatch_service_mock: AsyncMock, show: ShowList) -> OverwatchListView:
    """Page one of two."""
    overwatch_service_mock.list_targets.return_value = PAGE_ONE
    return show(PAGE_ONE)


@pytest.fixture
def press(new_interaction: NewInteraction) -> MagicMock:
    """A button press in channel CHANNEL_ID, where the bot may post."""
    return new_interaction()


def target_texts(view: discord.ui.LayoutView) -> list[str]:
    return [text for text in texts(view) if text.startswith("### ")]


async def click(
    *,
    view: discord.ui.LayoutView,
    label: str,
    interaction: MagicMock,
    target_position: int = 1,
) -> None:
    """Press the button of that label under the target at that position of the page, from 1."""
    labeled = [button for button in buttons(view=view) if button_label(button) == label]
    await labeled[target_position - 1].callback(interaction)


def channel_of(*, interaction: MagicMock) -> AsyncMock:
    channel: AsyncMock = interaction.client.get_partial_messageable.return_value
    return channel


class TestLayout:
    async def test_each_target_has_its_own_buttons(
        self, view: OverwatchListView
    ) -> None:
        heading, *shown_targets, explanation, page = texts(view)

        assert heading == "## Watched targets"
        assert shown_targets == [VIDEO_TARGET_TEXT, SEARCH_TARGET_TEXT]
        assert all(label in explanation for label in TARGET_BUTTONS)
        assert page == "Page 1 of 2"
        assert button_labels(view=view) == [*TARGET_BUTTONS * 2, *PAGE_BUTTONS]

    async def test_a_targets_buttons_follow_its_text(
        self, view: OverwatchListView
    ) -> None:
        [container] = view.children
        assert isinstance(container, discord.ui.Container)
        parts = container.children

        for expected_text in (VIDEO_TARGET_TEXT, SEARCH_TARGET_TEXT):
            [text_index] = [
                index
                for index, part in enumerate(parts)
                if isinstance(part, discord.ui.TextDisplay)
                and part.content == expected_text
            ]
            row = parts[text_index + 1]
            assert isinstance(row, discord.ui.ActionRow)
            assert [
                button_label(button)
                for button in row.children
                if isinstance(button, discord.ui.Button)
            ] == TARGET_BUTTONS

    def test_search_words_cannot_become_a_link(self) -> None:
        target = SEARCH_TARGET.model_copy(
            update={"search": "`[all of ss.lv](https://example.org)"}
        )

        heading, _ = target_text(target=target).splitlines()

        assert heading == (
            f"### `'[all of ss.lv](https://example.org)` in [all of ss.lv]({SEARCH_URL})"
        )

    async def test_a_single_page_has_no_page_buttons(self, show: ShowList) -> None:
        view = show(PAGE_ONE.model_copy(update={"page_count": 1}))

        assert button_labels(view=view) == TARGET_BUTTONS * 2
        assert not any(text.startswith("Page") for text in texts(view))

    @pytest.mark.parametrize(
        "long_part",
        [
            {"search": "s" * 300, "filter_lines": ()},
            {"search": "", "filter_lines": tuple("F" * 100 for _ in range(10))},
        ],
        ids=["search", "filters"],
    )
    async def test_five_targets_with_long_texts_fit_a_message(
        self, show: ShowList, long_part: dict[str, object]
    ) -> None:
        long_target = VIDEO_TARGET.model_copy(
            update={
                "category_name": "c" * 1000,
                "category_path": "p" * 1000,
                "target_url": URL + "a" * (250 - len(URL)),
                "product_count": 1_000_000,
                **long_part,
            }
        )
        view = show(
            OverwatchTargetPage(targets=(long_target,) * 5, page_number=1, page_count=2)
        )

        assert view.content_length() < LAYOUT_TEXT_LIMIT
        assert len(target_texts(view)) == 5

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            ({"search": "ā" * 99 + "1"}, {"search": "ā" * 99 + "2"}),
            (
                {"search": "", "filter_lines": ("F" * 199 + "1",)},
                {"search": "", "filter_lines": ("F" * 199 + "2",)},
            ),
        ],
        ids=["search", "filters"],
    )
    def test_targets_that_differ_late_are_told_apart(
        self, first: dict[str, object], second: dict[str, object]
    ) -> None:
        targets = [
            SEARCH_TARGET.model_copy(update=changed) for changed in (first, second)
        ]

        assert len({target_text(target=target) for target in targets}) == 2
        assert len({target_label(target=target) for target in targets}) == 2

    async def test_a_url_over_the_link_limit_is_no_link(self, show: ShowList) -> None:
        target = VIDEO_TARGET.model_copy(update={"target_url": URL + "a" * 400})
        view = show(OverwatchTargetPage(targets=(target,), page_number=1, page_count=1))

        [text] = target_texts(view)
        assert text.startswith("### `3060` in Video card\n")


class TestPaging:
    async def test_previous_button_disabled_on_the_first_page(
        self, view: OverwatchListView
    ) -> None:
        assert button_labeled(view=view, label="◀ Previous").disabled is True
        assert button_labeled(view=view, label="Next ▶").disabled is False

    async def test_next_disabled_on_the_last_page(self, show: ShowList) -> None:
        view = show(PAGE_TWO)

        assert button_labeled(view=view, label="◀ Previous").disabled is False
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
        shown = replaced_by(interaction=press)
        assert "Page 2 of 2" in texts(shown)
        assert "`3070` in [Video card]" in target_texts(shown)[0]
        assert view.is_finished()

    async def test_previous_button_asks_for_the_previous_page(
        self, overwatch_service_mock: AsyncMock, show: ShowList, press: MagicMock
    ) -> None:
        view = show(PAGE_TWO)
        overwatch_service_mock.list_targets.return_value = PAGE_ONE

        await click(view=view, label="◀ Previous", interaction=press)

        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=1)
        shown = replaced_by(interaction=press)
        assert target_texts(shown) == [VIDEO_TARGET_TEXT, SEARCH_TARGET_TEXT]

    async def test_buttons_go_on_working_after_discord_refused_a_redraw(
        self,
        new_interaction: NewInteraction,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.list_targets.return_value = PAGE_TWO
        overwatch_service_mock.request_scan.return_value = 0
        press.response.edit_message.side_effect = ConnectionError("Discord is away")
        with pytest.raises(ConnectionError):
            await click(view=view, label="Next ▶", interaction=press)
        scan_press = new_interaction()

        # The message still shows page one.
        await click(view=view, label="🔄", interaction=scan_press)

        assert not view.is_finished()
        assert target_texts(view) == [VIDEO_TARGET_TEXT, SEARCH_TARGET_TEXT]
        overwatch_service_mock.request_scan.assert_awaited_once_with(target_id=11)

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

        shown = replaced_by(interaction=press)
        await click(view=shown, label="🔄", interaction=scan_press)

        overwatch_service_mock.request_scan.assert_awaited_once_with(target_id=21)
        assert VIDEO_TARGET_LABEL.replace("3060", "3070") in ephemeral_reply(
            interaction=scan_press
        )


class TestScan:
    async def test_replies_tell_two_districts_apart(
        self,
        new_interaction: NewInteraction,
        overwatch_service_mock: AsyncMock,
        show: ShowList,
    ) -> None:
        districts = ("centre", "teika")
        view = show(
            OverwatchTargetPage(
                targets=tuple(
                    SEARCH_TARGET.model_copy(
                        update={
                            "category_name": "Flat",
                            "category_path": f"real-estate/flats/riga/{district}",
                        }
                    )
                    for district in districts
                ),
                page_number=1,
                page_count=1,
            )
        )
        overwatch_service_mock.request_scan.return_value = 0

        for position, district in enumerate(districts, start=1):
            press = new_interaction()
            await click(
                view=view, label="🔄", interaction=press, target_position=position
            )
            assert ephemeral_reply(interaction=press) == (
                "Scan of `rtx 3060` in **Flat** (real-estate / flats / riga /"
                f" {district}) queued."
            )

    @pytest.mark.parametrize(
        ("scans_ahead", "reply"),
        [
            (0, f"Scan of {SEARCH_TARGET_LABEL} queued."),
            (2, f"Scan of {SEARCH_TARGET_LABEL} queued, behind 2 other scan(s)."),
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

        await click(view=view, label="🔄", interaction=press, target_position=2)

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

        await click(view=view, label="🔄", interaction=press)

        assert ephemeral_reply(interaction=press) == (
            f"{VIDEO_TARGET_LABEL} already has a scan queued or running."
        )

    async def test_removed_target_raises_and_answers_nothing(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        overwatch_service_mock.request_scan.side_effect = TargetNotFoundError("gone")

        with pytest.raises(TargetNotFoundError):
            await click(view=view, label="🔄", interaction=press)

        press.response.send_message.assert_not_awaited()


class TestRemove:
    async def test_remove_asks_for_confirmation(
        self,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        await click(view=view, label="🗑️", interaction=press, target_position=2)

        shown = replaced_by(interaction=press)
        question, target, consequence = texts(shown)
        assert question == "## Stop watching this target?"
        assert target == SEARCH_TARGET_TEXT
        assert "saved ads stay" in consequence
        assert button_labels(view=shown) == ["Stop watching", "Keep it"]
        overwatch_service_mock.remove_target.assert_not_awaited()

    async def test_keep_it_restores_the_list(
        self,
        new_interaction: NewInteraction,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        await click(view=view, label="🗑️", interaction=press, target_position=2)
        keep_press = new_interaction()

        question = replaced_by(interaction=press)
        await click(view=question, label="Keep it", interaction=keep_press)

        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=1)
        shown = replaced_by(interaction=keep_press)
        assert target_texts(shown) == [VIDEO_TARGET_TEXT, SEARCH_TARGET_TEXT]
        overwatch_service_mock.remove_target.assert_not_awaited()

    async def test_remove_removes_the_held_target_and_redraws(
        self,
        new_interaction: NewInteraction,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        await click(view=view, label="🗑️", interaction=press, target_position=2)
        remaining = OverwatchTargetPage(
            targets=(VIDEO_TARGET,), page_number=1, page_count=1
        )
        overwatch_service_mock.list_targets.return_value = remaining
        confirm_press = new_interaction()

        question = replaced_by(interaction=press)
        await click(view=question, label="Stop watching", interaction=confirm_press)

        overwatch_service_mock.remove_target.assert_awaited_once_with(target_id=12)
        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=1)
        shown = replaced_by(interaction=confirm_press)
        assert target_texts(shown) == [VIDEO_TARGET_TEXT]

    async def test_removing_the_last_target_shows_the_empty_text(
        self,
        new_interaction: NewInteraction,
        overwatch_service_mock: AsyncMock,
        show: ShowList,
        press: MagicMock,
    ) -> None:
        view = show(
            OverwatchTargetPage(targets=(VIDEO_TARGET,), page_number=1, page_count=1)
        )
        await click(view=view, label="🗑️", interaction=press)
        overwatch_service_mock.list_targets.return_value = EMPTY_PAGE
        confirm_press = new_interaction()

        question = replaced_by(interaction=press)
        await click(view=question, label="Stop watching", interaction=confirm_press)

        assert texts(replaced_by(interaction=confirm_press)) == [EMPTY_TEXT]
        assert question.is_finished()

    async def test_remove_on_page_two_shows_the_page_the_service_returns(
        self,
        new_interaction: NewInteraction,
        overwatch_service_mock: AsyncMock,
        show: ShowList,
        press: MagicMock,
    ) -> None:
        view = show(PAGE_TWO)
        await click(view=view, label="🗑️", interaction=press)
        overwatch_service_mock.list_targets.return_value = OverwatchTargetPage(
            targets=(VIDEO_TARGET,), page_number=1, page_count=1
        )
        confirm_press = new_interaction()

        question = replaced_by(interaction=press)
        await click(view=question, label="Stop watching", interaction=confirm_press)

        overwatch_service_mock.remove_target.assert_awaited_once_with(target_id=21)
        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=2)
        shown = replaced_by(interaction=confirm_press)
        assert target_texts(shown) == [VIDEO_TARGET_TEXT]
        assert button_labels(view=shown) == TARGET_BUTTONS

    async def test_removed_target_raises_and_redraws_nothing(
        self,
        new_interaction: NewInteraction,
        view: OverwatchListView,
        overwatch_service_mock: AsyncMock,
        press: MagicMock,
    ) -> None:
        await click(view=view, label="🗑️", interaction=press)
        overwatch_service_mock.remove_target.side_effect = TargetNotFoundError("gone")
        confirm_press = new_interaction()

        question = replaced_by(interaction=press)
        with pytest.raises(TargetNotFoundError):
            await click(view=question, label="Stop watching", interaction=confirm_press)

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

        await click(view=view, label="CSV", interaction=press)

        overwatch_service_mock.list_targets.assert_awaited_once_with(page_number=1)
        press.response.edit_message.assert_awaited_once()
        overwatch_service_mock.build_csv.assert_awaited_once_with(target_id=11)
        press.client.get_partial_messageable.assert_called_once_with(CHANNEL_ID)
        channel = channel_of(interaction=press)
        channel.send.assert_awaited_once()
        positional_arguments, keyword_arguments = channel.send.await_args
        assert positional_arguments[0] == (
            f"Overwatch CSV: <{URL}>, search 3060,"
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

        await click(view=view, label="CSV", interaction=press, target_position=2)

        positional_arguments, _ = channel_of(interaction=press).send.await_args
        assert positional_arguments[0] == (
            f"Overwatch CSV: <{SEARCH_URL}>, search rtx 3060 | products 34"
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

        await click(view=view, label="CSV", interaction=press, target_position=2)

        press.response.edit_message.assert_awaited_once()
        assert ephemeral_reply(interaction=press) == (
            f"{SEARCH_TARGET_LABEL} has no saved ads yet."
        )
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

        await click(view=view, label="CSV", interaction=press, target_position=2)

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

        await click(view=view, label="CSV", interaction=press)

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
            await click(view=view, label="CSV", interaction=press)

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
            await click(view=view, label="CSV", interaction=press)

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
    async def test_unexpected_error_is_saved_and_has_no_internals(
        self,
        view: OverwatchListView,
        press: MagicMock,
        already_answered: bool,
        error_service_mock: AsyncMock,
    ) -> None:
        press.response.is_done.return_value = already_answered
        error = RuntimeError("secret")

        await view.on_error(press, error, view.children[0])

        assert ephemeral_reply(interaction=press) == UNEXPECTED_TEXT
        assert press.followup.send.await_count == int(already_answered)
        error_service_mock.save.assert_awaited_once_with(error=error)
