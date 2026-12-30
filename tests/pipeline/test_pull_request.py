from collections.abc import Sequence
from pathlib import Path

import pytest

from pipeline import pull_request
from pipeline.commands import CommandResult
from pipeline.errors import ActionNeededError
from pipeline.findings import (
    Area,
    Decision,
    Finding,
    Origin,
    Risk,
    RoundResult,
    Severity,
    Verdict,
)
from pipeline.merge_check import MergeCheckResult, ReviewerAssessment
from pipeline.pull_request import (
    MergeVerdict,
    PullRequestPublisher,
    ReviewSummary,
    merge_check_section,
    pre_existing_section,
    read_description,
    review_section,
)
from tests.pipeline.builders import make_finding, make_risk, number_finding
from tests.pipeline.conftest import ThrowawayRepository

DESCRIPTION = """# Watch targets
## What was built
A list.
## How it works
A scan.
## How to test it by hand
Run it.
"""
URL = "https://github.com/owner/project/pull/7"
PRE_EXISTING = Decision(verdict=Verdict.PRE_EXISTING, reason="older")
REJECTED = Decision(verdict=Verdict.REJECTED, reason="it is right")


def summary_of(
    *decided: tuple[str, Area, Decision],
    missing_reviews: Sequence[str] = (),
) -> ReviewSummary:
    """One round with a finding per title, area and decision."""
    findings = [
        number_finding(make_finding(title=title, area=area), finding_id=f"1-{number}")
        for number, (title, area, _) in enumerate(decided)
    ]
    decisions = {
        f"1-{number}": decision for number, (_, _, decision) in enumerate(decided)
    }
    return ReviewSummary(
        rounds=[RoundResult(number=1, findings=findings, decisions=decisions)],
        tests_failing_on_base=["test_old"],
        reviewer_models=["fake-model"],
        missing_reviews=missing_reviews,
    )


def check_of(
    *findings: Finding,
    decision: Decision | None = None,
    risks: Sequence[Risk] = (),
    number: int = 1,
    missing_reviews: Sequence[str] = (),
) -> MergeCheckResult:
    """One reviewer's merge check at commit "checked"."""
    numbered = [
        number_finding(finding, finding_id=f"M{number}-{position}")
        for position, finding in enumerate(findings)
    ]
    blockers = [finding for finding in numbered if finding.blocks_merge]
    return MergeCheckResult(
        commit="checked",
        assessments=[
            ReviewerAssessment(
                model="fake-model",
                summary="Because of this.",
                risks=list(risks),
                findings=numbered,
            )
        ],
        blockers=RoundResult(
            number=number,
            findings=blockers,
            decisions={finding.id: decision or REJECTED for finding in blockers},
        ),
        missing_reviews=list(missing_reviews),
    )


def verdict_of(
    *checks: MergeCheckResult,
    commit: str = "checked",
    rounds: Sequence[RoundResult] = (),
) -> MergeVerdict:
    return MergeVerdict(rounds=rounds, checks=checks, commit=commit)


