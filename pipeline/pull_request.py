"""Step 6: the pull request, with the video and what the reviews found."""

import re
from collections.abc import Sequence
from pathlib import Path

from pipeline.commands import CommandResult, run_command
from pipeline.errors import ActionNeededError
from pipeline.findings import Area, NumberedFinding, Verdict
from pipeline.git_repository import GitRepository
from pipeline.review import MAXIMUM_ROUNDS, RoundResult

DESCRIPTION_FILENAME = "pull_request.md"
REQUIRED_HEADINGS = (
    "## What was built",
    "## How it works",
    "## How to test it by hand",
)
PULL_REQUEST_URL = re.compile(r"https://\S+/pull/\d+")


def read_description(directory: Path) -> tuple[str, str]:
    """Title and text the builder wrote."""
    path = directory / DESCRIPTION_FILENAME
    form = (
        f"Write {path}: the title on the first line as `# title`, then"
        f" {', '.join(f'`{heading}`' for heading in REQUIRED_HEADINGS)}. Keep it short."
    )
    if not path.exists():
        raise ActionNeededError(form)
    first_line, _, text = path.read_text(encoding="utf-8").partition("\n")
    missing = [heading for heading in REQUIRED_HEADINGS if heading not in text]
    if not first_line.startswith("# ") or missing:
        raise ActionNeededError(f"{path} is not complete. {form}")
    return first_line.removeprefix("# ").strip(), text.strip()


def pre_existing_findings(results: Sequence[RoundResult]) -> list[NumberedFinding]:
    """What was wrong before this change and is still there."""
    return [
        finding
        for result in results
        for finding in result.decided(Verdict.PRE_EXISTING)
    ]


def review_section(
    *, results: Sequence[RoundResult], has_unreviewed_commits: bool
) -> str:
    lines = [
        "## Review",
        "",
        "Claude Opus 5.6 and GPT-6.3 Astra reviewed separately, in fresh sessions.",
        "",
        "| Round | Findings | Fixed | Rejected | Duplicate | Pre-existing |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for result in results:
        counts = [len(result.decided(verdict)) for verdict in Verdict]
        cells = [result.number, len(result.findings), *counts]
        lines.append(f"| {' | '.join(str(cell) for cell in cells)} |")
    if has_unreviewed_commits:
        lines += [
            "",
            f"**Needs your decision:** round {MAXIMUM_ROUNDS}, the last one, still led to"
            " fixes. They passed every check, but no reviewer has seen them.",
        ]
    rejected = [
        f"- `{finding.file}` {finding.title} ({finding.reviewer}, {finding.severity}):"
        f" {result.decisions[finding.id].reason}"
        for result in results
        for finding in result.decided(Verdict.REJECTED)
    ]
    if rejected:
        lines += [
            "",
            f"<details><summary>Rejected findings ({len(rejected)})</summary>",
            "",
            *rejected,
            "",
            "</details>",
        ]
    return "\n".join(lines)


def pre_existing_section(
    *, findings: Sequence[NumberedFinding], failing_tests: Sequence[str]
) -> str:
    """Listed, not fixed; a security one is only counted, the repository is public."""
    public = [finding for finding in findings if finding.area is not Area.SECURITY]
    lines = ["## Pre-existing issues, not fixed here", ""]
    lines += [f"- **test** `{test}` fails on the base too" for test in failing_tests]
    lines += [
        f"- **{finding.severity} {finding.area}** `{finding.file}:{finding.line}`"
        f" {finding.title}. {finding.problem}"
        for finding in public
    ]
    if len(public) < len(findings):
        lines.append(
            f"- {len(findings) - len(public)} security finding(s), told to the owner only"
        )
    if len(lines) == 2:
        lines.append("None found.")
    return "\n".join(lines)


def publish(
    *,
    repository: GitRepository,
    base_branch: str,
    title: str,
    body: str,
    videos: Sequence[Path],
    draft: bool,
    directory: Path,
) -> str:
    """Push the branch and open its pull request, or update the open one; its URL."""
    repository.push()
    body_path = directory / "pull_request_body.md"
    existing = run_command(
        ["gh", "pr", "view", "--json=state", "--jq=.state"],
        directory=repository.directory,
    )
    is_open = existing.succeeded and existing.output.strip() == "OPEN"

    def send(*, video_text: str, attached: Sequence[Path]) -> CommandResult:
        body_path.write_text(f"{body}\n\n{video_text}\n", encoding="utf-8")
        arguments = [
            f"--title={title}",
            f"--body-file={body_path}",
            *(f"--attach={video}" for video in attached),
        ]
        command = (
            ["gh", "pr", "edit"]
            if is_open
            else ["gh", "pr", "create", f"--base={base_branch}"]
            + (["--draft"] if draft else [])
        )
        return run_command([*command, *arguments], directory=repository.directory)

    result = send(video_text=video_section(videos), attached=videos)
    if not result.succeeded and videos:
        # Some access tokens may not upload files.
        print(f"the video could not be attached: {result.errors.strip()}")
        result = send(video_text=local_video_section(videos), attached=[])
    if not result.succeeded:
        raise ActionNeededError(f"no pull request: {result.errors.strip()}")
    url = PULL_REQUEST_URL.search(result.output)
    if url is None:
        raise ActionNeededError(f"gh named no pull request: {result.output}")
    return url.group()


def video_section(videos: Sequence[Path]) -> str:
    if not videos:
        return ""
    shown = [f"### {video.stem.capitalize()}\n\n![]({video})" for video in videos]
    return "\n\n".join(["## Video", *shown])


def local_video_section(videos: Sequence[Path]) -> str:
    shown = "\n".join(f"- `{Path(*video.parts[-3:])}`" for video in videos)
    return f"## Video\n\nNot uploaded. On the machine that opened this:\n\n{shown}"
