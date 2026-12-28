"""What reviewers report, in fixed classes, and what became of each finding."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Area(StrEnum):
    CORRECTNESS = "correctness"
    SECURITY = "security"
    DATA = "data"
    PERFORMANCE = "performance"
    TESTS = "tests"
    DOCS = "docs"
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


class Review(ReviewModel):
    """The whole answer of one reviewer."""

    findings: list[Finding]


class NumberedFinding(Finding):
    id: str
    reviewer: str


class Decision(ReviewModel):
    """What the builder did about a finding; no verdict until it is decided."""

    verdict: Verdict | None = None
    reason: str = ""


def decision_problems(
    *, findings: list[NumberedFinding], decisions: dict[str, Decision]
) -> list[str]:
    """Why the round is not decided yet, one line per problem."""
    known_ids = {finding.id for finding in findings}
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
            case Verdict.DUPLICATE if reason not in known_ids - {finding.id}:
                problems.append(
                    f"{finding.id}: a duplicate's reason is the other finding's id"
                )
            case _:
                pass
    return problems
