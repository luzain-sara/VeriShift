"""Evaluation-harness regression checks; synthetic transcripts only, no program execution."""
import json
import shutil
from pathlib import Path

import pytest
from evaluation.independent_docker_evaluation import compare_case, load_frozen, result_lines
from app.schemas import ExecResult


def result(stdout, **overrides):
    return ExecResult(test_case_id="suite-case-not-loan-id", status="ok", exit_code=0,
                      stdout=stdout, **overrides)


def test_prompts_and_count_format_are_unscored_but_exact_difference_is_retained():
    a = result("ENTER RECORD\nRESULT|L001|SUCCESS|5.00|0.00|105.00\nRECORDS_PROCESSED|0001\n")
    b = result("RESULT|L001|SUCCESS|5.00|0.00|105.00\nRECORDS_PROCESSED|1\n")
    comparison = compare_case(a, b)
    assert comparison["outcome"] == "matched" and not comparison["exact_channels_equal"]


def test_repeated_loan_ids_are_preserved_in_order():
    a = "RESULT|L001|SUCCESS|1.00|0.00|2.00\n"
    b = "RESULT|L001|SUCCESS|2.00|0.00|3.00\n"
    assert result_lines(a + b) == [a.strip(), b.strip()]
    assert compare_case(result(a + b), result(b + a))["outcome"] == "mismatched"


@pytest.mark.parametrize("actual", ["", "RESULT|L001|SUCCESS|1.00|0.00|2.01\n",
    "RESULT|L001|SUCCESS|1.0|0.00|2.00\n", "RESULT|L001|SUCCESS|1.00|0.00|2.00 \n"])
def test_missing_or_changed_record_is_a_behavioral_mismatch(actual):
    expected = "RESULT|L001|SUCCESS|1.00|0.00|2.00\n"
    assert compare_case(result(expected), result(actual))["outcome"] == "mismatched"


@pytest.mark.parametrize("override", [{"status": "timeout"},
    {"exit_code": 1}, {"truncated": True}, {"execution_mode": "mock"}])
def test_execution_problems_cannot_count_as_detections(override):
    a = result("RESULT|L001|SUCCESS|1.00|0.00|2.00\n")
    b = a.model_copy(update=override)
    assert compare_case(a, b)["outcome"] == "execution_error"


def test_infrastructure_failure_is_not_an_execution_failure_of_the_program():
    a = result("RESULT|L001|SUCCESS|1.00|0.00|2.00\n")
    assert compare_case(a, a.model_copy(update={"status": "infra_error"}))["outcome"] == "infrastructure_error"


def test_lossy_text_and_files_neither_side_wrote_prove_nothing():
    a = result("RESULT|L001|SUCCESS|1.00|0.00|2.00\n")
    lossy = a.model_copy(update={"stderr": "\ufffd"})
    assert compare_case(lossy, lossy)["outcome"] == "unavailable_evidence"
    assert compare_case(a, a, ["out.dat"])["outcome"] == "unavailable_evidence"
    empty = a.model_copy(update={"output_files": {"out.dat": ""}})
    assert compare_case(empty, empty, ["out.dat"])["outcome"] == "matched"
    assert compare_case(empty, a, ["out.dat"])["outcome"] == "mismatched"


def test_malformed_result_is_an_error():
    assert compare_case(result("RESULT|L001|SUCCESS|1.00|0.00|2.00\n"), result("RESULT|broken\n"))["outcome"] == "execution_error"


@pytest.mark.parametrize("channel,value", [("stderr", "unexpected"), ("output_files", {"x": "changed"})])
def test_other_captured_channels_remain_compared(channel, value):
    a = result("RESULT|L001|SUCCESS|1.00|0.00|2.00\n")
    assert compare_case(a, a.model_copy(update={channel: value}))["outcome"] == "mismatched"


def test_frozen_suite_boundary_ids_and_origins_are_unchanged():
    folder = Path(__file__).parent / "final/inputs"
    suites = load_frozen(folder)
    assert len(suites["initial"]) == 10 and len(suites["strengthened"]) == 14
    assert [c.model_dump() for c in suites["strengthened"][:10]] == [c.model_dump() for c in suites["initial"]]
    assert all(c.stdin.endswith("\nEND\n") for c in suites["strengthened"])
    assert all(c.origin == "generated" for c in suites["strengthened"][10:])


def test_modified_temporary_suite_copy_is_rejected(tmp_path):
    folder = Path(__file__).parent / "final/inputs"
    for name in ("initial_suite.json", "strengthened_suite.json"):
        shutil.copyfile(folder / name, tmp_path / name)
    path = tmp_path / "initial_suite.json"
    rows = json.loads(path.read_text()); rows[0]["stdin"] = "changed\nEND\n"
    path.write_text(json.dumps(rows))
    with pytest.raises(ValueError, match="hash mismatch"):
        load_frozen(tmp_path)


def test_percentage_point_gain_uses_counts_before_rounding():
    from evaluation.independent_docker_evaluation import improvement_points
    assert improvement_points(2, 4) == 33.3333
    assert improvement_points(4, 4) == 0
    assert improvement_points(4, 2) == -33.3333


@pytest.mark.parametrize("raw", [b"x\n", b"x\r\n"])
def test_manifest_accepts_only_published_git_line_endings(tmp_path, monkeypatch, raw):
    import evaluation.independent_docker_evaluation as harness
    monkeypatch.setattr(harness, "ROOT", tmp_path)
    monkeypatch.setattr(harness.subprocess, "check_output", lambda *a, **k: b"x\n")
    p = tmp_path / "asset.txt"; p.write_bytes(raw)
    manifest = {"files": {"asset.txt": {"published_blob_sha256": harness.sha(b"x\n"), "execution_utf8_lf_sha256": harness.sha(b"x\n")}}}
    assert harness.asset_check(manifest)["asset.txt"] == harness.sha(raw)
    p.write_bytes(b"changed\n")
    with pytest.raises(ValueError, match="asset changed"):
        harness.asset_check(manifest)
