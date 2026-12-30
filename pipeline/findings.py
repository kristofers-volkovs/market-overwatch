"""What reviewers report, in fixed classes, and what became of each finding."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Area(StrEnum):
    CORRECTNESS = "correctness"
    SECURITY = "security"
    DATA = "data"
    PERFORMANCE = "performance"
    TESTS = "tests"
    DOCUMENTATION = "documentation"
    BLOAT = "bloat"
    COMPLEXITY = "complexity"
    SPAGHETTI = "spaghetti"
    MODULARITY = "modularity"
    NAMING = "naming"


class Origin(StrEnum):
    INTRODUCED = "introduced"
    PRE_EXISTING = "pre-existing"


class Severity(StrEnum):
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"


class Verdict(StrEnum):
    FIXED = "fixed"
    REJECTED = "rejected"
    DUPLICATE = "duplicate"
    PRE_EXISTING = "pre-existing"


class RiskLevel(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ReviewModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Finding(ReviewModel):
    """One finding as the reviewer reports it."""

    title: str
    area: Area
    origin: Origin
    severity: Severity
    file: str
    line: int
    problem: str
    evidence: str
    suggested_fix: str

    @property
    def blocks_merge(self) -> bool:
        return self.origin is Origin.INTRODUCED and self.severity is not Severity.MINOR


class Review(ReviewModel):
    """The whole answer of one reviewer."""

    findings: list[Finding]


class Risk(ReviewModel):
    """What can go wrong after the merge although nothing is wrong with the code."""

    title: str
    area: Area
    level: RiskLevel
    consequence: str
    precaution: str


class MergeAssessment(Review):
    """The whole answer of one reviewer in a merge check."""

    summary: str
    risks: list[Risk]


class NumberedFinding(Finding):
    id: str
    reviewer: str


class Decision(ReviewModel):
    """What the builder did about a finding; no verdict until it is decided."""

    verdict: Verdict | None = None
    reason: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class RoundResult:
    """A finished round: its findings, each with what the builder decided."""

    number: int
    findings: list[NumberedFinding]
    decisions: dict[str, Decision]

    def decided(self, verdict: Verdict) -> list[NumberedFinding]:
        return [
            finding
            for finding in self.findings
            if self.decisions[finding.id].verdict is verdict
        ]


def share_security_area(results: Sequence[RoundResult]) -> list[RoundResult]:
    """The same results, where a finding is about security if a duplicate of it is.

    Two reviewers may put one problem in different areas; it is kept private then.
    """
    original_ids = {
        finding_id: (
            decision.reason.strip()
            if decision.verdict is Verdict.DUPLICATE
            else finding_id
        )
        for result in results
        for finding_id, decision in result.decisions.items()
    }
    private_ids = {
        original_ids[finding.id]
        for result in results
        for finding in result.findings
        if finding.area is Area.SECURITY
    }
    return [
        replace(
            result,
            findings=[
                finding.model_copy(update={"area": Area.SECURITY})
                if original_ids[finding.id] in private_ids
                else finding
                for finding in result.findings
            ],
        )
        for result in results
    ]


def describe_risk(risk: Risk) -> str:
    return (
        f"- **{risk.level} {risk.area}** {risk.title}. {risk.consequence}"
        f" Precaution: {risk.precaution}"
    )


def describe_finding(finding: NumberedFinding) -> str:
    return "\n".join(
        [
            f"## {finding.id} {finding.title}",
            "",
            f"{finding.severity} {finding.area}, {finding.origin}, by {finding.reviewer},"
            f" at {finding.file}:{finding.line}",
            "",
            f"- Problem: {finding.problem}",
            f"- Evidence: {finding.evidence}",
            f"- Suggested fix: {finding.suggested_fix}",
        ]
    )


def decision_problems(
    *,
    findings: Sequence[NumberedFinding],
    decisions: Mapping[str, Decision],
    earlier_original_ids: Collection[str],
) -> list[str]:
    """Why the round is not decided yet, one line per problem.

    A duplicate may name a finding of this round or, by `earlier_original_ids`, of one before.
    """
    known_ids = {finding.id for finding in findings}
    # Not a duplicate itself: two that name each other would leave both undecided.
    original_ids = set(earlier_original_ids) | {
        finding_id
        for finding_id, decision in decisions.items()
        if finding_id in known_ids and decision.verdict is not Verdict.DUPLICATE
    }
    problems = [
        f"{unknown}: no such finding" for unknown in decisions.keys() - known_ids
    ]
    for finding in findings:
        decision = decisions.get(finding.id, Decision())
        reason = decision.reason.strip()
        match decision.verdict:
            case None:
                problems.append(f"{finding.id}: no verdict")
            case Verdict.REJECTED if not reason:
                problems.append(f"{finding.id}: rejected without a reason")
            case Verdict.FIXED if finding.origin is Origin.PRE_EXISTING and not reason:
                problems.append(
                    f"{finding.id}: pre-existing, so not to be fixed here;"
                    " give the reason if it was"
                )
            case Verdict.PRE_EXISTING if (
                finding.origin is Origin.INTRODUCED and not reason
            ):
                problems.append(
                    f"{finding.id}: reported as introduced; how is it pre-existing?"
                )
            case Verdict.DUPLICATE if reason not in original_ids:
                problems.append(
                    f"{finding.id}: a duplicate's reason is the id of a finding that"
                    " is not a duplicate itself"
                )
    return problems
