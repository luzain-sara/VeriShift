"""Docker sandbox executor.

Untrusted code (COBOL or generated Python) is NEVER run on the host. Each
test case runs in a fresh container with: no network, dropped capabilities,
no-new-privileges, read-only root FS, memory/CPU/pid limits, non-root user,
and a wall-clock timeout after which the container is killed.
No environment variables from the host are passed in (so no API keys).
"""
from __future__ import annotations

import codecs
import hashlib
import logging
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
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


# ---------------------------------------------------------------------------
# Writable folders on Linux
#
# The container runs as SANDBOX_UID, but the backend creates its folders as itself. On
# Linux the container could not write to them (Docker Desktop translates ownership, so
# Windows and macOS are unaffected). Each writable folder therefore gets an access-list
# entry for SANDBOX_UID only, and a default entry for the backend user, so the backend can
# still read and delete the ordinary files and subfolders the program creates. The
# folders sit inside a temporary parent only the backend user can open; no other host
# user can reach them. /src and /build stay read-only.
# ---------------------------------------------------------------------------

SANDBOX_UID = 10001
ACL_RUNNER: Callable[..., subprocess.CompletedProcess] = subprocess.run


class SandboxSetupError(Exception):
    """The backend could not prepare the sandbox; no program was run."""


def _acl_needed(mode: str) -> bool:
    return mode == "docker" and sys.platform.startswith("linux")


def _find_setfacl() -> str | None:
    return shutil.which("setfacl")


def _grant_writable(directory: Path, files: list[str]) -> None:
    """Let SANDBOX_UID write to `directory` and update or append to the input `files` in it.
    Links are never followed (-P), and a link among the targets is refused outright."""
    tool = _find_setfacl()
    if tool is None:
        raise SandboxSetupError(
            "the sandbox user could not be given write access to its work folder, so nothing was run: "
            "setfacl was not found. Install the 'acl' package on the backend host.")
    targets = [directory, *(directory / f for f in files)]
    if any(os.path.islink(t) for t in targets):
        raise SandboxSetupError("refusing to change access on a link in the work folder; nothing was run")
    steps = [["-P", "-m", f"u:{SANDBOX_UID}:rwx,d:u:{os.getuid()}:rwx", str(directory)]]
    if files:
        steps.append(["-P", "-m", f"u:{SANDBOX_UID}:rw", *map(str, targets[1:])])
    for args in steps:
        try:
            r = ACL_RUNNER([tool, *args], capture_output=True, timeout=settings.kill_timeout_seconds)
            detail = _trunc(r.stderr or b"").strip() or f"exit code {r.returncode}"
            failed = r.returncode != 0
        except Exception as e:  # noqa: BLE001 - reported as an infrastructure error below
            detail, failed = str(e) or type(e).__name__, True
        if failed:
            raise SandboxSetupError(
                "the sandbox user could not be given write access to its work folder, so nothing was run "
                f"(setfacl: {detail}). The filesystem may not support access lists.")


def _retry_read_only(root: Path):
    """rmtree error handler for Windows, where a program on a bind mount can leave entries marked
    read-only. Clears that attribute and retries, only for entries inside `root`. A symlink,
    junction or other reparse point is never changed or followed."""
    real_root = os.path.normcase(os.path.realpath(root))

    def handler(func, path, exc_info) -> None:
        error = exc_info[1]
        try:
            st = os.lstat(path)
            reparse = getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            # The parent is resolved, so a ".." or a junction on the way cannot lead outside.
            parent = os.path.normcase(os.path.realpath(os.path.dirname(os.path.abspath(path))))
            inside = (os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(root))
                      or parent == real_root or parent.startswith(real_root + os.sep))
            if func in (os.unlink, os.remove, os.rmdir) and inside and not reparse and not stat.S_ISLNK(st.st_mode):
                os.chmod(path, stat.S_IWRITE)
                func(path)
                return
        except OSError as e:
            error = e
        log.warning("cleanup failed for %s: %s", path, error)
    return handler


