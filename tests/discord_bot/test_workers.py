from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import discord
import pytest
from pytest_mock import MockerFixture

from src.app import (
    DescribedTarget,
    ErrorDetails,
    ErrorPage,
    ErrorSummary,
    ScanKind,
    ScanPage,
    ScanReportService,
    ScanStats,
    ScanStatus,
    ScanSummary,
)
from src.discord_bot.cogs.workers import WorkersCog
from src.discord_bot.error_view import ErrorDetailsView, ErrorListView
from src.discord_bot.scan_view import ScanListView, duration_text, scan_text
from tests.discord_bot.conftest import (
    NewInteraction,
    button_labeled,
    button_labels,
    buttons,
    ephemeral_reply,
    replaced_by,
    texts,
)

type ListCallback = Callable[
    [WorkersCog, discord.Interaction[discord.Client]], Awaitable[None]
]

LAYOUT_TEXT_LIMIT = 4000
URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
FINISHED_AT = datetime(2025, 11, 28, 19, 40, tzinfo=UTC)
VIDEO_CARDS = DescribedTarget(
    category_name="Video card",
    category_path="electronics/computers/completing-pc/video",
    target_url=URL,
    search="",
    filter_lines=("Cena: max 300",),
)
VIDEO_CARDS_TEXT = (
    f"### [Video card]({URL})\n"
    "-# electronics / computers / completing-pc / video\n"
    "**Filters:** Cena: max 300"
)
RUNNING = ScanSummary(
    scan_id=7,
    target=VIDEO_CARDS,
    kind=ScanKind.DEEP,
    status=ScanStatus.RUNNING,
    stats=ScanStats(
        activity="fetching details 12/85",
        pages_read=3,
        page_count=3,
        new_products=9,
        seen_products=41,
        snapshots_written=10,
        details_fetched=11,
        error_count=2,
        elapsed_seconds=252,
    ),
    finished_at=None,
)
QUEUED = ScanSummary(
    scan_id=8,
    target=DescribedTarget(
        category_name="",
        category_path="",
        target_url="https://www.ss.lv/lv/search-result/sell/?q=rtx",
        search="rtx",
        filter_lines=(),
    ),
    kind=ScanKind.MANUAL,
    status=ScanStatus.QUEUED,
    stats=ScanStats(activity="queued"),
    finished_at=None,
)
ERROR = ErrorSummary(
    error_id=UUID("1a2b3c4d-0000-4000-8000-000000000000"),
    error_type="SslvError",
    message="HTTP 404 | url=https://www.ss.lv/a.html",
)
ERROR_PAGE = ErrorPage(scan_id=7, errors=(ERROR,), page_number=2, page_count=2)


def scan_page(
    *scans: ScanSummary, page_number: int = 1, page_count: int = 1
) -> ScanPage:
    return ScanPage(scans=scans, page_number=page_number, page_count=page_count)


def error_details(*, stack_trace: str) -> ErrorDetails:
    return ErrorDetails(
        **ERROR.model_dump(), stack_trace=stack_trace, created_at=FINISHED_AT
    )


@pytest.fixture
def scan_report_service_mock(mocker: MockerFixture) -> AsyncMock:
    mock: AsyncMock = mocker.AsyncMock(spec=ScanReportService)
    mock.list_unended.return_value = scan_page(RUNNING, QUEUED)
    return mock


@pytest.fixture
def cog(
    scan_report_service_mock: AsyncMock, error_service_mock: AsyncMock
) -> WorkersCog:
    error_service_mock.list_for_scan.return_value = ERROR_PAGE
    return WorkersCog(
        scan_report_service=scan_report_service_mock, error_service=error_service_mock
    )


async def sent_list(
    *, cog: WorkersCog, command: str, interaction: MagicMock
) -> ScanListView:
    """The view the command answers with."""
    await invoke(cog=cog, command=command, interaction=interaction)
    interaction.response.send_message.assert_awaited_once()
    keyword_arguments = interaction.response.send_message.await_args.kwargs
    assert keyword_arguments["ephemeral"] is True
    view = keyword_arguments["view"]
    assert isinstance(view, ScanListView)
    return view


