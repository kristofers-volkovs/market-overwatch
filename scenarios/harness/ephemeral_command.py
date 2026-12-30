"""Commands answered at once with a message only the owner sees."""

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.owner import ShownMessage
from scenarios.harness.discord.rules import SEND_MESSAGE


async def run_ephemeral(*, app: ScenarioApp, command: str) -> ShownMessage:
    """Type the command, without options; the message it sent."""
    reply = await app.owner.command(command)
    assert (reply.callback_type, reply.ephemeral) == (SEND_MESSAGE, True)
    return reply
