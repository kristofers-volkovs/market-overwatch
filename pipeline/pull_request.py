"""Step 7: the pull request, with the verdict, the video and what the reviews found."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pipeline.commands import run_command
from pipeline.errors import ActionNeededError
from pipeline.findings import (
    Area,
    NumberedFinding,
    Risk,
    RoundResult,
    Verdict,
    describe_risk,
)
from pipeline.git_repository import GitRepository
from pipeline.merge_check import MergeCheckResult, last_blocked

DESCRIPTION_FILENAME = "pull_request.md"
REQUIRED_HEADINGS = (
    "## What was built",
    "## How it works",
    "## How to test it by hand",
)
# A duplicate goes the way of the finding it names.
SETTLED_VERDICTS = (Verdict.FIXED, Verdict.DUPLICATE)
PULL_REQUEST_URL = re.compile(r"https://\S+/pull/\d+")


@dataclass(frozen=True, slots=True, kw_only=True)
class Description:
    """What the builder wrote."""

    title: str
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewSummary:
    rounds: Sequence[RoundResult]
    tests_failing_on_base: Sequence[str]
    reviewer_models: Sequence[str]
    missing_reviews: Sequence[str]

    def decided(self, verdict: Verdict) -> list[NumberedFinding]:
        return [
            finding for result in self.rounds for finding in result.decided(verdict)
        ]

    def reason(self, finding: NumberedFinding) -> str:
        [reason] = [
            result.decisions[finding.id].reason
            for result in self.rounds
            if finding.id in result.decisions
        ]
        return reason

    def for_the_owner_only(self) -> list[NumberedFinding]:
        return unfixed_security_findings(self.rounds)


def unfixed_security_findings(rounds: Sequence[RoundResult]) -> list[NumberedFinding]:
    """What only the owner is told: the repository is public."""
    return [
        finding
        for verdict in (Verdict.PRE_EXISTING, Verdict.REJECTED)
        for result in rounds
        for finding in result.decided(verdict)
        if finding.area is Area.SECURITY
    ]


@dataclass(frozen=True, slots=True, kw_only=True)
class MergeVerdict:
    """What the merge checks say about `commit`; the last one counts."""

    rounds: Sequence[RoundResult]
    checks: Sequence[MergeCheckResult]
    commit: str

    @property
    def last_check(self) -> MergeCheckResult:
        return self.checks[-1]

    @property
    def standing_checks(self) -> list[MergeCheckResult]:
        """The last check and the blocked ones it followed: nobody repeats their risks."""
        return [*last_blocked(self.checks[:-1]), self.last_check]

    @property
    def is_ready(self) -> bool:
        return not self.last_check.is_blocked

    @property
    def has_unseen_commits(self) -> bool:
        return self.last_check.commit != self.commit

    @property
    def headline(self) -> str:
        return "ready to merge" if self.is_ready else "not ready, needs your decision"

    @property
    def risks(self) -> list[Risk]:
        return [risk for check in self.standing_checks for risk in check.risks]

    @property
    def notes(self) -> list[NumberedFinding]:
        return [note for check in self.standing_checks for note in check.notes]

    @property
    def missing_reviews(self) -> list[str]:
        return [
            f"merge check {check.blockers.number}, {missing}"
            for check in self.standing_checks
            for missing in check.missing_reviews
        ]

    @property
    def has_security_matter(self) -> bool:
        """Then only the verdict is public: anything else may describe the same problem."""
        standing_findings = [
            *unfixed_security_findings(self.rounds),
            *self.standing_blockers(),
            *self.notes,
        ]
        areas = [
            *(finding.area for finding in standing_findings),
            *(risk.area for risk in self.risks),
        ]
        return Area.SECURITY in areas

    def standing_blockers(self) -> list[NumberedFinding]:
        """Those not settled by a fix that a later check has seen."""
        return [
            finding
            for check in self.checks
            for finding in check.blockers.findings
            if check is self.last_check
            or check.blockers.decisions[finding.id].verdict not in SETTLED_VERDICTS
        ]

    def builder_answer(self, finding: NumberedFinding) -> str:
        decisions = {
            finding_id: decision
            for result in [*self.rounds, *(check.blockers for check in self.checks)]
            for finding_id, decision in result.decisions.items()
        }
        decision = decisions[finding.id]
        prefix = ""
        if decision.verdict is Verdict.DUPLICATE:
            original_id = decision.reason.strip()
            prefix = f"the same as {original_id}, "
            decision = decisions[original_id]
        return f"*Builder, {prefix}{decision.verdict}:* {decision.reason}".strip()

    def source_of(self, check: MergeCheckResult) -> str:
        """Words to add to what an earlier check said: a fix may have settled it."""
        if check is self.last_check:
            return ""
        number = check.blockers.number
        return f" *(merge check {number}, before its blockers were settled)*"


def read_description(directory: Path) -> Description:
    path = directory / DESCRIPTION_FILENAME
    instructions = (
        f"Write {path}: the title on the first line as `# title`, then"
        f" {', '.join(f'`{heading}`' for heading in REQUIRED_HEADINGS)}. Keep it short."
    )
    if not path.exists():
        raise ActionNeededError(instructions)
    first_line, _, text = path.read_text(encoding="utf-8").partition("\n")
    if not first_line.startswith("# ") or any(
        heading not in text for heading in REQUIRED_HEADINGS
    ):
        raise ActionNeededError(f"{path} is not complete. {instructions}")
    return Description(title=first_line.removeprefix("# ").strip(), text=text.strip())


def pull_request_body(
    *,
    description: Description,
    reviews: ReviewSummary,
    verdict: MergeVerdict,
    no_video_reason: str | None,
) -> str:
    sections = [
        merge_check_section(verdict),
        description.text,
        pre_existing_section(reviews),
        review_section(reviews),
    ]
    if no_video_reason is not None:
        sections.append(f"## Video\n\nNone: {no_video_reason}")
    return "\n\n".join(sections)


def merge_check_section(verdict: MergeVerdict) -> str:
    """The verdict, what blocks and the risks: what the owner reads first."""
    is_public = not verdict.has_security_matter
    lines = ["## Merge check", "", f"**{verdict.headline.capitalize()}.**", ""]
    lines += [
        f"- `{assessment.model}`: {'not ready' if assessment.blockers else 'ready'}."
        + (f" {assessment.summary}" if is_public else "")
        for assessment in verdict.last_check.assessments
    ]
    if verdict.missing_reviews:
        lines += ["", missing_line(verdict.missing_reviews)]
    if verdict.has_unseen_commits:
        lines += [
            "",
            "What was committed after this last check passed the tests, but no reviewer"
            " has seen it.",
        ]
    if is_public:
        lines += merge_check_details(verdict)
    else:
        lines += [
            "",
            f"Told to the owner only: {len(verdict.standing_blockers())} blocker(s),"
            f" {len(verdict.risks)} risk(s) and {len(verdict.notes)} small finding(s)."
            " At least one matter is about security, and this text is public.",
        ]
    return "\n".join(lines)


def merge_check_details(verdict: MergeVerdict) -> list[str]:
    lines: list[str] = []
    if verdict.last_check.is_blocked:
        blockers = blocker_lines(verdict, check=verdict.last_check)
        lines += ["", "**Still blocks it:**", "", *blockers]
    risks = [
        f"{describe_risk(risk)}{verdict.source_of(check)}"
        for check in verdict.standing_checks
        for risk in check.risks
    ]
    lines += ["", "### Risks", "", *(risks or ["None named."])]
    settled = [
        line
        for check in verdict.checks[:-1]
        for line in blocker_lines(verdict, check=check)
    ]
    if settled:
        lines += ["", *details("Blocked an earlier merge check", lines=settled)]
    notes = [
        f"- **{finding.severity} {finding.area}** `{finding.file}:{finding.line}`"
        f" {finding.title}. {finding.problem}{verdict.source_of(check)}"
        for check in verdict.standing_checks
        for finding in check.notes
    ]
    if notes:
        lines += ["", *details("Does not block, left as it is", lines=notes)]
    return lines


def blocker_lines(verdict: MergeVerdict, *, check: MergeCheckResult) -> list[str]:
    """Each blocker with both sides' arguments; a fixed security one is left out."""
    return [
        f"- {finding.id} **{finding.severity} {finding.area}**"
        f" `{finding.file}:{finding.line}` {finding.title} ({finding.reviewer})."
        f" {finding.problem} {verdict.builder_answer(finding)}"
        for finding in check.blockers.findings
        if finding.area is not Area.SECURITY
    ]


