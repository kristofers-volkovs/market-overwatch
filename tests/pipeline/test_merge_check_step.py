import json
from pathlib import Path

import pytest

from pipeline.errors import ActionNeededError
from pipeline.findings import Decision, Origin, RoundResult, Severity, Verdict
from pipeline.merge_check import MergeCheckResult, MergeCheckStep
from pipeline.reviewers import Reviewer
from pipeline.state import PipelineState, ReviewRound
from tests.pipeline.builders import make_finding, make_risk, number_finding
from tests.pipeline.conftest import ThrowawayRepository
from tests.pipeline.scripted_reviewer import EVERY_PROMPT, ScriptedReviewer

EARLIER_ROUND = RoundResult(
    number=1,
    findings=[number_finding(make_finding(title="old one"), finding_id="1-01")],
    decisions={"1-01": Decision(verdict=Verdict.REJECTED, reason="as intended")},
)


class CheckedBranch:
    """A branch with one settled round at its first commit, and two reviewers."""

    def __init__(self, *, repository: ThrowawayRepository, directory: Path) -> None:
        self.repository = repository
        self.directory = directory
        self.reviewer = ScriptedReviewer()
        self.second_reviewer = ScriptedReviewer()
        base_commit = repository.common_commit("main")
        self.state = PipelineState(
            base="main",
            review_since=base_commit,
            review_paths=[],
            video_scenario=None,
            no_video_reason="nothing to see",
            fixes_bug=False,
            rounds=[
                ReviewRound(
                    number=1, since=base_commit, commit=repository.head_commit()
                )
            ],
        )
        self.step = MergeCheckStep(
            repository=repository,
            state=self.state,
            directory=directory,
            reviewers=[
                Reviewer(name="first", model="first-model", ask=self.reviewer.ask),
                Reviewer(
                    name="second", model="second-model", ask=self.second_reviewer.ask
                ),
            ],
        )

    def advance(self) -> None:
        self.step.advance(commit=self.repository.head_commit(), rounds=[EARLIER_ROUND])

    def replaces_rounds(self) -> bool:
        return self.step.replaces_rounds(
            commit=self.repository.head_commit(), rounds=[EARLIER_ROUND]
        )

    def last_result(self) -> MergeCheckResult:
        return self.step.results(rounds=[EARLIER_ROUND])[-1]

    def written(self, name: str) -> str:
        path = self.directory / f"merge-check-{len(self.state.merge_checks)}" / name
        return path.read_text(encoding="utf-8")

    def decide(self, decisions: dict[str, dict[str, str]]) -> None:
        number = len(self.state.merge_checks)
        path = self.directory / f"merge-check-{number}" / "decisions.json"
        path.write_text(json.dumps(decisions), encoding="utf-8")

    def block(self, *, verdict: Verdict, reason: str = "because") -> None:
        """One merge check that the first reviewer blocks, and the answer to it."""
        self.reviewer.findings = [make_finding()]
        with pytest.raises(ActionNeededError, match="is blocked"):
            self.advance()
        number = len(self.state.merge_checks)
        self.decide({f"M{number}-01": {"verdict": verdict, "reason": reason}})


@pytest.fixture
def branch(repository: ThrowawayRepository, tmp_path: Path) -> CheckedBranch:
    repository.commit_file("code.py", text="value = 2\n")
    return CheckedBranch(repository=repository, directory=tmp_path / "output")


