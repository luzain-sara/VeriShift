"""Review summaries from validated existing v1 evidence; no new approval mechanism."""
import hashlib
import json

from app.reports import EvidenceReport, validate_versioned
from app.schemas import ExecStatus, Run
from .contracts import source_sha256
from .verification import missing_outputs, report_from_results, unrecorded_bytes, without_ambiguous_matches


SUITE_BINDING = 'Input-suite SHA256: '
NOTHING_EXECUTED = 'No program was executed in the sandbox; execution_mode names the configured sandbox only.'
# The statuses that mean a program ran to an outcome. compile_error and infra_error mean it did not.
_RAN = (ExecStatus.ok, ExecStatus.runtime_error, ExecStatus.timeout)


def unparsed_python(result) -> bool:
    """The interpreter was launched and rejected the file, so none of the program's code ran.
    A SyntaxError the program raises while running has a "Traceback" header instead."""
    text = result.stderr.lstrip()
    return (result.status == ExecStatus.runtime_error and not result.stdout
            and text.startswith('File "/src/program.py"')
            and any(line.startswith(("SyntaxError:", "IndentationError:", "TabError:")) for line in text.splitlines()))


def observed_execution(verification) -> dict:
    """What the recorded results show was executed. A report's execution_mode only names the
    configured sandbox: it is stamped before anything runs."""
    cases = verification.cases if verification else []
    ran = [(c.cobol.status in _RAN, c.python.status in _RAN and not unparsed_python(c.python)) for c in cases]
    both = sum(cobol and python for cobol, python in ran)
    any_ran = any(cobol or python for cobol, python in ran)
    coverage = 'none' if not any_ran else 'complete' if both == len(cases) else 'partial'
    return {'coverage': coverage, 'cases_total': len(cases), 'cases_executed': both}


def test_suite_sha256(cases) -> str:
    payload = [case.model_dump(mode='json') for case in cases]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False).encode('utf-8')).hexdigest()


def build_review_report(run: Run, *, approval: bool = True) -> dict:
    """approval=False lists only the reasons the evidence does not belong to this run. Evidence that is
    merely unapprovable (a required file missing, unknown bytes) still has to be shown and repairable."""
    run = Run.model_validate(run.model_dump(mode='json'))
    if run.evidence is None:
        return {'run_id': run.id, 'status': run.status.value, 'ready_for_human_review': False,
                'issues': ['No versioned evidence is available.'], 'execution_mode': None,
                'behavioral_equivalence_proven': False}
    evidence = EvidenceReport.model_validate(run.evidence)
    issues = []
    bindings = [item[len(SUITE_BINDING):] for item in evidence.limitations if item.startswith(SUITE_BINDING)]
    if bindings != [test_suite_sha256(run.test_cases or [])]:
        issues.append('Input suite fingerprint is missing or differs from the verified snapshot.')
    if evidence.run_id != run.id or evidence.candidate_sha256 != source_sha256(run.python_source or ''):
        issues.append('Evidence belongs to a different run or candidate.')
    stored = evidence.verification
    verified = without_ambiguous_matches(stored)[0] if stored else None
    if verified is None:
        issues.append('Differential verification is missing.')
    else:
        if verified.cobol_sha256 != source_sha256(run.cobol_source):
            issues.append('COBOL source differs from the verified reference.')
        try:
            rebuilt = report_from_results(run.cobol_source, run.python_source or '', list(run.test_cases or []),
                cobol_results=[c.cobol for c in verified.cases], python_results=[c.python for c in verified.cases],
                policy=verified.policy)
            if without_ambiguous_matches(rebuilt)[0].model_dump(mode='json') != verified.model_dump(mode='json'):
                issues.append('Verification verdicts/counts differ from raw execution evidence.')
        except ValueError:
            issues.append('Verification source, cases or execution provenance is inconsistent.')
    for kind in ('verification', 'mutation'):
        stored = getattr(run, kind)
        nested = getattr(evidence, kind)
        if stored is not None and validate_versioned(kind, stored) != (nested.model_dump(mode='json') if nested else None):
            issues.append(f'Top-level {kind} differs from nested evidence.')
    # A missing required output blocks approval whatever the verdict: a one-sided omission is a
    # mismatch in a completed run, which a reviewer could otherwise approve.
    declared = {case.id: case.output_files for case in run.test_cases or []}
    for compared in verified.cases if verified and approval else []:
        for name, who in missing_outputs(declared.get(compared.test_case_id, []), compared.cobol, compared.python):
            issues.append(f'Test {compared.test_case_id}: required output file {name!r} was not written by {who}.')
    if approval and any(map(unrecorded_bytes, (r for c in (verified.cases if verified else [])
                                                for r in (c.cobol, c.python)))):
        issues.append('Output recorded without byte identity contains replacement characters; '
                      'the original bytes are unknown. Verify again before approving.')
    verified_ids = {c.test_case_id for c in verified.cases} if verified else set()
    accepted = [g for g in evidence.generated_tests if g.accepted]
    if any(g.id not in verified_ids for g in accepted):
        issues.append('Some accepted generated tests are outside the final verified suite.')
    case_map = {case.id: case for case in run.test_cases or []}
    if any(g.id != g.case.id or case_map.get(g.id) != g.case or g.case.origin != 'generated'
           or not g.kills_target or not g.target_mutant_ids for g in accepted):
        issues.append('Accepted generated-test inputs or distinguishing claims differ from the verified suite.')
    mutation = evidence.mutation
    if mutation is not None:
        targets = {m.id: m for m in mutation.mutants}
        if any(not set(g.target_mutant_ids) <= targets.keys() or not any(
                g.id in targets[t].killed_by for t in g.target_mutant_ids if t in targets) for g in accepted):
            issues.append('Accepted generated target claims lack supporting final mutation evidence.')
    coverage = observed_execution(verified)['coverage']
    if coverage == 'none':
        notice = NOTHING_EXECUTED
    elif evidence.execution_mode == 'mock':
        notice = 'MOCK runtime evidence; no real sandbox execution.'
    elif coverage == 'partial':
        notice = 'Sandbox execution was incomplete; some cases did not run.'
    else:
        notice = 'Sandbox execution recorded; this does not establish complete equivalence.'
    return {'run_id': run.id, 'status': run.status.value,
            'ready_for_human_review': run.status == 'completed' and not issues,
            'execution_mode': evidence.execution_mode,
            'real_execution': evidence.execution_mode == 'docker' and coverage == 'complete',
            'notice': notice,
            'candidate_sha256': evidence.candidate_sha256,
            'verification': {'total': verified.total, 'matched': verified.matched,
                             'mismatched': verified.mismatched, 'errored': verified.errored} if verified else None,
            'mutation': {'total': mutation.total, 'killed': mutation.killed, 'survived': mutation.survived,
                         'invalid': mutation.invalid, 'timeout': mutation.timeout, 'score': mutation.score,
                         'completeness': mutation.completeness.model_dump(mode='json') if mutation.completeness else None,
                         } if mutation else None,
            'generated_tests': {'proposed': len(evidence.generated_tests), 'accepted': len(accepted)},
            'issues': issues, 'limitations': [item for item in evidence.limitations if not item.startswith(SUITE_BINDING)],
            'behavioral_equivalence_proven': False, 'final_decision': None}
