"use strict";
/* Start: `node server.js` with the environment described in docs/v2/ZOWE.md. Stop: Ctrl+C. */
const { createServer, basicSession, profileSession } = require("./adapter");

const env = process.env;
if (env.NODE_TLS_REJECT_UNAUTHORIZED === "0") {
  console.error("Refusing to start: NODE_TLS_REJECT_UNAUTHORIZED=0 disables certificate checks.");
  process.exit(1);
}
const timeoutMs = Number(env.ZOWE_ADAPTER_TIMEOUT_SECONDS || 20) * 1000;
if (!(timeoutMs >= 1000 && timeoutMs <= 120_000)) {
  console.error("ZOWE_ADAPTER_TIMEOUT_SECONDS must be between 1 and 120.");
  process.exit(1);
}
const profile = env.ZOWE_ADAPTER_PROFILE;
const session = profile
  ? () => profileSession({ profile, timeoutMs })
  : async () => basicSession({
    host: env.ZOWE_ADAPTER_HOST, port: Number(env.ZOWE_ADAPTER_PORT || 443),
    user: env.ZOWE_ADAPTER_USER, password: env.ZOWE_ADAPTER_PASSWORD, timeoutMs,
  });
const listen = Number(env.ZOWE_ADAPTER_LISTEN_PORT || 8765);
let server;
try {
  server = createServer({
    token: env.ZOWE_ADAPTER_TOKEN, session, encoding: env.ZOWE_ADAPTER_ENCODING,
    allowed: (env.ZOWE_ADAPTER_ALLOWED_DATASETS || "").split(",").map((p) => p.trim().toUpperCase()).filter(Boolean),
    environment: env.ZOWE_ADAPTER_ENVIRONMENT,
    ussRoot: env.ZOWE_ADAPTER_USS_ROOT,
    python: env.ZOWE_ADAPTER_PYTHON,
    jobCard: {
      account: env.ZOWE_ADAPTER_JOB_ACCOUNT, jobClass: env.ZOWE_ADAPTER_JOB_CLASS, msgClass: env.ZOWE_ADAPTER_JOB_MSGCLASS,
    },
    jcl: (env.ZOWE_ADAPTER_ALLOWED_JCL || "").split(",").map((m) => m.trim().toUpperCase()).filter(Boolean),
  });
} catch (error) {
  console.error(`Refusing to start: ${error.message}`);
  process.exit(1);
}
server.listen(listen, "127.0.0.1", () => console.log(`VeriShift Zowe adapter on http://127.0.0.1:${listen}`));
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => server.close(() => process.exit(0)));
