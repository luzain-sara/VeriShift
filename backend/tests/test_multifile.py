"""Multi-file support: static CALL linking and Python bundles. Nothing is executed."""
import pytest

from app import bundle
from app.executor import sandbox
from app.governance import sha
from app.pipeline.cobol_syntax import parse
from app.pipeline.contracts import GenericProtocol
from app.pipeline.intelligence import IntelligenceError, validate_candidate
from app.projects.dependencies import inventory, resolve_module, source_refs
from app.schemas import Language


def cobol(name, body="    CONTINUE.", using="", data="", tail=""):
    return (f"IDENTIFICATION DIVISION.\nPROGRAM-ID. {name}.\nDATA DIVISION.\n{data}"
            f"PROCEDURE DIVISION{using}.\n{body}\n{tail}")


FILES = {"app/MAIN.cbl": cobol("MAIN", '    CALL "RATES".\n    CALL "ROUNDER".\n    STOP RUN.'),
         "app/RATES.cbl": cobol("RATES", '    CALL "ROUNDER".\n    COPY DONE.'),
         "app/ROUNDER.cbl": cobol("ROUNDER", "    GOBACK.", tail="END PROGRAM ROUNDER.\n"),
         "copy/DONE.cpy": "    GOBACK.\n", "app/UNUSED.cbl": cobol("UNUSED")}


def test_entry_first_then_each_called_program_once_with_its_copybooks():
    out = resolve_module(FILES, "app/MAIN.cbl")
    assert out["supported"], out["issues"]
    assert out["used_files"] == ["app/MAIN.cbl", "app/RATES.cbl", "copy/DONE.cpy", "app/ROUNDER.cbl"]
    lines = out["source"].splitlines()
    assert [l.split()[-1] for l in lines if "END PROGRAM" in l] == ["MAIN.", "RATES.", "ROUNDER."]
    assert [l for l in lines if "PROGRAM-ID" in l] == ["PROGRAM-ID. MAIN.", "PROGRAM-ID. RATES.",
                                                       "PROGRAM-ID. ROUNDER."]
    # lines the linker added belong to no file
    added = [n for n, l in enumerate(lines, 1) if l.startswith("       END PROGRAM")]
    assert len(added) == 2 and source_refs(out["source_map"], added) == []
    called = lines.index("PROGRAM-ID. RATES.") + 1
    assert source_refs(out["source_map"], [called]) == [{"path": "app/RATES.cbl", "start_line": 2, "end_line": 2}]
    assert out == resolve_module(FILES, "app/MAIN.cbl")


def test_the_entry_point_decides_what_is_linked():
    assert resolve_module(FILES, "app/RATES.cbl")["used_files"] == ["app/RATES.cbl", "copy/DONE.cpy",
                                                                    "app/ROUNDER.cbl"]
    alone = resolve_module(FILES, "app/UNUSED.cbl")
    assert alone["source"] == FILES["app/UNUSED.cbl"]


@pytest.mark.parametrize("changes, code", [
    ({"app/ROUNDER.cbl": None}, "external_call"),
    ({"other/ROUNDER.cbl": cobol("ROUNDER")}, "external_call"),
    ({"app/ROUNDER.cbl": cobol("Rounder")}, "call_case_mismatch"),
    ({"app/ROUNDER.cbl": cobol("ROUNDER", '    CALL "RATES".')}, "call_cycle"),
    ({"app/ROUNDER.cbl": cobol("ROUNDER", "    CALL WS-NAME.")}, "dynamic_call"),
    ({"app/ROUNDER.cbl": cobol("ROUNDER", '    ENTRY "OTHER".')}, "unsupported_call"),
    ({"app/ROUNDER.cbl": cobol("ROUNDER", '    CANCEL "RATES".')}, "unsupported_call"),
    ({"app/ROUNDER.cbl": cobol("ROUNDER") + cobol("SECOND")}, "unsupported_call"),
    ({"app/ROUNDER.cbl": cobol("ROUNDER", "    EXEC SQL COMMIT END-EXEC.")}, "unsupported_construct"),
    ({"app/ROUNDER.cbl": "000100 IDENTIFICATION DIVISION.\n000200 PROGRAM-ID. ROUNDER.\n"}, "format_mismatch"),
    ({"copy/DONE.cpy": None}, "missing_copybook"),
    ({"app/ROUNDER.cbl": cobol("ROUNDER", '    CALL "SYSTEM".')}, "external_call"),
    ({"app/ROUNDER.cbl": cobol("ROUNDER", '    CALL "SYSTEM".'), "app/SYSTEM.cbl": cobol("SYSTEM")}, "external_call"),
    ({"app/ROUNDER.cbl": cobol("ROUNDER", '    CALL "CBL_X".'), "app/CBL.cbl": cobol("CBL_X")}, "external_call"),
])
def test_a_dependency_that_cannot_be_linked_blocks_the_module(changes, code):
    files = {k: v for k, v in (FILES | changes).items() if v is not None}
    out = resolve_module(files, "app/MAIN.cbl")
    assert not out["supported"] and out["source"] is None
    assert code in out["blocking_codes"], out["issues"]


