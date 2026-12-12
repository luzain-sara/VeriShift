"""Docker sandbox executor.

Untrusted code (COBOL or generated Python) is NEVER run on the host. Each
test case runs in a fresh container with: no network, dropped capabilities,
no-new-privileges, read-only root FS, memory/CPU/pid limits, non-root user,
and a wall-clock timeout after which the container is killed.
No environment variables from the host are passed in (so no API keys).
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import tempfile
import time
import uuid
from pathlib import Path, PurePosixPath
from contextlib import contextmanager
from typing import Callable

from pydantic import BaseModel

from ..config import settings
from ..schemas import CompileResult, ExecResult, ExecStatus, Language, TestCase

log = logging.getLogger("verishift.sandbox")


@contextmanager
def _workdir():
    """Per-execution temp directory, always removed afterwards. A cleanup failure is
    logged (never silently ignored) but does not discard an already-computed result."""
    path = Path(tempfile.mkdtemp(prefix="verishift-"))
    try:
        yield path
    finally:
        shutil.rmtree(path, onerror=lambda f, p, e: log.warning("cleanup failed for %s: %s", p, e[1]))
        if path.exists():
            log.warning("temporary sandbox directory left behind: %s", path)


# Injected for tests: signature mirrors subprocess.run.
Runner = Callable[..., subprocess.CompletedProcess]

COMPILE_FAIL_EXIT = 97  # sentinel exit code from the COBOL wrapper script

# Shell scripts run INSIDE the container (isolated mode).
# Output is bounded INSIDE the container so the host never buffers more than
# max_output_bytes + 1 per stream: stdout goes through `head -c` (a program that
# keeps writing gets SIGPIPE), stderr goes to the size-limited /tmp tmpfs first.
_ISOLATED_TEMPLATE = (
    "{prepare}"
    "cd /work; "
    "{{ {run} 2>/tmp/e; echo $? > /tmp/rc; }} | head -c {lim}; "
    "head -c {lim} /tmp/e >&2; "
    "exit \"$(cat /tmp/rc 2>/dev/null || echo 1)\""
)
_ISOLATED_PREPARE = {
    Language.cobol: (
        "cobc -x -free -o /tmp/prog /work/program.cbl 2>/tmp/cerr "
        "|| cobc -x -o /tmp/prog /work/program.cbl 2>/tmp/cerr "
        "|| {{ head -c {lim} /tmp/cerr >&2; exit " + str(COMPILE_FAIL_EXIT) + "; }}; "
    ),
    Language.python: "",
}
_ISOLATED_RUN = {Language.cobol: "/tmp/prog", Language.python: "python -I -S program.py"}


def build_isolated_script(language: Language) -> str:
    lim = int(settings.max_output_bytes) + 1
    prepare = _ISOLATED_PREPARE[language].format(lim=lim)
    return _ISOLATED_TEMPLATE.format(prepare=prepare, run=_ISOLATED_RUN[language], lim=lim)


_SOURCE_NAME = {Language.cobol: "program.cbl", Language.python: "program.py"}


def _safe_name(name: str) -> str:
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or len(p.parts) != 1 or not p.name:
        raise ValueError(f"unsafe file name: {name!r}")
    return p.name


def _trunc(b: bytes) -> str:
    return b[: settings.max_output_bytes].decode("utf-8", errors="replace")


def _cap(b: bytes) -> tuple[str, bool]:
    """Decode up to max_output_bytes; report whether anything was cut off."""
    return _trunc(b), len(b) > settings.max_output_bytes


def _read_capped(path: Path, limit: int) -> tuple[str, bool]:
    """Read at most `limit` bytes (never the whole file); report truncation."""
    with open(path, "rb") as f:
        data = f.read(max(0, limit) + 1)
    return data[:limit].decode("utf-8", errors="replace"), len(data) > limit


def _collect_outputs(directory: Path, outs: list[str]) -> tuple[dict[str, str], bool]:
    """Read declared output files with a per-file AND an aggregate byte limit."""
    budget = settings.max_output_files_total_bytes
    files, truncated = {}, False
    for o in outs:
        p = directory / o
        if not p.is_file():
            continue
        limit = min(settings.max_output_bytes, budget)
        files[o], t = _read_capped(p, limit)
        budget -= len(files[o].encode("utf-8", errors="replace")) if not t else limit
        budget = max(0, budget)
        truncated = truncated or t
    return files, truncated


def _check_case_limits(case: TestCase) -> None:
    if len(case.output_files) > settings.max_output_files:
        raise ValueError(f"test case {case.id!r} declares {len(case.output_files)} output files; "
                         f"limit is {settings.max_output_files}")


def _stop_container(runner: Runner, name: str) -> bool:
    """Kill a timed-out container; fall back to `docker rm -f`. Never raises."""
    for cmd in ([settings.docker_bin, "kill", name], [settings.docker_bin, "rm", "-f", name]):
        try:
            r = runner(cmd, capture_output=True, timeout=settings.kill_timeout_seconds)
            if r.returncode == 0:
                return True
        except Exception:  # noqa: BLE001 - cleanup must not mask the original outcome
            pass
    return False


# The real runner. Tests may monkeypatch DEFAULT_RUNNER with a fake; any
# runner other than the real subprocess.run is reported as execution_mode="mock".
DEFAULT_RUNNER: Runner = subprocess.run


def _resolve(runner: Runner | None) -> tuple[Runner, str]:
    r = runner or DEFAULT_RUNNER
    return r, ("docker" if r is subprocess.run else "mock")


# Limits how many sandbox containers run at once across all requests.
_container_slots = threading.BoundedSemaphore(max(1, settings.max_concurrent_containers))


class SandboxBusy(Exception):
    pass


class _slot:
    def __enter__(self):
        if not _container_slots.acquire(timeout=settings.container_queue_timeout_seconds):
            raise SandboxBusy("no free sandbox slot within queue timeout")

    def __exit__(self, *exc):
        _container_slots.release()


def _run_container(runner: Runner, cmd: list[str], name: str, stdin: bytes, timeout: float):
    """Run one container while holding a concurrency slot. On timeout the container is
    stopped BEFORE the slot is released, then TimeoutExpired is re-raised."""
    with _slot():
        try:
            return runner(cmd, input=stdin, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            _stop_container(runner, name)
            raise


def estimate_seconds(mode: str, n_cases: int, timeout: float | None) -> float:
    """Worst-case wall-clock duration of one execute request (used for request limits)."""
    t = timeout or settings.timeout_seconds
    if mode == "batch":
        return settings.compile_timeout_seconds + n_cases * t + 10
    return n_cases * t


def docker_available(runner: Runner = subprocess.run) -> tuple[bool, str]:
    if shutil.which(settings.docker_bin) is None and runner is subprocess.run:
        return False, f"'{settings.docker_bin}' not found on PATH"
    try:
        r = runner([settings.docker_bin, "info", "--format", "{{.ServerVersion}}"],
                   capture_output=True, timeout=10)
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    if r.returncode != 0:
        return False, _trunc(r.stderr).strip() or "docker daemon not reachable"
    return True, _trunc(r.stdout).strip()


def build_docker_cmd(language: Language, workdir: Path, name: str) -> list[str]:
    image = settings.cobol_image if language == Language.cobol else settings.python_image
    return [
        settings.docker_bin, "run", "--rm", "-i",
        "--name", name,
        "--network", "none",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--read-only",
        "--tmpfs", "/tmp:rw,exec,size=64m",
        "--memory", settings.memory_limit,
        "--memory-swap", settings.memory_limit,
        "--cpus", settings.cpu_limit,
        "--pids-limit", str(settings.pids_limit),
        "--user", "10001:10001",
        "-v", f"{workdir.resolve()}:/work:rw",
        image, "sh", "-c", build_isolated_script(language),
    ]


def run_case(language: Language, source: str, case: TestCase,
             timeout: float | None = None, runner: Runner | None = None) -> ExecResult:
    """ISOLATED mode: one fresh container for this single test case."""
    runner, mode = _resolve(runner)
    timeout = timeout or settings.timeout_seconds
    try:
        _check_case_limits(case)
        files = {_safe_name(k): v for k, v in case.files.items()}
        outs = [_safe_name(o) for o in case.output_files]
    except ValueError as e:
        return ExecResult(test_case_id=case.id, status=ExecStatus.infra_error, stderr=str(e),
                          execution_mode=mode)

    name = f"verishift-{uuid.uuid4().hex[:12]}"
    with _workdir() as work:
        (work / _SOURCE_NAME[language]).write_text(source, encoding="utf-8", newline="\n")
        for fname, content in files.items():
            (work / fname).write_text(content, encoding="utf-8", newline="\n")
        cmd = build_docker_cmd(language, work, name)
        start = time.monotonic()
        try:
            proc = _run_container(runner, cmd, name, case.stdin.encode("utf-8"), timeout)
        except SandboxBusy as e:
            return ExecResult(test_case_id=case.id, status=ExecStatus.infra_error,
                              stderr=str(e), execution_mode=mode)
        except subprocess.TimeoutExpired as e:
            out, t1 = _cap(e.stdout or b"")
            err, t2 = _cap(e.stderr or b"")
            return ExecResult(test_case_id=case.id, status=ExecStatus.timeout,
                              stdout=out, stderr=err, truncated=t1 or t2, execution_mode=mode,
                              duration_ms=int((time.monotonic() - start) * 1000))
        except FileNotFoundError as e:
            return ExecResult(test_case_id=case.id, status=ExecStatus.infra_error,
                              stderr=f"docker not available: {e}", execution_mode=mode)
        dur = int((time.monotonic() - start) * 1000)
        stderr, t_err = _cap(proc.stderr)
        stdout, t_out = _cap(proc.stdout)
        truncated = t_err or t_out
        rc = proc.returncode
        if rc == 125 or "Unable to find image" in stderr or "Cannot connect to the Docker daemon" in stderr:
            status = ExecStatus.infra_error
        elif language == Language.cobol and rc == COMPILE_FAIL_EXIT:
            status = ExecStatus.compile_error
        elif rc == 0:
            status = ExecStatus.ok
        else:
            status = ExecStatus.runtime_error
        out_files, t_files = _collect_outputs(work, outs)
        truncated = truncated or t_files
        return ExecResult(test_case_id=case.id, status=status, exit_code=rc,
                          stdout=stdout, stderr=stderr, output_files=out_files,
                          duration_ms=dur, truncated=truncated, execution_mode=mode)


def run_cases(language: Language, source: str, cases: list[TestCase],
              timeout: float | None = None, runner: Runner | None = None) -> list[ExecResult]:
    """ISOLATED mode for many cases: one fresh container PER case. Default and strongest option."""
    return [run_case(language, source, c, timeout, runner) for c in cases]


# ---------------------------------------------------------------------------
# BATCH mode
#
# Compiles once and runs every case sequentially inside ONE container that has
# exactly the same restrictions as isolated mode (build_docker_cmd is reused).
# Each case gets its own fresh working directory, but cases DO share the
# container's /tmp and lifetime, so a case could leave state that a later
# case observes. Batch mode is therefore NOT equivalent to per-case container
# isolation. Use it for speed with deterministic programs (e.g. many test
# cases against one mutant); use isolated mode when strict separation matters.
# ---------------------------------------------------------------------------

TIMEOUT_RC = 124  # GNU coreutils `timeout` exit status when the time limit was hit

_BATCH_SCRIPT = r"""
set -u
MAX={max_bytes}; T={case_timeout}; CT={compile_timeout}
ms() {{ echo $(( $(date +%s%N) / 1000000 )); }}
{prepare}
for d in /work/cases/*/; do
  id=$(basename "$d")
  cd "$d"
  s=$(ms)
  timeout -s KILL "$T" {run} < /work/meta/$id/stdin > /tmp/o 2> /tmp/e
  rc=$?
  e=$(ms)
  head -c $((MAX+1)) /tmp/o > /work/meta/$id/stdout
  head -c $((MAX+1)) /tmp/e > /work/meta/$id/stderr
  rm -f /tmp/o /tmp/e
  echo "$rc $((e-s))" > /work/meta/$id/rc
done
"""
_COBOL_PREPARE = r"""s=$(ms)
timeout -s KILL "$CT" sh -c 'cobc -x -free -o /tmp/prog /work/program.cbl 2>/tmp/cerr || cobc -x -o /tmp/prog /work/program.cbl 2>/tmp/cerr'
crc=$?
e=$(ms)
head -c $((MAX+1)) /tmp/cerr > /work/meta/compile_err 2>/dev/null
echo "$crc $((e-s))" > /work/meta/compile_rc
[ "$crc" -eq 0 ] || exit 0"""
_PREPARE = {Language.cobol: _COBOL_PREPARE, Language.python: ":"}
_RUN = {Language.cobol: "/tmp/prog", Language.python: "python -I -S /work/program.py"}


class BatchResult(BaseModel):
    execution_mode: str
    compile: CompileResult
    results: list[ExecResult]


def _read_rc(path: Path) -> tuple[int, int] | None:
    try:
        rc, ms = path.read_text().split()
        return int(rc), int(ms)
    except (OSError, ValueError):
        return None


def build_batch_script(language: Language, case_timeout: float, compile_timeout: float) -> str:
    return _BATCH_SCRIPT.format(
        max_bytes=int(settings.max_output_bytes), case_timeout=float(case_timeout),
        compile_timeout=float(compile_timeout), prepare=_PREPARE[language], run=_RUN[language])


def run_batch(language: Language, source: str, cases: list[TestCase], *,
              case_timeout: float | None = None, compile_timeout: float | None = None,
              runner: Runner | None = None) -> BatchResult:
    """BATCH mode: compile once, run all cases in one restricted container. See note above."""
    runner, mode = _resolve(runner)
    case_timeout = case_timeout or settings.timeout_seconds
    compile_timeout = compile_timeout or settings.compile_timeout_seconds
    n = len(cases)

    def all_cases(status: ExecStatus, stderr: str = "") -> list[ExecResult]:
        return [ExecResult(test_case_id=c.id, status=status, stderr=stderr, execution_mode=mode)
                for c in cases]

    try:
        for c in cases:
            _check_case_limits(c)
        prepared = [({_safe_name(k): v for k, v in c.files.items()},
                     [_safe_name(o) for o in c.output_files]) for c in cases]
    except ValueError as e:
        return BatchResult(execution_mode=mode, compile=CompileResult(status="infra_error", stderr=str(e)),
                           results=all_cases(ExecStatus.infra_error, str(e)))

    name = f"verishift-{uuid.uuid4().hex[:12]}"
    with _workdir() as work:
        (work / _SOURCE_NAME[language]).write_text(source, encoding="utf-8", newline="\n")
        dirs = []
        for i, (c, (files, _)) in enumerate(zip(cases, prepared)):
            key = f"c{i:05d}"  # our own names; never user-controlled
            cdir, mdir = work / "cases" / key, work / "meta" / key
            cdir.mkdir(parents=True); mdir.mkdir(parents=True)
            (mdir / "stdin").write_text(c.stdin, encoding="utf-8", newline="\n")
            for fname, content in files.items():
                (cdir / fname).write_text(content, encoding="utf-8", newline="\n")
            dirs.append((cdir, mdir))
        (work / "meta").mkdir(exist_ok=True)

        cmd = build_docker_cmd(language, work, name)
        cmd[-1] = build_batch_script(language, case_timeout, compile_timeout)
        overall = compile_timeout + n * case_timeout + 10
        timed_out = False
        try:
            proc = _run_container(runner, cmd, name, b"", overall)
        except SandboxBusy as e:
            return BatchResult(execution_mode=mode, compile=CompileResult(status="infra_error", stderr=str(e)),
                               results=all_cases(ExecStatus.infra_error, str(e)))
        except FileNotFoundError as e:
            msg = f"docker not available: {e}"
            return BatchResult(execution_mode=mode, compile=CompileResult(status="infra_error", stderr=msg),
                               results=all_cases(ExecStatus.infra_error, msg))
        except subprocess.TimeoutExpired:
            proc, timed_out = None, True  # container already stopped by _run_container

        if proc is not None:
            derr = _trunc(proc.stderr)
            if proc.returncode == 125 or "Unable to find image" in derr                     or "Cannot connect to the Docker daemon" in derr:
                return BatchResult(execution_mode=mode,
                                   compile=CompileResult(status="infra_error", stderr=derr),
                                   results=all_cases(ExecStatus.infra_error, derr))

        # compile stage
        if language == Language.cobol:
            crc = _read_rc(work / "meta" / "compile_rc")
            cerr = _read_capped(work / "meta" / "compile_err", settings.max_output_bytes)[0] if (work / "meta" / "compile_err").is_file() else ""
            if crc is None:
                st = "timeout" if timed_out else "infra_error"
                return BatchResult(execution_mode=mode, compile=CompileResult(status=st, stderr=cerr),
                                   results=all_cases(ExecStatus.timeout if timed_out else ExecStatus.infra_error,
                                                     "container ended before compilation finished"))
            if crc[0] != 0:
                st = "timeout" if crc[0] == TIMEOUT_RC else "compile_error"
                comp = CompileResult(status=st, stderr=cerr, duration_ms=crc[1])
                return BatchResult(execution_mode=mode, compile=comp,
                                   results=all_cases(ExecStatus.compile_error if st == "compile_error"
                                                     else ExecStatus.timeout, cerr))
            comp = CompileResult(status="ok", stderr=cerr, duration_ms=crc[1])
        else:
            comp = CompileResult(status="not_applicable")

        results = []
        for c, (cdir, mdir), (_, outs) in zip(cases, dirs, prepared):
            rcd = _read_rc(mdir / "rc")
            if rcd is None:  # never ran / container killed mid-batch
                results.append(ExecResult(
                    test_case_id=c.id, execution_mode=mode,
                    status=ExecStatus.timeout if timed_out else ExecStatus.infra_error,
                    stderr="batch container ended before this case completed"))
                continue
            rc, dur = rcd
            lim = settings.max_output_bytes
            stdout, t1 = _read_capped(mdir / "stdout", lim) if (mdir / "stdout").is_file() else ("", False)
            stderr, t2 = _read_capped(mdir / "stderr", lim) if (mdir / "stderr").is_file() else ("", False)
            out_files, t3 = _collect_outputs(cdir, outs)
            truncated = t1 or t2 or t3
            status = (ExecStatus.timeout if rc == TIMEOUT_RC
                      else ExecStatus.ok if rc == 0 else ExecStatus.runtime_error)
            results.append(ExecResult(test_case_id=c.id, status=status, exit_code=rc, stdout=stdout,
                                      stderr=stderr, output_files=out_files, duration_ms=dur,
                                      truncated=truncated, execution_mode=mode))
        return BatchResult(execution_mode=mode, compile=comp, results=results)
