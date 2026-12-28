from pathlib import Path

import pytest

from pipeline import pull_request
from pipeline.commands import CommandResult
from pipeline.errors import ActionNeededError
from pipeline.findings import Area, Decision, RoundResult, Verdict
from pipeline.pull_request import (
    PullRequestPublisher,
    ReviewSummary,
    pre_existing_section,
    read_description,
    review_section,
)
from tests.pipeline.builders import make_finding, number_finding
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


def summary_of(
    *decided: tuple[str, Area, Decision], has_unreviewed_commits: bool = False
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
        has_unreviewed_commits=has_unreviewed_commits,
        tests_failing_on_base=["test_old"],
        reviewer_models=["fake-model"],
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
                ("open door", Area.SECURITY, rejected),
            )
        )
        assert "| 1 | 3 | 1 | 2 | 0 | 0 |" in section
        assert "two (opus, major): it is right" in section
        assert "open door" not in section
        assert "1 security finding(s)" in section
        assert "Needs your decision" not in section

    def test_unreviewed_fixes_are_said(self) -> None:
        section = review_section(summary_of(has_unreviewed_commits=True))
        assert "Needs your decision" in section


class TestPreExistingSection:
    def test_a_security_finding_is_only_counted(self) -> None:
        pre_existing = Decision(verdict=Verdict.PRE_EXISTING, reason="older")
        reviews = summary_of(
            ("slow", Area.PERFORMANCE, pre_existing),
            ("open door", Area.SECURITY, pre_existing),
        )
        section = pre_existing_section(reviews)
        assert "slow" in section
        assert "test_old" in section
        assert "open door" not in section
        assert "1 security finding(s)" in section
        assert [finding.title for finding in reviews.for_the_owner_only()] == [
            "open door"
        ]


class FakeGitHub:
    """Answers `gh pr ...` for one branch, whose pull request may be open."""

    def __init__(self, *, is_open: bool, takes_files: bool) -> None:
        self.is_open = is_open
        self.takes_files = takes_files
        self.commands: list[list[str]] = []

    def run(self, arguments: list[str], *, directory: Path) -> CommandResult:
        del directory
        command = arguments[2:]
        self.commands.append(command)
        has_files = any(argument.startswith("--attach") for argument in command)
        match command[0]:
            case "view":
                succeeded, output = self.is_open, "OPEN"
            case "create":
                # As `gh`: the pull request is opened even when an upload fails.
                assert not self.is_open
                self.is_open = True
                succeeded, output = self.takes_files or not has_files, URL
            case _:
                succeeded, output = self.takes_files or not has_files, URL
        return CommandResult(
            exit_code=int(not succeeded), output=output, errors="refused"
        )

    @property
    def actions(self) -> list[str]:
        return [command[0] for command in self.commands if command[0] != "view"]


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
        monkeypatch.setattr(repository, "push", lambda: None)
        directory = repository.directory.parent
        url = PullRequestPublisher(
            repository=repository, base_branch="main", directory=directory
        ).publish(
            title="Watch targets",
            body="text",
            videos=[repository.directory / "output" / "after.webm"],
            draft=draft,
        )
        assert url == URL
        return (directory / "pull_request_body.md").read_text(encoding="utf-8")

    def test_opens_it_with_the_video(
        self, repository: ThrowawayRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github = FakeGitHub(is_open=False, takes_files=True)
        body = self.publish(
            github=github, repository=repository, monkeypatch=monkeypatch
        )
        assert github.actions == ["create", "ready"]
        assert f"\n\n![]({repository.directory}/output/after.webm)" in body

    def test_a_refused_upload_is_not_opened_twice(
        self, repository: ThrowawayRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github = FakeGitHub(is_open=False, takes_files=False)
        body = self.publish(
            github=github, repository=repository, monkeypatch=monkeypatch
        )
        assert github.actions == ["create", "edit", "ready"]
        assert "- `output/after.webm`" in body
        assert str(repository.directory) not in body

    def test_unreviewed_fixes_open_a_draft(
        self, repository: ThrowawayRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github = FakeGitHub(is_open=False, takes_files=True)
        self.publish(
            github=github, repository=repository, monkeypatch=monkeypatch, draft=True
        )
        assert github.actions == ["create"]
        assert "--draft" in github.commands[-1]

    def test_an_open_one_gets_base_and_draft(
        self, repository: ThrowawayRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github = FakeGitHub(is_open=True, takes_files=True)
        self.publish(
            github=github, repository=repository, monkeypatch=monkeypatch, draft=True
        )
        assert github.actions == ["ready", "edit"]
        assert ["ready", "--undo"] in github.commands
        assert "--base=main" in github.commands[-1]
