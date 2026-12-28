"""The steps in order: each result belongs to one commit."""

from pathlib import Path

from pipeline.checks import CHECK_NAMES, CheckRunner
from pipeline.errors import ActionNeededError
from pipeline.findings import Area
from pipeline.git_repository import GitRepository
from pipeline.pull_request import (
    pre_existing_findings,
    pre_existing_section,
    publish,
    read_description,
    review_section,
)
from pipeline.review import ReviewStep, describe_finding
from pipeline.state import PipelineState
from pipeline.video import AFTER_VIDEO, BEFORE_VIDEO, VideoRecorder

CHECKS_STEP = "checks"
VIDEO_STEP = "video"
REMOTE_PREFIX = "origin/"


def run_pipeline(*, repository: GitRepository, directory: Path) -> str:
    """Go on from where the branch is; the pull request's URL.

    Raises `ActionNeededError` with what the builder has to do first.
    """
    state = PipelineState.load(directory=directory)
    require_committed(repository)
    head = repository.head_commit()
    base_commit = repository.common_commit(state.base)

    if state.passed_at.get(CHECKS_STEP) != head:
        print(f"running {', '.join(CHECK_NAMES)}", flush=True)
        state.tests_failing_on_base = CheckRunner(
            repository=repository, base=base_commit, log_directory=directory / "logs"
        ).run_all()
        mark_passed(state=state, step=CHECKS_STEP, commit=head, directory=directory)
    print("checks PASS", flush=True)

    review_step = ReviewStep(repository=repository, state=state, directory=directory)
    print("reviews: a new round takes several minutes", flush=True)
    try:
        review_step.advance()
    finally:
        state.save(directory=directory)
    print(f"reviews settled after {len(state.rounds)} round(s)", flush=True)

    video_directory = directory / "video"
    if state.video_scenario is not None and state.passed_at.get(VIDEO_STEP) != head:
        print(f"recording {state.video_scenario}", flush=True)
        recorder = VideoRecorder(
            repository=repository,
            scenario=state.video_scenario,
            directory=video_directory,
        )
        recorder.record_after()
        if state.fixes_bug:
            recorder.record_before(base_commit=base_commit)
        mark_passed(state=state, step=VIDEO_STEP, commit=head, directory=directory)

    title, description = read_description(directory)
    results = review_step.results()
    pre_existing = pre_existing_findings(results)
    for finding in pre_existing:
        if finding.area is Area.SECURITY:
            print(
                f"tell the owner, it is not in the pull request:\n{describe_finding(finding)}"
            )
    has_unreviewed_commits = review_step.has_unreviewed_commits()
    sections = [
        description,
        pre_existing_section(
            findings=pre_existing,
            failing_tests=state.tests_failing_on_base,
        ),
        review_section(results=results, has_unreviewed_commits=has_unreviewed_commits),
    ]
    if state.no_video_reason is not None:
        sections.append(f"## Video\n\nNone: {state.no_video_reason}")
    return publish(
        repository=repository,
        base_branch=state.base.removeprefix(REMOTE_PREFIX),
        title=title,
        body="\n\n".join(sections),
        videos=recorded_videos(state=state, directory=video_directory),
        draft=has_unreviewed_commits,
        directory=directory,
    )


def mark_passed(
    *, state: PipelineState, step: str, commit: str, directory: Path
) -> None:
    state.passed_at[step] = commit
    state.save(directory=directory)


def recorded_videos(*, state: PipelineState, directory: Path) -> list[Path]:
    if state.video_scenario is None:
        return []
    names = [BEFORE_VIDEO, AFTER_VIDEO] if state.fixes_bug else [AFTER_VIDEO]
    return [directory / name for name in names]


def require_committed(repository: GitRepository) -> None:
    changed = repository.uncommitted_files()
    if changed:
        raise ActionNeededError(
            "results belong to a commit. Commit or undo: " + ", ".join(changed)
        )
    untracked = repository.untracked_files()
    if untracked:
        print("not in git, so not in the pull request: " + ", ".join(untracked))