_CLEANUP_SCRIPT = "chmod -R u+rwX /work 2>/dev/null; find /work -mindepth 1 -delete"


class _Workspace:
    """A per-execution temp folder. Writable subfolders are registered through writable()."""

    def __init__(self, language: Language, runner: Runner, mode: str) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="verishift-"))
        self.language, self.runner, self.mode = language, runner, mode
        self.granted: list[Path] = []

    def writable(self, directory: Path, files: list[str] = ()) -> None:
        if _acl_needed(self.mode):
            _grant_writable(directory, list(files))
            self.granted.append(directory)

    def remove(self) -> None:
        """A cleanup failure is logged (never silently ignored) but does not discard an
        already-computed result. What the backend cannot delete (the program can lock its own
        files) is emptied by a container running as SANDBOX_UID, with the usual restrictions."""
        if os.name == "nt":
            shutil.rmtree(self.root, onerror=_retry_read_only(self.root))
        else:
            shutil.rmtree(self.root, ignore_errors=True)
        if self.root.exists():
            for d in self.granted:
                if d.exists():
                    self._empty_in_container(d)
            shutil.rmtree(self.root, onerror=lambda f, p, e: log.warning("cleanup failed for %s: %s", p, e[1]))
        if self.root.exists():
            log.warning("temporary sandbox directory left behind: %s", self.root)

    def _empty_in_container(self, directory: Path) -> None:
        name = f"verishift-{uuid.uuid4().hex[:12]}"
        cmd = build_docker_cmd(self.language, directory, name)
        cmd[-1] = _CLEANUP_SCRIPT
        try:  # no concurrency slot: a batch still holds its own while it cleans up
            proc = self.runner(cmd, input=b"", capture_output=True, timeout=settings.kill_timeout_seconds)
            if proc.returncode != 0:
                log.warning("cleanup container for %s failed: exit code %s", directory, proc.returncode)
        except Exception as e:  # noqa: BLE001
            _stop_container(self.runner, name)
            log.warning("cleanup container for %s failed: %s", directory, e)


@contextmanager
def _workdir(language: Language, runner: Runner, mode: str):
    ws = _Workspace(language, runner, mode)
    try:
        yield ws
    finally:
        ws.remove()


# Injected for tests: signature mirrors subprocess.run.
Runner = Callable[..., subprocess.CompletedProcess]

COMPILE_FAIL_EXIT = 97  # sentinel exit code from the COBOL wrapper script

# Shell scripts run INSIDE the container (both modes).
# Output is bounded INSIDE the container so the host never buffers more than
# max_output_bytes + 1 per stream: stdout goes through `head -c` (a program that
# keeps writing gets SIGPIPE), stderr goes to the size-limited /tmp tmpfs first.
_ISOLATED_TEMPLATE = (
    "{prepare}"
    "cd /work; "
    "{check} || exit 1; "  # nothing to launch: no marker
    "echo \"$m:program\" >&2; "  # $m is set by _guard_script
    "{{ {run} 2>/tmp/e; echo $? > /tmp/rc; }} | head -c {lim}; "
    "head -c {lim} /tmp/e >&2; "
    "exit \"$(cat /tmp/rc 2>/dev/null || echo 1)\""
)
_ISOLATED_PREPARE = {
    Language.cobol: (
        "cobc -x -free -o /tmp/prog /src/program.cbl 2>/tmp/cerr "
        "|| cobc -x -o /tmp/prog /src/program.cbl 2>/tmp/cerr "
        "|| {{ head -c {lim} /tmp/cerr >&2; exit " + str(COMPILE_FAIL_EXIT) + "; }}; "
    ),
    Language.python: "",
}
_ISOLATED_RUN = {Language.cobol: "/tmp/prog", Language.python: "python -I -S /src/program.py"}
_LAUNCHABLE = {Language.cobol: "[ -x /tmp/prog ]",
               Language.python: "command -v python >/dev/null && [ -r /src/program.py ]"}


