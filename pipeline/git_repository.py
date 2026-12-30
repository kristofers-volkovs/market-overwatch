"""What the pipeline asks git."""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from pipeline.commands import run_command
from pipeline.errors import ActionNeededError

# A file here, or any Python file, can make a check pass that fails without it.
CODE_DIRECTORIES = ("src/", "tests/", "scenarios/", "pipeline/")


def is_code(path: str) -> bool:
    return path.startswith(CODE_DIRECTORIES) or path.endswith(".py")


class GitRepository:
    def __init__(self, *, directory: Path) -> None:
        self.directory = directory

    def head_commit(self) -> str:
        return self.commit_of("HEAD")

    def commit_of(self, revision: str) -> str:
        return self.__git("rev-parse", "--verify", f"{revision}^{{commit}}")

    def common_commit(self, revision: str) -> str:
        """The commit where this branch left `revision`."""
        return self.__git("merge-base", "HEAD", revision)

    def branch(self) -> str:
        return self.__git("branch", "--show-current")

    def shared_directory(self) -> Path:
        """The git directory all worktrees of this repository share."""
        found = self.__git("rev-parse", "--git-common-dir")
        return (self.directory / found).resolve()

    def uncommitted_files(self) -> list[str]:
        """Changed files, and new ones a check could use."""
        changed = self.__file_names("diff", "--name-only", "HEAD")
        return changed + [path for path in self.untracked_files() if is_code(path)]

    def untracked_files(self) -> list[str]:
        return self.__file_names("ls-files", "--others", "--exclude-standard")

    def difference(
        self, *, since: str, paths: Sequence[str], until: str = "HEAD"
    ) -> str:
        return self.__git("diff", since, until, "--", *paths)

    def difference_outside(
        self, *, since: str, until: str, paths: Sequence[str]
    ) -> str:
        """What changed in all files but those in `paths`."""
        excluded = [f":(exclude){path}" for path in paths]
        return self.difference(since=since, until=until, paths=excluded)

    def required_difference(self, *, since: str, paths: Sequence[str]) -> str:
        """The difference; raises when there is none, as nothing cannot be reviewed."""
        difference = self.difference(since=since, paths=paths)
        if not difference:
            raise ActionNeededError(
                f"nothing to review: no change since {since}"
                f" in {', '.join(paths) or 'any file'}"
            )
        return difference

    def require_unchanged(self, *, commit: str) -> None:
        """What ran since `commit` was checked out counts for nothing else."""
        if self.head_commit() != commit or self.uncommitted_files():
            raise ActionNeededError(
                "the branch changed while the pipeline ran, so its results do not"
                " count. Commit, and leave the files alone while it runs."
            )

    def push(self, *, commit: str, branch: str) -> None:
        self.__git("push", "origin", f"{commit}:refs/heads/{branch}")

    @contextmanager
    def worktree(self, *, commit: str) -> Generator[GitRepository]:
        """A second checkout of the repository, removed at the end."""
        with TemporaryDirectory(prefix="pipeline-") as parent:
            directory = Path(parent) / "checkout"
            self.__git("worktree", "add", "--detach", str(directory), commit)
            try:
                yield GitRepository(directory=directory)
            finally:
                self.__git("worktree", "remove", "--force", str(directory))

    def take_files_from(self, *, commit: str, paths: Sequence[str]) -> None:
        self.__git("checkout", commit, "--", *paths)

    def __file_names(self, command: str, *options: str) -> list[str]:
        # `-z` keeps names with other letters unquoted.
        return self.__git(command, "-z", *options).split("\0")[:-1]

    def __git(self, *arguments: str) -> str:
        result = run_command(["git", *arguments], directory=self.directory)
        if not result.succeeded:
            raise ActionNeededError(
                f"`git {' '.join(arguments)}` failed:\n{result.errors.strip()}"
            )
        return result.output.strip()


@contextmanager
def checkout_with_settings(
    *, repository: GitRepository, commit: str
) -> Generator[GitRepository]:
    """A second checkout that finds the database: it has this one's `.env`."""
    with repository.worktree(commit=commit) as checkout:
        settings_file = repository.directory / ".env"
        if settings_file.exists():
            (checkout.directory / ".env").symlink_to(settings_file)
        yield checkout
