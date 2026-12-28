"""Docker sandbox executor.

Untrusted code (COBOL or generated Python) is NEVER run on the host. Each
test case runs in a fresh container with: no network, dropped capabilities,
no-new-privileges, read-only root FS, memory/CPU/pid limits, non-root user,
and a wall-clock timeout after which the container is killed.
No environment variables from the host are passed in (so no API keys).
"""
from __future__ import annotations

import base64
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
from typing import Callable, NamedTuple

from pydantic import BaseModel

from .. import bundle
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
        self.image: str | None = None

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
        if self.image:
            cmd[-4] = self.image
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
# keeps writing gets SIGPIPE), stderr goes to the size-limited /tmp tmpfs first. The exit
# status travels through a pipe the program does not inherit, so a full /tmp cannot change it.
_ISOLATED_TEMPLATE = (
    "{prepare}"
    "cd /work; "
    "{check} || exit 1; "  # nothing to launch: no marker
    "echo \"$m:program\" >&2; "  # $m is set by _guard_script
    "exec 4>&1; rc=$({{ {{ {run} 2>/tmp/e 3>&- 4>&-; echo $? >&3; }} | head -c {lim} >&4; }} 3>&1); exec 4>&-; "
    "{collect}"
    "head -c {lim} /tmp/e >&2; "
    "exit \"${{rc:-1}}\""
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


# /work is a size-limited tmpfs that disappears with the container, so the wrapper sends the declared
# outputs back on stderr. Leftover processes are killed first. "full" means the program used up the
# space or the file count, so whatever it wrote may be cut short.
_COLLECT_FUNCTION = (
    "send() {{ if [ ! -e \"$2\" ] && [ ! -L \"$2\" ]; then echo \"$m:file $1 missing \" >&2; "
    "elif [ -f \"$2\" ] && [ ! -L \"$2\" ] && [ -r \"$2\" ]; then "
    "t=$left; [ $t -gt {per} ] && t={per}; printf '%s:file %s ok ' \"$m\" \"$1\" >&2; "
    "head -c $((t+1)) \"$2\" | base64 -w0 >&2; echo >&2; "
    "n=$(stat -c %s \"$2\"); [ $n -gt $t ] && n=$t; left=$((left-n)); "
    "else echo \"$m:file $1 unreadable \" >&2; fi; }}; "
)


# Only inside the sandbox: PID 1 is `timeout` and we are the sandbox user. kill -1 anywhere else
# would signal every process of the user running the script. (A parent PID of 1 does not show
# this: Git Bash reports it for a shell started by a Windows program.)
_KILL_LEFTOVERS = ('if [ "$(cat /proc/1/comm 2>/dev/null)" = timeout ] && [ "$(id -u)" = ' + str(SANDBOX_UID)
                   + ' ]; then kill -s KILL -- -1 2>/dev/null; fi; ')


def _collect_script(outputs: list[str]) -> str:
    per = max(0, min(int(settings.max_output_bytes), int(settings.max_output_files_total_bytes)))
    sends = "".join(f"send {i} {shlex.quote('/work/' + name)}; " for i, name in enumerate(outputs))
    return (_KILL_LEFTOVERS + "full=ok; "
            "{ [ \"$(stat -f -c %a /work)\" = 0 ] || [ \"$(stat -f -c %d /work)\" = 0 ]; } && full=full; "
            f"left={int(settings.max_output_files_total_bytes)}; " + _COLLECT_FUNCTION.format(per=per)
            + 'echo "$m:outputs $full" >&2; ' + sends + 'echo "$m:end" >&2; ')


def _case_script(language: Language, prepare: str, outputs: list[str]) -> str:
    return _ISOLATED_TEMPLATE.format(prepare=prepare, check=_LAUNCHABLE[language], run=_ISOLATED_RUN[language],
                                     collect=_collect_script(outputs), lim=int(settings.max_output_bytes) + 1)


def build_isolated_script(language: Language, outputs: list[str] = ()) -> str:
    prepare = _ISOLATED_PREPARE[language].format(lim=int(settings.max_output_bytes) + 1)
    return _case_script(language, prepare, list(outputs))


_COPY_INPUTS = "cp -R /in/. /work/ || exit 1; "  # runs before the started marker: our failure if it fails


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


def _collect_outputs(directory: Path, outs: list[str], undecoded: dict[str, str] | None = None,
                     numbered: bool = False) -> tuple[dict[str, str], bool, list[str]]:
    """Read declared output files with a per-file AND an aggregate byte limit. Also returns
    a message for each declared file that exists but could not be read."""
    budget = settings.max_output_files_total_bytes
    files, truncated, problems = {}, False, []
    for i, o in enumerate(outs):
        limit = min(settings.max_output_bytes, budget)
        try:
            read = _read_output(directory / str(i) if numbered else directory, o, limit, undecoded)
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


def _receive_outputs(stderr: bytes, name: str, directory: Path, outputs: list[str]):
    """Take the wrapper's output block out of stderr and write the files into `directory`.
    Returns (stderr without the block, work folder full, problems), or None if there is no
    complete block. The first block is read: it precedes everything the program sent to stderr."""
    tag = re.escape(name.encode())
    begin = re.search(tag + rb":outputs (ok|full)\n", stderr)
    if not begin:
        return None
    pos, problems = begin.end(), []
    line = re.compile(tag + rb":file (\d{1,4}) (ok|missing|unreadable) ([A-Za-z0-9+/=]*)\n")
    while match := line.match(stderr, pos):
        pos = match.end()
        index, state = int(match[1]), match[2]
        if index >= len(outputs):
            return None
        if state == b"unreadable":
            problems.append(f"declared output file {outputs[index]!r} exists but could not be read: "
                            "not a regular, readable file")
        elif state == b"ok":
            # one folder per file: a Windows host would otherwise merge "OUT" and "out"
            (directory / str(index)).mkdir(parents=True, exist_ok=True)
            try:
                (directory / str(index) / outputs[index]).write_bytes(base64.b64decode(match[3], validate=True))
            except ValueError:
                return None
    end = f"{name}:end\n".encode()
    if not stderr.startswith(end, pos):
        return None
    return stderr[:begin.start()] + stderr[pos + len(end):], begin[1] == b"full", problems


def _outputs_of(stderr: bytes, name: str, launched: bool, directory: Path, outputs: list[str],
                undecoded: dict[str, str], killed: bool = False):
    """(stderr without the output block, files, truncated, problems) for a finished container.
    `killed`: the program ended its own wrapper with Docker still up, which is the program's failure."""
    received = _receive_outputs(stderr, name, directory, outputs)
    if received is None:
        lost = (["declared output files could not be collected from the sandbox"]
                if launched and outputs and not killed else [])
        return stderr, {}, False, lost
    stderr, full, problems = received
    files, truncated, unread = _collect_outputs(directory, outputs, undecoded, numbered=True)
    return stderr, files, truncated or full, problems + unread


def _check_input_size(files: dict[str, str]) -> None:
    if sum(len(v.encode("utf-8", errors="replace")) for v in files.values()) > settings.work_dir_bytes:
        raise ValueError(f"input files are larger than the {settings.work_dir_bytes}-byte work folder")


def _bounded_work(cmd: list[str], inputs: Path) -> list[str]:
    """For running a program: /work becomes a size-limited tmpfs and its inputs are mounted
    read-only at /in, so nothing the program writes reaches the host disk."""
    cmd = list(cmd)
    spec = f"{inputs.resolve()}:/work:rw"
    if spec in cmd:
        i = cmd.index(spec)
        del cmd[i - 1:i + 1]
    i = len(cmd) - 4
    return [*cmd[:i], "--tmpfs",
            f"/work:rw,size={int(settings.work_dir_bytes)},nr_inodes={int(settings.work_dir_inodes)},mode=1777",
            "-v", f"{inputs.resolve()}:/in:ro", *cmd[i:]]


class _Capture:
    """Keeps the start of a stream and its last bytes (where the finished marker is); the rest is
    read and dropped, so a flood cannot grow the backend's memory."""
    TAIL = 4096

    def __init__(self, limit: int) -> None:
        self.limit, self.head, self.tail = limit, bytearray(), bytearray()

    def drain(self, stream) -> None:
        try:
            while chunk := stream.read(65536):
                room = self.limit - len(self.head)
                self.head += chunk[:room]
                self.tail = (self.tail + chunk[room:])[-self.TAIL:]
        except (OSError, ValueError):  # the pipe was closed under us
            pass

    def value(self) -> bytes:
        return bytes(self.head + self.tail)


def _bounded_run(cmd: list[str], stdin: bytes, timeout: float) -> subprocess.CompletedProcess:
    """subprocess.run with captured output, but each stream is bounded. The wrapper already limits
    output, but a program can bypass it by writing to the wrapper's own streams."""
    # a full output block plus the program's stderr must fit
    limit = (2 * settings.max_output_bytes + settings.max_output_files_total_bytes * 4 // 3
             + 65536)
    deadline = time.monotonic() + timeout
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = _Capture(limit), _Capture(limit)

    def feed() -> None:
        try:
            proc.stdin.write(stdin)
            proc.stdin.close()
        except (OSError, ValueError):  # the program stopped reading
            pass

    threads = [threading.Thread(target=t, args=a, daemon=True)
               for t, a in ((out.drain, (proc.stdout,)), (err.drain, (proc.stderr,)), (feed, ()))]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(max(0.0, deadline - time.monotonic()))
        if any(t.is_alive() for t in threads):
            raise subprocess.TimeoutExpired(cmd, timeout)
        proc.wait(max(0.0, deadline - time.monotonic()))
    except BaseException as e:
        proc.kill()
        proc.wait()
        for t in threads:
            t.join(5)
        if isinstance(e, subprocess.TimeoutExpired):
            raise subprocess.TimeoutExpired(cmd, timeout, output=out.value(), stderr=err.value()) from None
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out.value(), err.value())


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


