"""Reviewer sessions side by side, and who of them gave an answer."""

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from pipeline.errors import ActionNeededError
from pipeline.findings import Finding, NumberedFinding, Review
from pipeline.git_repository import GitRepository
from pipeline.reviewers import Reviewer, review_with


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewSession:
    """One reviewer with one prompt."""

    reviewer: Reviewer
    pass_name: str
    prompt: str

    @property
    def title(self) -> str:
        return f"{self.pass_name} by `{self.reviewer.model}`"


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionAnswers[Answer: Review]:
    """At least one answer for every pass."""

    given: list[tuple[ReviewSession, Answer]]
    missing: list[ReviewSession]

    @property
    def reviewer_models(self) -> list[str]:
        return list(dict.fromkeys(session.reviewer.model for session, _ in self.given))

    @property
    def missing_reviews(self) -> list[str]:
        return [session.title for session in self.missing]


def run_sessions[Answer: Review](
    sessions: Sequence[ReviewSession],
    *,
    answer_model: type[Answer],
    repository: GitRepository,
    commit: str,
    directory: Path,
) -> SessionAnswers[Answer]:
    """All answers; raises when a pass got none from any reviewer."""
    run_one = partial(
        run_session,
        answer_model=answer_model,
        repository=repository,
        commit=commit,
        directory=directory,
    )
    with ThreadPoolExecutor(max_workers=len(sessions)) as executor:
        answers = list(executor.map(run_one, sessions))
    given: list[tuple[ReviewSession, Answer]] = []
    missing: list[ReviewSession] = []
    for session, answer in zip(sessions, answers, strict=True):
        if answer is None:
            missing.append(session)
        else:
            given.append((session, answer))
    unreviewed = {session.pass_name for session in missing} - {
        session.pass_name for session, _ in given
    }
    if unreviewed:
        raise ActionNeededError(
            f"nobody reviewed {' and '.join(sorted(unreviewed))}: no reviewer was"
            f" available. See the logs in {directory}, and run this again later."
        )
    for session in missing:
        print(f"SKIPPED: no review of {session.title}, see {directory}", flush=True)
    return SessionAnswers(given=given, missing=missing)


def run_session[Answer: Review](
    session: ReviewSession,
    *,
    answer_model: type[Answer],
    repository: GitRepository,
    commit: str,
    directory: Path,
) -> Answer | None:
    """One session's answer, kept so that a failed round repeats only the rest."""
    files_stem = (
        directory / f"{session.reviewer.name}-{session.pass_name}-{commit[:12]}"
    )
    kept_path = files_stem.with_suffix(".json")
    if kept_path.exists():
        return answer_model.model_validate_json(kept_path.read_text(encoding="utf-8"))
    answer = review_with(
        session.reviewer,
        prompt=session.prompt,
        answer_model=answer_model,
        directory=repository.directory,
        files_stem=files_stem,
    )
    repository.require_unchanged(commit=commit)
    if answer is None:
        return None
    kept_path.write_text(answer.model_dump_json(indent=2), encoding="utf-8")
    return answer


def numbered_findings(
    found: Sequence[tuple[str, Finding]], *, id_prefix: str
) -> list[NumberedFinding]:
    """The findings of all sessions, each given with its reviewer's name."""
    return [
        NumberedFinding(
            id=f"{id_prefix}-{number:02}",
            reviewer=reviewer_name,
            **finding.model_dump(),
        )
        for number, (reviewer_name, finding) in enumerate(found, start=1)
    ]
