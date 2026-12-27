# VeriShift Execution Security

> **Validation status (2026-12-12, infrastructure freeze):** this design has **not** been validated against a real Docker daemon.
> Docker was not available on the development machine. Every passing executor test uses a **fake** `docker` runner.
> Those tests prove the host-side logic: the command flags, the limits, cleanup ordering, and how results are labelled.
> They do **not** prove that the container restrictions work. The real-Docker tests in
> `backend/tests/test_docker_integration.py` (9 tests) were **skipped**. Treat the controls below as *designed*, not *verified*,
> until those tests pass.

## Trust model
- Untrusted: the COBOL source, the generated Python, mutants, uploaded files, and test-case inputs.
- Trusted: the backend process. It holds the Gemini key in its own environment and launches containers through the `docker` CLI.
- Untrusted code is **never** executed on the host. The only entry points are `sandbox.run_case`, `run_cases` and `run_batch`.

## Container restrictions (`build_docker_cmd`, identical in isolated and batch mode)
| Flag | Purpose |
|---|---|
| `--rm`, a unique `--name verishift-<hex>` | throwaway container; the name lets the backend stop it |
| `--network none` | no network access, so no exfiltration and no Gemini calls |
| `--cap-drop ALL` | no Linux capabilities |
| `--security-opt no-new-privileges` | no privilege escalation through setuid |
| `--read-only` | read-only root filesystem |
| `--tmpfs /tmp:rw,exec,size=64m` | the only scratch space (compiled program, buffered stderr), limited to 64 MB |
| `--memory 256m --memory-swap 256m` | memory limit with no extra swap |
| `--cpus 1` | CPU limit |
| `--pids-limit 64` | stops fork bombs |
| `--user 10001:10001` | non-root user (images also create the `runner` user with that UID) |
| `--tmpfs /work:rw,size=…,nr_inodes=…` | the program's working folder: memory-backed, limited in size and file count |
| `-v <tempdir>:/in:ro` | the case's input files, copied into `/work` before the program starts. The source is mounted read-only at `/src`; in COBOL batch mode the compiled program is mounted read-only at `/build`. Only the COBOL compile step writes to the host (`/build`) |
| `--log-driver none` | Docker keeps no copy of the output on disk |
| no `-e` / `--env` | **no host environment variables enter the container, so no API keys** |

Images (`sandbox/*/Dockerfile`):
- `debian:bookworm-slim` with `gnucobol` installed.
- `python:3.12-slim` with only the standard library.

Python runs as `python -I -S`, so it ignores the user site directory and environment variables, and skips `site`.

## Limits (`backend/app/config.py`; override with `VERISHIFT_*` environment variables)
| Setting | Default | Enforced where |
|---|---|---|
| `timeout_seconds` | 10 s per case | Both modes: the host `subprocess` times out, then the container is stopped. An in-container `timeout`, 5 s longer, is only a safety net. |
| `compile_timeout_seconds` | 60 s | batch-mode COBOL compile |
| `max_output_bytes` | 1 000 000 | stdout, stderr, the compiler output and *each* output file |
| `work_dir_bytes`, `work_dir_inodes` | 32 MB, 1024 | `/work` tmpfs; counts toward `--memory`. Larger input files give `infra_error` |
| `max_output_files` | 16 | declared `output_files` per case; more gives `infra_error` before Docker runs |
| `max_output_files_total_bytes` | 4 000 000 | total across one case's output files |
| `max_concurrent_containers` | 2 | process-wide semaphore |
| `container_queue_timeout_seconds` | 30 s | waiting for a slot; past that gives `infra_error` "no free sandbox slot" |
| `max_request_seconds` | 600 s | worst-case duration of one `/api/execute`; past that gives 422 |
| `kill_timeout_seconds` | 10 s | each `docker kill` / `docker rm -f` attempt |
| request schema | source ≤ 500 000 chars, 1–500 cases, timeout ≤ 60 s | Pydantic |

### How output is bounded
- **Isolated mode.** Output is limited inside the container, so the backend never buffers more than the limit plus 1 byte per stream.
  - stdout goes through `| head -c LIMIT+1`. A program that keeps writing receives SIGPIPE, and its result is marked `truncated`.
  - stderr and compiler errors are written to the size-limited `/tmp` first, then passed through `head -c`.
- **Batch mode.** Each case's output is limited in the same way as in isolated mode.
- **Around the wrapper.** The program shares a user with the wrapper and can write to its streams directly, so the
  backend also bounds what it keeps of each stream and drops the rest.
