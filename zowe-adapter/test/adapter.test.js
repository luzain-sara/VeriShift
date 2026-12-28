"use strict";
/* The real SDK against a local stand-in z/OSMF. These say nothing about a live mainframe. */
const test = require("node:test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const os = require("node:os");
const path = require("node:path");
const imperative = require("@zowe/imperative");
const { createServer, basicSession, profileSession } = require("../adapter");
const { handler, MEMBERS, USER, PASSWORD } = require("./fake-zosmf");

const TOKEN = "service-token-for-tests";

// Everything this process prints, so that a credential printed by the SDK itself is caught too.
let printed = "";
for (const stream of [process.stdout, process.stderr]) {
  const write = stream.write.bind(stream);
  stream.write = (chunk, ...rest) => { printed += String(chunk); return write(chunk, ...rest); };
}
const listen = (server) => new Promise((done) => server.listen(0, "127.0.0.1", () => done(server.address().port)));
const close = (server) => new Promise((done) => { server.closeAllConnections(); server.close(done); });

async function stack(t, { state = {}, session, password = PASSWORD, timeoutMs = 5000, options = {} } = {}) {
  state.requests = [];
  const fake = http.createServer(handler(state));
  const port = await listen(fake);
  const logged = [];
  const adapter = createServer({
    token: TOKEN, allowed: ["IBMUSER.DEMO.**"], log: (line) => logged.push(line), ...options,
    session: session ?? (async () => new imperative.Session({
      hostname: "127.0.0.1", port, protocol: "http", type: "basic", user: USER, password,
      socketConnectTimeout: timeoutMs, requestCompletionTimeout: timeoutMs,
    })),
  });
  const own = await listen(adapter);
  t.after(async () => { await close(adapter); await close(fake); });
  const call = async (route, body = {}, headers = { authorization: `Bearer ${TOKEN}` }) => {
    const response = await fetch(`http://127.0.0.1:${own}${route}`, { method: "POST", headers, body: JSON.stringify(body) });
    const text = await response.text();
    assert.ok(![text, logged.join(), printed].some((s) => s.includes(PASSWORD)), "credential disclosed");
    return { status: response.status, body: JSON.parse(text) };
  };
  return { call, state, logged };
}

test("check, datasets, members and member content go through the SDK as reads", async (t) => {
  const { call, state } = await stack(t);
  assert.equal((await call("/v1/check")).status, 200);
  const datasets = await call("/v1/datasets", { pattern: "IBMUSER.DEMO.**" });
  assert.deepEqual(datasets.body.items[0], { dsname: "IBMUSER.DEMO.CBL", dsorg: "PO", recfm: "FB", lrecl: "80" });
  assert.equal(datasets.body.truncated, false);
  assert.deepEqual((await call("/v1/members", { dataset: "IBMUSER.DEMO.CPY" })).body.members, ["CALC"]);
  for (const [dataset, member] of [["IBMUSER.DEMO.CBL", "MAIN"], ["IBMUSER.DEMO.CPY", "CALC"]]) {
    const got = await call("/v1/member", { dataset, member, maxBytes: 1000 });
    assert.equal(Buffer.from(got.body.content_base64, "base64").toString(), MEMBERS[`${dataset}(${member})`]);
  }
  assert.ok(state.requests.every((r) => r.method === "GET"));
});

test("bytes that are not UTF-8 and record boundaries arrive unchanged", async (t) => {
  const raw = Buffer.from([0x41, 0xe9, 0x0a, 0xff, 0x0a]);
  const { call } = await stack(t, { state: { content: raw } });
  const got = await call("/v1/member", { dataset: "IBMUSER.DEMO.CBL", member: "MAIN", maxBytes: 100 });
  assert.deepEqual(Buffer.from(got.body.content_base64, "base64"), raw);
});

test("incomplete listings, empty and missing datasets", async (t) => {
  const { call, state } = await stack(t, { state: { moreRows: true } });
  assert.equal((await call("/v1/members", { dataset: "IBMUSER.DEMO.CBL" })).body.truncated, true);
  assert.deepEqual((await call("/v1/members", { dataset: "IBMUSER.DEMO.EMPTY" })).body.members, []);
  state.status = 404;
  assert.equal((await call("/v1/members", { dataset: "IBMUSER.DEMO.NONE" })).body.error, "not_found");
});

test("the service token, origin, operation and identifiers are checked before any request", async (t) => {
  const { call, state } = await stack(t);
  assert.equal((await call("/v1/check", {}, {})).body.error, "unauthorized");
  assert.equal((await call("/v1/check", {}, { authorization: `Bearer ${TOKEN}`, origin: "http://x" })).status, 403);
  assert.equal((await call("/v1/delete")).body.error, "unknown_operation");
  for (const body of [{ dataset: "SYS1.SECRET" }, { dataset: "IBMUSER.DEMOX" }]) {
    assert.equal((await call("/v1/members", body)).body.error, "not_allowed");
  }
  for (const body of [{ dataset: "IBMUSER.DEMO.CBL", member: "../X", maxBytes: 9 },
    { dataset: "IBMUSER.DEMO.CBL", member: "MAIN", maxBytes: 10 ** 9 },
    { dataset: "IBMUSER.DEMO.CBL?x=1", member: "MAIN", maxBytes: 9 }]) {
    assert.equal((await call("/v1/member", body)).body.error, "invalid_request");
  }
  assert.equal((await call("/v1/datasets", { pattern: "**" })).body.error, "not_allowed");
  assert.equal((await call("/v1/check", { padding: "x".repeat(5000) })).status, 413);
  assert.equal(state.requests.length, 0);
});

test("authentication, authorization, oversize and timeout are told apart", async (t) => {
  const wrong = await stack(t, { password: "wrong" });
  assert.equal((await wrong.call("/v1/check")).body.error, "auth_failed");
  const denied = await stack(t, { state: { status: 403 } });
  assert.equal((await denied.call("/v1/members", { dataset: "IBMUSER.DEMO.CBL" })).body.error, "forbidden");
  const big = await stack(t, { state: { content: "x".repeat(5000) } });
  const member = { dataset: "IBMUSER.DEMO.CBL", member: "MAIN", maxBytes: 1000 };
  assert.equal((await big.call("/v1/member", member)).body.error, "too_large");
  const slow = await stack(t, { state: { hang: true }, timeoutMs: 300 });
  assert.equal((await slow.call("/v1/members", { dataset: "IBMUSER.DEMO.CBL" })).body.error, "timeout");
});

test("a refused connection is a network failure", async (t) => {
  const spare = http.createServer();
  const port = await listen(spare);
  await close(spare);
  const { call } = await stack(t, {
    session: async () => basicSession({ host: "127.0.0.1", port, user: USER, password: PASSWORD, timeoutMs: 3000 }),
  });
  assert.equal((await call("/v1/check")).body.error, "unreachable");
});

test("an untrusted certificate is refused", async (t) => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "zowe-tls-"));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  const [key, cert] = [path.join(folder, "key.pem"), path.join(folder, "cert.pem")];
  try {
    execFileSync("openssl", ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
      "-keyout", key, "-out", cert], { stdio: "ignore", env: { ...process.env, MSYS_NO_PATHCONV: "1" } });
  } catch {
    return t.skip("openssl is not available");
  }
  const seen = [];
  const untrusted = https.createServer({ key: fs.readFileSync(key), cert: fs.readFileSync(cert) },
    (request, response) => { seen.push(request.url); response.end("{}"); });
  const port = await listen(untrusted);
  t.after(() => close(untrusted));
  const { call } = await stack(t, {
    session: async () => basicSession({ host: "127.0.0.1", port, user: USER, password: PASSWORD, timeoutMs: 3000 }),
  });
  assert.equal((await call("/v1/check")).body.error, "tls_failed");
  assert.equal(seen.length, 0);
});

