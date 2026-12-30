"""The settings the owner changes with /settings, in memory and in the database."""

import asyncio
import logging
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.clock import utc_now
from src.app.dto import SettingSummary
from src.app.exceptions import SettingInputError
from src.app.scan_schedule import ScanIntervals
from src.app.setting_declarations import (
    SETTING_DECLARATIONS,
    SettingDeclaration,
    SettingKey,
)
from src.db.repositories.protocols import SettingRepositoryProtocol

logger = logging.getLogger(__name__)


def parse_setting(*, declaration: SettingDeclaration, text: str) -> int:
    """The value typed; SettingInputError when it is unreadable or out of its limits."""
    kind = declaration.kind
    value = kind.parse(text)
    if value < declaration.minimum:
        raise SettingInputError(f"at least {kind.show(declaration.minimum)}")
    if value > declaration.maximum:
        raise SettingInputError(f"at most {kind.show(declaration.maximum)}")
    return value


def require_deep_longer_than_shallow(values: Mapping[SettingKey, int]) -> None:
    if (
        values[SettingKey.DEEP_SCAN_INTERVAL]
        <= values[SettingKey.SHALLOW_SCAN_INTERVAL]
    ):
        raise SettingInputError(
            "the deep scan interval must be longer than the shallow scan interval"
        )


class SettingsService:
    """`load` comes first: until then there are no values."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        setting_repository: SettingRepositoryProtocol,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.__session_factory = session_factory
        self.__setting_repository = setting_repository
        self.__now = now
        self.__values: dict[SettingKey, int] = {}
        # Two edits at once could each pass against the value the other one replaces.
        self.__editing = asyncio.Lock()

    async def load(self) -> None:
        async with self.__session_factory() as session:
            stored_settings = await self.__setting_repository.list_all(session=session)
        stored_values = {stored.key: stored.value for stored in stored_settings}
        self.__values = {key: stored_values[key] for key in SETTING_DECLARATIONS}

    def list_settings(self) -> tuple[SettingSummary, ...]:
        """Every declared setting, in the order they are declared."""
        return tuple(self.get_setting(key) for key in SETTING_DECLARATIONS)

    def get_setting(self, key: SettingKey) -> SettingSummary:
        declaration = SETTING_DECLARATIONS[key]
        return SettingSummary(
            key=key,
            name=declaration.name,
            value=declaration.kind.show(self.__values[key]),
            default=declaration.kind.show(declaration.default),
            input_hint=declaration.kind.input_hint,
        )

    def scan_intervals(self) -> ScanIntervals:
        return ScanIntervals(
            shallow=timedelta(minutes=self.__values[SettingKey.SHALLOW_SCAN_INTERVAL]),
            deep=timedelta(minutes=self.__values[SettingKey.DEEP_SCAN_INTERVAL]),
        )

    def log_retention(self) -> timedelta:
        return timedelta(days=self.__values[SettingKey.LOG_RETENTION])

    async def edit(self, *, key: SettingKey, text: str) -> None:
        """Store what the owner typed; SettingInputError, and no change, when it is refused."""
        value = parse_setting(declaration=SETTING_DECLARATIONS[key], text=text)
        async with self.__editing:
            new_values = self.__values | {key: value}
            require_deep_longer_than_shallow(new_values)
            async with self.__session_factory() as session:
                await self.__setting_repository.change_value(
                    session=session, key=key, value=value, updated_at=self.__now()
                )
                await session.commit()
                # Before the session closes: cut off there, the edit is stored already.
                self.__values = new_values
        logger.info("Setting changed: %s=%d", key, value)
