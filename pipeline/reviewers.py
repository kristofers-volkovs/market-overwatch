"""The two models that review, each a fresh session that can only read."""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from pipeline.commands import CommandResult, run_command
from pipeline.errors import ActionNeededError
from pipeline.findings import Review

CLAUDE_MODEL = "claude-opus-5-6"
CODEX_MODEL = "gpt-6.3-astra"
EFFORT = "high"
REVIEW_TIMEOUT_SECONDS = 45 * 60
ATTEMPTS = 2


class AskReviewer(Protocol):
    """Runs one session; the result of the command and the answer, empty without one."""

    def __call__(
        self, *, prompt: str, directory: Path, answer_path: Path
    ) -> tuple[CommandResult, str]: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class Reviewer:
    name: str
    model: str
    ask: AskReviewer


def ask_claude(
    *, prompt: str, directory: Path, answer_path: Path
) -> tuple[CommandResult, str]:
    result = run_command(
        [
            "claude",
            "--print",
            # No shell, no edits outside a question, none of the owner's plugins.
            "--restricted",
            "--strict-mcp-config",
            "--no-session-persistence",
            f"--model={CLAUDE_MODEL}",
            f"--effort={EFFORT}",
            "--output-format=json",
            f"--json-schema={json.dumps(Review.model_json_schema())}",
        ],
        directory=directory,
        # Claude Code does not start inside itself while this is set.
        environment={
            name: value for name, value in os.environ.items() if name != "CLAUDECODE"
        },
        standard_input=prompt,
        timeout_seconds=REVIEW_TIMEOUT_SECONDS,
    )
    try:
        answer = json.dumps(json.loads(result.output)["structured_output"])
    except ValueError, KeyError, TypeError:
        answer = ""
    answer_path.write_text(answer, encoding="utf-8")
    return result, answer


def ask_codex(
    *, prompt: str, directory: Path, answer_path: Path
) -> tuple[CommandResult, str]:
    schema_path = answer_path.with_suffix(".schema")
    schema_path.write_text(json.dumps(Review.model_json_schema()), encoding="utf-8")
    answer_path.unlink(missing_ok=True)
    result = run_command(
        [
            "codex",
            "exec",
            "--sandbox=read-only",
            "--ephemeral",
            f"--model={CODEX_MODEL}",
            f"--effort={EFFORT}",
            f"--output-schema={schema_path}",
            f"--output-last-message={answer_path}",
            "-",
        ],
        directory=directory,
        standard_input=prompt,
        timeout_seconds=REVIEW_TIMEOUT_SECONDS,
    )
    answer = answer_path.read_text(encoding="utf-8") if answer_path.exists() else ""
    return result, answer


REVIEWERS = (
    Reviewer(name="opus", model=CLAUDE_MODEL, ask=ask_claude),
    Reviewer(name="astra", model=CODEX_MODEL, ask=ask_codex),
)


def review_with(
    reviewer: Reviewer, *, prompt: str, directory: Path, files_stem: Path
) -> Review:
    """The reviewer's findings; no usable answer is an error, never a clean review."""
    log_path = files_stem.with_suffix(".log")
    for _ in range(ATTEMPTS):
        result, answer = reviewer.ask(
            prompt=prompt,
            directory=directory,
            answer_path=files_stem.with_suffix(".answer"),
        )
        log_path.write_text(result.everything_printed, encoding="utf-8")
        if not result.succeeded:
            continue
        try:
            return Review.model_validate_json(answer)
        except ValidationError:
            continue
    raise ActionNeededError(
        f"{reviewer.name} gave no usable review in {ATTEMPTS} attempts, see {log_path}."
        " A missing review is not a passed one: find out why and run this again."
    )
