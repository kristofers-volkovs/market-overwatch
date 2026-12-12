"""Picking filters in the filter prompt that /scrape and /overwatch add both show."""

from scenarios.harness.app import ScenarioApp
from scenarios.harness.driver import BotMessage

ADD_FILTER = "Add filter"
PRICE = "Cena"
CONDITION = "Stāv."
USED = "lietota"
PRICE_MAXIMUM = "300"
# The two filters add_price_and_condition picks, as the bot writes them.
FILTER_LINES = f"Cena: max {PRICE_MAXIMUM}, Stāv.: lietota"


async def set_price_maximum(*, app: ScenarioApp, prompt: BotMessage) -> BotMessage:
    """Pick Cena and submit only PRICE_MAXIMUM; the prompt as the reply redrew it."""
    modal = await app.discord.choose(
        message=prompt, placeholder=ADD_FILTER, value=PRICE
    )
    reply = await app.discord.submit_modal(
        message=prompt, modal=modal, values=["", PRICE_MAXIMUM]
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
    """Cena max PRICE_MAXIMUM and Stāv. lietota; the prompt as last redrawn."""
    prompt = await set_price_maximum(app=app, prompt=prompt)
    return await set_condition_used(app=app, prompt=prompt)
