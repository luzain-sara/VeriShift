"""Run VeriShift Connect's own live check (extension/dev/live-check.js) against this backend.

    python tools/connect_check.py <compiled extension directory>

The extension is not part of this tool and is not changed: compile a checkout of its branch first
(npm ci && npm run compile). The mainframe is the local stand-in (zowe-adapter/test/stack.js, needs
`npm ci` there), never a real system. Without Docker the checks that need execution are skipped."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
TOKEN, API = "connect-check-service-token", "http://127.0.0.1:8792"
# Connect's check expects success for a file that does not exist; the backend's 404 is the correct answer
KNOWN = "USS: read a file"


def get(path: str):
    try:
        with urllib.request.urlopen(API + path, timeout=30) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def main() -> int:
    extension = Path(sys.argv[1]).resolve()
    node = shutil.which("node")
    stack = subprocess.Popen([node, "test/stack.js"], cwd=ROOT / "zowe-adapter", stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True, env=os.environ | {"ZOWE_ADAPTER_TOKEN": TOKEN})
    backend = None
    try:
        env = os.environ | {
            "GEMINI_API_KEY": "", "VERISHIFT_DB_PATH": str(Path(tempfile.mkdtemp()) / "connect.db"),
            "VERISHIFT_MAINFRAME_PROVIDER": "zowe", "VERISHIFT_ZOWE_ADAPTER_TOKEN": TOKEN,
            "VERISHIFT_ZOWE_ADAPTER_URL": f"http://127.0.0.1:{int(stack.stdout.readline())}",
            "VERISHIFT_ZOSMF_ALLOWED_DATASETS": '["IBMUSER.DEMO.**"]'}
        backend = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", API.rsplit(":", 1)[1],
                                    "--log-level", "warning"], cwd=ROOT / "backend", env=env)
        for _ in range(120):
            try:
                if get("/api/health")[0] == 200:
                    break
            except OSError:
                time.sleep(0.5)
        done = subprocess.run([node, "dev/live-check.js", API], cwd=extension, capture_output=True,
                              text=True, encoding="utf-8", timeout=900)
        print(done.stdout, done.stderr[-2000:], sep="")
        status, body = get("/api/mainframe/uss/file?path=/u/veri/none.txt")
        missing_is_404 = status == 404 and "mainframe_not_found" in json.dumps(body)
    finally:
        if backend:
            backend.terminate()
        stack.kill()
    lines = [line for line in done.stdout.splitlines() if line[:4] in ("PASS", "FAIL", "SKIP")]
    passed = [line for line in lines if line.startswith("PASS")]
    skipped = [line for line in lines if line.startswith("SKIP")]
    failed = [line for line in lines if line.startswith("FAIL") and not (KNOWN in line and missing_is_404)]
    summary = (f"{len(passed)} passed, {len(failed)} failed, {len(skipped)} skipped; "
               f"missing USS file answers 404 mainframe_not_found: {missing_is_404}")
    if os.environ.get("GITHUB_ACTIONS"):
        detail = "%0A".join(line[:200].replace("%", "%25") for line in failed + skipped)
        print(f"::notice title=Connect live check::{summary}%0A{detail}")
    print("RESULT:", summary)
    return 1 if failed or not passed or not missing_is_404 else 0


if __name__ == "__main__":
    sys.exit(main())
