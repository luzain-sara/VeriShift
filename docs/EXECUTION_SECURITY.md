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
| `-v <tempdir>:/work:rw` | per-case host temp directory (inputs, outputs). The source is mounted read-only at `/src`; in COBOL batch mode the compiled program is mounted read-only at `/build` |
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
- **Output files** are read on the host with a fixed byte limit (`f.read(limit+1)`); a file is never read whole.
  The per-case total is enforced across files in the order they were declared. A file over the limit is cut short; once the budget is used up, later files come back empty. Either way the result is marked `truncated`.
- **Truncation can never count as a pass.** `CaseComparison` refuses `verdict: "match"` when either side is truncated, timed out,
  failed to compile, hit an infrastructure error, or the two sides have different statuses. The `truncated` verdict exists for this case.

### Timeouts and cleanup
- Containers run inside `_run_container`, which **holds the concurrency slot until a timed-out container has been stopped**.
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
1. **Not validated on real Docker.** None of the following has been observed working yet: the in-container `head -c` limits, the in-container `timeout` safety net,
   bind-mount write access for UID 10001 on Docker Desktop for Windows, `cobc` availability, and `date +%s%N`.
2. **Host disk exhaustion through `/work` (OPEN, not mitigated).** `/work` is a writable bind mount of a host temp directory.
   During its time limit a program can write files of any size there, for example `open('/work/x','wb')` in a loop.
   The output limits only restrict what the backend *reads back*; they do not stop disk *writes*.
   Docker's `--storage-opt size=` does not apply to bind mounts, and the 64 MB limit on `/tmp` does not cover `/work`.
   See "Disk-exhaustion mitigation (designed, not implemented)" below.
3. A COBOL compile in **isolated** mode counts against the per-case timeout.
4. Infrastructure failures are told apart from program failures by execution markers, not by exit codes or error text (both modes):
   - A unique start marker on stderr confirms that the container started execution. If it is missing, the program never ran: `infra_error`.
   - A finish marker confirms that the in-container script completed normally. The program's exit code is then preserved as it is, even if it is 125.
   - If only the finish marker is missing, Docker availability is checked directly (`docker info`): unavailable means `infra_error`, otherwise it is a program failure.
   - Remaining gap: if Docker restarts mid-run and is available again before that check, the result can still look like a program failure.
   - Reaching the host deadline is always reported as `timeout`, whichever markers are present.
5. `docker` must be on PATH for the backend user. Anyone who can reach the Docker daemon has root-equivalent access to the host,
   so the backend itself must not be exposed beyond localhost. CORS currently allows only `http://localhost:5173`, and by default the API has **no authentication** (it then answers loopback requests only; an optional shared
   `VERISHIFT_API_TOKEN` exists, see [v2/API_V2.md](v2/API_V2.md)).
6. The concurrency semaphore is per process. Running several uvicorn workers multiplies the limit.

## Disk-exhaustion mitigation (designed, not implemented)

**Status:** design only. Nothing below is in the code, and nothing has been tested. Until it is implemented and the real-Docker
tests pass, the risk above stays open. In the meantime, the per-case time limit (10 s) caps how much a program can write, and the temp
directory is deleted afterwards. That limits the damage but does not prevent a full disk.

**Design: remove the host bind mount entirely and move files through bounded stdin/stdout tar streams.**
1. Replace `-v <tmp>:/work:rw` with `--tmpfs /work:rw,exec,size=64m,uid=10001,gid=10001`.
   Every write the program makes then lands in size-limited container memory (and counts toward `--memory`). No host disk is involved.
2. Input: the host builds an in-memory tar of `program.*`, the input files and `meta/<case>/stdin`, and passes it to `docker run -i`
   as stdin. The script starts with `tar -x -C /work`. In isolated mode the program's stdin then comes from the extracted `stdin` file,
   not the container's stdin.
3. Output: the script redirects the program's stdout and stderr to files in `/work/meta/<case>/` (through `head -c`).
   For each declared output file it runs `head -c LIMIT+1 file > /work/out/<case>/<name>`.
   Finally it runs `tar -c -C /work meta out | head -c TOTAL_LIMIT`, so the container's own stdout is a single bounded tar stream.
4. The host reads at most `TOTAL_LIMIT` bytes (n_cases × (2 × max_output_bytes + max_output_files_total_bytes) + overhead), unpacks
   them with `tarfile` (plain names only; reject links and absolute paths) and builds the `ExecResult`s exactly as now.
5. Keep every existing flag. `--read-only` stays, because `/work` is now a tmpfs.

Effects: no untrusted writes reach the host filesystem; disk use is limited to tmpfs size × concurrent containers (64 MB × 2);
the Windows bind-mount and UID-permission questions go away; the function signatures of `run_case`, `run_cases` and `run_batch` stay the same.
Cost: a rewrite of both in-container scripts and the host packing and unpacking code, which is about one day of work.

**Tests required before calling it mitigated:**
- Mocked: tar packing, unpacking and limits; rejecting tar members with `..`, absolute paths or symlinks; a truncated tar handled as `truncated`.
- **Real Docker:**
  - A program writing 1 GB to `/work` ends with a write error or `runtime_error`, and the host temp usage does not grow.
  - Outputs and stdin still round-trip, and the 9 existing real-Docker tests still pass.

## Verifying on a machine with Docker
```sh
sh sandbox/build.sh
cd backend && .venv/Scripts/python -m pytest -q -rs tests/test_docker_integration.py
```
The 9 tests cover: COBOL and Python hello programs, network blocked, timeout, stdout flood limited and flagged, an oversized output file cut short,
batch compiles once, batch per-case timeout, read-only root filesystem, and the non-root UID.