async def invoke(*, cog: WorkersCog, command: str, interaction: MagicMock) -> None:
    commands = {"running": cog.show_running, "history": cog.show_history}
    await cast(ListCallback, commands[command].callback)(cog, interaction)


async def press(
    *, view: discord.ui.LayoutView, label: str, interaction: MagicMock
) -> None:
    await button_labeled(view=view, label=label).callback(interaction)


class TestScanText:
    def test_a_running_scan(self) -> None:
        assert scan_text(scan=RUNNING) == (
            f"{VIDEO_CARDS_TEXT}\n"
            "**Deep scan** · fetching details 12/85 · 4m 12s\n"
            "-# Pages 3/3 · New 9 · Seen 41 · Snapshots 10"
        )

    def test_a_queued_scan_has_no_counts(self) -> None:
        assert scan_text(scan=QUEUED) == (
            "### `rtx` in [all of ss.lv](https://www.ss.lv/lv/search-result/sell/?q=rtx)"
            "\n**/scrape** · queued"
        )

    def test_a_scrape_counts_its_ads(self) -> None:
        scan = RUNNING.model_copy(update={"kind": ScanKind.MANUAL})

        assert scan_text(scan=scan).endswith("\n-# Pages 3/3 · Ads 11")

    @pytest.mark.parametrize(
        ("status", "activity", "shown"),
        [
            (ScanStatus.FINISHED, "", "finished"),
            (ScanStatus.PARTIAL, "", "stopped early"),
            (ScanStatus.FAILED, "", "failed"),
            (
                ScanStatus.INTERRUPTED,
                "listing page 2/3",
                "interrupted (listing page 2/3)",
            ),
        ],
    )
    def test_an_ended_scan(self, status: ScanStatus, activity: str, shown: str) -> None:
        scan = RUNNING.model_copy(
            update={
                "status": status,
                "finished_at": FINISHED_AT,
                "stats": RUNNING.stats.model_copy(update={"activity": activity}),
            }
        )

        assert scan_text(scan=scan).splitlines()[-2] == (
            f"**Deep scan** · {shown} · <t:1764358800:f> · took 4m 12s"
        )

    @pytest.mark.parametrize(
        ("seconds", "shown"),
        [(0.4, "0s"), (59.6, "1m 0s"), (252, "4m 12s"), (3_845, "1h 4m")],
    )
    def test_duration(self, seconds: float, shown: str) -> None:
        assert duration_text(seconds) == shown


