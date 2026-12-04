from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Word = Annotated[str, StringConstraints(min_length=1, max_length=500)]
Mode = Literal["single", "sequential", "parallel"]
Fault = Literal[
    "investigator_timeout", "rate_limit", "invalid_output", "hanging_test",
    "after_checkpoint", "after_artifact", "visible_only", "conflict", "budget",
]


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunInput(Schema):
    repository: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    report: Annotated[str, StringConstraints(min_length=5, max_length=3000)]
    reproduction: list[Word] | None = Field(default=None, min_length=1, max_length=16)
    mode: Mode = "parallel"
    seconds: int = Field(default=240, ge=5, le=900)
    task_seconds: int = Field(default=30, ge=1, le=90)
    tokens: int = Field(default=100_000, ge=1, le=250_000)
    fixture: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,48}$")] | None = None
    faults: list[Fault] = Field(default_factory=list, max_length=9)

    @field_validator("reproduction")
    @classmethod
    def validate_argv(cls, argv: list[str] | None) -> list[str] | None:
        if argv is not None and (argv[0] not in {"python", "pytest"} or any("\0" in value for value in argv)):
            raise ValueError("reproduction must be a python or pytest argv array")
        return argv


class Plan(Schema):
    reproduce: Word
    trace: Word
    coverage: Word
    paths: list[Word] = Field(max_length=8)


class Reproduction(Schema):
    observed: Word
    expected: Word
    diagnosis: Word


class CodeFinding(Schema):
    diagnosis: Word
    path: Word
    line: int = Field(ge=1)
    explanation: Word


class TestFinding(Schema):
    covered: Word
    gap: Word
    regression_case: Word


class Edit(Schema):
    path: Word
    before: Annotated[str, StringConstraints(min_length=1, max_length=6000)]
    after: Annotated[str, StringConstraints(max_length=6000)]


class Proposal(Schema):
    diagnosis: Word
    rationale: Word
    edits: list[Edit] = Field(min_length=1, max_length=5)


class Verdict(Schema):
    approve: bool
    reason: Word


class Check(Schema):
    status: Literal["pass", "fail", "error", "timeout"]
    code: int | None = None
    seconds: float
    output: str = ""
    failed_cases: list[str] = Field(default_factory=list)
    executed_cases: list[str] = Field(default_factory=list)
