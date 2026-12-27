"""Bounded core coordinator. No startup registration or host execution."""
from __future__ import annotations

import os
from threading import Lock

from app.reports import ComparisonPolicy, EvidenceReport
from app.schemas import RunResultsUpdate
from .contracts import ON_RESULT, Budget, BudgetExceeded, Executor, GeminiGateway, ProtocolSpec, RuleContract, RunStore, protocol_for, source_sha256
from .cobol_syntax import parse
from .gaps import strengthen
from .line_gaps import strengthen_lines
from .intelligence import IntelligenceError, modernize
from .. import bundle
from ..projects.dependencies import linked_programs
from .extraction import extract
from .multifile import correspondence_note
from .mutation import ON_MUTANT, accounting, completeness, is_partial, mutate, retest_mutations
from .verification import BatchExecutor, missing_outputs, report_from_results, verify
from .review import NOTHING_EXECUTED, SUITE_BINDING, observed_execution, test_suite_sha256
from .semantics import refine_mappings

# One process-wide coordinator lock avoids concurrent writes through the minimal RunStore.
# Distributed workers must use a durable atomic claim in the production RunStore adapter.
_PIPELINE_LOCK = Lock()


class PipelineConflict(RuntimeError):
    pass


class PipelineFailure(RuntimeError):
    pass


# Sanitized IntelligenceError codes raised by the gateway and modernize(); anything else is reported generically.
_INTELLIGENCE_CODES = frozenset({
    'configuration', 'dependency', 'input_budget', 'quota', 'transient', 'api_failure', 'token_overrun',
    'invalid_response', 'candidate_syntax', 'candidate_protocol', 'candidate_dependency', 'source_mapping',
    'module_mapping', 'module_dependencies', 'module_names'})


class RunCancelled(RuntimeError):
    """A person asked for the run to stop."""


def _failure_label(error: Exception) -> str:
    """Class name for the persisted message; an IntelligenceError also keeps its allowlisted code."""
    name = type(error).__name__
    if isinstance(error, IntelligenceError):
        code = getattr(error, 'code', None)
        return f"{name}: {code if isinstance(code, str) and code in _INTELLIGENCE_CODES else 'unrecognized'}"
    return name


def extended_mutations_enabled() -> bool:
    """Opt-in operators. Off by default so the validated v1 mutant set and scores stay comparable."""
    return os.environ.get('VERISHIFT_EXTENDED_MUTATIONS') == '1'


def _rules(metadata, cobol, candidate):
    rules = []
    bound_ids = set()
    digest = source_sha256(candidate)
    for item in metadata or []:
        data = dict(item)
        mapped_candidate = data.pop('candidate_sha256', None)
        if mapped_candidate == digest:
            bound_ids.add(data.get('id'))
        if mapped_candidate != digest:
            data['python_lines'] = []
            data['uncertainties'] = [*data.get('uncertainties', []),
                                     'Python mapping not bound to the current candidate; mapping cleared.']
        data.setdefault('condition', 'Not supplied by existing metadata')
        data.setdefault('expected_behavior', data.get('description', 'Not supplied'))
        rule = RuleContract.model_validate(data)
        rule.validate_sources(cobol, candidate)
        rules.append(rule)
    if len({r.id for r in rules}) != len(rules):
        raise ValueError('duplicate rule IDs')
    if candidate.strip() and bound_ids and bundle.layout(candidate) is None:
        refined = {r.id: r for r in refine_mappings(cobol, candidate, [r for r in rules if r.id in bound_ids])}
        rules = [refined.get(r.id, r) for r in rules]
    return rules


def run_pipeline(run_id: int, *, store: RunStore, gemini: GeminiGateway,
                 execute: Executor, budget: Budget) -> EvidenceReport:
    """Automatic dispatch retained for callers of the original coordinator interface."""
    return _run_pipeline(run_id, store=store, gemini=gemini, execute=execute, budget=budget, mode='auto')


def initial_modernization(run_id: int, *, store: RunStore, gemini: GeminiGateway,
                          execute: Executor, budget: Budget) -> EvidenceReport:
    """Start a persisted run that has no Python candidate yet."""
    return _run_pipeline(run_id, store=store, gemini=gemini, execute=execute, budget=budget, mode='initial')


def reverify_candidate(run_id: int, *, store: RunStore, gemini: GeminiGateway,
                       execute: Executor, budget: Budget) -> EvidenceReport:
    """Verify the persisted actual candidate; never translate over a human edit."""
    return _run_pipeline(run_id, store=store, gemini=gemini, execute=execute, budget=budget, mode='reverify')


def verify_candidate(run_id: int, *, store: RunStore, execute: Executor, budget: Budget) -> EvidenceReport:
    """Run the stored candidate against the stored tests again. No model is used and no test is added."""
    return _run_pipeline(run_id, store=store, gemini=None, execute=execute, budget=budget, mode='verify')