def _run_in_slot(runner: Runner, cmd: list[str], name: str, stdin: bytes, timeout: float):
    """Run one container; the caller holds a concurrency slot. The container is
    stopped unless it is known to have finished: the docker CLI can time out, fail or be
    interrupted while the container itself keeps running."""
    try:
        if runner is subprocess.run:
            proc = _bounded_run(cmd, stdin, timeout)
        else:
            proc = runner(cmd, input=stdin, capture_output=True, timeout=timeout)
    except FileNotFoundError:  # no docker binary, so no container
        raise
    except BaseException:
        _stop_container(runner, name)
        raise
    if not _split_markers(proc.stderr or b"", name)[1]:
        _stop_container(runner, name)
    return proc


# Daemon errors that can pass by themselves. Anything else (a missing image, a bad mount) would fail again.
_TRANSIENT = ("failed to create shim task", "failed to create task for container", "device or resource busy")
_PERMANENT = ("no such image", "unable to find image", "error mounting", "invalid mount", "executable file")


def _gone(runner: Runner, name: str) -> bool:
    """Whether Docker confirms that no container of this name exists."""
    try:
        r = runner([settings.docker_bin, "ps", "-a", "--filter", f"name={name}", "--format", "{{.ID}}"],
                   capture_output=True, timeout=settings.kill_timeout_seconds)
    except Exception:  # noqa: BLE001 - not confirmed
        return False
    return r.returncode == 0 and not (r.stdout or b"").strip()


