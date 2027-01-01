// What Pi gets for each event and each result of a command. The cases are data of the contract.
// Each test runs a real shell script.
import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { setTimeout as pause } from "node:timers/promises";

import { CONTRACT, contract, entry, event, plugin, script, texts } from "./support.mjs";

const quoted = (text) => `'${text.replaceAll("'", `'\\''`)}'`;

// The script that gives a result. With `waits` a command runs until something ends it.
function commandOf(result) {
  const waits = "touch started; exec sleep 30";
  switch (result.type) {
    case "RAN": {
      const { stdout, stderr, exit } = result;
      const print = (text) => `printf %s ${quoted(texts.written(text))}`;
      return script(`${print(stderr)} >&2\n${print(stdout)}\nexit ${exit}`);
    }
    case "SIGNALLED":
      // The shell of the command itself, and not the one of a script.
      return script("", { command: `kill -s ${result.signal.replace(/^SIG/, "")} $$` });
    case "TIMED_OUT":
      return script(waits, { timeout: result.seconds });
    case "SESSION_ENDED":
    case "ABORTED":
      return script(waits);
    case "SYSTEM_ERROR":
      return script("exit 0");
    default:
      throw new Error(`no case for ${result.type}`);
  }
}

// What the host does so that the command of this event has the result.
async function make({ type }, { ctx, work, replay }, handled) {
  const started = async () => {
    for (let i = 0; i < 200 && !existsSync(join(work, "started")); i++) await pause(10);
  };
  switch (type) {
    case "RAN":
    case "SIGNALLED":
    case "TIMED_OUT":
      return handled();
    case "SYSTEM_ERROR":
      ctx.cwd = join(work, "gone");
      return handled();
    case "SESSION_ENDED": {
      const answer = handled();
      await started();
      await replay(event("session_shutdown"));
      return answer;
    }
    case "ABORTED": {
      const controller = new AbortController();
      ctx.signal = controller.signal;
      const answer = handled();
      await started();
      controller.abort();
      return answer;
    }
    default:
      throw new Error(`no case for ${type}`);
  }
}

// What a user of Pi sees and the model gets, in the form of the contract.
const OBSERVE = {
  async PRE_TOOL({ did, replay }, handle) {
    const answer = await handle(event("tool_call write"));
    const asked = () =>
      did.asked.map(([title, question]) => {
        assert.equal(title, "[plugin:craft] Run this tool call?");
        return question;
      });
    const all = () => ({ notified: did.shown, endsTurn: did.aborts === 1, asked: asked() });
    if (answer !== undefined) {
      assert.equal(answer.block, true);
      return { type: "BLOCK", reason: answer.reason, ...all() };
    }
    // The turn ends after the call, and not before it.
    assert.equal(did.aborts, 0);
    const before = event("tool_result write");
    const after = await replay(event("tool_result write"));
    const added = after === undefined ? [] : after.content.slice(before.content.length);
    return { type: "RUN", context: added.map(({ text }) => text).join(""), ...all() };
  },
  async PROMPT_SUBMIT({ did, replay }, handle) {
    const answer = await handle(event("input"));
    const begun = await replay(event("before_agent_start"));
    if (answer !== undefined) {
      assert.deepEqual([answer, begun], [{ action: "handled" }, undefined]);
      return { type: "REFUSE", notified: did.shown };
    }
    return { type: "ACCEPT", context: begun?.message.content ?? "", notified: did.shown };
  },
  async SESSION_START({ did }, handle) {
    assert.equal(await handle(event("session_start startup")), undefined);
    const context = did.sent.map(({ message }) => message.content).join("|");
    return { type: "START", context, notified: did.shown };
  },
  async STOP({ did }, handle) {
    const answer = await handle(event("agent_before_settle"));
    if (answer === undefined) return { type: "SETTLE", notified: did.shown };
    assert.equal(answer.continue, true);
    return { type: "CONTINUE", reason: answer.entries.at(-1).content, notified: did.shown };
  },
};

function compare(actual, expected) {
  for (const field of ["reason", "context"]) {
    if (Object.hasOwn(actual, field) && Object.hasOwn(expected, field)) {
      texts.assertEqual(actual[field], expected[field]);
    }
  }
  assert.equal(actual.notified.length, expected.notified.length, actual.notified.join("\n"));
  for (const [i, each] of expected.notified.entries()) texts.assertEqual(actual.notified[i], each);
  // The fields that are no texts, and the names of all of them.
  const rest = ({ reason, context, notified, ...others }) => ({
    ...others,
    has: [reason, context, notified].map((each) => each !== undefined),
  });
  assert.deepEqual(rest(actual), rest(expected));
}

function answerOf(user) {
  switch (user) {
    case "AGREES":
      return { hasUI: true, answer: true };
    case "DECLINES":
      return { hasUI: true, answer: false };
    case "ABSENT":
      return { hasUI: false };
    default:
      throw new Error(`no case for ${user}`);
  }
}

// Each file below this directory runs here, so a new one needs no change of this test.
const FILES = readdirSync(new URL("decisions/", CONTRACT)).map((name) =>
  contract(`decisions/${name}`),
);
const NO_HISTORY = { active: [], abandoned: [] };

for (const { event: kind, cases } of FILES) {
  for (const { name, results, user = "AGREES", history = NO_HISTORY, expected } of cases) {
    test(`${kind}: ${name}`, async (t) => {
      // The first of several hooks ends last, so the order of the ends decides nothing.
      const scripts = results.map(commandOf).map(({ text, fields }, i) =>
        script(i < results.length - 1 ? `sleep 0.2\n${text}` : text, fields),
      );
      const host = await plugin(t, kind, scripts, {
        ...answerOf(user),
        entries: history.active.map(entry),
        abandoned: history.abandoned.map(entry),
      });
      const handle = (sent) => make(results[0], host, () => host.replay(sent));
      compare(await OBSERVE[kind](host, handle), expected);
    });
  }
}

// --- The tables of docs/evaluation.md ------------------------------------------------------------

const PAGE = readFileSync(new URL("../../docs/evaluation.md", import.meta.url), "utf8");

// The cells of the first table below a heading, without its form.
function table(heading) {
  const [, section] = PAGE.split(`\n### ${heading}\n`);
  const lines = section.split("\n### ")[0].split("\n").filter((line) => line.startsWith("|"));
  const [head, , ...rows] = lines.map((line) =>
    line.replaceAll("`", "").split("|").slice(1, -1).map((cell) => cell.trim()),
  );
  return { head, rows };
}

test("each row of the two tables has a case for each event, and each case has a row", () => {
  const stated = new Set();
  const failures = table("Failures");
  const { head, rows } = table("Results of a command");
  for (const [row, ...cells] of rows) {
    for (const [i, cell] of cells.entries()) {
      if (cell === "") continue;
      // The other table has a row for each failure.
      const names = row === "Failure" ? failures.rows.map(([name]) => name) : [row];
      for (const name of names) stated.add(`${head[i + 1]}: ${name}`);
    }
  }
  // Pi gives no signal at a stop.
  assert.ok(stated.delete("STOP: ABORTED"));
  const covered = new Set(
    FILES.flatMap(({ event: kind, cases }) => cases.map(({ row }) => `${kind}: ${row}`)),
  );
  assert.deepEqual([...covered].sort(), [...stated].sort());
});