def translate_candidate(run_id: int, *, store: RunStore, gemini: GeminiGateway, budget: Budget) -> None:
    """Translate a persisted run and stop. Nothing is executed, so no evidence is produced."""
    if not _PIPELINE_LOCK.acquire(blocking=False):
        raise PipelineConflict('another pipeline is running in this process')
    claimed = False
    try:
        original = store.get(run_id).model_copy(deep=True)
        if original.status == 'running' or original.python_source is not None:
            raise PipelineConflict('translation requires a run that has no Python candidate')
        cobol = original.cobol_source
        store.update(run_id, RunResultsUpdate(status='running', progress={'stage': 'translating'}))
        claimed = True
        result = modernize(cobol, protocol_for(cobol), _rules(original.business_rules, cobol, ''),
                           gemini=gemini, budget=budget)
        requested = getattr(store, 'cancel_requested', None)
        if requested and requested(run_id):
            raise RunCancelled('cancelled')
        digest = source_sha256(result.candidate)
        store.update(run_id, RunResultsUpdate(
            status='pending', python_source=result.candidate,
            business_rules=[r.model_dump(mode='json') | {'candidate_sha256': digest} for r in result.rules],
            unsupported_constructs=[item.model_dump(mode='json') for item in result.unsupported_constructs],
            progress={'stage': 'translated', 'message': 'Translated. Nothing has been executed or verified yet.'}))
    except PipelineConflict:
        raise
    except Exception as error:
        if claimed:  # class names and allowlisted codes only, as in the full pipeline
            detail = getattr(error, 'detail', None) if isinstance(error, IntelligenceError) else None
            message = f'Pipeline stopped ({_failure_label(error)}).' + (f' {detail}' if detail else '')
            store.update(run_id, RunResultsUpdate(status='failed', progress={'stage': 'translating', 'message': message}))
        raise PipelineFailure(f"Pipeline stopped ({_failure_label(error)}).") from None
    finally:
        _PIPELINE_LOCK.release()


def _run_pipeline(*args, **kwargs):
    token = ON_MUTANT.set(None)
    try:
        return _pipeline(*args, **kwargs)
    finally:
        ON_MUTANT.reset(token)


