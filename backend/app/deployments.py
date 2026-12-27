"""Approved deployment to z/OS USS, remote runs and job records (docs/v2/MAINFRAME_ROUNDTRIP.md).

A deployment is bound to the exact COBOL, candidate, suite and evidence a person approved. Nothing is uploaded
before an explicit approval, and every remote result is compared with the COBOL output in that evidence."""
import base64
import hashlib
import json
import re
import secrets

from . import db, governance
from .errors import api_error
from .pipeline.verification import _normalize, _text_diffs
from .projects import zosmf, zowe
from .provenance import current_evidence, execution_summary
from .reports import ComparisonPolicy

CODE_FILE = "candidate.py"
WRITE_SECONDS = 120
MAX_REMOTE_BYTES = 1_000_000
MAX_DIFFS = 50
_REMOTE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,63}")
_RESERVED = {"run.sh", "stdin.txt", "stdout.txt", "stderr.txt"}
_DEPLOYMENT_FIELDS = ("id", "run_id", "snapshot_id", "status", "cobol_sha256", "candidate_sha256", "suite_sha256",
                      "evidence_sha256", "host", "environment", "directory", "files", "integrity", "requested_by", "approved_by",
                      "error_code", "created_at", "decided_at")
_JOB_FIELDS = ("id", "kind", "deployment_id", "test_case_id", "member", "environment", "jobname", "jobid", "status", "retcode",
               "spool", "parity", "requested_by", "error_code", "created_at", "finished_at")


def connection() -> zosmf.Profile:
    """Writing and submitting need the Zowe adapter; the direct connector stays read-only."""
    profile = zosmf.profile()
    if profile.provider != "zowe":
        raise zosmf.MainframeError(503, "mainframe_not_configured",
                                   "deployment and jobs need VERISHIFT_MAINFRAME_PROVIDER=zowe")
    return profile


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()


# ---------- the gate ----------

def _run(conn, run_id: int) -> dict:
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise api_error(404, "run_not_found", "run not found")
    return db.row_to_dict(row)


def _blockers(conn, run: dict) -> list[str]:
    """Why this run's candidate may not be deployed now; empty when it may."""
    if run["status"] != "completed":
        return [f"the run is {run['status']}, not completed"]
    reasons = []
    reviews = [dict(r) for r in conn.execute("SELECT * FROM reviews WHERE run_id = ? ORDER BY id", (run["id"],))]
    if governance.current_decision(reviews, run) != "approve":
        reasons.append("no current human approval of this candidate")
    if current_evidence(run) is None:
        return [*reasons, "no current evidence for this source, candidate and test suite"]
    if not governance.server_generated(run):
        reasons.append("the evidence was not produced by this server's verification pipeline")
    execution = execution_summary(run)
    if execution["status"] != "real_sandbox":
        reasons.append("the evidence is not from real sandbox execution")
    elif execution["coverage"] != "complete":
        reasons.append("not every test case ran on both sides")
    results = execution["verification"]
    if results["mismatched"] or results["errored"] or not results["total"]:
        reasons.append("verification has mismatches, errors or no cases")
    return reasons


def _require_deployable(conn, run: dict, expected_sha: str) -> None:
    if expected_sha != governance.sha(run["python_source"]):
        raise api_error(409, "stale_candidate", "the Python candidate is not the one named; reload the run")
    reasons = _blockers(conn, run)
    if reasons:
        raise api_error(409, "not_deployable", "the candidate cannot be deployed: " + "; ".join(reasons),
                        reasons=reasons)


def _binding(run: dict) -> dict:
    return {"cobol_sha256": governance.sha(run["cobol_source"]),
            "candidate_sha256": governance.sha(run["python_source"]),
            "suite_sha256": governance.suite_sha(run["test_cases"]),
            "evidence_sha256": _digest(run["evidence"])}


def _unchanged(record: dict, run: dict) -> bool:
    return all(record[key] == value for key, value in _binding(run).items())


# ---------- records ----------

