// What Pi gets for each event and each result of a command. Each test runs a real shell script.
import assert from "node:assert/strict";
import { test } from "node:test";

import { event, plugin, script } from "./support.mjs";

const HOOK = 'Hook "hook-0" of plugin "craft"';
const FAILED = `${HOOK} failed: `;
const ERROR = `${FAILED}it ended with the exit code 1: broken`;
const NOT_JSON = new RegExp(
  `^${FAILED}its output starts as JSON and is not one JSON object \\(.+\\)$`,
);

// What a host sees: the outcome, its text for the model or the reason, and what the user reads.
// `end` is the end of the turn.
const run = (context = "", shown = [], end = false) => ({ does: "RUN", text: context, shown, end });
const block = (reason, shown = [], end = false) => ({ does: "BLOCK", text: reason, shown, end });
const accept = (context = "", shown = []) => ({ does: "ACCEPT", text: context, shown });
const refuse = (...shown) => ({ does: "REFUSE", text: "", shown });
const start = (context = "", shown = []) => ({ does: "START", text: context, shown });
const proceed = (reason, shown = []) => ({ does: "CONTINUE", text: reason, shown });
const settle = (...shown) => ({ does: "SETTLE", text: "", shown });

const KINDS = ["PRE_TOOL", "PROMPT_SUBMIT", "SESSION_START", "STOP"];
const NATIVE = {
  PRE_TOOL: "PreToolUse",
  PROMPT_SUBMIT: "UserPromptSubmit",
  SESSION_START: "SessionStart",
  STOP: "Stop",
};

const OBSERVE = {
  async PRE_TOOL({ did, replay }) {
    const answer = await replay(event("tool_call write"));
    if (answer !== undefined) {
      assert.equal(answer.block, true);
      return { does: "BLOCK", text: answer.reason, shown: did.shown, end: did.aborts === 1 };
    }
    // The turn ends after the call, and not before it.
    assert.equal(did.aborts, 0);
    const before = event("tool_result write");
    const after = await replay(event("tool_result write"));
    const added = after === undefined ? [] : after.content.slice(before.content.length);
    return {
      does: "RUN",
      text: added.map(({ text }) => text).join(""),
      shown: did.shown,
      end: did.aborts === 1,
    };
  },
  async PROMPT_SUBMIT({ did, replay }) {
    const answer = await replay(event("input"));
    const begun = await replay(event("before_agent_start"));
    if (answer !== undefined) {
      assert.deepEqual([answer, begun], [{ action: "handled" }, undefined]);
      return { does: "REFUSE", text: "", shown: did.shown };
    }
    return { does: "ACCEPT", text: begun?.message.content ?? "", shown: did.shown };
  },
  async SESSION_START({ did, replay }) {
    assert.equal(await replay(event("session_start startup")), undefined);
    const text = did.sent.map(({ message }) => message.content).join("|");
    return { does: "START", text, shown: did.shown };
  },
  async STOP({ did, replay }) {
    const answer = await replay(event("agent_before_settle"));
    if (answer === undefined) return { does: "SETTLE", text: "", shown: did.shown };
    assert.equal(answer.continue, true);
    return { does: "CONTINUE", text: answer.entries.at(-1).content, shown: did.shown };
  },
};

