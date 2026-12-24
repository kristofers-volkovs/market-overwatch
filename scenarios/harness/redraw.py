"""Answers of the bot that must edit the message acted on."""

from scenarios.harness.discord.owner import ShownMessage
from scenarios.harness.discord.rules import UPDATE_MESSAGE
from scenarios.harness.errors import ScenarioHarnessError


def require_edited_in_place(*, message: ShownMessage, answer: ShownMessage) -> None:
    """Refuse an answer that is another message than the one acted on."""
    if answer.id != message.id:
        raise ScenarioHarnessError(
            f"the bot sent another message, {answer.content!r},"
            f" instead of editing {message.content!r}"
        )


def require_redrawn(
    *, message: ShownMessage, answer: ShownMessage, action: str
) -> None:
    """Refuse an answer that is a new message, or an edit after a deferral."""
    require_edited_in_place(message=message, answer=answer)
    assert answer.callback_type == UPDATE_MESSAGE, action


async def click_to_redraw(*, message: ShownMessage, label: str) -> None:
    """Click a button whose answer is to edit its own message at once."""
    answer = await message.click(label=label)
    require_redrawn(message=message, answer=answer, action=label)
