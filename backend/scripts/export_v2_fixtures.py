"""Write docs/v2/fixtures/*.json by calling the real API on a temporary database.

DEVELOPMENT ONLY. Docker is replaced by the synthetic loan double and Gemini by a fake client,
so every execution result is labelled execution_mode="mock" and proves nothing about COBOL. The
"nothing_executed" fixtures use the real runner with a docker executable that does not exist.

    cd backend && python -m scripts.export_v2_fixtures
"""
import io
import json
import os
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app import pipeline_runtime, repair
from app.config import settings
from app.executor import sandbox
from app.main import app
from app.pipeline.intelligence import GoogleGeminiGateway
from app.projects import git_source, zosmf
from tests.fakedocker import not_started
from tests.pipeline.test_core_integration import candidate_source
from tests.test_pipeline_runtime import CASES, FakeGeminiClient, fake_docker, wait

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "samples" / "v2" / "loan_project"
OUT = ROOT / "docs" / "v2" / "fixtures"
NOTE = "DEVELOPMENT ONLY: example shapes. Any execution result here is a synthetic mock, not evidence."
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|\+00:00)")
# Differ between machines and runs; fixed so that regenerating changes only what changed.
DURATION = re.compile(r'("duration_ms": )\d+')
OS_ERROR = re.compile(r'docker not available: [^"]*')


def without(marker):
    """The development double, except that a container for an input containing marker never starts."""
    def run(cmd, **kw):
        if cmd[1] == "run" and marker.encode() in kw.get("input", b""):
            return not_started(cmd, 125, b"docker: daemon error (synthetic)")
        return fake_docker(cmd, **kw)
    return run