def _transient_failure(runner: Runner, proc: subprocess.CompletedProcess, name: str) -> str | None:
    """Docker's message, when `docker run` itself failed before any of our code ran, for a reason that
    can pass, and the container is confirmed gone. Otherwise None."""
    if proc.returncode != 125 or _split_markers(proc.stderr or b"", name)[0]:
        return None
    said = _trunc(proc.stderr or b"").strip()
    low = said.lower()
    if any(p in low for p in _PERMANENT) or not any(t in low for t in _TRANSIENT) or not _gone(runner, name):
        return None
    return said


class _Attempt:
    """One execution of a case, after at most one retry. `proc` is None when the time limit passed,
    and `stderr` then still carries the markers, for _overrun."""

    def __init__(self, runner: Runner, command: Callable[[str, float], list[str]], stdin: bytes,
                 timeout: float) -> None:
        deadline = time.monotonic() + timeout
        self.proc, self.earlier = None, None
        self.count = 1  # containers tried
        allowed = timeout
        while True:
            self.name = f"verishift-{uuid.uuid4().hex[:12]}"  # a fresh container every time
            try:
                proc = _run_in_slot(runner, command(self.name, allowed), self.name, stdin, allowed)
            except subprocess.TimeoutExpired as e:
                self.stdout, self.stderr = e.stdout or b"", e.stderr or b""
                return
            said = None if self.earlier else _transient_failure(runner, proc, self.name)
            allowed = deadline - time.monotonic()  # both attempts, and checking between them, share one limit
            if said is None or allowed <= 0:
                self.proc, self.stdout, self.stderr = proc, proc.stdout or b"", proc.stderr or b""
                return
            # Logged, not added to a successful result: stderr is compared between COBOL and Python.
            log.warning("retrying once; docker failed before the program started: %s", said)
            self.earlier, self.count = said, 2

    def history(self, stderr: str) -> str:
        """For a result that is still not a program's own: say that there was an earlier attempt."""
        return _why(f"[verishift] attempt 1 of 2 failed before the program started: {self.earlier}",
                    stderr) if self.earlier else stderr


