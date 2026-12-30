"""The steps in order: each result belongs to one commit."""

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from pipeline.checks import CHECK_NAMES, CheckRunner
from pipeline.errors import ActionNeededError
from pipeline.findings import (
    Area,
    describe_finding,
    describe_risk,
    share_security_area,
)
from pipeline.git_repository import GitRepository
from pipeline.merge_check import MergeCheckStep
from pipeline.pull_request import (
    MergeVerdict,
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
    merge_check_step = MergeCheckStep(
        repository=repository, state=state, directory=directory, reviewers=reviewers
    )
    print("reviews: a new round takes several minutes", flush=True)
    try:
        if not merge_check_step.replaces_rounds(
            commit=commit, rounds=review_step.results()
        ):
            review_step.advance(commit=commit)
        rounds = review_step.results()
        print(f"reviews settled after {len(rounds)} round(s)", flush=True)
        print("merge check: a new one takes several minutes", flush=True)
        merge_check_step.advance(commit=commit, rounds=rounds)
    finally:
        state.save(directory=directory)
    checks = merge_check_step.results(rounds=rounds)
    shared = share_security_area([*rounds, *(check.blockers for check in checks)])
    rounds = shared[: len(rounds)]
    verdict = MergeVerdict(
        rounds=rounds,
        checks=[
            replace(check, blockers=blockers)
            for check, blockers in zip(checks, shared[len(rounds) :], strict=True)
        ],
        commit=commit,
    )
    print(f"merge check: {verdict.headline}", flush=True)
    videos = record_videos(
        repository=repository,
        state=state,
        directory=directory,
        commit=commit,
        branch=branch,
    )

    description = read_description(directory)
    reviews = ReviewSummary(
        rounds=rounds,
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
            verdict=verdict,
            no_video_reason=state.no_video_reason,
        ),
        videos=videos,
        draft=not verdict.is_ready,
    )
    tell_the_owner(reviews=reviews, verdict=verdict)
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


def tell_the_owner(*, reviews: ReviewSummary, verdict: MergeVerdict) -> None:
    """The verdict and the risks, and what the public pull request leaves out."""
    print(f"\nmerge check: {verdict.headline}")
    for assessment in verdict.last_check.assessments:
        print(f"- `{assessment.model}`: {assessment.summary}")
    print("\nrisks of the merge:")
    for check in verdict.standing_checks:
        for risk in check.risks:
            print(f"{describe_risk(risk)}{verdict.source_of(check)}")
    if not verdict.risks:
        print("none named")
    private_risks = [risk for risk in verdict.risks if risk.area is Area.SECURITY]
    private_findings = [*reviews.for_the_owner_only(), *verdict.private_notes()]
    if private_risks or private_findings or verdict.private_blockers():
        print("\nnot in the pull request, which is public; tell the owner:")
    for private_risk in private_risks:
        print(f"- the risk: {private_risk.title}")
    for finding in private_findings:
        print(f"\n{describe_finding(finding)}")
    for blocker in verdict.private_blockers():
        print(f"\n{describe_finding(blocker)}\n- {verdict.builder_answer(blocker)}")


def require_committed(repository: GitRepository) -> None:
    changed = repository.uncommitted_files()
    if changed:
        raise ActionNeededError(
            f"results belong to a commit. Commit or undo: {', '.join(changed)}"
        )
    untracked = repository.untracked_files()
    if untracked:
        print(f"not in git, so not in the pull request: {', '.join(untracked)}")