def details(title: str, *, lines: Sequence[str]) -> list[str]:
    """The lines, folded away under the title."""
    return [f"<details><summary>{title}</summary>", "", *lines, "", "</details>"]


def missing_line(missing_reviews: Sequence[str]) -> str:
    return (
        f"**Missing:** {'; '.join(missing_reviews)}. The model was not available, so"
        " the pipeline went on without it."
    )


def review_section(reviews: ReviewSummary) -> str:
    models = " and ".join(f"`{model}`" for model in reviews.reviewer_models)
    headings = ["Round", "Findings", *(verdict.capitalize() for verdict in Verdict)]
    lines = [
        "## Review",
        "",
        f"By {models}, each in fresh sessions of its own.",
        "",
        table_row(headings),
        table_row(["---"] * len(headings)),
    ]
    for result in reviews.rounds:
        counts = [len(result.decided(verdict)) for verdict in Verdict]
        lines.append(table_row([result.number, len(result.findings), *counts]))
    if reviews.missing_reviews:
        lines += ["", missing_line(reviews.missing_reviews)]
    rejected = public_lines(
        [
            (
                finding,
                f"- `{finding.file}` {finding.title} ({finding.reviewer},"
                f" {finding.severity}): {reviews.reason(finding)}",
            )
            for finding in reviews.decided(Verdict.REJECTED)
        ]
    )
    if rejected:
        lines += ["", *details("Rejected findings, with the reason", lines=rejected)]
    return "\n".join(lines)


