"""The filter prompt that /scrape and /overwatch add both show."""

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.owner import ShownMessage
from scenarios.harness.redraw import require_redrawn

ADD_FILTER = "Add filter"
PRICE = "Cena"
CONDITION = "Stāv."
USED = "lietota"
MAXIMUM = "Maximum"
PRICE_MAXIMUM = "300"
# The two filters add_price_and_condition picks, as the bot writes them.
FILTER_LINES = f"{CONDITION}: {USED}, {PRICE}: max {PRICE_MAXIMUM}"


async def set_price_maximum(*, app: ScenarioApp, prompt: ShownMessage) -> ShownMessage:
    """Pick Cena and submit only PRICE_MAXIMUM; the prompt, edited in place."""
    await prompt.choose(placeholder=ADD_FILTER, option=PRICE)
    answer = await app.discord.submit_modal(values={MAXIMUM: PRICE_MAXIMUM})
    require_redrawn(app=app, message=prompt, answer=answer, action=PRICE)
    return prompt


async def set_condition_used(*, app: ScenarioApp, prompt: ShownMessage) -> ShownMessage:
    """Pick Stāv. and choose lietota; the prompt, edited in place."""
    for placeholder, option in ((ADD_FILTER, CONDITION), (CONDITION, USED)):
        answer = await prompt.choose(placeholder=placeholder, option=option)
        require_redrawn(app=app, message=prompt, answer=answer, action=option)
    return prompt


async def add_price_and_condition(
    *, app: ScenarioApp, prompt: ShownMessage
) -> ShownMessage:
    """Stāv. lietota, then Cena max PRICE_MAXIMUM; the prompt, edited in place."""
    prompt = await set_condition_used(app=app, prompt=prompt)
    return await set_price_maximum(app=app, prompt=prompt)
