from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import OverwatchTargetRepository, StorageError
from tests.conftest import FIXED_NOW, AddStoredTarget


@pytest.fixture
def target_repository() -> OverwatchTargetRepository:
    return OverwatchTargetRepository()


class TestOverwatchTargetRepository:
    async def test_list_active_leaves_out_deleted_and_is_oldest_first(
        self,
        session: AsyncSession,
        target_repository: OverwatchTargetRepository,
        add_stored_target: AddStoredTarget,
    ) -> None:
        newest = await add_stored_target(created_at=FIXED_NOW + timedelta(hours=2))
        oldest = await add_stored_target(created_at=FIXED_NOW)
        await add_stored_target(
            created_at=FIXED_NOW - timedelta(hours=1), is_deleted=True
        )
        same_time_as_newest = await add_stored_target(
            created_at=FIXED_NOW + timedelta(hours=2)
        )

        active = await target_repository.list_active(session=session)

        assert active == [oldest, newest, same_time_as_newest]

    async def test_mark_deleted_sets_both_fields(
        self,
        session: AsyncSession,
        target_repository: OverwatchTargetRepository,
        add_stored_target: AddStoredTarget,
    ) -> None:
        target = await add_stored_target()
        deleted_at = FIXED_NOW + timedelta(days=1)

        await target_repository.mark_deleted(
            session=session, target=target, deleted_at=deleted_at
        )

        await session.refresh(target)
        assert target.is_deleted is True
        assert target.deleted_at == deleted_at
        assert await target_repository.list_active(session=session) == []

    async def test_second_mark_deleted_raises(
        self,
        session: AsyncSession,
        target_repository: OverwatchTargetRepository,
        add_stored_target: AddStoredTarget,
    ) -> None:
        target = await add_stored_target()
        await target_repository.mark_deleted(
            session=session, target=target, deleted_at=FIXED_NOW
        )
        later = FIXED_NOW + timedelta(days=1)

        with pytest.raises(StorageError):
            await target_repository.mark_deleted(
                session=session, target=target, deleted_at=later
            )

        assert target.deleted_at == FIXED_NOW
