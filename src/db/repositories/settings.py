"""Settings the owner changes from Discord."""

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.exceptions import StorageError
from src.db.models import StoredSetting
from src.db.repositories.base import BaseRepository


class SettingRepository(BaseRepository[StoredSetting, str]):
    _model = StoredSetting

    async def list_all(self, *, session: AsyncSession) -> list[StoredSetting]:
        return list((await session.scalars(select(StoredSetting))).all())

    async def change_value(
        self, *, session: AsyncSession, key: str, value: int, updated_at: datetime
    ) -> None:
        statement = (
            update(StoredSetting)
            .where(StoredSetting.key == key)
            .values(value=value, updated_at=updated_at)
            .returning(StoredSetting.key)
        )
        if await session.scalar(statement) is None:
            raise StorageError(f"No setting {key} is stored")
