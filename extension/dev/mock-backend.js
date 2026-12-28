// MOCK BACKEND for trying the extension's screens. Nothing here is real: no
// program is run, no mainframe is contacted, and data is lost when it stops.
// Run:  npm run mock-backend     Stop:  Ctrl+C
const http = require('node:http');
const crypto = require('node:crypto');

const PORT = Number(process.env.PORT) || 8000;
const sha = (text) => crypto.createHash('sha256').update(text, 'utf8').digest('hex');
const now = () => new Date().toISOString();

const COBOL = [
    '       IDENTIFICATION DIVISION.',
    '       PROGRAM-ID. MOCKFEE.',
    '       PROCEDURE DIVISION.',
    '           IF 1 > 0 DISPLAY "10.00" END-IF.',
    '           STOP RUN.', ''
].join('\n');
const PYTHON = 'print("10.00")\n';

const side = (changes) => ({
    status: 'ok', exit_code: 0, stderr: '', truncated: false,
    output_files: {}, ...changes
});
const testCase = (id, verdict, changes = {}) => ({
    test_case_id: id, origin: 'initial', verdict, diffs: [],
    cobol: side(), python: side(), ...changes
});

function makeRun(id, name, status, cases, extra = {}) {
    const report = cases && {
        schema_version: '1', execution_mode: 'mock', total: cases.length,
        matched: cases.filter((c) => c.verdict === 'match').length,
        mismatched: cases.filter((c) => c.verdict === 'mismatch').length,
        errored: cases.filter((c) => !['match', 'mismatch'].includes(c.verdict)).length,
        cases
    };
    return {
        id, name, status, created_at: now(), cobol_source: COBOL,
        python_source: PYTHON, progress: null, reviews: [],
        test_cases: (cases || []).map((c) => ({ id: c.test_case_id })),
        business_rules: [{ id: 'R1', description: 'MOCK rule: fee is 10.00', cobol_lines: [4] }],
        report, ...extra
    };
}

const runs = [
    makeRun(1, 'MOCK all matched', 'completed', [testCase('T1', 'match')], { eligible: true }),
    makeRun(2, 'MOCK mismatch and timeout', 'completed', [
        testCase('T1', 'mismatch', { diffs: [{ channel: 'stdout', line: 1, expected: '10.00', actual: '1.00' }] }),
        testCase('T2', 'python_error', { python: side({ status: 'timeout', exit_code: null }) })
    ], {
        mutation: {
            schema_version: '1', execution_mode: 'mock', total: 3, killed: 1,
            survived: 2, timeout: 0, invalid: 0, suspected_equivalent: 0,
            mutants: [
                { id: 'M1', line: 1, description: 'MOCK: changed amount', status: 'survived', rule_ids: ['R1'] },
                { id: 'M2', line: 1, description: 'MOCK: removed output', status: 'survived', rule_ids: [] },
                { id: 'M3', line: 1, description: 'MOCK: changed text', status: 'killed', rule_ids: [] }
            ]
        }
    }),
    makeRun(3, 'MOCK missing output and crash', 'failed', [
        testCase('T1', 'mismatch', {
            diffs: [{ channel: 'file:OUT.DAT', expected: 'A', actual: '<missing>' }],
            cobol: side({ output_files: { 'OUT.DAT': 'A' } })
        }),
        testCase('T2', 'infra_error', { cobol: side({ status: 'infra_error', exit_code: null }) })
    ], { progress: { stage: 'incomplete', message: 'MOCK: sandbox unavailable' } })
];
runs[2].test_cases[0].output_files = ['OUT.DAT'];
runs.push(makeRun(4, 'MOCK not verified', 'pending', null, { python_source: null }));

