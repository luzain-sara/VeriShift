"""Additive v2 API fields. app/schemas.py is the frozen shared contract (tools/prepare_foundation.py
pins it), so these subclasses add optional fields under the same OpenAPI names."""
from typing import Optional

from pydantic import BaseModel, Field, model_serializer

from . import schemas

_PROJECT_FIELDS = ("project_id", "snapshot_id", "module_path", "source_map", "candidate_version")


class EvidenceTrust(BaseModel):
    """Derived by the server on every read. No request field can set it."""
    server_generated: bool = Field(..., description="The stored evidence is exactly what this server's "
                                   "verification pipeline published. It does not mean verification succeeded.")
    approval_eligible: bool = Field(..., description="An approve naming the current candidate and evidence "
                                    "revision would be accepted")
    approval_blockers: list[str] = Field(..., description="Why it would be refused; empty when eligible")
    evidence_revision: Optional[str] = Field(None, description="Names the stored evidence; send it back as "
                                             "expected_evidence_revision to approve. null without evidence.")


class SourceFile(BaseModel):
    path: str
    language: str = Field(..., description='"cobol" (original) or "python" (modernized)')
    role: str = Field(..., description='"entry_point", "program", "copybook" or "module"')
    sha256: str


class Run(schemas.Run):
    # filled in on single-run responses and exports; left out of the list
    trust: Optional[EvidenceTrust] = None
    source_files: Optional[list[SourceFile]] = None
    # present only on runs that belong to a project; other runs serialize exactly as in v1
    project_id: Optional[int] = None
    snapshot_id: Optional[int] = None
    module_path: Optional[str] = None
    source_map: Optional[list[dict]] = None  # line ranges of cobol_source -> snapshot files
    candidate_version: Optional[int] = None
    submitted_from: Optional[str] = None  # client-reported; left out when the client did not say

    @model_serializer(mode="wrap")
    def _omit_for_single_source_runs(self, handler):
        data = handler(self)
        for name in ("trust", "source_files", "submitted_from"):
            if getattr(self, name) is None:
                data.pop(name, None)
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
    evidence_revision: Optional[str] = None
    # what the evidence showed when the decision was made
    verification_state: Optional[str] = None


class CandidateEdit(schemas.CandidateEdit):
    # when given, the edit is refused if the candidate is no longer this one
    expected_candidate_sha256: Optional[str] = None
