"""What the evaluation harnesses may conclude from captured results. Synthetic results only."""
from types import SimpleNamespace

import pytest

from app.evaluation_evidence import compare_outputs
from tests.test_v2_evaluation_set import runner


def result(stdout="a\n", files=None, **kw):
    return SimpleNamespace(**{"stdout": stdout, "stderr": "", "output_files": files or {}, "status": "ok",
                              "exit_code": 0, "truncated": False} | kw)


def test_a_missing_file_is_not_an_empty_file_and_two_missing_files_prove_nothing():
    written, absent = result(files={"o": ""}), result()
    assert compare_outputs(written, written, ["o"]) == "same"
    assert compare_outputs(written, absent, ["o"]) == compare_outputs(absent, written) == "different"
    assert compare_outputs(absent, absent, ["dir/o"]) == "unavailable"
    assert compare_outputs(absent, result("b\n"), ["o"]) == "different"  # a proven difference stands


def test_bytes_lost_in_decoding_are_never_called_equal():
    lost = result("\ufffd")
    assert compare_outputs(lost, lost) == "unavailable"
    recorded = result("\ufffd", undecoded_sha256={})  # a real U+FFFD in valid UTF-8
    assert compare_outputs(recorded, recorded) == "same"
    one, two = (result("\ufffd", undecoded_sha256={"stdout": d}) for d in ("1", "2"))
    assert compare_outputs(one, one) == "same"
    assert compare_outputs(one, two) == compare_outputs(one, recorded) == "different"


@pytest.mark.parametrize("candidate,status", [
    (result(), "unavailable_evidence"),
    (result("b\n"), "detected"),
    (result(status=SimpleNamespace(value="infra_error")), "infrastructure_error")])
def test_incomplete_cases_are_not_scored_as_undetected(candidate, status):
    key = ("heldout", "A")
    assert runner._against({key: result()}, {key: candidate}, [key], {key: ["o"]})["status"] == status


def test_host_check_keeps_invalid_bytes_distinct():
    write = "import sys; sys.stdout.buffer.write(bytes([{}]))"
    assert runner._host(write.format(255), "") != runner._host(write.format(254), "")