def _row(conn, table: str, identifier: int) -> dict:
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (identifier,)).fetchone()  # table: constant
    if row is None:
        kind = "deployment" if table == "deployments" else "job"
        raise api_error(404, f"{kind}_not_found", f"{kind} not found")
    record = dict(row)
    for key in ("files", "integrity", "spool", "parity", "expected"):
        if record.get(key) is not None:
            record[key] = json.loads(record[key])
    return record


def _update(table: str, identifier: int, **fields) -> None:
    with db.connect() as c:
        for key, value in fields.items():  # names from this module only
            if isinstance(value, (dict, list)):
                value = json.dumps(value)
            c.execute(f"UPDATE {table} SET {key} = ? WHERE id = ?", (value, identifier))


def _deployment(conn, identifier: int) -> dict:
    record = _row(conn, "deployments", identifier)
    view = {key: record[key] for key in _DEPLOYMENT_FIELDS}
    view["files"] = view["files"] or []
    view["current"] = _unchanged(record, _run(conn, record["run_id"]))
    return view


def get(deployment_id: int) -> dict:
    with db.connect() as c:
        return _deployment(c, deployment_id)


def list_for_run(run_id: int) -> list[dict]:
    with db.connect() as c:
        _run(c, run_id)
        ids = [r["id"] for r in c.execute("SELECT id FROM deployments WHERE run_id = ? ORDER BY id", (run_id,))]
        return [_deployment(c, i) for i in ids]


