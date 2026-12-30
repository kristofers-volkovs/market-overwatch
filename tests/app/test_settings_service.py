import asyncio
from datetime import timedelta

import pytest
from pytest_mock import MockerFixture
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app import SettingInputError, SettingKey, SettingsService
from src.app.scan_schedule import ScanIntervals
from src.db import SettingRepository, StorageError, StoredSetting
from tests.conftest import FIXED_NOW

DEEP_KEY = SettingKey.DEEP_SCAN_INTERVAL
SHALLOW_KEY = SettingKey.SHALLOW_SCAN_INTERVAL
RETENTION_KEY = SettingKey.LOG_RETENTION


async def stored_value(*, session: AsyncSession, key: SettingKey) -> int:
    stored = await session.get(StoredSetting, key, populate_existing=True)
    assert stored is not None
    return stored.value


class TestLoad:
    async def test_the_migration_stored_the_declared_defaults(
        self, settings_service: SettingsService
    ) -> None:
        settings = settings_service.list_settings()

        assert [(setting.name, setting.value) for setting in settings] == [
            ("Shallow scan interval", "1h"),
            ("Deep scan interval", "24h"),
            ("Log retention", "90d"),
        ]
        assert all(setting.value == setting.default for setting in settings)
        assert settings_service.scan_intervals() == ScanIntervals(
            shallow=timedelta(hours=1), deep=timedelta(hours=24)
        )
        assert settings_service.log_retention() == timedelta(days=90)


class TestEdit:
    @pytest.mark.parametrize(
        ("text", "minutes", "shown"),
        [
            ("90m", 90, "90m"),
            ("2h", 120, "2h"),
            (" 2 H ", 120, "2h"),
            ("45", 45, "45m"),
            ("1", 1, "1m"),
        ],
    )
    async def test_an_edit_applies_at_once_and_after_a_restart(
        self,
        settings_service: SettingsService,
        session_factory: async_sessionmaker[AsyncSession],
        session: AsyncSession,
        text: str,
        minutes: int,
        shown: str,
    ) -> None:
        await settings_service.edit(key=SHALLOW_KEY, text=text)

        assert settings_service.list_settings()[0].value == shown
        assert settings_service.scan_intervals().shallow == timedelta(minutes=minutes)
        stored = await session.get(StoredSetting, SHALLOW_KEY)
        assert stored is not None
        assert (stored.value, stored.updated_at) == (minutes, FIXED_NOW)
        restarted = SettingsService(
            session_factory=session_factory, setting_repository=SettingRepository()
        )
        await restarted.load()
        assert restarted.list_settings() == settings_service.list_settings()

    async def test_days(self, settings_service: SettingsService) -> None:
        await settings_service.edit(key=DEEP_KEY, text="7d")

        assert settings_service.scan_intervals().deep == timedelta(days=7)

    @pytest.mark.parametrize("text", ["30", "30d", " 30 D "])
    async def test_a_retention_is_a_number_of_days(
        self, settings_service: SettingsService, session: AsyncSession, text: str
    ) -> None:
        await settings_service.edit(key=RETENTION_KEY, text=text)

        assert settings_service.log_retention() == timedelta(days=30)
        assert settings_service.get_setting(RETENTION_KEY).value == "30d"
        assert await stored_value(session=session, key=RETENTION_KEY) == 30

    @pytest.mark.parametrize(
        ("key", "text", "reason"),
        [
            (SHALLOW_KEY, "soon", "give a time such as 90m, 2h or 1d"),
            (SHALLOW_KEY, "", "give a time such as 90m, 2h or 1d"),
            (SHALLOW_KEY, "1.5h", "give a time such as 90m, 2h or 1d"),
            (SHALLOW_KEY, "-5", "give a time such as 90m, 2h or 1d"),
            (SHALLOW_KEY, "0", "at least 1m"),
            (DEEP_KEY, "366d", "at most 8760h"),
            (RETENTION_KEY, "3m", "give a number of days such as 90d"),
            (RETENTION_KEY, "", "give a number of days such as 90d"),
            (RETENTION_KEY, "0", "at least 1d"),
            (RETENTION_KEY, "3651", "at most 3650d"),
            (
                SHALLOW_KEY,
                "1d",
                "the deep scan interval must be longer than the shallow scan interval",
            ),
            (
                DEEP_KEY,
                "1h",
                "the deep scan interval must be longer than the shallow scan interval",
            ),
        ],
    )
    async def test_a_refused_value_changes_nothing(
        self,
        settings_service: SettingsService,
        session: AsyncSession,
        key: SettingKey,
        text: str,
        reason: str,
    ) -> None:
        settings = settings_service.list_settings()

        with pytest.raises(SettingInputError) as refusal:
            await settings_service.edit(key=key, text=text)

        assert refusal.value.msg == reason
        assert settings_service.list_settings() == settings
        assert await stored_value(session=session, key=SHALLOW_KEY) == 60
        assert await stored_value(session=session, key=DEEP_KEY) == 1440
        assert await stored_value(session=session, key=RETENTION_KEY) == 90

    async def test_an_edit_that_is_not_stored_does_not_apply(
        self, settings_service: SettingsService, session: AsyncSession
    ) -> None:
        await session.execute(
            delete(StoredSetting).where(StoredSetting.key == SHALLOW_KEY)
        )

        with pytest.raises(StorageError):
            await settings_service.edit(key=SHALLOW_KEY, text="20m")

        assert settings_service.scan_intervals().shallow == timedelta(hours=1)

    async def test_an_edit_whose_commit_fails_does_not_apply(
        self,
        settings_service: SettingsService,
        session: AsyncSession,
        mocker: MockerFixture,
    ) -> None:
        mocker.patch.object(AsyncSession, "commit", side_effect=OSError("away"))

        with pytest.raises(OSError, match="away"):
            await settings_service.edit(key=SHALLOW_KEY, text="20m")

        assert await stored_value(session=session, key=SHALLOW_KEY) == 60
        assert settings_service.scan_intervals().shallow == timedelta(hours=1)

    async def test_an_edit_cut_off_once_it_is_stored_applies(
        self,
        settings_service: SettingsService,
        session: AsyncSession,
        mocker: MockerFixture,
    ) -> None:
        closing = mocker.patch.object(
            AsyncSession, "close", side_effect=asyncio.CancelledError
        )

        with pytest.raises(asyncio.CancelledError):
            await settings_service.edit(key=DEEP_KEY, text="3h")

        mocker.stop(closing)
        assert await stored_value(session=session, key=DEEP_KEY) == 180
        assert settings_service.scan_intervals().deep == timedelta(hours=3)

    async def test_of_two_edits_at_once_the_one_that_no_longer_fits_is_refused(
        self, settings_service: SettingsService, session: AsyncSession
    ) -> None:
        outcomes = await asyncio.gather(
            settings_service.edit(key=DEEP_KEY, text="3h"),
            settings_service.edit(key=SHALLOW_KEY, text="5h"),
            return_exceptions=True,
        )

        assert outcomes[0] is None
        assert isinstance(outcomes[1], SettingInputError)
        assert await stored_value(session=session, key=SHALLOW_KEY) == 60
        assert await stored_value(session=session, key=DEEP_KEY) == 180