def pre_existing_section(reviews: ReviewSummary) -> str:
    issues = [
        *(
            f"- **test** `{test}` fails on the base too"
            for test in reviews.tests_failing_on_base
        ),
        *public_lines(
            [
                (
                    finding,
                    f"- **{finding.severity} {finding.area}**"
                    f" `{finding.file}:{finding.line}` {finding.title}."
                    f" {finding.problem}",
                )
                for finding in reviews.decided(Verdict.PRE_EXISTING)
            ]
        ),
    ]
    return "\n".join(
        ["## Pre-existing issues, not fixed here", "", *(issues or ["None found."])]
    )


def public_lines(described: Sequence[tuple[NumberedFinding, str]]) -> list[str]:
    """The lines, without those of security findings, which are only counted."""
    public = [line for finding, line in described if finding.area is not Area.SECURITY]
    withheld_count = len(described) - len(public)
    if withheld_count:
        public.append(f"- {withheld_count} security finding(s), told to the owner only")
    return public


def table_row(cells: Sequence[object]) -> str:
    return f"| {' | '.join(str(cell) for cell in cells)} |"


class PullRequestPublisher:
    """Opens the branch's pull request, or updates the open one."""

    def __init__(
        self,
        *,
        repository: GitRepository,
        branch: str,
        base_branch: str,
        directory: Path,
    ) -> None:
        self.__repository = repository
        self.__branch = branch
        self.__base_branch = base_branch
        self.__body_path = directory / "pull_request_body.md"

    def publish(
        self, *, commit: str, title: str, body: str, videos: Sequence[Path], draft: bool
    ) -> str:
        """Push the commit and send the pull request; its URL."""
        if draft and self.__is_open():
            # Before the push, so unreviewed commits are never in one that is ready.
            self.__run_gh("ready", self.__branch, "--undo")
        self.__repository.push(commit=commit, branch=self.__branch)
        try:
            url = self.__send(
                title=title,
                body=f"{body}\n\n{video_section(videos)}",
                videos=videos,
                draft=draft,
            )
        except ActionNeededError as refusal:
            if not videos:
                raise
            # Some access tokens may not upload files.
            print(f"the video was not attached: {refusal}")
            names = [video.relative_to(self.__repository.directory) for video in videos]
            url = self.__send(
                title=title,
                body=f"{body}\n\n{local_video_section(names)}",
                videos=[],
                draft=draft,
            )
        if not draft:
            self.__run_gh("ready", self.__branch)
        return url

    def __send(
        self, *, title: str, body: str, videos: Sequence[Path], draft: bool
    ) -> str:
        self.__body_path.write_text(body, encoding="utf-8")
        # Asked each time: a failed upload may have opened it all the same.
        if self.__is_open():
            action = ["edit", self.__branch]
        elif draft:
            action = ["create", f"--head={self.__branch}", "--draft"]
        else:
            action = ["create", f"--head={self.__branch}"]
        output = self.__run_gh(
            *action,
            f"--base={self.__base_branch}",
            f"--title={title}",
            f"--body-file={self.__body_path}",
            *(f"--attach={video}" for video in videos),
        )
        url = PULL_REQUEST_URL.search(output)
        if url is None:
            raise ActionNeededError(f"gh named no pull request: {output}")
        return url.group()

    def __is_open(self) -> bool:
        """`list`, not `view`: that fails alike without one and without a connection."""
        count = self.__run_gh(
            "list",
            f"--head={self.__branch}",
            "--state=open",
            "--json=number",
            "--jq=length",
        )
        return int(count) > 0

    def __run_gh(self, *arguments: str) -> str:
        result = run_command(
            ["gh", "pr", *arguments], directory=self.__repository.directory
        )
        if not result.succeeded:
            raise ActionNeededError(
                f"`gh pr {arguments[0]}` failed: {result.errors.strip()}"
            )
        return result.output


def video_section(videos: Sequence[Path]) -> str:
    """Each reference alone in its paragraph: `gh` turns it into a player."""
    if not videos:
        return ""
    shown = [f"### {video.stem}\n\n![]({video})" for video in videos]
    return "\n\n".join(["## Video", *shown])


def local_video_section(videos: Sequence[Path]) -> str:
    shown = "\n".join(f"- `{video}`" for video in videos)
    return f"## Video\n\nNot uploaded. On the machine that opened this:\n\n{shown}"
