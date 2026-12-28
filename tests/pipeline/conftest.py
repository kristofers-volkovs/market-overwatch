from pathlib import Path

import pytest

from pipeline.commands import run_command
from pipeline.git_repository import GitRepository


class ThrowawayRepository(GitRepository):
    """A git repository with one commit, whose files a test commits at will."""

    def commit_file(self, name: str, *, text: str) -> str:
        (self.directory / name).write_text(text, encoding="utf-8")
        for arguments in (["add", name], ["commit", "--message", f"change {name}"]):
            self.run_git(*arguments)
        return self.head_commit()

    def run_git(self, *arguments: str) -> None:
        result = run_command(["git", *arguments], directory=self.directory)
        assert result.succeeded, result.everything_printed


@pytest.fixture
def repository(tmp_path: Path) -> ThrowawayRepository:
    directory = tmp_path / "repository"
    directory.mkdir()
    created = ThrowawayRepository(directory=directory)
    created.run_git("init", "--initial-branch=main")
    created.run_git("config", "user.name", "Test")
    created.run_git("config", "user.email", "test@example.com")
    created.run_git("config", "commit.gpgsign", "false")
    created.commit_file("code.py", text="value = 1\n")
    created.run_git("switch", "--create", "feature")
    return created
