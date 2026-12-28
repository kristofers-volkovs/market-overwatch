import re
from collections.abc import Sequence
from pathlib import Path

import pytest

from pipeline import checks, pull_request, video
from pipeline.commands import CommandResult
from pipeline.errors import ActionNeededError
from pipeline.findings import Review
from pipeline.pytest_run import PytestResult
from pipeline.reviewers import Reviewer
from pipeline.run import run_pipeline
from pipeline.state import PipelineState
from tests.pipeline.conftest import ThrowawayRepository

URL = "https://github.com/owner/project/pull/7"
DESCRIPTION = "# Title\n## What was built\n## How it works\n## How to test it by hand\n"
SCENARIO = "scenarios/test_ping.py::test_ping"
PASSED = CommandResult(exit_code=0, output=URL, errors="")


class FakePrograms:
    """Everything passes; a recording leaves a video, and the scenario fails on the base."""

    def __init__(self) -> None:
        self.names: list[str] = []
        self.failed_on_base = SCENARIO

    def fail(self, *, prompt: str, directory: Path, answer_path: Path) -> CommandResult:
        del prompt, directory, answer_path
        return CommandResult(exit_code=1, output="", errors="usage limit")

    def review(
        self, *, prompt: str, directory: Path, answer_path: Path
    ) -> CommandResult:
        del prompt, directory
        self.names.append("review")
        answer_path.write_text(Review(findings=[]).model_dump_json(), encoding="utf-8")
        return PASSED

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
            Reviewer(name="absent", model="absent-model", ask=programs.fail),
        ],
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
            "feature-ping",
            "feature-ping-before-fix",
            "gh pr create",
            "gh pr ready",
        ]

        body = (directory / "pull_request_body.md").read_text(encoding="utf-8")
        assert "By `fake-model`," in body
        assert "round 1, bugs by `absent-model`; round 1, quality by" in body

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