class TestAdvance:
    def test_one_check_for_a_commit_nothing_blocks(self, branch: CheckedBranch) -> None:
        branch.reviewer.risks = [make_risk()]
        branch.advance()
        branch.advance()
        assert len(branch.reviewer.prompts) == 1
        assert len(branch.second_reviewer.prompts) == 1
        result = branch.last_result()
        assert not result.is_blocked
        assert [each.model for each in result.assessments] == [
            "first-model",
            "second-model",
        ]
        assert [each.risks for each in result.assessments] == [[make_risk()], []]

    def test_sees_the_whole_change_and_what_nobody_reviewed(
        self, branch: CheckedBranch
    ) -> None:
        branch.repository.commit_file("fix.py", text="fixed = True\n")
        branch.advance()
        assert "+value = 2" in branch.written("change.diff")
        assert "+fixed = True" in branch.written("change.diff")
        assert "+value = 2" not in branch.written("unreviewed.diff")
        assert "+fixed = True" in branch.written("unreviewed.diff")
        [prompt] = branch.reviewer.prompts
        assert "The reviews did not cover all of the part in" in prompt
        assert "old one [rejected] as intended" in prompt

    def test_names_no_unreviewed_part_when_there_is_none(
        self, branch: CheckedBranch
    ) -> None:
        branch.advance()
        [prompt] = branch.reviewer.prompts
        assert "The reviews did not cover" not in prompt

    def test_limited_reviews_do_not_hide_the_rest_of_the_branch(
        self, branch: CheckedBranch
    ) -> None:
        """The first round was shown `code.py` only."""
        branch.state.review_paths = ["code.py"]
        branch.repository.commit_file("other.py", text="other = True\n")
        branch.state.rounds[0].commit = branch.repository.head_commit()
        branch.block(verdict=Verdict.FIXED)
        assert "+value = 2" in branch.written("change.diff")
        assert "+other = True" in branch.written("change.diff")
        assert "+other = True" in branch.written("unreviewed.diff")

        branch.repository.commit_file("fix.py", text="fixed = True\n")
        branch.reviewer.findings = []
        branch.advance()
        assert "+other = True" not in branch.written("unreviewed.diff")
        assert "+fixed = True" in branch.written("unreviewed.diff")

    def test_a_file_put_back_as_it_was_is_a_change_of_the_branch(
        self, branch: CheckedBranch
    ) -> None:
        """Compared with the older version alone, nothing would show."""
        older_commit = branch.repository.commit_of("main")
        branch.repository.run_git("switch", "main")
        branch.repository.commit_file("code.py", text="value = 5\n")
        branch.repository.run_git("switch", "--create", "restoring")
        branch.repository.commit_file("code.py", text="value = 1\n")
        branch.state.review_since = older_commit
        branch.state.reviews_older_code = True
        branch.state.review_paths = ["code.py"]
        branch.state.rounds[0].commit = branch.repository.head_commit()
        branch.advance()
        assert "-value = 5\n+value = 1" in branch.written("change.diff")
        assert "-value = 5\n+value = 1" in branch.written("unreviewed.diff")

    def test_older_code_under_review_is_shown_too(self, branch: CheckedBranch) -> None:
        older_commit = branch.repository.commit_of("main")
        branch.repository.run_git("switch", "main")
        branch.repository.commit_file("older.py", text="older = True\n")
        branch.repository.run_git("switch", "--create", "later")
        branch.repository.commit_file("code.py", text="value = 7\n")
        branch.state.review_since = older_commit
        branch.state.reviews_older_code = True
        branch.state.rounds[0].commit = branch.repository.head_commit()
        branch.advance()
        assert "+older = True" in branch.written("change.diff")
        assert "+value = 7" in branch.written("change.diff")

    def test_a_last_fix_that_undoes_a_change_is_shown(
        self, branch: CheckedBranch
    ) -> None:
        """Compared with the base alone, nothing would show."""
        branch.state.review_paths = ["code.py"]
        branch.repository.commit_file("other.py", text="other = True\n")
        branch.repository.commit_file("code.py", text="value = 1\n")
        branch.advance()
        assert "-value = 2\n+value = 1" in branch.written("unreviewed.diff")

    def test_what_was_merged_from_the_base_is_not_under_review(
        self, branch: CheckedBranch
    ) -> None:
        branch.repository.run_git("switch", "main")
        branch.repository.commit_file("theirs.py", text="theirs = True\n")
        branch.repository.run_git("switch", "feature")
        branch.repository.run_git("merge", "main")
        branch.state.rounds[0].commit = branch.repository.head_commit()
        branch.advance()
        assert "+value = 2" in branch.written("change.diff")
        assert "theirs" not in branch.written("change.diff")

    def test_a_branch_without_a_change_is_not_ready(
        self, branch: CheckedBranch
    ) -> None:
        branch.repository.commit_file("code.py", text="value = 1\n")
        with pytest.raises(ActionNeededError, match="nothing to review"):
            branch.advance()
        assert branch.reviewer.prompts == []

    @pytest.mark.parametrize("severity", [Severity.CRITICAL, Severity.MAJOR])
    def test_one_reviewer_is_enough_to_block(
        self, branch: CheckedBranch, severity: Severity
    ) -> None:
        branch.second_reviewer.findings = [make_finding(severity=severity)]
        with pytest.raises(ActionNeededError, match="merge check 1 is blocked"):
            branch.advance()
        with pytest.raises(ActionNeededError, match="M1-01: no verdict"):
            branch.advance()
        assert len(branch.reviewer.prompts) == 1

    def test_small_and_older_problems_do_not_block(self, branch: CheckedBranch) -> None:
        branch.reviewer.findings = [
            make_finding(severity=Severity.MINOR),
            make_finding(origin=Origin.PRE_EXISTING),
        ]
        branch.advance()
        result = branch.last_result()
        assert not result.is_blocked
        assert len(result.assessments[0].findings) == 2

    def test_a_fix_has_to_be_committed(self, branch: CheckedBranch) -> None:
        branch.block(verdict=Verdict.FIXED)
        with pytest.raises(ActionNeededError, match="Commit its fixes"):
            branch.advance()

    def test_a_fix_is_checked_again(self, branch: CheckedBranch) -> None:
        branch.block(verdict=Verdict.FIXED, reason="now three")
        branch.repository.commit_file("fix.py", text="fixed = True\n")
        branch.reviewer.findings = []
        branch.advance()
        assert not branch.last_result().is_blocked
        assert "+fixed = True" in branch.written("unreviewed.diff")
        assert "+value = 2" not in branch.written("unreviewed.diff")
        assert (
            "M1-01 code.py:1 wrong value [fixed] now three"
            in (branch.reviewer.prompts[-1])
        )

    def test_a_rejection_is_judged_by_the_reviewers(
        self, branch: CheckedBranch
    ) -> None:
        branch.block(verdict=Verdict.REJECTED, reason="two is right")
        branch.reviewer.findings = []
        branch.advance()
        assert len(branch.state.merge_checks) == 2
        assert not branch.last_result().is_blocked
        assert "[rejected] two is right" in branch.second_reviewer.prompts[-1]

    def test_the_next_check_is_told_what_is_noted_already(
        self, branch: CheckedBranch
    ) -> None:
        branch.second_reviewer.findings = [
            make_finding(title="a name", severity=Severity.MINOR)
        ]
        branch.second_reviewer.risks = [make_risk()]
        branch.block(verdict=Verdict.REJECTED)
        assert "do not repeat them" not in branch.reviewer.prompts[-1]
        branch.reviewer.findings = []
        branch.advance()
        assert (
            "do not repeat them:\n\n- old rows\n- a name"
            in (branch.reviewer.prompts[-1])
        )

    def test_two_blocked_checks_in_a_row_are_the_last(
        self, branch: CheckedBranch
    ) -> None:
        branch.block(verdict=Verdict.REJECTED)
        branch.block(verdict=Verdict.FIXED)
        branch.repository.commit_file("code.py", text="value = 3\n")
        branch.advance()
        assert len(branch.reviewer.prompts) == 2
        assert branch.last_result().is_blocked

    def test_a_passed_check_starts_the_count_again(self, branch: CheckedBranch) -> None:
        branch.block(verdict=Verdict.FIXED)
        branch.repository.commit_file("code.py", text="value = 3\n")
        branch.reviewer.findings = []
        branch.advance()
        branch.repository.commit_file("code.py", text="value = 4\n")
        branch.block(verdict=Verdict.REJECTED)
        branch.reviewer.findings = []
        branch.advance()
        assert len(branch.state.merge_checks) == 4
        assert not branch.last_result().is_blocked

    def test_a_duplicate_may_name_a_finding_of_a_round(
        self, branch: CheckedBranch
    ) -> None:
        branch.block(verdict=Verdict.DUPLICATE, reason="1-01")
        branch.reviewer.findings = []
        branch.advance()
        assert not branch.last_result().is_blocked

    def test_one_available_reviewer_is_enough(self, branch: CheckedBranch) -> None:
        branch.reviewer.fails_on = EVERY_PROMPT
        branch.advance()
        [check] = branch.state.merge_checks
        assert check.reviewer_models == ["second-model"]
        assert check.missing_reviews == ["merge by `first-model`"]

    def test_a_check_nobody_gave_stops_it(self, branch: CheckedBranch) -> None:
        branch.reviewer.fails_on = EVERY_PROMPT
        branch.second_reviewer.fails_on = EVERY_PROMPT
        with pytest.raises(ActionNeededError, match="nobody reviewed merge"):
            branch.advance()
        assert branch.state.merge_checks == []

    def test_an_answer_without_a_summary_or_risks_does_not_count(
        self, branch: CheckedBranch
    ) -> None:
        branch.reviewer.answer = '{"findings": []}'
        branch.advance()
        [check] = branch.state.merge_checks
        assert check.missing_reviews == ["merge by `first-model`"]


class TestReplacesRounds:
    def test_not_before_the_first_check(self, branch: CheckedBranch) -> None:
        assert not branch.replaces_rounds()

    def test_for_a_checked_commit_and_not_for_new_work(
        self, branch: CheckedBranch
    ) -> None:
        branch.advance()
        assert branch.replaces_rounds()
        branch.repository.commit_file("code.py", text="value = 3\n")
        assert not branch.replaces_rounds()

    def test_for_the_answer_to_a_blocked_check(self, branch: CheckedBranch) -> None:
        branch.block(verdict=Verdict.FIXED)
        branch.repository.commit_file("code.py", text="value = 3\n")
        assert branch.replaces_rounds()
