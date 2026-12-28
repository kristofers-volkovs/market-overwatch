import pytest

from pipeline.video import video_name


@pytest.mark.parametrize(
    ("branch", "scenario", "expected"),
    [
        (
            "review-pipeline",
            "scenarios/test_overwatch.py::test_overwatch_target",
            "review-pipeline-overwatch-target",
        ),
        ("fix/csv", "scenarios/test_scrape.py::test_csv[a b]", "fix-csv-csv-a-b"),
    ],
)
def test_names_the_branch_and_the_scenario(
    branch: str, scenario: str, expected: str
) -> None:
    assert video_name(branch=branch, scenario=scenario) == expected