test("missing values are named before anything is sent", () => {
  const given = { host: "mf.example", port: 443, user: "u", password: "p", timeoutMs: 1000 };
  const refused = (change, code) => assert.throws(() => basicSession({ ...given, ...change }), { code });
  refused({ host: "" }, "missing_profile");
  refused({ password: "" }, "missing_credentials");
  refused({ host: "https://mf.example" }, "invalid_configuration");
  assert.equal(basicSession(given).ISession.rejectUnauthorized, true);
});

test("a team configuration profile is read through Imperative", async (t) => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "zowe-home-"));
  const before = process.env.ZOWE_CLI_HOME;
  process.env.ZOWE_CLI_HOME = home;
  t.after(() => {
    before === undefined ? delete process.env.ZOWE_CLI_HOME : (process.env.ZOWE_CLI_HOME = before);
    fs.rmSync(home, { recursive: true, force: true });
  });
  const write = (profiles) => fs.writeFileSync(path.join(home, "zowe.config.json"),
    JSON.stringify({ $schema: "./zowe.schema.json", profiles, defaults: {}, autoStore: false }));
  const good = { host: "mf.example", port: 443, user: "u", password: "p" };
  const fields = { host: "string", port: "number", user: "string", password: "string",
    rejectUnauthorized: "boolean", protocol: "string" };
  fs.writeFileSync(path.join(home, "zowe.schema.json"), JSON.stringify(imperative.ConfigSchema.buildSchema([{
    type: "zosmf", schema: { type: "object", title: "zosmf", description: "zosmf",
      properties: Object.fromEntries(Object.entries(fields).map(([name, type]) => [name, { type }])) } }])));
  write({ good: { type: "zosmf", properties: good }, bare: { type: "zosmf", properties: { host: "mf.example" } },
    open: { type: "zosmf", properties: { ...good, rejectUnauthorized: false } } });
  const load = (profile) => profileSession({ profile, timeoutMs: 1000 });
  const session = await load("good");
  assert.equal(session.ISession.hostname, "mf.example");
  assert.equal(session.ISession.rejectUnauthorized, true);
  await assert.rejects(load("absent"), { code: "missing_profile" });
  await assert.rejects(load("bare"), { code: "missing_credentials" });
  await assert.rejects(load("open"), { code: "invalid_configuration" });
  fs.writeFileSync(path.join(home, "zowe.config.json"), "{ not json");
  await assert.rejects(load("good"), { code: "invalid_configuration" });
});

