"""Step 4: rounds of reviews, and the builder's decision on every finding."""

from collections.abc import Sequence
from pathlib import Path

from pipeline.decision_files import read_decided, write_findings
from pipeline.errors import ActionNeededError
from pipeline.findings import NumberedFinding, Review, RoundResult, Verdict
from pipeline.git_repository import GitRepository
from pipeline.review_prompt import ReviewPass, review_prompt
from pipeline.review_sessions import ReviewSession, numbered_findings, run_sessions
from pipeline.reviewers import Reviewer
from pipeline.state import PipelineState, ReviewRound

MAXIMUM_ROUNDS = 3
# The whole change gets a session per checklist; the fixes after it are small.
FIRST_ROUND_PASSES = (
    ReviewPass(name="bugs", checklists=("bugs",)),
    ReviewPass(name="quality", checklists=("quality",)),
)
LATER_ROUND_PASSES = (ReviewPass(name="fixes", checklists=("bugs", "quality")),)


class ReviewStep:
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

    def advance(self, *, commit: str) -> None:
        """Return once the reviews are settled; raise what the builder has to do."""
        rounds = self.__state.rounds
        results = self.results()
        if rounds:
            if commit == rounds[-1].commit:
                if results[-1].decided(Verdict.FIXED):
                    raise ActionNeededError(
                        f"round {rounds[-1].number} is decided. Commit its fixes."
                    )
                return
            if len(rounds) == MAXIMUM_ROUNDS:
                return
        next_round = ReviewRound(
            number=len(rounds) + 1,
            since=self.__state.last_reviewed_commit(),
            commit=commit,
        )
        findings = self.__review(next_round, earlier_rounds=results)
        # Only now: a round with a part nobody reviewed starts over.
        self.__state.rounds.append(next_round)
        if findings:
            raise ActionNeededError(self.__ask_for_decisions(next_round))

    def results(self) -> list[RoundResult]:
        results: list[RoundResult] = []
        for review_round in self.__state.rounds:
            results.append(
                read_decided(
                    directory=self.__round_directory(review_round),
                    number=review_round.number,
                    earlier_rounds=results,
                    request=self.__ask_for_decisions(review_round),
                )
            )
        return results

    def __review(
        self, review_round: ReviewRound, *, earlier_rounds: Sequence[RoundResult]
    ) -> list[NumberedFinding]:
        """The findings of all sessions; the round is told who gave a review."""
        directory = self.__round_directory(review_round)
        directory.mkdir(parents=True, exist_ok=True)
        answers = run_sessions(
            self.__sessions(review_round, earlier_rounds=earlier_rounds),
            answer_model=Review,
            repository=self.__repository,
            commit=review_round.commit,
            directory=directory,
        )
        review_round.reviewer_models = answers.reviewer_models
        review_round.missing_reviews = answers.missing_reviews
        findings = numbered_findings(
            [
                (session.reviewer.name, finding)
                for session, review in answers.given
                for finding in review.findings
            ],
            id_prefix=str(review_round.number),
        )
        write_findings(directory=directory, findings=findings)
        return findings

    def __sessions(
        self, review_round: ReviewRound, *, earlier_rounds: Sequence[RoundResult]
    ) -> list[ReviewSession]:
        """Every reviewer with every pass of the round, its change written to a file."""
        is_first = review_round.number == 1
        difference_path = self.__round_directory(review_round) / "change.diff"
        difference_path.write_text(
            self.__repository.required_difference(
                since=review_round.since,
                paths=self.__state.review_paths if is_first else [],
            ),
            encoding="utf-8",
        )
        return [
            ReviewSession(
                reviewer=reviewer,
                pass_name=review_pass.name,
                prompt=review_prompt(
                    review_pass=review_pass,
                    difference_path=difference_path,
                    earlier_rounds=earlier_rounds,
                ),
            )
            for review_pass in (FIRST_ROUND_PASSES if is_first else LATER_ROUND_PASSES)
            for reviewer in self.__reviewers
        ]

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