def _wrapper_killed(proc: subprocess.CompletedProcess, name: str, docker_failed: bool) -> bool:
    return not docker_failed and proc.returncode != 0 and not _split_markers(proc.stderr or b"", name)[1]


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


# ---------------------------------------------------------------------------
# Which image ran, and what is in it
#
# A tag can be re-pointed at any time, so it is resolved once per request to the image's immutable
# ID, and that ID is what runs. The version is asked of the image itself, in a container that holds
# no program and no input, never taken from a program's output.
# ---------------------------------------------------------------------------

class Image(NamedTuple):
    id: str | None = None        # None with no error: a fake runner, nothing to resolve
    version: str | None = None
    error: str | None = None     # nothing may be run


_IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
_VERSION_PROBE = {
    Language.cobol: ("cobc --version", re.compile(r"cobc \(GnuCOBOL\) [0-9][0-9A-Za-z.\-]{0,30}")),
    Language.python: ("python -I -S -V", re.compile(r"Python [0-9][0-9A-Za-z.+]{0,30}")),
}
_versions: dict[tuple[str, Language], str] = {}  # successes only; an image ID never changes content
_versions_lock = threading.Lock()


def resolve_image(language: Language, runner: Runner | None = None) -> Image:
    """The identity to run a request's programs in. Resolved again for every request, so a rebuilt
    image is noticed; only the version is remembered, against the ID."""
    runner, _ = _resolve(runner)
    if runner is not subprocess.run:
        return Image()
    tag = settings.cobol_image if language == Language.cobol else settings.python_image
    refused = "[verishift] the sandbox image could not be identified, so nothing was run"
    try:
        r = runner([settings.docker_bin, "image", "inspect", "--format", "{{.Id}}", tag],
                   capture_output=True, timeout=settings.kill_timeout_seconds)
    except FileNotFoundError as e:
        return Image(error=f"docker not available: {e}")
    except Exception as e:  # noqa: BLE001
        return Image(error=f"{refused}: {e}")
    found = _trunc(r.stdout or b"").strip()
    if r.returncode != 0 or not _IMAGE_ID.fullmatch(found):
        return Image(error=_why(f"{refused} (image {tag!r})", r.stderr or b""))
    return Image(found, _runtime_version(language, found, runner))


