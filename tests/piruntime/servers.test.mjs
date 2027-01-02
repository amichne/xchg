// What the extension registers with Pi for the MCP servers of the data file.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { event, host, installed } from "./support.mjs";

const TABLE = new URL("../../conformance/pi-extension/servers.json", import.meta.url);
const { cases } = JSON.parse(readFileSync(TABLE, "utf8"));
const WORK = "/work";

const file = (name, servers) => ({ name, source: `${name}.json`, servers });
const index = cases[0].server;

// A package with these MCP files, loaded by a host that refuses the names in `taken`.
async function serving(t, mcp, options = {}) {
  const document = {
    ...{ type: "PI_EXTENSION", schemaVersion: 1, runtime: 1, plugin: "craft" },
    ...{ instructions: [], hooks: [], mcp },
  };
  const { root, module } = await installed(t, { "plugin.json": JSON.stringify(document) });
  return { root, ...host(module, { cwd: WORK, ...options }) };
}

for (const { name, server, config } of cases) {
  test(`Pi gets ${name}`, async (t) => {
    const { root, did, replay } = await serving(t, [file("one", [server])]);
    assert.deepEqual(did.servers, []);
    await replay(event("session_start startup"));
    const filled = JSON.stringify(config).replaceAll("<ROOT>", root).replaceAll("<WORK>", WORK);
    assert.deepEqual(did.servers, [[server.name, JSON.parse(filled)]]);
    assert.deepEqual(did.shown, []);
  });
}

test("a server that Pi refuses is named, and the others start", async (t) => {
  const named = (name) => ({ ...index, name });
  const mcp = [file("one", [named("a"), named("b")]), file("two", [named("c")])];
  const { did, replay } = await serving(t, mcp, { taken: ["a"] });
  await replay(event("session_start startup"));
  assert.deepEqual(
    did.servers.map(([name]) => name),
    ["b", "c"],
  );
  assert.equal(did.shown.length, 1);
  assert.match(did.shown[0], /^MCP server "a" of plugin "craft" does not start: /);
  assert.match(did.shown[0], /already registered/);
});

test("a file without a server registers nothing", async (t) => {
  const { handlers } = await serving(t, [file("one", [index]), file("two", [])]);
  assert.deepEqual([...handlers.keys()], ["session_start"]);
});
