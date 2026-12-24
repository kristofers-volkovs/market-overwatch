"""The filter prompt that /scrape and /overwatch add both show."""

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.owner import ShownMessage

ADD_FILTER = "Add filter"
PRICE = "Cena"
CONDITION = "Stāv."
USED = "lietota"
MAXIMUM = "Maximum"
PRICE_MAXIMUM = "300"
# The two filters add_price_and_condition picks, as the bot writes them.
FILTER_LINES = f"{CONDITION}: {USED}, {PRICE}: max {PRICE_MAXIMUM}"


async def set_price_maximum(*, app: ScenarioApp, prompt: ShownMessage) -> ShownMessage:
    """Pick Cena and submit only PRICE_MAXIMUM; the redrawn prompt."""
    await prompt.choose(placeholder=ADD_FILTER, option=PRICE)
    return await app.discord.submit_modal(values={MAXIMUM: PRICE_MAXIMUM})


async def set_condition_used(*, prompt: ShownMessage) -> ShownMessage:
    """Pick Stāv. and choose lietota; the redrawn prompt."""
    picker = await prompt.choose(placeholder=ADD_FILTER, option=CONDITION)
    return await picker.choose(placeholder=CONDITION, option=USED)


async def add_price_and_condition(
    *, app: ScenarioApp, prompt: ShownMessage
) -> ShownMessage:
    """Stāv. lietota, then Cena max PRICE_MAXIMUM; the redrawn prompt."""
    prompt = await set_condition_used(prompt=prompt)
    return await set_price_maximum(app=app, prompt=prompt)
