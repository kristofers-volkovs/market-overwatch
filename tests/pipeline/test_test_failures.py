from pipeline.checks import test_failures as failures_of
from pipeline.commands import CommandResult

PYTEST_OUTPUT = """
------------------------------ Captured log call -------------------------------
ERROR    src.configs.exceptions:exceptions.py:60 RuntimeError: job broke
FAILED to connect - as logged by a test
=========================== short test summary info ============================
FAILED tests/app/test_scan.py::TestScan::test_stores - assert 1 == 2
FAILED tests/app/test_scan.py::test_named[a b] - ValueError: no - dash
FAILED tests/app/test_scan.py::test_without_a_message
3 failed in 0.12s
"""


def failures_in(output: str, *, exit_code: int = 1) -> dict[str, str] | None:
    return failures_of(CommandResult(exit_code=exit_code, output=output, errors=""))


class TestTestFailures:
    def test_names_each_with_its_message_and_reads_no_captured_log(self) -> None:
        assert failures_in(PYTEST_OUTPUT) == {
            "tests/app/test_scan.py::TestScan::test_stores": "assert 1 == 2",
            "tests/app/test_scan.py::test_named[a b]": "ValueError: no - dash",
            "tests/app/test_scan.py::test_without_a_message": "",
        }

    def test_an_error_around_a_test_is_no_failure_of_it(self) -> None:
        output = f"{PYTEST_OUTPUT}ERROR tests/db/test_models.py::test_engine - refused"
        assert failures_in(output) is None

    def test_a_run_that_did_not_finish_has_none(self) -> None:
        assert failures_in(PYTEST_OUTPUT, exit_code=2) is None
        assert failures_in("ERROR: not found: tests/test_new.py", exit_code=4) is None
