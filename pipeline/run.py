"""The steps in order: each result belongs to one commit."""

from collections.abc import Sequence
from pathlib import Path

from pipeline.checks import CHECK_NAMES, CheckRunner
from pipeline.errors import ActionNeededError
from pipeline.findings import NumberedFinding, describe_finding
from pipeline.git_repository import GitRepository
from pipeline.pull_request import (
    PullRequestPublisher,
    ReviewSummary,
    pull_request_body,
    read_description,
)
from pipeline.review import ReviewStep
from pipeline.reviewers import REVIEWERS, Reviewer
from pipeline.state import PipelineState
from pipeline.video import AFTER_VIDEO, BEFORE_VIDEO, VideoRecorder

CHECKS_STEP = "checks"
VIDEO_STEP = "video"
REMOTE_PREFIX = "origin/"
# An untracked file here can make a check pass that fails without it.
CODE_PATHS = ("src/", "tests/", "scenarios/", "pipeline/", "conftest.py")


def run_pipeline(
    *,
    repository: GitRepository,
    directory: Path,
    reviewers: Sequence[Reviewer] = REVIEWERS,
) -> str:
    """Go on from where the branch is; the pull request's URL.

    Raises `ActionNeededError` with what the builder has to do first.
    """
    state = PipelineState.load(directory=directory)
    require_committed(repository)
    commit = repository.head_commit()

    pass_checks(repository=repository, state=state, directory=directory, commit=commit)
    review_step = ReviewStep(
        repository=repository, state=state, directory=directory, reviewers=reviewers
    )
    print("reviews: a new round takes several minutes", flush=True)
    try:
        review_step.advance(commit=commit)
    finally:
        state.save(directory=directory)
    print(f"reviews settled after {len(state.rounds)} round(s)", flush=True)
    videos = record_videos(
        repository=repository, state=state, directory=directory, commit=commit
    )

    description = read_description(directory)
    reviews = ReviewSummary(
        rounds=review_step.results(),
        has_unreviewed_commits=state.rounds[-1].commit != commit,
        tests_failing_on_base=state.tests_failing_on_base,
    )
    repository.require_unchanged(commit=commit)
    url = PullRequestPublisher(
        repository=repository,
        base_branch=state.base.removeprefix(REMOTE_PREFIX),
        directory=directory,
    ).publish(
        title=description.title,
        body=pull_request_body(
            description=description,
            reviews=reviews,
            no_video_reason=state.no_video_reason,
        ),
        videos=videos,
        draft=reviews.has_unreviewed_commits,
    )
    tell_the_owner(reviews.for_the_owner_only())
    return url


def pass_checks(
    *, repository: GitRepository, state: PipelineState, directory: Path, commit: str
) -> None:
    if state.passed_at.get(CHECKS_STEP) != commit:
        print(f"running {', '.join(CHECK_NAMES)}", flush=True)
        state.tests_failing_on_base = CheckRunner(
            repository=repository,
            base_commit=repository.common_commit(state.base),
            log_directory=directory / "logs",
        ).run_all()
        repository.require_unchanged(commit=commit)
        state.passed_at[CHECKS_STEP] = commit
        state.save(directory=directory)
    print("checks PASS", flush=True)


def record_videos(
    *, repository: GitRepository, state: PipelineState, directory: Path, commit: str
) -> list[Path]:
    """The videos of this commit, recorded unless they are there."""
    if state.video_scenario is None:
        return []
    video_directory = directory / "video"
    if state.passed_at.get(VIDEO_STEP) != commit:
        print(f"recording {state.video_scenario}", flush=True)
        recorder = VideoRecorder(
            repository=repository,
            scenario=state.video_scenario,
            directory=video_directory,
        )
        recorder.record_after()
        if state.fixes_bug:
            recorder.record_before(base_commit=repository.common_commit(state.base))
        repository.require_unchanged(commit=commit)
        state.passed_at[VIDEO_STEP] = commit
        state.save(directory=directory)
    names = [BEFORE_VIDEO, AFTER_VIDEO] if state.fixes_bug else [AFTER_VIDEO]
    return [video_directory / name for name in names]


def tell_the_owner(findings: Sequence[NumberedFinding]) -> None:
    if findings:
        print("\nnot in the pull request, which is public; tell the owner:")
    for finding in findings:
        print(f"\n{describe_finding(finding)}")


def require_committed(repository: GitRepository) -> None:
    changed = repository.uncommitted_files()
    if changed:
        raise ActionNeededError(
            f"results belong to a commit. Commit or undo: {', '.join(changed)}"
        )
    untracked = repository.untracked_files()
    untracked_code = [path for path in untracked if path.startswith(CODE_PATHS)]
    if untracked_code:
        raise ActionNeededError(
            "the checks would use files the pull request will not have. Commit or"
            f" remove: {', '.join(untracked_code)}"
        )
    if untracked:
        print(f"not in git, so not in the pull request: {', '.join(untracked)}")
