"""Execution budget and Gemini gateway configured by VERISHIFT_* variables. Fake client; no Gemini, no Docker."""
import pytest

from app import pipeline_runtime
from app.config import settings
from app.pipeline.contracts import Budget
from app.pipeline.intelligence import GoogleGeminiGateway
from tests.test_pipeline_runtime import CASES, COBOL, FakeGeminiClient, create, fake_docker, wait  # noqa: F401
from app.executor import sandbox
from app.main import app
from fastapi.testclient import TestClient

BUDGET = {"VERISHIFT_MAX_API_CALLS": ("max_api_calls", "10", 10), "VERISHIFT_MAX_TOKENS": ("max_tokens", "80000", 80000),
          "VERISHIFT_MAX_EXECUTIONS": ("max_executions", "600", 600), "VERISHIFT_MAX_MUTANTS": ("max_mutants", "20", 20),
          "VERISHIFT_MAX_PROPOSALS": ("max_proposals", "15", 15), "VERISHIFT_MAX_REPAIRS": ("max_repairs", "0", 0),
          "VERISHIFT_WALL_SECONDS": ("wall_seconds", "900", 900.0), "VERISHIFT_CASE_TIMEOUT": ("case_timeout", "20", 20.0)}
GATEWAY = {"VERISHIFT_ATTEMPTS": ("attempts", "3", 3), "VERISHIFT_REQUEST_SECONDS": ("request_seconds", "60", 60.0),
           "VERISHIFT_CACHE_SIZE": ("cache_size", "0", 0)}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for name in [*BUDGET, *GATEWAY]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "db_path", tmp_path / "test.db")


@pytest.fixture
def built(monkeypatch):
    """Records how the gateway was constructed; never makes a real client."""
    seen = []

    def gateway(**kw):
        seen.append(kw)
        return GoogleGeminiGateway(model="fake-model", client=FakeGeminiClient(), **kw)
    monkeypatch.setattr(pipeline_runtime, "GoogleGeminiGateway", gateway)
    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", fake_docker)
    return seen


def start():
    from app.db import init_db
    init_db()
    runtime = pipeline_runtime.start_pipeline()
    runtime.stop()
    return runtime


def test_unset_keeps_the_pipeline_defaults(built):
    budget, default = start().worker._service.budget_factory(), Budget()
    # Not budget == default: Budget equality includes its start time, which differs between instances.
    assert {f: getattr(budget, f) for f, _, _ in BUDGET.values()} == {
        f: getattr(default, f) for f, _, _ in BUDGET.values()}
    assert built == [{}]


def test_every_variable_is_applied_and_each_job_gets_a_fresh_budget(built, monkeypatch):
    for name, (_, text, _v) in {**BUDGET, **GATEWAY}.items():
        monkeypatch.setenv(name, text)
    factory = start().worker._service.budget_factory
    first, second = factory(), factory()
    assert {f: getattr(first, f) for f, _, _ in BUDGET.values()} == {f: v for f, _, v in BUDGET.values()}
    assert built == [{f: v for f, _, v in GATEWAY.values()}]
    first.reserve(tokens=80000)
    assert first is not second and second.used == {}


@pytest.mark.parametrize("name,value", [
    ("VERISHIFT_MAX_TOKENS", "lots"), ("VERISHIFT_MAX_TOKENS", ""), ("VERISHIFT_MAX_TOKENS", "-1"),
    ("VERISHIFT_MAX_API_CALLS", "2.5"), ("VERISHIFT_WALL_SECONDS", "0"), ("VERISHIFT_WALL_SECONDS", "inf"),
    ("VERISHIFT_CASE_TIMEOUT", "61"), ("VERISHIFT_ATTEMPTS", "4"), ("VERISHIFT_ATTEMPTS", "0"),
    ("VERISHIFT_REQUEST_SECONDS", "90"), ("VERISHIFT_REQUEST_SECONDS", "nan"), ("VERISHIFT_CACHE_SIZE", "129")])
def test_invalid_value_stops_startup_and_names_the_variable(built, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(pipeline_runtime.ConfigurationError, match=name):
        with TestClient(app):
            pass
    assert built == []


def test_invalid_value_is_reported_even_without_gemini_configuration(monkeypatch):
    monkeypatch.setenv("VERISHIFT_MAX_TOKENS", "x")
    with pytest.raises(pipeline_runtime.ConfigurationError, match="VERISHIFT_MAX_TOKENS"):
        pipeline_runtime.start_pipeline()


def test_configured_budget_limits_a_real_job(built, monkeypatch):
    monkeypatch.setenv("VERISHIFT_MAX_TOKENS", "15999")  # below the fixed translation reservation
    with TestClient(app) as api:
        run = wait(api, create(api)["id"])
    assert run["status"] == "failed" and "BudgetExceeded" in run["progress"]["message"]
