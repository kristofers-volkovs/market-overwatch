"""A reviewer whose answers a test decides."""

from pathlib import Path

from pipeline.commands import CommandResult
from pipeline.findings import Finding, MergeAssessment, Review, Risk

SUCCESS = CommandResult(exit_code=0, output="", errors="")
USAGE_LIMIT_REACHED = CommandResult(exit_code=1, output="", errors="usage limit")
EVERY_PROMPT = ""


class ScriptedReviewer:
    """Answers every prompt with `findings`, or with `answer` when that is set.

    Fails instead when the prompt has `fails_on` in it.
    """

    def __init__(self) -> None:
        self.findings: list[Finding] = []
        self.risks: list[Risk] = []
        self.answer: str | None = None
        self.fails_on: str | None = None
        self.changes_file: Path | None = None
        self.prompts: list[str] = []

    def ask(
        self,
        *,
        prompt: str,
        answer_model: type[Review],
        directory: Path,
        answer_path: Path,
    ) -> CommandResult:
        del directory
        self.prompts.append(prompt)
        if self.fails_on is not None and self.fails_on in prompt:
            return USAGE_LIMIT_REACHED
        answer_path.write_text(
            self.__review(answer_model) if self.answer is None else self.answer,
            encoding="utf-8",
        )
        if self.changes_file is not None:
            self.changes_file.write_text("changed", encoding="utf-8")
        return SUCCESS

    def __review(self, answer_model: type[Review]) -> str:
        if answer_model is MergeAssessment:
            return MergeAssessment(
                findings=self.findings, summary="as found", risks=self.risks
            ).model_dump_json()
        return Review(findings=self.findings).model_dump_json()
