"""Report model validation. Pure unit tests: no execution, no Docker."""
import copy
import pytest
from pydantic import ValidationError
from app.reports import EvidenceReport, MutationReport, VerificationReport, validate_versioned
from app.samples.sample_reports import sample_evidence


@pytest.fixture
def ev():
    return sample_evidence(1)


def test_sample_is_valid_and_mock(ev):
    assert ev["execution_mode"] == "mock"
    assert ev["final_decision"] is None


def test_final_decision_cannot_be_set(ev):
    ev["final_decision"] = "approve"
    with pytest.raises(ValidationError):
        EvidenceReport.model_validate(ev)


def test_unknown_fields_rejected(ev):
    ev["verification"]["accuracy"] = 0.99
    with pytest.raises(ValidationError):
        VerificationReport.model_validate(ev["verification"])


def test_verification_counts_must_agree(ev):
    v = ev["verification"]; v["matched"] = 3; v["mismatched"] = 0
    with pytest.raises(ValidationError):
        VerificationReport.model_validate(v)


def test_mismatch_needs_diff_and_match_cannot_be_truncated(ev):
    v = copy.deepcopy(ev["verification"]); v["cases"][2]["diffs"] = []
    with pytest.raises(ValidationError):
        VerificationReport.model_validate(v)
    v = copy.deepcopy(ev["verification"]); v["cases"][0]["python"]["truncated"] = True
    with pytest.raises(ValidationError):
        VerificationReport.model_validate(v)


def test_normalization_must_be_allowed_by_policy(ev):
    v = ev["verification"]; v["cases"][0]["normalizations_applied"] = ["strip_trailing_spaces"]
    with pytest.raises(ValidationError):
        VerificationReport.model_validate(v)
    v["policy"] = {"exact": False, "allowed_normalizations": ["strip_trailing_spaces"]}
    VerificationReport.model_validate(v)


def test_mutation_score_formula(ev):
    m = ev["mutation"]; m["score"] = 0.9
    with pytest.raises(ValidationError):
        MutationReport.model_validate(m)
    m2 = {**m, "total": 0, "killed": 0, "survived": 0, "mutants": [], "score": None}
    assert MutationReport.model_validate(m2).score is None
    m2["score"] = 0.0
    with pytest.raises(ValidationError):
        MutationReport.model_validate(m2)


def test_killed_requires_killed_by(ev):
    m = ev["mutation"]; m["mutants"][1]["killed_by"] = []
    with pytest.raises(ValidationError):
        MutationReport.model_validate(m)


def test_evidence_candidate_must_match_subreports(ev):
    ev["mutation"]["candidate_sha256"] = "0" * 64
    with pytest.raises(ValidationError):
        EvidenceReport.model_validate(ev)


def test_generated_test_cannot_be_accepted_if_cobol_failed(ev):
    ev["generated_tests"][0]["cobol_status"] = "runtime_error"
    with pytest.raises(ValidationError):
        EvidenceReport.model_validate(ev)


def test_validate_versioned_legacy_passthrough_and_bad_version():
    assert validate_versioned("verification", {"total": 2}) == {"total": 2}
    assert validate_versioned("mutation", None) is None
    with pytest.raises(ValueError):
        validate_versioned("verification", {"schema_version": "2"})
