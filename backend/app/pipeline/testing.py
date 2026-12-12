"""Deterministic development doubles. Every execution result is stamped mock."""
from collections import deque
from copy import deepcopy

from app.reports import validate_versioned
from app.schemas import ExecuteRequest, ExecuteResponse, Run, RunResultsUpdate
from .contracts import Budget, ResponseT


class ScriptedExecutor:
    def __init__(self, steps: list[tuple[ExecuteRequest, ExecuteResponse]]):
        self.steps = deque(deepcopy(steps))
        self.requests: list[ExecuteRequest] = []

    def __call__(self, request: ExecuteRequest, *, budget: Budget) -> ExecuteResponse:
        budget.reserve(executions=len(request.test_cases))
        if not self.steps:
            raise AssertionError("no scripted execution remains")
        expected, response = self.steps.popleft()
        if request != expected:
            raise AssertionError("execution request differs from script")
        ids = [case.id for case in request.test_cases]
        if len(set(ids)) != len(ids) or ids != [result.test_case_id for result in response.results]:
            raise ValueError("scripted execution IDs must match unique requested IDs in order")
        if response.language != request.language or response.mode != request.mode:
            raise ValueError("scripted execution language or mode differs")
        result = response.model_copy(deep=True)
        for item in result.results:
            item.execution_mode = "mock"
        self.requests.append(request.model_copy(deep=True))
        budget.remaining_seconds()
        return result


class ScriptedGemini:
    def __init__(self, payloads: list[dict]):
        self.payloads = deque(deepcopy(payloads))
        self.prompts: list[str] = []

    def generate(self, prompt: str, schema: type[ResponseT], *, budget: Budget,
                 max_tokens: int) -> ResponseT:
        if type(max_tokens) is not int or max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        # Reserve the entire request+response allowance; unused capacity is not refunded.
        budget.reserve(api_calls=1, tokens=max_tokens)
        if not self.payloads:
            raise AssertionError("no scripted Gemini response remains")
        self.prompts.append(prompt)
        result = schema.model_validate(self.payloads.popleft())
        budget.remaining_seconds()
        return result


class MemoryRunStore:
    """Contract-test storage only; HTTP lifecycle/concurrency guards belong to backend."""
    def __init__(self, runs: list[Run]):
        if len({run.id for run in runs}) != len(runs):
            raise ValueError("duplicate run IDs")
        self.runs = {run.id: run.model_copy(deep=True) for run in runs}

    def get(self, run_id: int) -> Run:
        return self.runs[run_id].model_copy(deep=True)

    def update(self, run_id: int, update: RunResultsUpdate) -> Run:
        fields = update.model_dump(mode="json", exclude_unset=True)
        for kind in ("verification", "mutation", "evidence"):
            if kind in fields:
                fields[kind] = validate_versioned(kind, fields[kind])
        self.runs[run_id] = Run.model_validate(self.get(run_id).model_dump() | fields)
        return self.get(run_id)
