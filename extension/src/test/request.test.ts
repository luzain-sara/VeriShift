import assert from 'node:assert/strict';
import { createServer, RequestListener, Server } from 'node:http';
import { AddressInfo } from 'node:net';
import { afterEach, test } from 'node:test';
import { ApiError, ApiErrorKind, requestJson } from '../api/request';

let server: Server | undefined;

afterEach(() => {
    server?.closeAllConnections();
    server?.close();
    server = undefined;
});

async function serve(handler: RequestListener): Promise<string> {
    const started = createServer(handler);
    server = started;
    await new Promise<void>((done) => started.listen(0, '127.0.0.1', done));
    return `http://127.0.0.1:${(started.address() as AddressInfo).port}`;
}

function failsWith(kind: ApiErrorKind, message: RegExp, status?: number) {
    return (error: unknown): true => {
        assert.ok(error instanceof ApiError);
        assert.equal(error.kind, kind);
        assert.match(error.message, message);
        assert.equal(error.status, status);
        return true;
    };
}

test('returns the parsed JSON from the requested path', async () => {
    const url = await serve((req, res) =>
        res.end(JSON.stringify({ path: req.url })));

    assert.deepEqual(await requestJson(url, '/api/runs', 1000),
        { path: '/api/runs' });
});

test('a stopped backend is reported as offline, with the reason', async () => {
    const url = await serve(() => undefined);
    await new Promise((done) => server?.close(done));

    await assert.rejects(requestJson(url, '/api/runs', 5000),
        failsWith('offline', /ECONNREFUSED.*Is it running/));
});

test('a backend that never answers times out', async () => {
    const url = await serve(() => undefined);

    await assert.rejects(requestJson(url, '/api/runs', 100),
        failsWith('timeout', /within 0\.1 seconds/));
});

test('a backend that stalls in the middle of the body times out', async () => {
    const url = await serve((_req, res) => { res.write('['); });

    await assert.rejects(requestJson(url, '/api/runs', 300),
        failsWith('timeout', /within 0\.3 seconds/));
});

const errorBodies: [string, string, RegExp][] = [
    ['string detail', '{"detail":"run not found"}', /404: run not found$/],
    ['validation list', '{"detail":[{"msg":"too long"},{"msg":"bad id"}]}',
        /404: too long; bad id$/],
    ['v2 object', '{"detail":{"code":"x","message":"no such run"}}',
        /404: no such run$/],
    ['non-JSON body', '<h1>oops</h1>', /404: Not Found$/],
    ['JSON null', 'null', /404: Not Found$/]
];
for (const [name, body, expected] of errorBodies) {
    test(`HTTP error with ${name}`, async () => {
        const url = await serve((_req, res) => {
            res.statusCode = 404;
            res.end(body);
        });

        await assert.rejects(requestJson(url, '/api/runs/9', 1000),
            failsWith('http', expected, 404));
    });
}

test('a page that is not JSON is an invalid response', async () => {
    const url = await serve((_req, res) => res.end('<html></html>'));

    await assert.rejects(requestJson(url, '/api/runs', 1000),
        failsWith('invalid-response', /did not return JSON/));
});

for (const bad of ['', 'localhost:8000', 'not a url']) {
    test(`"${bad}" is rejected as an address`, async () => {
        await assert.rejects(requestJson(bad, '/api/runs', 1000),
            failsWith('invalid-url', /verishift\.apiBaseUrl/));
    });
}

test('a body is posted as JSON, with the token', async () => {
    const url = await serve((req, res) => {
        let text = '';
        req.on('data', (chunk) => { text += chunk; });
        req.on('end', () => res.end(JSON.stringify([
            req.method, req.headers['content-type'],
            req.headers.authorization, JSON.parse(text)
        ])));
    });

    assert.deepEqual(
        await requestJson(url, '/x', 1000, { body: { a: 1 }, token: 't' }),
        ['POST', 'application/json', 'Bearer t', { a: 1 }]);
});

test('a POST that times out warns that it may have been processed', async () => {
    const url = await serve(() => undefined);
    await assert.rejects(requestJson(url, '/x', 100, { body: {} }),
        failsWith('timeout', /may still have been processed/));
});

test('401 tells the user how to set a token', async () => {
    const url = await serve((_req, res) => {
        res.statusCode = 401;
        res.end('{}');
    });
    await assert.rejects(requestJson(url, '/x', 1000),
        failsWith('http', /Set Access Token/, 401));
});

test('a rejected import says which file is wrong', async () => {
    const url = await serve((_req, res) => {
        res.statusCode = 422;
        res.end(JSON.stringify({ detail: {
            message: 'rejected',
            issues: [{ path: 'a.cbl', reason: 'empty file' }]
        } }));
    });
    await assert.rejects(requestJson(url, '/x', 1000),
        failsWith('http', /rejected \(a\.cbl: empty file\)$/, 422));
});
