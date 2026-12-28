import json
from pathlib import Path

import pytest

from pipeline.commands import CommandResult
from pipeline.errors import ActionNeededError
from pipeline.findings import Finding, Origin, Review, Verdict
from pipeline.review import MAXIMUM_ROUNDS, ReviewStep
from pipeline.reviewers import Reviewer
from pipeline.state import PipelineState
from tests.pipeline.builders import make_finding
from tests.pipeline.conftest import ThrowawayRepository

SUCCESS = CommandResult(exit_code=0, output="", errors="")


class ScriptedReviewer:
    """Answers every prompt with `findings`, or with `answer` when that is set."""

    def __init__(self) -> None:
        self.findings: list[Finding] = []
        self.answer: str | None = None
        self.changes_file: Path | None = None
        self.prompts: list[str] = []

    def ask(self, *, prompt: str, directory: Path, answer_path: Path) -> CommandResult:
        del directory
        self.prompts.append(prompt)
        answer = (
            Review(findings=self.findings).model_dump_json()
            if self.answer is None
            else self.answer
        )
        answer_path.write_text(answer, encoding="utf-8")
        if self.changes_file is not None:
            self.changes_file.write_text("changed", encoding="utf-8")
        return SUCCESS


class ReviewedBranch:
    """A feature branch, its review step and the one scripted reviewer."""

    def __init__(self, *, repository: ThrowawayRepository, directory: Path) -> None:
        self.repository = repository
        self.directory = directory
        self.reviewer = ScriptedReviewer()
        self.state = PipelineState(
            base="main",
            review_since=repository.common_commit("main"),
            review_paths=[],
            video_scenario=None,
            no_video_reason="nothing to see",
            fixes_bug=False,
        )
        self.step = ReviewStep(
            repository=repository,
            state=self.state,
            directory=directory,
            reviewers=[Reviewer(name="scripted", model="none", ask=self.reviewer.ask)],
        )

    def advance(self) -> None:
        self.step.advance(commit=self.repository.head_commit())

    @property
    def decisions_path(self) -> Path:
        return self.directory / f"round-{len(self.state.rounds)}" / "decisions.json"

    def decide(self, decisions: dict[str, dict[str, str]]) -> None:
        self.decisions_path.write_text(json.dumps(decisions), encoding="utf-8")

    def decide_all(self, verdict: Verdict, *, reason: str = "because") -> None:
        finding_ids = json.loads(self.decisions_path.read_text(encoding="utf-8"))
        self.decide(
            {
                finding_id: {"verdict": verdict, "reason": reason}
                for finding_id in finding_ids
            }
        )


@pytest.fixture
def branch(repository: ThrowawayRepository, tmp_path: Path) -> ReviewedBranch:
    repository.commit_file("code.py", text="value = 2\n")
    return ReviewedBranch(repository=repository, directory=tmp_path / "output")


