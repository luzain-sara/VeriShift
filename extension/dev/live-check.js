// Runs the extension's own API code against a REAL backend and reports what
// works. Not the mock. It creates a project and runs on that backend, and on a
// stand-in mainframe only it also deploys and submits jobs.
//   npm run compile
//   node dev/live-check.js http://127.0.0.1:8000
const path = require('node:path');
const dist = (file) => require(path.join(__dirname, '..', 'dist', file));

const { setSetting, commandFor, script } = dist('test/fakeVscode');
const { CommandContext } = dist('commands/context');
const { registerReview } = dist('commands/review');
const { VeriShiftApiClient } = dist('api/client');
const { candidateSha } = dist('services/candidate');
const { evidenceMarkdown } = dist('views/evidenceReport');
const { describeRun } = dist('views/runDetails');
const { deploymentText, jobText } = dist('services/deploymentReport');

const COBOL = [
    '       IDENTIFICATION DIVISION.',
    '       PROGRAM-ID. LIVECHK.',
    '       PROCEDURE DIVISION.',
    "           DISPLAY 'HELLO'.",
    '           STOP RUN.', ''
].join('\n');
const PYTHON = 'print("HELLO")\n';

const results = [];
function record(outcome, name, detail) {
    results.push(outcome);
    console.log(`${outcome.padEnd(5)} ${name}${detail ? `: ${detail}` : ''}`);
}
async function check(name, action) {
    try {
        const detail = await action();
        record('PASS', name, detail);
        return true;
    } catch (error) {
        record(error.code === 'route_missing' || error.skip ? 'SKIP' : 'FAIL', name, error.message);
        return false;
    }
}
const expect = (condition, message) => { if (!condition) { throw new Error(message); } };
const skip = (message) => Object.assign(new Error(message), { skip: true });
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

