"""Invoking the bot's commands and picking filters through the old Discord driver."""

from scenarios.harness.filter_prompt import (
    ADD_FILTER,
    CONDITION,
    PRICE,
    PRICE_MAXIMUM,
    USED,
)
from scenarios.harness.legacy.app import ScenarioApp
from scenarios.harness.legacy.driver import DEFERRED_REPLY, MESSAGE_REPLY, BotMessage


async def invoke_scrape(*, app: ScenarioApp, **options: str | int) -> BotMessage:
    """Invoke /scrape and read the message its deferred reply became."""
    reply = await app.discord.invoke("scrape", **options)
    assert reply.ephemeral is True, options
    return await app.discord.wait_for_original_response(reply=reply)


async def invoke_overwatch_add(*, app: ScenarioApp, **options: str) -> BotMessage:
    """Invoke /overwatch add and read the message its deferred reply became."""
    reply = await app.discord.invoke("overwatch add", **options)
    assert (reply.type, reply.ephemeral) == (DEFERRED_REPLY, True), options
    return await app.discord.wait_for_original_response(reply=reply)


async def invoke_overwatch_list(*, app: ScenarioApp) -> BotMessage:
    """Invoke /overwatch list; the ephemeral message it sent."""
    reply = await app.discord.invoke("overwatch list")
    assert (reply.type, reply.ephemeral) == (MESSAGE_REPLY, True)
    return app.discord.message_sent(reply=reply)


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
    """Stāv. lietota, then Cena max PRICE_MAXIMUM; the prompt as last redrawn."""
    prompt = await set_condition_used(app=app, prompt=prompt)
    return await set_price_maximum(app=app, prompt=prompt)