class TestAdvance:
    def test_no_finding_settles_the_reviews(self, branch: ReviewedBranch) -> None:
        branch.advance()
        branch.advance()
        assert len(branch.state.rounds) == 1
        assert len(branch.reviewer.prompts) == 2  # bugs and quality, once
        change = branch.directory / "round-1" / "change.diff"
        assert "+value = 2" in change.read_text(encoding="utf-8")

    def test_undecided_findings_stop_it(self, branch: ReviewedBranch) -> None:
        branch.reviewer.findings = [make_finding()]
        with pytest.raises(ActionNeededError, match="round 1 has findings"):
            branch.advance()
        with pytest.raises(ActionNeededError, match="1-01: no verdict"):
            branch.advance()

    @pytest.mark.parametrize("verdict", [Verdict.REJECTED, Verdict.PRE_EXISTING])
    def test_nothing_fixed_settles_the_reviews(
        self, branch: ReviewedBranch, verdict: Verdict
    ) -> None:
        branch.reviewer.findings = [make_finding(origin=Origin.PRE_EXISTING)]
        with pytest.raises(ActionNeededError):
            branch.advance()
        branch.decide_all(verdict)
        branch.advance()
        assert len(branch.state.rounds) == 1

    def test_fixes_have_to_be_committed(self, branch: ReviewedBranch) -> None:
        branch.reviewer.findings = [make_finding()]
        with pytest.raises(ActionNeededError):
            branch.advance()
        branch.decide_all(Verdict.FIXED)
        with pytest.raises(ActionNeededError, match="Commit its fixes"):
            branch.advance()

    def test_the_next_round_sees_only_the_fixes(self, branch: ReviewedBranch) -> None:
        branch.reviewer.findings = [make_finding(title="value is two")]
        with pytest.raises(ActionNeededError):
            branch.advance()
        branch.decide_all(Verdict.FIXED, reason="now three")
        branch.repository.commit_file("code.py", text="value = 3\n")
        branch.reviewer.findings = []
        branch.advance()
        change = (branch.directory / "round-2" / "change.diff").read_text("utf-8")
        assert "-value = 2" in change
        assert "+value = 3" in change
        assert "value is two [fixed] now three" in branch.reviewer.prompts[-1]

    def test_a_duplicate_names_no_earlier_duplicate(
        self, branch: ReviewedBranch
    ) -> None:
        branch.reviewer.findings = [make_finding()]
        with pytest.raises(ActionNeededError):
            branch.advance()
        # Both sessions, bugs and quality, reported it.
        branch.decide(
            {
                "1-01": {"verdict": "fixed", "reason": ""},
                "1-02": {"verdict": "duplicate", "reason": "1-01"},
            }
        )
        branch.repository.commit_file("code.py", text="value = 3\n")
        with pytest.raises(ActionNeededError):
            branch.advance()

        branch.decide({"2-01": {"verdict": "duplicate", "reason": "1-02"}})
        with pytest.raises(ActionNeededError, match="not a duplicate itself"):
            branch.advance()
        branch.decide({"2-01": {"verdict": "duplicate", "reason": "1-01"}})
        branch.advance()

    def test_the_last_round_leaves_its_fixes_unreviewed(
        self, branch: ReviewedBranch
    ) -> None:
        branch.reviewer.findings = [make_finding()]
        for number in range(MAXIMUM_ROUNDS):
            with pytest.raises(ActionNeededError):
                branch.advance()
            branch.decide_all(Verdict.FIXED)
            branch.repository.commit_file("code.py", text=f"value = {number + 10}\n")
        branch.advance()
        assert len(branch.state.rounds) == MAXIMUM_ROUNDS
        assert len(branch.reviewer.prompts) == 2 + (MAXIMUM_ROUNDS - 1)

    @pytest.mark.parametrize("answer", ["looks good to me", ""])
    def test_an_unusable_answer_is_no_clean_review(
        self, branch: ReviewedBranch, answer: str
    ) -> None:
        branch.reviewer.answer = answer
        with pytest.raises(ActionNeededError, match="gave no usable review"):
            branch.advance()
        assert branch.state.rounds == []

    def test_nothing_to_review_is_no_clean_review(self, branch: ReviewedBranch) -> None:
        branch.state.review_paths = ["no_such_file.py"]
        with pytest.raises(ActionNeededError, match="nothing to review"):
            branch.advance()
        assert branch.reviewer.prompts == []

    def test_a_review_of_a_changed_tree_is_not_kept(
        self, branch: ReviewedBranch
    ) -> None:
        branch.reviewer.changes_file = branch.repository.directory / "code.py"
        with pytest.raises(ActionNeededError, match="changed while the pipeline ran"):
            branch.advance()
        prompts_before = len(branch.reviewer.prompts)

        branch.reviewer.changes_file = None
        branch.repository.run_git("checkout", "code.py")
        branch.advance()

        assert len(branch.reviewer.prompts) == prompts_before + 2