// MOCK fee program for demonstrations. The numbers below are made up.
const FEECALC = [
    '       IDENTIFICATION DIVISION.', '       PROGRAM-ID. FEECALC.', '',
    '       DATA DIVISION.', '       WORKING-STORAGE SECTION.',
    '       01 LATE-DAYS        PIC 9(3).', '       01 FEE-CENTS        PIC 9(6).', '',
    '       PROCEDURE DIVISION.', '           ACCEPT LATE-DAYS.', '           EVALUATE TRUE',
    '               WHEN LATE-DAYS <= 5', '                   MOVE 0 TO FEE-CENTS',
    '               WHEN LATE-DAYS <= 15', '                   MOVE 250 TO FEE-CENTS',
    '               WHEN OTHER', '                   MOVE 1000 TO FEE-CENTS',
    '           END-EVALUATE.', '           DISPLAY FEE-CENTS.', '           STOP RUN.', ''
].join('\n');
runs.push(makeRun(5, 'MOCK FEECALC late fee', 'completed',
    ['0', '3', '6', '15', '16', '90'].map((days) => testCase(`D${days}`, 'match')), {
        cobol_source: FEECALC, eligible: true,
        python_source: ['days = int(input())', '', 'if days <= 5:', '    fee = 0', 'elif days <= 15:',
            '    fee = 250', 'else:', '    fee = 1000', '', 'print(f"{fee:06d}")', ''].join('\n'),
        mutation: { schema_version: '1', execution_mode: 'mock', total: 5, killed: 4, survived: 1,
            timeout: 0, invalid: 0, suspected_equivalent: 0,
            mutants: [['M-01', 3, 'days <= 5 -> days < 5', 'survived'], ['M-02', 4, 'fee = 0 -> fee = 1', 'killed'],
                ['M-03', 5, 'days <= 15 -> days < 15', 'killed'], ['M-04', 6, 'fee = 250 -> fee = 249', 'killed'],
                ['M-05', 8, 'fee = 1000 -> fee = 1001', 'killed']]
                .map(([id, line, description, status]) => ({ id, line, description, status, rule_ids: [] })) }
    }));

const projects = [{ id: 1, name: 'MOCK loan project', description: '', snapshots: [] }];
const DATASETS = {
    'MOCK.APP.CBL': ['LOANFEE', 'INTCALC'],
    'MOCK.APP.CPY': ['LOANREC']
};
let nextSnapshot = 1;

function addSnapshot(project, unsorted) {
    // As the real backend: sorted, and an identical file set is not stored twice.
    const files = [...unsorted].sort((a, b) => a.path < b.path ? -1 : 1);
    const same = project.snapshots.find(
        (s) => JSON.stringify(s.files) === JSON.stringify(files));
    if (same) {
        return { created: false, snapshot: { id: same.id, file_count: files.length }, files };
    }
    const snapshot = { id: nextSnapshot++, files, file_count: files.length };
    project.snapshots.push(snapshot);
    return { created: true, snapshot: { id: snapshot.id, file_count: files.length }, files };
}
addSnapshot(projects[0], [
    { path: 'MAIN.cbl', content: COBOL },
    { path: 'copy/FEE.cpy', content: '01 FEE PIC 9(3)V99.\n' }
]);

const fail = (status, detail) => ({ status, body: { detail } });

function evidenceView(run) {
    const report = run.report;
    return {
        run_id: run.id, status: run.status, stale: false, stale_reasons: [],
        trust: {
            server_generated: Boolean(report),
            approval_eligible: Boolean(run.eligible),
            approval_blockers: run.eligible ? [] : ['MOCK: evidence is incomplete']
        },
        verification: report, mutation: run.mutation || null,
        evidence: report && {
            schema_version: '1', verification: report, mutation: run.mutation || null,
            generated_tests: [], unsupported_constructs: [],
            limitations: ['MOCK DATA: no program was executed.']
        }
    };
}

const deployments = [];
const jobs = [];

