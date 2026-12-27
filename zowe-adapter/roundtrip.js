"use strict";
/* USS deployment and job operations. Writes go only into folders this service creates under the configured
 * USS root. No JCL or shell text is accepted: it is built here, or a member on the allowlist is submitted. */
const crypto = require("node:crypto");
const { List, Get, Create, Upload } = require("@zowe/zos-files-for-zowe-sdk");
const { GetJobs, SubmitJobs } = require("@zowe/zos-jobs-for-zowe-sdk");
const { Refusal } = require("./refusal");

const SEGMENT = /^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$/;
const ABSOLUTE = /^(\/[A-Za-z0-9_][A-Za-z0-9._-]*)+$/;
const MEMBER_REF = /^[A-Z#$@][A-Z0-9#$@-]{0,7}(\.[A-Z#$@][A-Z0-9#$@-]{0,7})*\([A-Z#$@][A-Z0-9#$@]{0,7}\)$/;
const JOB_NAME = /^[A-Z#$@][A-Z0-9#$@]{0,7}$/;
const JOB_ID = /^(JOB|J|STC|TSU)[0-9]{5,7}$/;
const RESERVED = new Set(["run.sh", "stdin.txt", "stdout.txt", "stderr.txt"]);
const MAX_FILES = 20;
const MAX_FILE_BYTES = 1_000_000;
const MAX_ITEMS = 500;
const MAX_SPOOL_FILES = 20;
const MAX_SPOOL_CHARS = 100_000;
const MAX_COMMAND = 72;  // one inline JCL record

const sha256 = (data) => crypto.createHash("sha256").update(data).digest("hex");
const invalid = () => new Refusal(422, "invalid_request");

function roundtrip({ session, ussRoot, python, jobCard = {}, jcl = [], environment }) {
  const label = environment || "unlabelled";
  if (!/^[A-Za-z0-9 ._-]{1,40}$/.test(label)) throw new Error("the environment label is invalid");
  const account = jobCard.account || "";
  const jobClass = jobCard.jobClass || "A";
  const msgClass = jobCard.msgClass || "H";
  if (ussRoot && !ABSOLUTE.test(ussRoot)) {
    throw new Error("the USS root must be an absolute folder, without a trailing slash");
  }
  if (python && !ABSOLUTE.test(python)) throw new Error("the Python path must be an absolute path");
  if (!/^[A-Za-z0-9#$@,.()-]{0,30}$/.test(account) || !/^[A-Z0-9]$/.test(jobClass) || !/^[A-Z0-9]$/.test(msgClass)) {
    throw new Error("the job card values are invalid");
  }
  if (!jcl.every((m) => MEMBER_REF.test(m))) throw new Error("the JCL allowlist needs entries like HLQ.JCL(NAME)");

  const host = (current) => `${current.ISession.hostname}:${current.ISession.port}`;
  const root = () => {
    if (!ussRoot) throw new Refusal(503, "uss_not_configured");
    return ussRoot;
  };
  /** A path at or below the root. */
  const inside = (value) => {
    const base = root();
    if (value === base) return base;
    if (typeof value !== "string" || value.length > 255 || !value.startsWith(`${base}/`)
        || !value.slice(base.length + 1).split("/").every((part) => SEGMENT.test(part))) {
      throw new Refusal(403, "path_not_allowed");
    }
    return value;
  };
  const name = (value) => {
    if (typeof value !== "string" || !SEGMENT.test(value)) throw invalid();
    return value;
  };
  const bytes = (value) => {
    if (typeof value !== "string") throw invalid();
    const data = Buffer.from(value, "base64");
    if (data.length > MAX_FILE_BYTES) throw new Refusal(413, "too_large");
    return data;
  };
  const decode = (files) => {
    if (!Array.isArray(files) || files.length > MAX_FILES) throw invalid();
    const seen = new Set();
    return files.map((file) => {
      const fileName = name(file?.name);
      if (seen.has(fileName)) throw invalid();
      seen.add(fileName);
      return { name: fileName, data: bytes(file.content_base64) };
    });
  };
  const read = (current, path) =>
    Get.USSFile(current, path, { binary: true, maxBufferedResponseBytes: MAX_FILE_BYTES + 1 });
  const makeFolder = async (current, path) => {
    try {
      await Create.uss(current, path, "directory", "rwxr-x---");
    } catch (error) {
      const status = Number(error?.mDetails?.errorCode);
      if (!status || status === 401 || status === 403) throw error;
      throw new Refusal(409, "folder_not_created");  // it exists, or its parent does not
    }
  };
  /** Binary upload, then read back: what is reported is what is on the mainframe. */
  const store = async (current, folder, files) => {
    const stored = [];
    for (const { name: fileName, data } of files) {
      await Upload.bufferToUssFile(current, `${folder}/${fileName}`, data, { binary: true });
      const back = await read(current, `${folder}/${fileName}`);
      stored.push({ name: fileName, sha256: sha256(back), size: back.length, intact: back.equals(data) });
    }
    return stored;
  };
  const submitted = (job, current) => {
    if (!JOB_NAME.test(job?.jobname) || !JOB_ID.test(job?.jobid)) throw new Refusal(502, "mainframe_error");
    return { host: host(current), jobname: job.jobname, jobid: job.jobid };
  };
  const identify = ({ jobname, jobid }) => {
    if (!JOB_NAME.test(jobname ?? "") || !JOB_ID.test(jobid ?? "")) throw invalid();
    return { jobname, jobid };
  };

  return {
    "/v1/capabilities": async () => ({
      environment: label, uss_root: ussRoot || null, deploy: Boolean(ussRoot), run_python: Boolean(ussRoot && python), jcl_members: jcl,
    }),
    "/v1/uss/list": async ({ path }) => {
      const target = inside(path);
      const current = await session();
      const body = (await List.fileList(current, target, { maxLength: MAX_ITEMS }))?.apiResponse;
      if (!Array.isArray(body?.items)) throw new Refusal(502, "mainframe_error");
      const entries = body.items.filter((i) => i.name !== "." && i.name !== "..").map((i) => ({
        name: String(i.name),
        type: String(i.mode).startsWith("d") ? "directory" : String(i.mode).startsWith("-") ? "file" : "other",
        size: Number(i.size) || 0,
      }));
      return { host: host(current), entries, truncated: body.totalRows > body.returnedRows };
    },
    "/v1/uss/file": async ({ path }) => {
      const target = inside(path);
      const current = await session();
      const data = await read(current, target);
      if (data.length > MAX_FILE_BYTES) throw new Refusal(502, "too_large");
      return { host: host(current), content_base64: data.toString("base64") };
    },
    "/v1/uss/create": async ({ folder, files }) => {
      const target = `${root()}/${name(folder)}`;
      const decoded = decode(files);
      const current = await session();
      await makeFolder(current, target);
      return { host: host(current), directory: target, files: await store(current, target, decoded) };
    },
    "/v1/jobs/run-python": async ({ folder, run, stdin_base64, files, jobname }) => {
      const deployment = `${root()}/${name(folder)}`;
      if (!python) throw new Refusal(503, "python_not_configured");
      const work = `${deployment}/${name(run)}`;
      const command = `SH ${work}/run.sh`;
      if (command.length > MAX_COMMAND) throw new Refusal(422, "path_too_long");
      if (!JOB_NAME.test(jobname ?? "")) throw invalid();
      const stdin = bytes(stdin_base64);
      const inputs = decode(files);
      if (inputs.some((f) => RESERVED.has(f.name))) throw invalid();
      // Sent as text so the shell can read it; chtag marks the byte-exact uploads as UTF-8.
      const script = [
        `cd ${work} || exit 98`,
        "export _BPXK_AUTOCVT=ON PYTHONUTF8=1 PYTHONIOENCODING=utf-8",
        "export _CEE_RUNOPTS='FILETAG(AUTOCVT,AUTOTAG) POSIX(ON)'",
        ...["../candidate.py", "stdin.txt", ...inputs.map((f) => f.name)].map((f) => `chtag -tc UTF-8 ${f}`),
        `${python} ../candidate.py <stdin.txt >stdout.txt 2>stderr.txt`,
        "",
      ].join("\n");
      const current = await session();
      await makeFolder(current, work);
      const stored = await store(current, work, [...inputs, { name: "stdin.txt", data: stdin }]);
      if (!stored.every((f) => f.intact)) throw new Refusal(502, "integrity_failed");
      await Upload.bufferToUssFile(current, `${work}/run.sh`, Buffer.from(script));
      const job = [
        `//${jobname} JOB (${account}),'VERISHIFT',CLASS=${jobClass},MSGCLASS=${msgClass}`,
        "//STEP1    EXEC PGM=BPXBATCH,REGION=0M",
        "//STDPARM  DD *",
        command,
        "/*",
        "//STDOUT   DD SYSOUT=*",
        "//STDERR   DD SYSOUT=*",
        "",
      ].join("\n");
      return { ...submitted(await SubmitJobs.submitJcl(current, job), current), directory: work };
    },
    "/v1/jobs/submit-member": async ({ member }) => {
      if (!jcl.includes(member)) throw new Refusal(403, "jcl_not_allowed");
      const current = await session();
      return submitted(await SubmitJobs.submitJob(current, `//'${member}'`), current);
    },
    "/v1/jobs/status": async (body) => {
      const { jobname, jobid } = identify(body);
      const current = await session();
      const job = await GetJobs.getStatus(current, jobname, jobid);
      return { host: host(current), status: String(job.status), retcode: job.retcode == null ? null : String(job.retcode) };
    },
    "/v1/jobs/spool": async (body) => {
      const { jobname, jobid } = identify(body);
      const current = await session();
      const listed = await GetJobs.getSpoolFiles(current, jobname, jobid);
      const spool = [];
      for (const file of listed.slice(0, MAX_SPOOL_FILES)) {
        const text = String(await GetJobs.getSpoolContentById(current, jobname, jobid, file.id));
        spool.push({
          stepname: String(file.stepname ?? ""), ddname: String(file.ddname ?? ""),
          content: text.slice(0, MAX_SPOOL_CHARS), truncated: text.length > MAX_SPOOL_CHARS,
        });
      }
      return { host: host(current), spool, omitted: Math.max(0, listed.length - MAX_SPOOL_FILES) };
    },
  };
}

module.exports = { roundtrip };
