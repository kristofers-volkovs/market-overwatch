from pathlib import Path

import pytest

from pipeline import checks, pull_request, video
from pipeline.commands import CommandResult
from pipeline.errors import ActionNeededError
from pipeline.findings import Review
from pipeline.reviewers import Reviewer
from pipeline.run import run_pipeline
from pipeline.state import PipelineState
from tests.pipeline.conftest import ThrowawayRepository

URL = "https://github.com/owner/project/pull/7"
DESCRIPTION = "# Title\n## What was built\n## How it works\n## How to test it by hand\n"
SCENARIO = "scenarios/test_ping.py::test_ping"
PASSED = CommandResult(exit_code=0, output=URL, errors="")
SCENARIO_FAILED = CommandResult(
    exit_code=1,
    output=f"== short test summary info ==\nFAILED {SCENARIO} - no reply\n",
    errors="",
)


class FakePrograms:
    """Everything passes; a recording leaves a video, and fails on the base."""

    def __init__(self) -> None:
        self.names: list[str] = []
        self.scenario_fails_on_base = True

    def review(
        self, *, prompt: str, directory: Path, answer_path: Path
    ) -> CommandResult:
        del prompt, directory
        self.names.append("review")
        answer_path.write_text(Review(findings=[]).model_dump_json(), encoding="utf-8")
        return PASSED

    def run(self, arguments: list[str], *, directory: Path) -> CommandResult:
        *_, last = arguments
        if last.startswith("--record-video="):
            path = Path(last.removeprefix("--record-video="))
            path.write_bytes(b"video")
            self.names.append(path.stem)
            on_base = directory.name == "base"
            return (
                SCENARIO_FAILED if on_base and self.scenario_fails_on_base else PASSED
            )
        self.names.append(" ".join(arguments[:3] if arguments[0] == "gh" else [last]))
        return PASSED


@pytest.fixture
def programs(
    monkeypatch: pytest.MonkeyPatch, repository: ThrowawayRepository
) -> FakePrograms:
    fake = FakePrograms()
    for module in (checks, video, pull_request):
        monkeypatch.setattr(module, "run_command", fake.run)
    monkeypatch.setattr(repository, "push", lambda: None)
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
        reviewers=[Reviewer(name="fake", model="fake-model", ask=programs.review)],
    )


class TestRunPipeline:
    def test_every_step_in_order_and_only_once_for_a_commit(
        self, programs: FakePrograms, repository: ThrowawayRepository, directory: Path
    ) -> None:
        assert run(programs=programs, repository=repository, directory=directory) == URL
        assert programs.names[:2] == ["lint", "run-db"]
        assert set(programs.names[2:4]) == {"--ignore=tests/scenarios", "scenarios"}
        assert programs.names[4:] == [
            "review",
            "review",
            "after",
            "before",
            "gh pr view",
            "gh pr create",
            "gh pr ready",
        ]

        body = (directory / "pull_request_body.md").read_text(encoding="utf-8")
        assert "By `fake-model`," in body

        programs.names.clear()
        run(programs=programs, repository=repository, directory=directory)
        assert programs.names == ["gh pr view", "gh pr create", "gh pr ready"]

    def test_a_new_commit_passes_every_step_again(
        self, programs: FakePrograms, repository: ThrowawayRepository, directory: Path
    ) -> None:
        run(programs=programs, repository=repository, directory=directory)
        programs.names.clear()
        repository.commit_file("code.py", text="value = 3\n")

        run(programs=programs, repository=repository, directory=directory)

        assert programs.names[0] == "lint"
        assert "after" in programs.names
        assert len(PipelineState.load(directory=directory).rounds) == 2

    def test_a_scenario_that_passes_without_the_fix_shows_no_bug(
        self, programs: FakePrograms, repository: ThrowawayRepository, directory: Path
    ) -> None:
        programs.scenario_fails_on_base = False
        with pytest.raises(ActionNeededError, match="has to fail without the fix"):
            run(programs=programs, repository=repository, directory=directory)

    def test_code_outside_git_is_refused(
        self, programs: FakePrograms, repository: ThrowawayRepository, directory: Path
    ) -> None:
        (repository.directory / "src").mkdir()
        (repository.directory / "src" / "new.py").write_text("", encoding="utf-8")
        with pytest.raises(ActionNeededError, match=r"src/new\.py"):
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
            return programs.run(arguments, directory=directory)

        monkeypatch.setattr(checks, "run_command", run_and_change)
        with pytest.raises(ActionNeededError, match="changed while the pipeline ran"):
            run(programs=programs, repository=repository, directory=directory)
        assert PipelineState.load(directory=directory).passed_at == {}