const quoted = (text) => `'${text.replaceAll("'", `'\\''`)}'`;
const says = (text, exit = 0) => `printf %s ${quoted(text)}\nexit ${exit}`;
// A script that answers with this JSON, and with these fields of the event.
const answers =
  (top, own, exit = 0) =>
  (kind) => {
    const specific = { hookSpecificOutput: { hookEventName: NATIVE[kind], ...own } };
    return `echo broken >&2\n${says(JSON.stringify({ ...top, ...specific }), exit)}`;
  };
const decides = (own, exit) => answers({}, own, exit);

// Each row: the result of the command, its script, the lines of hooks.md that state the rule, and
// the outcome of each event. hooks.md is https://code.claude.com/docs/en/hooks.md of 2027-01-01.
// "owner" marks a rule of xchg that differs from that page, and "Pi" one that the page does not
// state.
const ROWS = [
  ["exit 0 and no output", "exit 0", "884", [run(), accept(), start(), settle()]],
  // The page does not say where this text goes before a tool and at a stop.
  [
    "exit 0 and a text",
    says("note\n"),
    "884 908",
    [run(), accept("note"), start("note"), settle()],
  ],
  ["exit 0 and stderr", "echo broken >&2", "910", [run(), accept(), start(), settle()]],
  ["a JSON array", says("[1]"), "902", [run(), accept("[1]"), start("[1]"), settle()]],
  [
    "exit 2",
    "echo broken >&2; exit 2",
    "884 1128 1130 1147 1133",
    [block("broken"), refuse("broken"), start("", ["broken"]), proceed("broken")],
  ],
  [
    "exit 2 and a text",
    `echo broken >&2; ${says("note", 2)}`,
    "884 917",
    [block("broken"), refuse("broken"), start("", ["broken"]), proceed("broken")],
  ],
  [
    "exit 2 and no stderr",
    "exit 2",
    "Pi",
    [
      block(`${HOOK} gave no reason.`),
      refuse(`${HOOK} gave no reason.`),
      start("", [`${HOOK} gave no reason.`]),
      proceed(`${HOOK} gave no reason.`),
    ],
  ],
  [
    "exit 2 of an interpreter without its script",
    "echo \"python3: can't open file 'a.py'\" >&2; exit 2",
    "890",
    [
      block("python3: can't open file 'a.py'"),
      accept("", [`${FAILED}it ended with the exit code 2: python3: can't open file 'a.py'`]),
      start("", ["python3: can't open file 'a.py'"]),
      settle(`${FAILED}it ended with the exit code 2: python3: can't open file 'a.py'`),
    ],
  ],
  [
    "another exit code",
    "echo broken >&2; exit 1",
    "884 owner",
    [block(ERROR), accept("", [ERROR]), start("", [ERROR]), settle(ERROR)],
  ],
  [
    "another exit code and a text",
    `echo broken >&2; ${says("note", 1)}`,
    "884 1680 owner",
    [block(ERROR), accept("", [ERROR]), start("", [ERROR]), settle(ERROR)],
  ],
  [
    "a signal",
    // The shell of the command itself, and not the one of a script.
    { command: "kill -TERM $$" },
    "874 owner",
    [
      block(`${FAILED}the signal SIGTERM ended it`),
      accept("", [`${FAILED}the signal SIGTERM ended it`]),
      start("", [`${FAILED}the signal SIGTERM ended it`]),
      settle(`${FAILED}the signal SIGTERM ended it`),
    ],
  ],
  [
    "invalid JSON",
    says('{"a": }'),
    "883 904 owner",
    [block(NOT_JSON), accept("", [NOT_JSON]), start("", [NOT_JSON]), settle(NOT_JSON)],
  ],
  [
    "invalid JSON with exit 2",
    `echo broken >&2; ${says('{"a": }', 2)}`,
    "883 923",
    [block("broken"), refuse("broken"), start("", ["broken"]), proceed("broken")],
  ],
  [
    "JSON that does not end",
    says('{"decision":'),
    "902 owner",
    [block(NOT_JSON), accept('{"decision":'), start('{"decision":'), settle()],
  ],
  [
    "lines of JSON that are a log",
    says('{"level":1}\n{"level":2}'),
    "903 owner",
    [
      block(NOT_JSON),
      accept('{"level":1}\n{"level":2}'),
      start('{"level":1}\n{"level":2}'),
      settle(),
    ],
  ],
  [
    "an answer after a line of JSON",
    says('{"level":1}\n{"decision":"block"}'),
    "903 owner",
    [block(NOT_JSON), accept("", [NOT_JSON]), start("", [NOT_JSON]), settle(NOT_JSON)],
  ],
  ...[
    ["a field of a wrong type", answers({ continue: "no" }, {}), "continue"],
    [
      "the fields of another event",
      () => says('{"hookSpecificOutput":{"hookEventName":"Setup"}}'),
      "hookSpecificOutput.hookEventName",
    ],
  ].map(([name, text, field]) => {
    const wrong = `${FAILED}its output has no legal value in ${field}`;
    const outcomes = [block(wrong), accept("", [wrong]), start("", [wrong]), settle(wrong)];
    return [name, text, "883 1199 owner", outcomes];
  }),
  ["an empty object", says("{}"), "882", [run(), accept(), start(), settle()]],
  ["an unknown field", says('{"a":1}'), "Pi", [run(), accept(), start(), settle()]],
  [
    "additionalContext",
    decides({ additionalContext: "fact" }),
    "1294 1693 1460 3201",
    [run("fact"), accept("fact"), start("fact"), proceed("fact")],
  ],
  [
    "additionalContext with another exit code",
    decides({ additionalContext: "fact" }, 1),
    "882",
    [run("fact"), accept("fact"), start("fact"), proceed("fact")],
  ],
  [
    "additionalContext with exit 2",
    decides({ additionalContext: "fact" }, 2),
    "922",
    [
      block("broken\n\nfact"),
      refuse("broken"),
      start("fact", ["broken"]),
      proceed("broken\n\nfact"),
    ],
  ],
  [
    "systemMessage",
    answers({ systemMessage: "look" }, {}),
    "1206",
    [run("", ["look"]), accept("", ["look"]), start("", ["look"]), settle("look")],
  ],
  [
    "decision block",
    answers({ decision: "block", reason: "why" }, {}),
    "2253 1691 1334 3199",
    [block("why"), refuse("why"), start(), proceed("why")],
  ],
  [
    "decision block with another exit code",
    answers({ decision: "block", reason: "why" }, {}, 1),
    "882",
    [block("why"), refuse("why"), start(), proceed("why")],
  ],
  [
    "decision block with exit 2",
    answers({ decision: "block", reason: "why" }, {}, 2),
    "917",
    [block("why"), refuse("why"), start("", ["broken"]), proceed("why")],
  ],
  [
    "continue false",
    answers({ continue: false, stopReason: "enough" }, {}),
    "1203 1204 1334 921",
    [run("", ["enough"], true), refuse("enough"), start("", ["enough"]), settle("enough")],
  ],
  [
    "continue false with exit 2",
    answers({ continue: false, stopReason: "enough" }, {}, 2),
    "921",
    [
      block("broken", ["broken", "enough"], true),
      refuse("broken", "enough"),
      start("", ["broken", "enough"]),
      settle("enough"),
    ],
  ],
  [
    "continue false without a reason",
    answers({ continue: false }, {}),
    "1204",
    [
      run("", [`${HOOK} ended the turn.`], true),
      refuse(`${HOOK} ended the turn.`),
      start("", [`${HOOK} ended the turn.`]),
      settle(`${HOOK} ended the turn.`),
    ],
  ],
];

