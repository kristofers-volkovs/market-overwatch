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


class PipelineState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base: str
    review_since: str
    review_paths: list[str]
    video_scenario: str | None
    no_video_reason: str | None
    fixes_bug: bool
    # Step name to the commit it passed at; any other commit has to pass it again.
    passed_at: dict[str, str] = {}
    rounds: list[ReviewRound] = []
    tests_failing_on_base: list[str] = []

    @classmethod
    def load(cls, *, directory: Path) -> Self:
        text = (directory / STATE_FILENAME).read_text(encoding="utf-8")
        return cls.model_validate_json(text)

    def save(self, *, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / STATE_FILENAME).write_text(
            self.model_dump_json(indent=2), encoding="utf-8"
        )
