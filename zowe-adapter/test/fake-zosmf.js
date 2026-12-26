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
    const names = Object.keys(MEMBERS);
    let items;
    if (path === "/zosmf/restfiles/ds") {
      items = [...new Set(names.map((n) => n.split("(")[0]))].map((dsname) => ({ dsname, dsorg: "PO", recfm: "FB", lrecl: "80" }));
    } else if (path.endsWith("/member")) {
      const dataset = path.split("/").at(-2);
      items = names.filter((n) => n.startsWith(`${dataset}(`)).map((n) => ({ member: n.slice(dataset.length + 1, -1) }));
    } else {
      const content = state.content ?? MEMBERS[path.split("/").at(-1)];
      return content === undefined ? send(404, {}) : send(200, content);
    }
    return send(200, { items, returnedRows: items.length, moreRows: state.moreRows ?? false });
  };
}

module.exports = { handler, MEMBERS, USER, PASSWORD };