class TestMergeCheckSection:
    def test_ready(self) -> None:
        section = merge_check_section(verdict_of(check_of()))
        assert "**Ready to merge.**" in section
        assert "- `fake-model`: ready. Because of this." in section
        assert "### Risks\n\nNone named." in section
        assert "<details>" not in section
        assert "Missing" not in section

    def test_a_blocker_comes_with_both_arguments(self) -> None:
        section = merge_check_section(verdict_of(check_of(make_finding())))
        assert "**Not ready, needs your decision.**" in section
        assert "- `fake-model`: not ready." in section
        assert "`code.py:1` wrong value (opus). the value is wrong" in section
        assert "*Builder, rejected:* it is right" in section
        assert "no reviewer has seen it" not in section

    def test_a_fix_after_the_last_check_is_said_to_be_unseen(self) -> None:
        blocked = check_of(make_finding(), decision=Decision(verdict=Verdict.FIXED))
        section = merge_check_section(verdict_of(blocked, commit="later"))
        assert "no reviewer has seen it" in section

    def test_a_settled_blocker_is_kept_apart(self) -> None:
        verdict = verdict_of(check_of(make_finding()), check_of(number=2))
        section = merge_check_section(verdict)
        assert "**Ready to merge.**" in section
        assert "Still blocks it" not in section
        _, settled = section.split("Blocked an earlier merge check")
        assert "wrong value" in settled

    @pytest.mark.parametrize(
        "note",
        [
            make_finding(title="a name", severity=Severity.MINOR),
            make_finding(title="a name", origin=Origin.PRE_EXISTING),
        ],
    )
    def test_what_does_not_block_is_a_note(self, note: Finding) -> None:
        section = merge_check_section(verdict_of(check_of(note)))
        assert "**Ready to merge.**" in section
        _, notes = section.split("Does not block, left as it is")
        assert "a name" in notes

    def test_risks(self) -> None:
        section = merge_check_section(verdict_of(check_of(risks=[make_risk()])))
        assert (
            "- **high data** old rows. They are gone. Precaution: back up first"
            in section
        )
        assert "None named" not in section

    def test_a_duplicate_shows_the_answer_to_its_original(self) -> None:
        rounds = summary_of(("same", Area.DATA, REJECTED)).rounds
        duplicate = Decision(verdict=Verdict.DUPLICATE, reason="1-0")
        verdict = verdict_of(
            check_of(make_finding(), decision=duplicate), rounds=rounds
        )
        section = merge_check_section(verdict)
        assert "*Builder, rejected:* it is right" in section

    def test_a_fixed_security_blocker_leaves_nothing_to_tell(self) -> None:
        blocked = check_of(
            make_finding(title="open door", area=Area.SECURITY),
            decision=Decision(verdict=Verdict.FIXED),
        )
        verdict = verdict_of(blocked, check_of(number=2))
        section = merge_check_section(verdict)
        assert "open door" not in section
        assert "Because of this." in section
        assert verdict.standing_blockers() == []
        assert not verdict.has_security_matter
        # Not fixed for certain before a check has seen it.
        assert verdict_of(blocked).has_security_matter

    @pytest.mark.parametrize(
        ("findings", "risks", "rounds"),
        [
            ([make_finding(area=Area.SECURITY)], [], []),
            ([make_finding(area=Area.SECURITY, severity=Severity.MINOR)], [], []),
            ([], [make_risk(area=Area.SECURITY)], []),
            ([], [], summary_of(("left", Area.SECURITY, REJECTED)).rounds),
            ([], [], summary_of(("left", Area.SECURITY, PRE_EXISTING)).rounds),
            (
                [],
                [],
                summary_of(
                    ("left", Area.DATA, REJECTED),
                    (
                        "same",
                        Area.SECURITY,
                        Decision(verdict=Verdict.DUPLICATE, reason="1-0"),
                    ),
                ).rounds,
            ),
        ],
    )
    def test_only_the_verdict_is_public_beside_a_security_matter(
        self,
        findings: list[Finding],
        risks: list[Risk],
        rounds: Sequence[RoundResult],
    ) -> None:
        """Anything may be the same problem, which its reviewer called data."""
        same_problem = [
            make_finding(title="open door", area=Area.DATA),
            make_finding(title="open door", area=Area.DATA, severity=Severity.MINOR),
        ]
        check = check_of(
            *findings,
            *same_problem,
            risks=[*risks, make_risk(title="open door")],
            missing_reviews=["merge by `other-model`"],
        )
        verdict = verdict_of(check, commit="later", rounds=rounds)
        section = merge_check_section(verdict)
        assert "- `fake-model`: not ready." in section
        assert "`other-model`" in section
        assert "no reviewer has seen it" in section
        assert (
            f"Told to the owner only: {len(verdict.standing_blockers())} blocker(s),"
            f" {1 + len(risks)} risk(s)" in section
        )
        for private in ("Because of this", "open door", "wrong value", "old rows"):
            assert private not in section

    def test_a_security_finding_that_was_fixed_hides_nothing(self) -> None:
        rounds = summary_of(
            ("open door", Area.SECURITY, Decision(verdict=Verdict.FIXED)),
            ("same", Area.SECURITY, Decision(verdict=Verdict.DUPLICATE, reason="1-0")),
        ).rounds
        assert not verdict_of(check_of(), rounds=rounds).has_security_matter

    def test_what_a_blocked_check_noted_outlives_it(self) -> None:
        note = make_finding(title="a name", severity=Severity.MINOR)
        verdict = verdict_of(
            check_of(risks=[make_risk(title="long gone")]),
            check_of(
                make_finding(),
                note,
                risks=[make_risk()],
                number=2,
                missing_reviews=["merge by `other-model`"],
            ),
            check_of(number=3, missing_reviews=["merge by `third-model`"]),
        )
        section = merge_check_section(verdict)
        assert "**Ready to merge.**" in section
        assert "old rows" in section
        assert "a name" in section
        assert section.count("*(merge check 2, before its blockers were settled)*") == 2
        # Said of a commit that new work and a whole new check came after.
        assert "long gone" not in section
        assert (
            "**Missing:** merge check 2, merge by `other-model`;"
            " merge check 3, merge by `third-model`." in section
        )


