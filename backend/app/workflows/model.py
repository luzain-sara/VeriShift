"""The workflow plan shared by both lanes. The original plan is parsed from JCL; the modernized
plan is submitted by the Engine. Both are validated by plan.validate and run by engine.execute."""
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

NAME = r"^[A-Z#$@][A-Z0-9#$@]{0,7}$"  # job, step, DD and program names
MAX_JOBS, MAX_STEPS = 20, 50  # MAX_STEPS is for the whole workflow
DSN = r"^(&&[A-Z#$@][A-Z0-9#$@]{0,7}|[A-Z#$@][A-Z0-9#$@-]{0,7}(\.[A-Z#$@][A-Z0-9#$@-]{0,7}){0,21})$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkflowCondition(_Strict):
    """JCL COND test: the step is BYPASSED when `code op rc` is true."""
    code: int = Field(..., ge=0, le=4095)
    op: Literal["GT", "GE", "EQ", "LT", "LE", "NE"]
    step: Optional[str] = Field(default=None, pattern=NAME, description="null: every earlier step")


class WorkflowBinding(_Strict):
    dd: str = Field(..., pattern=NAME)
    dsn: Optional[str] = Field(default=None, pattern=DSN, max_length=44)
    mode: Literal["in", "out", "append"]
    disposition: Literal["keep", "pass", "delete"] = "keep"
    inline: Optional[str] = Field(default=None, max_length=100_000, description="DD * data")
    line: Optional[int] = None


class WorkflowPlanStep(_Strict):
    name: str = Field(..., pattern=NAME)
    program: str = Field(..., pattern=NAME)
    dds: list[WorkflowBinding] = Field(default_factory=list, max_length=16)
    cond: list[WorkflowCondition] = Field(default_factory=list, max_length=8)
    even: bool = False
    only: bool = False
    line: Optional[int] = None


class WorkflowPlanJob(_Strict):
    name: str = Field(..., pattern=NAME)
    after: list[str] = Field(default_factory=list, max_length=20)
    max_rc: int = Field(default=0, ge=0, le=16,
                        description="runs only if every job in `after` ran with a highest RC at most this")
    steps: list[WorkflowPlanStep] = Field(..., min_length=1, max_length=20)
    path: Optional[str] = None


class WorkflowPlan(_Strict):
    name: str = Field(..., max_length=80)
    inputs: list[str] = Field(default_factory=list, max_length=50, description="datasets a scenario supplies")
    jobs: list[WorkflowPlanJob] = Field(..., min_length=1, max_length=MAX_JOBS)

    @model_validator(mode="after")
    def _bounded(self):
        if sum(len(job.steps) for job in self.jobs) > MAX_STEPS:
            raise ValueError(f"at most {MAX_STEPS} steps in one workflow")
        return self


# Published under the long names so they cannot collide with other API schemas.
Plan, Step = WorkflowPlan, WorkflowPlanStep
