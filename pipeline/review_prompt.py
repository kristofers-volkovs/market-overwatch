"""What a reviewer session is asked."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pipeline.findings import Decision, NumberedFinding, Verdict

CHECKLISTS_DIRECTORY = Path(__file__).resolve().parent / "checklists"


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewPass:
    """What one reviewer session looks for: names of files in `checklists/`."""

    name: str
    checklists: tuple[str, ...]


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


def review_prompt(
    *,
    review_pass: ReviewPass,
    difference_path: Path,
    earlier_rounds: Sequence[RoundResult],
) -> str:
    parts = [
        "You review a change in this repository. Only report: change no file.",
        "Read CLAUDE.md, agent_docs/architecture.md, agent_docs/conventions.md and"
        ' "Issue classes" in agent_docs/pipeline.md, then the change in'
        f" {difference_path}. Read all of it, in parts if it is long. The working"
        " tree has the files as they are after the change: read what is around a"
        " changed line, its callers and its tests before you report it.",
        "Report every issue you can prove from the code and nothing you are unsure of."
        " The same issue in several places is one finding that names them all. At"
        " most fifteen `minor` ones, those that matter most. No finding is a good answer. `file` is relative to the repository, `line` is in"
        " the file as it is now, `evidence` quotes the code or names the input that"
        " goes wrong, `suggested_fix` is concrete.",
        "Look only for what is named below; other sessions look for the rest.",
        *(
            (CHECKLISTS_DIRECTORY / f"{checklist}.md").read_text(encoding="utf-8")
            for checklist in review_pass.checklists
        ),
    ]
    if earlier_rounds:
        parts.append(
            "The change is the fixes for earlier findings. Below is each one with what"
            " the builder decided. Check that every `fixed` one is really fixed and"
            " broke nothing. Do not raise any of the others again unless the reason"
            " given is wrong; then say why.\n\n"
            + "\n".join(
                earlier_finding_line(finding, decision=earlier.decisions[finding.id])
                for earlier in earlier_rounds
                for finding in earlier.findings
            )
        )
    return "\n\n".join(parts)


def earlier_finding_line(finding: NumberedFinding, *, decision: Decision) -> str:
    return (
        f"- {finding.id} {finding.file}:{finding.line} {finding.title}"
        f" [{decision.verdict}] {decision.reason}"
    )
