import json
import re
from collections.abc import Sequence
from pathlib import Path

import pytest

from pipeline import checks, pull_request, video
from pipeline.commands import CommandResult
from pipeline.errors import ActionNeededError
from pipeline.findings import (
    Area,
    MergeAssessment,
    Origin,
    Review,
    Severity,
    Verdict,
)
from pipeline.pytest_run import PytestResult
from pipeline.review import MAXIMUM_ROUNDS
from pipeline.reviewers import Reviewer
from pipeline.run import run_pipeline
from pipeline.state import PipelineState
from tests.pipeline.builders import make_finding, make_risk
from tests.pipeline.conftest import ThrowawayRepository
from tests.pipeline.scripted_reviewer import EVERY_PROMPT, ScriptedReviewer

URL = "https://github.com/owner/project/pull/7"
DESCRIPTION = "# Title\n## What was built\n## How it works\n## How to test it by hand\n"
SCENARIO = "scenarios/test_ping.py::test_ping"
PASSED = CommandResult(exit_code=0, output=URL, errors="")


class FakePrograms:
    """Everything passes; a recording leaves a video, and the scenario fails on the base."""

    def __init__(self) -> None:
        self.names: list[str] = []
        self.failed_on_base = SCENARIO
        self.reviewer = ScriptedReviewer()
        self.merge_reviewer = ScriptedReviewer()
        self.absent_reviewer = ScriptedReviewer()
        self.absent_reviewer.fails_on = EVERY_PROMPT

    def review(
        self,
        *,
        prompt: str,
        answer_model: type[Review],
        directory: Path,
        answer_path: Path,
    ) -> CommandResult:
        is_merge_check = answer_model is MergeAssessment
        self.names.append("merge check" if is_merge_check else "review")
        reviewer = self.merge_reviewer if is_merge_check else self.reviewer
        return reviewer.ask(
            prompt=prompt,
            answer_model=answer_model,
            directory=directory,
            answer_path=answer_path,
        )

    def run_pytest(
        self, arguments: Sequence[str], *, directory: Path, report_path: Path
    ) -> PytestResult:
        del report_path
        *_, last = arguments
        if not last.startswith("--record-video="):
            self.names.append(last)
            return PytestResult(command=PASSED, messages_by_failed_test={})
        path = Path(last.removeprefix("--record-video="))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"video")
        self.names.append(path.stem)
        if not path.stem.endswith("-before-fix") or not self.failed_on_base:
            return PytestResult(command=PASSED, messages_by_failed_test={})
        assert (directory / "code.py").exists()
        return PytestResult(
            command=CommandResult(exit_code=1, output="", errors=""),
            messages_by_failed_test={self.failed_on_base: "no reply"},
        )

    def run_command(self, arguments: list[str], *, directory: Path) -> CommandResult:
        del directory
        if arguments[:3] == ["gh", "pr", "list"]:
            return CommandResult(exit_code=0, output="0", errors="")
        self.names.append(" ".join(arguments[:3]))
        return PASSED


@pytest.fixture
def programs(
    monkeypatch: pytest.MonkeyPatch, repository: ThrowawayRepository
) -> FakePrograms:
    fake = FakePrograms()
    for module in (checks, pull_request):
        monkeypatch.setattr(module, "run_command", fake.run_command)
    for module in (checks, video):
        monkeypatch.setattr(module, "run_pytest", fake.run_pytest)
    monkeypatch.setattr(repository, "push", lambda **_: None)
    monkeypatch.setattr(video, "SCENARIO_PATHS", ["code.py"])
    return fake


@pytest.fixture
def directory(tmp_path: Path, repository: ThrowawayRepository) -> Path:
    """The output of a branch that fixes a bug, its description written."""
    output = tmp_path / "output"
    repository.commit_file("code.py", text="value = 2\n")
    PipelineState(
        base="main",
        review_since=repository.common_commit("main"),
        review_paths=[],
        video_scenario=SCENARIO,
        no_video_reason=None,
        fixes_bug=True,
    ).save(directory=output)
    (output / "pull_request.md").write_text(DESCRIPTION, encoding="utf-8")
    return output


def run(
    *, programs: FakePrograms, repository: ThrowawayRepository, directory: Path
) -> str:
    return run_pipeline(
        repository=repository,
        directory=directory,
        reviewers=[
            Reviewer(name="fake", model="fake-model", ask=programs.review),
            Reviewer(
                name="absent", model="absent-model", ask=programs.absent_reviewer.ask
            ),
        ],
    )


def write_decisions(directory: Path, *, decisions: dict[str, dict[str, str]]) -> None:
    (directory / "decisions.json").write_text(json.dumps(decisions), encoding="utf-8")


