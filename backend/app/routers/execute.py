from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from ..config import settings
from ..executor import sandbox
from ..schemas import ExecuteRequest, ExecuteResponse

router = APIRouter(tags=["execute"])


@router.post("/api/execute", response_model=ExecuteResponse)
async def execute(req: ExecuteRequest):
    """Run COBOL or Python source against test cases inside the Docker sandbox.

    mode="isolated" (default): one fresh container per test case.
    mode="batch": compile once, run all cases in one container. Faster, but
    NOT equivalent to per-case isolation (cases share the container's /tmp).
    """
    worst = sandbox.estimate_seconds(req.mode, len(req.test_cases), req.timeout_seconds)
    if worst > settings.max_request_seconds:
        raise HTTPException(422, f"request could take up to {worst:.0f}s, above the "
                                 f"{settings.max_request_seconds:.0f}s limit; lower timeout_seconds "
                                 f"or split the test cases")
    if req.mode == "batch":
        b = await run_in_threadpool(sandbox.run_batch, req.language, req.source, req.test_cases,
                                    case_timeout=req.timeout_seconds)
        return ExecuteResponse(language=req.language, results=b.results, mode="batch", compile=b.compile)
    results = await run_in_threadpool(
        sandbox.run_cases, req.language, req.source, req.test_cases, req.timeout_seconds)
    return ExecuteResponse(language=req.language, results=results)
