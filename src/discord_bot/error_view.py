"""A scan's errors, and one of them in full."""

import io
from functools import partial
from uuid import UUID

import discord

from src.app import ErrorDetails, ErrorPage, ErrorService, ErrorSummary
from src.discord_bot.box_view import (
    WARNING_COLOUR,
    BoxItem,
    BoxView,
    page_line,
    paging_buttons,
)
from src.discord_bot.callback_button import CallbackButton
from src.discord_bot.formatting import as_code, shorten, timestamp_text

ERRORS_HEADING = "## Errors of the scan"
VIEW_LABEL = "View"
BACK_LABEL = "Back"
MAX_LISTED_MESSAGE_LENGTH = 300
# Together with the rest of the details under the 4000 characters of a message's texts.
MAX_SHOWN_MESSAGE_LENGTH = 1000
MAX_SHOWN_TRACE_LENGTH = 2500


def short_id(error_id: UUID) -> str:
    return str(error_id).partition("-")[0]


def error_text(*, error: ErrorSummary) -> str:
    message = shorten(text=error.message or "no text", limit=MAX_LISTED_MESSAGE_LENGTH)
    return f"**{error.error_type}** · {as_code(short_id(error.error_id))}\n{as_code(message)}"


def code_block(text: str) -> str:
    """The text as typed; three backticks in it would end the block."""
    shown = text.replace("`" * 3, "'" * 3)
    return f"```\n{shown}\n```"


class ErrorListView(BoxView):
    def __init__(self, *, page: ErrorPage, error_service: ErrorService) -> None:
        self.__error_service = error_service
        self.__page = page
        items: list[BoxItem] = [discord.ui.TextDisplay(ERRORS_HEADING)]
        for error in page.errors:
            view_error = partial(self.__show_details, error_id=error.error_id)
            items += [
                discord.ui.Separator(),
                discord.ui.TextDisplay(error_text(error=error)),
                discord.ui.ActionRow(
                    CallbackButton(label=VIEW_LABEL, on_click=view_error)
                ),
            ]
        items += [
            discord.ui.Separator(),
            *page_line(page_number=page.page_number, page_count=page.page_count),
            discord.ui.ActionRow(
                *paging_buttons(
                    page_number=page.page_number,
                    page_count=page.page_count,
                    show_page=self.__show_page,
                ),
                CallbackButton(label=BACK_LABEL, on_click=self.__delete_message),
            ),
        ]
        super().__init__(
            items=items, error_service=error_service, colour=WARNING_COLOUR
        )

    async def __show_page(
        self, *, interaction: discord.Interaction[discord.Client], page_number: int
    ) -> None:
        page = await self.__error_service.list_for_scan(
            scan_id=self.__page.scan_id, page_number=page_number
        )
        await self.replace_with(
            interaction=interaction,
            view=ErrorListView(page=page, error_service=self.__error_service),
        )

    async def __show_details(
        self, *, interaction: discord.Interaction[discord.Client], error_id: UUID
    ) -> None:
        details = await self.__error_service.get(error_id=error_id)
        trace_file = trace_attachment(details=details)
        await self.replace_with(
            interaction=interaction,
            view=ErrorDetailsView(
                details=details,
                trace_file=trace_file,
                scan_id=self.__page.scan_id,
                page_number=self.__page.page_number,
                error_service=self.__error_service,
            ),
            attachments=[] if trace_file is None else [trace_file],
        )

    async def __delete_message(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        """Back to the list of scans, which is still above this message."""
        await interaction.response.defer()
        await interaction.delete_original_response()
        self.stop()


def trace_attachment(*, details: ErrorDetails) -> discord.File | None:
    """The trace as a file when it is too long for the message."""
    if len(details.stack_trace) <= MAX_SHOWN_TRACE_LENGTH:
        return None
    return discord.File(
        io.BytesIO(details.stack_trace.encode("utf-8")),
        filename=f"error-{short_id(details.error_id)}.txt",
    )


class ErrorDetailsView(BoxView):
    """One error with its trace, in place of the page of errors it came from."""

    def __init__(
        self,
        *,
        details: ErrorDetails,
        trace_file: discord.File | None,
        scan_id: int,
        page_number: int,
        error_service: ErrorService,
    ) -> None:
        self.__scan_id = scan_id
        self.__page_number = page_number
        self.__error_service = error_service
        message = shorten(
            text=details.message or "no text", limit=MAX_SHOWN_MESSAGE_LENGTH
        )
        trace: BoxItem = (
            discord.ui.TextDisplay(code_block(details.stack_trace))
            if trace_file is None
            # A layout shows an attached file only where a component names it.
            else discord.ui.File(trace_file)
        )
        super().__init__(
            items=[
                discord.ui.TextDisplay(
                    f"## {details.error_type}\n{code_block(message)}\n"
                    f"{as_code(str(details.error_id))}"
                    f" · {timestamp_text(details.created_at)}"
                ),
                trace,
                discord.ui.ActionRow(
                    CallbackButton(label=BACK_LABEL, on_click=self.__show_list)
                ),
            ],
            error_service=error_service,
            colour=WARNING_COLOUR,
        )

    async def __show_list(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        page = await self.__error_service.list_for_scan(
            scan_id=self.__scan_id, page_number=self.__page_number
        )
        await self.replace_with(
            interaction=interaction,
            view=ErrorListView(page=page, error_service=self.__error_service),
            # The trace goes with the details.
            attachments=[],
        )