const UNSUPPORTED = `HOOK_OUTPUT_UNSUPPORTED: ${HOOK} answered with `;
const DEFER = `${UNSUPPORTED}the decision defer, and Pi cannot resume a call.`;
const UPDATED = `${UNSUPPORTED}updatedInput.`;
const decision = (permissionDecision, more = {}) => ({
  permissionDecision,
  permissionDecisionReason: "why",
  ...more,
});
// The rows that only a call of a tool has.
const TOOL_ROWS = [
  ["deny", decides(decision("deny")), "2219 2220", block("why")],
  ["deny with another exit code", decides(decision("deny"), 1), "882", block("why")],
  [
    "deny without a reason",
    decides({ permissionDecision: "deny" }),
    "Pi",
    block(`${HOOK} gave no reason.`),
  ],
  ["deny with exit 2", decides(decision("deny"), 2), "917", block("why")],
  [
    "deny and continue false",
    answers({ continue: false, stopReason: "enough" }, decision("deny")),
    "1203",
    block("why", ["why", "enough"], true),
  ],
  ["allow", decides(decision("allow")), "2219", run()],
  ["allow with another exit code", decides(decision("allow"), 1), "882", run()],
  ["allow with exit 2", decides(decision("allow"), 2), "882 922", block("broken")],
  ["decision approve", answers({ decision: "approve", reason: "why" }, {}), "2252", run()],
  ["ask, and the user agrees", decides(decision("ask")), "2219", run()],
  ["ask with exit 2", decides(decision("ask"), 2), "882 922", block("broken")],
  ["defer", decides(decision("defer")), "2219 Pi", block(DEFER)],
  [
    "defer with updatedInput",
    decides(decision("defer", { updatedInput: {} })),
    "2221",
    block(DEFER),
  ],
  ["updatedInput", decides({ updatedInput: { a: 1 } }), "2221 owner", block(UPDATED)],
  [
    "updatedInput with allow",
    decides(decision("allow", { updatedInput: {} })),
    "2221",
    block(UPDATED),
  ],
  [
    "updatedInput with deny",
    decides(decision("deny", { updatedInput: {} })),
    "2224",
    block(`why\n\n${UPDATED}`),
  ],
  ["updatedInput with exit 2", decides({ updatedInput: {} }, 2), "922", block("broken")],
  [
    "a decision that does not exist",
    decides(decision("maybe")),
    "883 owner",
    block(`${FAILED}its output has no legal value in hookSpecificOutput.permissionDecision`),
  ],
];

const matches = (actual, expected) => {
  const same = (found, wanted) =>
    wanted instanceof RegExp ? wanted.test(found) : Object.is(found, wanted);
  const { text, shown, ...others } = expected;
  const { text: foundText, shown: foundShown, ...foundOthers } = actual;
  const fits =
    same(foundText, text) &&
    foundShown.length === shown.length &&
    shown.every((each, i) => same(foundShown[i], each));
  assert.deepEqual(foundOthers, others);
  if (!fits) assert.deepEqual(actual, expected);
};

const check = (kind, name, text, lines, expected) =>
  test(`${kind}: ${name} (${lines})`, async (t) => {
    const source = typeof text === "function" ? text(kind) : text;
    const hook = typeof source === "string" ? script(source) : script("", source);
    const host = await plugin(t, kind, [hook]);
    matches(await OBSERVE[kind](host), expected);
  });