const ROUNDTRIP = { ussRoot: "/u/veri", python: "/usr/lpp/python/bin/python3", jcl: ["IBMUSER.DEMO.JCL(RUNCBL)"] };
const b64 = (text) => Buffer.from(text).toString("base64");
const CODE = { name: "candidate.py", content_base64: b64("print(1)\n") };

test("USS and job operations are off until configured", async (t) => {
  const { call, state } = await stack(t);
  assert.equal((await call("/v1/capabilities")).body.deploy, false);
  assert.equal((await call("/v1/uss/create", { folder: "d1", files: [CODE] })).body.error, "uss_not_configured");
  assert.equal((await call("/v1/jobs/submit-member", { member: "IBMUSER.DEMO.JCL(RUNCBL)" })).body.error, "jcl_not_allowed");
  assert.equal(state.requests.length, 0);
});

test("a deployment is written to a new folder, read back and never overwritten", async (t) => {
  const { call, state } = await stack(t, { options: ROUNDTRIP });
  const made = await call("/v1/uss/create", { folder: "d1", files: [CODE] });
  assert.equal(made.body.directory, "/u/veri/d1");
  assert.equal(made.body.files[0].intact, true);
  assert.equal(made.body.files[0].size, 9);
  assert.equal((await call("/v1/uss/create", { folder: "d1", files: [CODE] })).body.error, "folder_not_created");
  const listed = await call("/v1/uss/list", { path: "/u/veri/d1" });
  assert.deepEqual(listed.body.entries, [{ name: "candidate.py", type: "file", size: 9 }]);
  state.corrupt = true;
  assert.equal((await call("/v1/uss/create", { folder: "d2", files: [CODE] })).body.files[0].intact, false);
});

test("paths outside the USS root and unsafe names are refused before any request", async (t) => {
  const { call, state } = await stack(t, { options: ROUNDTRIP });
  for (const path of ["/u", "/u/veri2", "/u/veri/../x", "/u/veri//x", "/u/veri/a b", "/etc/passwd"]) {
    assert.equal((await call("/v1/uss/file", { path })).body.error, "path_not_allowed", path);
  }
  for (const folder of ["..", "a/b", ".hidden", "a;b"]) {
    assert.equal((await call("/v1/uss/create", { folder, files: [CODE] })).body.error, "invalid_request", folder);
  }
  assert.equal(state.requests.length, 0);
});