def build_isolated_script(language: Language) -> str:
    lim = int(settings.max_output_bytes) + 1
    prepare = _ISOLATED_PREPARE[language].format(lim=lim)
    return _ISOLATED_TEMPLATE.format(prepare=prepare, check=_LAUNCHABLE[language], run=_ISOLATED_RUN[language],
                                     lim=lim)


# The in-container time limit is this much longer than the host deadline. It is only a
# safety net for when the backend dies; the host clock decides what counts as a timeout.
GUARD_GRACE_SECONDS = 5.0


def _guard_script(script: str, name: str, timeout: float, setup: str = "") -> str:
    """Wrap an in-container script with execution markers and a backstop time limit.

    "<name>:started" goes to stderr before any untrusted code runs. The program cannot
    take it back, so if it is missing nothing ran. The run script writes "<name>:program"
    immediately before it launches the program (after compiling, for COBOL), so "started"
    alone does not mean the program ran. "<name>:finished" is written when the script
    exits. The marker text never appears literally in the command, so a docker
    error message that quotes the command is not mistaken for a marker. `setup` runs
    before the started marker: if it fails, that is our failure, not the program's.

    `timeout` is PID 1, so the program cannot SIGKILL it, and everything left in the
    container dies when it exits."""
    marked = (f"{setup}m={name}; trap 'echo \"$m:finished\" >&2' EXIT; "
              f"echo \"$m:started\" >&2; {script}")
    return f"exec timeout -s KILL {timeout + GUARD_GRACE_SECONDS:.1f} sh -c {shlex.quote(marked)}"


def _split_markers(stderr: bytes, name: str) -> tuple[bool, bool, bytes]:
    """(started, finished, stderr of the script without markers)."""
    _, started, rest = stderr.partition(f"{name}:started\n".encode())
    if not started:
        return False, False, stderr
    # The genuine finished marker is the script's last output, so use the last one.
    body, finished, _ = rest.rpartition(f"{name}:finished\n".encode())
    return (True, True, body) if finished else (True, False, rest)


# What a result may claim. The ":program" marker shows that the launch line was reached with
# something to launch. It does not show that any of the program's own code then ran (a
# Python file that does not parse is one case; pipeline/review.py excludes it from coverage). Only a confirmed launch allows ok, runtime_error or
# timeout; everything else is infra_error (or compile_error), which counts as not executed.
# The reason is kept in stderr under one of these prefixes.
START_UNCONFIRMED = "[verishift] execution start not confirmed"
PROGRAM_NOT_STARTED = "[verishift] the program never started"


def _split_program(stderr: bytes, name: str) -> tuple[bool, bytes]:
    """(was the program launched, stderr without that marker). Takes _split_markers output.
    The first occurrence is genuine: it is written before the program exists."""
    before, marker, after = stderr.partition(f"{name}:program\n".encode())
    return (True, before + after) if marker else (False, stderr)


def _why(reason: str, stderr: bytes | str) -> str:
    """Our explanation first, then whatever Docker or the compiler said."""
    said = stderr if isinstance(stderr, str) else _trunc(stderr)
    return f"{reason}\n{said}" if said.strip() else reason


def _overrun(stderr: bytes, name: str, timeout: float) -> tuple[bool, str, bytes]:
    """The host deadline passed. (was the program launched, the reason if not, stderr without markers)."""
    started, _, body = _split_markers(stderr, name)
    if not started:
        return False, (f"{START_UNCONFIRMED}: docker did not report that the sandbox started within "
                       f"{timeout:g}s. Nothing is known to have run."), body
    launched, body = _split_program(body, name)
    return launched, ("" if launched else
                      f"{PROGRAM_NOT_STARTED}: the sandbox started, but the {timeout:g}s case time limit ran out "
                      "before the program was launched (for COBOL this includes compiling)."), body


