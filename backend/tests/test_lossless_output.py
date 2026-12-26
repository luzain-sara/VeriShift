"""Different bytes are different output, even when they are not text. Docker is MOCKED."""
import hashlib
import json

import pytest

from app import db
from app.config import settings
from app.executor import sandbox
from app.pipeline.review import build_review_report
from app.pipeline.verification import report_from_results
from app.reports import ComparisonPolicy
from app.schemas import ExecResult, Language, TestCase
from tests.fakedocker import mounts, ran, volume
from tests.test_pipeline_runtime import (CASES, api, create, fake_docker, gemini, store, wait,  # noqa: F401
                                         candidate_source)
from tests.conftest import approval

pytestmark = pytest.mark.usefixtures("docker_mode")
CASE = TestCase(id="T", output_files=["OUT"])


def executed(out=b"", err=b"", file=b""):
    def runner(cmd, **kw):
        if cmd[1] != "run":
            raise AssertionError(cmd)
        (volume(cmd) / "OUT").write_bytes(file)
        return ran(cmd, out=out, err=err)

    return sandbox.run_case(Language.python, "x", CASE, runner=runner)


def report(cobol, python, policy=ComparisonPolicy()):
    return report_from_results("COBOL", "python", [CASE], cobol_results=[cobol], python_results=[python],
                               policy=policy)


def verdict(cobol, python):
    return report(cobol, python).cases[0].verdict


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("channel", ["out", "err", "file"])
@pytest.mark.parametrize("left, right", [
    (b"\xff", b"\xfe"),
    (b"\xff", "\ufffd".encode()),
    (b"\xc3(", b"\xa0("),
], ids=["two-invalid-bytes", "invalid-vs-real-replacement-character", "broken-sequences"])
def test_different_bytes_are_not_a_match(channel, left, right):
    assert verdict(executed(**{channel: left}), executed(**{channel: right})) == "mismatch"


# ---------- what the sandbox records ----------

def test_hashes_are_of_the_raw_bytes():
    recorded = executed(out=b"a\xff", err=b"\xfe", file=b"\x00\x80").undecoded_sha256
    assert recorded == {"stdout": sha(b"a\xff"), "stderr": sha(b"\xfe"), "file:OUT": sha(b"\x00\x80")}


def test_batch_mode_records_them_too():
    def runner(cmd, **kw):
        if cmd[1] == "run":
            (volume(cmd) / "OUT").write_bytes(b"\x80")
        return ran(cmd, out=b"\xff")

    [r] = sandbox.run_batch(Language.python, "x", [CASE], runner=runner).results
    assert r.undecoded_sha256 == {"stdout": sha(b"\xff"), "file:OUT": sha(b"\x80")}


def test_valid_utf8_records_an_empty_dictionary():
    text = "h\u00e9llo \ufffd\r\n".encode()
    recorded = executed(out=text, err=text, file=text)
    assert recorded.undecoded_sha256 == {} and recorded.stdout == text.decode()
    assert verdict(recorded, executed(out=text, err=text, file=text)) == "match"


@pytest.mark.parametrize("data", [b"", b"plain"], ids=["empty", "ascii"])
def test_ordinary_output_is_unchanged(data):
    assert verdict(executed(out=data, file=data), executed(out=data, file=data)) == "match"


@pytest.mark.parametrize("channel", ["out", "err", "file"])
def test_identical_invalid_bytes_match_after_serialization(channel):
    first, second = (ExecResult.model_validate_json(executed(**{channel: b"\xff\x00"}).model_dump_json())
                     for _ in range(2))
    assert first.undecoded_sha256 and verdict(first, second) == "match"


def test_printing_the_evidence_wording_does_not_imitate_raw_bytes():
    fake = f"<not valid UTF-8; sha256 {sha(bytes([255]))}>".encode()
    assert verdict(executed(out=b"\xff"), executed(out=fake)) == "mismatch"


def test_evidence_shows_hashes_where_the_text_is_identical():
    [diff] = report(executed(out=b"\xff"), executed(out=b"\xfe")).cases[0].diffs
    assert (diff.channel, sha(b"\xff") in diff.expected, sha(b"\xfe") in diff.actual) == ("stdout", True, True)


def test_normalization_applies_to_text_but_not_to_undecodable_bytes():
    policy = ComparisonPolicy(exact=False, allowed_normalizations=["crlf_to_lf"])
    assert report(executed(out=b"a\r\n"), executed(out=b"a\n"), policy).matched == 1
    assert report(executed(out=b"\xff\r\n"), executed(out=b"\xff\n"), policy).mismatched == 1


