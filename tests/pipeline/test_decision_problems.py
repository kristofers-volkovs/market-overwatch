import pytest

from pipeline.findings import Decision, Origin, Verdict, decision_problems
from tests.pipeline.builders import make_finding, number_finding

INTRODUCED = number_finding(make_finding(), finding_id="1-01")
PRE_EXISTING = number_finding(
    make_finding(origin=Origin.PRE_EXISTING), finding_id="1-02"
)
FINDINGS = [INTRODUCED, PRE_EXISTING]
DECIDED = {
    "1-01": Decision(verdict=Verdict.FIXED),
    "1-02": Decision(verdict=Verdict.PRE_EXISTING),
}


class TestDecisionProblems:
    def test_none_when_everything_is_decided(self) -> None:
        assert (
            decision_problems(
                findings=FINDINGS, decisions=DECIDED, earlier_original_ids=[]
            )
            == []
        )

    @pytest.mark.parametrize(
        ("finding_id", "decision", "problem"),
        [
            ("1-01", Decision(), "no verdict"),
            ("1-01", Decision(verdict=Verdict.REJECTED), "without a reason"),
            (
                "1-01",
                Decision(verdict=Verdict.REJECTED, reason=" "),
                "without a reason",
            ),
            ("1-01", Decision(verdict=Verdict.DUPLICATE), "not a duplicate itself"),
            (
                "1-01",
                Decision(verdict=Verdict.DUPLICATE, reason="1-01"),
                "not a duplicate itself",
            ),
            ("1-01", Decision(verdict=Verdict.PRE_EXISTING), "how is it pre-existing"),
            ("1-02", Decision(verdict=Verdict.FIXED), "not to be fixed here"),
            ("1-03", Decision(verdict=Verdict.FIXED), "no such finding"),
        ],
    )
    def test_names_what_is_missing(
        self, finding_id: str, decision: Decision, problem: str
    ) -> None:
        [found] = decision_problems(
            findings=FINDINGS,
            decisions={**DECIDED, finding_id: decision},
            earlier_original_ids=[],
        )
        assert found.startswith(finding_id)
        assert problem in found

    def test_a_missing_entry_has_no_verdict(self) -> None:
        assert decision_problems(
            findings=[INTRODUCED], decisions={}, earlier_original_ids=[]
        ) == ["1-01: no verdict"]

    def test_duplicates_of_each_other_are_both_undecided(self) -> None:
        problems = decision_problems(
            findings=FINDINGS,
            decisions={
                "1-01": Decision(verdict=Verdict.DUPLICATE, reason="1-02"),
                "1-02": Decision(verdict=Verdict.DUPLICATE, reason="1-01"),
            },
            earlier_original_ids=[],
        )
        assert [problem.split(":")[0] for problem in problems] == ["1-01", "1-02"]

    def test_a_duplicate_of_an_earlier_round(self) -> None:
        repeated = Decision(verdict=Verdict.DUPLICATE, reason="1-01")
        assert (
            decision_problems(
                findings=[number_finding(make_finding(), finding_id="2-01")],
                decisions={"2-01": repeated},
                earlier_original_ids=["1-01"],
            )
            == []
        )
