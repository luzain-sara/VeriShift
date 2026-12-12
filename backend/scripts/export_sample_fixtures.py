"""Write the SAMPLE fixtures used by the frontend, validated by the real Pydantic models.
Run from backend/:  .venv/Scripts/python -m scripts.export_sample_fixtures"""
import json
from pathlib import Path
from app.samples.sample_reports import SAMPLE_COBOL, SAMPLE_PYTHON, SAMPLE_RULES, sample_evidence

out = Path(__file__).resolve().parents[2] / "frontend" / "src" / "mocks" / "sampleRun.json"
doc = {
    "_notice": "SAMPLE DATA - fabricated for UI development; not produced by any real execution.",
    "cobol_source": SAMPLE_COBOL, "python_source": SAMPLE_PYTHON,
    "business_rules": SAMPLE_RULES, "evidence": sample_evidence(0),
}
out.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
print(f"wrote {out}")
