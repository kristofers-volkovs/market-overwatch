"""The owner at the look-alike page: types, clicks and reads as in the real client.

Everything is done and read in the browser; the server only tells when the bot has
answered. Whatever cannot be done raises `ScenarioHarnessError` at once, listing what
is there.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Locator, Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from scenarios.harness.browser import scroll_to_newest_message
from scenarios.harness.discord.rules import layout_texts, with_nested
from scenarios.harness.discord.server import FakeDiscordServer
from scenarios.harness.discord.state import Interaction, Message, MessageOrigin
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.video import SILENT_NARRATOR, Narrator

# Guards: the bot and the page answer within milliseconds.
REPLY_TIMEOUT_SECONDS = 10.0
DRAW_TIMEOUT_SECONDS = 5.0
SAME_OPTION_PICKED = "Discord sends nothing when the shown option is picked again"
OPTIONAL_SELECT_PICKED_AGAIN = (
    "picking the shown option of an optional select again is not supported:"
    " what Discord does then is unknown"
)
# True, or what the page could not draw.
PAGE_SHOWS_REVISION = """
number => document.body.dataset.problem
    ?? Number(document.body.dataset.revision) >= number
"""
ARIA_LABELS = "nodes => nodes.map(node => node.getAttribute('aria-label'))"
BUTTONS_OF_NODES = """
nodes => nodes.map(node => ({label: node.textContent, disabled: node.disabled}))
"""


@dataclass(frozen=True, slots=True, kw_only=True)
class ShownButton:
    label: str
    disabled: bool


class PageSession:
    """The browser page together with the server that tells when it is up to date."""

    def __init__(
        self,
        *,
        browser_page: Page,
        server: FakeDiscordServer,
        command_errors: Sequence[Exception],
        narrator: Narrator = SILENT_NARRATOR,
    ) -> None:
        self.browser_page = browser_page
        self.look_alike_page = server.look_alike_page
        self.__server = server
        self.__command_errors = command_errors
        self.__narrator = narrator
        # How many of each list an error has named, or an earlier action left behind.
        self.__problems_told = 0
        self.__unexpected_problems_told = 0
        self.__command_errors_told = 0

    async def wait_until_drawn(self) -> None:
        """Wait until the page shows the server's latest state."""
        revision = self.look_alike_page.revision
        try:
            shows = await self.browser_page.wait_for_function(
                PAGE_SHOWS_REVISION, arg=revision, timeout=DRAW_TIMEOUT_SECONDS * 1000
            )
        except PlaywrightTimeoutError:
            raise self.__error_with_problems(
                f"the page did not show revision {revision}"
                f" within {DRAW_TIMEOUT_SECONDS} seconds"
            ) from None
        problem = await shows.json_value()
        if problem is not True:
            raise self.__error_with_problems(f"the page broke: {problem}")

    async def interact(
        self,
        *,
        action: str,
        perform: Callable[[], Awaitable[None]],
        why_nothing_sent: Callable[[], Awaitable[str]],
    ) -> Interaction:
        """Perform the action, then wait for the bot's answer and for the page to show it."""
        self.__raise_new_problem(action)
        self.__problems_told = len(self.__server.problems)
        self.__command_errors_told = len(self.__command_errors)
        await self.__narrator.show_action(action)
        number_before = await self.__last_interaction_number()
        try:
            await perform()
        except PlaywrightError as error:
            raise self.__error_with_problems(f"{action}: {error.message}") from error
        # The page sends while it handles the click or key, so by now it has or never will.
        number = await self.__last_interaction_number()
        if number == number_before:
            raise self.__error_with_problems(f"{action}: {await why_nothing_sent()}")

        def settled() -> Interaction | None:
            interaction = self.look_alike_page.interaction(number)
            if interaction is None or not interaction.settled.is_set():
                return None
            return interaction

        interaction = await self.wait_for(
            settled,
            name=action,
            missing="no answer",
            timeout_seconds=REPLY_TIMEOUT_SECONDS,
        )
        if interaction.expired:
            await self.wait_until_drawn()
            failure = self.browser_page.locator(
                f'[data-failed-interaction="{interaction.id}"]'
            )
            raise self.__error_with_problems(f"{action}: {await failure.inner_text()}")
        if interaction.original_response is not None:
            await self.__wait_until_no_longer_thinking(
                message_id=interaction.original_response.id, action=action
            )
        await self.wait_until_drawn()
        self.__raise_new_problem(action)
        await self.__narrator.show_newest_message()
        return interaction

    async def wait_for[Found](
        self,
        find: Callable[[], Found | None],
        *,
        name: str,
        missing: str,
        timeout_seconds: float,
    ) -> Found:
        """What `find` gives once it is not None; a new unexpected problem ends the wait."""
        try:
            async with asyncio.timeout(timeout_seconds):
                while True:
                    change = self.look_alike_page.next_change
                    found = find()
                    if found is not None:
                        return found
                    self.__raise_new_problem(name)
                    await change.wait()
        except TimeoutError:
            raise self.__error_with_problems(
                f"{name}: {missing} within {timeout_seconds} seconds"
            ) from None

    async def modal_title(self) -> str | None:
        await self.wait_until_drawn()
        dialog = self.browser_page.get_by_role("dialog")
        if await dialog.count() == 0:
            return None
        return await dialog.get_by_role("heading").inner_text()

    async def close_open_lists(self) -> None:
        """Close a list or command an earlier action left open; a modal is an error."""
        title = await self.modal_title()
        if title is not None:
            raise ScenarioHarnessError(f"the modal {title!r} is open over the page")
        # Escape closes one thing at a time: a select's list, then a half typed command.
        for _ in range(2):
            await self.browser_page.keyboard.press("Escape")

    async def __wait_until_no_longer_thinking(
        self, *, message_id: int, action: str
    ) -> None:
        def is_filled() -> bool | None:
            if not self.look_alike_page.has_message(message_id):
                return True  # the bot deleted it
            return None if self.look_alike_page.message(message_id).loading else True

        await self.wait_for(
            is_filled,
            name=action,
            missing='still "thinking", no answer',
            timeout_seconds=REPLY_TIMEOUT_SECONDS,
        )

    async def __last_interaction_number(self) -> int:
        number: int = await self.browser_page.evaluate(
            "Number(document.body.dataset.interactionNumber ?? 0)"
        )
        return number

    def __raise_new_problem(self, name: str) -> None:
        if len(self.__server.unexpected_problems) > self.__unexpected_problems_told:
            raise self.__error_with_problems(name)

    def __error_with_problems(self, text: str) -> ScenarioHarnessError:
        """The error with every problem and command error not yet told of."""
        problems = self.__server.problems[self.__problems_told :]
        errors = self.__command_errors[self.__command_errors_told :]
        self.__problems_told += len(problems)
        self.__unexpected_problems_told = len(self.__server.unexpected_problems)
        self.__command_errors_told += len(errors)
        return ScenarioHarnessError(
            "\n".join(
                [
                    text,
                    *problems,
                    *(f"{type(error).__name__}: {error}" for error in errors),
                ]
            )
        )