class TestReadDescription:
    def test_title_and_text(self, tmp_path: Path) -> None:
        (tmp_path / "pull_request.md").write_text(DESCRIPTION, encoding="utf-8")
        description = read_description(tmp_path)
        assert description.title == "Watch targets"
        assert description.text.startswith("## What was built")

    @pytest.mark.parametrize(
        "text", [None, "no title\n", DESCRIPTION.replace("## How it works", "")]
    )
    def test_asks_for_what_is_missing(self, tmp_path: Path, text: str | None) -> None:
        if text is not None:
            (tmp_path / "pull_request.md").write_text(text, encoding="utf-8")
        with pytest.raises(ActionNeededError, match="## How it works"):
            read_description(tmp_path)


class TestReviewSection:
    def test_counts_and_rejections(self) -> None:
        rejected = Decision(verdict=Verdict.REJECTED, reason="it is right")
        section = review_section(
            summary_of(
                ("one", Area.NAMING, Decision(verdict=Verdict.FIXED)),
                ("two", Area.NAMING, rejected),
            ),
            is_public=True,
        )
        assert "| 1 | 2 | 1 | 1 | 0 | 0 |" in section
        assert "two (opus, major): it is right" in section

    def test_describes_nothing_that_is_private(self) -> None:
        reviews = summary_of(("two", Area.NAMING, REJECTED))
        section = review_section(reviews, is_public=False)
        assert "| 1 | 1 | 0 | 1 | 0 | 0 |" in section
        assert "two" not in section

    def test_missing_reviews_are_said(self) -> None:
        assert "Missing" not in review_section(summary_of(), is_public=True)
        section = review_section(
            summary_of(missing_reviews=["round 2, fixes by `other-model`"]),
            is_public=True,
        )
        assert "**Missing:** round 2, fixes by `other-model`." in section


class TestPreExistingSection:
    def test_findings_and_tests(self) -> None:
        reviews = summary_of(("slow", Area.PERFORMANCE, PRE_EXISTING))
        section = pre_existing_section(reviews, is_public=True)
        assert "slow" in section
        assert "test_old" in section

    def test_private_findings_are_only_counted(self) -> None:
        reviews = summary_of(("slow", Area.PERFORMANCE, PRE_EXISTING))
        section = pre_existing_section(reviews, is_public=False)
        assert "slow" not in section
        assert "1 finding(s), told to the owner only" in section
        assert "test_old" in section


