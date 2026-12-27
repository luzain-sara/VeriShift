"""Deployment, remote execution and job routes. The rules are in app/deployments.py."""
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Path, Query
from pydantic import BaseModel, Field

from .. import deployments
from ..errors import api_error
from ..projects import zosmf

router = APIRouter(prefix="/api", tags=["deployments"])
RecordId = Annotated[int, Path(ge=1, le=2**63 - 1)]
Person = Annotated[str, Field(min_length=1, max_length=100, pattern=r"\S")]
Sha = Annotated[str, Field(min_length=64, max_length=64)]


class DeploymentRequest(BaseModel):
    expected_candidate_sha256: Sha
    requested_by: Person


class DeploymentApproval(BaseModel):
    approver: Person
    expected_candidate_sha256: Sha
    confirm: Literal[True]


class ExecutionRequest(BaseModel):
    test_case_id: str = Field(..., min_length=1, max_length=200)
    requested_by: Person
    confirm: Literal[True]


class JobRequest(BaseModel):
    member: str = Field(..., max_length=60, description="HLQ.JCL(NAME), on the adapter's allowlist")
    requested_by: Person
    confirm: Literal[True]


def _call(function, *args):
    try:
        return function(*args)
    except zosmf.MainframeError as e:
        raise api_error(e.status, e.code, e.message)


@router.get("/mainframe/capabilities")
def capabilities():
    """What the configured mainframe path can do. Connects to nothing but the local adapter."""
    return deployments.capabilities()


@router.get("/mainframe/uss")
def browse_uss(path: Optional[str] = Query(None, max_length=255, description="default: the USS root")):
    return _call(deployments.uss_listing, path)


@router.get("/mainframe/uss/file")
def read_uss_file(path: str = Query(..., min_length=1, max_length=255)):
    return _call(deployments.uss_content, path)


@router.post("/runs/{run_id}/deployments", status_code=201)
def plan_deployment(run_id: RecordId, body: DeploymentRequest):
    """Plan only: nothing reaches the mainframe until the deployment is approved."""
    return _call(deployments.plan, run_id, body.expected_candidate_sha256, body.requested_by)


@router.get("/runs/{run_id}/deployments")
def run_deployments(run_id: RecordId):
    return deployments.list_for_run(run_id)


@router.get("/deployments/{deployment_id}")
def get_deployment(deployment_id: RecordId):
    return deployments.get(deployment_id)


@router.post("/deployments/{deployment_id}/approve")
def approve_deployment(deployment_id: RecordId, body: DeploymentApproval):
    return _call(deployments.approve, deployment_id, body.approver, body.expected_candidate_sha256)


@router.post("/deployments/{deployment_id}/verify")
def verify_deployment(deployment_id: RecordId):
    return _call(deployments.verify, deployment_id)


@router.post("/deployments/{deployment_id}/executions", status_code=201)
def execute_deployment(deployment_id: RecordId, body: ExecutionRequest):
    return _call(deployments.execute, deployment_id, body.test_case_id, body.requested_by)


@router.post("/mainframe/jobs", status_code=201)
def submit_job(body: JobRequest):
    return _call(deployments.submit_member, body.member, body.requested_by)


@router.get("/mainframe/jobs")
def list_jobs():
    return deployments.list_jobs()


@router.get("/mainframe/jobs/{job_id}")
def get_job(job_id: RecordId):
    return deployments.get_job(job_id)


@router.post("/mainframe/jobs/{job_id}/refresh")
def refresh_job(job_id: RecordId):
    return _call(deployments.refresh, job_id)
