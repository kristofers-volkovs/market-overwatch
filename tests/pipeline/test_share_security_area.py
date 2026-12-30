import pytest

from pipeline.findings import (
    Area,
    Decision,
    RoundResult,
    Verdict,
    share_security_area,
)
from tests.pipeline.builders import make_finding, number_finding


def round_of(
    finding_id: str, *, area: Area, duplicate_of: str | None = None
) -> RoundResult:
    decision = (
        Decision(verdict=Verdict.REJECTED, reason="as intended")
        if duplicate_of is None
        else Decision(verdict=Verdict.DUPLICATE, reason=duplicate_of)
    )
    return RoundResult(
        number=1,
        findings=[number_finding(make_finding(area=area), finding_id=finding_id)],
        decisions={finding_id: decision},
    )


class TestShareSecurityArea:
    @pytest.mark.parametrize(
        ("original_area", "duplicate_area"),
        [(Area.SECURITY, Area.DATA), (Area.DATA, Area.SECURITY)],
    )
    def test_goes_to_the_whole_group_across_rounds(
        self, original_area: Area, duplicate_area: Area
    ) -> None:
        results = share_security_area(
            [
                round_of("1-01", area=original_area),
                round_of("2-01", area=duplicate_area, duplicate_of="1-01"),
                round_of("3-01", area=Area.DATA, duplicate_of="1-01"),
                round_of("3-02", area=Area.DATA),
            ]
        )
        assert [result.findings[0].area for result in results] == [
            Area.SECURITY,
            Area.SECURITY,
            Area.SECURITY,
            Area.DATA,
        ]
