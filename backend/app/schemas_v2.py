"""Additive v2 API fields. app/schemas.py is the frozen shared contract (tools/prepare_foundation.py
pins it), so these subclasses add optional fields under the same OpenAPI names."""
from typing import Optional

from pydantic import model_serializer

from . import schemas

_PROJECT_FIELDS = ("project_id", "snapshot_id", "module_path", "source_map", "candidate_version")


class Run(schemas.Run):
    # present only on runs that belong to a project; other runs serialize exactly as in v1
    project_id: Optional[int] = None
    snapshot_id: Optional[int] = None
    module_path: Optional[str] = None
    source_map: Optional[list[dict]] = None  # line ranges of cobol_source -> snapshot files
    candidate_version: Optional[int] = None

    @model_serializer(mode="wrap")
    def _omit_for_single_source_runs(self, handler):
        data = handler(self)
        if self.project_id is None:
            for name in _PROJECT_FIELDS:
                data.pop(name, None)
        return data


class Review(schemas.Review):
    # what the decision was made about; null on older rows
    candidate_sha256: Optional[str] = None
    suite_sha256: Optional[str] = None
    candidate_version: Optional[int] = None
    snapshot_id: Optional[int] = None
    evidence_sha256: Optional[str] = None
    # what the evidence showed when the decision was made; an approve is verified only when "verified"
    verification_state: Optional[str] = None


class CandidateEdit(schemas.CandidateEdit):
    # when given, the edit is refused if the candidate is no longer this one
    expected_candidate_sha256: Optional[str] = None
