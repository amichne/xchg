// The factory of extension.mjs in a package, and the form of the file itself.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { pathToFileURL } from "node:url";

import { EXTENSION, event, installed, plugin, script } from "./support.mjs";

const DOCUMENTS = new URL("../../conformance/pi-extension/", import.meta.url);

// A host that records each use of it.
function host() {
  const uses = [];
  const used = (use) => (_, key) => {
    uses.push(`${use} ${String(key)}`);
    return () => {};
  };
  return { uses, pi: new Proxy({}, { get: used("get"), set: used("set"), has: used("has") }) };
}

const document = (name) => readFileSync(new URL(name, DOCUMENTS));

for (const name of ["valid/instruction-only.json", "valid/mcp-only.json"]) {
  test(`the factory registers nothing for ${name}, which has no hook`, async (t) => {
    const data = document(name);
    const { root, module } = await installed(t, { "plugin.json": data });
    const { uses, pi } = host();
    assert.equal(module.default(pi), undefined);
    assert.deepEqual(uses, []);
    assert.equal(module.read(data).value.root.href, pathToFileURL(`${root}/`).href);
  });
}

const only = (...names) => ({ sources: { type: "ONLY", names } });
for (const [kind, fields, types] of [
  ["SESSION_START", {}, ["session_start", "session_compact"]],
  ["SESSION_START", only("STARTUP", "FORK"), ["session_start"]],
  ["SESSION_START", only("COMPACT"), ["session_compact"]],
  ["PROMPT_SUBMIT", {}, ["input", "before_agent_start"]],
  ["PRE_TOOL", {}, ["tool_call", "tool_result"]],
  ["STOP", {}, ["agent_before_settle"]],
]) {
  test(`the factory registers ${types.join(" and ")} for ${kind}`, async (t) => {
    const { handlers, did } = await plugin(t, kind, [script("exit 0", fields)]);
    assert.deepEqual([...handlers.keys()], [...types, "session_shutdown"]);
    assert.deepEqual([did.sent, did.shown], [[], []]);
  });
}

// A replay of an event whose handler is absent would prove nothing.
test("the host of these tests answers nothing for an event without a handler", async (t) => {
  const { replay } = await plugin(t, "STOP", [script("exit 2")]);
  assert.equal(await replay(event("tool_call write")), undefined);
});

for (const [name, refusal] of [
  ["invalid/runtime-2.json", { reason: "UNSUPPORTED_RUNTIME", at: "$.runtime" }],
  ["invalid-bytes/repeated-field.json", { reason: "INVALID_JSON", at: "$" }],
  [
    "invalid/null-status-in-binding.json",
    {
      reason: "INVALID_BINDINGS",
      code: "INVALID_SHAPE",
      at: "$.hooks[0].bindings.bindings[0].status",
    },
  ],
]) {
  test(`the factory throws for ${name}`, async (t) => {
    const { module } = await installed(t, { "plugin.json": document(name) });
    const { uses, pi } = host();
    assert.throws(
      () => module.default(pi),
      (error) => {
        assert.ok(error instanceof module.RefusedDataFile);
        assert.deepEqual(error.refusal, { ok: false, ...refusal });
        assert.match(error.message, new RegExp(refusal.reason));
        assert.ok(error.message.includes(refusal.at));
        return true;
      },
    );
    assert.deepEqual(uses, []);
  });
}

test("the factory throws without a data file", async (t) => {
  const { module } = await installed(t, {});
  const { uses, pi } = host();
  assert.throws(() => module.default(pi), { code: "ENOENT" });
  assert.deepEqual(uses, []);
});

const source = readFileSync(EXTENSION, "utf8");

test("the first line says whose file it is", () => {
  assert.equal(source.split("\n")[0], "// xchg Pi extension, runtime 1. xchg owns this file.");
});

test("the file imports only from node:", () => {
  const loads = source.matchAll(/\b(?:from|import)\s*\(?\s*(["'`])(.*?)\1/g);
  const specifiers = [...loads].map((found) => found[2]);
  assert.ok(specifiers.length > 0);
  assert.deepEqual(specifiers.filter((specifier) => !specifier.startsWith("node:")), []);
  // Each other way to load a module, and an import whose specifier the pattern above cannot read.
  assert.equal(source.match(/\bimport\b(?!\.meta\.url\b)/g).length, specifiers.length);
  assert.doesNotMatch(source, /\brequire\b|\bcreateRequire\b|\bgetBuiltinModule\b/);
});

test("the file holds no absolute path but that of the shell", () => {
  assert.equal(source.split('"/bin/sh"').length, 2);
  const others = source.replace('"/bin/sh"', "");
  assert.doesNotMatch(others, /["'`](?:file:|\/\w|[A-Za-z]:[\\/])|\/(?:home|root|tmp|Users)\//);
});