class TestRunning:
    async def test_only_a_scan_with_errors_has_their_button(
        self, cog: WorkersCog, interaction: MagicMock
    ) -> None:
        view = await sent_list(cog=cog, command="running", interaction=interaction)

        assert texts(view) == [
            "## Running scans",
            scan_text(scan=RUNNING),
            scan_text(scan=QUEUED),
        ]
        assert button_labels(view=view) == ["2 errors", "Refresh"]

    async def test_nothing_runs(
        self,
        cog: WorkersCog,
        scan_report_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        scan_report_service_mock.list_unended.return_value = scan_page(page_count=0)

        await invoke(cog=cog, command="running", interaction=interaction)

        assert ephemeral_reply(interaction=interaction) == (
            "No scan is running or waiting."
        )

    async def test_refresh_shows_the_same_page_as_it_is_now(
        self,
        cog: WorkersCog,
        scan_report_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        scan_report_service_mock.list_unended.return_value = scan_page(
            RUNNING, page_number=2, page_count=2
        )
        view = await sent_list(cog=cog, command="running", interaction=interaction)
        assert button_labels(view=view)[1:] == ["◀ Previous", "Next ▶", "Refresh"]
        scan_report_service_mock.list_unended.return_value = scan_page(QUEUED)

        await press(view=view, label="Refresh", interaction=component_interaction)

        scan_report_service_mock.list_unended.assert_awaited_with(page_number=2)
        shown = replaced_by(interaction=component_interaction)
        assert texts(shown) == ["## Running scans", scan_text(scan=QUEUED)]
        assert view.is_finished()

    async def test_refresh_after_the_last_scan_ended(
        self,
        cog: WorkersCog,
        scan_report_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        view = await sent_list(cog=cog, command="running", interaction=interaction)
        scan_report_service_mock.list_unended.return_value = scan_page(page_count=0)

        await press(view=view, label="Refresh", interaction=component_interaction)

        assert texts(replaced_by(interaction=component_interaction)) == [
            "No scan is running or waiting."
        ]

    @pytest.mark.parametrize(
        "long_part",
        [
            {"search": "s" * 300, "filter_lines": ()},
            {"search": "", "filter_lines": tuple("F" * 100 for _ in range(10))},
        ],
        ids=["search", "filters"],
    )
    async def test_five_scans_with_long_texts_fit_a_message(
        self,
        cog: WorkersCog,
        scan_report_service_mock: AsyncMock,
        interaction: MagicMock,
        long_part: dict[str, object],
    ) -> None:
        target = VIDEO_CARDS.model_copy(
            update={
                "category_name": "c" * 1000,
                "category_path": "p" * 1000,
                "target_url": URL + "a" * (250 - len(URL)),
                **long_part,
            }
        )
        stats = ScanStats(
            activity="fetching details 600/600",
            pages_read=20,
            page_count=20,
            new_products=600,
            seen_products=600,
            snapshots_written=600,
            error_count=600,
            elapsed_seconds=35_999,
        )
        scan = RUNNING.model_copy(
            update={
                "target": target,
                "stats": stats,
                "status": ScanStatus.INTERRUPTED,
                "finished_at": FINISHED_AT,
            }
        )
        scan_report_service_mock.list_ended.return_value = scan_page(
            *[scan] * 5, page_number=9_998, page_count=9_999
        )

        view = await sent_list(cog=cog, command="history", interaction=interaction)

        assert view.content_length() < LAYOUT_TEXT_LIMIT


class TestHistory:
    async def test_the_ended_scans_without_refresh(
        self,
        cog: WorkersCog,
        scan_report_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        ended = RUNNING.model_copy(
            update={"status": ScanStatus.FINISHED, "finished_at": FINISHED_AT}
        )
        scan_report_service_mock.list_ended.return_value = scan_page(ended)

        view = await sent_list(cog=cog, command="history", interaction=interaction)

        assert texts(view)[0] == "## Finished scans"
        assert button_labels(view=view) == ["2 errors", "Hide shallow scans"]

    async def test_hiding_the_shallow_scans_starts_at_page_1_and_lasts_while_paging(
        self,
        cog: WorkersCog,
        scan_report_service_mock: AsyncMock,
        interaction: MagicMock,
        new_interaction: NewInteraction,
    ) -> None:
        list_ended = scan_report_service_mock.list_ended
        list_ended.return_value = scan_page(RUNNING, page_number=2, page_count=3)
        view = await sent_list(cog=cog, command="history", interaction=interaction)
        list_ended.assert_awaited_with(page_number=1, include_shallow=True)
        list_ended.return_value = scan_page(RUNNING, page_count=2)
        hide_press, next_press, show_press = (new_interaction() for _ in range(3))

        await press(view=view, label="Hide shallow scans", interaction=hide_press)

        list_ended.assert_awaited_with(page_number=1, include_shallow=False)
        hidden = replaced_by(interaction=hide_press)
        await press(view=hidden, label="Next ▶", interaction=next_press)
        list_ended.assert_awaited_with(page_number=2, include_shallow=False)
        second_page = replaced_by(interaction=next_press)
        await press(
            view=second_page, label="Show shallow scans", interaction=show_press
        )
        list_ended.assert_awaited_with(page_number=1, include_shallow=True)

    async def test_only_shallow_scans_can_be_shown_again(
        self,
        cog: WorkersCog,
        scan_report_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        scan_report_service_mock.list_ended.return_value = scan_page(RUNNING)
        view = await sent_list(cog=cog, command="history", interaction=interaction)
        scan_report_service_mock.list_ended.return_value = scan_page(page_count=0)

        await press(
            view=view, label="Hide shallow scans", interaction=component_interaction
        )

        hidden = replaced_by(interaction=component_interaction)
        assert texts(hidden) == [
            "## Finished scans",
            "Only shallow scans have finished so far.",
        ]
        assert button_labels(view=hidden) == ["Show shallow scans"]

    async def test_nothing_has_ended(
        self,
        cog: WorkersCog,
        scan_report_service_mock: AsyncMock,
        interaction: MagicMock,
    ) -> None:
        scan_report_service_mock.list_ended.return_value = scan_page(page_count=0)

        await invoke(cog=cog, command="history", interaction=interaction)

        assert ephemeral_reply(interaction=interaction) == "No scan has finished yet."


class TestErrors:
    async def test_the_button_sends_the_errors_in_a_message_of_their_own(
        self,
        cog: WorkersCog,
        error_service_mock: AsyncMock,
        interaction: MagicMock,
        component_interaction: MagicMock,
    ) -> None:
        view = await sent_list(cog=cog, command="running", interaction=interaction)

        await press(view=view, label="2 errors", interaction=component_interaction)

        error_service_mock.list_for_scan.assert_awaited_once_with(
            scan_id=7, page_number=1
        )
        component_interaction.response.edit_message.assert_not_awaited()
        keyword_arguments = (
            component_interaction.response.send_message.await_args.kwargs
        )
        assert keyword_arguments["ephemeral"] is True
        errors = keyword_arguments["view"]
        assert isinstance(errors, ErrorListView)
        assert texts(errors) == [
            "## Errors of the scan",
            "**SslvError** · `1a2b3c4d`\n`HTTP 404 | url=https://www.ss.lv/a.html`",
            "Page 2 of 2",
        ]
        assert button_labels(view=errors) == ["View", "◀ Previous", "Next ▶", "Back"]

    async def test_a_short_trace_is_in_the_message_and_back_returns_to_the_page(
        self,
        error_service_mock: AsyncMock,
        new_interaction: NewInteraction,
    ) -> None:
        error_service_mock.get.return_value = error_details(
            stack_trace="Traceback\n``` in it"
        )
        view = ErrorListView(page=ERROR_PAGE, error_service=error_service_mock)
        view_press, back_press = new_interaction(), new_interaction()

        await press(view=view, label="View", interaction=view_press)

        error_service_mock.get.assert_awaited_once_with(error_id=ERROR.error_id)
        details = replaced_by(interaction=view_press)
        assert texts(details) == [
            f"## SslvError\n```\n{ERROR.message}\n```\n"
            f"`{ERROR.error_id}` · <t:1764358800:f>",
            "```\nTraceback\n''' in it\n```",
        ]
        assert view_press.response.edit_message.await_args.kwargs["attachments"] == []
        error_service_mock.list_for_scan.return_value = ERROR_PAGE

        await press(view=details, label="Back", interaction=back_press)

        error_service_mock.list_for_scan.assert_awaited_once_with(
            scan_id=7, page_number=2
        )
        assert isinstance(replaced_by(interaction=back_press), ErrorListView)
        # The file of a long trace goes.
        assert back_press.response.edit_message.await_args.kwargs["attachments"] == []

    @pytest.mark.parametrize("position", [0, 1])
    async def test_each_view_button_opens_its_own_error(
        self,
        error_service_mock: AsyncMock,
        component_interaction: MagicMock,
        position: int,
    ) -> None:
        errors = (ERROR, ERROR.model_copy(update={"error_id": UUID(int=2)}))
        view = ErrorListView(
            page=ErrorPage(scan_id=7, errors=errors, page_number=1, page_count=1),
            error_service=error_service_mock,
        )

        async def get(*, error_id: UUID) -> ErrorDetails:
            return error_details(stack_trace="Traceback").model_copy(
                update={"error_id": error_id}
            )

        error_service_mock.get.side_effect = get
        view_buttons = [
            button for button in buttons(view=view) if button.label == "View"
        ]

        await view_buttons[position].callback(component_interaction)

        details = replaced_by(interaction=component_interaction)
        assert f"`{errors[position].error_id}`" in texts(details)[0]

    async def test_pages_of_errors_turn(
        self, error_service_mock: AsyncMock, new_interaction: NewInteraction
    ) -> None:
        other_error = ERROR.model_copy(update={"message": "HTTP 503"})
        first_page = ERROR_PAGE.model_copy(
            update={"page_number": 1, "errors": (other_error,)}
        )
        view = ErrorListView(page=first_page, error_service=error_service_mock)
        error_service_mock.list_for_scan.side_effect = [ERROR_PAGE, first_page]
        next_press, previous_press = new_interaction(), new_interaction()

        await press(view=view, label="Next ▶", interaction=next_press)

        error_service_mock.list_for_scan.assert_awaited_with(scan_id=7, page_number=2)
        last_page = replaced_by(interaction=next_press)
        assert "HTTP 404" in texts(last_page)[1]
        assert texts(last_page)[-1] == "Page 2 of 2"
        await press(view=last_page, label="◀ Previous", interaction=previous_press)
        error_service_mock.list_for_scan.assert_awaited_with(scan_id=7, page_number=1)
        shown_first = replaced_by(interaction=previous_press)
        assert "HTTP 503" in texts(shown_first)[1]
        assert texts(shown_first)[-1] == "Page 1 of 2"

    async def test_a_long_trace_is_a_file(
        self, error_service_mock: AsyncMock, component_interaction: MagicMock
    ) -> None:
        trace = "Traceback ā\n" * 1000
        error_service_mock.get.return_value = error_details(stack_trace=trace)
        view = ErrorListView(page=ERROR_PAGE, error_service=error_service_mock)

        await press(view=view, label="View", interaction=component_interaction)

        details = replaced_by(interaction=component_interaction)
        [attachment] = component_interaction.response.edit_message.await_args.kwargs[
            "attachments"
        ]
        assert attachment.filename == "error-1a2b3c4d.txt"
        assert attachment.fp.read().decode() == trace
        [shown_file] = [
            item
            for item in details.walk_children()
            if isinstance(item, discord.ui.File)
        ]
        assert shown_file.url == "attachment://error-1a2b3c4d.txt"
        assert not any("Traceback" in text for text in texts(details))

    async def test_long_texts_fit_a_message(
        self, error_service_mock: AsyncMock
    ) -> None:
        long_error = ERROR.model_copy(update={"message": "m" * 5000})
        page = ErrorPage(
            scan_id=7, errors=(long_error,) * 5, page_number=1, page_count=2
        )
        details = ErrorDetails(
            **long_error.model_dump(), stack_trace="t" * 2500, created_at=FINISHED_AT
        )

        errors = ErrorListView(page=page, error_service=error_service_mock)
        shown_details = ErrorDetailsView(
            details=details,
            trace_file=None,
            scan_id=7,
            page_number=1,
            error_service=error_service_mock,
        )

        assert errors.content_length() < LAYOUT_TEXT_LIMIT
        assert shown_details.content_length() < LAYOUT_TEXT_LIMIT
        assert len(buttons(view=errors)) == 8

    async def test_back_on_the_list_deletes_its_message(
        self, error_service_mock: AsyncMock, component_interaction: MagicMock
    ) -> None:
        view = ErrorListView(page=ERROR_PAGE, error_service=error_service_mock)

        await press(view=view, label="Back", interaction=component_interaction)

        component_interaction.response.defer.assert_awaited_once_with()
        component_interaction.delete_original_response.assert_awaited_once_with()
        assert view.is_finished()
