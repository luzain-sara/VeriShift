"""The published OpenAPI contract against real responses, error codes in the source and the fixtures.
MOCKED Docker, fake Gemini, GitHub and z/OSMF: shapes only, never execution evidence."""
import json
from pathlib import Path
import re
import time
from typing import Union

from pydantic import TypeAdapter
import pytest

from app import contract
from app.config import settings
from app.main import app
from tests.test_pipeline_runtime import CASES, RULE, api, create, gemini, wait  # noqa: F401
from tests.test_v2_git_import import PROGRAM, URL, github  # noqa: F401  (fixture)
from tests.test_v2_governance import BAD, GOOD, PENALTY, Repairer
from tests.test_v2_zosmf import server  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[2]
SPEC = app.openapi()


def keys_match(data, dumped, where: str):
    """Every key in the response is named by the model, and the other way round."""
    if isinstance(data, dict):
        assert isinstance(dumped, dict) and set(data) == set(dumped), (
            where, "undocumented", sorted(set(data) - set(dumped or {})), "extra", sorted(set(dumped or {}) - set(data)))
        for key in data:
            keys_match(data[key], dumped[key], f"{where}.{key}")
    elif isinstance(data, list):
        for n, (a, b) in enumerate(zip(data, dumped, strict=True)):
            keys_match(a, b, f"{where}[{n}]")


def conforms(spec_of, data, where: str):
    kind = list[spec_of[0]] if isinstance(spec_of, list) else Union[spec_of] if isinstance(spec_of, tuple) else spec_of
    adapter = TypeAdapter(kind)
    value = adapter.validate_json(json.dumps(data), strict=True)  # no silent type coercion
    keys_match(data, adapter.dump_python(value, mode="json", by_alias=True, exclude_unset=True), where)


class Recorder:
    def __init__(self, client):
        self.client, self.succeeded, self.codes = client, set(), set()

    def __call__(self, method: str, template: str, body=None, *, query: str = "", expect: int = 200, **path):
        r = self.client.request(method, template.format(**path) + query, json=body)
        assert r.status_code == expect, (method, template, r.status_code, r.text[:500])
        key = (method, template)
        documented = SPEC["paths"][template][method]["responses"]
        assert str(expect) in documented, (key, expect, "status not documented")
        if expect < 300:
            self.succeeded.add(key)
            if key in contract.RESPONSES:
                spec_of = contract.ALSO_ACCEPTED[key][1] if expect == 202 and key in contract.ALSO_ACCEPTED else contract.RESPONSES[key]
                conforms(spec_of, r.json(), f"{method} {template}")
        else:
            detail = r.json()["detail"]
            if isinstance(detail, dict):
                assert detail["code"] in contract.error_codes(method, template).get(expect, []), (key, expect, detail)
                self.codes.add(detail["code"])
            elif isinstance(detail, str):
                assert expect in contract.STRING_ERRORS.get(key, {}), (key, expect, detail)
        return r.json()


