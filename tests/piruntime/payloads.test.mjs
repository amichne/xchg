// What the command of a hook gets for an event of Pi. The cases are data of the contract.
import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

import { CONTRACT, contract, entry, event } from "./support.mjs";
import { plugin, script, sessionNamed, texts } from "./support.mjs";

delete process.env.PI_SUBAGENT_CHILD;

// Each of these has a reader in this directory. A file that no test runs would prove nothing.
test("the contract has no file that the tests do not read", () => {
  assert.deepEqual(readdirSync(CONTRACT).sort(), [
    "decisions",
    "from-source.json",
    "payloads.json",
    "recorded.json",
  ]);
});

function sentBy(stated) {
  const sent = event(stated.name);
  switch (stated.type) {
    case "RECORDED":
      return sent;
    case "CHANGED":
      return { ...sent, input: structuredClone(stated.input) };
    default:
      throw new Error(`no case for ${stated.type}`);
  }
}

function setFor(t, variables) {
  for (const [name, value] of variables.map((each) => each.split("="))) {
    process.env[name] = value;
    t.after(() => delete process.env[name]);
  }
}

// Each payload as one line, in one step.
const LOG = `printf '%s\\n' "$(cat)" >> "$XCHG_PLUGIN_ROOT/log"`;
const logged = (root) => {
  const path = join(root, "log");
  if (!existsSync(path)) return [];
  return readFileSync(path, "utf8").trim().split("\n").map((line) => JSON.parse(line));
};

// The directories that a case cannot know: of the session, above it, and of the user.
function placed(value, places) {
  if (typeof value === "string") {
    return value.replace(/^\{(cwd|parent|home)\}/, (_, name) => places[name]);
  }
  if (typeof value !== "object" || value === null) return value;
  const entries = Object.entries(value).map(([key, each]) => [key, placed(each, places)]);
  return Object.fromEntries(entries);
}

const { cases } = contract("payloads.json");
for (const { name, hook, event: stated, session, history, expected } of cases) {
  test(name, async (t) => {
    setFor(t, sessionNamed(session).env);
    const { event: kind, ...fields } = hook;
    const { root, work, replay } = await plugin(t, kind, [script(LOG, fields)], {
      session,
      entries: history.active.map(entry),
      abandoned: history.abandoned.map(entry),
    });
    const sent = sentBy(stated);
    const answer = await replay(sent);
    switch (expected.type) {
      case "RUNS": {
        assert.equal(answer, undefined);
        const places = { cwd: work, parent: root, home: homedir() };
        const payloads = expected.payloads.map((each) => placed(each, places));
        assert.deepEqual(logged(root), payloads);
        break;
      }
      case "BLOCKED":
        assert.equal(answer.block, true);
        texts.assertEqual(answer.reason, expected.reason);
        assert.deepEqual(logged(root), []);
        break;
      default:
        throw new Error(`no case for ${expected.type}`);
    }
    // The call itself stays as the model wrote it.
    assert.deepEqual(sent, sentBy(stated));
  });
}
