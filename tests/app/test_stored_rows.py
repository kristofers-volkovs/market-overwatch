from sqlalchemy.ext.asyncio import AsyncSession

from src.app.stored_rows import scan_target_from_stored
from src.products import FilterValue
from src.scrapers.protocols import ScanTarget
from tests.conftest import AddStoredTarget


class TestScanTargetFromStored:
    async def test_scan_target_from_stored(
        self, add_stored_target: AddStoredTarget, session: AsyncSession
    ) -> None:
        original = ScanTarget(
            source="sslv",
            category_path="electronics/computers/video",
            display_url="https://www.ss.lv/lv/electronics/computers/video/sell/",
            search="rtx 3060",
            filters=(
                FilterValue(
                    key="topt[8]", label="Cena", maximum="300", display="līdz 300"
                ),
                FilterValue(
                    key="opt[352]", label="Stāvoklis", value="1", display="lietota"
                ),
            ),
            payload={
                "list_url": "https://www.ss.lv/lv/electronics/computers/video/sell/"
            },
        )
        stored = await add_stored_target(target=original)
        await session.refresh(stored)

        assert scan_target_from_stored(target=stored) == original