def plan(run_id: int, expected_sha: str, requested_by: str) -> dict:
    """Record what would be deployed. Nothing is sent to the mainframe."""
    profile = connection()
    environment = zowe.capabilities(profile)["environment"]
    host = profile.origin
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        run = _run(c, run_id)
        _require_deployable(c, run, expected_sha)
        binding = _binding(run)
        cur = c.execute(
            "INSERT INTO deployments (run_id, snapshot_id, status, cobol_sha256, candidate_sha256, suite_sha256, "
            "evidence_sha256, host, environment, folder, requested_by, created_at) "
            "VALUES (?, ?, 'planned', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, run["snapshot_id"], *binding.values(), host, environment, "", requested_by, db.now()))
        folder = f"d{cur.lastrowid}-{binding['candidate_sha256'][:8]}{secrets.token_hex(2)}"
        c.execute("UPDATE deployments SET folder = ? WHERE id = ?", (folder, cur.lastrowid))
        return _deployment(c, cur.lastrowid)


def approve(deployment_id: int, approver: str, expected_sha: str) -> dict:
    """Upload the approved candidate to a new USS folder and read it back."""
    profile = connection()
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        record = _row(c, "deployments", deployment_id)
        if record["status"] != "planned":
            raise api_error(409, "deployment_not_planned", f"the deployment is {record['status']}")
        run = _run(c, record["run_id"])
        _require_deployable(c, run, expected_sha)
        if not _unchanged(record, run):
            raise api_error(409, "stale_candidate", "the inputs or evidence changed since this was planned")
        source = run["python_source"]
        c.execute("UPDATE deployments SET status = 'deploying', approved_by = ?, decided_at = ?, host = ? "
                  "WHERE id = ?", (approver, db.now(), profile.origin, deployment_id))
    try:
        directory, files = zowe.uss_create(profile, record["folder"], {CODE_FILE: source.encode("utf-8")},
                                           WRITE_SECONDS)
    except zosmf.MainframeError as e:
        _update("deployments", deployment_id, status="failed", error_code=e.code)
        raise
    intact = (len(files) == 1 and files[0]["intact"] and files[0]["sha256"] == record["candidate_sha256"])
    _update("deployments", deployment_id, status="deployed" if intact else "integrity_failed",
            directory=directory, files=[{k: f[k] for k in ("name", "sha256", "size")} for f in files],
            integrity={"result": "match" if intact else "mismatch", "checked_at": db.now()})
    return get(deployment_id)


def _deployed(deployment_id: int) -> dict:
    with db.connect() as c:
        record = _row(c, "deployments", deployment_id)
    if record["status"] not in ("deployed", "integrity_failed"):
        raise api_error(409, "deployment_not_deployed", f"the deployment is {record['status']}")
    return record


def verify(deployment_id: int) -> dict:
    """Read the deployed file again and compare it with the approved candidate."""
    profile = connection()
    record = _deployed(deployment_id)
    data = zowe.uss_file(profile, f"{record['directory']}/{CODE_FILE}")
    intact = hashlib.sha256(data).hexdigest() == record["candidate_sha256"]
    _update("deployments", deployment_id, status="deployed" if intact else "integrity_failed",
            integrity={"result": "match" if intact else "mismatch", "checked_at": db.now()})
    return get(deployment_id)


# ---------- jobs ----------

def _job(conn, identifier: int) -> dict:
    record = _row(conn, "mainframe_jobs", identifier)
    view = {key: record[key] for key in _JOB_FIELDS}
    view["spool"] = view["spool"] or []
    return view


def get_job(job_id: int) -> dict:
    with db.connect() as c:
        return _job(c, job_id)


def list_jobs() -> list[dict]:
    with db.connect() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM mainframe_jobs ORDER BY id DESC LIMIT 200")]
        return [_job(c, i) for i in ids]


def _new_job(conn, **fields) -> int:
    columns = {"status": "submitting", "created_at": db.now(), **fields}
    cur = conn.execute(f"INSERT INTO mainframe_jobs ({', '.join(columns)}) "
                       f"VALUES ({', '.join('?' * len(columns))})", tuple(columns.values()))
    return cur.lastrowid


def _submit(job_id: int, send) -> dict:
    try:
        jobname, jobid = send()
    except zosmf.MainframeError as e:
        _update("mainframe_jobs", job_id, status="failed", error_code=e.code, finished_at=db.now())
        raise
    _update("mainframe_jobs", job_id, status="submitted", jobname=jobname, jobid=jobid)
    return get_job(job_id)


def submit_member(member: str, requested_by: str) -> dict:
    """Submit a JCL member that the adapter's operator has allowlisted."""
    profile = connection()
    member = member.upper()
    offered = zowe.capabilities(profile)
    if member not in offered["jcl_members"]:
        raise api_error(403, "jcl_not_allowed", "the JCL member is not on the adapter's allowlist")
    with db.connect() as c:
        job_id = _new_job(c, kind="jcl_member", member=member, environment=offered["environment"], requested_by=requested_by)
    return _submit(job_id, lambda: zowe.submit_member(profile, member))


def execute(deployment_id: int, test_case_id: str, requested_by: str) -> dict:
    """Run one test case of the approved suite against the deployed file."""
    profile = connection()
    record = _deployed(deployment_id)
    with db.connect() as c:
        run = _run(c, record["run_id"])
        if not _unchanged(record, run) or _blockers(c, run):
            raise api_error(409, "not_deployable", "the run is no longer what was approved; deploy again")
    case = next((x for x in run["test_cases"] or [] if x["id"] == test_case_id), None)
    verification = current_evidence(run).verification
    compared = next((x for x in verification.cases if x.test_case_id == test_case_id), None)
    if case is None or compared is None:
        raise api_error(404, "test_case_not_found", "the verified suite has no case with this id")
    inputs, outputs = case.get("files") or {}, case.get("output_files") or []
    if any(not _REMOTE_NAME.fullmatch(n) or n in _RESERVED | {CODE_FILE} for n in [*inputs, *outputs]):
        raise api_error(422, "unsupported_test_case", "a file name of this case cannot be used on USS")
    if verify(deployment_id)["status"] != "deployed":
        raise api_error(409, "integrity_failed", "the deployed file differs from the approved candidate")
    expected = {"stdout": compared.cobol.stdout, "stderr": compared.cobol.stderr,
                "output_files": compared.cobol.output_files, "outputs": outputs,
                "policy": verification.policy.model_dump(mode="json")}
    with db.connect() as c:
        job_id = _new_job(c, kind="python", environment=record["environment"], deployment_id=deployment_id, test_case_id=test_case_id,
                          requested_by=requested_by, expected=json.dumps(expected))
    name = f"r{job_id}-{secrets.token_hex(2)}"
    _update("mainframe_jobs", job_id, work=f"{record['directory']}/{name}")
    return _submit(job_id, lambda: zowe.run_python(
        profile, record["folder"], name, f"VS{job_id % 100000:05d}", case.get("stdin", ""), inputs, WRITE_SECONDS))


def _fetch(profile, path: str) -> str | None:
    """A file the job wrote, or None when it wrote none."""
    try:
        return zowe.uss_file(profile, path).decode("utf-8")
    except zosmf.MainframeError as e:
        if e.code == "mainframe_not_found":
            return None
        raise


def _parity(profile, work: str, expected: dict, retcode: str | None) -> dict:
    policy = ComparisonPolicy.model_validate(expected["policy"])
    diffs, channels = [], ["exit_code", "stdout", "stderr", *(f"file:{n}" for n in expected["outputs"])]

    def result(verdict: str) -> dict:
        return {"verdict": verdict, "channels": channels, "diffs": diffs[:MAX_DIFFS], "diff_count": len(diffs)}

    if retcode != "CC 0000":
        diffs.append({"channel": "exit_code", "line": None, "expected": "CC 0000", "actual": str(retcode)})
        return result("error")
    wanted = {"stdout": expected["stdout"], "stderr": expected["stderr"],
              **{f"file:{n}": expected["output_files"].get(n) for n in expected["outputs"]}}
    for channel, left in wanted.items():
        name = channel.removeprefix("file:") if channel.startswith("file:") else f"{channel}.txt"
        try:
            right = _fetch(profile, f"{work}/{name}")
        except UnicodeDecodeError:
            diffs.append({"channel": channel, "line": None, "expected": "UTF-8 text", "actual": "other bytes"})
            continue
        if right is None or left is None:
            if right != left:
                diffs.append({"channel": channel, "line": None, "expected": left, "actual": right})
            continue
        diffs.extend(d.model_dump(mode="json") for d in
                     _text_diffs(channel, _normalize(left, policy)[0], _normalize(right, policy)[0]))
    return result("mismatch" if diffs else "match")


def refresh(job_id: int) -> dict:
    """Ask the mainframe about the job; once it has ended, keep its spool and compare the outputs."""
    profile = connection()
    with db.connect() as c:
        record = _row(c, "mainframe_jobs", job_id)
    if record["status"] not in ("submitted", "active"):
        return get_job(job_id)
    status, retcode = zowe.job_status(profile, record["jobname"], record["jobid"])
    if status != "OUTPUT":
        _update("mainframe_jobs", job_id, status="active" if status == "ACTIVE" else "submitted")
        return get_job(job_id)
    spool = zowe.job_spool(profile, record["jobname"], record["jobid"])
    parity = (_parity(profile, record["work"], record["expected"], retcode) if record["kind"] == "python" else None)
    _update("mainframe_jobs", job_id, status="finished", retcode=retcode, spool=spool, parity=parity,
            finished_at=db.now())
    return get_job(job_id)


def uss_listing(path: str | None) -> dict:
    profile = connection()
    if path is None:
        path = zowe.capabilities(profile)["uss_root"]
        if not path:
            raise zosmf.MainframeError(503, "mainframe_not_configured", "the adapter has no USS root")
    entries, truncated = zowe.uss_list(profile, path)
    return {"path": path, "entries": entries, "truncated": truncated}


def uss_content(path: str) -> dict:
    """One text file under the adapter's USS root (the adapter enforces the root). Read only."""
    data = zowe.uss_file(connection(), path)
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError:
        raise zosmf.MainframeError(422, "not_text", "the file is not UTF-8 text") from None
    return {"path": path, "content": zosmf.as_text(content)}


def capabilities() -> dict:
    off = {"provider": None, "environment": None, "deploy": False, "run_python": False, "uss_root": None, "jcl_members": []}
    try:
        profile = zosmf.profile()
        if profile.provider != "zowe":
            return off | {"provider": profile.provider, "problem": "the direct z/OSMF connector is read-only"}
        return {"provider": "zowe", **zowe.capabilities(profile), "problem": None}
    except zosmf.MainframeError as e:
        return off | {"problem": e.message}
