"""Restoring candidate versions and project checkpoints."""
from tests.pipeline.test_core_integration import candidate_source
from tests.test_pipeline_runtime import api, create, gemini, wait  # noqa: F401  (fixtures)
from tests.conftest import approval

PROGRAM = "IDENTIFICATION DIVISION.\nPROGRAM-ID. A.\nPROCEDURE DIVISION.\n    STOP RUN.\n"
GOOD, OTHER = candidate_source(30), candidate_source(30) + "# other\n"


def code(response) -> str:
    return response.json()["detail"]["code"]


def current_sha(api, rid: int) -> str:
    return api.get(f"/api/runs/{rid}/versions").json()["current_candidate_sha256"]


def edit(api, rid: int, source: str) -> None:
    assert api.post(f"/api/runs/{rid}/candidate", json={"python_source": source, "editor": "r"}).status_code == 200
    wait(api, rid)


def restore(api, rid: int, version: int, sha: str):
    return api.post(f"/api/runs/{rid}/versions/{version}/restore",
                    json={"editor": "asha", "expected_candidate_sha256": sha})


def test_restoring_keeps_history_and_drops_evidence_and_approval(api, docker_mode):
    rid = wait(api, create(api, python_source=GOOD)["id"])["id"]
    api.post(f"/api/runs/{rid}/reviews", json=approval(api, rid, reviewer="asha"))
    assert api.get(f"/api/runs/{rid}/export").json()["latest_human_decision"] == "approve"
    edit(api, rid, OTHER)
    assert code(restore(api, rid, 1, "0" * 64)) == "stale_candidate"
    assert code(restore(api, rid, 9, current_sha(api, rid))) == "version_not_found"
    assert code(restore(api, rid, 2, current_sha(api, rid))) == "already_current"

    body = restore(api, rid, 1, current_sha(api, rid)).json()
    assert body["candidate_version"] == 3 and body["reverification"] == "queued"
    assert wait(api, rid)["python_source"] == GOOD
    versions = api.get(f"/api/runs/{rid}/versions").json()["versions"]
    assert [v["origin"] for v in versions][-1] == "restore" and len(versions) == 3
    export = api.get(f"/api/runs/{rid}/export").json()
    assert export["latest_human_decision"] != "approve"


def project_with_runs(api, count: int = 2) -> tuple[int, list[int]]:
    project = api.post("/api/projects", json={"name": "c"}).json()["id"]
    snapshot = api.post(f"/api/projects/{project}/import",
                        json={"files": [{"path": "A.cbl", "content": PROGRAM}]}).json()["snapshot"]["id"]
    rids = []
    for i in range(count):
        r = api.post("/api/runs", json={"name": f"m{i}", "project_id": project, "snapshot_id": snapshot,
                                        "module_path": "A.cbl", "python_source": GOOD,
                                        "test_cases": [{"id": "t", "stdin": "A|1|1|1\nEND\n"}]})
        rids.append(wait(api, r.json()["id"])["id"])
    return project, rids


def test_checkpoint_restores_all_differing_runs_or_none(api):
    project, rids = project_with_runs(api)
    made = api.post(f"/api/projects/{project}/checkpoints", json={"name": "before", "created_by": "asha"})
    assert made.status_code == 201 and not any(e["differs"] for e in made.json()["entries"])
    cid = made.json()["id"]
    for rid in rids:
        edit(api, rid, OTHER)
    view = api.get(f"/api/projects/{project}/checkpoints/{cid}").json()
    assert all(e["differs"] for e in view["entries"])
    hashes = {str(e["run_id"]): e["current_candidate_sha256"] for e in view["entries"]}

    url = f"/api/projects/{project}/checkpoints/{cid}/restore"
    partly = hashes | {str(rids[1]): "0" * 64}
    assert code(api.post(url, json={"editor": "r", "expected_candidate_sha256s": partly})) == "stale_candidate"
    assert all(current_sha(api, rid) == hashes[str(rid)] for rid in rids)  # nothing changed

    body = api.post(url, json={"editor": "r", "expected_candidate_sha256s": hashes}).json()
    assert body["restored"] == rids and body["suite_changed"] == []
    assert all(wait(api, rid)["python_source"] == GOOD for rid in rids)
    again = api.post(url, json={"editor": "r"}).json()
    assert again["restored"] == [] and again["unchanged"] == rids
    assert [c["name"] for c in api.get(f"/api/projects/{project}/checkpoints").json()] == ["before"]


def test_checkpoint_errors(api):
    project = api.post("/api/projects", json={"name": "empty"}).json()["id"]
    body = {"name": "x", "created_by": "r"}
    assert code(api.post(f"/api/projects/{project}/checkpoints", json=body)) == "no_runs"
    assert code(api.get(f"/api/projects/{project}/checkpoints/5")) == "checkpoint_not_found"
    assert api.get("/api/projects/999/checkpoints").status_code == 404
