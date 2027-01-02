// What the instructions of a plugin add to the system prompt. The cases are data of the contract.
import assert from "node:assert/strict";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

import { event, host, installed, sessionNamed } from "./support.mjs";

delete process.env.PI_SUBAGENT_CHILD;

const CASES = new URL("../../conformance/pi-extension/instructions.json", import.meta.url);

// A package with these instructions, loaded by a host. No sort gives the order of the data file.
async function guided(t, name, files, { hooks = [], ...options } = {}) {
  const numbers = files.map((_, i) => files.length - i);
  const instructions = numbers.map((n) => ({ name: `text-${n}`, path: `texts/${n}.md` }));
  const document = {
    ...{ type: "PI_EXTENSION", schemaVersion: 1, runtime: 1, plugin: name },
    ...{ instructions, hooks, mcp: [] },
  };
  const { root, module } = await installed(t, { "plugin.json": JSON.stringify(document) });
  mkdirSync(join(root, "texts"));
  files.forEach((text, i) => writeFileSync(join(root, "texts", `${numbers[i]}.md`), text));
  return { root, module, load: () => host(module, { cwd: root, ...options }) };
}

// The options of a prompt, as Pi passes them, and the prompt that it renders from them.
function starting(prompt) {
  const own = { own: "text of Pi" };
  const sent = (systemPrompt, { sections = own, ...options }) => ({
    ...event("before_agent_start"),
    systemPrompt,
    systemPromptOptions: { sections, ...options },
  });
  switch (prompt.type) {
    case "OF_PI":
      return sent("the prompt of Pi", {});
    case "REPLACED":
      return sent(prompt.text, { forceSystemPrompt: prompt.text });
    case "SHARED":
      return sent("the prompt of Pi", { sections: { ...own, [prompt.section]: prompt.text } });
    default:
      throw new Error(`no case for ${prompt.type}`);
  }
}

function expectedOf(stated) {
  const own = { own: "text of Pi" };
  switch (stated.type) {
    case "SECTION":
      return [undefined, { ...own, [stated.section]: stated.text }];
    case "PROMPT":
      return [{ systemPrompt: stated.text }, own];
    case "NOTHING":
      return [undefined, own];
    default:
      throw new Error(`no case for ${stated.type}`);
  }
}

for (const each of JSON.parse(readFileSync(CASES, "utf8")).cases) {
  const { name, plugin, files, session, prompt, expected } = each;
  test(name, async (t) => {
    for (const [key, value] of sessionNamed(session).env.map((each) => each.split("="))) {
      process.env[key] = value;
      t.after(() => delete process.env[key]);
    }
    const { load } = await guided(t, plugin, files, { session });
    const { replay } = load();
    // Pi gives new options to each run, so a second run is as the first.
    for (const sent of [starting(prompt), starting(prompt)]) {
      const answer = await replay(sent);
      assert.deepEqual([answer, sent.systemPromptOptions.sections], expectedOf(expected));
    }
  });
}

test("a run that a message starts has the instructions too", async (t) => {
  const { load } = await guided(t, "craft", ["A"]);
  const sent = { ...starting({ type: "OF_PI" }), ...event("before_agent_start of a message") };
  assert.equal(await load().replay(sent), undefined);
  assert.equal(sent.systemPromptOptions.sections["xchg-craft"], "A");
});

test("a plugin with an instruction and a hook gets both", async (t) => {
  const binding = { event: "PROMPT_SUBMIT", payload: "SNAKE_CASE", command: "echo from the hook" };
  const bindings = { type: "HOOK_BINDINGS", schemaVersion: 3, bindings: [binding] };
  const hooks = [{ name: "hook", bindings }];
  const { load } = await guided(t, "craft", ["A"], { hooks });
  const { replay } = load();
  await replay(event("input"));
  const answer = await replay(starting({ type: "REPLACED", text: "You are a pirate." }));
  assert.deepEqual(Object.keys(answer).sort(), ["message", "systemPrompt"]);
  assert.match(answer.message.content, /from the hook/);
  assert.match(answer.systemPrompt, /<xchg-craft>\nA\n/);
});

for (const [what, spoil, error] of [
  ["is absent", () => {}, { code: "ENOENT" }],
  ["is no UTF-8", (path) => writeFileSync(path, Buffer.from([0xff])), { name: "TypeError" }],
]) {
  test(`the factory throws when the file of an instruction ${what}`, async (t) => {
    const { root, load } = await guided(t, "craft", []);
    const path = join(root, "xchg", "plugin.json");
    const document = JSON.parse(readFileSync(path, "utf8"));
    document.instructions = [{ name: "a", path: "texts/a.md" }];
    writeFileSync(path, JSON.stringify(document));
    spoil(join(root, "texts", "a.md"));
    assert.throws(load, error);
  });
}
