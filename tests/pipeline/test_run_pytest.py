from pathlib import Path

import pytest

from pipeline.pytest_run import run_pytest

LONG_MESSAGE = "words " * 1000 + "end"
TEST_MODULE = f"""
import pytest

@pytest.fixture
def broken():
    raise RuntimeError("no database")

class TestThing:
    @pytest.mark.parametrize("name", ["a b"])
    def test_named(self, name):
        print("FAILED tests/test_file.py::test_passes - printed by a test")
        raise RuntimeError("first line\\nsecond line")

def test_long():
    raise RuntimeError({LONG_MESSAGE!r})

def test_passes():
    pass

def test_on_a_broken_fixture(broken):
    pass
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_file.py").write_text(TEST_MODULE, encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    return tmp_path


def failures_of(project: Path, *arguments: str) -> dict[str, str]:
    return run_pytest(
        arguments, directory=project, report_path=project / "output" / "report.xml"
    ).messages_by_failed_test


class TestRunPytest:
    def test_names_each_failed_test_with_its_whole_message(self, project: Path) -> None:
        assert failures_of(project, "-k", "not broken") == {
            "tests/test_file.py::TestThing::test_named[a b]": (
                "RuntimeError: first line\nsecond line"
            ),
            "tests/test_file.py::test_long": f"RuntimeError: {LONG_MESSAGE}",
        }

    def test_an_error_around_a_test_leaves_no_known_failure(
        self, project: Path
    ) -> None:
        assert failures_of(project) == {}

    def test_a_run_that_collects_nothing_has_no_known_failure(
        self, project: Path
    ) -> None:
        assert failures_of(project, "tests/no_such_file.py") == {}
