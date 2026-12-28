"""Step 4: rounds of reviews, and the builder's decision on every finding."""

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from pipeline.errors import ActionNeededError
from pipeline.findings import (
    Decision,
    NumberedFinding,
    Review,
    RoundResult,
    Verdict,
    decision_problems,
    describe_finding,
)
from pipeline.git_repository import GitRepository
from pipeline.review_prompt import ReviewPass, review_prompt
from pipeline.reviewers import Reviewer, review_with
from pipeline.state import PipelineState, ReviewRound

MAXIMUM_ROUNDS = 3
# The whole change gets a session per checklist; the fixes after it are small.
FIRST_ROUND_PASSES = (
    ReviewPass(name="bugs", checklists=("bugs",)),
    ReviewPass(name="quality", checklists=("quality",)),
)
LATER_ROUND_PASSES = (ReviewPass(name="fixes", checklists=("bugs", "quality")),)

FINDINGS = TypeAdapter(list[NumberedFinding])
DECISIONS = TypeAdapter(dict[str, Decision])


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
        since = rounds[-1].commit if rounds else self.__state.review_since
        next_round = ReviewRound(
            number=len(rounds) + 1,
            since=since,
            commit=commit,
            reviewer_models=[reviewer.model for reviewer in self.__reviewers],
        )
        findings = self.__review(next_round, earlier_rounds=results)
        # Only now: a round whose reviewer failed starts over.
        self.__state.rounds.append(next_round)
        if findings:
            raise ActionNeededError(self.__ask_for_decisions(next_round))

    def results(self) -> list[RoundResult]:
        results: list[RoundResult] = []
        for review_round in self.__state.rounds:
            results.append(self.__decided_round(review_round, earlier_rounds=results))
        return results

    def __review(
        self, review_round: ReviewRound, *, earlier_rounds: Sequence[RoundResult]
    ) -> list[NumberedFinding]:
        directory = self.__round_directory(review_round)
        directory.mkdir(parents=True, exist_ok=True)
        is_first = review_round.number == 1
        difference_path = directory / "change.diff"
        difference_path.write_text(
            self.__difference(
                review_round, paths=self.__state.review_paths if is_first else []
            ),
            encoding="utf-8",
        )
        prompts = {
            review_pass.name: review_prompt(
                review_pass=review_pass,
                difference_path=difference_path,
                earlier_rounds=earlier_rounds,
            )
            for review_pass in (FIRST_ROUND_PASSES if is_first else LATER_ROUND_PASSES)
        }
        sessions = [
            (reviewer, pass_name, prompt)
            for pass_name, prompt in prompts.items()
            for reviewer in self.__reviewers
        ]

        def run_session(session: tuple[Reviewer, str, str]) -> Review:
            reviewer, pass_name, prompt = session
            return self.__review_once(
                reviewer=reviewer,
                prompt=prompt,
                commit=review_round.commit,
                files_stem=directory
                / f"{reviewer.name}-{pass_name}-{review_round.commit[:12]}",
            )

        with ThreadPoolExecutor(max_workers=len(sessions)) as executor:
            reviews = list(executor.map(run_session, sessions))
        found = [
            (reviewer.name, finding)
            for (reviewer, _, _), review in zip(sessions, reviews, strict=True)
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
        write_round(directory=directory, findings=findings)
        return findings

    def __difference(self, review_round: ReviewRound, *, paths: Sequence[str]) -> str:
        difference = self.__repository.difference(since=review_round.since, paths=paths)
        if not difference:
            raise ActionNeededError(
                f"nothing to review: no change since {review_round.since}"
                f" in {', '.join(paths) or 'any file'}"
            )
        return difference

    def __review_once(
        self, *, reviewer: Reviewer, prompt: str, commit: str, files_stem: Path
    ) -> Review:
        """One session's findings, kept so that a failed round repeats only the rest."""
        kept_path = files_stem.with_suffix(".json")
        if kept_path.exists():
            return Review.model_validate_json(kept_path.read_text(encoding="utf-8"))
        review = review_with(
            reviewer,
            prompt=prompt,
            directory=self.__repository.directory,
            files_stem=files_stem,
        )
        self.__repository.require_unchanged(commit=commit)
        kept_path.write_text(review.model_dump_json(indent=2), encoding="utf-8")
        return review

    def __decided_round(
        self, review_round: ReviewRound, *, earlier_rounds: Sequence[RoundResult]
    ) -> RoundResult:
        directory = self.__round_directory(review_round)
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


def write_round(*, directory: Path, findings: list[NumberedFinding]) -> None:
    """The findings, to read and to load, and an empty decision for each."""
    (directory / "findings.json").write_bytes(FINDINGS.dump_json(findings, indent=2))
    (directory / "findings.md").write_text(
        "\n\n".join(describe_finding(finding) for finding in findings) + "\n",
        encoding="utf-8",
    )
    (directory / "decisions.json").write_bytes(
        DECISIONS.dump_json({finding.id: Decision() for finding in findings}, indent=2)
    )
