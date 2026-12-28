from argparse import Namespace
from pathlib import Path

import pytest

from pipeline.__main__ import OUTPUT_DIRECTORY, output_directory, start
from pipeline.errors import ActionNeededError
from pipeline.state import PipelineState
from tests.pipeline.conftest import ThrowawayRepository


def arguments_with(*, video: str) -> Namespace:
    return Namespace(
        video=video,
        no_video=None,
        fixes_bug=False,
        base="main",
        review_since=None,
        review_path=[],
    )


class TestOutputDirectory:
    def test_is_the_branch_as_a_path(self, repository: ThrowawayRepository) -> None:
        repository.run_git("switch", "--create", "fix/one")
        assert output_directory(repository) == OUTPUT_DIRECTORY / "fix" / "one"

    def test_main_is_refused(self, repository: ThrowawayRepository) -> None:
        repository.run_git("switch", "main")
        with pytest.raises(ActionNeededError, match="a branch of its own"):
            output_directory(repository)


class TestStart:
    def test_the_scenario_is_kept_as_pytest_names_it(
        self, repository: ThrowawayRepository, tmp_path: Path
    ) -> None:
        start(
            arguments=arguments_with(video="./scenarios/test_ping.py::test_ping"),
            repository=repository,
            directory=tmp_path / "output",
        )
        state = PipelineState.load(directory=tmp_path / "output")
        assert state.video_scenario == "scenarios/test_ping.py::test_ping"

    def test_a_whole_file_is_no_scenario(
        self, repository: ThrowawayRepository, tmp_path: Path
    ) -> None:
        with pytest.raises(ActionNeededError, match="takes one scenario"):
            start(
                arguments=arguments_with(video="scenarios/test_ping.py"),
                repository=repository,
                directory=tmp_path / "output",
            )
