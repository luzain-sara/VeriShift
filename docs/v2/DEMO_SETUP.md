# Demonstration laptop setup (Windows, PowerShell)

Passing CI does not show that this laptop is ready. Run every step here on the demonstration machine.

## Needed

- Python 3.11, Node.js 24 (what CI uses).
- Docker Desktop with the WSL 2 backend. If WSL is missing: `wsl --install --no-distribution` in an administrator terminal, then reboot.

## Install, once, from the repository root

```powershell
git fetch origin; git switch member2-final
docker info                                          # must succeed before going on
docker build -t verishift-cobol:latest sandbox/cobol
docker build -t verishift-python:latest sandbox/python
if (-not (Test-Path .venv)) { py -3.11 -m venv .venv }   # no "py": run "<Python 3.11 folder>\python.exe" -m venv .venv
.venv\Scripts\python -m pip install -r backend/requirements.txt -r backend/requirements-core.txt
cd frontend; npm ci; cd ..
```

## Start

With a Gemini key, put `GEMINI_API_KEY=` and `GEMINI_MODEL=` lines in `.env` (git ignores it), then:

```powershell
powershell -ExecutionPolicy Bypass -File tools\start.ps1
```

Without a key, `start.ps1` refuses to start, so use two terminals:

```powershell
cd backend; ..\.venv\Scripts\python -m uvicorn app.main:app --port 8000
cd frontend; npm run dev
```

## Check

```powershell
Invoke-RestMethod http://localhost:8000/api/health | ConvertTo-Json
```

`docker.available` must be `true`. `translation.available` is `true` only with a key. Studio is at
http://localhost:5173. In VS Code, `verishift.apiBaseUrl` is `http://localhost:8000` and `verishift.studioUrl` is
`http://localhost:5173` (both are the defaults).

A full check of this laptop, in a real browser against real Docker (it starts its own servers on other ports):

```powershell
.venv\Scripts\python -m pip install playwright==1.66.1
.venv\Scripts\python tools/studio_e2e.py --channel msedge     # must end "RESULT (real Docker): 17 passed, 0 failed"
```

## Banking repository

In Studio: New project, choose the folder `samples/banking` (copy it without `candidates`, `suites` and `.md` files).

- With a key: **Convert Repository to Python**.
- Without a key: open a program, *Advanced: run with your own test cases and Python candidate*, paste
  `samples/banking/suites/<program>.json` and `samples/banking/candidates/<program>.py`, then **Verify with these
  test cases**. These candidates are hand-written. Never present them as AI conversions.

## Mainframe

Nothing has run on a real IBM Z. Deployment is done from the VS Code extension. The local fallback is the stand-in
server (`zowe-adapter/test/stack.js`): say that it is a stand-in whenever it is shown.

## If something fails

| Symptom | Check |
|---|---|
| "The backend cannot be reached" | is uvicorn running on port 8000? `Get-NetTCPConnection -State Listen -LocalPort 8000` |
| `docker.available: false` | start Docker Desktop, then `docker image ls verishift-*` |
| Runs stay "Not started" | no key: press **Run Verification**; with a key, check the backend log |
| 403 from the extension | use `localhost`; see `docs/v2/INTEGRATION_GUIDE.md` section 1 |