- **Output files** come back on stderr after the program ends and leftover processes are killed, then are read with a
  fixed byte limit (`f.read(limit+1)`). A missing or incomplete transfer is an `infra_error`, never "not written".
  The per-case total is enforced across files in the order they were declared. A file over the limit is cut short; once the budget is used up, later files come back empty. Either way the result is marked `truncated`.
- **Truncation can never count as a pass.** `CaseComparison` refuses `verdict: "match"` when either side is truncated, timed out,
  failed to compile, hit an infrastructure error, or the two sides have different statuses. The `truncated` verdict exists for this case.

### Timeouts and cleanup
- The caller of `_run_in_slot` **holds the concurrency slot until a timed-out container has been stopped**.
  It runs `docker kill`, and if that fails or hangs, `docker rm -f`. Cleanup errors are caught and never hide the original result.
- In batch mode the compile and each case have their own deadline. A case that times out stops only its own container; later cases still run.
- The per-execution temp directory comes from `_workdir()` and is always removed, including on a timeout or an unexpected exception
  (both tested). If removal fails (for example a Windows file lock), it is **logged** as a warning, never silently ignored.
- File names in `files` and `output_files` must be plain names; absolute paths and `..` are rejected before Docker runs.
  Batch case directories use server-generated names (`c00000`, ...).

## Isolated vs batch
- **Isolated** (the default) gives every test case a fresh container.
- **Batch:** Batch mode compiles COBOL once, then executes each test case in its own isolated container.
  The containers use the same flags as isolated mode. It saves compile time for COBOL; for Python there is nothing to compile, so it is not faster.
  Each mutant should still get its own batch.

## Residual risks and open items
1. **Not observed on real Docker:** the in-container `timeout` safety net and the retry (simulated failures only). The
   size-limited workspace has not been run on a Linux host.
2. **Workspace limit.** A full `/work` marks the result `truncated`, which can never be a match. A program that fills
   it and then deletes files is not detected. The COBOL build folder is still a host mount; the compiled file is
   bounded by the 64 MB `/tmp` it is produced in.
3. A COBOL compile in **isolated** mode counts against the per-case timeout.
4. Infrastructure failures are told apart from program failures by execution markers, not by exit codes or error text (both modes):
   - A unique start marker on stderr confirms that the container started execution. If it is missing, the program never ran: `infra_error`.
   - A finish marker confirms that the in-container script completed normally. The program's exit code is then preserved as it is, even if it is 125.
   - If only the finish marker is missing, Docker availability is checked directly (`docker info`): unavailable means `infra_error`, otherwise it is a program failure.
   - Remaining gap: if Docker restarts mid-run and is available again before that check, the result can still look like a program failure.
   - Reaching the host deadline is `timeout` only when the program was confirmed launched on a first attempt, and `infra_error` otherwise.
5. `docker` must be on PATH for the backend user. Anyone who can reach the Docker daemon has root-equivalent access to the host,
   so the backend itself must not be exposed beyond localhost. CORS currently allows only `http://localhost:5173`, and by default the API has **no authentication** (it then answers loopback requests only; an optional shared
   `VERISHIFT_API_TOKEN` exists, see [v2/API_V2.md](v2/API_V2.md)).
6. The concurrency semaphore is per process. Running several uvicorn workers multiplies the limit.

## Image identity and versions
Each request resolves the image tag to its `sha256:` ID and runs that ID with `--pull never`; if the ID cannot be read,
nothing runs. The compiler or interpreter version is read once per image ID, in a container of ours with the same
restrictions and no program or input. It is recorded as `null` if it cannot be read. An ID identifies the local image;
it does not make the image rebuildable, since the Dockerfiles do not pin their base images or packages.

## Retry
A `docker run` is repeated at most once, in a new container, only when all of these hold: it exited by itself with
code 125, no start marker appeared, the message is a known passing daemon error, and `docker ps -a` confirms the
container is gone. Both attempts share one time limit; a retry that overruns is `infra_error`, not `timeout`. Timeouts,
compile errors, program errors and mismatches are never retried. A result's `attempts` is 2 when it depended on a retried container (its own, or the shared COBOL compile). The reason
is in the backend log. A compile that succeeded on retry is visible only through the cases' `attempts`.

## Verifying on a machine with Docker
```sh
sh sandbox/build.sh
cd backend && .venv/Scripts/python -m pytest -q -rs tests/test_docker_integration.py
```
The 9 tests cover: COBOL and Python hello programs, network blocked, timeout, stdout flood limited and flagged, an oversized output file cut short,
batch compiles once, batch per-case timeout, read-only root filesystem, and the non-root UID.
