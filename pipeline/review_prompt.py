"""What a reviewer session is asked."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pipeline.findings import Decision, NumberedFinding, RoundResult

CHECKLISTS_DIRECTORY = Path(__file__).resolve().parent / "checklists"


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewPass:
    """What one reviewer session looks for: names of files in `checklists/`."""

    name: str
    checklists: tuple[str, ...]


def review_prompt(
    *,
    review_pass: ReviewPass,
    difference_path: Path,
    earlier_rounds: Sequence[RoundResult],
) -> str:
    parts = [
        "You review a change in this repository. Only report: change no file.",
        "Read AGENTS.md, agent_docs/architecture.md, agent_docs/conventions.md and"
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
            f" given is wrong; then say why.\n\n{earlier_finding_lines(earlier_rounds)}"
        )
    return "\n\n".join(parts)


def merge_check_prompt(
    *,
    difference_path: Path,
    unreviewed_path: Path | None,
    earlier_rounds: Sequence[RoundResult],
    noted: Sequence[str],
) -> str:
    """`unreviewed_path` has the part of the change the reviews left out, if any.

    `noted` are the risks and small findings the owner is told of in any case.
    """
    parts = [
        "You decide whether a finished branch of this repository can be merged. Only"
        " report: change no file.",
        "Read AGENTS.md, agent_docs/architecture.md, agent_docs/conventions.md and"
        ' "Issue classes" in agent_docs/pipeline.md, then the whole change in'
        f" {difference_path}, in parts if it is long. The working tree has the files as"
        " they are after the change.",
    ]
    if unreviewed_path is not None:
        parts.append(
            f"The reviews did not cover all of the part in {unreviewed_path}. Check it as"
            " closely as a first review would, its callers and its tests included."
        )
    parts.append((CHECKLISTS_DIRECTORY / "merge.md").read_text(encoding="utf-8"))
    earlier_lines = earlier_finding_lines(earlier_rounds)
    if earlier_lines:
        parts.append(
            "Below is each earlier finding with what the builder decided. Raise one again"
            " only when it was not really fixed, or when the reason given is wrong and"
            " the problem still blocks the merge; then say what is wrong with the"
            f" reason.\n\n{earlier_lines}"
        )
    if noted:
        parts.append(
            "The merge check before this one was blocked. The owner is told of these"
            " risks and small findings of it in any case; do not repeat them:\n\n"
            + "\n".join(f"- {title}" for title in noted)
        )
    return "\n\n".join(parts)


def earlier_finding_lines(rounds: Sequence[RoundResult]) -> str:
    return "\n".join(
        earlier_finding_line(finding, decision=earlier.decisions[finding.id])
        for earlier in rounds
        for finding in earlier.findings
    )


def earlier_finding_line(finding: NumberedFinding, *, decision: Decision) -> str:
    return (
        f"- {finding.id} {finding.file}:{finding.line} {finding.title}"
        f" [{decision.verdict}] {decision.reason}"
    )
