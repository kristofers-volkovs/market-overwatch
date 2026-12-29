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
from pipeline.video import VideoRecorder, video_name

CHECKS_STEP = "checks"
VIDEO_STEP = "video"
REMOTE_PREFIX = "origin/"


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
    branch = repository.branch()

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
        repository=repository,
        state=state,
        directory=directory,
        commit=commit,
        branch=branch,
    )

    description = read_description(directory)
    reviews = ReviewSummary(
        rounds=review_step.results(),
        has_unreviewed_commits=state.rounds[-1].commit != commit,
        tests_failing_on_base=state.tests_failing_on_base,
        reviewer_models=list(
            dict.fromkeys(
                model for each in state.rounds for model in each.reviewer_models
            )
        ),
        missing_reviews=[
            f"round {each.number}, {missing}"
            for each in state.rounds
            for missing in each.missing_reviews
        ],
    )
    repository.require_unchanged(commit=commit)
    url = PullRequestPublisher(
        repository=repository,
        branch=branch,
        base_branch=state.base.removeprefix(REMOTE_PREFIX),
        directory=directory,
    ).publish(
        commit=commit,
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
    *,
    repository: GitRepository,
    state: PipelineState,
    directory: Path,
    commit: str,
    branch: str,
) -> list[Path]:
    """The videos of this commit, recorded unless they are there."""
    if state.video_scenario is None:
        return []
    recorder = VideoRecorder(
        repository=repository,
        scenario=state.video_scenario,
        directory=directory / "video",
        name=video_name(branch=branch, scenario=state.video_scenario),
    )
    if state.passed_at.get(VIDEO_STEP) != commit:
        print(f"recording {state.video_scenario}", flush=True)
        recorder.record_after()
        if state.fixes_bug:
            recorder.record_before(base_commit=repository.common_commit(state.base))
        repository.require_unchanged(commit=commit)
        state.passed_at[VIDEO_STEP] = commit
        state.save(directory=directory)
    if state.fixes_bug:
        return [recorder.before_path, recorder.after_path]
    return [recorder.after_path]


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
    if untracked:
        print(f"not in git, so not in the pull request: {', '.join(untracked)}")
