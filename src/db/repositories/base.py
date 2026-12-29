"""Generic add and lookup shared by every repository."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Base


class BaseRepository[ModelType: Base]:
    _model: type[ModelType]

    async def add(self, *, session: AsyncSession, instance: ModelType) -> ModelType:
        session.add(instance)
        await session.flush()
        return instance

    async def get_by_id(
        self, *, session: AsyncSession, row_id: int | UUID
    ) -> ModelType | None:
        return await session.get(self._model, row_id)
