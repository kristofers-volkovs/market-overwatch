"""Step 5: may the finished branch be merged, and what are the risks?"""

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import takewhile
from pathlib import Path

from pydantic import TypeAdapter

from pipeline.decision_files import read_decided, write_findings
from pipeline.errors import ActionNeededError
from pipeline.findings import (
    MergeAssessment,
    NumberedFinding,
    ReviewModel,
    Risk,
    RoundResult,
    Verdict,
)
from pipeline.git_repository import GitRepository
from pipeline.review_prompt import merge_check_prompt
from pipeline.review_sessions import ReviewSession, numbered_findings, run_sessions
from pipeline.reviewers import Reviewer
from pipeline.state import MergeCheck, PipelineState

# In a row: the check, and one more after the builder's answer to its blockers.
MAXIMUM_BLOCKED_CHECKS = 2
ASSESSMENTS_FILENAME = "assessments.json"


class ReviewerAssessment(ReviewModel):
    """What one reviewer said in a merge check, its findings numbered."""

    model: str
    summary: str
    risks: list[Risk]
    findings: list[NumberedFinding]

    @property
    def blockers(self) -> list[NumberedFinding]:
        return [finding for finding in self.findings if finding.blocks_merge]


ASSESSMENTS = TypeAdapter(list[ReviewerAssessment])


@dataclass(frozen=True, slots=True, kw_only=True)
class MergeCheckResult:
    """A finished merge check; only its blockers need a decision."""

    commit: str
    assessments: list[ReviewerAssessment]
    blockers: RoundResult

    @property
    def is_blocked(self) -> bool:
        return bool(self.blockers.findings)


class MergeCheckStep:
    def __init__(
        self,
        *,
        repository: GitRepository,
        state: PipelineState,
        directory: Path,
        reviewers: Sequence[Reviewer],
    ) -> None:
        self.__repository = repository
        self.__state = state
        self.__directory = directory
        self.__reviewers = reviewers

    def replaces_rounds(self, *, commit: str, rounds: Sequence[RoundResult]) -> bool:
        """Whether this commit was checked, or answers a check that was blocked."""
        results = self.results(rounds=rounds)
        return bool(results) and (
            results[-1].commit == commit or results[-1].is_blocked
        )

    def advance(self, *, commit: str, rounds: Sequence[RoundResult]) -> None:
        """Return once there is a verdict; raise what the builder has to do."""
        results = self.results(rounds=rounds)
        if results:
            last = results[-1]
            if last.commit == commit:
                if not last.is_blocked:
                    return
                if last.blockers.decided(Verdict.FIXED):
                    raise ActionNeededError(
                        f"merge check {last.blockers.number} is decided."
                        " Commit its fixes."
                    )
            if blocked_in_a_row(results) >= MAXIMUM_BLOCKED_CHECKS:
                return
        next_check = MergeCheck(
            number=len(results) + 1,
            commit=commit,
            rounds_before=len(self.__state.rounds),
        )
        blockers = self.__check(
            next_check,
            earlier_rounds=[*rounds, *(result.blockers for result in results)],
        )
        # Only now: a check nobody answered starts over.
        self.__state.merge_checks.append(next_check)
        if blockers:
            raise ActionNeededError(self.__ask_for_decisions(next_check))

    def results(self, *, rounds: Sequence[RoundResult]) -> list[MergeCheckResult]:
        results: list[MergeCheckResult] = []
        for check in self.__state.merge_checks:
            directory = self.__check_directory(check)
            results.append(
                MergeCheckResult(
                    commit=check.commit,
                    assessments=ASSESSMENTS.validate_json(
                        (directory / ASSESSMENTS_FILENAME).read_bytes()
                    ),
                    blockers=read_decided(
                        directory=directory,
                        number=check.number,
                        earlier_rounds=[
                            *rounds,
                            *(result.blockers for result in results),
                        ],
                        request=self.__ask_for_decisions(check),
                    ),
                )
            )
        return results

    def __check(
        self, check: MergeCheck, *, earlier_rounds: Sequence[RoundResult]
    ) -> list[NumberedFinding]:
        """What blocks the merge; the check is told who gave an answer."""
        directory = self.__check_directory(check)
        directory.mkdir(parents=True, exist_ok=True)
        prompt = self.__prompt(directory=directory, earlier_rounds=earlier_rounds)
        answers = run_sessions(
            [
                ReviewSession(reviewer=reviewer, pass_name="merge", prompt=prompt)
                for reviewer in self.__reviewers
            ],
            answer_model=MergeAssessment,
            repository=self.__repository,
            commit=check.commit,
            directory=directory,
        )
        check.reviewer_models = answers.reviewer_models
        check.missing_reviews = answers.missing_reviews
        findings = numbered_findings(
            [
                (session.reviewer.name, finding)
                for session, answer in answers.given
                for finding in answer.findings
            ],
            id_prefix=f"M{check.number}",
        )
        assessments = [
            ReviewerAssessment(
                model=session.reviewer.model,
                summary=answer.summary,
                risks=answer.risks,
                findings=[
                    finding
                    for finding in findings
                    if finding.reviewer == session.reviewer.name
                ],
            )
            for session, answer in answers.given
        ]
        (directory / ASSESSMENTS_FILENAME).write_bytes(
            ASSESSMENTS.dump_json(assessments, indent=2)
        )
        blockers = [finding for finding in findings if finding.blocks_merge]
        write_findings(directory=directory, findings=blockers)
        return blockers

    def __prompt(
        self, *, directory: Path, earlier_rounds: Sequence[RoundResult]
    ) -> str:
        """The prompt, the changes it names written to files."""
        difference_path = directory / "change.diff"
        difference_path.write_text(
            self.__repository.required_difference(
                since=self.__state.review_since, paths=self.__state.review_paths
            ),
            encoding="utf-8",
        )
        unreviewed = self.__repository.difference(
            since=self.__state.last_reviewed_commit(), paths=[]
        )
        unreviewed_path = directory / "unreviewed.diff"
        unreviewed_path.write_text(unreviewed, encoding="utf-8")
        return merge_check_prompt(
            difference_path=difference_path,
            unreviewed_path=unreviewed_path if unreviewed else None,
            earlier_rounds=earlier_rounds,
        )

    def __ask_for_decisions(self, check: MergeCheck) -> str:
        directory = self.__check_directory(check)
        return (
            f"merge check {check.number} is blocked. Read {directory / 'findings.md'}."
            " Check each blocker against the code and give it a verdict and a reason in"
            f" {directory / 'decisions.json'}: {', '.join(Verdict)}. Commit the fixes,"
            " and fix nothing else. After"
            f" {MAXIMUM_BLOCKED_CHECKS} blocked checks in a row the owner decides."
        )

    def __check_directory(self, check: MergeCheck) -> Path:
        return self.__directory / f"merge-check-{check.number}"


def blocked_in_a_row(results: Sequence[MergeCheckResult]) -> int:
    """How many of the last checks were blocked, one after the other."""
    return len(list(takewhile(lambda result: result.is_blocked, reversed(results))))