test("a Python run is built from the fixed template; no JCL is accepted from the caller", async (t) => {
  const { call, state } = await stack(t, { options: ROUNDTRIP, state: { stdout: "1\n" } });
  await call("/v1/uss/create", { folder: "d1", files: [CODE] });
  const run = { folder: "d1", run: "r1", jobname: "VSRUN1", stdin_base64: b64("A|1\n"), files: [], jcl: "//EVIL JOB" };
  const job = await call("/v1/jobs/run-python", run);
  assert.equal(job.body.jobid, "JOB00001");
  assert.ok(state.jobs[0].jcl.includes("SH /u/veri/d1/r1/run.sh") && !state.jobs[0].jcl.includes("EVIL"));
  const script = state.files.get("/u/veri/d1/r1/run.sh").toString();
  assert.ok(script.includes("../candidate.py <stdin.txt >stdout.txt"));
  for (const part of ["_BPXK_AUTOCVT=ON", "PYTHONUTF8=1", "FILETAG(AUTOCVT,AUTOTAG)", "chtag -tc UTF-8 stdin.txt"]) {
    assert.ok(script.includes(part), part);
  }
  assert.equal((await call("/v1/jobs/run-python", run)).body.error, "folder_not_created");
  const named = { jobname: job.body.jobname, jobid: job.body.jobid };
  assert.equal((await call("/v1/jobs/status", named)).body.retcode, "CC 0000");
  assert.equal((await call("/v1/jobs/spool", named)).body.spool[0].content, "IEF403I STARTED\n");
  const reserved = { ...run, run: "r2", files: [{ name: "run.sh", content_base64: b64("rm -rf /") }] };
  assert.equal((await call("/v1/jobs/run-python", reserved)).body.error, "invalid_request");
  assert.equal((await call("/v1/jobs/submit-member", { member: "IBMUSER.DEMO.JCL(OTHER)" })).body.error, "jcl_not_allowed");
  assert.equal((await call("/v1/jobs/submit-member", { member: "IBMUSER.DEMO.JCL(RUNCBL)" })).body.jobname, "MEMBERJB");
});

const framed = (...records) => Buffer.concat(records.flatMap((r) => {
  const length = Buffer.alloc(4);
  length.writeUInt32BE(r.length);
  return [length, r];
}));

test("content: record and binary bytes of a sequential dataset arrive unchanged", async (t) => {
  const records = [Buffer.from([0xc1, 0x40, 0x0d, 0x0a, 0x00, 0xff, 0x40, 0x40]), Buffer.alloc(8, 0x40)];
  const { call, state } = await stack(t, { state: { sequential: { "IBMUSER.DEMO.DATA": records } } });
  for (const [mode, expected] of [["record", framed(...records)], ["binary", Buffer.concat(records)]]) {
    const got = await call("/v1/content", { dataset: "IBMUSER.DEMO.DATA", mode, maxBytes: 1000 });
    assert.deepEqual(Buffer.from(got.body.content_base64, "base64"), expected);
    assert.equal(state.requests.at(-1).headers["x-ibm-data-type"], mode);
  }
  assert.ok(state.requests.every((r) => r.method === "GET"));
  assert.equal((await call("/v1/content", { dataset: "IBMUSER.DEMO.DATA", mode: "record", maxBytes: 8 })).body.error,
    "too_large");
  for (const body of [{ dataset: "SYS1.SECRET", mode: "record", maxBytes: 8 },
    { dataset: "IBMUSER.DEMO.DATA", mode: "ascii", maxBytes: 8 },
    { dataset: "IBMUSER.DEMO.DATA", mode: "text", encoding: "IBM-037;x", maxBytes: 8 }]) {
    assert.ok(["not_allowed", "invalid_request"].includes((await call("/v1/content", body)).body.error));
  }
});

test("content: text mode asks for UTF-8 from the declared code page", async (t) => {
  const { call, state } = await stack(t);
  const got = await call("/v1/content",
    { dataset: "IBMUSER.DEMO.CPY", member: "CALC", mode: "text", encoding: "IBM-037", maxBytes: 100 });
  assert.equal(Buffer.from(got.body.content_base64, "base64").toString(), MEMBERS["IBMUSER.DEMO.CPY(CALC)"]);
  const sent = state.requests.at(-1).headers;
  assert.equal(sent["x-ibm-data-type"], "text;fileEncoding=IBM-037");
  assert.equal(sent["content-type"], "text/plain; charset=UTF-8");
});
