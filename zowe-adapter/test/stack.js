"use strict";
/* For the Python end-to-end test: fake z/OSMF plus the adapter, plain HTTP on loopback only here. */
const http = require("node:http");
const imperative = require("@zowe/imperative");
const { createServer } = require("../adapter");
const { handler, USER, PASSWORD } = require("./fake-zosmf");

const fake = http.createServer(handler({ requests: [] }));
fake.listen(0, "127.0.0.1", () => {
  const session = async () => new imperative.Session({
    hostname: "127.0.0.1", port: fake.address().port, protocol: "http", type: "basic", user: USER, password: PASSWORD,
  });
  const adapter = createServer({ token: process.env.ZOWE_ADAPTER_TOKEN, session, allowed: ["IBMUSER.DEMO.**"], log: () => {} });
  adapter.listen(0, "127.0.0.1", () => console.log(adapter.address().port));
});
process.stdin.on("end", () => process.exit(0)).resume();  // ends with the test that started it