_SOURCE_NAME = {Language.cobol: "program.cbl", Language.python: "program.py"}


# Characters that are path syntax on Linux or Windows ("/", "\\", ":" for drives and
# alternate data streams), invalid in Windows names, or control characters (incl. NUL).
_BAD_NAME_CHARS = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
# Windows opens a device for these names, with or without an extension ("NUL.txt").
_WINDOWS_DEVICE = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[0-9\u00b9\u00b2\u00b3])", re.IGNORECASE)
_RESERVED_NAMES = {n.casefold() for n in _SOURCE_NAME.values()}


def _safe_name(name: str) -> str:
    """Accept only plain file names that are safe on Linux AND Windows hosts."""
    p = PurePosixPath(name)
    if (p.is_absolute() or ".." in p.parts or len(p.parts) != 1 or not p.name
            or _BAD_NAME_CHARS.search(name)
            or name[-1] in ". "  # Windows drops these: "program.py." would open program.py
            or _WINDOWS_DEVICE.fullmatch(name.split(".")[0].rstrip(" "))):
        raise ValueError(f"unsafe file name: {name!r}")
    if name.casefold() in _RESERVED_NAMES:
        raise ValueError(f"reserved file name: {name!r}")
    return p.name


def _trunc(b: bytes) -> str:
    return b[: settings.max_output_bytes].decode("utf-8", errors="replace")


def _note_undecoded(data: bytes, truncated: bool, channel: str, undecoded: dict[str, str]) -> None:
    """Decoding for display replaces invalid bytes, so different output can look identical. Record the
    identity of the raw bytes whenever the text does not preserve it."""
    try:  # a character split by the size limit is not invalid output
        codecs.getincrementaldecoder("utf-8")().decode(data, final=not truncated)
    except UnicodeDecodeError:
        undecoded[channel] = hashlib.sha256(data).hexdigest()


def _cap(b: bytes, channel: str, undecoded: dict[str, str]) -> tuple[str, bool]:
    """Decode up to max_output_bytes; report whether anything was cut off."""
    truncated = len(b) > settings.max_output_bytes
    _note_undecoded(b[: settings.max_output_bytes], truncated, channel, undecoded)
    return _trunc(b), truncated


def _is_plain_file(st: os.stat_result) -> bool:
    """Regular file, and not a Windows reparse point (symlink, junction, WSL link)."""
    reparse = getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return stat.S_ISREG(st.st_mode) and not reparse


class OutputUnreadable(Exception):
    """A declared output file exists but was not read. Reported, never treated as unwritten."""


