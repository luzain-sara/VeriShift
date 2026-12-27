"""Automatic translation of linked programs, with a scripted model. Nothing is executed."""
import json
from types import SimpleNamespace

import pytest

from app.pipeline.contracts import Budget, GenericProtocol
from app.pipeline.extraction import extract
from app.pipeline.intelligence import GoogleGeminiGateway, IntelligenceError, modernize, suggest_repair
from app.pipeline.multifile import module_paths
from app.projects.dependencies import LinkedProgram, linked_programs, resolve_module, source_refs
from tests.test_multifile import FILES
from tests.test_multifile_docker import BILL, ENTRY, PENALTY, PROJECT, linked, translation


class Model:
    def __init__(self, answer):
        self.answer, self.prompts = answer, []
        self.models = SimpleNamespace(generate_content=self._generate)

    def _generate(self, **kw):
        self.prompts.append(kw["contents"])
        return SimpleNamespace(usage_metadata=None, text=json.dumps(self.answer))

    def gateway(self):
        return GoogleGeminiGateway(model="fake-model", client=self, attempts=1)


def translate(answer, source=None):
    model = Model(answer)
    result = modernize(source or linked(), GenericProtocol(), [], gemini=model.gateway(), budget=Budget())
    return result, model.prompts[0]


PENALTY_COBOL = PROJECT["src/PENALTY.cbl"]


def test_the_server_assembles_one_module_per_program():
    result, prompt = translate(translation())
    lines = result.candidate.splitlines()
    assert lines[0] == "# verishift: python-bundle entry=bill.py"
    assert [l for l in lines if l.startswith("# verishift: file=")] == ["# verishift: file=bill.py",
                                                                       "# verishift: file=penalty.py"]
    [rule] = result.rules
    assert lines[rule.python_lines[0] - 1] == "    return 500 if days > 30 else 0"
    assert "IF DAYS-LATE > 30" in linked().splitlines()[rule.cobol_lines[0] - 1]
    assert "one module for each" in prompt and '"imports": ["penalty.py"]' in prompt
    assert "Generate a single Python" not in prompt
    [note] = [u for u in result.uncertainties if u.startswith("Module correspondence: ")]
    assert "-> bill.py [entry], calls PENALTY; PENALTY (" in note and note.endswith("-> penalty.py.")


def changed(**updates):
    return translation() | updates


def modules(bill=BILL, penalty=PENALTY):
    return [{"path": "bill.py", "source": bill}, {"path": "penalty.py", "source": penalty}]


@pytest.mark.parametrize("answer, code", [
    (changed(modules=modules()[:1]), "module_mapping"),
    (changed(modules=modules() + [{"path": "extra.py", "source": "x = 1\n"}]), "module_mapping"),
    (changed(modules=modules() + modules()[1:]), "module_mapping"),
    (changed(modules=modules(penalty=PENALTY + "# verishift: file=evil.py\n")), "module_mapping"),
    (changed(modules=modules(bill=BILL + 'x = """\n', penalty='"""\n' + PENALTY)), "candidate_syntax"),
    (changed(modules=modules(bill="print(1)\n")), "module_dependencies"),
    (changed(modules=modules(penalty="import bill\n" + PENALTY)), "module_dependencies"),
    (changed(modules=modules(bill="import requests\n" + BILL)), "candidate_dependency"),
    (changed(rules=[translation()["rules"][0] | {"cobol_lines": [1, len(linked().splitlines())]}]), "source_mapping"),
    (changed(rules=[translation()["rules"][0] | {"python_lines": [99]}]), "source_mapping"),
])
def test_a_translation_that_does_not_correspond_is_refused(answer, code):
    with pytest.raises(IntelligenceError) as refused:
        translate(answer)
    assert refused.value.code == code


def test_a_single_program_is_translated_as_before():
    source = PROJECT["src/PENALTY.cbl"]
    assert linked_programs(source) is None
    answer = {"explanation": "Synthetic.", "candidate": "print(1)\n", "rules": []}
    result, prompt = translate(answer, source)
    assert result.candidate == "print(1)\n"
    assert prompt.startswith("Generate a single Python 3.11") and "one module for each" not in prompt


def test_module_names_are_safe_and_distinct():
    def paths(*names):
        return module_paths([LinkedProgram(n, 1, 1, ()) for n in names])

    assert list(paths("CALC-FEE", "JSON", "AUX", "1ST", "CLASS").values()) == [
        "calc_fee.py", "cobol_json.py", "cobol_aux.py", "cobol_1st.py", "cobol_class.py"]
    with pytest.raises(IntelligenceError):
        paths("A-B", "A_B")


def test_a_bundle_repair_is_asked_to_keep_the_bundle():
    bundle_text = translate(translation())[0].candidate
    model = Model({"candidate": bundle_text, "reason": "Synthetic."})
    suggest_repair(linked(), bundle_text, {}, GenericProtocol(), [], gemini=model.gateway(), budget=Budget())
    assert "keeping" in model.prompts[0] and "Generate a single Python" not in model.prompts[0]


def test_rules_are_read_program_by_program_with_true_line_numbers():
    project = resolve_module(PROJECT, ENTRY)
    report = extract(project["source"])
    [rule] = [r for r in report["rules"] if r["condition_text"]]
    assert rule["contracts"] == [] and "IF DAYS-LATE > 30" in project["source"].splitlines()[rule["lines"][0] - 1]
    assert source_refs(project["source_map"], rule["lines"])[0]["path"] == "src/PENALTY.cbl"
    assert any("No contract derived" in note for note in report["limitations"])
    assert [p.name for p in linked_programs(resolve_module(FILES, "app/MAIN.cbl")["source"])] == [
        "MAIN", "RATES", "ROUNDER"]


def test_an_unsupported_statement_in_a_called_program_is_named():
    files = PROJECT | {"src/PENALTY.cbl": PENALTY_COBOL.replace("    GOBACK.", "    SORT WORK-FILE.\n           GOBACK.")}
    report = extract(resolve_module(files, ENTRY)["source"])
    assert any(item["construct"].startswith("PENALTY: ") and "SORT" in item["construct"]
               for item in report["unsupported"]), report["unsupported"]
    clean = extract(linked())["unsupported"]
    assert clean == []  # neither the linked CALL nor the END PROGRAM lines are reported
