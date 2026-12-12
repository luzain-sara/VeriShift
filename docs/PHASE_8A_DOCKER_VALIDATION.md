# Phase 8A real Docker validation: Windows / Docker Desktop

**Result: 9 passed, 0 skipped, 0 failures, 0 errors**, in pytest-reported **17.43 seconds**.
The nine existing trusted real-Docker tests from the pinned backend ran against the actual daemon.
A fail-closed JUnit gate verified their exact names and rejected skips. No Gemini request was made.

## Checkout and environment

- Pinned commit: `41b831cd691041044ad442172ccb74afc21c4d6c`.
- Clean detached worktree: `.integration/sandbox-41b831c`.
- Active branch remains `luzain/core-verification`; no teammate branch or main was modified/merged.
- Separate test environment: `.integration/sandbox-venv311`, host Python **3.11.18**.
- Docker was absent from this process's inherited PATH. Authorized access found it at
  `C:\Users\Luzain Sara\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe`.
- Independently observed client/server **29.10.1**, context **desktop-linux**, Linux/x86_64,
  kernel **6.6.87.2-microsoft-standard-WSL2**, 18 CPUs, 8023363584 memory bytes,
  cgroup 2, builtin seccomp and cgroup namespace security options.

These are Linux containers on Docker Desktop's WSL 2 backend using Windows bind mounts.
This is **not native Linux-host validation**. Subsequent Ubuntu Linux-home testing found 2 write-
permission failures (7 pass, zero skips); see PHASE_8A_COMPLETION.md. The accepted Windows run was
not repeated, and physical/native Linux-host validation remains separate.

## Inspected build files and built images

The unchanged sandbox/build.sh runs two docker build commands. Use the PowerShell equivalents
below; no POSIX sh installation is necessary.

| Image | Actual Dockerfile configuration |
|---|---|
| COBOL | debian:bookworm-slim, apt install gnucobol, runner UID 10001, USER runner, WORKDIR /work |
| Python | python:3.12-slim, PYTHONDONTWRITEBYTECODE=1/PYTHONUNBUFFERED=1, runner UID 10001, USER runner, WORKDIR /work |

Runtime network/capability/read-only-root/memory/CPU/PID restrictions are applied by the sandbox,
not the Dockerfiles alone. Source is read-only at /src; compiled batch output is read-only at
/build. Each case has its own writable /work.

Isolated validation tags avoid overwriting project latest tags:

- `verishift-cobol:phase8a-41b831c`:
  `sha256:a980fdb2d5fca33b8e99dca17b018abbdebf7e721483e6ba330d7c436daef246`.
- `verishift-python:phase8a-41b831c`:
  `sha256:b0659d7a8a77c39ea5b5dcf146d9e3e84143b07676b1e7c6f82f85f956b50afc`.

Base tags/apt packages are mutable; those image IDs identify this observed build.

## Exact PowerShell setup and build commands

Run from any directory. The detached worktree already exists after this validation.
Do not reset or overwrite an existing checkout.

```powershell
$taskRoot = 'C:\Users\Luzain Sara\Documents\VeriShift'
$taskCheckout = Join-Path $taskRoot '.integration\sandbox-41b831c'
$taskPython = Join-Path $taskRoot '.integration\sandbox-venv311\Scripts\python.exe'
$taskDocker = Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\resources\bin\docker.exe'
$taskArtifacts = Join-Path $taskRoot '.integration\phase8a-artifacts'
$env:DOCKER_CONTEXT = 'desktop-linux'
$env:PATH = (Split-Path -Parent $taskDocker) + ';' + $env:PATH

# Fresh checkout only; already created for this run:
# git -C $taskRoot worktree add --detach $taskCheckout 41b831cd691041044ad442172ccb74afc21c4d6c

& $taskDocker version
if ($LASTEXITCODE -ne 0) { throw 'Docker client/server unavailable' }
& $taskDocker info --format '{{.ServerVersion}} {{.OSType}} {{.Architecture}}'
if ($LASTEXITCODE -ne 0) { throw 'Docker daemon unavailable' }

& $taskDocker build --tag verishift-cobol:phase8a-41b831c (Join-Path $taskCheckout 'sandbox\cobol')
if ($LASTEXITCODE -ne 0) { throw 'COBOL build failed' }
& $taskDocker build --tag verishift-python:phase8a-41b831c (Join-Path $taskCheckout 'sandbox\python')
if ($LASTEXITCODE -ne 0) { throw 'Python build failed' }

# Fresh environment only; already created for this run:
# & (Join-Path $taskRoot '.integration\venv311\Scripts\python.exe') -m venv (Join-Path $taskRoot '.integration\sandbox-venv311')
& $taskPython -m pip install -r (Join-Path $taskCheckout 'backend\requirements.txt') -c (Join-Path $taskRoot 'backend\requirements-foundation.txt')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
```

The isolated environment resolves fastapi 0.168.0, pydantic 2.14.4, pydantic-settings 2.16.4,
pytest 9.2.0 and httpx 0.29.0. pip check passed. The full resolved package lock is saved locally.

## Exact nine-test command and mandatory zero-skip gate

Continue in the same PowerShell session:

```powershell
$env:VERISHIFT_DOCKER_BIN = $taskDocker
$env:VERISHIFT_COBOL_IMAGE = 'verishift-cobol:phase8a-41b831c'
$env:VERISHIFT_PYTHON_IMAGE = 'verishift-python:phase8a-41b831c'
$env:PYTHONPATH = Join-Path $taskCheckout 'backend'
$env:TEMP = Join-Path $taskArtifacts 'temp'
$env:TMP = $env:TEMP
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
$taskConfig = Join-Path $taskRoot '.integration\phase8a-pytest.ini'
Set-Content -LiteralPath $taskConfig -Value "[pytest]`npythonpath = sandbox-41b831c/backend`n" -Encoding ascii
$taskXml = Join-Path $taskArtifacts 'real-docker.xml'

@'
import os, subprocess
from pathlib import Path
from app.executor import sandbox
assert Path(sandbox.__file__).resolve().is_relative_to(Path(os.environ['PYTHONPATH']).resolve())
assert sandbox.DEFAULT_RUNNER is subprocess.run
assert sandbox.docker_available()[0], 'Docker unreachable; refusing skipped validation'
'@ | & $taskPython -
if ($LASTEXITCODE -ne 0) { throw 'Docker test preflight failed' }

& $taskPython -m pytest -c $taskConfig --rootdir $taskCheckout --strict-markers -q -rs -m real_docker (Join-Path $taskCheckout 'backend\tests\test_docker_integration.py') --basetemp (Join-Path $taskArtifacts 'pytest-tmp') --junitxml $taskXml
$taskPytestExit = $LASTEXITCODE

# pytest alone can succeed with skips. Require all nine actual passes.
@'
import sys
import xml.etree.ElementTree as ET
cases = ET.parse(sys.argv[1]).findall('.//testcase')
assert len(cases) == 9, 'Expected nine real Docker tests'
assert len({c.attrib['name'] for c in cases}) == 9
assert not any(c.find(k) is not None for c in cases for k in ('skipped','failure','error')), 'Skipped/failed tests are not validation'
print('9 passed; zero skipped/failed/error')
'@ | & $taskPython - $taskXml
if ($LASTEXITCODE -ne 0 -or $taskPytestExit -ne 0) { throw 'Real Docker validation failed' }
```

The actual gate additionally checked names against the pinned module's nine test definitions.
Explicit -c and PYTHONPATH prevent the parent repository's pytest.ini from selecting the wrong backend.
No pinned test or fixture was changed. Dedicated pytest/temp paths are disposable validation paths.

Required configuration: VERISHIFT_DOCKER_BIN, VERISHIFT_COBOL_IMAGE, VERISHIFT_PYTHON_IMAGE,
DOCKER_CONTEXT, plus explicit import/temp paths for this isolated setup. No Gemini variables or
.env loading are needed. Other VERISHIFT_* settings retain backend defaults: 256m/container,
one CPU, PID limit 64, 10-second case timeout, 60-second compile timeout, two slots, bounded output.

Markers registered by backend/tests/conftest.py: real_docker, mock_docker, no_docker.
The real module has an availability skipif; both preflight and zero-skip postcheck are required.

## Actual coverage and cleanup

| Existing test | Result |
|---|---|
| test_cobol_hello | PASS: compiler, source mount, stdin/stdout |
| test_python_hello | PASS: Python source mount, stdin/stdout |
| test_python_no_network | PASS: network attempt fails with network=none |
| test_python_timeout | PASS: isolated host deadline classification |
| test_stdout_flood_is_bounded_and_flagged | PASS: capture bound and truncation flag |
| test_output_file_written_and_bounded | PASS: nonroot writable mount, collection and cap |
| test_batch_cobol_compiles_once_and_runs_cases | PASS: compile step and both case results |
| test_batch_case_timeout | PASS: batch per-case deadline |
| test_root_filesystem_is_read_only_and_user_is_not_root | PASS: read-only root and actual UID 10001 |

After completion: **zero new leftover verishift-* containers** and **zero verishift-* sandbox temp
directories**. No global prune or deletion of unrelated containers/images occurred. Images and the
clean detached worktree are retained. One non-failing Starlette TestClient/httpx deprecation warning
was emitted; no unrelated package migration was attempted.

Ignored local evidence:

- .integration/phase8a-artifacts/real-docker.xml: raw JUnit result.
- .integration/phase8a-artifacts/result.json: selected daemon/image metadata, names and cleanup.
- .integration/phase8a-artifacts/requirements.lock: resolved test dependencies.
- .integration/phase8a-artifacts/require_nine_passes.py: exact-name/zero-skip validation gate.

## Remaining boundaries

Docker installation, daemon access, image builds and these nine Windows/Desktop tests are no longer
blockers. Native Linux-host compatibility and exhaustive sandbox security are not established.
Writable /work bind-mount disk growth remains OPEN. Broader mock security/full-backend regression
and combined core-adapter/hook integration are separate checks; their prior counts were not rerun
or combined here. Windows mount success must not be generalized to Linux directories with other modes.

The genuine Gemini smoke retained no candidate source. These tests exercise trusted hello/probe
programs, not the loan modernization's runtime behavior. Production adapters/triggers, job claims,
candidate/witness retention and end-to-end modernization remain work. No Gemini quota was used,
no arbitrary generated program ran on the host, and no teammate or core implementation was changed.


Provenance clarification: git rev-parse HEAD returns the full 40-character commit ending c. The
owner-supplied 39-character value is a matching Git prefix. Original Windows XML case durations
and current inventory recheck are extracted in PHASE_8A_COMPLETION.md; no tests were rerun to obtain
them. The original raw after-list was not saved; the saved difference and later raw recheck are
both empty, with this distinction retained rather than inventing an old artifact.
