"""A declared output file is required: neither side may skip it and still be verified or approved.
Docker is MOCKED; the fake writes (or omits) the files each program would leave in /work."""
import pytest

from app.executor import sandbox
from app.pipeline import orchestration, verification
from app.pipeline.contracts import source_sha256
from app.pipeline.verification import missing_outputs, report_from_results
from app.reports import ComparisonPolicy
from app.schemas import ExecResult, TestCase
from tests.fakedocker import mounts, volume
from tests.test_v2_governance import Repairer
from tests.test_pipeline_runtime import (CASES, api, create, fake_docker, gemini, wait,  # noqa: F401
                                         candidate_source)
from tests.conftest import approval

pytestmark = pytest.mark.usefixtures("docker_mode")
DECLARED = [case | {"output_files": ["OUT.DAT"]} for case in CASES]


def result(**changes):
    return ExecResult(test_case_id="T", status="ok", exit_code=0, stdout="same\n", execution_mode="mock",
                      **changes)


def report(cobol, python, outputs=("OUT.DAT",)):
    return report_from_results("COBOL", "python", [TestCase(id="T", output_files=list(outputs))],
                               cobol_results=[cobol], python_results=[python], policy=ComparisonPolicy())


def writing(monkeypatch, cobol, python):
    """Each side writes its own {name: content} into /work."""
    def runner(cmd, **kw):
        done = fake_docker(cmd, **kw)
        if cmd[1] == "run":
            for name, text in (python if "program.py" in cmd[-1] else cobol).items():
                (volume(cmd) / name).write_bytes(text.encode())
        return done

    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", runner)


def verified(api, monkeypatch, cobol, python):
    writing(monkeypatch, cobol, python)
    return wait(api, create(api, test_cases=DECLARED, python_source=candidate_source(30))["id"])


def test_required_file_missing_on_both_sides_is_not_a_match():
    checked = report(result(), result())
    assert (checked.matched, checked.errored) == (0, 1)


def test_run_with_a_required_file_missing_on_both_sides_cannot_be_approved(api, monkeypatch):
    run = verified(api, monkeypatch, {}, {})
    response = api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))
    assert response.status_code == 409, (run["status"], response.json())


@pytest.mark.parametrize("cobol, python", [({}, {"OUT.DAT": "x\n"}), ({"OUT.DAT": "x\n"}, {})],
                         ids=["cobol-missing", "python-missing"])
def test_run_with_a_required_file_missing_on_one_side_cannot_be_approved(api, monkeypatch, cobol, python):
    run = verified(api, monkeypatch, cobol, python)
    response = api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))
    assert response.status_code == 409, (run["status"], response.json())


# ---------- what counts as the same file ----------

@pytest.mark.parametrize("cobol, python, verdict", [
    ({"OUT.DAT": "x\n"}, {"OUT.DAT": "x\n"}, "match"),
    ({"OUT.DAT": ""}, {"OUT.DAT": ""}, "match"),
    ({"OUT.DAT": "x\n"}, {"OUT.DAT": "y\n"}, "mismatch"),
    ({"OUT.DAT": ""}, {}, "mismatch"),
    ({}, {"OUT.DAT": ""}, "mismatch"),
    ({}, {}, "cobol_error"),
], ids=["identical", "both-empty", "different", "empty-vs-missing", "missing-vs-empty", "both-missing"])
def test_declared_file_verdicts(cobol, python, verdict):
    assert report(result(output_files=cobol), result(output_files=python)).cases[0].verdict == verdict


def test_evidence_names_the_missing_file():
    [diff] = report(result(), result()).cases[0].diffs
    assert (diff.channel, diff.expected, diff.actual) == ("file:OUT.DAT", "<missing>", "<missing>")


def test_one_missing_file_among_several_is_enough():
    both = result(output_files={"A": "1", "C": "3"})
    case = report(both, both, outputs=("A", "B", "C")).cases[0]
    assert case.verdict == "cobol_error" and [d.channel for d in case.diffs] == ["file:B"]


def test_programs_without_declared_outputs_are_unchanged():
    assert report(result(), result(), outputs=()).matched == 1


def test_declared_name_is_compared_the_way_the_sandbox_keys_it():
    written = result(output_files={"OUT.DAT": "x"})
    assert report(written, written, outputs=("./OUT.DAT",)).matched == 1


