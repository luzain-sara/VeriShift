"""A FAKE `docker` for executor tests. It never starts a container or executes any
program: it returns scripted exit codes and output, and writes the output files the
program would leave in its /work directory. It only imitates how we EXPECT Docker to
behave (markers, failures, kill/rm results); passing tests do not prove that it does."""
import base64
import re
import shlex
import subprocess
from pathlib import Path


def mounts(cmd):
    """{container path: (host path, "rw" | "ro")} from the -v flags of a docker command."""
    out = {}
    for i, x in enumerate(cmd):
        if x == "-v":
            host, target, access = cmd[i + 1].rsplit(":", 2)
            out[target] = (Path(host), access)
    return out


def volume(cmd):
    """The host folder a fake may put files in: a case's inputs, or the build folder."""
    found = mounts(cmd)
    return (found.get("/in") or found["/work"])[0]


def output_block(cmd):
    """What the real wrapper sends back for the declared outputs, read from that host folder."""
    name = cmd[cmd.index("--name") + 1]
    declared = re.findall(r"send (\d+) (\S+?); ", shlex.split(cmd[-1].split("sh -c ", 1)[-1])[0]
                          if cmd[-1].startswith("exec timeout") else cmd[-1])
    if "/in" not in mounts(cmd):
        return b""
    out = f"{name}:outputs ok\n".encode()
    for index, quoted in declared:
        path = volume(cmd) / shlex.split(quoted)[0].rsplit("/", 1)[-1]
        if path.is_symlink() or (path.exists() and not path.is_file()):
            state, data = "unreadable", b""
        elif path.exists():
            state, data = "ok", base64.b64encode(path.read_bytes())
        else:
            state, data = "missing", b""
        out += f"{name}:file {index} {state} ".encode() + data + b"\n"
    return out + f"{name}:end\n".encode()


def markers(cmd, program=None):
    """What the real wrapper has printed once it is running: ":started", then ":program" just before
    the program itself. program=None: as the script in `cmd` would (not after a failed compile)."""
    name = cmd[cmd.index("--name") + 1].encode()
    if program is None:
        program = "$m:program" in cmd[-1]
    return name + b":started\n" + (name + b":program\n" if program else b"")


def ran(cmd, rc=0, out=b"", err=b"", finished=True, program=None):
    """Result of a container that really started: stderr carries the wrapper's markers.
    finished=False: the wrapper never reported its exit (killed, or Docker went away)."""
    name = cmd[cmd.index("--name") + 1].encode()
    end = name + b":finished\n" if finished else b""
    if program is None and rc == 97 and "cobc" in cmd[-1]:
        program = False  # the compile failed, so the program was never launched
    block = output_block(cmd) if finished else b""
    return subprocess.CompletedProcess(cmd, rc, out, markers(cmd, program) + block + err + end)


def overran(cmd, output=None):
    """The host deadline passed while the program was running. A TimeoutExpired without these markers
    means that Docker never said it started anything."""
    return subprocess.TimeoutExpired(cmd, 1, output=output, stderr=markers(cmd))


def not_started(cmd, rc, err=b""):
    """`docker run` failed before any container code ran, so there are no markers."""
    return subprocess.CompletedProcess(cmd, rc, b"", err)


class FakeBatchDocker:
    """docker_rc/docker_err: `docker run` number `docker_fails_from` (0 = first) and all
    later ones fail without starting. daemon_up: answer to `docker info`."""

    def __init__(self, compile_rc=0, compile_err="", cases=None, docker_rc=0, docker_err=b"",
                 timeout_after=None, compile_timeout=False, docker_fails_from=0, daemon_up=True):
        self.docker_fails_from, self.daemon_up = docker_fails_from, daemon_up
        self.runs = 0
        self.compile_rc, self.compile_err = compile_rc, compile_err
        self.cases = cases or {}           # index -> (rc, stdout, stderr, {outfile: content})
        self.docker_rc, self.docker_err = docker_rc, docker_err
        self.timeout_after = timeout_after  # cases from this index on hit the time limit
        self.compile_timeout = compile_timeout
        self.calls = []
        self.n = 0                          # cases started so far

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd[1] == "info":
            return subprocess.CompletedProcess(cmd, 0 if self.daemon_up else 1, b"", b"")
        if cmd[1] in ("kill", "rm"):
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        self.runs += 1
        if self.docker_rc and self.runs > self.docker_fails_from:
            return not_started(cmd, self.docker_rc, self.docker_err)
        if "cobc" in cmd[-1]:
            if self.compile_timeout:  # the compiler was running
                raise subprocess.TimeoutExpired(cmd, kw.get("timeout"), stderr=markers(cmd, False))
            return ran(cmd, self.compile_rc, b"", self.compile_err.encode())
        i, self.n = self.n, self.n + 1
        if self.timeout_after is not None and i >= self.timeout_after:  # the program was running
            raise overran(cmd)
        rc, out, err, files = self.cases.get(i, (0, f"out{i}\n", "", {}))
        for name, content in files.items():
            (volume(cmd) / name).write_bytes(content.encode())
        return ran(cmd, rc, out.encode(), err.encode())
