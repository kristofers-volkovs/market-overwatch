"""Findings for the pipeline tests."""

from pipeline.findings import Area, Finding, NumberedFinding, Origin, Severity


def make_finding(
    *,
    title: str = "wrong value",
    area: Area = Area.CORRECTNESS,
    origin: Origin = Origin.INTRODUCED,
) -> Finding:
    return Finding(
        title=title,
        area=area,
        origin=origin,
        severity=Severity.MAJOR,
        file="code.py",
        line=1,
        problem="the value is wrong",
        evidence="value = 2",
        suggested_fix="value = 1",
    )


def number_finding(finding: Finding, *, finding_id: str) -> NumberedFinding:
    return NumberedFinding(id=finding_id, reviewer="opus", **finding.model_dump())