for (const [name, text, lines, outcomes] of ROWS) {
  for (const [i, kind] of KINDS.entries()) check(kind, name, text, lines, outcomes[i]);
}
for (const [name, text, lines, expected] of TOOL_ROWS) {
  check("PRE_TOOL", name, text, lines, expected);
}

test("the user hears the question of a hook, and an answer of no blocks", async (t) => {
  const text = answers({ continue: false }, decision("ask"))("PRE_TOOL");
  const { did, replay } = await plugin(t, "PRE_TOOL", [script(text)], { answer: false });
  assert.deepEqual(await replay(event("tool_call write")), {
    block: true,
    reason: "The user declined this call. why",
  });
  assert.deepEqual(did.asked, [["[plugin:craft] Run this tool call?", "why"]]);
  // A call that the user refuses does not end the turn (1215).
  assert.deepEqual([did.aborts, did.shown], [0, []]);
});

test("a question blocks where no user can answer (2220)", async (t) => {
  const text = decides(decision("ask"))("PRE_TOOL");
  const { did, replay } = await plugin(t, "PRE_TOOL", [script(text)], { hasUI: false });
  assert.deepEqual(await replay(event("tool_call write")), {
    block: true,
    reason: "No user can answer here, so this call does not run. why",
  });
  assert.deepEqual(did.asked, []);
});

// Only the JSON alone is an answer (1187). A text before it makes all of it plain text (902).
const DENY = JSON.stringify({
  hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "deny" },
});
for (const [name, text, expected] of [
  ["a refusal after a line of text does nothing", `log\n${DENY}\n`, run()],
  ["a refusal before a line of text fails, and so blocks", `${DENY}\nlog\n`, block(NOT_JSON)],
]) {
  test(`PRE_TOOL: ${name}`, async (t) => {
    matches(await OBSERVE.PRE_TOOL(await plugin(t, "PRE_TOOL", [script(says(text))])), expected);
  });
}

// Two hooks of one event. `slow` ends after the other one.
const slow = (text) => `sleep 0.2\n${text}`;
const own = (fields) => decides(fields)("PRE_TOOL");
const reason = (permissionDecision, why) =>
  own({ permissionDecision, permissionDecisionReason: why });

for (const [name, scripts, expected] of [
  ["deny wins over allow", [reason("deny", "no"), reason("allow", "yes")], block("no")],
  ["deny wins in the other order", [reason("allow", "yes"), reason("deny", "no")], block("no")],
  ["deny wins over ask", [reason("ask", "sure?"), reason("deny", "no")], block("no")],
  ["defer wins over ask", [reason("defer", ""), reason("ask", "sure?")], block(DEFER)],
  ["a failure wins over allow", ["echo broken >&2; exit 1", reason("allow", "yes")], block(ERROR)],
  [
    "each refusal is in the reason",
    [slow(reason("deny", "one")), reason("deny", "two")],
    block("one\n\ntwo"),
  ],
  [
    "each context arrives (1298)",
    [slow(own({ additionalContext: "one" })), own({ additionalContext: "two" })],
    run("one\n\ntwo"),
  ],
]) {
  test(`two hooks: ${name}`, async (t) => {
    const host = await plugin(t, "PRE_TOOL", scripts.map((text) => script(text)));
    matches(await OBSERVE.PRE_TOOL(host), expected);
  });
}

test("one hook that lets the model stop wins over one that does not", async (t) => {
  const host = await plugin(t, "STOP", [
    script("echo more >&2; exit 2"),
    script(answers({ continue: false, stopReason: "enough" }, {})("STOP")),
  ]);
  assert.deepEqual(await OBSERVE.STOP(host), settle("enough"));
});

for (const [name, kind, text, read] of [
  ["a plain text", "SESSION_START", `printf '%10001s' | tr ' ' "é"`, ({ text: found }) => found],
  [
    "a context",
    "PRE_TOOL",
    `printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":"'
     printf '%10001s' | tr ' ' "é"; printf '"}}'`,
    ({ text: found }) => found,
  ],
  [
    "a message",
    "STOP",
    `printf '{"systemMessage":"'; printf '%10001s' | tr ' ' "é"; printf '"}'`,
    ({ shown }) => shown[0],
  ],
  ["a reason", "STOP", `printf '%10001s' | tr ' ' "é" >&2; exit 2`, ({ text: found }) => found],
]) {
  test(`${name} over 10000 characters is cut, and says so (1189)`, async (t) => {
    const source = text.replaceAll(`| tr ' ' "é"`, "| sed 's/ /é/g'");
    const host = await plugin(t, kind, [script(source)]);
    const note = `\n[xchg cut this text. ${HOOK} gave 10001 characters, and the limit is 10000.]`;
    assert.equal(read(await OBSERVE[kind](host)), "é".repeat(10_000) + note);
  });
}
