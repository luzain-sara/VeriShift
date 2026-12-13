"""Windows: a program on a Docker Desktop bind mount can leave files marked read-only, which plain
rmtree cannot delete. No Docker here; the read-only attribute and the links are made by the test."""
import os
import stat
import subprocess
from pathlib import Path

import pytest

from app.executor import sandbox
from app.schemas import ExecStatus, Language, TestCase
from tests.fakedocker import ran, volume

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows read-only attribute and junctions")


def read_only(path: Path) -> None:
    os.chmod(path, stat.S_IREAD)


def is_read_only(path: Path) -> bool:
    return bool(os.stat(path).st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)


def outside_target(tmp_path: Path) -> tuple[Path, Path]:
    outside = tmp_path / "outside"
    outside.mkdir()
    keep = outside / "keep.txt"
    keep.write_text("keep")
    read_only(keep)
    return outside, keep


def junction(link: Path, target: Path) -> None:
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


def test_read_only_files_and_folders_are_removed_and_link_targets_are_untouched(tmp_path):
    outside, keep = outside_target(tmp_path)
    seen = []

    def runner(cmd, **kw):
        if cmd[1] != "run":
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        work = volume(cmd)
        seen.append(work.parent)
        (work / "OUT").write_text("x")
        read_only(work / "OUT")
        (work / "sub").mkdir()
        (work / "sub" / "f").write_text("y")
        read_only(work / "sub" / "f")
        read_only(work / "sub")
        junction(work / "link", outside)
        junction(work / "sub2", outside)
        return ran(cmd)

    r = sandbox.run_case(Language.python, "x", TestCase(id="t", output_files=["OUT"]), runner=runner)
    assert r.status == ExecStatus.ok and r.output_files == {"OUT": "x"}
    assert not seen[0].exists()
    assert keep.read_text() == "keep" and is_read_only(keep)
    os.chmod(keep, stat.S_IWRITE)


def test_nothing_outside_the_sandbox_folder_is_changed(tmp_path):
    outside, keep = outside_target(tmp_path)
    root = tmp_path / "verishift-root"
    root.mkdir()
    junction(root / "link", outside)
    handler = sandbox._retry_read_only(root)
    for path in (keep, root / "link" / "keep.txt", root / ".." / "outside" / "keep.txt"):
        handler(os.unlink, str(path), (PermissionError, PermissionError(13, "denied"), None))
        assert keep.exists() and is_read_only(keep), path
    os.chmod(keep, stat.S_IWRITE)
