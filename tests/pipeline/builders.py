"""Findings for the pipeline tests."""

from pipeline.findings import (
    Area,
    Finding,
    NumberedFinding,
    Origin,
    Risk,
    RiskLevel,
    Severity,
)


def make_finding(
    *,
    title: str = "wrong value",
    area: Area = Area.CORRECTNESS,
    origin: Origin = Origin.INTRODUCED,
    severity: Severity = Severity.MAJOR,
) -> Finding:
    return Finding(
        title=title,
        area=area,
        origin=origin,
        severity=severity,
        file="code.py",
        line=1,
        problem="the value is wrong",
        evidence="value = 2",
        suggested_fix="value = 1",
    )


def number_finding(finding: Finding, *, finding_id: str) -> NumberedFinding:
    return NumberedFinding(id=finding_id, reviewer="opus", **finding.model_dump())


def make_risk(*, title: str = "old rows", area: Area = Area.DATA) -> Risk:
    return Risk(
        title=title,
        area=area,
        level=RiskLevel.HIGH,
        consequence="They are gone.",
        precaution="back up first",
    )
