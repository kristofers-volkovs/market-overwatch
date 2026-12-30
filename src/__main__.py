"""Entry point: `python -m src` or the `market-overwatch` script."""

import asyncio
import logging
import signal
import sys

from src.composition import build_app
from src.configs import (
    Settings,
    configure_logging,
    error_context,
    handle_error,
)

logger = logging.getLogger(__name__)

BOOTSTRAP_LOGGING_LEVEL = "INFO"


async def run(*, settings: Settings) -> None:
    async with build_app(settings=settings) as app, app.bot:
        with error_context("running the Discord bot"):
            await app.bot.start(app.settings.DISCORD_BOT_TOKEN.get_secret_value())


def main() -> None:
    # asyncio turns Ctrl+C into an orderly shutdown, but only with this handler, which a
    # shell's background job lacks. SIGTERM goes the same way: a KeyboardInterrupt of our
    # own would cancel every task at once, before the last log records are saved.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, lambda *_: signal.raise_signal(signal.SIGINT))
    # Logging works before settings load, so a settings failure is logged too.
    configure_logging(level=BOOTSTRAP_LOGGING_LEVEL)
    try:
        with error_context("loading settings"):
            settings = Settings()
        configure_logging(level=settings.LOGGING_LEVEL)
        asyncio.run(run(settings=settings))
    except KeyboardInterrupt:
        logger.info("Interrupted; shut down cleanly")
    except Exception as exc:
        handle_error(exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
