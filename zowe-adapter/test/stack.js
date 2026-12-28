"use strict";
/* For the Python end-to-end test: fake z/OSMF plus the adapter, plain HTTP on loopback only here. */
const http = require("node:http");
const imperative = require("@zowe/imperative");
const { createServer } = require("../adapter");
const { handler, USER, PASSWORD } = require("./fake-zosmf");

const fake = http.createServer(handler({ requests: [], stdout: process.env.FAKE_STDOUT, corrupt: !!process.env.FAKE_CORRUPT,
  sequential: process.env.FAKE_SEQUENTIAL ? { "IBMUSER.DEMO.DATA": [Buffer.from("c1400d0a00ff4040", "hex"), Buffer.alloc(8, 0x40)] } : {} }));
fake.listen(0, "127.0.0.1", () => {
  const session = async () => new imperative.Session({
    hostname: "127.0.0.1", port: fake.address().port, protocol: "http", type: "basic", user: USER, password: PASSWORD,
  });
  const adapter = createServer({ token: process.env.ZOWE_ADAPTER_TOKEN, session, allowed: ["IBMUSER.DEMO.**"], log: () => {},
    environment: "stand-in", ussRoot: "/u/veri", python: "/usr/lpp/python/bin/python3", jcl: ["IBMUSER.DEMO.JCL(RUNCBL)"] });
  adapter.listen(0, "127.0.0.1", () => console.log(adapter.address().port));
});
process.stdin.on("end", () => process.exit(0)).resume();  // ends with the test that started it