// MOCK: no file is uploaded and no job runs. The real backend also refuses
// evidence that did not come from real execution; this one cannot.
function mockDeployments(method, path, body) {
    let m;
    if ((m = /^\/api\/runs\/(\d+)\/deployments$/.exec(path))) {
        const run = runs.find((r) => r.id === Number(m[1]));
        if (!run) { return fail(404, { code: 'run_not_found', message: 'run not found' }); }
        if (method === 'GET') { return deployments.filter((d) => d.run_id === run.id); }
        if (run.reviews.at(-1)?.decision !== 'approve') {
            return fail(409, { code: 'not_deployable', message: 'MOCK: the candidate cannot be deployed: no current human approval' });
        }
        const deployment = { id: deployments.length + 1, run_id: run.id, status: 'planned',
            candidate_sha256: sha(run.python_source), host: 'mock-mainframe.invalid', environment: 'mock', directory: null,
            files: [], integrity: null, requested_by: body.requested_by, approved_by: null,
            error_code: null, created_at: now(), current: true };
        deployments.push(deployment);
        return deployment;
    }
    if ((m = /^\/api\/deployments\/(\d+)(?:\/([a-z]+))?$/.exec(path))) {
        const deployment = deployments.find((d) => d.id === Number(m[1]));
        if (!deployment) { return fail(404, { code: 'deployment_not_found', message: 'deployment not found' }); }
        if (m[2] === 'approve') {
            Object.assign(deployment, { status: 'deployed', approved_by: body.approver,
                directory: `/u/mock/mock-d${deployment.id}`,
                files: [{ name: 'candidate.py', sha256: deployment.candidate_sha256, size: PYTHON.length }] });
        }
        if (m[2] === 'approve' || m[2] === 'verify') {
            deployment.integrity = { result: 'match', checked_at: now() };
        }
        if (m[2] === 'executions') {
            return addJob({ kind: 'python', deployment_id: deployment.id,
                test_case_id: body.test_case_id, requested_by: body.requested_by });
        }
        return deployment;
    }
    if (path === '/api/mainframe/jobs') {
        return method === 'GET' ? [...jobs].reverse()
            : addJob({ kind: 'jcl_member', member: body.member, requested_by: body.requested_by });
    }
    if ((m = /^\/api\/mainframe\/jobs\/(\d+)(\/refresh)?$/.exec(path))) {
        const job = jobs.find((j) => j.id === Number(m[1]));
        if (!job) { return fail(404, { code: 'job_not_found', message: 'job not found' }); }
        if (m[2] && job.status === 'submitted') {
            job.status = 'active';
        } else if (m[2] && job.status === 'active') {
            Object.assign(job, { status: 'finished', retcode: 'CC 0000',
                spool: ['JESMSGLG', 'JESJCL', 'JESYSMSG', 'SYSOUT'].map((ddname) => ({ stepname: ddname === 'SYSOUT' ? 'RUN' : 'JES2',
                    ddname, content: `MOCK ${ddname}: no job ran\n`, truncated: false })),
                parity: job.kind === 'python' ? { verdict: 'match', channels: ['stdout'], diffs: [] } : null });
        }
        return job;
    }
}

function addJob(fields) {
    const job = { id: jobs.length + 1, environment: 'mock', deployment_id: null, test_case_id: null, member: null,
        jobname: `MOCKJOB${jobs.length + 1}`, jobid: `MOCK${jobs.length + 1}`, status: 'submitted',
        retcode: null, spool: [], parity: null, error_code: null, created_at: now(), ...fields };
    jobs.push(job);
    return job;
}

// MOCK source, only so that there is something to read on screen.
function mockMember(name, kind) {
    const lines = kind === 'copybook'
        ? [`      * MOCK copybook ${name}`, '       01  LOAN-RECORD.',
            '           05  LOAN-ID         PIC 9(6).', '           05  LOAN-BALANCE    PIC 9(7)V99.']
        : [`      * MOCK member ${name}`, '       IDENTIFICATION DIVISION.', `       PROGRAM-ID. ${name}.`,
            '       DATA DIVISION.', '       WORKING-STORAGE SECTION.',
            '       01  WS-BALANCE      PIC 9(7)V99 VALUE 1500.00.', '       01  WS-FEE          PIC 9(5)V99 VALUE 0.',
            '       PROCEDURE DIVISION.', '           IF WS-BALANCE > 1000',
            '               COMPUTE WS-FEE ROUNDED = WS-BALANCE * 0.02', '           END-IF',
            "           DISPLAY 'FEE: ' WS-FEE", '           STOP RUN.'];
    return lines.join('\n') + '\n';
}

