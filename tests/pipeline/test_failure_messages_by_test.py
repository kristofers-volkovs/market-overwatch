from pathlib import Path

from pipeline.checks import PYTEST, failure_messages_by_test
from pipeline.commands import CommandResult, run_command

PYTEST_OUTPUT = """
------------------------------ Captured log call -------------------------------
ERROR    src.configs.exceptions:exceptions.py:60 RuntimeError: job broke
FAILED to connect - as logged by a test
=========================== short test summary info ============================
FAILED tests/app/test_scan.py::TestScan::test_stores - no short test summary info ==
FAILED tests/app/test_scan.py::test_named[a b] - ValueError: no - dash
FAILED tests/app/test_scan.py::test_without_a_message
3 failed in 0.12s
"""


def messages_in(output: str, *, exit_code: int = 1) -> dict[str, str]:
    return failure_messages_by_test(
        CommandResult(exit_code=exit_code, output=output, errors="")
    )


class TestFailureMessagesByTest:
    def test_names_each_with_its_message_and_reads_no_captured_log(self) -> None:
        assert messages_in(PYTEST_OUTPUT) == {
            "tests/app/test_scan.py::TestScan::test_stores": "no short test summary info ==",
            "tests/app/test_scan.py::test_named[a b]": "ValueError: no - dash",
            "tests/app/test_scan.py::test_without_a_message": "",
        }

    def test_an_error_around_a_test_is_no_failure_of_it(self) -> None:
        output = f"{PYTEST_OUTPUT}ERROR tests/db/test_models.py::test_engine - refused"
        assert messages_in(output) == {}

    def test_a_run_that_did_not_finish_has_none(self) -> None:
        assert messages_in(PYTEST_OUTPUT, exit_code=2) == {}
        assert messages_in("ERROR: not found: tests/test_new.py", exit_code=4) == {}

    def test_pytest_gives_the_whole_message_of_a_long_name(
        self, tmp_path: Path
    ) -> None:
        name = f"test_{'long_' * 30}name"
        reason = f"{'words ' * 30}end"
        test_file = tmp_path / "test_file.py"
        test_file.write_text(f"def {name}():\n    raise RuntimeError('{reason}')\n")

        result = run_command([*PYTEST, str(test_file)], directory=Path.cwd())

        [(test, message)] = failure_messages_by_test(result).items()
        assert test.endswith(name)
        assert message == f"RuntimeError: {reason}"
