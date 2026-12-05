"""Named scenario steps: a failure report says which step broke."""

import logging
from collections.abc import Generator
from contextlib import contextmanager

logger = logging.getLogger(__name__)


@contextmanager
def step(title: str) -> Generator[None]:
    logger.info("scenario step: %s", title)
    try:
        yield
    except Exception as exc:
        exc.add_note(f"scenario step failed: {title}")
        raise
