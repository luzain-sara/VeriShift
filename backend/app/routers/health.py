from fastapi import APIRouter
from ..executor.sandbox import docker_available

router = APIRouter(tags=["health"])


@router.get("/api/health")
def health():
    ok, detail = docker_available()
    return {"status": "ok", "docker": {"available": ok, "detail": detail}}