class ShownMessage:
    """One message on the page; reads are of its latest state."""

    def __init__(
        self, *, session: PageSession, message_id: int, callback_type: int | None = None
    ) -> None:
        self.__session = session
        self.__id = message_id
        self.__callback_type = callback_type
        self.__node = session.browser_page.locator(f'[data-entry-id="{message_id}"]')

    @property
    def id(self) -> int:
        return self.__id

    @property
    def callback_type(self) -> int | None:
        """How the bot answered the action that returned this; None without one."""
        return self.__callback_type

    async def wait_until_deleted(self) -> None:
        """The bot deletes a message only after it has answered the click."""
        await self.__session.wait_for(
            lambda: (
                None if self.__session.look_alike_page.has_message(self.__id) else 1
            ),
            name=f"message {self.__id}",
            missing="it was not deleted",
            timeout_seconds=REPLY_TIMEOUT_SECONDS,
        )
        await self.__session.wait_until_drawn()
        if await self.__node.count():
            raise ScenarioHarnessError("the page still shows the deleted message")

    @property
    def content(self) -> str:
        """As the bot sent it, from the server."""
        return self.__message.content

    @property
    def texts(self) -> list[str]:
        """The texts of a layout as the bot sent them, from the server."""
        return layout_texts(with_nested(self.__message.components))

    @property
    def ephemeral(self) -> bool:
        return self.__message.ephemeral

    @property
    def files(self) -> dict[str, bytes]:
        return dict(self.__message.files)

    @property
    def __message(self) -> Message:
        return self.__session.look_alike_page.message(self.__id)

    async def text(self) -> str:
        """As the page shows it: the text, marks of link previews and attachments."""
        await self.__session.wait_until_drawn()
        shown = await self.__node.locator(
            ".body, .text-display, .components .attachment"
        ).all_inner_texts()
        return "\n".join(filter(None, shown))

    async def has_components(self) -> bool:
        await self.__session.wait_until_drawn()
        return await self.__components.count() > 0

    async def buttons(self) -> list[ShownButton]:
        await self.__session.wait_until_drawn()
        return await shown_buttons(self.__buttons)

    async def options(self, *, placeholder: str) -> list[str]:
        """The labels a select offers when opened."""
        await self.__session.close_open_lists()
        select = await self.__select(placeholder=placeholder)
        await select.click()
        labels = await aria_labels(self.__options(placeholder=placeholder))
        await select.click()
        return labels

    async def click(self, *, label: str, below: str | None = None) -> ShownMessage:
        """Click a button; the message the bot answered with, or else this one.

        `below` tells buttons of one label apart: only the row right after that text of
        a layout counts.
        """
        await self.__session.close_open_lists()
        nodes = self.__buttons if below is None else await self.__buttons_below(below)
        place = "the message" if below is None else f"the row of {below!r}"
        buttons = await shown_buttons(nodes)
        number = position_of(
            name=label,
            names=[button.label for button in buttons],
            place=f"the buttons of {place}",
        )
        if buttons[number].disabled:
            shown = ", ".join(
                f"{button.label} (disabled)" if button.disabled else button.label
                for button in buttons
            )
            raise ScenarioHarnessError(
                f"button {label!r} is disabled; {place} has: {shown}"
            )
        return await self.__interact(
            action=f"button {label!r}",
            perform=nodes.nth(number).click,
            nothing_sent="the page sent nothing",
        )

    async def choose(self, *, placeholder: str, option: str) -> ShownMessage:
        """Pick an option by its label; the message answered with, or else this one."""
        await self.__session.close_open_lists()
        select = await self.__select(placeholder=placeholder)
        is_optional = await select.get_attribute("aria-required") == "false"
        await select.click()
        found = await node_named(
            nodes=self.__options(placeholder=placeholder),
            name=option,
            place=f"select {placeholder!r}",
        )
        return await self.__interact(
            action=f"option {option!r} of select {placeholder!r}",
            perform=found.click,
            nothing_sent=(
                OPTIONAL_SELECT_PICKED_AGAIN if is_optional else SAME_OPTION_PICKED
            ),
        )

    async def __buttons_below(self, text: str) -> Locator:
        """The buttons of the row that follows the layout's only text with `text`."""
        shown_texts = self.__components.locator(".text-display")
        texts = await shown_texts.all_inner_texts()
        matching = [number for number, shown in enumerate(texts) if text in shown]
        if len(matching) != 1:
            raise ScenarioHarnessError(
                f"{len(matching)} texts with {text!r}; the layout has: {texts}"
            )
        row = shown_texts.nth(matching[0]).locator("xpath=following-sibling::*[1]")
        return row.and_(self.__components.locator(".row")).get_by_role("button")

    @property
    def __buttons(self) -> Locator:
        return self.__components.get_by_role("button")

    @property
    def __components(self) -> Locator:
        return self.__node.get_by_role("group", name="Components")

    def __options(self, *, placeholder: str) -> Locator:
        listbox = self.__components.get_by_role("listbox", name=placeholder, exact=True)
        return listbox.get_by_role("option")

    async def __select(self, *, placeholder: str) -> Locator:
        await self.__session.wait_until_drawn()
        selects = self.__components.get_by_role("combobox")
        select = await node_named(
            nodes=selects, name=placeholder, place="the message's selects"
        )
        if await select.is_disabled():
            raise ScenarioHarnessError(f"select {placeholder!r} is disabled")
        return select

    async def __interact(
        self, *, action: str, perform: Callable[[], Awaitable[None]], nothing_sent: str
    ) -> ShownMessage:
        async def why_nothing_sent() -> str:
            return nothing_sent

        interaction = await self.__session.interact(
            action=action, perform=perform, why_nothing_sent=why_nothing_sent
        )
        return shown_message(
            session=self.__session, interaction=interaction, action=action
        )