function route(method, url, body) {
    const path = url.pathname;
    let m;
    if (path === '/api/health') {
        return { status: 'ok', docker: { available: false, detail: 'mock backend' } };
    }
    if (path === '/api/runs' && method === 'GET') {
        return [...runs].reverse();
    }
    if (path === '/api/runs' && method === 'POST') {
        const run = makeRun(runs.length + 1, body.name, 'pending', null, { python_source: null });
        runs.push(run);
        return run;
    }
    // MOCK suggestions, written by hand for the demonstration run only.
    const wanted = /^\/api\/runs\/(\d+)\/test-proposals$/.exec(path);
    if (method === 'GET' && wanted) {
        return { execution_mode: 'mock', proposals: wanted[1] === '5' ? [{
            test_case: { id: 'D5', stdin: '5\n' },
            rationale: ['MOCK: 5 days separates "days <= 5" from "days < 5".']
        }] : [] };
    }
    if ((m = /^\/api\/runs\/(\d+)(?:\/([a-z-]+))?$/.exec(path))) {
        const run = runs.find((r) => r.id === Number(m[1]));
        if (!run) { return fail(404, 'run not found'); }
        if (!m[2]) { return run; }
        if (m[2] === 'progress') { return { status: run.status, progress: run.progress }; }
        if (m[2] === 'evidence') { return evidenceView(run); }
        if (m[2] === 'extracted-rules') {
            return { rules: [{ id: 'X-mock', kind: 'decision', condition_text: '1 > 0',
                source_refs: [{ path: 'MAIN.cbl', start_line: 4, end_line: 4 }] }] };
        }
        if (m[2] === 'reviews' && method === 'GET') { return run.reviews; }
        const expected = body && body.expected_candidate_sha256;
        if (expected && expected !== sha(run.python_source || '')) {
            return fail(409, 'stale: the Python candidate changed since it was read');
        }
        if (m[2] === 'reviews') {
            if (body.decision === 'approve' && !run.eligible) {
                return fail(409, 'cannot approve: the run is not ready for review (MOCK: evidence is incomplete)');
            }
            const review = { ...body, created_at: now() };
            run.reviews.push(review);
            return review;
        }
        if (m[2] === 'candidate') {
            Object.assign(run, { python_source: body.python_source, status: 'pending',
                report: null, mutation: null, eligible: false, progress: null });
            return { run, reverification: 'no_pipeline_registered' };
        }
    }
    if (path === '/api/mainframe/status') {
        return { configured: true, host: 'mock-mainframe.invalid', allowed_datasets: ['MOCK.APP.**'], problem: null };
    }
    if (path === '/api/mainframe/test') {
        return { ok: true, host: 'mock-mainframe.invalid', datasets_visible: 2, truncated: false };
    }
    if (path === '/api/mainframe/capabilities') {
        return { provider: 'zowe', environment: 'mock', deploy: true, run_python: true, uss_root: '/u/mock', jcl_members: ['MOCK.APP.JCL(HELLO)'], problem: null };
    }
    const deployed = mockDeployments(method, path, body);
    if (deployed) { return deployed; }
    if (path === '/api/mainframe/uss') {
        const folder = url.searchParams.get('path');
        if (folder === '/u/mock') {
            return { path: folder, truncated: false, entries: [
                { name: 'mock-deploy', type: 'directory', size: 0 }, { name: 'readme.txt', type: 'file', size: 24 }] };
        }
        return folder === '/u/mock/mock-deploy'
            ? { path: folder, truncated: false, entries: [{ name: 'main.py', type: 'file', size: PYTHON.length }] }
            : fail(404, { code: 'mainframe_not_found', message: 'no such folder' });
    }
    // The two reads are PROPOSED routes (docs/API_REQUESTS.md).
    if ((m = /^\/api\/mainframe\/datasets\/([^/]+)\/members\/([^/]+)$/.exec(path))) {
        const dataset = decodeURIComponent(m[1]);
        const member = decodeURIComponent(m[2]);
        return DATASETS[dataset]?.includes(member)
            ? { dataset, member, content: mockMember(member, dataset.endsWith('CPY') ? 'copybook' : 'program') }
            : fail(404, { code: 'mainframe_not_found', message: 'no such member' });
    }
    if (path === '/api/mainframe/uss/file') {
        const file = url.searchParams.get('path');
        return { path: file, content: file.endsWith('.py') ? PYTHON : 'MOCK file: nothing was read\n' };
    }
    if (path === '/api/mainframe/datasets') {
        return { datasets: Object.keys(DATASETS), truncated: false };
    }
    if ((m = /^\/api\/mainframe\/datasets\/([^/]+)\/members$/.exec(path))) {
        const members = DATASETS[decodeURIComponent(m[1])];
        return members ? { members, truncated: false }
            : fail(404, { code: 'mainframe_not_found', message: 'no such dataset' });
    }
    if (path === '/api/projects') {
        if (method === 'GET') { return projects; }
        const project = { id: projects.length + 1, name: body.name, description: '', snapshots: [] };
        projects.push(project);
        return project;
    }
    if ((m = /^\/api\/projects\/(\d+)(?:\/(.+))?$/.exec(path))) {
        const project = projects.find((p) => p.id === Number(m[1]));
        if (!project) { return fail(404, { code: 'project_not_found', message: 'project not found' }); }
        if (!m[2]) { return project; }
        if (m[2] === 'import') { return addSnapshot(project, body.files); }
        if (m[2] === 'import-zosmf') {
            return addSnapshot(project, body.sources.flatMap((s) => s.members.map((name) => ({
                path: `${s.dataset}/${name}.${s.kind === 'program' ? 'cbl' : 'cpy'}`,
                content: mockMember(name, s.kind)
            }))));
        }
        const snapshot = project.snapshots.find((s) => s.id === Number(url.searchParams.get('snapshot_id')));
        if (!snapshot) { return fail(404, { code: 'snapshot_not_found', message: 'no such snapshot' }); }
        if (m[2] === 'files') {
            return { files: snapshot.files.map((f) => ({ path: f.path,
                kind: /\.(cpy|copy)$/i.test(f.path) ? 'copybook' : 'program', size_bytes: f.content.length })) };
        }
        if (m[2] === 'files/content') {
            return snapshot.files.find((f) => f.path === url.searchParams.get('path'))
                || fail(404, { code: 'file_not_found', message: 'no such file' });
        }
        if (m[2] === 'dependencies') {
            return { module: { path: url.searchParams.get('module_path'), supported: true,
                explanation: 'Can be modernized. (MOCK)', used_files: snapshot.files.map((f) => f.path), issues: [] } };
        }
    }
    return fail(404, 'Not Found');
}

http.createServer((request, response) => {
    let text = '';
    request.on('data', (chunk) => { text += chunk; });
    request.on('end', () => {
        let answer;
        try {
            answer = route(request.method, new URL(request.url, 'http://localhost'),
                text ? JSON.parse(text) : undefined);
        } catch (error) {
            answer = fail(500, String(error));
        }
        const failed = answer && answer.status >= 400 && answer.body;
        response.writeHead(failed ? answer.status : 200, { 'content-type': 'application/json' });
        response.end(JSON.stringify(failed ? answer.body : answer));
    });
}).listen(PORT, '127.0.0.1', () =>
    console.log(`MOCK backend on http://localhost:${PORT} (nothing here is real). Ctrl+C stops it.`));
