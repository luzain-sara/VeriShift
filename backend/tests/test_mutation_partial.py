"""A partial analysis is said to be partial, and one real sandbox run of the classification."""
import pytest

from app.executor import sandbox
from app.pipeline import orchestration
from app.pipeline.contracts import Budget, source_sha256
from app.pipeline.mutation import MutationPlan, _score_plans
from app.pipeline.verification import verify
from app.pipeline_runtime.executor import SandboxExecutor
from app.reports import ComparisonPolicy
from app.schemas import TestCase
from tests.test_pipeline_runtime import RULE, api, create, gemini, wait  # noqa: F401 - fixtures
from tests.pipeline.test_core_integration import candidate_source


def test_a_partial_analysis_is_announced_first(api, monkeypatch):
    real = orchestration.mutate

    def cut_short(*args, **kwargs):
        return real(*args, **kwargs).model_copy(update={"untested": ("M999",)})

    monkeypatch.setattr(orchestration, "mutate", cut_short)
    monkeypatch.setattr(orchestration, "retest_mutations",
                        lambda candidate, artifacts, *a, **k: artifacts)
    run = wait(api, create(api, python_source=candidate_source(30), business_rules=[RULE])["id"])
    evidence = run["evidence"]
    assert evidence["limitations"][0].startswith("PARTIAL mutation analysis: ")
    assert "untested=1" in evidence["limitations"][0]
    message = run["progress"]["message"]
    assert message.startswith("Human review required") and message.endswith("Mutation analysis is partial.")


def test_the_pipeline_rescores_on_the_added_cases_only(api, monkeypatch):
    real, seen = orchestration.retest_mutations, {}

    def spy(candidate, artifacts, suite, *, execute, previous_cases, **kwargs):
        def recording(request, *, budget):
            seen.setdefault("requested", []).append([case.id for case in request.test_cases])
            return execute(request, budget=budget)

        seen["added"] = [case.id for case in suite[len(previous_cases):]]
        return real(candidate, artifacts, suite, execute=recording, previous_cases=previous_cases, **kwargs)

    monkeypatch.setattr(orchestration, "retest_mutations", spy)
    run = wait(api, create(api, python_source=candidate_source(30), business_rules=[RULE | {"boundaries": ["days = 30"],
                                                                        "candidate_sha256": source_sha256(candidate_source(30))}])["id"])
    assert seen, run["evidence"]["limitations"]
    assert seen["added"] and seen["requested"]
    assert all(ran == seen["added"] for ran in seen["requested"])


ok, why = sandbox.docker_available()
COBOL = """       IDENTIFICATION DIVISION.
       PROGRAM-ID. DBL.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 N PIC 9.
       01 R PIC 9.
       PROCEDURE DIVISION.
           ACCEPT N.
           COMPUTE R = N * 2.
           DISPLAY R.
           STOP RUN.
"""
CANDIDATE = "print(int(input()) * 2)\n"
# Handwritten: differs on input 1, raises on input 2.
MUTANT = "n = int(input())\nprint(1 // 0 if n == 2 else n * 3)\n"


@pytest.mark.skipif(not ok, reason=f"Docker unavailable: {why}")
def test_real_difference_survives_another_case_crashing():
    suite = [TestCase(id="one", stdin="1\n"), TestCase(id="two", stdin="2\n")]
    policy, budget, execute = ComparisonPolicy(allowed_normalizations=["crlf_to_lf"]), Budget(), SandboxExecutor()
    before = verify(COBOL, CANDIDATE, suite, execute=execute, policy=policy, budget=budget)
    assert before.matched == 2, before.model_dump_json()
    plan = MutationPlan("M0", "handwritten", (), 1, 0, "handwritten", MUTANT)
    result = _score_plans(CANDIDATE, [plan], suite, baseline=before, execute=execute, policy=policy,
                          budget=budget, unresolved=[])
    [mutant] = result.report.mutants
    assert (mutant.status, mutant.killed_by) == ("killed", ["one"])