def workflow_calls(call, monkeypatch):
    from app.executor import sandbox
    from tests import workflow_fixture as fx
    monkeypatch.setattr(sandbox, "run_case", fx.local_python)
    P = "/api/projects/{project_id}"
    pid = call("post", "/api/projects", {"name": "workflow"}, expect=201)["id"]
    files = [{"path": p, "content": c} for p, c in fx.project_files().items()]
    call("post", P + "/import", {"files": files}, project_id=pid, expect=201)
    call("get", P + "/workflow", project_id=pid)
    queued = call("post", "/api/workflow-runs", {
        "project_id": pid, "side": "python", "modules": fx.python_modules()}, expect=202)
    for _ in range(600):
        run = call("get", "/api/workflow-runs/{run_id}", run_id=queued["id"])
        if run["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert run["status"] == "completed", run["steps"]
    from tests.test_workflow_modernization import script
    script(monkeypatch)   # a SCRIPTED model answer, not Gemini
    generated = call("post", P + "/workflow-modernizations", {}, project_id=pid, expect=202)
    for _ in range(600):
        run = call("get", "/api/workflow-runs/{run_id}", run_id=generated["id"])
        if run["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert run["status"] == "completed", run["problems"]
    call("get", P + "/workflow-runs", project_id=pid)
    call("get", "/api/workflow-runs/{run_id}", run_id=999, expect=404)
    lifecycle_calls(call, monkeypatch, pid)


def lifecycle_calls(call, monkeypatch, pid):
    """Comparison, repair and judgement, with the stand-ins of test_workflow_lifecycle."""
    from tests import workflow_fixture as fx
    from tests.test_workflow_lifecycle import DEFECT, INPUTS, model, stand_in
    stand_in.__wrapped__(monkeypatch)
    run = "/api/workflow-runs/{run_id}"

    def start(side, **body):
        queued = call("post", "/api/workflow-runs", {
            "project_id": pid, "side": side, "datasets": {"DEMO.IN": INPUTS["large"]}, **body}, expect=202)
        return finish(queued["id"])

    def finish(run_id):
        for _ in range(600):
            found = call("get", run, run_id=run_id)
            if found["status"] not in ("queued", "running"):
                return found
            time.sleep(0.05)
        raise AssertionError("workflow run did not finish")

    python = start("python", modules=fx.python_modules() | {"TOTAL": DEFECT})
    cobol = start("cobol")
    call("get", run + "/parity", query=f"?reference_run_id={cobol['id']}", run_id=python["id"])
    call("get", run + "/parity", query=f"?reference_run_id={python['id']}", run_id=python["id"], expect=422)
    call("get", run + "/judgement", run_id=python["id"], expect=409)
    model(monkeypatch, fx.python_modules()["TOTAL"])
    body = {"reference_run_id": cobol["id"], "expected_candidate_sha256": "0" * 64}
    call("post", run + "/repair", body, run_id=python["id"], expect=409)
    body["expected_candidate_sha256"] = python["candidate_sha256"]
    made = call("post", run + "/repair", body, run_id=python["id"], expect=201)
    finish(made["id"])
    call("get", run + "/judgement", run_id=made["id"])
    state = call("get", run + "/review", run_id=made["id"])
    decision = {"reviewer": "contract", "decision": "reject", "expected_candidate_sha256": made["candidate_sha256"]}
    call("post", run + "/reviews", decision, run_id=made["id"], expect=201)
    call("post", run + "/reviews", decision | {"decision": "approve", "expected_evidence_revision":
         state["evidence_revision"]}, run_id=made["id"], expect=409)
    found = call("get", run, run_id=made["id"])
    edit = {"editor": "contract", "modules": {"TOTAL": found["modules"]["TOTAL"] + "# edited\n"},
            "expected_candidate_sha256": made["candidate_sha256"]}
    finish(call("post", run + "/edit", edit, run_id=made["id"], expect=201)["id"])


def test_every_route_matches_its_published_contract(api, gemini, github, server, monkeypatch):
    call = Recorder(api)
    P, R = "/api/projects/{project_id}", "/api/runs/{run_id}"

    call("get", "/api/health")
    call("post", "/api/execute", {"language": "python", "source": GOOD, "test_cases": CASES})

    pid = call("post", "/api/projects", {"name": "contract"}, expect=201)["id"]
    call("get", "/api/projects")
    call("get", P, project_id=pid)
    call("get", P, project_id=999, expect=404)
    sample = ROOT / "samples" / "v2" / "loan_project"
    files = [{"path": f.relative_to(sample).as_posix(), "content": f.read_text(encoding="utf-8")}
             for f in sorted(sample.rglob("*")) if f.is_file()]
    files += [{"path": "BAD.cbl", "content": PROGRAM.replace("    STOP", "    COPY GONE.\n    CALL W.\n    STOP")}]
    sid = call("post", P + "/import", {"files": files}, project_id=pid, expect=201)["snapshot"]["id"]
    call("post", P + "/import", {"files": []}, project_id=pid, expect=422)
    call("get", P + "/files", project_id=pid)
    call("get", P + "/files/content", query="?path=LOANMAIN.cbl", project_id=pid)
    call("get", P + "/files/content", query="?path=nope", project_id=pid, expect=404)
    call("get", P + "/dependencies", project_id=pid)
    call("get", P + "/dependencies", query="?module_path=BAD.cbl", project_id=pid)
    call("get", P + "/graph", project_id=pid)
    call("get", P + "/rules", query="?module_path=LOANMAIN.cbl", project_id=pid)
    call("post", P + "/checkpoints", {"name": "none", "created_by": "me"}, project_id=pid, expect=409)

    other = call("post", "/api/projects", {"name": "git"}, expect=201)["id"]
    call("post", P + "/import-git", {"repository_url": URL}, project_id=other, expect=201)
    call("get", P + "/files", project_id=other)  # with an origin
    call("post", P + "/import-git", {"repository_url": "https://example.org/x"}, project_id=other, expect=422)

    call("get", "/api/mainframe/status")
    call("post", "/api/mainframe/test")
    call("get", "/api/mainframe/datasets")
    call("get", "/api/mainframe/datasets/{dataset}/members", dataset="IBMUSER.DEMO.CBL")
    call("get", "/api/mainframe/datasets/{dataset}/members", dataset="SYS1.SECRET", expect=403)
    call("post", P + "/import-zosmf", {"sources": [{"dataset": "IBMUSER.DEMO.CBL"}]}, project_id=other, expect=201)
    server.sequential = {"IBMUSER.DEMO.DATA": ("FB", 4, [b"AB  ", b"CD  "])}
    content = "/api/mainframe/datasets/{dataset}/content"
    call("get", content, dataset="IBMUSER.DEMO.DATA")
    call("get", content, dataset="IBMUSER.DEMO.CBL", expect=422)
    call("get", "/api/mainframe/datasets/{dataset}/members/{member}/content",
         dataset="IBMUSER.DEMO.CBL", member="MAIN")
    taken = call("post", P + "/import-zosmf", {"sources": [{"dataset": "IBMUSER.DEMO.DATA", "kind": "data"}]},
                 project_id=other, expect=201)
    call("get", P + "/data-artifacts", project_id=other)
    call("get", P + "/data-artifacts/{artifact_id}", project_id=other, artifact_id=taken["data_artifacts"][0]["id"])
    call("get", P + "/data-artifacts/{artifact_id}", project_id=other, artifact_id=999, expect=404)
    monkeypatch.setattr(settings, "zosmf_url", "")
    call("get", "/api/mainframe/status")
    call("post", "/api/mainframe/test", expect=503)

    refs = {"project_id": pid, "snapshot_id": sid, "module_path": "LOANMAIN.cbl"}
    call("post", "/api/runs", {"name": "x", **refs, "module_path": "BAD.cbl"}, expect=422)
    call("post", "/api/runs", {"name": "x", **refs, "module_path": "nope"}, expect=404)
    rid = call("post", "/api/runs", {"name": "r", "python_source": BAD, "business_rules": [RULE],
                                     "test_cases": CASES, **refs}, expect=201)["id"]
    wait(api, rid)
    call("get", "/api/runs")
    call("get", R, run_id=rid)
    call("get", R, run_id=999, expect=404)
    call("get", R + "/progress", run_id=rid)
    call("get", R + "/evidence", run_id=rid)
    call("get", R + "/versions", run_id=rid)
    call("get", R + "/versions", run_id=999, expect=404)
    call("get", R + "/ai-usage", run_id=rid)
    call("post", R + "/cancel", {"editor": "e"}, run_id=rid, expect=409)
    call("get", R + "/rules", run_id=rid)
    call("get", R + "/extracted-rules", run_id=rid)
    call("post", R + "/rules/{rule_id}/contract", {"reviewer": "r", "contract": {"type": "no"}},
         run_id=rid, rule_id=RULE["id"], expect=422)
    call("post", R + "/rules/{rule_id}/contract", {"reviewer": "r", "contract": PENALTY},
         run_id=rid, rule_id=RULE["id"], expect=201)
    call("get", R + "/rules", run_id=rid)  # now evaluated against the contract
    call("get", R + "/test-proposals", run_id=rid)

    sha = call("get", R + "/evidence", run_id=rid)["candidate_sha256"]
    call("post", R + "/contract-proposals", run_id=rid, expect=503)
    repairs = R + "/repair-proposals"
    call("post", repairs, {"expected_candidate_sha256": "0" * 64}, run_id=rid, expect=503)
    Repairer(monkeypatch)
    call("post", repairs, {"expected_candidate_sha256": "0" * 64}, run_id=rid, expect=409)
    first = call("post", repairs, {"expected_candidate_sha256": sha}, run_id=rid, expect=201)
    call("get", repairs, run_id=rid)
    one = repairs + "/{proposal_id}"
    call("post", one + "/reject", {"editor": "e"}, run_id=rid, proposal_id=first["id"])
    call("post", one + "/cancel", {"editor": "e"}, run_id=rid, proposal_id=first["id"], expect=409)
    background = {"expected_candidate_sha256": sha, "background": True}
    with monkeypatch.context() as held:  # the generation never runs, so it can be cancelled
        held.setenv("VERISHIFT_MAX_REPAIRS", "3")
        held.setattr("app.repair._generate_quietly", lambda *work: work[2].close())
        waiting = call("post", repairs, background, run_id=rid, expect=202)
        call("post", one + "/cancel", {"editor": "e"}, run_id=rid, proposal_id=waiting["id"])
    monkeypatch.setenv("VERISHIFT_MAX_REPAIRS", "3")
    second = call("post", repairs, background, run_id=rid, expect=202)
    call("post", one + "/apply", {"editor": "e", "expected_candidate_sha256": sha}, run_id=rid,
         proposal_id=second["id"])
    wait(api, rid)
    call("get", repairs, run_id=rid)  # applied, with verification_after

    project_checkpoint = call("post", P + "/checkpoints", {"name": "c", "created_by": "me"},
                              project_id=pid, expect=201)["id"]
    call("get", P + "/checkpoints", project_id=pid)
    now = call("get", R + "/versions", run_id=rid)["current_candidate_sha256"]
    call("post", R + "/versions/{version}/restore", {"editor": "e", "expected_candidate_sha256": now},
         run_id=rid, version=1)
    wait(api, rid)
    view = call("get", P + "/checkpoints/{checkpoint_id}", project_id=pid, checkpoint_id=project_checkpoint)
    restore = P + "/checkpoints/{checkpoint_id}/restore"
    call("post", restore, {"editor": "e"}, project_id=pid, checkpoint_id=project_checkpoint, expect=409)
    call("post", restore, {"editor": "e", "expected_candidate_sha256s": {
        str(e["run_id"]): e["current_candidate_sha256"] for e in view["entries"] if e["differs"]}},
         project_id=pid, checkpoint_id=project_checkpoint)
    wait(api, rid)

    current = call("get", R + "/evidence", run_id=rid)["candidate_sha256"]
    call("post", R + "/reviews", {"reviewer": "r", "decision": "reject", "expected_candidate_sha256": "0" * 64},
         run_id=rid, expect=409)
    call("post", R + "/reviews", {"reviewer": "r", "decision": "reject", "expected_candidate_sha256": current},
         run_id=rid, expect=201)
    call("get", R + "/reviews", run_id=rid)
    call("get", R + "/export", run_id=rid)
    call("post", R + "/candidate", {"python_source": GOOD, "editor": "e"}, run_id=rid)
    wait(api, rid)
    call("patch", R, {"test_cases": CASES}, run_id=rid)
    wait(api, rid)

    workflow_calls(call, monkeypatch)
    every = {(m, p) for p, ops in SPEC["paths"].items() for m in ops}
    wait(api, rid)
    now = call("get", R + "/versions", run_id=rid)["current_candidate_sha256"]
    call("post", R + "/reverify", {"expected_candidate_sha256": "0" * 64}, run_id=rid, expect=409)
    call("post", R + "/reverify", {"expected_candidate_sha256": now}, run_id=rid, expect=202)
    wait(api, rid)

    # covered elsewhere: translate; the deployment and job routes by test_v2_deployments.py, which needs Node
    remote = {(m, p) for m, p in every if "deployments" in p or "/mainframe/jobs" in p
              or p in ("/api/mainframe/uss", "/api/mainframe/capabilities", "/api/mainframe/uss/file",
                    "/api/mainframe/datasets/{dataset}/members/{member}")}
    assert every - call.succeeded == {("post", R + "/contract-proposals"), ("post", R + "/cancel"),
                                      ("post", R + "/translate")} | remote


def test_contract_proposals_shape(api, monkeypatch):
    Repairer(monkeypatch)  # replaces the gateway factory used by both Gemini routes
    from app import repair
    from app.pipeline.intelligence import GoogleGeminiGateway
    from types import SimpleNamespace
    answer = json.dumps({"proposals": [{"rule_id": RULE["id"], "contract_json": json.dumps(PENALTY)},
                                       {"rule_id": "ghost", "contract_json": "{}"}]})
    client = SimpleNamespace(models=SimpleNamespace(
        generate_content=lambda **kw: SimpleNamespace(usage_metadata=None, text=answer)))
    monkeypatch.setattr(repair, "gateway_factory",
                        lambda: GoogleGeminiGateway(model="fake-model", client=client, attempts=1))
    run = wait(api, create(api, python_source=BAD, business_rules=[RULE])["id"])
    body = Recorder(api)("post", "/api/runs/{run_id}/contract-proposals", run_id=run["id"])
    assert len(body["proposals"]) == 1 and len(body["rejected"]) == 1


# ---------- the tables against the source ----------

def test_every_coded_error_in_the_source_is_published():
    published = {code for key in [*contract.CODES, ("post", "/api/runs")]
                 for codes in contract.error_codes(*key).values() for code in codes}
    raised = set()
    for path in (ROOT / "backend" / "app").rglob("*.py"):
        if path.name == "contract.py":
            continue
        text = path.read_text(encoding="utf-8")
        raised |= set(re.findall(r'(?:api_error|MainframeError|GitImportError)\(\s*[^,()]*(?:\([^)]*\))?[^,()]*,\s*"(\w+)"', text))
        raised |= set(re.findall(r'return \d{3}, "(\w+)"', text))
        for pair in re.findall(r'"(\w+)" if e\.code == "input_budget" else "(\w+)"', text):
            raised.update(pair)
    assert len(raised) > 40 and raised <= published, sorted(raised - published)


def test_route_tables_name_real_routes():
    every = {(m, p) for p, ops in SPEC["paths"].items() for m in ops}
    for table in (contract.RESPONSES, contract.CODES, contract.STRING_ERRORS, contract.ALSO_ACCEPTED):
        assert set(table) <= every, sorted(set(table) - every)


def test_the_integration_guide_lists_exactly_the_implemented_endpoints():
    guide = (ROOT / "docs" / "v2" / "INTEGRATION_GUIDE.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"^\| `(GET|POST|PATCH|PUT|DELETE) (/api/[^`\s]+)` \|", guide, re.MULTILINE))
    assert listed == {(m.upper(), p) for p, ops in SPEC["paths"].items() for m in ops}


def test_authentication_is_published():
    assert SPEC["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    assert SPEC["paths"]["/api/health"]["get"]["security"] == []
    assert "VERISHIFT_API_TOKEN" in SPEC["info"]["description"]


def test_no_route_publishes_an_empty_success_schema():
    empty = [(m, p) for p, ops in SPEC["paths"].items() for m, op in ops.items() for code, r in op["responses"].items()
             if r.get("content", {}).get("application/json", {}).get("schema") == {}]
    assert empty == []


# ---------- committed fixtures ----------

FIXTURES = sorted((ROOT / "docs" / "v2" / "fixtures").glob("*.json"))


def _route(method: str, path: str) -> str:
    path = path.split("?")[0]
    matches = [t for t, ops in SPEC["paths"].items()
               if method in ops and re.fullmatch(re.sub(r"\{\w+\}", "[^/]+", t), path)]
    return min(matches, key=lambda t: t.count("{"))


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda p: p.stem)
def test_fixtures_match_the_contract(fixture):
    doc = json.loads(fixture.read_text(encoding="utf-8"))
    method, status, response = doc["request"]["method"].lower(), doc["status"], doc["response"]
    template = _route(method, doc["request"]["path"])
    declared = SPEC["paths"][template][method]["responses"]
    assert str(status) in declared
    if status >= 300:
        detail = response["detail"]
        if isinstance(detail, dict):
            assert detail["code"] in contract.error_codes(method, template)[status]
        elif isinstance(detail, str):
            assert status in contract.STRING_ERRORS[method, template]
        return
    if (method, template) in contract.RESPONSES:
        conforms(contract.RESPONSES[method, template], response, fixture.stem)
    else:  # a route with a response model: check the fixture against that model
        schema = declared[str(status)]["content"]["application/json"]["schema"]
        names = [schema.get("$ref") or schema["items"]["$ref"]]
        fields = set(SPEC["components"]["schemas"][names[0].rsplit("/", 1)[1]]["properties"])
        for item in response if isinstance(response, list) else [response]:
            assert set(item) <= fields, sorted(set(item) - fields)
