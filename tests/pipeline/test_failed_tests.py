from pipeline.checks import failed_tests

PYTEST_OUTPUT = """
FAILURES
=========================== short test summary info ============================
FAILED tests/app/test_scan.py::TestScan::test_stores - assert 1 == 2
FAILED tests/app/test_scan.py::test_named[a b] - ValueError: no - dash
ERROR tests/db/test_models.py::test_engine
2 failed, 1 error in 0.12s
"""


class TestFailedTests:
    def test_names_failures_and_errors(self) -> None:
        assert failed_tests(PYTEST_OUTPUT) == [
            "tests/app/test_scan.py::TestScan::test_stores",
            "tests/app/test_scan.py::test_named[a b]",
            "tests/db/test_models.py::test_engine",
        ]

    def test_a_test_that_is_not_there_did_not_fail(self) -> None:
        assert failed_tests("ERROR: not found: tests/app/test_scan.py::test_new") == []