def _runtime_version(language: Language, image_id: str, runner: Runner) -> str | None:
    with _versions_lock:
        if (image_id, language) in _versions:
            return _versions[image_id, language]
    probe, expected = _VERSION_PROBE[language]
    name = f"verishift-{uuid.uuid4().hex[:12]}"
    with tempfile.TemporaryDirectory(prefix="verishift-") as empty:
        cmd = _bounded_work(build_docker_cmd(language, Path(empty), name), Path(empty))
        cmd[-4] = image_id
        cmd[-1] = _guard_script(probe, name, settings.kill_timeout_seconds)
        try:
            with _slot():
                proc = _run_in_slot(runner, cmd, name, b"", settings.kill_timeout_seconds)
        except Exception as e:  # noqa: BLE001 - the version is then unrecorded, and asked again next time
            log.warning("runtime version of %s not read: %s", image_id, type(e).__name__)
            return None
    lines = _trunc(proc.stdout or b"").strip().splitlines()
    said = lines[0].strip() if lines else ""
    if proc.returncode != 0 or not expected.fullmatch(said):
        log.warning("runtime version of %s not recognised", image_id)
        return None
    with _versions_lock:
        _versions[image_id, language] = said
    return said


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
        "--log-driver", "none",  # output is read from the attached streams; keep no copy on disk
        "--pull", "never",  # only the image that is already here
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
    if language == Language.python:
        try:
            parsed = bundle.parse(source)
        except bundle.BundleError as error:
            parsed, source = None, bundle.rejected(str(error))
        if parsed:
            entry, modules = parsed  # paths are validated identifiers, so they stay under src/app
            for path, text in modules.items():
                target = src / "app" / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8", newline="\n")
            source = bundle.launcher(entry, list(modules), "/src/app")
    (src / _SOURCE_NAME[language]).write_text(source, encoding="utf-8", newline="\n")
    return src


def _write_files(directory: Path, files: dict[str, str]) -> None:
    directory.mkdir(parents=True)
    for fname, content in files.items():
        (directory / fname).write_text(content, encoding="utf-8", newline="\n")


def _with_bindings(cmd: list[str], bindings: dict[str, str]) -> list[str]:
    """Add DD_<name>=/work/<file> to the container environment (GnuCOBOL's file name mapping;
    Python programs read the same variables)."""
    i = len(cmd) - 4  # before: image, "sh", "-c", script
    flags = [part for dd, name in sorted(bindings.items()) for part in ("-e", f"DD_{dd}=/work/{name}")]
    return [*cmd[:i], *flags, *cmd[i:]]


