"""Step 4: rounds of reviews, and the builder's decision on every finding."""

import json
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from pipeline.errors import ActionNeededError
from pipeline.findings import (
    Decision,
    NumberedFinding,
    Review,
    Verdict,
    decision_problems,
)
from pipeline.git_repository import GitRepository
from pipeline.reviewers import REVIEWERS, Reviewer, review_with
from pipeline.state import PipelineState, ReviewRound

MAXIMUM_ROUNDS = 3
CHECKLISTS_DIRECTORY = Path(__file__).resolve().parent / "checklists"
BUGS = "bugs"
QUALITY = "quality"

FINDINGS = TypeAdapter(list[NumberedFinding])
DECISIONS = TypeAdapter(dict[str, Decision])


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewPass:
    """What one reviewer session looks for."""

    name: str
    checklists: tuple[str, ...]


# The whole change gets a session per checklist; the fixes after it are small.
FIRST_ROUND_PASSES = (
    ReviewPass(name=BUGS, checklists=(BUGS,)),
    ReviewPass(name=QUALITY, checklists=(QUALITY,)),
)
LATER_ROUND_PASSES = (ReviewPass(name="fixes", checklists=(BUGS, QUALITY)),)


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


class ReviewStep:
    def __init__(
        self,
        *,
        repository: GitRepository,
        state: PipelineState,
        directory: Path,
        reviewers: Sequence[Reviewer] = REVIEWERS,
    ) -> None:
        self.__repository = repository
        self.__state = state
        self.__directory = directory
        self.__reviewers = reviewers

    def advance(self) -> None:
        """Return once the reviews are settled; raise what the builder has to do."""
        head = self.__repository.head_commit()
        rounds = self.__state.rounds
        if rounds:
            latest = self.__decided_round(rounds[-1])
            if head == rounds[-1].commit:
                if latest.decided(Verdict.FIXED):
                    raise ActionNeededError(
                        f"round {latest.number} is decided. Commit its fixes."
                    )
                return
            if len(rounds) == MAXIMUM_ROUNDS:
                return
        since = rounds[-1].commit if rounds else self.__state.review_since
        next_round = ReviewRound(number=len(rounds) + 1, since=since, commit=head)
        findings = self.__review(next_round)
        # Only now: a round whose reviewer failed starts over.
        self.__state.rounds.append(next_round)
        if findings:
            raise ActionNeededError(self.__ask_for_decisions(next_round))

    def results(self) -> list[RoundResult]:
        return [self.__decided_round(each) for each in self.__state.rounds]

    def has_unreviewed_commits(self) -> bool:
        """Whether something was committed after the last round allowed."""
        return self.__state.rounds[-1].commit != self.__repository.head_commit()

    def __review(self, review_round: ReviewRound) -> list[NumberedFinding]:
        directory = self.__round_directory(review_round)
        directory.mkdir(parents=True, exist_ok=True)
        is_first = review_round.number == 1
        difference_path = directory / "change.diff"
        difference_path.write_text(
            self.__repository.difference(
                since=review_round.since,
                paths=self.__state.review_paths if is_first else [],
            ),
            encoding="utf-8",
        )
        passes = FIRST_ROUND_PASSES if is_first else LATER_ROUND_PASSES
        sessions = [
            (reviewer, review_pass)
            for reviewer in self.__reviewers
            for review_pass in passes
        ]

        def run_session(session: tuple[Reviewer, ReviewPass]) -> Review:
            reviewer, review_pass = session
            return self.__review_once(
                reviewer=reviewer,
                review_pass=review_pass,
                commit=review_round.commit,
                difference_path=difference_path,
            )

        with ThreadPoolExecutor(max_workers=len(sessions)) as executor:
            reviews = list(executor.map(run_session, sessions))
        found = [
            (reviewer.name, finding)
            for (reviewer, _), review in zip(sessions, reviews, strict=True)
            for finding in review.findings
        ]
        findings = [
            NumberedFinding(
                id=f"{review_round.number}-{number:02}",
                reviewer=reviewer_name,
                **finding.model_dump(),
            )
            for number, (reviewer_name, finding) in enumerate(found, start=1)
        ]
        self.__write_round(directory=directory, findings=findings)
        return findings

    def __review_once(
        self,
        *,
        reviewer: Reviewer,
        review_pass: ReviewPass,
        commit: str,
        difference_path: Path,
    ) -> Review:
        """One session's findings, kept so that a failed round repeats only the rest."""
        stem = (
            difference_path.parent / f"{reviewer.name}-{review_pass.name}-{commit[:12]}"
        )
        kept_path = stem.with_suffix(".json")
        if kept_path.exists():
            return Review.model_validate_json(kept_path.read_text(encoding="utf-8"))
        review = review_with(
            reviewer,
            prompt=self.__prompt(
                review_pass=review_pass, difference_path=difference_path
            ),
            directory=self.__repository.directory,
            files_stem=stem,
        )
        kept_path.write_text(review.model_dump_json(indent=2), encoding="utf-8")
        return review

    def __prompt(self, *, review_pass: ReviewPass, difference_path: Path) -> str:
        parts = [
            "You review a change in this repository. Only report: change no file.",
            "Read CLAUDE.md, agent_docs/architecture.md, agent_docs/conventions.md and"
            ' "Issue classes" in agent_docs/pipeline.md, then the change in'
            f" {difference_path}. Read all of it, in parts if it is long. The working"
            " tree has the files as they are after the change: read what is around a"
            " changed line, its callers and its tests before you report it.",
            "Report every issue you can prove from the code, each once, and nothing you"
            " are unsure of. No finding is a good answer. `file` is relative to the"
            " repository, `line` is in the file as it is now, `evidence` quotes the code"
            " or names the input that goes wrong, `suggested_fix` is concrete.",
            "Look only for what is named below; other sessions look for the rest.",
            *(
                (CHECKLISTS_DIRECTORY / f"{checklist}.md").read_text(encoding="utf-8")
                for checklist in review_pass.checklists
            ),
        ]
        if self.__state.rounds:
            parts.append(
                "The change is the fixes for earlier findings. Below is each one with"
                " what the builder decided. Check that every `fixed` one is really fixed"
                " and broke nothing. Do not raise a `rejected` one again unless its"
                " reason is wrong; then say why.\n\n" + self.__earlier_findings()
            )
        return "\n\n".join(parts)

    def __earlier_findings(self) -> str:
        return "\n".join(
            f"- {finding.id} {finding.file}:{finding.line} {finding.title}"
            f" [{decision.verdict}] {decision.reason}"
            for result in self.results()
            for finding in result.findings
            for decision in [result.decisions[finding.id]]
        )

    def __write_round(
        self, *, directory: Path, findings: list[NumberedFinding]
    ) -> None:
        (directory / "findings.json").write_bytes(
            FINDINGS.dump_json(findings, indent=2)
        )
        (directory / "findings.md").write_text(
            "\n\n".join(describe_finding(finding) for finding in findings) + "\n",
            encoding="utf-8",
        )
        (directory / "decisions.json").write_text(
            json.dumps(
                {finding.id: {"verdict": None, "reason": ""} for finding in findings},
                indent=2,
            ),
            encoding="utf-8",
        )

    def __decided_round(self, review_round: ReviewRound) -> RoundResult:
        directory = self.__round_directory(review_round)
        findings = FINDINGS.validate_json((directory / "findings.json").read_bytes())
        decisions_path = directory / "decisions.json"
        try:
            decisions = DECISIONS.validate_json(decisions_path.read_bytes())
        except ValidationError as error:
            raise ActionNeededError(f"{decisions_path} is not valid: {error}") from None
        problems = decision_problems(findings=findings, decisions=decisions)
        if problems:
            raise ActionNeededError(
                "\n".join([self.__ask_for_decisions(review_round), "", *problems])
            )
        return RoundResult(
            number=review_round.number, findings=findings, decisions=decisions
        )

    def __ask_for_decisions(self, review_round: ReviewRound) -> str:
        directory = self.__round_directory(review_round)
        return (
            f"review round {review_round.number} has findings. Read"
            f" {directory / 'findings.md'}. Check each against the code. Fix the right"
            " ones that this change introduced. Give every one a verdict and a reason in"
            f" {directory / 'decisions.json'}: {', '.join(Verdict)}. Commit the fixes."
        )

    def __round_directory(self, review_round: ReviewRound) -> Path:
        return self.__directory / f"round-{review_round.number}"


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
