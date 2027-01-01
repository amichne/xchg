// A package with extension.mjs, and a host that replays events to it. No Pi runs here.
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
const fixture = (name) =>
  JSON.parse(readFileSync(new URL(`fixtures/${name}.json`, import.meta.url), "utf8"));
export const recorded = fixture("recorded");
const unrecorded = fixture("from-source");

// A new copy of an event, because a handler may change what it gets.
export function event(name) {
  const found = recorded.events[name] ?? unrecorded.events[name];
  if (found === undefined) throw new Error(`no fixture has the event ${name}`);
  return structuredClone(found.event);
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
    ...{ instructions: [{ name: "a", path: "a.md" }], hooks, mcp: [] },
  };
  const { root, module } = await installed(t, { "plugin.json": JSON.stringify(document) });
  for (const [i, { text }] of scripts.entries()) writeFileSync(join(root, `hook-${i}.sh`), text);
  const work = join(root, "work");
  mkdirSync(work);
  return { root, work, module, ...host(module, { cwd: work, ...options }) };
}

// What Pi passes to a handler, and a record of what the extension does with it.
export function host(module, options) {
  const { cwd, hasUI = true, answer = true, session = "parent", entries = [] } = options;
  const handlers = new Map();
  const did = { shown: [], sent: [], statuses: [], asked: [], aborts: 0 };
  const { file, header } = recorded.sessions[session];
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
      getEntries: () => entries,
    },
  };
  module.default({
    on: (type, handler) => void handlers.set(type, handler),
    sendMessage: (message, options) => void did.sent.push({ message, options }),
  });
  // Pi treats an event without a handler as one that nobody answers.
  const replay = async (sent) => handlers.get(sent.type)?.(sent, ctx);
  return { ctx, did, entries, handlers, replay };
}