class DiscordOwner:
    def __init__(
        self,
        *,
        page: Page,
        server: FakeDiscordServer,
        command_errors: Sequence[Exception],
        narrator: Narrator = SILENT_NARRATOR,
    ) -> None:
        self.__page = page
        self.__address = server.page_url
        self.__narrator = narrator
        self.__session = PageSession(
            browser_page=page,
            server=server,
            command_errors=command_errors,
            narrator=narrator,
        )
        self.__returned_ids: set[int] = set()  # of channel messages and follow-ups

    async def open(self) -> None:
        await self.__page.goto(self.__address)
        await self.__session.wait_until_drawn()

    async def command_menu(self, *, typed: str) -> dict[str, str]:
        """The commands offered for what is typed: name with its slash -> description."""
        await self.__type_in_message_box(typed)
        options = self.__menu("Commands")
        names = await aria_labels(options)
        descriptions = await options.locator(".option-description").all_inner_texts()
        return dict(zip(names, descriptions, strict=True))

    async def command(self, name: str, /, **options: str | int) -> ShownMessage:
        """Type a command by its full name, `overwatch add`; the message it ended up in.

        A command answered with a modal is not supported.
        """
        shown_name = f"/{name}"
        # Only the slash: the menu lists every command, also when this one is not there.
        await self.__type_in_message_box("/")
        entry = await node_named(
            nodes=self.__menu("Commands"), name=shown_name, place="the command menu"
        )
        await entry.click()
        form = self.__page.get_by_role("group", name=shown_name, exact=True)
        for option, value in options.items():
            await self.__fill_option(
                form=form, command=shown_name, option=option, value=str(value)
            )

        interaction = await self.__session.interact(
            action=shown_name,
            perform=partial(self.__page.keyboard.press, "Enter"),
            why_nothing_sent=self.__page.locator(".command-problem").inner_text,
        )
        return shown_message(
            session=self.__session, interaction=interaction, action=shown_name
        )

    async def modal_title(self) -> str | None:
        """The title of the open modal, None when there is none."""
        return await self.__session.modal_title()

    async def submit_modal(self, *, values: Mapping[str, str]) -> ShownMessage:
        """Fill the open modal by input label and submit it."""
        title = await self.__session.modal_title()
        if title is None:
            raise ScenarioHarnessError("no modal is open")
        action = f"modal {title!r}"
        dialog = self.__page.get_by_role("dialog")
        inputs = dialog.get_by_role("textbox")
        for label, value in values.items():
            field = await node_named(nodes=inputs, name=label, place=action)
            await field.fill(value)

        async def input_problems() -> str:
            return "; ".join(
                filter(None, await dialog.locator(".input-problem").all_inner_texts())
            )

        interaction = await self.__session.interact(
            action=action,
            perform=dialog.get_by_role("button", name="Submit", exact=True).click,
            why_nothing_sent=input_problems,
        )
        return shown_message(
            session=self.__session, interaction=interaction, action=action
        )

    async def next_channel_message(
        self, *, timeout_seconds: float = 5.0
    ) -> ShownMessage:
        """The next message the bot sent by itself, each returned once."""
        return await self.__next_message(
            is_wanted=lambda message: not message.from_interaction,
            name="channel message",
            timeout_seconds=timeout_seconds,
        )

    async def next_follow_up(self, *, timeout_seconds: float = 5.0) -> ShownMessage:
        """The next message sent as a follow-up to an interaction, each returned once.

        One that fills a deferred reply is that reply, which the action returned.
        """
        return await self.__next_message(
            is_wanted=lambda message: message.origin is MessageOrigin.FOLLOW_UP,
            name="follow-up",
            timeout_seconds=timeout_seconds,
        )

    async def screenshot(self, *, path: Path) -> None:
        """The page with its newest message in view; taken also when the page is broken."""
        try:
            await self.__session.wait_until_drawn()
        except Exception as error:
            try:
                await self.__take_screenshot(path=path)
            except Exception as screenshot_error:
                error.add_note(f"no screenshot: {screenshot_error}")
            raise
        await self.__take_screenshot(path=path)

    async def __take_screenshot(self, *, path: Path) -> None:
        await scroll_to_newest_message(self.__page)
        await self.__page.screenshot(path=path, animations="disabled")

    async def __next_message(
        self,
        *,
        is_wanted: Callable[[Message], bool],
        name: str,
        timeout_seconds: float,
    ) -> ShownMessage:
        def next_wanted() -> Message | None:
            for message in self.__session.look_alike_page.messages:
                if is_wanted(message) and message.id not in self.__returned_ids:
                    return message
            return None

        found = await self.__session.wait_for(
            next_wanted,
            name=name,
            missing="none was sent",
            timeout_seconds=timeout_seconds,
        )
        self.__returned_ids.add(found.id)
        await self.__session.wait_until_drawn()
        await self.__narrator.show_newest_message()
        return ShownMessage(session=self.__session, message_id=found.id)

    def __menu(self, name: str) -> Locator:
        listbox = self.__page.get_by_role("listbox", name=name, exact=True)
        return listbox.get_by_role("option")

    async def __type_in_message_box(self, text: str) -> None:
        await self.__session.close_open_lists()
        await self.__page.get_by_role("textbox", name="Message #").fill(text)

    async def __fill_option(
        self, *, form: Locator, command: str, option: str, value: str
    ) -> None:
        field = form.get_by_role("textbox", name=option, exact=True)
        # A required option's field is there from the start.
        if await field.count() == 0:
            entry = await node_named(
                nodes=self.__menu("Options"),
                name=option,
                place=f"{command}'s options",
            )
            await entry.click()
        await field.fill(value)


