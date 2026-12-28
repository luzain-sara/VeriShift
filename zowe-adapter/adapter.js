"use strict";
/* z/OSMF access through the Zowe SDK, for the VeriShift backend on the same machine.
 * Fixed operations only. Dataset operations are reads. USS writes and job submission (roundtrip.js) are
 * off unless configured. The mainframe credentials stay in this process. Error answers
 * are a code only: SDK messages can name hosts, users and headers and are never passed on or logged. */
const crypto = require("node:crypto");
const http = require("node:http");
const imperative = require("@zowe/imperative");
const { List, Get } = require("@zowe/zos-files-for-zowe-sdk");
const { CheckStatus } = require("@zowe/zosmf-for-zowe-sdk");
const { Refusal } = require("./refusal");
const { roundtrip } = require("./roundtrip");

const QUALIFIER = "[A-Z#$@][A-Z0-9#$@-]{0,7}";
const DATASET = new RegExp(`^${QUALIFIER}(\\.${QUALIFIER})*$`);
const MEMBER = /^[A-Z#$@][A-Z0-9#$@]{0,7}$/;
const MAX_ITEMS = 500;
const MAX_MEMBER_BYTES = 1_000_000;
const MAX_REQUEST_BYTES = 4096;
const MAX_UPLOAD_REQUEST_BYTES = 6_000_000;
const UPLOADS = new Set(["/v1/uss/create", "/v1/jobs/run-python"]);
const MAX_ACTIVE = 4;
const TLS_CODES = /CERT|SSL|TLS|SELF_SIGNED|UNABLE_TO_VERIFY|ERR_OSSL/i;
// The SDK's own logger prints failed responses, including whatever the server echoed back. Keep it quiet.
const quiet = new Proxy({}, { get: () => () => "" });
imperative.Logger.getLoggerCategory = () => quiet;
const TIMEOUT_CODES = /ETIMEDOUT|ESOCKETTIMEDOUT|ECONNABORTED/;
const NETWORK_CODES = /ECONNREFUSED|ENOTFOUND|ECONNRESET|EHOSTUNREACH|ENETUNREACH|EAI_AGAIN|EPIPE/;

/** One code for an SDK failure, from its structured fields only. */
function classify(error) {
  if (error instanceof Refusal) return error;
  const details = error?.mDetails ?? error ?? {};
  const http = Number(details.httpStatus ?? details.errorCode);
  if (http === 401) return new Refusal(502, "auth_failed");
  if (http === 403) return new Refusal(502, "forbidden");
  if (http === 404) return new Refusal(404, "not_found");
  const causes = [];
  for (let c = details.causeErrors ?? error?.cause, n = 0; c && n < 5; c = c.causeErrors ?? c.mDetails?.causeErrors, n++) {
    causes.push(c.code ?? "", c.errno ?? "", c.message ?? "");
  }
  const text = [...causes, details.msg ?? "", error?.message ?? ""].join(" ");
  if (/exceeds the maximum/.test(text)) return new Refusal(502, "too_large");
  if (details.source === "timeout" || TIMEOUT_CODES.test(text) || /timed out/i.test(text)) {
    return new Refusal(504, "timeout");
  }
  if (TLS_CODES.test(causes.join(" "))) return new Refusal(502, "tls_failed");
  if (NETWORK_CODES.test(text)) return new Refusal(502, "unreachable");
  return new Refusal(502, "mainframe_error");
}

/** A basic-authentication session from values given at start. TLS verification is always on. */
function basicSession({ host, port, user, password, timeoutMs }) {
  if (!host) throw new Refusal(503, "missing_profile");
  if (!user || !password) throw new Refusal(503, "missing_credentials");
  if (/[:/@\s]/.test(host) || !Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Refusal(503, "invalid_configuration");
  }
  return new imperative.Session({
    hostname: host, port, user, password, type: "basic", protocol: "https", rejectUnauthorized: true,
    socketConnectTimeout: timeoutMs, requestCompletionTimeout: timeoutMs,
  });
}

/** A named zosmf profile of the user's global Zowe team configuration (ZOWE_CLI_HOME or ~/.zowe). */
async function profileSession({ profile, timeoutMs }) {
  let info, found, args;
  try {
    const credMgrOverride = imperative.ProfileCredentials.defaultCredMgrWithKeytar(
      () => require("@zowe/secrets-for-zowe-sdk").keyring);
    info = new imperative.ProfileInfo("zowe", { credMgrOverride });
    await info.readProfilesFromDisk({ projectDir: false });  // never a config found in the working folder
    found = info.getAllProfiles("zosmf").find((p) => p.profName === profile);
  } catch {
    throw new Refusal(503, "invalid_configuration");
  }
  if (!found) throw new Refusal(503, "missing_profile");
  try {
    args = info.mergeArgsForProfile(found, { getSecureVals: true }).knownArgs;
  } catch {
    throw new Refusal(503, "missing_credentials");
  }
  const value = (name) => args.find((a) => a.argName === name)?.argValue;
  if (!value("host")) throw new Refusal(503, "invalid_configuration");
  if (value("rejectUnauthorized") === false || (value("protocol") ?? "https") !== "https") {
    throw new Refusal(503, "invalid_configuration");  // unverified or unencrypted connections are refused
  }
  if (!(value("user") && value("password")) && !value("tokenValue")) throw new Refusal(503, "missing_credentials");
  const session = imperative.ProfileInfo.createSession(args);
  Object.assign(session.ISession, {
    rejectUnauthorized: true, socketConnectTimeout: timeoutMs, requestCompletionTimeout: timeoutMs,
  });
  return session;
}

function datasetName(value) {
  if (typeof value !== "string" || value.length > 44 || !DATASET.test(value)) throw new Refusal(422, "invalid_request");
  return value;
}

function operations({ session, allowed, encoding }) {
  const permitted = (dataset) => {
    const name = datasetName(dataset);
    if (!allowed.some((p) => (p.endsWith(".**") ? name.startsWith(p.slice(0, -2)) : name === p))) {
      throw new Refusal(403, "not_allowed");
    }
    return name;
  };
  const listing = (response, name) => {
    const body = response?.apiResponse;
    if (!Array.isArray(body?.items) || body.items.some((i) => typeof i?.[name] !== "string")) {
      throw new Refusal(502, "mainframe_error");
    }
    // Fewer items than rows returned: the SDK dropped names it could not parse.
    const truncated = body.moreRows === true || body.items.length >= MAX_ITEMS || body.items.length < body.returnedRows;
    return { items: body.items, truncated };
  };
  const host = (current) => `${current.ISession.hostname}:${current.ISession.port}`;
  return {
    "/v1/check": async () => {
      const current = await session();
      await CheckStatus.getZosmfInfo(current);
      await List.dataSet(current, allowed[0], { maxLength: 1 });  // the info service alone proves no sign-in
      return { host: host(current) };
    },
    "/v1/datasets": async ({ pattern }) => {
      // a configured filter, or one permitted full name
      if (!allowed.includes(pattern)) {
        if (typeof pattern !== "string" || !DATASET.test(pattern)) throw new Refusal(403, "not_allowed");
        permitted(pattern);
      }
      const current = await session();
      const { items, truncated } = listing(
        await List.dataSet(current, pattern, { attributes: true, maxLength: MAX_ITEMS }), "dsname");
      const metadata = items.map(({ dsname, dsorg, recfm, lrecl }) => ({ dsname, dsorg, recfm, lrecl }));
      return { host: host(current), items: metadata, truncated };
    },
    "/v1/members": async ({ dataset }) => {
      const name = permitted(dataset);
      const current = await session();
      const { items, truncated } = listing(await List.allMembers(current, name, { maxLength: MAX_ITEMS }), "member");
      return { host: host(current), members: items.map((i) => i.member), truncated };
    },
    // A sequential dataset or a member as z/OSMF sends it; record mode keeps the 4-byte length prefixes.
    "/v1/content": async ({ dataset, member, mode, encoding: codepage, maxBytes }) => {
      const name = permitted(dataset);
      if ((member !== undefined && (typeof member !== "string" || !MEMBER.test(member)))
          || !["record", "binary", "text"].includes(mode)
          || (codepage !== undefined && (typeof codepage !== "string" || !/^IBM-[0-9]{2,5}$/.test(codepage)))
          || !Number.isInteger(maxBytes) || maxBytes < 1 || maxBytes > MAX_MEMBER_BYTES) {
        throw new Refusal(422, "invalid_request");
      }
      const current = await session();
      const options = { maxBufferedResponseBytes: mode === "text" ? maxBytes * 2 : maxBytes };
      if (mode === "text") Object.assign(options, { localEncoding: "text/plain; charset=UTF-8" },
        codepage ? { encoding: codepage } : {});
      else options[mode] = true;
      let content = await Get.dataSet(current, member === undefined ? name : `${name}(${member})`, options);
      if (mode === "text" && process.platform === "win32") {
        content = Buffer.from(content.toString("latin1").replace(/\r\n/g, "\n"), "latin1");
      }
      if (content.length > maxBytes) throw new Refusal(502, "too_large");
      return { host: host(current), content_base64: content.toString("base64") };
    },
    "/v1/member": async ({ dataset, member, maxBytes }) => {
      const name = permitted(dataset);
      if (typeof member !== "string" || !MEMBER.test(member)
          || !Number.isInteger(maxBytes) || maxBytes < 1 || maxBytes > MAX_MEMBER_BYTES) {
        throw new Refusal(422, "invalid_request");
      }
      const current = await session();
      let content = await Get.dataSet(current, `${name}(${member})`, {
        maxBufferedResponseBytes: maxBytes * 2,  // room for the line-end translation undone below
        ...(encoding ? { encoding } : {}),
      });
      // In text mode the SDK turns line ends into this machine's; keep what z/OSMF sent (LF).
      if (process.platform === "win32") content = Buffer.from(content.toString("latin1").replace(/\r\n/g, "\n"), "latin1");
      if (content.length > maxBytes) throw new Refusal(502, "too_large");
      return { host: host(current), content_base64: content.toString("base64") };
    },
  };
}

function createServer({ token, session, allowed, encoding, ussRoot, python, jobCard, jcl, environment, log = console.log }) {
  if (typeof token !== "string" || token.length < 16) throw new Error("the service token needs at least 16 characters");
  if (!allowed.length || !allowed.every((p) => DATASET.test(p.replace(/\.\*\*$/, "")))) {
    throw new Error("the dataset allowlist needs names, each optionally ending in .**");
  }
  const routes = {
    ...operations({ session, allowed, encoding }),
    ...roundtrip({ session, ussRoot, python, jobCard, jcl, environment }),
  };
  const digest = (value) => crypto.createHash("sha256").update(value).digest();
  const expected = digest(`Bearer ${token}`);
  let active = 0;

  const server = http.createServer(async (request, response) => {
    const answer = (status, body) => {
      const data = Buffer.from(JSON.stringify(body));
      response.writeHead(status, { "content-type": "application/json", "content-length": data.length, connection: "close" });
      response.end(data);
      // Route names are fixed strings; nothing from the request or the mainframe is logged.
      log(`${Object.hasOwn(routes, request.url) ? request.url : "(unknown)"} ${status} ${body.error ?? "ok"}`);
    };
    try {
      // A browser page always sends Origin on a cross-site POST; only the backend is a client.
      if (request.headers.origin !== undefined) throw new Refusal(403, "forbidden_origin");
      if (!crypto.timingSafeEqual(digest(request.headers.authorization ?? ""), expected)) {
        throw new Refusal(401, "unauthorized");
      }
      if (request.method !== "POST" || !Object.hasOwn(routes, request.url)) throw new Refusal(404, "unknown_operation");
      if (active >= MAX_ACTIVE) throw new Refusal(429, "busy");
      active++;
      try {
        const chunks = [];
        let size = 0;
        for await (const chunk of request) {
          if ((size += chunk.length) > (UPLOADS.has(request.url) ? MAX_UPLOAD_REQUEST_BYTES : MAX_REQUEST_BYTES)) throw new Refusal(413, "invalid_request");
          chunks.push(chunk);
        }
        let body;
        try {
          body = JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}");
        } catch {
          throw new Refusal(422, "invalid_request");
        }
        if (body === null || typeof body !== "object") throw new Refusal(422, "invalid_request");
        answer(200, await routes[request.url](body));
      } finally {
        active--;
      }
    } catch (error) {
      const refusal = classify(error);
      answer(refusal.status, { error: refusal.code });
    }
  });
  server.requestTimeout = 60_000;
  server.headersTimeout = 10_000;
  return server;
}

module.exports = { createServer, basicSession, profileSession, classify };
