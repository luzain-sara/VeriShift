// MOCK DATA and a mock backend for the workflow comparison, repair and judgement tests.
import { ApiError } from '../api/request';
import type { Review } from '../commands/workflowReview';
import type {
    StoredRun, WorkflowJudgement, WorkflowParity, WorkflowReviewState
} from '../models/workflow';
import { readOnlyDiff } from '../views/readOnlyDiff';

const plan = {
    steps: [{
        step_id: 'TOTAL.RUN', program: 'TOTAL',
        bindings: [{ dd: 'NUMIN', dataset: 'DEMO.IN' }, { dd: 'NUMOUT', dataset: 'DEMO.OUT' }]
    }]
};

function run(id: number, side: 'cobol' | 'python', over: Partial<StoredRun> = {}): StoredRun {
    const total = side === 'cobol' ? '90' : '50';
    return {
        id, side, snapshot_id: 1, status: 'completed', has_candidate: side === 'python',
        origin: 'generated', parent_run_id: null, candidate_sha256: 'a',
        plan_sha256: 'p', scenario_sha256: 's1',
        scenario: { id: 'large', datasets: { 'DEMO.IN': '1\n' } },
        candidate: { plan },
        execution: {
            steps: [{
                step_id: 'TOTAL.RUN', stdout: `TOTAL ${total}\n`,
                outputs: { NUMOUT: `000${total}\n` }
            }],
            final_datasets: { 'DEMO.OUT': `000${total}\n` }
        },
        modules: side === 'python' ? { TOTAL: `print(${total})\n` } : {},
        ...over
    };
}

const python = run(1, 'python');
const cobol = run(2, 'cobol');
const child = run(3, 'python', { parent_run_id: 1, candidate_sha256: 'b' });

function parity(verdict: 'match' | 'mismatch'): WorkflowParity {
    const bad = verdict === 'mismatch';
    const outcome = { status: 'completed', return_code: 0 };
    return {
        run_id: 1, reference_run_id: 2, scenario_id: 'large', candidate_sha256: 'a',
        execution_mode: 'docker', verdict, order_preserved: true,
        first_divergence: bad ? 'TOTAL.RUN' : null,
        steps: [{
            step_id: 'TOTAL.RUN', verdict, role: bad ? 'first_divergence' : null,
            differing: bad ? ['stdout', 'dataset:DEMO.OUT'] : [],
            reference: outcome, candidate: outcome
        }],
        final_datasets: { 'DEMO.OUT': verdict }
    };
}

function judgement(
    decision: WorkflowJudgement['decision'], over: Partial<WorkflowJudgement> = {}
): WorkflowJudgement {
    return {
        run_id: 3, parent_run_id: 1, candidate_sha256: 'b', parent_candidate_sha256: 'a',
        decision, all_scenarios_match: false, review_eligible: false, execution_mode: 'docker',
        regressions: [], target_still_differs: [], unresolved: [], missing: [], ...over
    };
}

function reviewState(over: Partial<WorkflowReviewState> = {}): WorkflowReviewState {
    return {
        run_id: 1, snapshot_id: 1, candidate_sha256: 'a', eligible: false,
        evidence_revision: 'e1', human_decision: null, blockers: [], required_scenarios: [],
        reviews: [], ...over
    };
}

/** A backend that records what it was asked to change or decide. */
function backend(stored: StoredRun[], over: {
    verdict?: 'match' | 'mismatch';
    repairLost?: 'stored' | 'nothing';
    repairError?: Error;
    judgements?: WorkflowJudgement[];
    /** Answers to GET review, in order; the last one repeats. Without any, no such route. */
    reviews?: WorkflowReviewState[];
    reviewError?: Error;
} = {}) {
    const states = [...over.reviews ?? []];
    const calls: any[][] = [];
    const runs = [...stored];
    const judgements = [...over.judgements ?? []];
    let next = 100;
    const find = (id: number) => runs.find((item) => item.id === id)!;
    const watched = (id: number) => ({
        ...find(id), environment: 'mock', progress: { done: 1, total: 1 },
        steps: [], datasets: {}, error_code: null
    });
    return {
        calls,
        list: async () => [],
        create: async () => ({ id: 1, name: 'mock' }),
        importFiles: async () => ({ snapshot: { id: 1 } }),
        workflow: async () => ({
            supported: true, problems: [], plan: { steps: [{ step_id: 'a', job_id: 'J' }] }
        }),
        workflowRuns: async () => [...runs].sort((a, b) => b.id - a.id),
        storedRun: async (id: number) => find(id),
        workflowRun: async (id: number) => watched(id),
        createWorkflowRun: async (body: any) => {
            calls.push(['create', body]);
            runs.push(run(++next, body.side));
            return next;
        },
        workflowParity: async (id: number, reference: number) => {
            calls.push(['parity', id, reference]);
            return parity(over.verdict ?? 'mismatch');
        },
        repairWorkflow: async (id: number, body: unknown) => {
            calls.push(['repair', id, body]);
            if (over.repairError) {
                throw over.repairError;
            }
            if (over.repairLost !== 'nothing') {
                runs.push(child);
            }
            if (over.repairLost) {
                throw new ApiError('timeout', 'no answer');
            }
            return {
                id: 3, parent_run_id: 1, step_id: 'TOTAL.RUN', program: 'TOTAL', reason: 'mock',
                previous_candidate_sha256: 'a', candidate_sha256: 'b', evidence: {}
            };
        },
        workflowReview: async () => {
            const state = states.length > 1 ? states.shift() : states[0];
            if (!state) {
                throw new ApiError('http', 'Not Found', 404);
            }
            return state;
        },
        addWorkflowReview: async (id: number, body: unknown) => {
            calls.push(['review', id, body]);
            if (over.reviewError) {
                throw over.reviewError;
            }
            return {};
        },
        editWorkflow: async (id: number, body: any) => {
            calls.push(['edit', id, body]);
            runs.push(run(++next, 'python', { parent_run_id: id, candidate_sha256: 'c' }));
            return {
                id: next, changed_programs: Object.keys(body.modules),
                previous_candidate_sha256: 'a', candidate_sha256: 'c'
            };
        },
        workflowJudgement: async (id: number) => {
            calls.push(['judgement', id]);
            const found = judgements.shift();
            if (!found) {
                throw new ApiError('http', 'x', 409, 'no_repair_target');
            }
            return found;
        }
    };
}

const review = (api: ReturnType<typeof backend>): Review => ({
    api: api as any,
    output: { appendLine() {}, show() {} } as any,
    diff: readOnlyDiff('verishift-workflow', 'workflow.txt'),
    projectId: 1, snapshotId: 1, pollMs: 1,
    askName: async () => 'Tester', drafts: new Map()
});

export const fixtures = {
    run, cobol, python, child, parity, judgement, reviewState, backend, review
};
