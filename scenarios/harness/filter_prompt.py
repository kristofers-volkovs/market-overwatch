"""The filter prompt that /scrape and /overwatch add both show."""

ADD_FILTER = "Add filter"
PRICE = "Cena"
CONDITION = "Stāv."
USED = "lietota"
PRICE_MAXIMUM = "300"
# The two filters add_price_and_condition (legacy/commands.py) picks, as the bot writes them.
FILTER_LINES = f"Cena: max {PRICE_MAXIMUM}, Stāv.: lietota"
