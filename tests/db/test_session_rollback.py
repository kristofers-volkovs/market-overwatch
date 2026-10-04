import pytest
from sqlalchemy import column, func, select, table, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

PROBE_REVISION = "rollback-probe"
PROBE_COUNT = (
    select(func.count())
    .select_from(table("alembic_version"))
    .where(column("version_num") == PROBE_REVISION)
)
INSERT_PROBE = text("INSERT INTO alembic_version (version_num) VALUES (:version)")


class TestSessionRollback:
    @pytest.mark.parametrize("attempt", [1, 2])
    async def test_committed_row_does_not_leak_into_the_next_test(
        self, session_factory: async_sessionmaker[AsyncSession], attempt: int
    ) -> None:
        async with session_factory() as writer:
            assert await writer.scalar(PROBE_COUNT) == 0, (
                f"attempt {attempt} sees a row committed by an earlier test"
            )
            await writer.execute(INSERT_PROBE, {"version": PROBE_REVISION})
            await writer.commit()

        async with session_factory() as reader:
            assert await reader.scalar(PROBE_COUNT) == 1