def _read_output(directory: Path, name: str, limit: int,
                 undecoded: dict[str, str] | None = None) -> tuple[str, bool] | None:
    """Read at most `limit` bytes of directory/name; report truncation. Returns None when
    the file does not exist, and raises OutputUnreadable when it exists but is unsafe or
    unreadable. `directory` was writable by untrusted code, so links are never followed
    and special files (FIFOs, devices) are never opened for reading."""
    path = directory / name
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise OutputUnreadable(f"{e.strerror or e}") from None
    try:
        if not _is_plain_file(before) or path.resolve(strict=True).parent != directory.resolve(strict=True):
            raise OutputUnreadable("not a regular file inside the work folder")
        flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0)
                 | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(os.open(path, flags), "rb") as f:
            opened = os.fstat(f.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise OutputUnreadable("it changed while being read")
            data = f.read(max(0, limit) + 1)
    except OSError as e:
        raise OutputUnreadable(f"{e.strerror or e}") from None
    except RuntimeError as e:  # e.g. a symlink loop while resolving
        raise OutputUnreadable(str(e)) from None
    truncated = len(data) > limit
    if undecoded is not None:
        _note_undecoded(data[:limit], truncated, f"file:{name}", undecoded)
    return data[:limit].decode("utf-8", errors="replace"), truncated


def _collect_outputs(directory: Path, outs: list[str],
                     undecoded: dict[str, str] | None = None) -> tuple[dict[str, str], bool, list[str]]:
    """Read declared output files with a per-file AND an aggregate byte limit. Also returns
    a message for each declared file that exists but could not be read."""
    budget = settings.max_output_files_total_bytes
    files, truncated, problems = {}, False, []
    for o in outs:
        limit = min(settings.max_output_bytes, budget)
        try:
            read = _read_output(directory, o, limit, undecoded)
        except OutputUnreadable as e:
            log.warning("output file %r not read: %s", o, e)
            problems.append(f"declared output file {o!r} exists but could not be read: {e}")
            continue
        if read is None:
            continue
        files[o], t = read
        budget -= len(files[o].encode("utf-8", errors="replace")) if not t else limit
        budget = max(0, budget)
        truncated = truncated or t
    return files, truncated, problems


def _with_problems(status: ExecStatus, stderr: str, problems: list[str]) -> tuple[ExecStatus, str]:
    """An output that exists but could not be read makes the result incomplete."""
    if not problems:
        return status, stderr
    note = "\n".join(f"[verishift] {p}" for p in problems)
    return ExecStatus.infra_error, f"{stderr}\n{note}" if stderr else note


def _check_case_limits(case: TestCase) -> None:
    if len(case.output_files) > settings.max_output_files:
        raise ValueError(f"test case {case.id!r} declares {len(case.output_files)} output files; "
                         f"limit is {settings.max_output_files}")


def _stop_container(runner: Runner, name: str) -> bool:
    """Kill a container (`--rm` then removes it); fall back to `docker rm -f`. Failures
    are logged. Never raises."""
    for action in (["kill"], ["rm", "-f"]):
        try:
            r = runner([settings.docker_bin, *action, name], capture_output=True,
                       timeout=settings.kill_timeout_seconds)
            if r.returncode == 0:
                return True
            reason = _trunc(r.stderr or b"").strip() or f"exit code {r.returncode}"
        except Exception as e:  # noqa: BLE001 - cleanup must not mask the original outcome
            reason = str(e) or type(e).__name__
        log.warning("docker %s failed for container %s: %s", action[0], name, reason)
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
        return _run_in_slot(runner, cmd, name, stdin, timeout)


def _run_in_slot(runner: Runner, cmd: list[str], name: str, stdin: bytes, timeout: float):
    """_run_container for callers that already hold a concurrency slot. The container is
    stopped unless it is known to have finished: the docker CLI can time out, fail or be
    interrupted while the container itself keeps running."""
    try:
        proc = runner(cmd, input=stdin, capture_output=True, timeout=timeout)
    except FileNotFoundError:  # no docker binary, so no container
        raise
    except BaseException:
        _stop_container(runner, name)
        raise
    if not _split_markers(proc.stderr or b"", name)[1]:
        _stop_container(runner, name)
    return proc


def _read_outcome(runner: Runner, proc: subprocess.CompletedProcess, name: str) -> tuple[bool, bytes]:
    """(did Docker fail, stderr without markers) for a completed `docker run`.

    Neither the exit code nor the stderr text decides this, because a program controls
    both. Without the finished marker the program may have killed its own wrapper, or
    Docker may have gone away mid-run, so the daemon itself is asked."""
    started, finished, stderr = _split_markers(proc.stderr or b"", name)
    if not started:
        failed, why = True, "before the program started"
    elif not finished:
        failed, why = not docker_available(runner)[0], "while the program was running"
    else:
        failed = False
    if failed and not stderr.strip():
        stderr = f"docker failed {why} (exit code {proc.returncode})".encode()
    return failed, stderr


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


def _with_ro_mount(cmd: list[str], host_dir: Path, target: str) -> list[str]:
    """Add a read-only bind mount to a build_docker_cmd() command."""
    i = len(cmd) - 4  # the command always ends with: image, "sh", "-c", script
    return [*cmd[:i], "-v", f"{host_dir.resolve()}:{target}:ro", *cmd[i:]]


def _write_source(root: Path, language: Language, source: str) -> Path:
    """Put the program in its own directory. It is mounted read-only at /src, apart from
    the writable /work, so neither the program nor a test-case file can replace it."""
    src = root / "src"
    src.mkdir()
    (src / _SOURCE_NAME[language]).write_text(source, encoding="utf-8", newline="\n")
    return src


def _write_files(directory: Path, files: dict[str, str]) -> None:
    directory.mkdir(parents=True)
    for fname, content in files.items():
        (directory / fname).write_text(content, encoding="utf-8", newline="\n")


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
    with _workdir(language, runner, mode) as ws:
        root = ws.root
        src, work = _write_source(root, language, source), root / "work"
        _write_files(work, files)
        try:
            ws.writable(work, list(files))
        except SandboxSetupError as e:
            return ExecResult(test_case_id=case.id, status=ExecStatus.infra_error, stderr=str(e),
                              execution_mode=mode)
        cmd = _with_ro_mount(build_docker_cmd(language, work, name), src, "/src")
        cmd[-1] = _guard_script(cmd[-1], name, timeout)
        start = time.monotonic()
        undecoded: dict[str, str] = {}
        try:
            proc = _run_container(runner, cmd, name, case.stdin.encode("utf-8"), timeout)
        except SandboxBusy as e:
            return ExecResult(test_case_id=case.id, status=ExecStatus.infra_error,
                              stderr=str(e), execution_mode=mode)
        except subprocess.TimeoutExpired as e:
            launched, reason, body = _overrun(e.stderr or b"", name, timeout)
            out, t1 = _cap(e.stdout or b"", "stdout", undecoded)
            err, t2 = _cap(body, "stderr", undecoded)
            return ExecResult(test_case_id=case.id,
                              status=ExecStatus.timeout if launched else ExecStatus.infra_error,
                              stdout=out, stderr=err if launched else _why(reason, err), truncated=t1 or t2,
                              execution_mode=mode, duration_ms=int((time.monotonic() - start) * 1000),
                              undecoded_sha256=undecoded)
        except FileNotFoundError as e:
            return ExecResult(test_case_id=case.id, status=ExecStatus.infra_error,
                              stderr=f"docker not available: {e}", execution_mode=mode)
        dur = int((time.monotonic() - start) * 1000)
        docker_failed, err_bytes = _read_outcome(runner, proc, name)
        launched, err_bytes = _split_program(err_bytes, name)
        stderr, t_err = _cap(err_bytes, "stderr", undecoded)
        stdout, t_out = _cap(proc.stdout, "stdout", undecoded)
        truncated = t_err or t_out
        rc = proc.returncode
        if docker_failed:
            status = ExecStatus.infra_error
        elif language == Language.cobol and rc == COMPILE_FAIL_EXIT and not launched:
            status = ExecStatus.compile_error
        elif not launched:  # e.g. the compiler was killed for exceeding the memory limit
            status = ExecStatus.infra_error
            stderr = _why(f"{PROGRAM_NOT_STARTED}: the sandbox ended (exit code {rc}) before launching it.", stderr)
        elif rc == 0:
            status = ExecStatus.ok
        else:
            status = ExecStatus.runtime_error
        out_files, t_files, problems = _collect_outputs(work, outs, undecoded)
        truncated = truncated or t_files
        status, stderr = _with_problems(status, stderr, problems)
        return ExecResult(test_case_id=case.id, status=status, exit_code=rc,
                          stdout=stdout, stderr=stderr, output_files=out_files,
                          duration_ms=dur, truncated=truncated, execution_mode=mode,
                          undecoded_sha256=undecoded)


def run_cases(language: Language, source: str, cases: list[TestCase],
              timeout: float | None = None, runner: Runner | None = None) -> list[ExecResult]:
    """ISOLATED mode for many cases: one fresh container PER case. Default and strongest option."""
    return [run_case(language, source, c, timeout, runner) for c in cases]


# ---------------------------------------------------------------------------
# BATCH mode
#
# Compiles once (COBOL), then runs every case in its OWN container with exactly
# the same restrictions as isolated mode (build_docker_cmd is reused). Cases do
# not share a container because everything in one container runs as the same
# user: a program could rewrite the results, the source or the inputs of other
# cases. Source and compiled program are mounted read-only, and exit status,
# stdout and stderr come from the docker CLI, never from files the program can
# write. The whole batch holds one concurrency slot.
#
# Timeouts are decided by the host clock only. Exit codes 124 and 137 are NOT
# treated as timeouts: a program may exit with 124, and 137 (SIGKILL) before the
# deadline usually means it ran out of memory. Both are runtime errors.
# ---------------------------------------------------------------------------

_COMPILE_SCRIPT = (
    "cobc -x -free -o /work/prog /src/program.cbl 2>/tmp/cerr "
    "|| cobc -x -o /work/prog /src/program.cbl 2>/tmp/cerr; "
    "rc=$?; head -c {lim} /tmp/cerr >&2; exit $rc"
)
# The program runs from /tmp because a bind mount may not allow execution.
_BATCH_SETUP = {
    Language.cobol: "cp /build/prog /tmp/prog && chmod 700 /tmp/prog || exit 1; ",
    Language.python: "",
}


class BatchResult(BaseModel):
    execution_mode: str
    compile: CompileResult
    results: list[ExecResult]


def run_batch(language: Language, source: str, cases: list[TestCase], *,
              case_timeout: float | None = None, compile_timeout: float | None = None,
              runner: Runner | None = None) -> BatchResult:
    """BATCH mode: compile once, then one restricted container per case. See note above."""
    runner, mode = _resolve(runner)
    case_timeout = case_timeout or settings.timeout_seconds
    compile_timeout = compile_timeout or settings.compile_timeout_seconds

    def fail(st: str, stderr: str, duration_ms: int = 0) -> BatchResult:
        """The batch stopped before any case ran."""
        return BatchResult(
            execution_mode=mode, compile=CompileResult(status=st, stderr=stderr, duration_ms=duration_ms),
            results=[ExecResult(test_case_id=c.id, status=ExecStatus(st), stderr=stderr, execution_mode=mode)
                     for c in cases])

    try:
        for c in cases:
            _check_case_limits(c)
        prepared = [({_safe_name(k): v for k, v in c.files.items()},
                     [_safe_name(o) for o in c.output_files]) for c in cases]
    except ValueError as e:
        return fail("infra_error", str(e))

    def run(workdir: Path, script: str, mounts: dict[str, Path], stdin: bytes, timeout: float, setup: str = ""):
        """Returns (completed process or None on timeout, did Docker fail, stdout, stderr, duration in ms,
        name). On a timeout stderr still carries the markers, for _overrun."""
        name = f"verishift-{uuid.uuid4().hex[:12]}"
        cmd = build_docker_cmd(language, workdir, name)
        for target, host_dir in mounts.items():
            cmd = _with_ro_mount(cmd, host_dir, target)
        cmd[-1] = _guard_script(script, name, timeout, setup)
        start = time.monotonic()
        try:
            proc = _run_in_slot(runner, cmd, name, stdin, timeout)
        except subprocess.TimeoutExpired as e:
            dur = int((time.monotonic() - start) * 1000)
            return None, False, e.stdout or b"", e.stderr or b"", dur, name
        dur = int((time.monotonic() - start) * 1000)
        failed, stderr = _read_outcome(runner, proc, name)
        return proc, failed, proc.stdout or b"", stderr, dur, name

    lim = int(settings.max_output_bytes) + 1
    script = _ISOLATED_TEMPLATE.format(prepare="", check=_LAUNCHABLE[language], run=_ISOLATED_RUN[language], lim=lim)
    results: list[ExecResult] = []
    comp = CompileResult(status="not_applicable")
    try:
        with _slot(), _workdir(language, runner, mode) as ws:
            root = ws.root
            mounts = {"/src": _write_source(root, language, source)}
            if language == Language.cobol:
                build = root / "build"
                build.mkdir()
                ws.writable(build)  # written by the compile step only; mounted read-only afterwards
                proc, docker_failed, _, err, dur, name = run(
                    build, _COMPILE_SCRIPT.format(lim=lim), mounts, b"", compile_timeout)
                if proc is None:
                    started, _, body = _split_markers(err, name)
                    reason = (f"{PROGRAM_NOT_STARTED}: compilation exceeded its {compile_timeout:g}s time limit."
                              if started else _overrun(err, name, compile_timeout)[1])
                    return fail("infra_error", _why(reason, body), dur)
                cerr = _trunc(err)
                if docker_failed:
                    return fail("infra_error", cerr)
                if proc.returncode != 0:
                    return fail("compile_error", cerr, dur)
                comp = CompileResult(status="ok", stderr=cerr, duration_ms=dur)
                mounts = {"/build": build}

            for i, (c, (files, outs)) in enumerate(zip(cases, prepared)):
                work = root / "cases" / f"c{i:05d}"  # our own names; never user-controlled
                _write_files(work, files)
                ws.writable(work, list(files))
                proc, docker_failed, out, err, dur, name = run(
                    work, script, mounts, c.stdin.encode("utf-8"), case_timeout, _BATCH_SETUP[language])
                if proc is None:
                    launched, reason, err = _overrun(err, name, case_timeout)
                else:
                    launched, err = _split_program(err, name)
                undecoded: dict[str, str] = {}
                stdout, t1 = _cap(out, "stdout", undecoded)
                stderr, t2 = _cap(err, "stderr", undecoded)
                if proc is None:
                    results.append(ExecResult(
                        test_case_id=c.id, status=ExecStatus.timeout if launched else ExecStatus.infra_error,
                        stdout=stdout, stderr=stderr if launched else _why(reason, stderr),
                        duration_ms=dur, truncated=t1 or t2, execution_mode=mode,
                        undecoded_sha256=undecoded))
                    if not launched and not docker_available(runner)[0]:
                        # Docker is not answering: keep what is recorded, do not wait on every case.
                        results += [ExecResult(test_case_id=r.id, status=ExecStatus.infra_error,
                                               stderr=_why(reason, "not attempted"), execution_mode=mode)
                                    for r in cases[i + 1:]]
                        break
                    continue
                if docker_failed:
                    if not results and language == Language.python:
                        return fail("infra_error", stderr)
                    # Docker stopped working: keep finished cases, do not attempt the rest.
                    results += [ExecResult(test_case_id=r.id, status=ExecStatus.infra_error,
                                           stderr=stderr, execution_mode=mode) for r in cases[i:]]
                    break
                out_files, t3, problems = _collect_outputs(work, outs, undecoded)
                status = ExecStatus.ok if proc.returncode == 0 else ExecStatus.runtime_error
                if not launched:
                    status = ExecStatus.infra_error
                    stderr = _why(f"{PROGRAM_NOT_STARTED}: the sandbox ended (exit code {proc.returncode}) "
                                  "before launching it.", stderr)
                status, stderr = _with_problems(status, stderr, problems)
                results.append(ExecResult(
                    test_case_id=c.id, status=status,
                    exit_code=proc.returncode, stdout=stdout, stderr=stderr, output_files=out_files,
                    duration_ms=dur, truncated=t1 or t2 or t3, execution_mode=mode,
                    undecoded_sha256=undecoded))
    except (SandboxBusy, SandboxSetupError) as e:
        return fail("infra_error", str(e))
    except FileNotFoundError as e:
        return fail("infra_error", f"docker not available: {e}")
    return BatchResult(execution_mode=mode, compile=comp, results=results)