def _pipeline(run_id: int, *, store: RunStore, gemini: GeminiGateway,
                  execute: Executor, budget: Budget, mode: str) -> EvidenceReport:
    """Modernize if needed, verify, challenge, strengthen, rescore and publish v1 evidence.

    Existing candidates (including human edits) are never retranslated or repaired implicitly.
    Partial evidence is retained on budget failure. No execution mode is invented before results.
    """
    if not _PIPELINE_LOCK.acquire(blocking=False):
        raise PipelineConflict('another pipeline is running in this process')
    claimed = False
    baseline = None
    mutations = None
    gap = None
    limitations = []
    candidate = None
    cases = []
    stage = 'starting'
    try:
        original = store.get(run_id).model_copy(deep=True)
        if original.status == 'running':
            raise PipelineConflict('run is already running')
        cobol = original.cobol_source
        candidate = original.python_source
        if mode == 'initial' and candidate is not None:
            raise PipelineConflict('initial modernization requires no existing Python candidate')
        if mode in ('reverify', 'verify') and (candidate is None or not candidate.strip()):
            raise PipelineConflict('candidate reverification requires an existing nonempty Python candidate')
        expected_candidate = candidate
        expected_suite = test_suite_sha256(original.test_cases or [])

        def check_cancelled():
            requested = getattr(store, 'cancel_requested', None)
            if requested and requested(run_id):
                raise RunCancelled('cancelled')

        def guarded(delegate):
            def call(*args, **kwargs):
                check_cancelled()  # no new execution starts after a cancellation request
                return delegate(*args, **kwargs)
            return call

        # A batch backend keeps its wrapper, or COBOL would compile once per case again.
        checked_execute = (BatchExecutor(guarded(execute.execute)) if isinstance(execute, BatchExecutor)
                           else guarded(execute))

        def write(**fields):
            nonlocal expected_candidate, expected_suite
            current = store.get(run_id)
            if current.cobol_source != cobol or current.python_source != expected_candidate:
                raise PipelineConflict('source changed during pipeline; stale results were not published')
            if test_suite_sha256(current.test_cases or []) != expected_suite:
                raise PipelineConflict('input suite changed during pipeline; stale results were not published')
            store.update(run_id, RunResultsUpdate(**fields))
            if 'python_source' in fields:
                expected_candidate = fields['python_source']
            if 'test_cases' in fields:
                expected_suite = test_suite_sha256(fields['test_cases'])

        def progress(name):
            nonlocal stage
            stage = name
            check_cancelled()
            budget.remaining_seconds()
            write(progress={'stage': name})

        def say(completed, total, message):
            check_cancelled()
            write(progress={'stage': stage, 'completed': completed, 'total': total, 'message': message[:500]})

        def checked(current_cases):
            """verify(), saying which cases are compared as their results arrive."""
            originals, verdicts, by_id = {}, {}, {case.id: case for case in current_cases}
            total, original_count = len(current_cases), 0

            def heard(language, result):
                nonlocal original_count
                case = by_id.get(result.test_case_id)
                if case is None:
                    return
                if language == 'cobol':
                    originals[case.id] = result
                    original_count += 1
                    say(0, total, f'COBOL {original_count}/{total}')
                    return
                if case.id not in originals:
                    return
                # the same comparison the report is built with; nothing partial is stored as evidence
                verdicts[case.id] = report_from_results(cobol, candidate, [case], cobol_results=[originals[case.id]],
                                                        python_results=[result], policy=policy).cases[0].verdict
                line = ''
                for name, verdict in reversed(list(verdicts.items())):  # newest first if they do not all fit
                    item = f'{name}: {getattr(verdict, "value", verdict)}'
                    if len(line) + len(item) > 480:
                        break
                    line = f'{item}; {line}' if line else item
                say(len(verdicts), total, line)

            token = ON_RESULT.set(heard)
            try:
                return verify(cobol, candidate, current_cases, execute=checked_execute, policy=policy, budget=budget)
            finally:
                ON_RESULT.reset(token)

        def mutants_heard(done, planned, scored):
            survived = sum(1 for m in scored if getattr(m.status, 'value', m.status) == 'survived')
            killed = sum(1 for m in scored if getattr(m.status, 'value', m.status) == 'killed')
            say(done, planned, f'{done} of {planned} mutants: {killed} killed, {survived} survived')

        def publish(status, report_cases):
            if baseline is None:
                raise RuntimeError('no execution evidence available')
            if status == 'completed':
                check_cancelled()
            notes = accounting(mutations) if mutations else []
            evidence = EvidenceReport(run_id=run_id, execution_mode=baseline.execution_mode,
                candidate_sha256=source_sha256(candidate), verification=baseline,
                mutation=(mutations.report.model_copy(update={'completeness': completeness(mutations)})
                          if mutations else None),
                generated_tests=list(gap.generated_tests) if gap else [],
                unsupported_constructs=original.unsupported_constructs or [],
                # the summary goes first: readers that keep only a few limitations must see it
                limitations=list(dict.fromkeys(notes[:1] + limitations + notes[1:])) + [SUITE_BINDING + test_suite_sha256(report_cases)])
            # Round-trip strict public validation before making the complete result visible.
            evidence = EvidenceReport.model_validate(evidence.model_dump(mode='json'))
            if status == 'completed':
                message = 'Human review required; passing tests do not prove equivalence.'
                if mutations and is_partial(mutations):
                    message += ' Mutation analysis is partial.'
            elif observed_execution(baseline)['coverage'] == 'none':
                message = 'No program was executed; analysis incomplete and this run cannot be approved.'
            else:
                message = 'Analysis incomplete; this run cannot be approved. See the verification errors.'
            write(status=status, test_cases=list(report_cases),
                  verification=evidence.verification.model_dump(mode='json'),
                  mutation=evidence.mutation.model_dump(mode='json') if evidence.mutation else None,
                  evidence=evidence.model_dump(mode='json'),
                  progress={'stage': 'awaiting_review' if status == 'completed' else 'incomplete',
                            'message': message})
            return evidence

        write(status='running', verification=None, mutation=None, evidence=None, progress={'stage': stage})
        claimed = True
        cases = [case.model_copy(deep=True) for case in original.test_cases or []]
        if not cases:
            raise ValueError('run requires an explicit nonempty initial test suite')
        protocol = protocol_for(cobol)
        loan = isinstance(protocol, ProtocolSpec)
        programs = linked_programs(cobol)
        if not loan and programs:  # read program by program; parse() refuses the joined text
            report = extract(cobol)
            limitations.extend(f"Unsupported COBOL construct at line {item['line']}: {item['construct']}"
                               for item in report['unsupported'])
            limitations.extend(note for note in report['limitations'] if 'extraction failed' in note)
        elif not loan:
            limitations.extend(f'Unsupported COBOL construct at line {line}: {construct}'
                               for line, construct in parse(cobol).problems)
        policy = ComparisonPolicy()
        if candidate is None:
            progress('translating')
            # Existing metadata may be a source-linked development hint, not the translation oracle.
            hints = _rules(original.business_rules, cobol, '')
            result = modernize(cobol, protocol, hints, gemini=gemini, budget=budget)
            candidate, rules = result.candidate, list(result.rules)
            limitations.extend(result.uncertainties)
            original.unsupported_constructs = [item.model_dump(mode='json') for item in result.unsupported_constructs]
            write(python_source=candidate,
                  business_rules=[r.model_dump(mode='json') | {'candidate_sha256': source_sha256(candidate)} for r in rules],
                  unsupported_constructs=original.unsupported_constructs)
        else:
            rules = _rules(original.business_rules, cobol, candidate)
            write(business_rules=[r.model_dump(mode='json') | {'candidate_sha256': source_sha256(candidate)} for r in rules])
        note = correspondence_note(programs, candidate) if programs else None
        if note:
            limitations.append(note)
        limitations.extend(note for rule in rules for note in rule.uncertainties)
        limitations.extend(protocol.uncertainties)
        progress('comparing')
        baseline = checked(cases)
        if baseline.execution_mode == 'mock':
            limitations.append('MOCK execution evidence; no real COBOL or Python sandbox execution is established.')
        for case, compared in zip(cases, baseline.cases):
            limitations.extend(f'Test {case.id}: required output file {name!r} was not written by {who}.'
                               for name, who in missing_outputs(case.output_files, compared.cobol, compared.python))
        if baseline.errored:
            limitations.append('Baseline execution incomplete; mutation analysis was not attempted.')
            if observed_execution(baseline)['coverage'] == 'none':
                limitations.append(NOTHING_EXECUTED)
            return publish('failed', cases)
        if baseline.mismatched:
            limitations.append('Actual candidate differs from COBOL; mutation scoring requires a matching baseline.')
            return publish('completed', cases)
        # the finished comparison is shown while mutants are still being scored; a run that is not
        # completed cannot be approved, and publish() replaces this with the full report
        write(verification=baseline.model_dump(mode='json'))
        progress('mutation_testing')
        ON_MUTANT.set(mutants_heard)
        extended = extended_mutations_enabled()
        mutations = mutate(candidate, rules, cases, baseline=baseline, execute=checked_execute, policy=policy, budget=budget,
                           extended=extended)
        limitations.extend(mutations.unresolved)
        if extended:
            generated, scored = budget.used.get('mutants', 0), mutations.report.total
            limitations.append(f'Mutation accounting: generated={generated} scored={scored} '
                               f'not_scored={generated - scored}. Unscored mutants are not counted as killed.')
        if mode == 'verify':
            limitations.append('Re-verification only: targeted test generation was not repeated; the stored tests '
                               'were run as they are.')
        if mutations.report.survived and mode != 'verify':
            progress('generating_tests')
            if loan:
                gap = strengthen(cobol, candidate, mutations, cases, rules, protocol,
                                 gemini=gemini, execute=checked_execute, policy=policy, budget=budget)
            else:
                gap = strengthen_lines(cobol, candidate, mutations, cases, rules,
                                       gemini=gemini, execute=checked_execute, policy=policy, budget=budget)
            limitations.extend(gap.remaining_gaps)
            if list(gap.cases) != cases:
                progress('reverifying')
                previous_cases, previous_baseline = cases, baseline
                rechecked = checked(list(gap.cases))
                if rechecked.execution_mode != baseline.execution_mode:
                    raise ValueError('final verification provenance differs')
                baseline = rechecked
                cases = list(gap.cases)
                if not baseline.errored and not baseline.mismatched:
                    previous_mutations, mutations = mutations, None
                    progress('rescoring_mutations')
                    mutations = retest_mutations(candidate, previous_mutations, cases, baseline=baseline,
                                                  execute=checked_execute, policy=policy, budget=budget,
                                                  previous_cases=previous_cases, previous_baseline=previous_baseline)
                    limitations.extend(mutations.unresolved)
                else:
                    mutations = None
                    limitations.append('Final candidate verification did not match; previous mutation scores omitted.')
        return publish('failed' if baseline.errored else 'completed', cases)
    except PipelineConflict:
        raise
    except Exception as error:
        # Persist class names only: provider/store exceptions can contain secrets or generated text.
        if claimed:
            limitations.append(f'Pipeline stopped at {stage} ({_failure_label(error)}); analysis incomplete.')
            if baseline is not None:
                return publish('failed', cases)
            detail = getattr(error, 'detail', None) if isinstance(error, IntelligenceError) else None
            message = f'Pipeline stopped ({_failure_label(error)}).' + (f' {detail}' if detail else '')
            write(status='failed', progress={'stage': stage, 'message': message})
        if isinstance(error, BudgetExceeded):
            raise BudgetExceeded("Pipeline budget exhausted before verifiable results.") from None
        raise PipelineFailure(f"Pipeline stopped ({_failure_label(error)}).") from None
    finally:
        _PIPELINE_LOCK.release()
