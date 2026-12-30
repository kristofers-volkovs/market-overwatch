"""The two models that review, each a fresh session that can only read."""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from pipeline.commands import CommandResult, run_command
from pipeline.findings import Review

CLAUDE_MODEL = "claude-opus-5-6"
CODEX_MODEL = "gpt-6.3-astra"
EFFORT = "high"
REVIEW_TIMEOUT_SECONDS = 45 * 60
ATTEMPTS = 2


class AskReviewer(Protocol):
    """Runs one session, which leaves its answer in `answer_path`."""

    def __call__(
        self,
        *,
        prompt: str,
        answer_model: type[Review],
        directory: Path,
        answer_path: Path,
    ) -> CommandResult: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class Reviewer:
    name: str
    model: str
    ask: AskReviewer


def ask_claude(
    *, prompt: str, answer_model: type[Review], directory: Path, answer_path: Path
) -> CommandResult:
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
            f"--json-schema={json.dumps(answer_model.model_json_schema())}",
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
        return result
    answer_path.write_text(answer, encoding="utf-8")
    return result


def ask_codex(
    *, prompt: str, answer_model: type[Review], directory: Path, answer_path: Path
) -> CommandResult:
    schema_path = answer_path.with_suffix(".schema")
    schema_path.write_text(
        json.dumps(answer_model.model_json_schema()), encoding="utf-8"
    )
    return run_command(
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


REVIEWERS = (
    Reviewer(name="opus", model=CLAUDE_MODEL, ask=ask_claude),
    Reviewer(name="astra", model=CODEX_MODEL, ask=ask_codex),
)


def review_with[Answer: Review](
    reviewer: Reviewer,
    *,
    prompt: str,
    answer_model: type[Answer],
    directory: Path,
    files_stem: Path,
) -> Answer | None:
    """The reviewer's answer; None, never a clean review, when it is not available."""
    log_path = files_stem.with_suffix(".log")
    answer_path = files_stem.with_suffix(".answer")
    for _ in range(ATTEMPTS):
        answer_path.unlink(missing_ok=True)
        result = reviewer.ask(
            prompt=prompt,
            answer_model=answer_model,
            directory=directory,
            answer_path=answer_path,
        )
        log_path.write_text(result.everything_printed, encoding="utf-8")
        if not result.succeeded or not answer_path.exists():
            continue
        try:
            return answer_model.model_validate_json(
                answer_path.read_text(encoding="utf-8")
            )
        except ValidationError:
            continue
    return None