def test_too_many_programs_are_refused():
    files = {f"P{i}.cbl": cobol(f"P{i}", f'    CALL "P{i + 1}".' if i < 25 else "    GOBACK.") for i in range(26)}
    assert "unsupported_call" in resolve_module(files, "P0.cbl")["blocking_codes"]


def test_inventory_reports_a_case_mismatch_and_not_a_resolved_call():
    files = {"m.cbl": cobol("M", '    CALL "SUB".'), "s.cbl": cobol("SUB")}
    assert inventory(files)["issues"] == []
    files["s.cbl"] = cobol("Sub")
    assert [i["code"] for i in inventory(files)["issues"]] == ["call_case_mismatch"]


def test_rules_are_not_derived_across_programs():
    linked = resolve_module(FILES, "app/MAIN.cbl")["source"]
    program = parse(linked)
    assert program.problems == [(1, "several programs in one source: rules and data flow are not analyzed "
                                    "across them")]


HEAD = "# verishift: python-bundle entry=main.py\n# verishift: file=main.py\nprint(1)\n"


def module(path, text="x = 1\n"):
    return f"# verishift: file={path}\n{text}"


def test_a_bundle_splits_into_its_modules():
    entry, files = bundle.parse(HEAD + module("pkg/tax.py"))
    assert entry == "main.py" and files == {"main.py": "print(1)\n", "pkg/tax.py": "x = 1\n"}
    assert bundle.parse("# verishift: notes\nprint(1)\n") is None


@pytest.mark.parametrize("source", [
    HEAD + module("../x.py"), HEAD + module("/etc/x.py"), HEAD + module("a\\b.py"), HEAD + module("C:/x.py"),
    HEAD + module("a-b.py"), HEAD + module("data.txt"), HEAD + module("x/../y.py"), HEAD + module(""),
    HEAD + module("json.py"), HEAD + module("os/x.py"), HEAD + module("main.py"), HEAD + module("Main.py"),
    HEAD + module("main/sub.py"), HEAD.replace("entry=main.py", "entry=other.py"),
    HEAD.replace("# verishift: file=main.py", "x = 1\n# verishift: file=main.py"),
    "# verishift: python-bundle\nprint(1)\n", HEAD + module("y.py", "from __future__ import annotations\n"),
    HEAD + "".join(module(f"m{i}.py") for i in range(bundle.MAX_FILES)),
    HEAD + module("aux.py"), HEAD + module("con.py"), HEAD + module("nul/x.py"), HEAD + module("com1.py"),
    HEAD + module("a" * 118 + ".py"), HEAD + module("Fees/a.py") + module("fees/b.py"),
])
def test_an_unsafe_or_ambiguous_bundle_is_rejected(source):
    with pytest.raises(bundle.BundleError):
        bundle.parse(source)


def test_only_a_bundle_changes_what_is_written_for_the_sandbox(tmp_path):
    for name, source in (("single", "print(1)\n"), ("bundle", HEAD + module("pkg/tax.py")),
                         ("bad", HEAD + module("../x.py"))):
        (tmp_path / name).mkdir()
        sandbox._write_source(tmp_path / name, Language.python, source)
    written = lambda name: sorted(p.relative_to(tmp_path / name).as_posix()
                                  for p in (tmp_path / name).rglob("*.py"))
    assert written("single") == written("bad") == ["src/program.py"]
    assert (tmp_path / "single/src/program.py").read_text() == "print(1)\n"
    assert written("bundle") == ["src/app/main.py", "src/app/pkg/tax.py", "src/program.py"]
    assert "invalid python bundle" in (tmp_path / "bad/src/program.py").read_text()


def test_every_dependency_and_module_is_part_of_the_approved_hash():
    linked = resolve_module(FILES, "app/MAIN.cbl")["source"]
    for path in ("app/ROUNDER.cbl", "copy/DONE.cpy"):
        changed = FILES | {path: FILES[path].replace("GOBACK", "STOP RUN")}
        assert sha(resolve_module(changed, "app/MAIN.cbl")["source"]) != sha(linked)
    whole = HEAD + module("pkg/tax.py")
    assert sha(whole) != sha(whole.replace("x = 1", "x = 2")) != sha(whole.replace("=main.py", "=pkg/tax.py"))


def test_a_bundle_may_import_its_own_modules_and_nothing_else():
    own = "# verishift: python-bundle entry=main.py\n# verishift: file=main.py\nfrom pkg import tax\nimport json\n" \
          + module("pkg/tax.py")
    validate_candidate(own, GenericProtocol())
    for bad in (own.replace("from pkg", "from requests"), own.replace("import json", "import runpy")):
        with pytest.raises(IntelligenceError):
            validate_candidate(bad, GenericProtocol())


def test_a_repair_may_not_change_which_modules_make_up_the_candidate():
    whole = HEAD + module("pkg/tax.py")
    assert bundle.layout(whole) == bundle.layout(whole.replace("x = 1", "x = 2"))
    for flattened in ("print(1)\n", HEAD, whole + module("extra.py"), HEAD + module("../x.py")):
        assert bundle.layout(flattened) != bundle.layout(whole)
