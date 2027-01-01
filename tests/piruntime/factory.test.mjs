// The factory of extension.mjs in a package, and the form of the file itself.
import assert from "node:assert/strict";
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { pathToFileURL } from "node:url";

const EXTENSION = new URL("../../src/xchg/piruntime/extension.mjs", import.meta.url);
const DOCUMENTS = new URL("../../conformance/pi-extension/", import.meta.url);

// The module at its place in a package, with these files next to it.
async function installed(t, files) {
  const root = mkdtempSync(join(tmpdir(), "pi-runtime-"));
  t.after(() => rmSync(root, { recursive: true }));
  mkdirSync(join(root, "xchg"));
  const copy = join(root, "xchg", "extension.mjs");
  copyFileSync(EXTENSION, copy);
  for (const [name, data] of Object.entries(files)) writeFileSync(join(root, "xchg", name), data);
  return { root, module: await import(pathToFileURL(copy).href) };
}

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

test("a valid data file registers nothing yet", async (t) => {
  const data = document("valid/every-field.json");
  const { root, module } = await installed(t, { "plugin.json": data });
  const { uses, pi } = host();
  assert.equal(module.default(pi), undefined);
  assert.deepEqual(uses, []);
  assert.equal(module.read(data).value.root.href, pathToFileURL(`${root}/`).href);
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

test("the file holds no absolute path", () => {
  assert.doesNotMatch(source, /["'`](?:file:|\/\w|[A-Za-z]:[\\/])|\/(?:home|root|tmp|Users)\//);
});
