"""Answers of the bot that must edit the message acted on, at once."""

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.owner import ShownMessage, require_edited_in_place
from scenarios.harness.discord.server import UPDATE_MESSAGE


def require_redrawn(
    *, app: ScenarioApp, message: ShownMessage, answer: ShownMessage, action: str
) -> None:
    """Refuse an answer that is a new message, or an edit after a deferral."""
    require_edited_in_place(message=message, answer=answer)
    assert app.server.last_callback_type == UPDATE_MESSAGE, action


async def click_to_redraw(
    *, app: ScenarioApp, message: ShownMessage, label: str
) -> None:
    """Click a button whose answer is to edit its own message at once."""
    answer = await message.click(label=label)
    require_redrawn(app=app, message=message, answer=answer, action=label)
