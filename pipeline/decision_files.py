"""The files in which the builder reads findings and decides on them."""

from collections.abc import Sequence
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from pipeline.errors import ActionNeededError
from pipeline.findings import (
    Decision,
    NumberedFinding,
    RoundResult,
    Verdict,
    decision_problems,
    describe_finding,
)

FINDINGS = TypeAdapter(list[NumberedFinding])
DECISIONS = TypeAdapter(dict[str, Decision])


def write_findings(*, directory: Path, findings: list[NumberedFinding]) -> None:
    """The findings, to read and to load, and an empty decision for each."""
    (directory / "findings.json").write_bytes(FINDINGS.dump_json(findings, indent=2))
    (directory / "findings.md").write_text(
        "\n\n".join(describe_finding(finding) for finding in findings) + "\n",
        encoding="utf-8",
    )
    (directory / "decisions.json").write_bytes(
        DECISIONS.dump_json({finding.id: Decision() for finding in findings}, indent=2)
    )


def read_decided(
    *,
    directory: Path,
    number: int,
    earlier_rounds: Sequence[RoundResult],
    request: str,
) -> RoundResult:
    """The findings with their decisions; raises `request` while one is missing."""
    findings = FINDINGS.validate_json((directory / "findings.json").read_bytes())
    decisions_path = directory / "decisions.json"
    try:
        decisions = DECISIONS.validate_json(decisions_path.read_bytes())
    except ValidationError as error:
        raise ActionNeededError(f"{decisions_path} is not valid: {error}") from None
    problems = decision_problems(
        findings=findings,
        decisions=decisions,
        earlier_original_ids=[
            finding_id
            for earlier in earlier_rounds
            for finding_id, decision in earlier.decisions.items()
            if decision.verdict is not Verdict.DUPLICATE
        ],
    )
    if problems:
        raise ActionNeededError("\n".join([request, "", *problems]))
    return RoundResult(number=number, findings=findings, decisions=decisions)
