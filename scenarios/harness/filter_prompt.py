"""Picking filters in the filter prompt that /scrape and /overwatch add both show."""

from scenarios.harness.app import ScenarioApp
from scenarios.harness.driver import BotMessage

ADD_FILTER = "Add filter"
PRICE = "Cena"
CONDITION = "Stāv."
USED = "lietota"
# The two filters add_price_and_condition picks, as the bot writes them.
FILTER_LINES = "Cena: max 300, Stāv.: lietota"


async def set_price_maximum(
    *, app: ScenarioApp, prompt: BotMessage, maximum: str
) -> BotMessage:
    """Pick Cena and submit only a maximum; the prompt as the reply redrew it."""
    modal = await app.discord.choose(
        message=prompt, placeholder=ADD_FILTER, value=PRICE
    )
    reply = await app.discord.submit_modal(
        message=prompt, modal=modal, values=["", maximum]
    )
    return app.discord.message_from(reply=reply, previous=prompt)


async def set_condition_used(*, app: ScenarioApp, prompt: BotMessage) -> BotMessage:
    """Pick Stāv. and choose lietota; the prompt as last redrawn."""
    picker_reply = await app.discord.choose(
        message=prompt, placeholder=ADD_FILTER, value=CONDITION
    )
    picker = app.discord.message_from(reply=picker_reply, previous=prompt)
    chosen = await app.discord.choose(message=picker, placeholder=CONDITION, value=USED)
    return app.discord.message_from(reply=chosen, previous=picker)


async def add_price_and_condition(
    *, app: ScenarioApp, prompt: BotMessage
) -> BotMessage:
    """Cena max 300 and Stāv. lietota; the prompt as last redrawn."""
    prompt = await set_price_maximum(app=app, prompt=prompt, maximum="300")
    return await set_condition_used(app=app, prompt=prompt)