class FakeGitHub:
    """Answers `gh pr ...` for one branch, whose pull request may be open."""

    def __init__(
        self, *, is_open: bool, takes_files: bool = True, answers_list: bool = True
    ) -> None:
        self.is_open = is_open
        self.takes_files = takes_files
        self.answers_list = answers_list
        self.commands: list[list[str]] = []

    def push(self, *, commit: str, branch: str) -> None:
        self.commands.append(["push", commit, branch])

    def run(self, arguments: list[str], *, directory: Path) -> CommandResult:
        del directory
        command = arguments[2:]
        if command[0] == "list":
            return CommandResult(
                exit_code=int(not self.answers_list),
                output=str(int(self.is_open)),
                errors="no connection",
            )
        self.commands.append(command)
        if command[0] == "create":
            # As `gh`: the pull request is opened even when an upload fails.
            assert not self.is_open
            self.is_open = True
        has_files = any(argument.startswith("--attach") for argument in command)
        return CommandResult(
            exit_code=int(has_files and not self.takes_files),
            output=URL,
            errors="refused",
        )

    @property
    def actions(self) -> list[str]:
        return [command[0] for command in self.commands]


class TestPublish:
    def publish(
        self,
        *,
        github: FakeGitHub,
        repository: ThrowawayRepository,
        monkeypatch: pytest.MonkeyPatch,
        draft: bool = False,
    ) -> str:
        """Publish with one video; the body that was sent last."""
        monkeypatch.setattr(pull_request, "run_command", github.run)
        monkeypatch.setattr(repository, "push", github.push)
        directory = repository.directory.parent
        url = PullRequestPublisher(
            repository=repository,
            branch="feature",
            base_branch="main",
            directory=directory,
        ).publish(
            commit="abc123",
            title="Watch targets",
            body="text",
            videos=[repository.directory / "output" / "feature-ping.webm"],
            draft=draft,
        )
        assert url == URL
        return (directory / "pull_request_body.md").read_text(encoding="utf-8")

    def test_opens_it_with_the_video(
        self, repository: ThrowawayRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github = FakeGitHub(is_open=False)
        body = self.publish(
            github=github, repository=repository, monkeypatch=monkeypatch
        )
        assert github.actions == ["push", "create", "ready"]
        assert f"\n\n![]({repository.directory}/output/feature-ping.webm)" in body

    def test_a_refused_upload_is_not_opened_twice(
        self, repository: ThrowawayRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github = FakeGitHub(is_open=False, takes_files=False)
        body = self.publish(
            github=github, repository=repository, monkeypatch=monkeypatch
        )
        assert github.actions == ["push", "create", "edit", "ready"]
        assert "- `output/feature-ping.webm`" in body
        assert str(repository.directory) not in body

    def test_a_branch_that_is_not_ready_opens_a_draft(
        self, repository: ThrowawayRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github = FakeGitHub(is_open=False)
        self.publish(
            github=github, repository=repository, monkeypatch=monkeypatch, draft=True
        )
        assert github.actions == ["push", "create"]
        assert "--draft" in github.commands[-1]

    def test_an_open_one_gets_base_and_draft(
        self, repository: ThrowawayRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github = FakeGitHub(is_open=True)
        self.publish(
            github=github, repository=repository, monkeypatch=monkeypatch, draft=True
        )
        assert github.actions == ["ready", "push", "edit"]
        assert github.commands[0] == ["ready", "feature", "--undo"]
        assert github.commands[1] == ["push", "abc123", "feature"]
        assert "--base=main" in github.commands[-1]

    def test_an_unknown_state_stops_before_the_push(
        self, repository: ThrowawayRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github = FakeGitHub(is_open=True, answers_list=False)
        with pytest.raises(ActionNeededError, match="no connection"):
            self.publish(
                github=github,
                repository=repository,
                monkeypatch=monkeypatch,
                draft=True,
            )
        assert github.actions == []
