from pathlib import Path

import pytest

from pipeline import pull_request
from pipeline.commands import CommandResult
from pipeline.errors import ActionNeededError
from pipeline.findings import Area, Decision, Verdict
from pipeline.pull_request import (
    pre_existing_section,
    publish,
    read_description,
    review_section,
)
from pipeline.review import RoundResult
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


class TestReadDescription:
    def test_title_and_text(self, tmp_path: Path) -> None:
        (tmp_path / "pull_request.md").write_text(DESCRIPTION, encoding="utf-8")
        title, text = read_description(tmp_path)
        assert title == "Watch targets"
        assert text.startswith("## What was built")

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
        findings = [
            number_finding(make_finding(title=title), finding_id=finding_id)
            for finding_id, title in (("1-01", "one"), ("1-02", "two"))
        ]
        result = RoundResult(
            number=1,
            findings=findings,
            decisions={
                "1-01": Decision(verdict=Verdict.FIXED),
                "1-02": Decision(verdict=Verdict.REJECTED, reason="it is right"),
            },
        )
        section = review_section(results=[result], has_unreviewed_commits=False)
        assert "| 1 | 2 | 1 | 1 | 0 | 0 |" in section
        assert "two (opus, major): it is right" in section
        assert "Needs your decision" not in section

    def test_unreviewed_fixes_are_said(self) -> None:
        section = review_section(results=[], has_unreviewed_commits=True)
        assert "Needs your decision" in section


class TestPreExistingSection:
    def test_a_security_finding_is_only_counted(self) -> None:
        findings = [
            number_finding(make_finding(title="slow"), finding_id="1-01"),
            number_finding(
                make_finding(title="open door", area=Area.SECURITY), finding_id="1-02"
            ),
        ]
        section = pre_existing_section(findings=findings, failing_tests=["test_old"])
        assert "slow" in section
        assert "test_old" in section
        assert "open door" not in section
        assert "1 security finding(s)" in section


class TestPublish:
    def test_opens_it_without_the_video_when_upload_is_refused(
        self,
        repository: ThrowawayRepository,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        commands: list[list[str]] = []

        def run(arguments: list[str], *, directory: Path) -> CommandResult:
            del directory
            commands.append(arguments)
            refused = arguments[:3] == ["gh", "pr", "view"] or any(
                argument.startswith("--attach") for argument in arguments
            )
            return CommandResult(exit_code=int(refused), output=URL, errors="refused")

        monkeypatch.setattr(pull_request, "run_command", run)
        monkeypatch.setattr(repository, "push", lambda: None)
        url = publish(
            repository=repository,
            base_branch="main",
            title="Watch targets",
            body="text",
            videos=[tmp_path / "feature" / "video" / "after.webm"],
            draft=True,
            directory=tmp_path,
        )
        assert url == URL
        assert commands[-1][:3] == ["gh", "pr", "create"]
        assert "--draft" in commands[-1]
        body = (tmp_path / "pull_request_body.md").read_text(encoding="utf-8")
        assert "`feature/video/after.webm`" in body
