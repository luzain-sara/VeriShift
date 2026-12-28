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
    (changed(rules=[translation()["rules"][0] | {"python_first": "no such line"}]), "source_mapping"),
])
def test_a_translation_that_does_not_correspond_is_refused(answer, code):
    with pytest.raises(IntelligenceError) as refused:
        translate(answer)
    assert refused.value.code == code


class Answers(Model):
    """Gives the translation first, then each correction in turn."""
    def __init__(self, *answers):
        super().__init__(None)
        self.answers = list(answers)

    def _generate(self, **kw):
        self.answer = self.answers.pop(0)
        return super()._generate(**kw)


def anchors(**lines):
    rule = translation()["rules"][0]
    return {"rules": [{"id": rule["id"], "cobol_lines": rule["cobol_lines"],
                       "python_lines": [2]} | lines]}


BAD_ANCHOR = changed(rules=[translation()["rules"][0] | {"python_first": "return 0  # not in the module"}])


def test_the_model_is_given_the_line_numbers():
    prompt = translate(translation())[1]
    first = linked().splitlines()[0]
    assert json.dumps(f"1| {first}")[1:-1] in prompt and "do not count lines yourself" in prompt


def test_an_invalid_line_reference_is_corrected_once():
    model = Answers(BAD_ANCHOR, anchors())
    result = modernize(linked(), GenericProtocol(), [], gemini=model.gateway(), budget=Budget())
    good = translate(translation())[0]
    assert result.candidate == good.candidate and result.rules == good.rules
    assert any("corrected by a second model request" in note for note in result.uncertainties)
    assert len(model.prompts) == 2 and "not in the module" in model.prompts[1] and "1| " in model.prompts[1]


@pytest.mark.parametrize("correction", [
    anchors(python_lines=[98]), anchors(python_lines=[]), anchors(id="another-rule"),
    anchors(cobol_lines=[2, 1]), {"rules": []},
])
def test_a_correction_that_is_still_invalid_is_refused(correction):
    model = Answers(BAD_ANCHOR, correction)
    with pytest.raises(IntelligenceError) as refused:
        modernize(linked(), GenericProtocol(), [], gemini=model.gateway(), budget=Budget())
    assert refused.value.code == "source_mapping" and len(model.prompts) == 2


def test_a_correction_without_budget_keeps_the_first_refusal():
    model = Answers(BAD_ANCHOR)
    with pytest.raises(IntelligenceError) as refused:
        modernize(linked(), GenericProtocol(), [], gemini=model.gateway(), budget=Budget(max_api_calls=1))
    assert refused.value.code == "source_mapping" and len(model.prompts) == 1


def test_a_single_program_reference_is_corrected_too():
    rule = {"id": "R1", "description": "Synthetic.", "cobol_lines": [999], "python_lines": [1],
            "python_first": "print(1)", "python_last": "print(1)",
            "condition": "none", "expected_behavior": "preserve"}
    model = Answers({"explanation": "Synthetic.", "candidate": "print(1)\n", "rules": [rule]},
                    {"rules": [{"id": "R1", "cobol_lines": [1], "python_lines": [1]}]})
    result = modernize(PENALTY_COBOL, GenericProtocol(), [], gemini=model.gateway(), budget=Budget())
    assert result.rules[0].cobol_lines == (1,) and len(model.prompts) == 2


REPEATED = PENALTY + "\n\ndef unused():\n    return 500 if days > 30 else 0\n"


def test_the_server_finds_the_quoted_lines_whatever_numbers_the_model_gave():
    wrong = changed(rules=[translation()["rules"][0] | {"python_lines": [1]}])
    result, _ = translate(wrong)
    [rule] = result.rules
    assert [result.candidate.splitlines()[n - 1] for n in rule.python_lines] == ["    return 500 if days > 30 else 0"]
    assert not any("second model request" in note for note in result.uncertainties)


@pytest.mark.parametrize("first", ["return 500 if days > 30 else 0", "no such line", ""])
def test_an_ambiguous_or_missing_quote_is_corrected_once_never_guessed(first):
    rule = translation()["rules"][0] | {"python_first": first, "python_last": first, "python_lines": [1]}
    answer = changed(modules=modules(penalty=REPEATED), rules=[rule])
    model = Answers(answer, anchors(python_lines=[2]))
    result = modernize(linked(), GenericProtocol(), [], gemini=model.gateway(), budget=Budget())
    assert len(model.prompts) == 2 and any("second model request" in note for note in result.uncertainties)


SINGLE = "total = 0\nif total > 30:\n    print(500)\nelse:\n    print(0)\n"


def single(**rule):
    base = {"id": "R1", "description": "Synthetic.", "cobol_lines": [1], "python_lines": [1],
            "python_first": "if total > 30:", "python_last": "print(500)",
            "condition": "total > 30", "expected_behavior": "500"}
    return {"explanation": "Synthetic.", "candidate": SINGLE, "rules": [base | rule]}


def translate_single(*answers):
    model = Answers(*answers)
    result = modernize(PENALTY_COBOL, GenericProtocol(), [], gemini=model.gateway(), budget=Budget())
    return result, model.prompts


def test_a_single_program_quote_overrides_a_wrong_in_range_number():
    result, prompts = translate_single(single())
    assert result.rules[0].python_lines == (2, 3) and len(prompts) == 1
    assert "python_first" in prompts[0] and "python_first" not in result.rules[0].model_dump()
    assert not any("second model request" in note for note in result.uncertainties)


@pytest.mark.parametrize("first", ["total = 1", "", "print(0)"])
def test_a_single_program_bad_quote_is_corrected_once(first):
    answer = single(python_first=first)
    fixed = {"rules": [{"id": "R1", "cobol_lines": [1], "python_lines": [2, 3]}]}
    result, prompts = translate_single(answer, fixed)
    assert result.rules[0].python_lines == (2, 3) and len(prompts) == 2


def test_a_correction_still_runs_after_the_primary_model_failed():
    """The default run budget, with a translation that already used two requests."""
    class Overloaded(Exception):
        code, status = 503, "UNAVAILABLE"

    answers = [single(python_first="no such line"), {"rules": [{"id": "R1", "cobol_lines": [1],
                                                             "python_lines": [2, 3]}]}]
    asked = []

    def generate_content(**kw):
        asked.append(kw["model"])
        if kw["model"] == "fake-model":
            raise Overloaded()
        return SimpleNamespace(usage_metadata=None, text=json.dumps(answers.pop(0)))

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    gateway = GoogleGeminiGateway(model="fake-model", client=client, sleep=lambda _: None)
    result = modernize(PENALTY_COBOL, GenericProtocol(), [], gemini=gateway, budget=Budget())
    assert result.rules[0].python_lines == (2, 3)
    assert asked == ["fake-model", "gemini-3.1-flash-lite", "gemini-3.1-flash-lite"]


def test_a_single_program_ambiguous_quote_is_never_guessed():
    repeated = single(python_first="print(0)", python_last="print(0)")
    repeated["candidate"] = SINGLE + "print(0)\n"
    still_wrong = {"rules": [{"id": "R1", "cobol_lines": [1], "python_lines": [99]}]}
    with pytest.raises(IntelligenceError) as refused:
        translate_single(repeated, still_wrong)
    assert refused.value.code == "source_mapping"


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