def main() -> None:
    os.environ.pop("GEMINI_API_KEY", None)
    os.environ.pop("GEMINI_MODEL", None)
    os.environ.pop("VERISHIFT_EXTENDED_MUTATIONS", None)
    OUT.mkdir(parents=True, exist_ok=True)

    def save(name, method, path, response, request=None):
        doc = {"development_only": True, "note": NOTE, "request": {"method": method, "path": path, "body": request},
               "status": response.status_code, "response": response.json()}
        text = TIMESTAMP.sub("2026-01-01T00:00:00Z", json.dumps(doc, indent=2, ensure_ascii=False))
        text = OS_ERROR.sub("docker not available: <operating system error>", DURATION.sub(r"\g<1>0", text))
        (OUT / f"{name}.json").write_text(text + "\n", encoding="utf-8", newline="\n")
        return response.json()

    with tempfile.TemporaryDirectory() as tmp:
        settings.db_path = Path(tmp) / "fixtures.db"
        sandbox.DEFAULT_RUNNER = fake_docker
        fake = FakeGeminiClient()
        pipeline_runtime.GoogleGeminiGateway = lambda: GoogleGeminiGateway(model="fake-model", client=fake)
        with TestClient(app) as api:
            def post(name, path, body):
                return save(name, "POST", path, api.post(path, json=body), body)

            def get(name, path):
                return save(name, "GET", path, api.get(path))

            project = post("project_create", "/api/projects", {"name": "Loan modernization"})["id"]
            files = [{"path": p.relative_to(SAMPLE).as_posix(), "content": p.read_text(encoding="utf-8")}
                     for p in sorted(SAMPLE.rglob("*")) if p.is_file()]
            snapshot = post("import_ok", f"/api/projects/{project}/import", {"files": files})["snapshot"]["id"]
            post("import_rejected", f"/api/projects/{project}/import",
                 {"files": [{"path": "../escape.cbl", "content": "X"}]})
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as z:
                z.writestr("demo-main/HELLO.cbl", "IDENTIFICATION DIVISION.\nPROGRAM-ID. HELLO.\n"
                                                  "PROCEDURE DIVISION.\n    STOP RUN.\n")
                z.writestr("demo-main/README.md", "example")
                z.comment = b"0" * 40
            git_source.open_url = lambda url: io.BytesIO(buffer.getvalue())  # no network
            other = api.post("/api/projects", json={"name": "From GitHub"}).json()["id"]
            post("import_git_mock", f"/api/projects/{other}/import-git",
                 {"repository_url": "https://github.com/example-org/demo", "ref": "main"})

            get("mainframe_status_unconfigured", "/api/mainframe/status")
            settings.zosmf_url, settings.zosmf_user = "https://mainframe.example", "EXAMPLE"
            settings.zosmf_password, settings.zosmf_allowed_datasets = SecretStr("example"), ["EXAMPLE.**"]
            zosmf.open_url = lambda request, ca_file: io.BytesIO(  # no network
                json.dumps({"items": [{"member": "HELLO"}]}).encode() if request.full_url.endswith("/member")
                else b"IDENTIFICATION DIVISION.\nPROGRAM-ID. HELLO.\nPROCEDURE DIVISION.\n    STOP RUN.\n")
            get("mainframe_status_mock", "/api/mainframe/status")
            zos = api.post("/api/projects", json={"name": "From z/OS"}).json()["id"]
            post("import_zosmf_mock", f"/api/projects/{zos}/import-zosmf",
                 {"sources": [{"dataset": "EXAMPLE.COBOL"}]})

            get("files", f"/api/projects/{project}/files")
            get("dependencies_supported", f"/api/projects/{project}/dependencies?module_path=LOANMAIN.cbl")
            get("project_rules", f"/api/projects/{project}/rules?module_path=LOANMAIN.cbl")

            linked = api.post("/api/projects", json={"name": "Linked programs"}).json()["id"]
            program = "IDENTIFICATION DIVISION.\nPROGRAM-ID. {}.\nPROCEDURE DIVISION.\n{}    STOP RUN.\n"
            api.post(f"/api/projects/{linked}/import", json={"files": [
                {"path": "MAIN.cbl", "content": program.format("MAIN", '    CALL "RATES".\n    CALL "AUDIT".\n')},
                {"path": "RATES.cbl", "content": program.format("RATES", "    COPY SHARED.\n")},
                {"path": "SHARED.cpy", "content": '    CALL "ROUNDER".\n'},
                {"path": "ROUNDER.cbl", "content": program.format("ROUNDER", "")}]})
            get("graph", f"/api/projects/{linked}/graph")

            broken = api.post("/api/projects", json={"name": "Broken"}).json()["id"]
            source = ("IDENTIFICATION DIVISION.\nPROGRAM-ID. BROKEN.\nPROCEDURE DIVISION.\n"
                      "    COPY MISSING-RULES.\n    CALL WS-TARGET.\n    STOP RUN.\n")
            bad = api.post(f"/api/projects/{broken}/import",
                           json={"files": [{"path": "BROKEN.cbl", "content": source}]}).json()["snapshot"]["id"]
            post("run_unsupported", "/api/runs", {"name": "blocked", "project_id": broken, "snapshot_id": bad,
                                                  "module_path": "BROKEN.cbl"})

            refs = {"project_id": project, "snapshot_id": snapshot, "module_path": "LOANMAIN.cbl"}
            waiting = post("run_created_pending", "/api/runs", {"name": "no test cases yet", **refs})
            get("rules_not_run", f"/api/runs/{waiting['id']}/rules")
            get("test_proposals_without_evidence", f"/api/runs/{waiting['id']}/test-proposals")

            line = next(i for i, text in enumerate(waiting["cobol_source"].splitlines(), 1)
                        if "WS-DAYS-OVERDUE > 30" in text)
            rule = {"id": "R-PENALTY", "description": "Overdue fee after 30 days", "cobol_lines": [line]}
            rid = api.post("/api/runs", json={"name": "mock run", "python_source": candidate_source(90),
                                              "business_rules": [rule], "test_cases": CASES, **refs}).json()["id"]
            wait(api, rid)
            post("contract_reviewed", f"/api/runs/{rid}/rules/R-PENALTY/contract",
                 {"reviewer": "example-reviewer", "contract": {
                     "type": "conditional_amount", "output": "penalty", "then": "500.00", "otherwise": "0.00",
                     "when": [{"field": "days", "op": ">", "value": "30"},
                              {"field": "balance", "op": ">", "value": "0"}]}})
            get("run_completed_mock", f"/api/runs/{rid}")
            get("extracted_rules_mock", f"/api/runs/{rid}/extracted-rules")
            get("test_proposals_mock", f"/api/runs/{rid}/test-proposals")
            sha = api.get(f"/api/runs/{rid}/evidence").json()["candidate_sha256"]

            post("repair_unavailable", f"/api/runs/{rid}/repair-proposals", {"expected_candidate_sha256": sha})
            repairer = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw: SimpleNamespace(
                usage_metadata=None, text=json.dumps({"candidate": candidate_source(30),
                                                      "reason": "Synthetic example, not Gemini output."}))))
            repair.gateway_factory = lambda: GoogleGeminiGateway(model="fake-model", client=repairer)
            proposal = post("repair_proposed_mock", f"/api/runs/{rid}/repair-proposals",
                            {"expected_candidate_sha256": sha})
            post("review_stale", f"/api/runs/{rid}/reviews",
                 {"reviewer": "example-reviewer", "decision": "reject", "expected_candidate_sha256": "0" * 64})
            post("repair_applied_mock", f"/api/runs/{rid}/repair-proposals/{proposal['id']}/apply",
                 {"editor": "example-reviewer", "expected_candidate_sha256": sha})
            wait(api, rid)
            get("repair_verified_mock", f"/api/runs/{rid}/repair-proposals")
            get("versions", f"/api/runs/{rid}/versions")
            get("export_mock", f"/api/runs/{rid}/export")
            checkpoint = post("checkpoint_create", f"/api/projects/{project}/checkpoints",
                              {"name": "after repair", "created_by": "example-reviewer"})["id"]
            current = api.get(f"/api/runs/{rid}/versions").json()["current_candidate_sha256"]
            post("version_restored", f"/api/runs/{rid}/versions/1/restore",
                 {"editor": "example-reviewer", "expected_candidate_sha256": current})
            wait(api, rid)
            view = get("checkpoint_differs", f"/api/projects/{project}/checkpoints/{checkpoint}")
            post("checkpoint_restored", f"/api/projects/{project}/checkpoints/{checkpoint}/restore",
                 {"editor": "example-reviewer", "expected_candidate_sha256s": {
                     str(e["run_id"]): e["current_candidate_sha256"] for e in view["entries"] if e["differs"]}})
            wait(api, rid)

            # ---------- what did not run, and stale candidates ----------
            def finished(body):
                number = api.post("/api/runs", json=body).json()["id"]
                wait(api, number)
                return number

            real_bin, settings.docker_bin = settings.docker_bin, "no-such-docker"
            sandbox.DEFAULT_RUNNER = subprocess.run
            unrun = finished({"name": "no docker", "python_source": candidate_source(30), "test_cases": CASES, **refs})
            get("evidence_nothing_executed", f"/api/runs/{unrun}/evidence")
            get("progress_nothing_executed", f"/api/runs/{unrun}/progress")
            get("rules_nothing_executed", f"/api/runs/{unrun}/extracted-rules")
            get("test_proposals_nothing_executed", f"/api/runs/{unrun}/test-proposals")
            settings.docker_bin = real_bin

            sandbox.DEFAULT_RUNNER = without("|60\n")
            part = finished({"name": "one case fails to start", "python_source": candidate_source(30),
                             "test_cases": CASES, **refs})
            get("evidence_incomplete_mock", f"/api/runs/{part}/evidence")

            for name, marker in (("repair_not_executed_mock", ""), ("repair_incomplete_mock", "|10\n")):
                sandbox.DEFAULT_RUNNER = fake_docker
                number = finished({"name": name, "python_source": candidate_source(90), "test_cases": CASES, **refs})
                seen = api.get(f"/api/runs/{number}/evidence").json()["candidate_sha256"]
                attempt = api.post(f"/api/runs/{number}/repair-proposals",
                                   json={"expected_candidate_sha256": seen}).json()["id"]
                sandbox.DEFAULT_RUNNER = without(marker)
                api.post(f"/api/runs/{number}/repair-proposals/{attempt}/apply",
                         json={"editor": "example-reviewer", "expected_candidate_sha256": seen})
                wait(api, number)
                get(name, f"/api/runs/{number}/repair-proposals")

            sandbox.DEFAULT_RUNNER = fake_docker
            post("repair_stale_candidate", f"/api/runs/{unrun}/repair-proposals",
                 {"expected_candidate_sha256": "0" * 64})
            post("edit_stale_candidate", f"/api/runs/{unrun}/candidate",
                 {"python_source": "print()\n", "editor": "example-reviewer", "expected_candidate_sha256": "0" * 64})
    print(f"wrote {len(list(OUT.glob('*.json')))} fixtures to {OUT}")


if __name__ == "__main__":
    main()