def run_case(language: Language, source: str, case: TestCase,
             timeout: float | None = None, runner: Runner | None = None,
             image: Image | None = None, bindings: dict[str, str] | None = None) -> ExecResult:
    """ISOLATED mode: one fresh container for this single test case. `image` is from resolve_image,
    so that a caller running many cases resolves it once."""
    runner, mode = _resolve(runner)
    timeout = timeout or settings.timeout_seconds
    try:
        _check_case_limits(case)
        files = {_safe_name(k): v for k, v in case.files.items()}
        outs = [_safe_name(o) for o in case.output_files]
        _check_input_size(files)
        bound = {}
        for dd, name in (bindings or {}).items():
            if not re.fullmatch(r"[A-Z#$@][A-Z0-9#$@]{0,7}", dd):
                raise ValueError(f"invalid DD name: {dd!r}")
            bound[dd] = _safe_name(name)
    except ValueError as e:
        return ExecResult(test_case_id=case.id, status=ExecStatus.infra_error, stderr=str(e),
                          execution_mode=mode, attempts=0)

    image = image or resolve_image(language, runner)
    if image.error:
        return ExecResult(test_case_id=case.id, status=ExecStatus.infra_error, stderr=image.error,
                          execution_mode=mode, attempts=0)
    ran_in = {"image_id": image.id, "runtime_version": image.version}

    with _workdir(language, runner, mode) as ws:
        root, ws.image = ws.root, image.id
        src, inputs = _write_source(root, language, source), root / "work"
        _write_files(inputs, files)

        def command(name: str, allowed: float) -> list[str]:
            cmd = _with_ro_mount(_bounded_work(build_docker_cmd(language, inputs, name), inputs), src, "/src")
            if image.id:
                cmd[-4] = image.id
            cmd[-1] = _guard_script(build_isolated_script(language, outs), name, allowed, _COPY_INPUTS)
            cmd = _with_bindings(cmd, bound)
            return cmd

        start = time.monotonic()
        undecoded: dict[str, str] = {}
        try:
            with _slot():
                attempt = _Attempt(runner, command, case.stdin.encode("utf-8"), timeout)
        except SandboxBusy as e:
            return ExecResult(test_case_id=case.id, status=ExecStatus.infra_error,
                              stderr=str(e), execution_mode=mode, attempts=0, **ran_in)
        except FileNotFoundError as e:
            return ExecResult(test_case_id=case.id, status=ExecStatus.infra_error,
                              stderr=f"docker not available: {e}", execution_mode=mode, attempts=0, **ran_in)
        name, proc = attempt.name, attempt.proc
        dur = int((time.monotonic() - start) * 1000)
        if proc is None:
            launched, reason, body = _overrun(attempt.stderr, name, timeout)
            body = _outputs_of(body, name, False, root / "got", outs, {})[0]
            out, t1 = _cap(attempt.stdout, "stdout", undecoded)
            err, t2 = _cap(body, "stderr", undecoded)
            # a retry had less than the full limit, so overrunning it says nothing about the program
            timed_out = launched and not attempt.earlier
            return ExecResult(test_case_id=case.id,
                              status=ExecStatus.timeout if timed_out else ExecStatus.infra_error,
                              stdout=out, stderr=err if timed_out else attempt.history(_why(reason, err)),
                              truncated=t1 or t2, execution_mode=mode, duration_ms=dur,
                              undecoded_sha256=undecoded, attempts=attempt.count, **ran_in)
        docker_failed, err_bytes = _read_outcome(runner, proc, name)
        launched, err_bytes = _split_program(err_bytes, name)
        err_bytes, out_files, t_files, problems = _outputs_of(
            err_bytes, name, launched, root / "got", outs, undecoded, _wrapper_killed(proc, name, docker_failed))
        stderr, t_err = _cap(err_bytes, "stderr", undecoded)
        stdout, t_out = _cap(proc.stdout or b"", "stdout", undecoded)
        truncated = t_err or t_out or t_files
        rc = proc.returncode
        if docker_failed:
            status, stderr = ExecStatus.infra_error, attempt.history(stderr)
        elif language == Language.cobol and rc == COMPILE_FAIL_EXIT and not launched:
            status = ExecStatus.compile_error
        elif not launched:  # e.g. the compiler was killed for exceeding the memory limit
            status = ExecStatus.infra_error
            stderr = _why(f"{PROGRAM_NOT_STARTED}: the sandbox ended (exit code {rc}) before launching it.", stderr)
        elif rc == 0:
            status = ExecStatus.ok
        else:
            status = ExecStatus.runtime_error
        status, stderr = _with_problems(status, stderr, problems)
        return ExecResult(test_case_id=case.id, status=status, exit_code=rc,
                          stdout=stdout, stderr=stderr, output_files=out_files,
                          duration_ms=dur, truncated=truncated, execution_mode=mode,
                          undecoded_sha256=undecoded, attempts=attempt.count, **ran_in)


