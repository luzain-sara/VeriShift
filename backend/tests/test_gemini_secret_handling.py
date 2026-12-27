"""Where the Gemini key may go. Uses a made-up value; no request leaves the machine."""
from pathlib import Path
import re

from app.pipeline.intelligence import GEMINI_API_URL, GoogleGeminiGateway

ROOT = Path(__file__).resolve().parents[2]


def test_environment_cannot_redirect_the_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "SENTINEL-not-a-real-key")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://127.0.0.1:9/")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    api = GoogleGeminiGateway(model="m").client._api_client
    assert api._http_options.base_url == GEMINI_API_URL and not api.vertexai


def test_only_the_isolated_gemini_job_receives_the_secret():
    texts = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / ".github" / "workflows").glob("*.yml")}
    assert sum(t.count("secrets.") for t in texts.values()) == 1
    before, job = texts["engine-validation.yml"].split("\n  gemini:\n")
    assert "secrets." not in before and "environment: gemini" in job and "--require-hashes" in job
    assert all(re.search(r"@[0-9a-f]{40}\b", line) for line in texts["engine-validation.yml"].splitlines()
               if "uses:" in line)
