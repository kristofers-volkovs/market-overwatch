"""`python -m pipeline start ...` once per branch, then `python -m pipeline`."""

import argparse
import fcntl
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from pipeline.errors import ActionNeededError
from pipeline.git_repository import GitRepository
from pipeline.run import run_pipeline
from pipeline.state import STATE_FILENAME, PipelineState

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIRECTORY = REPOSITORY_ROOT / "pipeline_output"
DEFAULT_BASE = "origin/main"
HOW_TO_START = (
    "start the pipeline for this branch first:\n"
    "  uv run python -m pipeline start --video scenarios/test_<name>.py::test_<name>\n"
    "Add --fixes-bug for a bug fix. With nothing to show: --no-video '<reason>'."
)


def main() -> int:
    arguments = parse_arguments()
    repository = GitRepository(directory=REPOSITORY_ROOT)
    try:
        directory = output_directory(repository)
        if arguments.command == "start":
            start(arguments=arguments, repository=repository, directory=directory)
            print("started. NEXT: make review-pipeline")
            return 0
        if not (directory / STATE_FILENAME).exists():
            raise ActionNeededError(HOW_TO_START)
        with only_pipeline_running(repository):
            url = run_pipeline(repository=repository, directory=directory)
    except ActionNeededError as needed:
        print(f"\nNEXT: {needed}\n\nThen run `make review-pipeline` again.")
        return 1
    print(
        f"\nDONE: {url}\nTell the owner what was found and fixed, whether it is ready"
        " to merge, and the risks. Do not merge."
    )
    return 0


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m pipeline", description=__doc__)
    start_parser = parser.add_subparsers(dest="command").add_parser(
        "start", help="say what this branch is, once"
    )
    video = start_parser.add_mutually_exclusive_group(required=True)
    video.add_argument("--video", help="the scenario that shows the change")
    video.add_argument("--no-video", help="why there is nothing to show")
    start_parser.add_argument(
        "--fixes-bug", action="store_true", help="also record the bug on the base"
    )
    start_parser.add_argument("--base", default=DEFAULT_BASE)
    start_parser.add_argument(
        "--review-since", help="review from this commit, not from the base"
    )
    start_parser.add_argument(
        "--review-path",
        action="append",
        default=[],
        help="review only this path in the first round; may be repeated",
    )
    return parser.parse_args()


def start(
    *, arguments: argparse.Namespace, repository: GitRepository, directory: Path
) -> None:
    if arguments.video is not None and "::" not in arguments.video:
        raise ActionNeededError(
            "--video takes one scenario: scenarios/test_<name>.py::test_<name>"
        )
    if (directory / STATE_FILENAME).exists():
        raise ActionNeededError(f"already started; to start over, remove {directory}")
    review_since = (
        repository.commit_of(arguments.review_since)
        if arguments.review_since
        else repository.common_commit(arguments.base)
    )
    PipelineState(
        base=arguments.base,
        review_since=review_since,
        review_paths=arguments.review_path,
        reviews_older_code=arguments.review_since is not None,
        # As pytest names it.
        video_scenario=arguments.video and arguments.video.removeprefix("./"),
        no_video_reason=arguments.no_video,
        fixes_bug=arguments.fixes_bug,
    ).save(directory=directory)


def output_directory(repository: GitRepository) -> Path:
    branch = repository.branch()
    if not branch or branch == DEFAULT_BASE.rpartition("/")[2]:
        raise ActionNeededError("work on a branch of its own, not on main")
    # A path of its own for each branch, as in git.
    return OUTPUT_DIRECTORY / branch


@contextmanager
def only_pipeline_running(repository: GitRepository) -> Generator[None]:
    """All worktrees share the test databases, so one pipeline at a time."""
    with (repository.shared_directory() / "pipeline.lock").open("w") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ActionNeededError(
                "another pipeline is running; wait until it ends"
            ) from None
        yield


if __name__ == "__main__":
    sys.exit(main())
