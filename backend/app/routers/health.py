import os

from fastapi import APIRouter

from .. import pipeline_hooks
from ..executor.sandbox import docker_available

router = APIRouter(tags=["health"])


@router.get("/api/health")
def health():
    ok, detail = docker_available()
    return {"status": "ok", "docker": {"available": ok, "detail": detail},
            "translation": {"available": pipeline_hooks.can_translate(),
                            "model": os.environ.get("GEMINI_MODEL") or None}}
