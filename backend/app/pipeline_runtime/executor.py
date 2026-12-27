"""The pipeline's Executor (app/pipeline/contracts.py), backed by the Docker sandbox."""
from concurrent.futures import ThreadPoolExecutor, as_completed

from ..config import settings
from ..executor import sandbox
from ..pipeline.contracts import ON_RESULT, Budget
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
        def one(case):  # still one fresh, restricted container per case
            return sandbox.run_case(request.language, request.source, case, min(wanted, budget.timeout()),
                                    image=image)

        heard = ON_RESULT.get()
        results = [None] * len(request.test_cases)
        # no more at once than the sandbox has slots for, so none waits long enough to be refused
        pool = ThreadPoolExecutor(max_workers=max(1, settings.max_concurrent_containers))
        try:
            pending = {pool.submit(one, case): i for i, case in enumerate(request.test_cases)}
            for done in as_completed(pending):
                results[pending[done]] = done.result()
                if heard:
                    heard(request.language, results[pending[done]])
        finally:
            pool.shutdown(wait=True, cancel_futures=True)  # an error or cancellation starts nothing new
        budget.remaining_seconds()  # a case cut short by the wall limit is not a program timeout
        return ExecuteResponse(language=request.language, results=results)
