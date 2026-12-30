"""What the pipeline remembers of a branch between two commands."""

from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict

STATE_FILENAME = "state.json"


class ReviewRound(BaseModel):
    """One round of reviews: the change since `since`, as it was at `commit`."""

    number: int
    since: str
    commit: str
    # The models that gave at least one review.
    reviewer_models: list[str] = []
    # As `ReviewSession.title` names them; that model was not available.
    missing_reviews: list[str] = []


class MergeCheck(BaseModel):
    """One merge check of the whole change, as it was at `commit`."""

    number: int
    commit: str
    # How many rounds there were before it.
    rounds_before: int
    reviewer_models: list[str] = []
    missing_reviews: list[str] = []


class PipelineState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base: str
    review_since: str
    review_paths: list[str]
    # `review_since` was given: code from before the branch is under review too.
    reviews_older_code: bool = False
    video_scenario: str | None
    no_video_reason: str | None
    fixes_bug: bool
    # Step name to the commit it passed at; any other commit has to pass it again.
    passed_at: dict[str, str] = {}
    rounds: list[ReviewRound] = []
    merge_checks: list[MergeCheck] = []
    tests_failing_on_base: list[str] = []

    def last_reviewed_commit(self) -> str:
        """What was committed after it, no reviewer has seen."""
        if self.merge_checks and self.merge_checks[-1].rounds_before == len(
            self.rounds
        ):
            return self.merge_checks[-1].commit
        return self.rounds[-1].commit if self.rounds else self.review_since

    @classmethod
    def load(cls, *, directory: Path) -> Self:
        text = (directory / STATE_FILENAME).read_text(encoding="utf-8")
        return cls.model_validate_json(text)

    def save(self, *, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / STATE_FILENAME).write_text(
            self.model_dump_json(indent=2), encoding="utf-8"
        )
