from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import contract
from .config import settings
from .db import init_db
from .pipeline_runtime import start_pipeline, start_verifier
from .routers import deployments, execute, health, insights, mainframe, projects, runs, workflows
from .security import RequestGuard


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    pipeline = start_pipeline() or start_verifier()
    try:
        yield
    finally:
        if pipeline:
            pipeline.stop()


app = FastAPI(title="VeriShift API", version="0.1.0", lifespan=lifespan)
app.add_middleware(RequestGuard)  # inside CORS, so its refusals carry CORS headers
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                   allow_methods=["*"], allow_headers=["*"],
                   expose_headers=["X-Total-Count", "Retry-After", "X-AI-Usage-Status"])
app.include_router(health.router)
app.include_router(execute.router)
app.include_router(runs.router)
app.include_router(projects.router)
app.include_router(insights.router)
app.include_router(mainframe.router)
app.include_router(deployments.router)
app.include_router(workflows.router)
contract.install(app)  # documentation only: response shapes, error codes, authentication
