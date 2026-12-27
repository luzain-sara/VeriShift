"""The pipeline's Executor (app/pipeline/contracts.py), backed by the Docker sandbox."""
from ..config import settings
from ..executor import sandbox
from ..pipeline.contracts import Budget
from ..schemas import ExecuteRequest, ExecuteResponse


class SandboxExecutor:
    """Charges the shared Budget, then runs the request in the sandbox. Results are returned
    exactly as the sandbox reports them, including execution_mode."""

    def __call__(self, request: ExecuteRequest, *, budget: Budget) -> ExecuteResponse:
        # Reserve the whole request before anything runs. Nothing is refunded on failure.
        budget.reserve(executions=len(request.test_cases))
        wanted = request.timeout_seconds or settings.timeout_seconds

        if request.mode == "batch":
            # run_batch cannot stop between cases, so the wall-time limit is checked afterwards.
            b = sandbox.run_batch(
                request.language, request.source, request.test_cases,
                case_timeout=min(wanted, budget.timeout()),
                compile_timeout=min(settings.compile_timeout_seconds, budget.remaining_seconds()))
            budget.remaining_seconds()
            return ExecuteResponse(language=request.language, results=b.results, mode="batch", compile=b.compile)

        # budget.timeout() shrinks as wall time runs out, and raises BudgetExceeded at zero.
        image = sandbox.resolve_image(request.language)  # once, not for every case
        results = [sandbox.run_case(request.language, request.source, case, min(wanted, budget.timeout()),
                                    image=image)
                   for case in request.test_cases]
        budget.remaining_seconds()  # a case cut short by the wall limit is not a program timeout
        return ExecuteResponse(language=request.language, results=results)
