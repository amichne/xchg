// A package with extension.mjs, and a host that replays events to it. No Pi runs here.
import assert from "node:assert/strict";
import {
  copyFileSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  realpathSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

export const EXTENSION = new URL("../../src/xchg/piruntime/extension.mjs", import.meta.url);

// The contract of what the extension does with a hook.
export const CONTRACT = new URL("../../conformance/pi-extension/hooks/", import.meta.url);
export const contract = (name) => JSON.parse(readFileSync(new URL(name, CONTRACT), "utf8"));
export const recorded = contract("recorded.json");
const unrecorded = contract("from-source.json");

function shape(part, name) {
  const found = recorded[part][name] ?? unrecorded[part][name];
  if (found === undefined) throw new Error(`no file has ${name} in ${part}`);
  return structuredClone(found);
}

// A new copy of an event, because a handler may change what it gets.
export const event = (name) => shape("events", name).event;
export const sessionNamed = (name) => shape("sessions", name);
// An entry of a session. Pi holds a message in one.
export function entry(name) {
  const { entry: found, message } = shape("history", name);
  return found ?? { type: "message", message };
}

// The entries as Pi keeps them, in the order of their time. Each one names the one before it on its
// branch. An abandoned branch starts after the first entry of the active one.
function tree(active, abandoned) {
  const line = (entries, root, mark) =>
    entries.map((each, i) => ({
      ...each,
      id: `${mark}${i}`,
      parentId: i === 0 ? root : `${mark}${i - 1}`,
    }));
  const first = line(active.slice(0, 1), null, "first");
  const root = first.at(0)?.id ?? null;
  const rest = line(active.slice(1), root, "on");
  const left = line(abandoned, root, "left");
  return { entries: [...first, ...left, ...rest], branch: [...first, ...rest] };
}

// The module at its place in a package, with these files next to it.
export async function installed(t, files) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), "pi-runtime-")));
  t.after(() => rmSync(root, { recursive: true }));
  mkdirSync(join(root, "xchg"));
  const copy = join(root, "xchg", "extension.mjs");
  copyFileSync(EXTENSION, copy);
  for (const [name, data] of Object.entries(files)) writeFileSync(join(root, "xchg", name), data);
  return { root, module: await import(pathToFileURL(copy).href) };
}

// A binding whose command runs this text as a script of the plugin.
export const script = (text, fields = {}) => ({ text, fields });

const EVENT_FIELDS = {
  SESSION_START: { sources: { type: "EVERY" } },
  PROMPT_SUBMIT: {},
  PRE_TOOL: { tool: "FILE_EDIT" },
  STOP: {},
};

// A plugin named `craft` with one component for each script, all of this event, loaded by a host.
export async function plugin(t, kind, scripts, options = {}) {
  const hooks = scripts.map(({ fields }, i) => ({
    name: `hook-${i}`,
    bindings: {
      type: "HOOK_BINDINGS",
      schemaVersion: 3,
      bindings: [
        {
          event: kind,
          payload: "SNAKE_CASE",
          ...EVENT_FIELDS[kind],
          command: `/bin/sh "\${XCHG_PLUGIN_ROOT}/hook-${i}.sh"`,
          ...fields,
        },
      ],
    },
  }));
  const document = {
    ...{ type: "PI_EXTENSION", schemaVersion: 1, runtime: 1, plugin: "craft" },
    ...{ instructions: [], hooks, mcp: [] },
  };
  const { root, module } = await installed(t, { "plugin.json": JSON.stringify(document) });
  for (const [i, { text }] of scripts.entries()) writeFileSync(join(root, `hook-${i}.sh`), text);
  const work = join(root, "work");
  mkdirSync(work);
  return { root, work, module, ...host(module, { cwd: work, ...options }) };
}

// What Pi passes to a handler, and a record of what the extension does with it.
export function host(module, options) {
  const { cwd, hasUI = true, answer = true, session = "parent" } = options;
  const { entries = [], abandoned = [], taken = [] } = options;
  // What the model gets. Pi adds each message that an extension sends.
  // Two packages in one session share the list.
  const { messages = [] } = options;
  const handlers = new Map();
  const did = { shown: [], sent: [], statuses: [], asked: [], aborts: 0, servers: [] };
  const { file, header } = sessionNamed(session);
  const ctx = {
    cwd,
    hasUI,
    ui: {
      notify: (text) => void did.shown.push(text),
      setStatus: (key, text) => void did.statuses.push([key, text]),
      confirm: async (title, message) => {
        did.asked.push([title, message]);
        return answer;
      },
    },
    abort: () => void did.aborts++,
    sessionManager: {
      getSessionId: () => header.id,
      getSessionFile: () => file,
      getHeader: () => header,
      getEntries: () => tree(entries, abandoned).entries,
      // From the root to the last entry of the branch where the session is.
      getBranch: () => tree(entries, abandoned).branch,
      // What the model gets, after each compaction and each edit of the context.
      buildSessionProjection: () => ({ messages }),
    },
  };
  module.default({
    on: (type, handler) => void handlers.set(type, [...(handlers.get(type) ?? []), handler]),
    sendMessage: (message, options) => {
      did.sent.push({ message, options });
      messages.push({ role: "custom", ...message });
    },
    registerMcpServer: (name, config) => {
      if (taken.includes(name)) throw new Error(`MCP server "${name}" is already registered`);
      did.servers.push([name, config]);
    },
  });
  // Pi treats an event without a handler as one that nobody answers.
  // It takes the fields of every answer, and no two handlers of this file give the same field.
  const replay = async (sent) => {
    let answer;
    for (const handler of handlers.get(sent.type) ?? []) {
      const given = await handler(sent, ctx);
      if (given === undefined) continue;
      for (const key of Object.keys(given)) assert.ok(!Object.hasOwn(answer ?? {}, key), key);
      answer = { ...answer, ...given };
    }
    return answer;
  };
  return { ctx, did, entries, messages, handlers, replay };
}

// A text of the contract: one string, or parts of it.
const parts = (stated) => (typeof stated === "string" ? [stated] : stated);
const literal = (part) => (typeof part === "string" ? part : part.text.repeat(part.times));
const escaped = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

export const texts = {
  // What a command writes.
  written: (stated) => parts(stated).map(literal).join(""),
  // SYSTEM_TEXT is a message of the system or of its JSON parser. The contract does not state it.
  assertEqual(actual, stated) {
    if (!parts(stated).some(({ type }) => type === "SYSTEM_TEXT")) {
      assert.equal(actual, texts.written(stated));
      return;
    }
    const form = (part) => (part.type === "SYSTEM_TEXT" ? ".+" : escaped(literal(part)));
    assert.match(actual, new RegExp(`^${parts(stated).map(form).join("")}$`));
  },
};
