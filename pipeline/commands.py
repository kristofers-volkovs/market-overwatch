"""Running other programs and keeping what they printed."""

import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

TIMED_OUT_EXIT_CODE = 124
PROGRAM_MISSING_EXIT_CODE = 127
LAST_LINES_SHOWN = 40


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandResult:
    exit_code: int
    output: str
    errors: str

    @property
    def succeeded(self) -> bool:
        return self.exit_code == 0

    @property
    def everything_printed(self) -> str:
        return self.output + self.errors


def run_command(
    arguments: Sequence[str],
    *,
    directory: Path,
    environment: Mapping[str, str] | None = None,
    standard_input: str = "",
    timeout_seconds: float | None = None,
) -> CommandResult:
    try:
        completed = subprocess.run(
            arguments,
            cwd=directory,
            env=environment,
            input=standard_input,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except FileNotFoundError:
        return CommandResult(
            exit_code=PROGRAM_MISSING_EXIT_CODE,
            output="",
            errors=f"{arguments[0]} is not installed, or not on PATH",
        )
    except subprocess.TimeoutExpired:
        return CommandResult(
            exit_code=TIMED_OUT_EXIT_CODE,
            output="",
            errors=f"no end within {timeout_seconds} seconds",
        )
    return CommandResult(
        exit_code=completed.returncode,
        output=completed.stdout,
        errors=completed.stderr,
    )


def last_lines(text: str) -> str:
    return "\n".join(text.rstrip().splitlines()[-LAST_LINES_SHOWN:])