def run_cases(language: Language, source: str, cases: list[TestCase],
              timeout: float | None = None, runner: Runner | None = None) -> list[ExecResult]:
    """ISOLATED mode for many cases: one fresh container PER case. Default and strongest option."""
    image = resolve_image(language, runner)
    return [run_case(language, source, c, timeout, runner, image) for c in cases]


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

_NOT_SAVED_EXIT = 96  # compiled, but the program could not be saved: our failure, not the source's
_COMPILE_SCRIPT = (  # compiled in /tmp, so the size limit there also bounds what reaches the build folder
    "cobc -x -free -o /tmp/prog /src/program.cbl 2>/tmp/cerr "
    "|| cobc -x -o /tmp/prog /src/program.cbl 2>/tmp/cerr; "
    "rc=$?; head -c {lim} /tmp/cerr >&2; "
    "[ $rc -ne 0 ] || cp /tmp/prog /work/prog || exit " + str(_NOT_SAVED_EXIT) + "; exit $rc"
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

    image = Image()
    compiled_after = 0  # containers the shared compile took; every case depends on it

    def stamp(tried: int) -> dict:
        return {"image_id": image.id, "runtime_version": image.version, "attempts": max(tried, compiled_after)}

    def fail(st: str, stderr: str, duration_ms: int = 0, first_tried: int = 0) -> BatchResult:
        """The batch stopped before any case completed. `first_tried`: containers used by the first case."""
        return BatchResult(
            execution_mode=mode, compile=CompileResult(status=st, stderr=stderr, duration_ms=duration_ms),
            results=[ExecResult(test_case_id=c.id, status=ExecStatus(st), stderr=stderr, execution_mode=mode,
                                **stamp(first_tried if i == 0 else 0))
                     for i, c in enumerate(cases)])

    try:
        for c in cases:
            _check_case_limits(c)
        prepared = [({_safe_name(k): v for k, v in c.files.items()},
                     [_safe_name(o) for o in c.output_files]) for c in cases]
        for files, _ in prepared:
            _check_input_size(files)
    except ValueError as e:
        return fail("infra_error", str(e))

    def run(workdir: Path, script: str, mounts: dict[str, Path], stdin: bytes, timeout: float, setup: str = "",
            program: bool = False):
        """Returns (completed process or None on timeout, did Docker fail, stdout, stderr, duration in ms,
        attempt). On a timeout stderr still carries the markers, for _overrun."""
        def command(name: str, allowed: float) -> list[str]:
            cmd = build_docker_cmd(language, workdir, name)
            if image.id:
                cmd[-4] = image.id
            if program:
                cmd = _bounded_work(cmd, workdir)
            for target, host_dir in mounts.items():
                cmd = _with_ro_mount(cmd, host_dir, target)
            cmd[-1] = _guard_script(script, name, allowed, setup)
            return cmd

        start = time.monotonic()
        attempt = _Attempt(runner, command, stdin, timeout)
        dur = int((time.monotonic() - start) * 1000)
        if attempt.proc is None:
            return None, False, attempt.stdout, attempt.stderr, dur, attempt
        failed, stderr = _read_outcome(runner, attempt.proc, attempt.name)
        return attempt.proc, failed, attempt.stdout, stderr, dur, attempt

    lim = int(settings.max_output_bytes) + 1
    results: list[ExecResult] = []
    comp = CompileResult(status="not_applicable")
    image = resolve_image(language, runner)  # before taking the slot: reading a version takes one
    if image.error:
        return fail("infra_error", image.error)
    try:
        with _slot(), _workdir(language, runner, mode) as ws:
            root, ws.image = ws.root, image.id
            mounts = {"/src": _write_source(root, language, source)}
            if language == Language.cobol:
                build = root / "build"
                build.mkdir()
                ws.writable(build)  # written by the compile step only; mounted read-only afterwards
                proc, docker_failed, _, err, dur, attempt = run(
                    build, _COMPILE_SCRIPT.format(lim=lim), mounts, b"", compile_timeout)
                name, compiled_after = attempt.name, attempt.count
                if proc is None:
                    started, _, body = _split_markers(err, name)
                    reason = (f"{PROGRAM_NOT_STARTED}: compilation exceeded its {compile_timeout:g}s time limit."
                              if started else _overrun(err, name, compile_timeout)[1])
                    return fail("infra_error", attempt.history(_why(reason, body)), dur)
                cerr = _trunc(err)
                if docker_failed:
                    return fail("infra_error", attempt.history(cerr))
                if proc.returncode == _NOT_SAVED_EXIT:
                    return fail("infra_error", _why("[verishift] the compiled program could not be saved", cerr), dur)
                if proc.returncode != 0:
                    return fail("compile_error", cerr, dur)
                comp = CompileResult(status="ok", stderr=cerr, duration_ms=dur)
                mounts = {"/build": build}

            for i, (c, (files, outs)) in enumerate(zip(cases, prepared)):
                work = root / "cases" / f"c{i:05d}"  # our own names; never user-controlled
                _write_files(work, files)
                proc, docker_failed, out, err, dur, attempt = run(
                    work, _case_script(language, "", outs), mounts, c.stdin.encode("utf-8"), case_timeout,
                    _COPY_INPUTS + _BATCH_SETUP[language], program=True)
                name = attempt.name
                if proc is None:
                    launched, reason, err = _overrun(err, name, case_timeout)
                else:
                    launched, err = _split_program(err, name)
                undecoded: dict[str, str] = {}
                got = root / "got" / work.name
                if proc is None:
                    err = _outputs_of(err, name, False, got, outs, {})[0]
                else:
                    err, out_files, t3, problems = _outputs_of(
                        err, name, launched, got, outs, undecoded, _wrapper_killed(proc, name, docker_failed))
                stdout, t1 = _cap(out, "stdout", undecoded)
                stderr, t2 = _cap(err, "stderr", undecoded)
                if proc is None:
                    timed_out = launched and not attempt.earlier
                    results.append(ExecResult(
                        test_case_id=c.id, status=ExecStatus.timeout if timed_out else ExecStatus.infra_error,
                        stdout=stdout, stderr=stderr if timed_out else attempt.history(_why(reason, stderr)),
                        **stamp(attempt.count),
                        duration_ms=dur, truncated=t1 or t2, execution_mode=mode,
                        undecoded_sha256=undecoded))
                    if not launched and not docker_available(runner)[0]:
                        # Docker is not answering: keep what is recorded, do not wait on every case.
                        results += [ExecResult(test_case_id=r.id, status=ExecStatus.infra_error,
                                               stderr=_why(reason, "not attempted"), execution_mode=mode, **stamp(0))
                                    for r in cases[i + 1:]]
                        break
                    continue
                if docker_failed:
                    stderr = attempt.history(stderr)
                    if not results and language == Language.python:
                        return fail("infra_error", stderr, first_tried=attempt.count)
                    # Docker stopped working: keep finished cases, do not attempt the rest.
                    results += [ExecResult(test_case_id=r.id, status=ExecStatus.infra_error,
                                           stderr=stderr, execution_mode=mode,
                                           **stamp(attempt.count if j == i else 0))
                                for j, r in enumerate(cases[i:], i)]
                    break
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
                    undecoded_sha256=undecoded, **stamp(attempt.count)))
    except (SandboxBusy, SandboxSetupError) as e:
        return fail("infra_error", str(e))
    except FileNotFoundError as e:
        return fail("infra_error", f"docker not available: {e}")
    return BatchResult(execution_mode=mode, compile=comp, results=results)
