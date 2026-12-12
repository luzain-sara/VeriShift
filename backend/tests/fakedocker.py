"""A FAKE `docker run` for batch-mode tests. It never starts a container or
executes any program: it writes the files the in-container batch script would
write, according to a scripted scenario."""
import subprocess
from pathlib import Path


def volume(cmd):
    return Path(cmd[cmd.index("-v") + 1].rsplit(":/work", 1)[0])


class FakeBatchDocker:
    def __init__(self, compile_rc=0, compile_err="", cases=None, docker_rc=0, docker_err=b"",
                 timeout_after=None):
        self.compile_rc, self.compile_err = compile_rc, compile_err
        self.cases = cases or {}           # index -> (rc, stdout, stderr, {outfile: content})
        self.docker_rc, self.docker_err = docker_rc, docker_err
        self.timeout_after = timeout_after  # simulate overall timeout after N cases
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd[1] == "kill":
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        if self.docker_rc == 125:
            return subprocess.CompletedProcess(cmd, 125, b"", self.docker_err)
        work = volume(cmd)
        meta = work / "meta"
        if (work / "program.cbl").exists():
            (meta / "compile_err").write_text(self.compile_err)
            (meta / "compile_rc").write_text(f"{self.compile_rc} 120")
            if self.compile_rc != 0:
                return subprocess.CompletedProcess(cmd, 0, b"", b"")
        keys = sorted(p.name for p in (work / "cases").iterdir())
        for i, key in enumerate(keys):
            if self.timeout_after is not None and i >= self.timeout_after:
                raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
            rc, out, err, files = self.cases.get(i, (0, f"out{i}\n", "", {}))
            (meta / key / "stdout").write_bytes(out.encode() if isinstance(out, str) else out)
            (meta / key / "stderr").write_bytes(err.encode())
            for name, content in files.items():
                (work / "cases" / key / name).write_bytes(content.encode())
            (meta / key / "rc").write_text(f"{rc} 5")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