def test_a_character_cut_by_the_size_limit_is_truncation_not_bad_encoding(monkeypatch):
    monkeypatch.setattr(settings, "max_output_bytes", 2)
    cut = executed(out="a\u00e9".encode(), file="a\u00e9".encode())
    assert cut.truncated and cut.undecoded_sha256 == {}
    assert verdict(cut, cut) == "truncated"


# ---------- storage, approval, export, mutants ----------

def writing(monkeypatch, cobol, python, mutant=None):
    """Each side writes these raw bytes to OUT.DAT; a mutated candidate writes `mutant`."""
    def runner(cmd, **kw):
        done = fake_docker(cmd, **kw)
        if cmd[1] == "run":
            source = next(mounts(cmd)["/src"][0].iterdir())
            if source.suffix != ".py":
                data = cobol
            elif source.read_text(encoding="utf-8") == candidate_source(30):
                data = python
            else:
                data = python if mutant is None else mutant
            (volume(cmd) / "OUT.DAT").write_bytes(data)
        return done

    monkeypatch.setattr(sandbox, "DEFAULT_RUNNER", runner)


def verified(api):
    declared = [case | {"output_files": ["OUT.DAT"]} for case in CASES]
    return wait(api, create(api, test_cases=declared, python_source=candidate_source(30))["id"])


def approve(api, run):
    return api.post(f"/api/runs/{run['id']}/reviews", json=approval(api, run["id"]))


def forget_byte_identity(run_id):
    """Rewrite stored evidence the way it looked before byte identity was recorded."""
    def strip(node):
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if k != "undecoded_sha256"}
        return [strip(v) for v in node] if isinstance(node, list) else node

    with db.connect() as c:
        for column in ("verification", "evidence"):
            [stored] = c.execute(f"SELECT {column} FROM runs WHERE id = ?", (run_id,)).fetchone()
            c.execute(f"UPDATE runs SET {column} = ? WHERE id = ?", (json.dumps(strip(json.loads(stored))), run_id))


def test_identical_invalid_bytes_survive_storage_export_and_approval(api, monkeypatch):
    writing(monkeypatch, b"\xff", b"\xff")
    run = verified(api)
    assert run["status"] == "completed" and run["evidence"]["verification"]["matched"] == len(CASES)
    assert approve(api, run).status_code == 201
    exported = api.get(f"/api/runs/{run['id']}/export").json()["run"]["evidence"]["verification"]["cases"][0]
    assert exported["cobol"]["undecoded_sha256"] == exported["python"]["undecoded_sha256"] == {
        "file:OUT.DAT": sha(b"\xff")}


def test_byte_mismatch_survives_storage_and_rebuild(api, monkeypatch):
    writing(monkeypatch, b"\xff", b"\xfe")
    run = verified(api)
    assert run["evidence"]["verification"]["mismatched"] == len(CASES)
    assert build_review_report(store.get(run["id"]))["issues"] == []


@pytest.mark.parametrize("data, reason", [("\ufffd".encode(), "replacement characters"),
                                          (b"x", "not produced by this server")], ids=["ambiguous", "unambiguous"])
def test_rewritten_legacy_results_need_reverification(api, monkeypatch, data, reason):
    writing(monkeypatch, data, data)
    run = verified(api)
    forget_byte_identity(run["id"])
    response = approve(api, run)
    assert response.status_code == 409 and reason in response.json()["detail"], response.json()


def test_a_genuine_replacement_character_recorded_now_can_be_approved(api, monkeypatch):
    writing(monkeypatch, "\ufffd".encode(), "\ufffd".encode())
    assert approve(api, verified(api)).status_code == 201


def test_mutant_differing_only_in_raw_bytes_is_killed(api, monkeypatch):
    writing(monkeypatch, b"\xff", b"\xff", mutant=b"\xfe")
    mutation = verified(api)["evidence"]["mutation"]
    assert mutation["killed"] == mutation["total"] > 0


def test_ambiguous_legacy_evidence_stays_visible_though_unapprovable(api, monkeypatch):
    writing(monkeypatch, "\ufffd".encode(), "\ufffd".encode())
    run = verified(api)
    forget_byte_identity(run["id"])
    view = api.get(f"/api/runs/{run['id']}/evidence").json()
    # rewritten outside the pipeline: still shown in full, but no longer vouched for
    assert view["verification"]["total"] == len(CASES) and view["execution"]["verification"]["total"] == len(CASES)
    assert view["trust"]["server_generated"] is False and view["execution"]["status"] == "not_run"
    assert any("replacement characters" in why for why in view["trust"]["approval_blockers"])
    assert approve(api, run).status_code == 409
