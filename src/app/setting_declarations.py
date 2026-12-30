"""Every setting the owner changes with /settings: its name, kind, default and limits."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from src.app.exceptions import SettingInputError

MINUTES_PER_HOUR = 60
MINUTES_PER_DAY = 24 * MINUTES_PER_HOUR
MINUTES_BY_UNIT = {"": 1, "m": 1, "h": MINUTES_PER_HOUR, "d": MINUTES_PER_DAY}
DURATION_INPUT = re.compile(r"([0-9]+) ?([mhd]?)")
DAYS_INPUT = re.compile(r"([0-9]+) ?d?")


class SettingKey(StrEnum):
    """As stored in the `settings` table."""

    SHALLOW_SCAN_INTERVAL = "shallow_scan_interval_minutes"
    DEEP_SCAN_INTERVAL = "deep_scan_interval_minutes"
    LOG_RETENTION = "log_retention_days"


@dataclass(frozen=True, slots=True, kw_only=True)
class SettingKind:
    """How a value is typed and shown; it is stored as a whole number."""

    parse: Callable[[str], int]
    show: Callable[[int], str]
    input_hint: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SettingDeclaration:
    key: SettingKey
    name: str
    kind: SettingKind
    default: int
    minimum: int
    maximum: int


def parse_duration(text: str) -> int:
    """Minutes from `90m`, `2h`, `1d` or a bare number of minutes."""
    match = DURATION_INPUT.fullmatch(text.strip().lower())
    if match is None:
        raise SettingInputError("give a time such as 90m, 2h or 1d")
    number, unit = match.groups()
    return int(number) * MINUTES_BY_UNIT[unit]


def show_duration(minutes: int) -> str:
    """`24h` or `90m`, which `parse_duration` reads back."""
    hours, minutes_left = divmod(minutes, MINUTES_PER_HOUR)
    return f"{minutes}m" if minutes_left else f"{hours}h"


def parse_days(text: str) -> int:
    """Days from `90d` or a bare number of days."""
    match = DAYS_INPUT.fullmatch(text.strip().lower())
    if match is None:
        raise SettingInputError("give a number of days such as 90d")
    return int(match[1])


def show_days(days: int) -> str:
    return f"{days}d"


DURATION = SettingKind(
    parse=parse_duration,
    show=show_duration,
    input_hint="90m, 2h, 1d or a number of minutes",
)
DAYS = SettingKind(parse=parse_days, show=show_days, input_hint="90d or 90")

SETTING_DECLARATIONS = {
    declaration.key: declaration
    for declaration in (
        SettingDeclaration(
            key=SettingKey.SHALLOW_SCAN_INTERVAL,
            name="Shallow scan interval",
            kind=DURATION,
            default=MINUTES_PER_HOUR,
            minimum=1,
            maximum=365 * MINUTES_PER_DAY,
        ),
        SettingDeclaration(
            key=SettingKey.DEEP_SCAN_INTERVAL,
            name="Deep scan interval",
            kind=DURATION,
            default=MINUTES_PER_DAY,
            minimum=1,
            maximum=365 * MINUTES_PER_DAY,
        ),
        SettingDeclaration(
            key=SettingKey.LOG_RETENTION,
            name="Log retention",
            kind=DAYS,
            default=90,
            minimum=1,
            maximum=3650,
        ),
    )
}
