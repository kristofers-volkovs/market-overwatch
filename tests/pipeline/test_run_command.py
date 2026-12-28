from pathlib import Path

from pipeline.commands import run_command


def test_a_missing_program_is_a_failed_command(tmp_path: Path) -> None:
    result = run_command(["no-such-program"], directory=tmp_path)
    assert not result.succeeded
    assert "no-such-program is not installed" in result.errors


def test_a_command_that_does_not_end_is_a_failed_one(tmp_path: Path) -> None:
    result = run_command(["sleep", "5"], directory=tmp_path, timeout_seconds=0.05)
    assert not result.succeeded
    assert "no end within" in result.errors
