"use strict";
/* A stand-in z/OSMF for tests: the real Zowe SDK talks to it over local sockets. No mainframe. */
const MEMBERS = {
  "IBMUSER.DEMO.CBL(MAIN)": "IDENTIFICATION DIVISION.\nPROGRAM-ID. MAIN.\nPROCEDURE DIVISION.\n    COPY CALC.\n    STOP RUN.\n",
  "IBMUSER.DEMO.CPY(CALC)": "    DISPLAY 1.\n",
};
const USER = "IBMUSER";
const PASSWORD = "pw-must-not-leak";

function handler(state) {
  return (request, response) => {
    state.requests.push({ method: request.method, url: request.url, headers: request.headers });
    const send = (status, body) => {
      response.writeHead(status, { "content-type": typeof body === "string" ? "text/plain" : "application/json" });
      response.end(typeof body === "string" || Buffer.isBuffer(body) ? body : JSON.stringify(body));
    };
    if (state.hang) return;
    if (state.status) return send(state.status, { message: `refused ${PASSWORD}` });
    const url = new URL(request.url, "http://x");
    const path = decodeURIComponent(url.pathname);
    const expected = `Basic ${Buffer.from(`${USER}:${PASSWORD}`).toString("base64")}`;
    if (path === "/zosmf/info") return send(200, { zosmf_version: "27" });
    if (request.headers.authorization !== expected) return send(401, {});
    if (path.startsWith("/zosmf/restfiles/fs") || path.startsWith("/zosmf/restjobs/")) {
      const chunks = [];
      request.on("data", (chunk) => chunks.push(chunk));
      request.on("end", () => roundtrip(state, request, url, path, Buffer.concat(chunks), send));
      return;
    }
    const names = Object.keys(MEMBERS);
    const sequential = state.sequential ?? {};  // name -> records (Buffers)
    let items;
    if (path === "/zosmf/restfiles/ds") {
      const level = url.searchParams.get("dslevel");
      items = [...new Set(names.map((n) => n.split("(")[0]))].map((dsname) => ({ dsname, dsorg: "PO", recfm: "FB", lrecl: "80" }))
        .concat(Object.keys(sequential).map((dsname) => ({ dsname, dsorg: "PS", recfm: "FB", lrecl: "8" })))
        .filter((i) => level.endsWith(".**") ? i.dsname.startsWith(level.slice(0, -2)) : i.dsname === level);
    } else if (path.endsWith("/member")) {
      const dataset = path.split("/").at(-2);
      items = names.filter((n) => n.startsWith(`${dataset}(`)).map((n) => ({ member: n.slice(dataset.length + 1, -1) }));
    } else {
      const name = path.split("/").at(-1);
      const content = state.content ?? MEMBERS[name];
      const type = request.headers["x-ibm-data-type"];
      if (type === "record" || type === "binary") {
        const records = sequential[name]
          ?? (content === undefined ? undefined : content.toString().split("\n").filter(Boolean).map((l) => Buffer.from(l)));
        if (records === undefined) return send(404, {});
        const framed = records.flatMap((r) => {
          if (type === "binary") return [r];
          const length = Buffer.alloc(4);
          length.writeUInt32BE(r.length);
          return [length, r];
        });
        return send(200, Buffer.concat(framed));
      }
      return content === undefined ? send(404, {}) : send(200, content);
    }
    return send(200, { items, returnedRows: items.length, moreRows: state.moreRows ?? false });
  };
}

/* USS files and jobs, in memory. A submitted BPXBATCH job runs nothing: it "writes" state.stdout. */
function roundtrip(state, request, url, path, body, send) {
  state.folders ??= new Set(["/u/veri"]);
  state.files ??= new Map();
  state.jobs ??= [];
  if (path.startsWith("/zosmf/restfiles/fs")) {
    const listed = url.searchParams.get("path");
    if (listed !== null) {
      if (!state.folders.has(listed)) return send(404, {});
      const items = [...state.folders, ...state.files.keys()]
        .filter((p) => p !== listed && p.slice(0, p.lastIndexOf("/")) === listed)
        .map((p) => ({
          name: p.slice(listed.length + 1), mode: state.folders.has(p) ? "drwxr-x---" : "-rw-r-----",
          size: state.files.get(p)?.length ?? 0,
        }));
      return send(200, { items, returnedRows: items.length, totalRows: items.length });
    }
    const target = "/" + path.slice("/zosmf/restfiles/fs".length).replace(/^\/+/, "");
    if (request.method === "POST") {
      if (state.folders.has(target) || !state.folders.has(target.slice(0, target.lastIndexOf("/")))) return send(400, {});
      state.folders.add(target);
      return send(201, "");
    }
    if (request.method === "PUT") {
      // A JSON body is a utility request (the SDK tags uploads with chtag), not file content.
      if (request.headers["content-type"] === "application/json") return send(200, {});
      state.files.set(target, body);
      return send(201, "");
    }
    const data = state.files.get(target);
    if (data === undefined) return send(404, {});
    return send(200, state.corrupt ? Buffer.concat([data, Buffer.from("x")]) : data);
  }
  if (request.method === "PUT") {
    const text = body.toString("utf8");
    const jobname = /^\/\/(\S+) +JOB /.exec(text)?.[1] ?? "MEMBERJB";
    const job = { jobname, jobid: `JOB${String(state.jobs.length + 1).padStart(5, "0")}`, jcl: text };
    state.jobs.push(job);
    const work = /\nSH (\S+)\/run\.sh\n/.exec(text)?.[1];
    if (work) state.files.set(`${work}/stdout.txt`, Buffer.from(state.stdout ?? ""))
      .set(`${work}/stderr.txt`, Buffer.alloc(0));
    return send(201, { jobname: job.jobname, jobid: job.jobid, status: "INPUT", retcode: null });
  }
  const [, , , , jobname, jobid, files, id, records] = path.split("/");
  const job = state.jobs.find((j) => j.jobname === jobname && j.jobid === jobid);
  if (!job) return send(404, {});
  if (records) return send(200, "IEF403I STARTED\n");
  if (files && !id) return send(200, [{ id: 2, jobname, jobid, ddname: "JESMSGLG", stepname: "JES2" }]);
  return send(200, {
    jobname, jobid, status: state.jobStatus ?? "OUTPUT",
    retcode: state.jobStatus ? null : state.retcode ?? "CC 0000",
  });
}

module.exports = { handler, MEMBERS, USER, PASSWORD };