def decide_all(directory: Path, *, verdict: Verdict) -> None:
    finding_ids = json.loads((directory / "decisions.json").read_bytes())
    write_decisions(
        directory,
        decisions={
            finding_id: {"verdict": verdict, "reason": "because"}
            for finding_id in finding_ids
        },
    )


class TestRunPipeline:
    def test_every_step_in_order_and_only_once_for_a_commit(
        self, programs: FakePrograms, repository: ThrowawayRepository, directory: Path
    ) -> None:
        assert run(programs=programs, repository=repository, directory=directory) == URL
        assert programs.names[:2] == ["make lint", "make run-db"]
        assert set(programs.names[2:4]) == {"--ignore=tests/scenarios", "scenarios"}
        assert programs.names[4:] == [
            "review",
            "review",
            "merge check",
            "feature-ping",
            "feature-ping-before-fix",
            "gh pr create",
            "gh pr ready",
        ]

        body = (directory / "pull_request_body.md").read_text(encoding="utf-8")
        assert "By `fake-model`," in body
        assert "round 1, bugs by `absent-model`; round 1, quality by" in body
        assert body.startswith("## Merge check\n\n**Ready to merge.**")
        assert "**Missing:** merge check 1, merge by `absent-model`." in body

        programs.names.clear()
        run(programs=programs, repository=repository, directory=directory)
        assert programs.names == ["gh pr create", "gh pr ready"]

    def test_a_new_commit_passes_every_step_again(
        self, programs: FakePrograms, repository: ThrowawayRepository, directory: Path
    ) -> None:
        run(programs=programs, repository=repository, directory=directory)
        programs.names.clear()
        repository.commit_file("code.py", text="value = 3\n")

        run(programs=programs, repository=repository, directory=directory)

        assert programs.names[0] == "make lint"
        assert "feature-ping" in programs.names
        assert len(PipelineState.load(directory=directory).rounds) == 2

    def test_the_fixes_of_the_last_round_get_a_merge_check(
        self, programs: FakePrograms, repository: ThrowawayRepository, directory: Path
    ) -> None:
        programs.reviewer.findings = [make_finding()]
        for number in range(MAXIMUM_ROUNDS):
            with pytest.raises(ActionNeededError, match="has findings"):
                run(programs=programs, repository=repository, directory=directory)
            decide_all(directory / f"round-{number + 1}", verdict=Verdict.FIXED)
            repository.commit_file("code.py", text=f"value = {number + 10}\n")

        assert run(programs=programs, repository=repository, directory=directory) == URL

        assert programs.names[-1] == "gh pr ready"
        [prompt] = programs.merge_reviewer.prompts
        assert "unreviewed.diff" in prompt

    def test_a_blocked_branch_opens_no_pull_request_until_it_is_answered(
        self, programs: FakePrograms, repository: ThrowawayRepository, directory: Path
    ) -> None:
        programs.merge_reviewer.findings = [make_finding()]
        with pytest.raises(ActionNeededError, match="merge check 1 is blocked"):
            run(programs=programs, repository=repository, directory=directory)
        with pytest.raises(ActionNeededError, match="M1-01: no verdict"):
            run(programs=programs, repository=repository, directory=directory)
        assert not any(name.startswith("gh") for name in programs.names)

        decide_all(directory / "merge-check-1", verdict=Verdict.FIXED)
        repository.commit_file("code.py", text="value = 3\n")
        programs.merge_reviewer.findings = []
        programs.names.clear()
        assert run(programs=programs, repository=repository, directory=directory) == URL

        # The answer to a blocker goes to the merge check, not to one more round.
        assert "review" not in programs.names
        assert programs.names.count("merge check") == 1
        assert programs.names[-1] == "gh pr ready"

        programs.names.clear()
        run(programs=programs, repository=repository, directory=directory)
        assert programs.names == ["gh pr create", "gh pr ready"]

    def test_a_branch_blocked_twice_becomes_a_draft(
        self, programs: FakePrograms, repository: ThrowawayRepository, directory: Path
    ) -> None:
        programs.merge_reviewer.findings = [make_finding()]
        for number in (1, 2):
            with pytest.raises(ActionNeededError, match=f"check {number} is blocked"):
                run(programs=programs, repository=repository, directory=directory)
            decide_all(directory / f"merge-check-{number}", verdict=Verdict.REJECTED)

        assert run(programs=programs, repository=repository, directory=directory) == URL

        assert programs.names[-1] == "gh pr create"
        assert "gh pr ready" not in programs.names
        body = (directory / "pull_request_body.md").read_text(encoding="utf-8")
        assert "**Not ready, needs your decision.**" in body

    def test_one_problem_in_two_areas_stays_private(
        self,
        programs: FakePrograms,
        repository: ThrowawayRepository,
        directory: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """One reviewer calls it security, the other one data."""
        programs.merge_reviewer.findings = [
            make_finding(title="open door", area=Area.SECURITY),
            make_finding(title="unlocked door", area=Area.DATA),
        ]
        same = {"verdict": "duplicate", "reason": "M1-02"}
        older = {"verdict": "pre-existing", "reason": "older"}
        for number, answer in ((1, older), (2, same)):
            with pytest.raises(ActionNeededError):
                run(programs=programs, repository=repository, directory=directory)
            write_decisions(
                directory / f"merge-check-{number}",
                decisions={f"M{number}-01": same, f"M{number}-02": answer},
            )
        capsys.readouterr()
        run(programs=programs, repository=repository, directory=directory)

        printed = capsys.readouterr().out
        assert "unlocked door" in printed
        assert "- *Builder, pre-existing:* older" in printed
        body = (directory / "pull_request_body.md").read_text(encoding="utf-8")
        assert "door" not in body

    def test_the_owner_is_told_why_the_text_is_private(
        self,
        programs: FakePrograms,
        repository: ThrowawayRepository,
        directory: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A security finding that was fixed, and nothing else."""
        programs.reviewer.findings = [make_finding(title="gate", area=Area.SECURITY)]
        with pytest.raises(ActionNeededError):
            run(programs=programs, repository=repository, directory=directory)
        decide_all(directory / "round-1", verdict=Verdict.FIXED)
        repository.commit_file("code.py", text="value = 3\n")
        programs.reviewer.findings = []
        capsys.readouterr()
        run(programs=programs, repository=repository, directory=directory)
        assert "gate" in capsys.readouterr().out
        body = (directory / "pull_request_body.md").read_text(encoding="utf-8")
        assert "gate" not in body

    def test_the_owner_is_told_the_verdict_and_the_risks(
        self,
        programs: FakePrograms,
        repository: ThrowawayRepository,
        directory: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        programs.reviewer.findings = [
            make_finding(title="open gate", area=Area.DATA, origin=Origin.PRE_EXISTING)
        ]
        with pytest.raises(ActionNeededError, match="has findings"):
            run(programs=programs, repository=repository, directory=directory)
        decide_all(directory / "round-1", verdict=Verdict.PRE_EXISTING)
        programs.merge_reviewer.findings = [
            make_finding(
                title="open window", area=Area.SECURITY, severity=Severity.MINOR
            )
        ]
        programs.merge_reviewer.risks = [
            make_risk(),
            make_risk(title="open door", area=Area.SECURITY),
        ]
        run(programs=programs, repository=repository, directory=directory)

        printed = capsys.readouterr().out
        assert "merge check: ready to merge\n- `fake-model`: as found" in printed
        assert (
            "**high data** old rows. They are gone. Precaution: back up first"
            in printed
        )
        assert "**high security** open door" in printed
        _, private = printed.split("tell the owner the risks above")
        assert "open window" in private
        assert "open gate" in private
        body = (directory / "pull_request_body.md").read_text(encoding="utf-8")
        assert "2 risk(s) and 1 small finding(s)" in body
        assert "open door" not in body
        assert "open window" not in body
        assert "open gate" not in body

    @pytest.mark.parametrize(
        "failed_on_base", ["", "scenarios/test_ping.py::test_other"]
    )
    def test_a_scenario_that_does_not_fail_without_the_fix_shows_no_bug(
        self,
        programs: FakePrograms,
        repository: ThrowawayRepository,
        directory: Path,
        failed_on_base: str,
    ) -> None:
        programs.failed_on_base = failed_on_base
        with pytest.raises(ActionNeededError, match="has to fail without the fix"):
            run(programs=programs, repository=repository, directory=directory)

    @pytest.mark.parametrize("name", ["src/new.html", "helper.py", "src/jauns_ā.py"])
    def test_code_outside_git_is_refused(
        self,
        programs: FakePrograms,
        repository: ThrowawayRepository,
        directory: Path,
        name: str,
    ) -> None:
        path = repository.directory / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("", encoding="utf-8")
        with pytest.raises(ActionNeededError, match=re.escape(name)):
            run(programs=programs, repository=repository, directory=directory)
        assert programs.names == []

    def test_a_change_while_it_runs_voids_the_results(
        self,
        programs: FakePrograms,
        repository: ThrowawayRepository,
        directory: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def run_and_change(arguments: list[str], *, directory: Path) -> CommandResult:
            (repository.directory / "code.py").write_text("value = 9\n", "utf-8")
            return programs.run_command(arguments, directory=directory)

        monkeypatch.setattr(checks, "run_command", run_and_change)
        with pytest.raises(ActionNeededError, match="changed while the pipeline ran"):
            run(programs=programs, repository=repository, directory=directory)
        assert PipelineState.load(directory=directory).passed_at == {}
