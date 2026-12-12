from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import OverwatchTargetRepository, StorageError
from tests.db.conftest import FIXED_NOW, AddTarget


@pytest.fixture
def repository() -> OverwatchTargetRepository:
    return OverwatchTargetRepository()


class TestOverwatchTargetRepository:
    async def test_add_and_get_by_id(
        self,
        session: AsyncSession,
        repository: OverwatchTargetRepository,
        add_target: AddTarget,
    ) -> None:
        target = await add_target()

        assert await repository.get_by_id(session=session, row_id=target.id) is target
        assert await repository.get_by_id(session=session, row_id=target.id + 1) is None

    async def test_list_active_leaves_out_deleted_and_is_oldest_first(
        self,
        session: AsyncSession,
        repository: OverwatchTargetRepository,
        add_target: AddTarget,
    ) -> None:
        newest = await add_target(created_at=FIXED_NOW + timedelta(hours=2))
        oldest = await add_target(created_at=FIXED_NOW)
        await add_target(created_at=FIXED_NOW - timedelta(hours=1), is_deleted=True)
        same_time_as_newest = await add_target(
            created_at=FIXED_NOW + timedelta(hours=2)
        )

        active = await repository.list_active(session=session)

        assert active == [oldest, newest, same_time_as_newest]

    async def test_mark_deleted_sets_both_fields(
        self,
        session: AsyncSession,
        repository: OverwatchTargetRepository,
        add_target: AddTarget,
    ) -> None:
        target = await add_target()
        deleted_at = FIXED_NOW + timedelta(days=1)

        await repository.mark_deleted(
            session=session, target=target, deleted_at=deleted_at
        )

        await session.refresh(target)
        assert target.is_deleted is True
        assert target.deleted_at == deleted_at
        assert await repository.list_active(session=session) == []

    async def test_second_mark_deleted_raises(
        self,
        session: AsyncSession,
        repository: OverwatchTargetRepository,
        add_target: AddTarget,
    ) -> None:
        target = await add_target()
        await repository.mark_deleted(
            session=session, target=target, deleted_at=FIXED_NOW
        )
        later = FIXED_NOW + timedelta(days=1)

        with pytest.raises(StorageError):
            await repository.mark_deleted(
                session=session, target=target, deleted_at=later
            )

        assert target.deleted_at == FIXED_NOW
