// What starts a hook, what its command gets, and how a process ends. Each test runs a real shell
// script. The line numbers are those of decisions.test.mjs.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { getEventListeners } from "node:events";
import { existsSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { pathToFileURL } from "node:url";
import { setTimeout as pause } from "node:timers/promises";

import { EXTENSION, event, host, plugin, recorded, script } from "./support.mjs";

delete process.env.PI_SUBAGENT_CHILD;

// Writes each payload that it gets as one line, in one step, because hooks run at the same time.
const LOG = script(`printf '%s\\n' "$(cat)" >> "$XCHG_PLUGIN_ROOT/log"`);
const logged = ({ root }) => {
  const path = join(root, "log");
  if (!existsSync(path)) return [];
  return readFileSync(path, "utf8")
    .trim()
    .split("\n")
    .map((line) => JSON.parse(line));
};
const { parent } = recorded.sessions;
const common = ({ work }, name) => ({
  session_id: parent.header.id,
  transcript_path: parent.file,
  cwd: work,
  hook_event_name: name,
});
const entry = (name) => ({ type: "message", message: recorded.history[name].message });
const configured = [{ type: "model_change" }, { type: "thinking_level_change" }];

test("a hook that exits with 2 blocks the write that it precedes", async (t) => {
  const { replay } = await plugin(t, "PRE_TOOL", [script("echo 'no writes here' >&2; exit 2")]);
  assert.deepEqual(await replay(event("tool_call write")), {
    block: true,
    reason: "no writes here",
  });
});

// --- Payloads ------------------------------------------------------------------------------------

// The fields of one call (2001, 2005, 2078-2094, 2036).
const toolCases = [
  ["write", ({ work }) => [["Write", { file_path: join(work, "b.txt"), content: "new\n" }]]],
  [
    "edit",
    ({ work }) => [
      ["Edit", { file_path: join(work, "a.txt"), old_string: "beta", new_string: "gamma" }],
    ],
  ],
  [
    "edit with two items",
    ({ work }) => [
      ["Edit", { file_path: join(work, "a.txt"), old_string: "beta", new_string: "gamma" }],
      ["Edit", { file_path: join(work, "a.txt"), old_string: "one", new_string: "two" }],
    ],
  ],
  // 10 seconds.
  ["bash", () => [["Bash", { command: "echo hi; exit 3", timeout: 10_000 }]], "SHELL"],
  ["read", () => []],
  ["write", () => [], "SHELL"],
  ["bash", () => [], "FILE_EDIT"],
];
for (const [name, calls, tool = "FILE_EDIT"] of toolCases) {
  test(`a hook for ${tool} gets the payloads of ${name}`, async (t) => {
    const host = await plugin(t, "PRE_TOOL", [script(LOG.text, { tool })]);
    const named = name === "edit with two items" ? name : `tool_call ${name}`;
    const sent = event(named);
    assert.equal(await host.replay(sent), undefined);
    assert.deepEqual(
      logged(host),
      calls(host).map(([tool_name, tool_input]) => ({
        ...common(host, "PreToolUse"),
        ...{ tool_name, tool_input, tool_use_id: sent.toolCallId },
      })),
    );
    // The call itself stays as the model wrote it.
    assert.deepEqual(sent, event(named));
  });
}

test("a bash call without a timeout states none", async (t) => {
  const host = await plugin(t, "PRE_TOOL", [script(LOG.text, { tool: "SHELL" })]);
  const sent = event("tool_call bash");
  delete sent.input.timeout;
  await host.replay(sent);
  assert.deepEqual(logged(host)[0].tool_input, { command: "echo hi; exit 3" });
});

test("a path is absolute by the rule of Pi", async (t) => {
  const host = await plugin(t, "PRE_TOOL", [LOG]);
  const paths = [
    ...["~/a b.txt", "~", "~//c/", "~a", "../up.txt", "./c/../d.txt"],
    ...["/e/../f", "file:///g%20h"],
  ];
  for (const path of paths) {
    const sent = event("tool_call write");
    sent.input.path = path;
    await host.replay(sent);
  }
  assert.deepEqual(
    logged(host).map(({ tool_input: { file_path: path } }) => path),
    [
      ...[join(homedir(), "a b.txt"), homedir(), join(homedir(), "c"), join(host.work, "~a")],
      ...[join(host.root, "up.txt"), join(host.work, "d.txt"), "/f", "/g h"],
    ],
  );
});

// Each spelling that `edit` of Pi 1.12.0 tries after the one that the model wrote, in the order of
// its path-utils.js: the name in the call, the entries on disk, and the one that Pi changes.
const SPELLINGS = [
  ["a narrow space before PM", "1 PM.png", ["1\u202fPM.png"]],
  ["an accent apart", "\u00e9.txt", ["e\u0301.txt"]],
  ["a curly apostrophe", "it's.txt", ["it\u2019s.txt"]],
  ["an accent apart and a curly apostrophe", "l'\u00e9.txt", ["l\u2019e\u0301.txt"]],
  ["a plain space", "a\u00a0b.txt", ["a b.txt"]],
  ["a plain space and a narrow one", "a\u00a0b PM.txt", ["a b\u202fPM.txt"]],
  ["a plain space and an accent apart", "a\u00a0\u00e9.txt", ["a e\u0301.txt"]],
  ["a plain space and a curly apostrophe", "a\u3000'.txt", ["a \u2019.txt"]],
  ["a plain space and both", "a\u2009'\u00e9.txt", ["a \u2019e\u0301.txt"]],
  ["the written name before another", "a\u00a0b.txt", ["a\u00a0b.txt", "a b.txt"]],
  ["a narrow space before a curly apostrophe", "' PM.png", ["'\u202fPM.png", "\u2019 PM.png"]],
  ["an accent before a plain space", "\u00e9\u00a0.txt", ["e\u0301\u00a0.txt", "\u00e9 .txt"]],
];
const files = (work, names) => names.forEach((name) => writeFileSync(join(work, name), "beta"));
const editOf = (path) => {
  const sent = event("tool_call edit");
  sent.input.path = path;
  return sent;
};
for (const [name, typed, names] of SPELLINGS) {
  test(`the hook and Pi see the file that edit finds: ${name}`, async (t) => {
    const host = await plugin(t, "PRE_TOOL", [LOG]);
    files(host.work, names);
    const found = join(host.work, names[0]);
    const whole = join(host.work, typed);
    for (const path of [typed, whole, pathToFileURL(whole).href]) {
      const sent = editOf(path);
      assert.equal(await host.replay(sent), undefined);
      assert.equal(logged(host).at(-1).tool_input.file_path, found);
      // Another entry that appears now changes nothing for Pi.
      assert.equal(sent.input.path, names[0] === typed ? path : found);
    }
  });
  test(`write takes no other spelling: ${name}`, async (t) => {
    const host = await plugin(t, "PRE_TOOL", [LOG]);
    files(host.work, names);
    const sent = event("tool_call write");
    sent.input.path = typed;
    await host.replay(sent);
    assert.equal(logged(host)[0].tool_input.file_path, join(host.work, typed));
    assert.equal(sent.input.path, typed);
  });
}

test("edit stops at a link without a target, and at a path that it cannot look up", async (t) => {
  const host = await plugin(t, "PRE_TOOL", [LOG]);
  files(host.work, ["a b.txt", "file"]);
  symlinkSync("nothing", join(host.work, "a\u00a0b.txt"));
  for (const path of ["a\u00a0b.txt", "file/c\u00a0d.txt"]) {
    await host.replay(editOf(path));
    assert.equal(logged(host).at(-1).tool_input.file_path, join(host.work, path));
  }
});

// Each call of a tool from which no payload follows.
for (const [name, tool, sent, cause] of [
  ["an edit without an item", "edit", { edits: [] }, "edit has no item"],
  ["an edit without a list", "edit", { edits: undefined }, "edit has no item"],
  [
    "an item without a new text",
    "edit",
    { edits: [{ oldText: "a", newText: "b" }, { oldText: "a" }] },
    "an item of edit has no old or new text",
  ],
  ["an edit without a path", "edit", { path: undefined }, "edit has no path"],
  ["a write without a path", "write", { path: undefined }, "write has no path"],
  ["a write with an empty path", "write", { path: "" }, "write has no path"],
  ["a write without content", "write", { content: 1 }, "write has no content"],
  ["a bash call without a command", "bash", { command: "" }, "bash has no command"],
  [
    "a bash call with another timeout",
    "bash",
    { timeout: "10" },
    "the timeout of bash is no number",
  ],
  [
    "an edit of a file without an entry",
    "edit",
    { path: "it's gone.txt" },
    new RegExp(
      ": FILE_PATH_UNCERTAIN, this file does not exist yet under any spelling that Pi tries. " +
        "Create it first, and edit it in a later call, once you have the result of the first$",
    ),
  ],
  ["a write to a URL of no file", "write", { path: "file:///a%2Fb" }, /: FILE_URL_UNREADABLE, /],
  ["an edit of a URL of no file", "edit", { path: "file:///a%2Fb" }, /: FILE_URL_UNREADABLE, /],
]) {
  test(`a guard blocks ${name}, and a hook for another tool does not`, async (t) => {
    const own = tool === "bash" ? "SHELL" : "FILE_EDIT";
    const other = tool === "bash" ? "FILE_EDIT" : "SHELL";
    const call = event(`tool_call ${tool}`);
    Object.assign(call.input, sent);
    const guard = await plugin(t, "PRE_TOOL", [script(LOG.text, { tool: own })]);
    const { block, reason } = await guard.replay(call);
    assert.equal(block, true);
    if (cause instanceof RegExp) assert.match(reason, cause);
    else assert.ok(reason.endsWith(` failed: TOOL_CALL_UNREADABLE, ${cause}`), reason);
    assert.deepEqual(logged(guard), []);
    const idle = await plugin(t, "PRE_TOOL", [script(LOG.text, { tool: other })]);
    assert.equal(await idle.replay(call), undefined);
  });
}

test("the items of an edit stop at the first that a hook blocks", async (t) => {
  const guard = script(`${LOG.text}; echo stop >&2; exit 2`);
  const host = await plugin(t, "PRE_TOOL", [guard]);
  assert.deepEqual(await host.replay(event("edit with two items")), {
    block: true,
    reason: "stop",
  });
  assert.equal(logged(host).length, 1);
});

for (const [name, entries, source] of [
  ["session_start startup", configured, "startup"],
  ["session_start startup", [...configured, entry("user")], "resume"],
  ["session_start resume", [...configured, entry("user")], "resume"],
  ["session_start new", configured, "clear"],
  ["session_start fork", [...configured, entry("user")], "fork"],
  ["session_compact", [...configured, entry("user")], "compact"],
]) {
  test(`${name} with ${entries.length} entries has the source ${source} (1419)`, async (t) => {
    const only = { sources: { type: "ONLY", names: [source.toUpperCase()] } };
    const host = await plugin(t, "SESSION_START", [LOG, script(LOG.text, only)], { entries });
    await host.replay(event(name));
    const payload = { ...common(host, "SessionStart"), source };
    assert.deepEqual(logged(host), [payload, payload]);
  });
}

test("a hook does not run for a source that it does not name, or for a reload", async (t) => {
  const only = { sources: { type: "ONLY", names: ["CLEAR", "COMPACT"] } };
  const named = await plugin(t, "SESSION_START", [script(LOG.text, only)]);
  await named.replay(event("session_start startup"));
  const every = await plugin(t, "SESSION_START", [LOG]);
  await every.replay(event("session_start reload"));
  assert.deepEqual([logged(named), logged(every)], [[], []]);
});

test("a prompt hook gets the prompt, and runs for no input of an extension", async (t) => {
  const host = await plugin(t, "PROMPT_SUBMIT", [LOG]);
  await host.replay(event("input of an extension"));
  assert.deepEqual(logged(host), []);
  await host.replay(event("input"));
  assert.deepEqual(logged(host), [{ ...common(host, "UserPromptSubmit"), prompt: "do the steps" }]);
});

test("a session without a file has an empty path", async (t) => {
  const host = await plugin(t, "PROMPT_SUBMIT", [LOG]);
  host.ctx.sessionManager.getSessionFile = () => undefined;
  await host.replay(event("input"));
  assert.equal(logged(host)[0].transcript_path, "");
});

// --- Stops ---------------------------------------------------------------------------------------

const AGAIN = script("echo more >&2; exit 2");
const stopped = { ...recorded.history["custom_message entry"].entry, customType: "xchg-hook-stop" };
const answer = entry("assistant");

for (const [name, entries, active] of [
  ["a prompt", [entry("user"), answer], false],
  ["a stop message", [entry("user"), answer, stopped, answer], true],
  ["a stop message and a tool", [entry("user"), stopped, entry("toolResult"), answer], true],
  ["a later prompt", [entry("user"), stopped, answer, entry("user"), answer], false],
  [
    "a message of another extension",
    [entry("user"), answer, recorded.history["custom_message entry"].entry, answer],
    false,
  ],
]) {
  test(`stop_hook_active after ${name} is ${active} (3131)`, async (t) => {
    const host = await plugin(t, "STOP", [LOG], { entries });
    await host.replay(event("agent_before_settle"));
    assert.deepEqual(logged(host), [
      {
        ...common(host, "Stop"),
        stop_hook_active: active,
        last_assistant_message: "first stop",
      },
    ]);
  });
}

test("a stop hook runs for no aborted or failed turn", async (t) => {
  const host = await plugin(t, "STOP", [LOG]);
  for (const name of ["settle aborted", "settle error"]) {
    assert.equal(await host.replay(event(name)), undefined);
  }
  assert.deepEqual(logged(host), []);
});

test("a continuation keeps the entries of other extensions", async (t) => {
  const { replay } = await plugin(t, "STOP", [AGAIN]);
  const sent = event("agent_before_settle");
  const other = { type: "custom_message", customType: "p", content: "a", display: false };
  sent.entries = [other];
  assert.deepEqual(await replay(sent), {
    entries: [
      other,
      { type: "custom_message", customType: "xchg-hook-stop", content: "more", display: true },
    ],
    continue: true,
  });
});

// Settles until the model stops, as Pi does, and gives the number of continuations.
async function settle({ entries, replay }, most) {
  for (let i = 0; i < most; i++) {
    const result = await replay(event("agent_before_settle"));
    if (result === undefined) return i;
    entries.push(...result.entries, answer);
  }
  return most;
}

test("the model stops after 8 continuations in a row (3133)", async (t) => {
  const host = await plugin(t, "STOP", [AGAIN], { entries: [entry("user"), answer] });
  assert.equal(await settle(host, 12), 8);
  assert.deepEqual(host.did.shown, [
    "Stop hooks made the model continue 8 times in a row, so xchg lets it stop now.",
  ]);
  // A call of a tool starts the count again.
  host.entries.push(entry("toolResult"), answer);
  assert.equal(await settle(host, 12), 8);
});

test("the stop messages of two plugins at one stop are one continuation", async (t) => {
  const pairs = (count) => Array(count).fill([stopped, stopped, answer]).flat();
  const entries = [entry("user"), answer, ...pairs(7)];
  const host = await plugin(t, "STOP", [AGAIN], { entries });
  assert.equal(await settle(host, 12), 1);
});

// --- Children ------------------------------------------------------------------------------------

for (const session of ["foreground child", "background child"]) {
  test(`in a ${session} only the hooks before a tool run`, async (t) => {
    const names = [
      ["SESSION_START", "session_start startup"],
      ["SESSION_START", "session_compact"],
      ["PROMPT_SUBMIT", "input"],
      ["STOP", "agent_before_settle"],
    ];
    for (const [kind, name] of names) {
      const host = await plugin(t, kind, [LOG], { session });
      assert.equal(await host.replay(event(name)), undefined);
      assert.deepEqual(logged(host), []);
    }
    const host = await plugin(t, "PRE_TOOL", [LOG], { session });
    await host.replay(event("tool_call write"));
    assert.equal(logged(host).length, 1);
  });
}

test("PI_SUBAGENT_CHILD=1 makes a child of any session", async (t) => {
  assert.deepEqual(recorded.sessions["background child"].env, ["PI_SUBAGENT_CHILD=1"]);
  process.env.PI_SUBAGENT_CHILD = "1";
  t.after(() => delete process.env.PI_SUBAGENT_CHILD);
  const host = await plugin(t, "PROMPT_SUBMIT", [LOG]);
  await host.replay(event("input"));
  assert.deepEqual(logged(host), []);
});

test("a fork is next to its parent, and is no child", async (t) => {
  const host = await plugin(t, "PROMPT_SUBMIT", [LOG]);
  const fork = parent.file.replace("18-26-03", "18-30-00");
  assert.notEqual(fork, parent.file);
  host.ctx.sessionManager.getSessionFile = () => fork;
  host.ctx.sessionManager.getHeader = () => ({ ...parent.header, parentSession: parent.file });
  await host.replay(event("input"));
  assert.equal(logged(host).length, 1);
});

// --- Processes -----------------------------------------------------------------------------------

test("a command gets the directories of the plugin and the session (552, 860)", async (t) => {
  // A plain object loses this name.
  Object.defineProperty(process.env, "__proto__", {
    ...{ value: "kept", configurable: true, enumerable: true, writable: true },
  });
  t.after(() => delete process.env.__proto__);
  const names = ["XCHG_PLUGIN_ROOT", "PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR"];
  const read = names.map((name) => `printf '%s\\n' "$${name}"`).join("\n");
  const { root, work, did, replay } = await plugin(t, "SESSION_START", [
    script(`${read}\npwd\nenv | grep '^__proto__='`),
  ]);
  await replay(event("session_start startup"));
  const lines = [root, root, root, work, work, "__proto__=kept"];
  assert.deepEqual(did.sent, [
    {
      message: { customType: "xchg-hook-context", content: lines.join("\n"), display: false },
      options: { triggerTurn: false },
    },
  ]);
});

const FAILED = 'Hook "hook-0" of plugin "craft" failed: ';
const runs = (pid) => {
  try {
    process.kill(pid, 0);
  } catch (error) {
    if (error.code === "ESRCH") return false;
    throw error;
  }
  // On Linux, a process that has ended stays until somebody waits for it.
  const status = `/proc/${pid}/status`;
  return !existsSync(status) || !/^State:\s+Z/m.test(readFileSync(status, "utf8"));
};

for (const [name, text] of [
  ["a command that waits", "sleep 30 & echo $! > pids; echo $$ >> pids; wait"],
  ["a process that outlives its command", "sleep 30 & echo $! > pids"],
]) {
  test(`the time ends ${name}, with each process of it`, async (t) => {
    const { work, replay } = await plugin(t, "PRE_TOOL", [script(text, { timeout: 1 })]);
    const before = Date.now();
    assert.deepEqual(await replay(event("tool_call write")), {
      block: true,
      reason: `${FAILED}it did not end within 1 s`,
    });
    const took = Date.now() - before;
    assert.ok(took >= 950 && took < 2000, `${took} ms`);
    const pids = readFileSync(join(work, "pids"), "utf8").trim().split("\n").map(Number);
    assert.ok(pids.length > 0 && pids.every((pid) => pid > 1));
    for (let i = 0; i < 50 && pids.some(runs); i++) await pause(10);
    assert.deepEqual(pids.filter(runs), []);
  });
}

// A command that writes its process ID and then waits for longer than any test.
const WAITS = "echo $$ > pid.new; mv pid.new pid; exec sleep 30";
const startedIn = async (work) => {
  const path = join(work, "pid");
  for (let i = 0; i < 200 && !existsSync(path); i++) await pause(10);
  return Number(readFileSync(path, "utf8"));
};
const gone = async (pid) => {
  for (let i = 0; i < 50 && runs(pid); i++) await pause(10);
  return !runs(pid);
};
const killLeft = (pid) => {
  if (runs(pid)) process.kill(pid, "SIGKILL");
};

// Runs a program in another Node, with `runHook` and these values.
function inNode(body, values, shell = 'exec "$0" "$@"') {
  const program = `
    import { existsSync, openSync } from "node:fs";
    import { runHook } from ${JSON.stringify(EXTENSION.href)};
    const { command, cwd } = ${JSON.stringify(values)};
    const hook = { event: "PRE_TOOL", command, timeout: { type: "SECONDS", seconds: 60 } };
    ${body}`;
  const node = [process.execPath, "--input-type=module", "-e", program];
  return spawnSync("/bin/sh", ["-c", shell, ...node], { encoding: "utf8", timeout: 20_000 });
}

test("no command survives the exit of Pi", async (t) => {
  const { work } = await plugin(t, "PRE_TOOL", [LOG]);
  const ended = inNode(
    `void runHook(hook, {}, { root: cwd, cwd });
    setInterval(() => existsSync(cwd + "/pid") && process.exit(0), 10);`,
    { command: WAITS, cwd: work },
  );
  const pid = await startedIn(work);
  try {
    assert.deepEqual([ended.status, ended.stderr], [0, ""]);
    assert.ok(await gone(pid), `process ${pid} still runs`);
  } finally {
    killLeft(pid);
  }
});

test("the end of a session ends its commands, and not those of another one", async (t) => {
  const ending = await plugin(t, "PRE_TOOL", [script(WAITS)]);
  // A subagent can load the same file again in the same process.
  const other = host(ending.module, { cwd: ending.root });
  const blocked = ending.replay(event("tool_call write"));
  const kept = other.replay(event("tool_call write"));
  const pids = [await startedIn(ending.work), await startedIn(ending.root)];
  try {
    assert.equal(await ending.replay(event("session_shutdown")), undefined);
    assert.deepEqual(await blocked, {
      block: true,
      reason: `${FAILED}the session ended while it ran`,
    });
    assert.ok(await gone(pids[0]));
    assert.ok(runs(pids[1]));
    await other.replay(event("session_shutdown"));
    assert.equal((await kept).block, true);
    assert.ok(await gone(pids[1]));
  } finally {
    pids.forEach(killLeft);
  }
});

// The shell ends, and a process in a group of its own keeps the output open. So nothing holds the
// ID of the first group, and the system can give it to another program.
const LEAVES = `setsid sh -c 'echo $$ > pid.new; mv pid.new pid; exec sleep 30' &
  until [ -e pid ]; do sleep 0.01; done`;

test("the end of the time sends no signal to a group that has ended", async (t) => {
  const { work, replay } = await plugin(t, "PRE_TOOL", [script(LEAVES, { timeout: 1 })]);
  const { mock } = t.mock.method(process, "kill");
  const blocked = replay(event("tool_call write"));
  const pid = await startedIn(work);
  try {
    assert.deepEqual(await blocked, {
      block: true,
      reason: `${FAILED}it did not end within 1 s`,
    });
    const groups = mock.calls.map((call) => call.arguments).filter(([to]) => to < 0);
    assert.deepEqual(
      groups.map(([, signal]) => signal),
      [0],
    );
  } finally {
    killLeft(pid);
  }
});

test("the exit of Pi sends no signal to a group that has ended", async (t) => {
  const { work } = await plugin(t, "PRE_TOOL", [LOG]);
  const ended = inNode(
    `const kill = process.kill.bind(process);
    const sent = [];
    process.kill = (to, signal) => {
      sent.push(signal);
      return kill(to, signal);
    };
    process.prependListener("exit", () => sent.push("exit"));
    void runHook(hook, {}, { root: cwd, cwd });
    const last = Date.now() + 2000;
    const over = () => existsSync(cwd + "/pid") && (sent.length > 0 || Date.now() > last);
    setInterval(() => over() && process.exit(0), 10);
    process.on("exit", () => process.stdout.write(JSON.stringify(sent)));`,
    { command: LEAVES, cwd: work },
  );
  const pid = await startedIn(work);
  try {
    assert.equal(ended.stderr, "");
    assert.deepEqual(JSON.parse(ended.stdout), [0, "exit"]);
  } finally {
    killLeft(pid);
  }
});

test("the end of a session ends a hook without a signal to its empty group", async (t) => {
  const { work, replay } = await plugin(t, "PRE_TOOL", [script(LEAVES)]);
  const { mock } = t.mock.method(process, "kill");
  const sent = () => mock.calls.map((call) => call.arguments).filter(([to]) => to < 0);
  const blocked = replay(event("tool_call write"));
  const pid = await startedIn(work);
  try {
    for (let i = 0; i < 100 && sent().length === 0; i++) await pause(10);
    await replay(event("session_shutdown"));
    assert.equal((await blocked).reason, `${FAILED}the session ended while it ran`);
    assert.deepEqual(
      sent().map(([, signal]) => signal),
      [0],
    );
  } finally {
    killLeft(pid);
  }
});

const ABORTED = `${FAILED}an interrupt came before it ended`;

for (const [kind, name, answer, shown] of [
  ["PRE_TOOL", "tool_call write", { block: true, reason: ABORTED }, []],
  ["PROMPT_SUBMIT", "input", undefined, [ABORTED]],
  ["SESSION_START", "session_compact", undefined, [ABORTED]],
  ["STOP", "agent_before_settle", undefined, [ABORTED]],
]) {
  test(`an interrupt ends a hook of ${name}`, async (t) => {
    const controller = new AbortController();
    const { ctx, did, work, replay } = await plugin(t, kind, [script(WAITS)]);
    ctx.signal = controller.signal;
    const handled = replay(event(name));
    const pid = await startedIn(work);
    try {
      controller.abort();
      assert.deepEqual(await handled, answer);
      assert.deepEqual([did.shown, did.sent], [shown, []]);
      assert.ok(await gone(pid), `process ${pid} still runs`);
    } finally {
      killLeft(pid);
    }
  });
}

for (const [kind, name, answer, shown] of [
  ["PRE_TOOL", "tool_call write", { block: true, reason: ABORTED }, []],
  ["SESSION_START", "session_compact", undefined, [ABORTED]],
  ["STOP", "agent_before_settle", undefined, [ABORTED]],
]) {
  test(`after an interrupt no hook of ${name} starts`, async (t) => {
    const host = await plugin(t, kind, [LOG]);
    host.ctx.signal = AbortSignal.abort();
    assert.deepEqual(await host.replay(event(name)), answer);
    assert.deepEqual(host.did.shown, shown);
    assert.deepEqual(logged(host), []);
  });
}

// Pi still gives the signal of the old turn while that turn winds down.
test("a prompt after an interrupt still gets the decision of its hook", async (t) => {
  const { ctx, did, replay } = await plugin(t, "PROMPT_SUBMIT", [script("echo no >&2; exit 2")]);
  ctx.signal = AbortSignal.abort();
  assert.deepEqual(await replay(event("input")), { action: "handled" });
  assert.deepEqual(did.shown, ["no"]);
});

test("a hook listens to the signal of the turn only while it runs", async (t) => {
  const { ctx, work, replay } = await plugin(t, "PRE_TOOL", [
    script("echo $$ > pid.new; mv pid.new pid; until [ -e go ]; do sleep 0.01; done"),
  ]);
  ctx.signal = new AbortController().signal;
  const listeners = () => getEventListeners(ctx.signal, "abort").length;
  const handled = replay(event("tool_call write"));
  await startedIn(work);
  const during = listeners();
  writeFileSync(join(work, "go"), "");
  assert.equal(await handled, undefined);
  assert.deepEqual([during, listeners()], [1, 0]);
});

test("no listener stays when no command runs", async (t) => {
  const before = process.listenerCount("exit");
  const { work, replay } = await plugin(t, "PRE_TOOL", [script(WAITS)]);
  const blocked = replay(event("tool_call write"));
  await startedIn(work);
  assert.equal(process.listenerCount("exit"), before + 1);
  await replay(event("session_shutdown"));
  await blocked;
  assert.equal(process.listenerCount("exit"), before);
});

test("a command that cannot start at the limit of open files is a failure", async (t) => {
  const { work } = await plugin(t, "PRE_TOOL", [LOG]);
  const { status, stdout, stderr } = inNode(
    `try {
      for (;;) openSync("/dev/null");
    } catch (error) {
      if (error.code !== "EMFILE") throw error;
    }
    const { type, cause, group } = await runHook(hook, {}, { root: cwd, cwd });
    process.stdout.write([type, cause.code, group.type].join(" "));`,
    { command: "exit 0", cwd: work },
    'ulimit -n 64; exec "$0" "$@"',
  );
  assert.deepEqual([status, stdout, stderr], [0, "SYSTEM_ERROR EMFILE GONE", ""]);
});

test("the longest timeout is no short one", async (t) => {
  const last = script("sleep 0.1; echo late >&2; exit 2", { timeout: 2 ** 31 - 1 });
  const { replay } = await plugin(t, "PRE_TOOL", [last]);
  assert.equal((await replay(event("tool_call write"))).reason, "late");
});

// The timer that the runtime sets is the only way to see 600 seconds here.
for (const [kind, name, seconds] of [
  ["PRE_TOOL", "tool_call write", 600],
  ["SESSION_START", "session_start startup", 600],
  ["STOP", "agent_before_settle", 600],
  ["PROMPT_SUBMIT", "input", 30],
]) {
  test(`${kind} has ${seconds} s without a stated timeout (980, 986)`, async (t) => {
    const host = await plugin(t, kind, [script("exit 0")]);
    const timers = t.mock.method(globalThis, "setTimeout");
    await host.replay(event(name));
    const delays = timers.mock.calls.map(({ arguments: [, delay] }) => delay);
    assert.deepEqual(delays.filter((delay) => delay >= 1000), [seconds * 1000]);
  });
}

for (const stream of [1, 2]) {
  test(`more than 1 MiB on stream ${stream} is a failure, and ends the command`, async (t) => {
    const long = script(`head -c 1048577 /dev/zero >&${stream}; sleep 10`, { timeout: 2 });
    const { replay } = await plugin(t, "PRE_TOOL", [long]);
    assert.deepEqual(await replay(event("tool_call write")), {
      block: true,
      reason: `${FAILED}it wrote more than 1048576 bytes`,
    });
  });
}

test("a failure says when the processes of a command still run", async (t) => {
  const { replay } = await plugin(t, "PRE_TOOL", [script("head -c 1048577 /dev/zero")]);
  t.mock.method(process, "kill", () => {
    throw Object.assign(new Error("kill EPERM"), { code: "EPERM" });
  });
  assert.deepEqual(await replay(event("tool_call write")), {
    block: true,
    reason: `${FAILED}it wrote more than 1048576 bytes, and its processes still run (kill EPERM)`,
  });
});

test("1 MiB of output is no failure", async (t) => {
  const { replay } = await plugin(t, "PRE_TOOL", [script("head -c 1048576 /dev/zero")]);
  assert.equal(await replay(event("tool_call write")), undefined);
});

test("a command that does not exist is a failure", async (t) => {
  const { replay } = await plugin(t, "PRE_TOOL", [script("", { command: "no-such-command-here" })]);
  const { block, reason } = await replay(event("tool_call write"));
  assert.equal(block, true);
  assert.ok(reason.startsWith(`${FAILED}it ended with the exit code 127: `));
  assert.match(reason, /no-such-command-here/);
});

test("a command that the system cannot start is a failure", async (t) => {
  const host = await plugin(t, "PRE_TOOL", [LOG]);
  host.ctx.cwd = join(host.work, "gone");
  const { block, reason } = await host.replay(event("tool_call write"));
  assert.equal(block, true);
  assert.match(reason, /failed: the system could not run it \(.*ENOENT.*\)$/);
});

test("a command may leave a large payload unread", async (t) => {
  const { replay } = await plugin(t, "PRE_TOOL", [script("exec 0<&-; echo seen >&2; exit 2")]);
  const sent = event("tool_call write");
  sent.input.content = "a".repeat(8 * 2 ** 20);
  assert.deepEqual(await replay(sent), { block: true, reason: "seen" });
});

test("the hooks of one call run at the same time", async (t) => {
  // Each one waits for the file of the other.
  const meets = (mine, other) =>
    script(`touch ${mine}; until [ -e ${other} ]; do sleep 0.01; done`, { timeout: 2 });
  const { replay } = await plugin(t, "PRE_TOOL", [meets("a", "b"), meets("b", "a")]);
  assert.equal(await replay(event("tool_call write")), undefined);
});

// --- Messages, and errors of the host ------------------------------------------------------------

test("a status shows while its command runs", async (t) => {
  const { did, replay } = await plugin(t, "PRE_TOOL", [
    script("exit 1", { status: "Checking" }),
    script("exit 0"),
  ]);
  await replay(event("tool_call write"));
  const key = "xchg/craft/hook-0/0";
  assert.deepEqual(did.statuses, [
    [key, "Checking"],
    [key, undefined],
  ]);
});

test("a message goes to standard error without a user interface", async (t) => {
  const host = await plugin(t, "STOP", [script("exit 1")], { hasUI: false });
  const { mock } = t.mock.method(console, "error", () => {});
  await host.replay(event("agent_before_settle"));
  assert.deepEqual(
    mock.calls.map((call) => call.arguments),
    [[`${FAILED}it ended with the exit code 1`]],
  );
  assert.deepEqual(host.did.shown, []);
});

test("the context of a prompt goes to the turn of that prompt alone", async (t) => {
  const { did, replay } = await plugin(t, "PROMPT_SUBMIT", [script("echo fact")]);
  await replay(event("input"));
  // A message of another extension can start a turn in between.
  assert.equal(await replay(event("before_agent_start of a message")), undefined);
  const message = { customType: "xchg-hook-context", content: "fact", display: false };
  assert.deepEqual(await replay(event("before_agent_start")), { message });
  assert.equal(await replay(event("before_agent_start")), undefined);
  // A prompt that joins a queue starts no turn, so its context joins the same queue before it.
  await replay(event("input while the model works"));
  assert.equal(await replay(event("before_agent_start")), undefined);
  assert.deepEqual(did.sent, [{ message, options: { deliverAs: "steer" } }]);
});

test("the context of a call keeps the structured result of its tool", async (t) => {
  const text = `echo '{"hookSpecificOutput":
    {"hookEventName": "PreToolUse", "additionalContext": "fact"}}'`;
  const { replay } = await plugin(t, "PRE_TOOL", [script(text, { tool: "SHELL" })]);
  await replay(event("tool_call bash"));
  const before = event("tool_result bash");
  assert.deepEqual(await replay(event("tool_result bash")), {
    content: [...before.content, { type: "text", text: "fact" }],
    structuredContent: before.structuredContent,
  });
  // The ID owes nothing more.
  assert.equal(await replay(event("tool_result bash")), undefined);
});

const HANDLED = [
  ["SESSION_START", "session_start startup"],
  ["SESSION_START", "session_compact"],
  ["PROMPT_SUBMIT", "input"],
  ["STOP", "agent_before_settle"],
];
for (const [kind, name] of HANDLED) {
  test(`an error of the host in ${name} is shown, and Pi continues`, async (t) => {
    const host = await plugin(t, kind, [script("exit 0")]);
    host.ctx.sessionManager.getSessionId = () => {
      throw new Error("no session");
    };
    assert.equal(await host.replay(event(name)), undefined);
    const { type } = event(name);
    const shown = `xchg could not serve ${type} for plugin "craft": Error: no session`;
    assert.deepEqual(host.did.shown, [shown]);
  });
}

test("an error of the host before a tool blocks the call", async (t) => {
  const host = await plugin(t, "PRE_TOOL", [script("exit 0")]);
  host.ctx.sessionManager.getSessionId = () => {
    throw new Error("no session");
  };
  assert.deepEqual(await host.replay(event("tool_call write")), {
    block: true,
    reason: 'xchg could not serve tool_call for plugin "craft": Error: no session',
  });
});

test("a value outside a closed set throws", async (t) => {
  const { module } = await plugin(t, "STOP", [LOG]);
  const session = { id: "a", file: "", cwd: "/", child: false, entries: [] };
  const hook = { name: "a", plugin: "b" };
  for (const ask of [
    () => module.payloadsFor({ type: "session_start", reason: "other" }, session),
    () => module.payloadsFor({ type: "agent_before_settle", outcome: "other" }, session),
    () => module.decide("OTHER", []),
    () => module.decide("PRE_TOOL", [{ hook, result: { type: "OTHER" } }]),
  ]) {
    assert.throws(ask, /no case for "(?:other|OTHER)"$/);
  }
});

test("a context that Pi has replaced makes no handler reject", async (t) => {
  const host = await plugin(t, "SESSION_START", [script("echo note; exit 1")]);
  const { mock } = t.mock.method(console, "error", () => {});
  Object.defineProperty(host.ctx, "hasUI", {
    get() {
      throw new Error("stale");
    },
  });
  assert.equal(await host.replay(event("session_start startup")), undefined);
  assert.match(mock.calls[0].arguments[0], /exit code 1\n\(Pi did not show this: Error: stale\)$/);
});