async def aria_labels(nodes: Locator) -> list[str]:
    labels: list[str] = await nodes.evaluate_all(ARIA_LABELS)
    return labels


async def node_named(*, nodes: Locator, name: str, place: str) -> Locator:
    names = await aria_labels(nodes)
    return nodes.nth(position_of(name=name, names=names, place=place))


async def shown_buttons(nodes: Locator) -> list[ShownButton]:
    shown = await nodes.evaluate_all(BUTTONS_OF_NODES)
    return [ShownButton(**button) for button in shown]


def position_of(*, name: str, names: Sequence[str], place: str) -> int:
    """Where the only one of that name is; the error lists what is there."""
    count = names.count(name)
    if count != 1:
        raise ScenarioHarnessError(
            f"{count or 'no'} {name!r} in {place}; it has:"
            f" {', '.join(names) or 'nothing'}"
        )
    return names.index(name)


def shown_message(
    *, session: PageSession, interaction: Interaction, action: str
) -> ShownMessage:
    # A modal is no message: the owner goes on with the one it was opened from.
    message = interaction.original_response or interaction.message
    if message is None:
        raise ScenarioHarnessError(f"{action} was answered with a modal, not a message")
    return ShownMessage(
        session=session,
        message_id=message.id,
        callback_type=interaction.callback_type,
    )