@pytest.mark.parametrize("changes, verdict", [
    ({"status": "runtime_error", "exit_code": 1}, "python_error"),
    ({"status": "infra_error"}, "infra_error"),
    ({"truncated": True}, "truncated"),
], ids=["crashed", "unreadable", "truncated"])
def test_a_failed_side_keeps_its_own_verdict(changes, verdict):
    failed = ExecResult.model_validate(result().model_dump() | changes)
    case = report(result(output_files={"OUT.DAT": "x"}), failed).cases[0]
    assert case.verdict == verdict
    assert missing_outputs(["OUT.DAT"], case.cobol, case.python) == []


# ---------- pipeline, approval and mutants ----------

def test_identical_required_files_can_be_approved(api, monkeypatch):
    run = verified(api, monkeypatch, {"OUT.DAT": "x\n"}, {"OUT.DAT": "x\n"})
    assert run["status"] == "completed" and run["evidence"]["verification"]["matched"] == len(CASES)
    assert api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"])).status_code == 201


def test_evidence_explains_which_side_did_not_write_the_file(api, monkeypatch):
    run = verified(api, monkeypatch, {}, {})
    assert run["status"] == "failed"
    note = "Test I10: required output file 'OUT.DAT' was not written by COBOL and Python."
    assert note in run["evidence"]["limitations"]
    response = api.post(f"/api/runs/{run['id']}/reviews", json={"reviewer": "r", "decision": "reject"})
    assert response.status_code == 201


def test_match_recorded_before_this_rule_can_no_longer_be_approved(api, monkeypatch):
    with monkeypatch.context() as old:  # publish evidence the way the engine did without the rule
        old.setattr(verification, "missing_outputs", lambda *_: [])
        old.setattr(orchestration, "missing_outputs", lambda *_: [])
        run = verified(api, old, {}, {})
    assert run["status"] == "completed" and run["evidence"]["verification"]["matched"] == len(CASES)
    response = api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))
    assert response.status_code == 409 and "'OUT.DAT' was not written" in response.json()["detail"]


def mutant_run(api, monkeypatch, mutant_output):
    """COBOL and the candidate write the file; every mutated candidate does `mutant_output` instead."""
    def runner(cmd, **kw):
        done = fake_docker(cmd, **kw)
        if cmd[1] == "run":
            source = next(mounts(cmd)["/src"][0].iterdir())
            mutated = source.suffix == ".py" and source.read_text(encoding="utf-8") != candidate_source(30)
            if not mutated:
                (volume(cmd) / "OUT.DAT").write_bytes(b"x\n")
            else:
                mutant_output(volume(cmd) / "OUT.DAT")
        return done

    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", runner)
    run = wait(api, create(api, test_cases=DECLARED, python_source=candidate_source(30))["id"])
    assert run["status"] == "completed", run["progress"]
    return run["evidence"]["mutation"]


def test_mutant_whose_output_cannot_be_read_is_not_counted_as_killed(api, monkeypatch):
    mutation = mutant_run(api, monkeypatch, lambda path: path.mkdir())
    assert mutation["total"] == mutation["killed"] == 0  # infrastructure failures are not scored


def test_mutant_that_does_not_write_the_required_file_is_killed(api, monkeypatch):
    mutation = mutant_run(api, monkeypatch, lambda path: None)
    assert mutation["killed"] == mutation["total"] > 0


def test_blocked_approval_does_not_hide_the_failure_evidence(api, monkeypatch):
    run = verified(api, monkeypatch, {"OUT.DAT": "x\n"}, {})
    Repairer(monkeypatch, candidate_source(31))  # a change, so it is not refused as a no-op
    execution = api.get(f"/api/runs/{run['id']}/evidence").json()["execution"]
    assert execution["status"] != "not_run" and execution["cases_executed"] == len(CASES)
    assert [c["verdict"] for c in execution["failing_cases"]] == ["mismatch"] * len(CASES)
    repair = api.post(f"/api/runs/{run['id']}/repair-proposals",
                      json={"expected_candidate_sha256": source_sha256(run["python_source"])})
    assert repair.status_code == 201, repair.json()
    assert api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"])).status_code == 409