async function main() {
    const base = process.argv[2] || 'http://127.0.0.1:8000';
    setSetting('verishift.apiBaseUrl', base);
    const api = new VeriShiftApiClient();
    let run;
    let project;

    // The review commands, as VS Code would run them, with scripted answers.
    const context = new CommandContext(api, { refresh: async () => {} },
        { refreshOpenDocuments() {} }, {});
    context.pickRunId = async () => run.id;
    context.askReviewer = async () => 'live-check (not a human)';
    context.followIfActive = () => true;
    registerReview(context, { get: () => [], update: async () => {} });

    if (!await check('health', async () => {
        const health = await api.getHealth();
        return `Docker ${health?.docker?.available ? 'available' : 'not available'}`;
    })) {
        return;
    }
    await check('list runs', async () => `${(await api.getRuns()).length} runs`);
    await check('projects: create, import, files, content, dependencies', async () => {
        project = await api.projects.create(`live-check ${Date.now()}`);
        const { snapshot } = await api.projects.importFiles(project.id, [{ path: 'MAIN.cbl', content: COBOL }]);
        const files = await api.projects.files(project.id, snapshot.id);
        expect(files.length === 1, `expected 1 file, got ${files.length}`);
        expect(await api.projects.file(project.id, snapshot.id, 'MAIN.cbl') === COBOL, 'content differs');
        const module = await api.projects.dependencies(project.id, snapshot.id, 'MAIN.cbl');
        expect(module.supported, module.explanation);
    });
    await check('run: create', async () => {
        run = await api.createRun({ name: 'live-check', cobol_source: COBOL,
            test_cases: [{ id: 'T1', stdin: '' }] });
        return `run ${run.id}, ${run.status}`;
    });
    await check('run: replace Python and wait for verification', async () => {
        const edited = await api.editCandidate(run.id, { python_source: PYTHON, editor: 'live-check',
            comment: 'live check', expected_candidate_sha256: candidateSha(run.python_source) });
        if (edited.reverification !== 'queued') {
            await api.reverify(run.id, candidateSha(PYTHON));
        }
        for (let i = 0; i < 90; i++) {
            run = await api.getRun(run.id);
            const { status } = await api.getProgress(run.id);
            if (status === 'completed' || status === 'failed') { break; }
            await wait(2000);
        }
        return `${edited.reverification}, then ${run.status}`;
    });
    let eligible = false;
    await check('evidence, trust, rules and reviews', async () => {
        const evidence = await api.getEvidence(run.id);
        await api.getExtractedRules(run.id);
        await api.getReviews(run.id);
        eligible = evidence.trust ? evidence.trust.approval_eligible : run.status === 'completed';
        return evidence.trust
            ? `approval eligible: ${eligible}; ${evidence.trust.approval_blockers.join('; ')}`
            : 'this backend sends no trust fields';
    });
    await check('sidebar rows and evidence page from the real responses', async () => {
        const evidence = await api.getEvidence(run.id);
        const rows = describeRun(run, evidence);
        const page = evidenceMarkdown(run, evidence, await api.getReviews(run.id),
            await api.getExtractedRules(run.id));
        expect(rows.length && !page.includes('undefined') && !page.includes('[object Object]'),
            'the page has missing values');
        return rows.filter((r) => r.shows === 'evidence').map((r) => `${r.label}: ${r.description}`).join(', ');
    });
    await check('deployment: refused before approval', async () => {
        if (!eligible) { throw skip('needs real execution'); }
        try {
            await api.deployments.plan(run.id, candidateSha(run.python_source), 'live-check');
        } catch (error) {
            if (error.status === 404) { throw skip('no deployment routes'); }
            if (error.status === 503) { throw skip('no mainframe is configured'); }
            expect(error.status === 409 && /approval/.test(error.message), error.message);
            return 'no human approval';
        }
        throw new Error('an unapproved candidate was planned');
    });
    await check('review: approve the named candidate', async () => {
        if (!eligible) { throw skip('the run is not eligible (needs real execution)'); }
        const messages = script(['Accept']);
        await commandFor('verishift.accept')();
        const reviews = await api.getReviews(run.id);
        expect(reviews.at(-1)?.decision === 'approve', messages.join(' | '));
        return 'through the Accept command';
    });
    await check('re-run verification', async () => {
        if (!eligible) { throw skip('needs real execution'); }
        const messages = script(['Re-run']);
        await commandFor('verishift.rerun')();
        if (messages.some((m) => m.includes('cannot re-run'))) { throw skip('this backend has no route for it'); }
        expect(!messages.some((m) => m.startsWith('VeriShift:')), messages.join(' | '));
        for (let i = 0; i < 90; i++) {
            run = await api.getRun(run.id);
            if (run.status === 'completed' || run.status === 'failed') { break; }
            await wait(2000);
        }
        expect(run.status === 'completed', run.status);
        // New evidence: the earlier acceptance is no longer for it, so accept again.
        const again = script(['Accept']);
        await commandFor('verishift.accept')();
        const { acceptance } = await api.getEvidence(run.id);
        expect(!acceptance || acceptance.verified_acceptance, again.join(' | '));
        return acceptance ? `verified_acceptance ${acceptance.verified_acceptance}` : undefined;
    });

    let status;
    await check('mainframe: status', async () => {
        status = await api.projects.mainframeStatus();
        return status.configured ? status.host : `not configured: ${status.problem}`;
    });
    if (!status?.configured) { return; }
    let first;
    await check('mainframe: sign in, datasets, members', async () => {
        await api.projects.testMainframe();
        const dataset = (await api.projects.datasets()).names[0];
        const member = (await api.projects.members(dataset)).names[0];
        first = { dataset, member };
        return `${dataset}(${member})`;
    });
    await check('mainframe: read a member without storing it', async () => {
        const before = (await api.projects.list()).length;
        const content = await api.projects.member(first.dataset, first.member);
        expect(content.length > 0, 'empty member');
        expect((await api.projects.list()).length === before, 'something was stored');
        return `${content.length} characters`;
    });
    /** The backend must answer "no such thing", with its code. */
    const notFound = async (read) => {
        try {
            await read();
        } catch (error) {
            if (error.code === 'mainframe_not_found') { return 'mainframe_not_found, as expected'; }
            throw error;
        }
        throw new Error('something was returned for a name that does not exist');
    };
    await check('mainframe: a missing member is refused',
        () => notFound(() => api.projects.member(first.dataset, 'NOSUCH')));
    await check('mainframe: import a member into a project', async () => {
        await api.projects.importMainframe(project.id,
            [{ dataset: first.dataset, members: [first.member], kind: 'program' }]);
    });

    let capabilities;
    await check('capabilities', async () => {
        try {
            capabilities = await api.deployments.capabilities();
        } catch (error) {
            throw error.status === 404 ? skip(error.message) : error;
        }
        return `environment ${capabilities.environment}, deploy ${capabilities.deploy}`;
    });
    await check('USS: list the root', async () => {
        if (!capabilities?.uss_root) { throw skip('no USS root'); }
        return `${(await api.projects.uss(capabilities.uss_root)).entries.length} entries`;
    });
    await check('USS: a missing file is refused', async () => {
        if (!capabilities?.uss_root) { throw skip('no USS root'); }
        return notFound(() => api.projects.ussFile(`${capabilities.uss_root}/none.txt`));
    });
    // Writes and jobs are for the stand-in only, never a real system.
    if (capabilities?.environment !== 'stand-in') {
        record('SKIP', 'deployment and jobs', 'the mainframe is not a stand-in');
        return;
    }
    const follow = async (job) => {
        for (let i = 0; i < 10 && ['submitted', 'active'].includes(job.status); i++) {
            job = await api.deployments.refreshJob(job.id);
        }
        expect(job.status === 'finished', `job is ${job.status}`);
        return job;
    };
    await check('jobs: submit a JCL member, output and history', async () => {
        const job = await follow(await api.deployments.submitMember(capabilities.jcl_members[0], 'live-check'));
        expect((await api.deployments.jobs()).some((j) => j.id === job.id), 'job not listed');
        expect(!jobText(job).includes('undefined'), 'the job page has missing values');
        return `${job.retcode}, ${job.spool.length} output files`;
    });
    await check('deployment: plan, upload, re-check, history', async () => {
        if (!eligible) { throw skip('no approved candidate (needs real execution)'); }
        const planned = await api.deployments.plan(run.id, candidateSha(run.python_source), 'live-check');
        const done = await api.deployments.approve(planned.id, planned.candidate_sha256, 'live-check');
        expect(done.status === 'deployed', done.status);
        expect(!deploymentText(done).includes('undefined'), 'the deployment page has missing values');
        expect((await api.deployments.verify(done.id)).status === 'deployed', 're-check failed');
        expect((await api.deployments.forRun(run.id)).length === 1, 'history is wrong');
        expect(await api.projects.ussFile(`${done.directory}/candidate.py`) === PYTHON,
            'the deployed file read over USS differs');
        const job = await follow(await api.deployments.execute(done.id, 'T1', 'live-check'));
        return `deployed; remote run ${job.retcode}, parity ${job.parity?.verdict} (stand-in runs nothing)`;
    });
}

main().then(() => {
    const count = (outcome) => results.filter((r) => r === outcome).length;
    console.log(`\n${count('PASS')} passed, ${count('FAIL')} failed, ${count('SKIP')} skipped`);
    process.exitCode = count('FAIL') ? 1 : 0;
});
