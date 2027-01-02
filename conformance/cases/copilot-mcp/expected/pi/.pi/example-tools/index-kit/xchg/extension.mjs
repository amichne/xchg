// xchg Pi extension, runtime 1. xchg owns this file.
//
// It reads `plugin.json` next to itself, which says what one plugin gives to a Pi session, adds the
// instructions of the file to the system prompt, runs its hooks, and gives its MCP servers to Pi. The
// contracts are four sections in docs/evaluation.md of xchg: "Data file of the Pi extension", and
// "What the Pi extension does with" an instruction, a hook, and an MCP server. `read` is the only
// reader of the data file here. This file has the same bytes in every package.
import { spawn } from "node:child_process";
import { lstatSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

// The contract with the data file. The first line states the same number.
const RUNTIME = 1;

// The extension that Pi loads. An error here stops the start of Pi before a request to the model. A
// reload goes on without this extension, and Pi names the error.
export default function extension(pi) {
  const result = read(readFileSync(new URL("plugin.json", import.meta.url)));
  if (!result.ok) throw new RefusedDataFile(result);
  serveInstructions(pi, result.value);
  serveHooks(pi, result.value);
  serveServers(pi, result.value);
}

export class RefusedDataFile extends Error {
  constructor(refusal) {
    const code = refusal.reason === "INVALID_BINDINGS" ? ` (${refusal.code})` : "";
    super(`xchg refuses plugin.json of this package: ${refusal.reason}${code} at ${refusal.at}`);
    this.name = "RefusedDataFile";
    this.refusal = refusal;
  }
}

// Every reader below gives one of these. A refusal has the reason and the JSON path that
// piextension.py gives, and for the reason INVALID_BINDINGS also the code of hookbinding.py.
const accept = (value) => ({ ok: true, value });
const refuse = (reason, at) => ({ ok: false, reason, at });
const refuseBindings = (code, at) => ({ ok: false, reason: "INVALID_BINDINGS", code, at });

// The value of a data file, or the first reason to refuse its bytes.
export function read(bytes) {
  const parsed = parse(bytes);
  if (!parsed.ok) return parsed;
  const document = readDocument(parsed.value, "$");
  return document.ok
    ? accept({ root: new URL("../", import.meta.url), ...document.value })
    : document;
}

// --- JSON, as strict as jsonvalue.py -------------------------------------------------------------

const MAX_DEPTH = 100;
// Python reads no integer with more digits.
const MAX_DIGITS = 4300;
const SPACE = " \t\n\r";
const MARKS = `${SPACE}[]{},:"`;
// A number that is no integer. No field takes one, so its value does not matter.
const FRACTION = Symbol("a number with a fraction or an exponent");

// Each object becomes a Map, which keeps every name, the order, and `__proto__`. `JSON.parse`
// decides what JSON is. It hides repeated names, `1.0`, and half of a surrogate pair, so the walk
// reads the same text again, and it can rely on the grammar.
function parse(bytes) {
  const invalid = refuse("INVALID_JSON", "$");
  let text;
  try {
    // `ignoreBOM` keeps the byte order mark in the text, where it is no JSON.
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    JSON.parse(text);
  } catch (error) {
    if (error instanceof SyntaxError || error.code === "ERR_ENCODING_INVALID_ENCODED_DATA") {
      return invalid;
    }
    throw error;
  }
  // The values of each open array and the names and values of each open object, in turn.
  const open = [[]];
  for (let i = 0; i < text.length; ) {
    const start = i;
    const first = text[i++];
    if (SPACE.includes(first) || first === "," || first === ":") continue;
    if (first === "[" || first === "{") {
      if (open.push([]) - 1 > MAX_DEPTH) return invalid;
    } else if (first === "]") {
      const items = open.pop();
      open.at(-1).push(items);
    } else if (first === "}") {
      const flat = open.pop();
      const fields = new Map();
      for (let j = 0; j < flat.length; j += 2) fields.set(flat[j], flat[j + 1]);
      if (fields.size * 2 !== flat.length) return invalid;
      open.at(-1).push(fields);
    } else if (first === '"') {
      while (text[i] !== '"') i += text[i] === "\\" ? 2 : 1;
      const string = JSON.parse(text.slice(start, ++i));
      if (!string.isWellFormed()) return invalid;
      open.at(-1).push(string);
    } else {
      while (i < text.length && !MARKS.includes(text[i])) i++;
      const word = text.slice(start, i);
      const value = JSON.parse(word);
      const integer = /^-?([0-9]+)$/.exec(word);
      if (integer ? integer[1].length > MAX_DIGITS : value === Infinity || value === -Infinity) {
        return invalid;
      }
      open.at(-1).push(typeof value === "number" && !integer ? FRACTION : value);
    }
  }
  return accept(open[0][0]);
}

// --- Places and readers --------------------------------------------------------------------------

// The JSON path of a field or an item, spelled as Python spells it: in ASCII.
function below(at, step) {
  if (typeof step === "string" && /^[A-Za-z_][A-Za-z0-9_]*$/.test(step)) return `${at}.${step}`;
  const escape = (unit) => `\\u${unit.charCodeAt(0).toString(16).padStart(4, "0")}`;
  return `${at}[${JSON.stringify(step).replace(/[^ -~]/g, escape)}]`;
}

// Python orders text by code points, as UTF-8 does. JavaScript orders it by UTF-16 units.
const inOrder = (names) =>
  [...names].sort((a, b) => Buffer.compare(Buffer.from(a), Buffer.from(b)));

// How each of the two contracts refuses a fault in the shape of a document.
const DATA = {
  wrongType: (at) => refuse("WRONG_TYPE", at),
  missing: (at) => refuse("MISSING_FIELD", at),
  unknownField: (at, key) => refuse("UNKNOWN_FIELD", below(at, key)),
};
const BINDINGS = {
  wrongType: (at) => refuseBindings("INVALID_SHAPE", at),
  missing: (at) => refuseBindings("INVALID_SHAPE", at),
  unknownField: (at) => refuseBindings("UNKNOWN_FIELD", at),
};

const UNSTATED = Object.freeze({ type: "UNSTATED" });
// The reader of a field that its caller has checked.
const checked = accept;

// The fields of an object in this order. An absent optional field is UNSTATED.
function fields(contract, readers, optional, value, at) {
  const read = {};
  for (const [key, reader] of Object.entries({ ...readers, ...optional })) {
    const place = below(at, key);
    if (value.has(key)) {
      const result = reader(value.get(key), place);
      if (!result.ok) return result;
      read[key] = result.value;
    } else if (Object.hasOwn(optional, key)) {
      read[key] = UNSTATED;
    } else {
      return contract.missing(place);
    }
  }
  return accept(read);
}

// An object with these fields and no other one.
const record =
  (contract, readers, optional = {}) =>
  (value, at) => {
    if (!(value instanceof Map)) return contract.wrongType(at);
    const known = { ...readers, ...optional };
    const unknown = inOrder([...value.keys()].filter((key) => !Object.hasOwn(known, key)));
    if (unknown.length > 0) return contract.unknownField(at, unknown[0]);
    return fields(contract, readers, optional, value, at);
  };

// An object whose field `key` names its form. `unknownForm` refuses each other name.
const variant = (contract, key, unknownForm, forms) => (value, at) => {
  if (!(value instanceof Map)) return contract.wrongType(at);
  const place = below(at, key);
  if (!value.has(key)) return contract.missing(place);
  const name = value.get(key);
  if (typeof name !== "string") return contract.wrongType(place);
  return Object.hasOwn(forms, name) ? forms[name](value, at) : unknownForm(place);
};

const MOST_ENTRIES = 256;

const list = (contract, reader) => (value, at) => {
  if (!Array.isArray(value)) return contract.wrongType(at);
  if (value.length > MOST_ENTRIES) return refuse("TOO_MANY", at);
  const items = [];
  for (const [i, item] of value.entries()) {
    const result = reader(item, below(at, i));
    if (!result.ok) return result;
    items.push(result.value);
  }
  return accept(items);
};

// Refuses the second place of a name.
function once(named) {
  const seen = new Set();
  for (const [name, at] of named) {
    if (seen.has(name)) return refuse("DUPLICATE_NAME", at);
    seen.add(name);
  }
  return accept(named);
}

const namesOf = (items, at) => items.map(({ name }, i) => [name, below(below(at, i), "name")]);
// Pi gives two servers whose names differ only in `-` and `_` the same tool names.
const namespacesOf = (servers, at) =>
  namesOf(servers, at).map(([name, place]) => [name.replaceAll("-", "_"), place]);

// A list of servers that each have a namespace of their own.
const distinct = (reader) => (value, at) => {
  const result = list(DATA, reader)(value, at);
  if (!result.ok) return result;
  const names = once(namespacesOf(result.value, at));
  return names.ok ? result : names;
};

// --- Texts ---------------------------------------------------------------------------------------

const ROOT_NAME = "PLUGIN_ROOT";
const NEUTRAL_NAME = `XCHG_${ROOT_NAME}`;
const LINE = String.raw`[^\x00-\x1f\x7f-\x9f\u2028\u2029]+`;
const WITHOUT_NUL = String.raw`[^\x00]*`;
const NAMED = String.raw`\$\{[A-Za-z_][A-Za-z0-9_]*(?::-[^{}\x00]*)?\}`;
const ONLY_NAMED = String.raw`(?![^\x00]*(?!${NAMED})\$\{)`;
const NO_HOME = String.raw`(?!~(?:/|(?![^\x00])))`;
const WHOLE_DOTS = String.raw`\.{0,2}(?![^/])`;
const OCTET = "(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])";
const LABEL = "[A-Za-z0-9_](?:[A-Za-z0-9_-]*[A-Za-z0-9_])?";
const NUMBER = "(?:[0-9]+|0[xX][0-9A-Fa-f]*)(?![A-Za-z0-9_-])";
const HOST = String.raw`(?:${OCTET}(?:\.${OCTET}){3}|(?:${LABEL}\.)*(?!${NUMBER})${LABEL})`;
const PORT =
  "(?:6553[0-5]|655[0-2][0-9]|65[0-4][0-9]{2}|6[0-4][0-9]{3}|[1-5][0-9]{4}|[1-9][0-9]{0,3})";
const PCHARS = "A-Za-z0-9._~!$&'()*+,;=:@/-";

// The texts of a server after the variables in them are replaced.
const FILLED = {
  Program: String.raw`${NO_HOME}(?![\t\n\r ]*(?![^\x00]))[^\x00]+`,
  Argument: NO_HOME + WITHOUT_NUL,
  EnvValue: WITHOUT_NUL,
  HeaderValue: String.raw`[\t\x20-\x7e\x80-\xff]*`,
  Url:
    String.raw`(?![^/]*//[^/:?#]{254})(?![!-~]*%(?![0-9A-Fa-f]{2}))` +
    String.raw`https?://${HOST}(?::${PORT})?(?:/[%${PCHARS}]*)?(?:\?[?%${PCHARS}]*)?`,
};

// Each kind of text: its pattern, its most code points, and the reason to refuse another one. A
// test holds each to the class of the same name in piextension.py.
export const TEXTS = {
  EntryName: { pattern: LINE, longest: 128, reason: "INVALID_NAME", reserved: [] },
  PluginName: {
    pattern: "[A-Za-z0-9][A-Za-z0-9._-]*",
    longest: 128,
    reason: "INVALID_NAME",
    reserved: [],
  },
  PluginPath: {
    pattern:
      String.raw`(?!${WHOLE_DOTS})(?![^\x00]*/${WHOLE_DOTS})(?![^/]*[:|])(?! )` +
      String.raw`(?![^\x00]* (?![^\x00]))(?![^\x00]*${NEUTRAL_NAME})[^\\%?#\x00-\x1f\x7f]+`,
    longest: 1024,
    reason: "UNSAFE_PATH",
    reserved: [],
  },
  ServerName: { pattern: "[A-Za-z0-9_-]+", longest: 128, reason: "INVALID_NAME", reserved: [] },
  Program: {
    pattern: ONLY_NAMED + FILLED.Program,
    longest: 4096,
    reason: "INVALID_TEXT",
    reserved: [],
  },
  Argument: {
    pattern: ONLY_NAMED + FILLED.Argument,
    longest: 32768,
    reason: "INVALID_TEXT",
    reserved: [],
  },
  EnvName: {
    pattern: "[A-Za-z_][A-Za-z0-9_]*",
    longest: 256,
    reason: "INVALID_ENV",
    reserved: ["CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR", ROOT_NAME, NEUTRAL_NAME],
  },
  EnvValue: {
    pattern: ONLY_NAMED + FILLED.EnvValue,
    longest: 32768,
    reason: "INVALID_ENV",
    reserved: [],
  },
  HeaderName: {
    pattern: "[!#$%&'*+.^_`|~0-9A-Za-z-]+",
    longest: 256,
    reason: "INVALID_HEADER",
    reserved: ["CONNECTION", "CONTENT-LENGTH", "HOST", "TRANSFER-ENCODING"],
  },
  HeaderValue: {
    pattern: ONLY_NAMED + FILLED.HeaderValue,
    longest: 8192,
    reason: "INVALID_HEADER",
    reserved: [],
  },
  Url: {
    pattern:
      `(?:${FILLED.Url}` +
      String.raw`|${ONLY_NAMED}(?=[!-~]*\$\{)(?:https?://|\$\{)[!-~]*)`,
    longest: 8000,
    reason: "INVALID_URL",
    reserved: [],
  },
};

const whole = (pattern) => new RegExp(`^(?:${pattern})$`, "u");
// A code point has at most two UTF-16 units. So a text with more than twice as many units is too
// long, and only a shorter one is spread into a list of its code points.
const tooLong = (text, longest) => text.length > 2 * longest || [...text].length > longest;

function text({ pattern, longest, reason, reserved }) {
  const legal = whole(pattern);
  return (value, at) => {
    if (typeof value !== "string") return DATA.wrongType(at);
    // The bound comes first, so no pattern reads a longer text.
    if (tooLong(value, longest)) return refuse("TOO_LONG", at);
    if (!legal.test(value)) return refuse(reason, at);
    if (reserved.includes(value.toUpperCase())) return refuse("RESERVED_NAME", at);
    return accept(value);
  };
}

const entryName = text(TEXTS.EntryName);
const serverName = text(TEXTS.ServerName);
const pluginPath = text(TEXTS.PluginPath);

// An object of texts, as a Map.
function pairs(nameKind, valueKind) {
  const readName = text(nameKind);
  const readValue = text(valueKind);
  return (value, at) => {
    if (!(value instanceof Map)) return DATA.wrongType(at);
    if (value.size > MOST_ENTRIES) return refuse("TOO_MANY", at);
    for (const [key, item] of value) {
      if (typeof item !== "string") return DATA.wrongType(below(at, key));
    }
    for (const [key, item] of value) {
      const name = readName(key, below(at, key));
      if (!name.ok) return name;
      const result = readValue(item, below(at, key));
      if (!result.ok) return result;
    }
    return accept(value);
  };
}

const headerTexts = pairs(TEXTS.HeaderName, TEXTS.HeaderValue);

// HTTP reads `A` and `a` as one name.
function headers(value, at) {
  const result = headerTexts(value, at);
  if (!result.ok) return result;
  const names = once(inOrder(value.keys()).map((key) => [key.toLowerCase(), below(at, key)]));
  return names.ok ? result : names;
}

// --- Hook bindings, as hookbinding.py reads them -------------------------------------------------

const BINDINGS_TYPE = "HOOK_BINDINGS";
const BINDINGS_VERSION = 3;
const SOURCES = ["STARTUP", "RESUME", "CLEAR", "COMPACT", "FORK"];
const MAX_SECONDS = 2 ** 31 - 1;
const LONGEST = { command: 8192, status: 1024 };
const ROOT = String.raw`(?:\$\{${NEUTRAL_NAME}\}|\$${NEUTRAL_NAME})`;
const CHARACTER = "[A-Za-z0-9_./-]";
const WORD =
  `(?:${CHARACTER}+|${ROOT}|${ROOT}/${CHARACTER}*` +
  `|"${ROOT}"|"${ROOT}/${CHARACTER}*")`;
// A command in which a shell surely puts the directory of the plugin in place of its variable.
export const ROOTED = `${WORD}(?: ${WORD})*`;

const rooted = whole(ROOTED);
const line = whole(LINE);
const roots = new RegExp(ROOT, "gu");
// A shell can delete these characters inside a name.
const namesRoot = (command) => command.replace(/[\\'"\n]/g, "").includes(ROOT_NAME);
const expandsRoot = (command) =>
  !namesRoot(command) || (rooted.test(command) && !namesRoot(command.replace(roots, " ")));

const shape = (isLegal, value) => (raw, at) =>
  isLegal(raw) ? accept(value(raw)) : BINDINGS.wrongType(at);
const oneOf = (names) => shape((raw) => names.includes(raw), (raw) => raw);

const sources = variant(BINDINGS, "type", BINDINGS.wrongType, {
  EVERY: record(BINDINGS, { type: checked }),
  ONLY: record(BINDINGS, {
    type: checked,
    // At least one source, each one once and in order.
    names: shape(
      (raw) =>
        Array.isArray(raw) &&
        raw.length > 0 &&
        raw.every((name, i) => SOURCES.indexOf(name) > (i ? SOURCES.indexOf(raw[i - 1]) : -1)),
      (raw) => raw,
    ),
  }),
});

const registration = (own) =>
  record(
    BINDINGS,
    {
      event: checked,
      ...own,
      payload: oneOf(["SNAKE_CASE", "CAMEL_CASE"]),
      command: shape(
        (raw) => typeof raw === "string" && raw !== "" && expandsRoot(raw),
        (raw) => raw,
      ),
    },
    {
      timeout: shape(
        (raw) => typeof raw === "number" && raw >= 1 && raw <= MAX_SECONDS,
        (seconds) => ({ type: "SECONDS", seconds }),
      ),
      status: shape(
        (raw) => typeof raw === "string" && line.test(raw),
        (shown) => ({ type: "TEXT", text: shown }),
      ),
    },
  );

const binding = variant(BINDINGS, "event", BINDINGS.wrongType, {
  SESSION_START: registration({ sources }),
  PROMPT_SUBMIT: registration({}),
  PRE_TOOL: registration({ tool: oneOf(["FILE_EDIT", "SHELL"]) }),
  STOP: registration({}),
});

const bindingsDocument = record(BINDINGS, {
  type: checked,
  schemaVersion: checked,
  bindings: list(BINDINGS, binding),
});

function bindings(value, at) {
  const bounded = boundBindings(value, at);
  if (!bounded.ok) return bounded;
  if (!(value instanceof Map)) return BINDINGS.wrongType(at);
  const stated =
    value.get("type") === BINDINGS_TYPE && value.get("schemaVersion") === BINDINGS_VERSION;
  const known = ["type", "schemaVersion", "bindings"];
  // An unknown field comes before the version, and the version before an absent list.
  if (!stated && [...value.keys()].every((key) => known.includes(key))) {
    return refuseBindings("UNSUPPORTED_HOOK_BINDINGS", at);
  }
  const document = bindingsDocument(value, at);
  if (!document.ok) return document;
  const served = serve(document.value.bindings, below(at, "bindings"));
  return served.ok ? document : served;
}

// The bounds come before the patterns of a binding. Each other shape is for its reader to refuse.
function boundBindings(value, at) {
  const stated = value instanceof Map ? value.get("bindings") : undefined;
  if (!Array.isArray(stated)) return accept(value);
  const place = below(at, "bindings");
  if (stated.length > MOST_ENTRIES) return refuse("TOO_MANY", place);
  for (const [i, item] of stated.entries()) {
    if (!(item instanceof Map)) continue;
    for (const [key, longest] of Object.entries(LONGEST)) {
      const found = item.get(key);
      if (typeof found === "string" && tooLong(found, longest)) {
        return refuse("TOO_LONG", below(below(place, i), key));
      }
    }
  }
  return accept(value);
}

// Refuses a binding that hookbinding.py admits and this file cannot serve.
function serve(items, at) {
  for (const [i, { command, payload }] of items.entries()) {
    const place = below(at, i);
    if (command.includes("\0")) return refuse("INVALID_TEXT", below(place, "command"));
    if (payload !== "SNAKE_CASE") return refuse("UNSERVED_PAYLOAD", below(place, "payload"));
  }
  return accept(items);
}

// --- The document --------------------------------------------------------------------------------

const cwd = variant(DATA, "type", (at) => refuse("UNKNOWN_DIRECTORY", at), {
  PLUGIN_ROOT: record(DATA, { type: checked }),
  INSIDE: record(DATA, { type: checked, path: pluginPath }),
});

const server = variant(DATA, "type", (at) => refuse("UNKNOWN_TRANSPORT", at), {
  STDIO: record(
    DATA,
    {
      type: checked,
      name: serverName,
      command: text(TEXTS.Program),
      args: list(DATA, text(TEXTS.Argument)),
      env: pairs(TEXTS.EnvName, TEXTS.EnvValue),
    },
    { cwd },
  ),
  HTTP: record(DATA, { type: checked, name: serverName, url: text(TEXTS.Url), headers }),
});

const version = (number, reason) => (value, at) => {
  if (typeof value !== "number") return DATA.wrongType(at);
  return value === number ? accept(value) : refuse(reason, at);
};

// These come before the other fields, because another version can have other fields.
const HEAD = {
  type: (value, at) => (value === "PI_EXTENSION" ? accept(value) : refuse("WRONG_DOCUMENT", at)),
  schemaVersion: version(1, "UNSUPPORTED_SCHEMA_VERSION"),
  runtime: version(RUNTIME, "UNSUPPORTED_RUNTIME"),
};

// Python compares the names of a list after it has read all lists, so `distinct` is not for these.
const body = record(DATA, {
  ...HEAD,
  plugin: text(TEXTS.PluginName),
  instructions: list(DATA, record(DATA, { name: entryName, path: pluginPath })),
  hooks: list(DATA, record(DATA, { name: entryName, bindings })),
  mcp: list(
    DATA,
    record(DATA, { name: entryName, source: pluginPath, servers: distinct(server) }),
  ),
});

function readDocument(value, at) {
  if (!(value instanceof Map)) return DATA.wrongType(at);
  const head = fields(DATA, HEAD, {}, value, at);
  if (!head.ok) return head;
  const document = body(value, at);
  if (!document.ok) return document;
  const { instructions, hooks, mcp } = document.value;
  // Pi names a tool after its server, so a name of a server occurs once in the document.
  const servers = mcp.flatMap((file, i) =>
    namespacesOf(file.servers, below(below(below(at, "mcp"), i), "servers")),
  );
  const lists = Object.entries({ instructions, hooks, mcp });
  for (const named of [...lists.map(([key, items]) => namesOf(items, below(at, key))), servers]) {
    const names = once(named);
    if (!names.ok) return names;
  }
  const served =
    instructions.length > 0 ||
    hooks.some((hook) => hook.bindings.bindings.length > 0) ||
    servers.length > 0;
  return served ? document : refuse("EMPTY_EXTENSION", at);
}

// --- Instructions --------------------------------------------------------------------------------

// The factory reads the files, so a package without one of them fails when Pi loads it.
function serveInstructions(pi, { root, plugin, instructions }) {
  const texts = instructions.map(({ path }) => trimmed(readText(new URL(path, root))));
  const text = texts.filter((each) => each !== "").join("\n\n");
  if (text === "") return;
  const section = sectionOf(plugin);
  const block = `<${section}>\n${text}\n</${section}>`;
  pi.on("before_agent_start", ({ systemPrompt, systemPromptOptions: options }, ctx) => {
    if (sessionOf(ctx).child) return undefined;
    // Pi renders no section beside a prompt that an earlier extension has put in place of its own.
    if (options.forceSystemPrompt !== undefined) {
      return systemPrompt.includes(block)
        ? undefined
        : { systemPrompt: `${systemPrompt}\n\n${block}` };
    }
    // Other packages can have a plugin of this name, or this same plugin.
    const held = options.sections[section];
    if (held === undefined) options.sections[section] = text;
    else if (!`\n\n${held}\n\n`.includes(`\n\n${text}\n\n`)) {
      options.sections[section] = `${held}\n\n${text}`;
    }
    return undefined;
  });
}

// A byte order mark is no part of the text.
const readText = (url) => new TextDecoder("utf-8", { fatal: true }).decode(readFileSync(url));

// The contract names these four characters, because each language has its own list of white space.
const trimmed = (text) => text.replace(/^[ \t\r\n]+/, "").replace(/[ \t\r\n]+$/, "");

// Pi takes only lower-case letters, digits, `_`, and `-` in the name of a section. Each other
// character of a plugin and `_` becomes its code, so two plugins never have the same section.
function sectionOf(plugin) {
  const code = (character) => `_${character.charCodeAt(0).toString(16)}_`;
  return `xchg-${plugin.replace(/[^a-z0-9-]/g, code)}`;
}

// --- MCP servers ---------------------------------------------------------------------------------

// Pi starts the servers and gives their tools to the model. The start of a session says where it
// works, so a server is registered then and not in the factory. Pi refuses a name that another
// package has, and that costs the session one server and no more.
function serveServers(pi, { root, plugin, mcp }) {
  const servers = mcp.flatMap((file) => file.servers);
  if (servers.length === 0) return;
  const own = resolve(fileURLToPath(root));
  pi.on("session_start", (_, ctx) => {
    for (const server of servers) {
      try {
        pi.registerMcpServer(server.name, configOf(server, own, ctx.cwd));
      } catch (cause) {
        tell(ctx, `MCP server "${server.name}" of plugin "${plugin}" does not start: ${cause}`);
      }
    }
  });
}

// The server in the form of an entry in `mcp.json` of Pi.
function configOf(server, root, cwd) {
  const given = { ...process.env, CLAUDE_PROJECT_DIR: cwd, [NEUTRAL_NAME]: root };
  const filled = (kind, what) => {
    const legal = whole(FILLED[kind]);
    return (text) => {
      const result = withVariables(text, given);
      // The message has no value, because that can be a secret.
      if (!legal.test(result)) throw new Error(`its ${what} is illegal with the variables in place`);
      return result;
    };
  };
  switch (server.type) {
    case "STDIO":
      return {
        command: filled("Program", "program")(server.command),
        args: server.args.map(filled("Argument", "argument")),
        env: literals({
          ...variablesOf(root, cwd),
          ...mapped(server.env, filled("EnvValue", "environment")),
        }),
        ...directoryOf(server.cwd, root),
      };
    case "HTTP":
      return {
        url: filled("Url", "URL")(server.url),
        headers: literals(mapped(server.headers, filled("HeaderValue", "header"))),
      };
    default:
      throw impossible(server.type);
  }
}

const NAMES = /\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^{}]*))?\}/g;

// Claude replaces each variable once, and takes the text after `:-` only for one that is not set. One
// without a value and without such a text stays as it is.
const withVariables = (text, given) =>
  text.replace(NAMES, (whole, name, other) =>
    Object.hasOwn(given, name) ? given[name] : (other ?? whole),
  );

// Without a stated directory, Pi starts the server in the one of the session.
function directoryOf(cwd, root) {
  switch (cwd.type) {
    case "UNSTATED":
      return {};
    case "PLUGIN_ROOT":
      return { cwd: root };
    case "INSIDE":
      return { cwd: join(root, cwd.path) };
    default:
      throw impossible(cwd.type);
  }
}

const mapped = (texts, change) =>
  Object.fromEntries([...texts].map(([name, text]) => [name, change(text)]));

// Pi puts a variable in place of `$NAME` and `${NAME}` in these values, and runs one that starts with
// `!` as a shell command. `$$` and `$!` are its escapes.
const literals = (values) =>
  mapped(Object.entries(values), (text) => text.replaceAll("$", "$$$$").replace(/^!/, "$$!"));

// --- Hooks: the events of Pi as calls of a hook --------------------------------------------------

// The type of the messages that this file adds to a session. Each copy of the file uses the same
// ones, so every plugin counts the continuations of all.
const CONTEXT_MESSAGE = "xchg-hook-context";
const STOP_MESSAGE = "xchg-hook-stop";

const impossible = (value) => new TypeError(`no case for ${JSON.stringify(value)}`);

// What the payloads need to know of a session. Pi replaces a context, so nothing keeps one.
function sessionOf(ctx) {
  const manager = ctx.sessionManager;
  const file = manager.getSessionFile();
  return {
    id: manager.getSessionId(),
    // A session that Pi does not save has no file.
    file: typeof file === "string" ? file : "",
    cwd: ctx.cwd,
    child: isChild(file, manager.getHeader()?.parentSession),
    // All that the session holds, also on a branch that the user left.
    saved: manager.getEntries(),
    // The path from the first entry to the one where the session is.
    branch: manager.getBranch(),
  };
}

// The sessions of a subagent are in a directory with the name of the parent's file. A fork also
// states a parent, and its file is next to it.
function isChild(file, parent) {
  if (process.env.PI_SUBAGENT_CHILD === "1") return true;
  const suffix = ".jsonl";
  return (
    typeof file === "string" &&
    typeof parent === "string" &&
    parent.endsWith(suffix) &&
    file.startsWith(parent.slice(0, -suffix.length) + sep)
  );
}

// The calls of a hook that an event of Pi makes, each with its payload in the form of Claude Code,
// or with the cause why a call of a tool has none. In a child only the calls before a tool remain.
export function payloadsFor(event, session) {
  const call = (kind, name, fields, match = {}) => ({
    type: "PAYLOAD",
    kind,
    ...match,
    payload: {
      session_id: session.id,
      transcript_path: session.file,
      cwd: session.cwd,
      hook_event_name: name,
      ...fields,
    },
  });
  const start = (source) => [
    call("SESSION_START", "SessionStart", { source: source.toLowerCase() }, { source }),
  ];
  if (event.type === "tool_call") {
    const fields = { tool_use_id: event.toolCallId };
    const read = toolInputs(event, session.cwd);
    switch (read.type) {
      case "INPUTS":
        return read.inputs.map((input) =>
          call(
            "PRE_TOOL",
            "PreToolUse",
            { tool_name: read.name, tool_input: input, ...fields },
            { tool: read.tool },
          ),
        );
      case "NO_INPUT":
        return [{ type: "NO_PAYLOAD", kind: "PRE_TOOL", tool: read.tool, cause: read.cause }];
      case "OTHER_TOOL":
        return [];
      default:
        throw impossible(read.type);
    }
  }
  if (session.child) return [];
  switch (event.type) {
    case "session_start":
      switch (event.reason) {
        case "startup":
          // Pi reports a session that its command line resumes as a startup too. A session stays
          // the same one when the user goes back to a point before its first message.
          return start(holdsMessage(session.saved) ? "RESUME" : "STARTUP");
        case "resume":
          return start("RESUME");
        case "new":
          return start("CLEAR");
        case "fork":
          return start("FORK");
        case "reload":
          // The session and its context stay.
          return [];
        default:
          throw impossible(event.reason);
      }
    case "session_compact":
      return start("COMPACT");
    case "input":
      return event.source === "extension"
        ? []
        : [call("PROMPT_SUBMIT", "UserPromptSubmit", { prompt: event.text })];
    case "agent_before_settle":
      switch (event.outcome) {
        case "completed":
          return [
            call("STOP", "Stop", {
              stop_hook_active: continuations(session.branch).active,
              ...lastAnswer(session.branch),
            }),
          ];
        case "aborted":
        case "error":
          return [];
        default:
          throw impossible(event.outcome);
      }
    default:
      throw impossible(event.type);
  }
}

const holdsMessage = (entries) => entries.some(({ type }) => type === "message");

// What a call of Pi's own tools does, by the names of Claude Code. No hook matches another tool.
// Pi refuses most calls without an input here itself. A guard does not rely on that.
function toolInputs({ toolName, input }, cwd) {
  const inputs = (tool, name, list) => ({ type: "INPUTS", tool, name, inputs: list });
  const none = (tool, cause) => ({ type: "NO_INPUT", tool, cause });
  const unreadable = (tool, what) => none(tool, { type: "TOOL_CALL_UNREADABLE", what });
  switch (toolName) {
    case "write": {
      if (!isFilled(input.path)) return unreadable("FILE_EDIT", "write has no path");
      if (!isText(input.content)) return unreadable("FILE_EDIT", "write has no content");
      const place = placeOf(input.path, cwd);
      return place.type === "PLACE"
        ? inputs("FILE_EDIT", "Write", [{ file_path: place.path, content: input.content }])
        : none("FILE_EDIT", place);
    }
    case "edit": {
      if (!isFilled(input.path)) return unreadable("FILE_EDIT", "edit has no path");
      const { edits } = input;
      if (!Array.isArray(edits) || edits.length === 0) {
        return unreadable("FILE_EDIT", "edit has no item");
      }
      if (!edits.every((item) => isObject(item) && isText(item.oldText) && isText(item.newText))) {
        return unreadable("FILE_EDIT", "an item of edit has no old or new text");
      }
      const place = editedPlace(input.path, cwd);
      if (place.type !== "PLACE") return none("FILE_EDIT", place);
      const each = ({ oldText, newText }) => ({
        file_path: place.path,
        old_string: oldText,
        new_string: newText,
      });
      return inputs("FILE_EDIT", "Edit", edits.map(each));
    }
    case "bash": {
      const { command, timeout } = input;
      if (!isFilled(command)) return unreadable("SHELL", "bash has no command");
      if (timeout === undefined) return inputs("SHELL", "Bash", [{ command }]);
      if (!Number.isFinite(timeout)) return unreadable("SHELL", "the timeout of bash is no number");
      // Pi counts in seconds, and Claude Code in milliseconds.
      return inputs("SHELL", "Bash", [{ command, timeout: timeout * 1000 }]);
    }
    default:
      return { type: "OTHER_TOOL" };
  }
}

const isFilled = (value) => isText(value) && value !== "";

// --- Hooks: the file of a call, as Pi 1.12.0 finds it --------------------------------------------

// The place that Pi gives a path, which is the one that `write` writes to.
function placeOf(path, cwd) {
  if (path === "~" || path.startsWith("~/")) {
    return { type: "PLACE", path: resolve(join(homedir(), path.slice(2))) };
  }
  if (!isFileUrl(path)) return { type: "PLACE", path: resolve(cwd, path) };
  try {
    return { type: "PLACE", path: resolve(fileURLToPath(path)) };
  } catch (cause) {
    return { type: "FILE_URL_UNREADABLE", cause };
  }
}

// The file that `edit` changes: the first spelling of the path that names an entry. Without one Pi
// fails, unless an entry appears until it looks. Then it can take a spelling that no hook saw.
function editedPlace(path, cwd) {
  const places = new Set();
  for (const spelling of spellings(path)) {
    const place = placeOf(spelling, cwd);
    if (place.type !== "PLACE") return place;
    places.add(place.path);
  }
  const [written, ...others] = places;
  const found = others.length === 0 ? written : [written, ...others].find(mayExist);
  return found === undefined ? { type: "FILE_PATH_UNCERTAIN" } : { type: "PLACE", path: found };
}

function mayExist(path) {
  try {
    lstatSync(path);
    return true;
  } catch (error) {
    // At each other error Pi stops at this spelling too.
    return error.code !== "ENOENT";
  }
}

const isFileUrl = (path) => /^file:\/\//.test(path);
const spellings = (path) => (isFileUrl(path) ? urlForms(path) : forms(path));

const UNICODE_SPACES = /[\u00a0\u2000-\u200a\u202f\u205f\u3000]/g;
const forms = (name) => [...variants(name), ...variants(name.replace(UNICODE_SPACES, " "))];

// The name as written, and how macOS spells it: a narrow space before AM or PM, accents apart
// from their letters, and a curly apostrophe.
function variants(name) {
  const apart = name.normalize("NFD");
  const curly = (each) => each.replaceAll("'", "\u2019");
  const narrow = name.replace(/ (AM|PM)\./gi, "\u202f$1.");
  return [name, narrow, apart, curly(name), curly(apart)];
}

// The forms of a URL vary each decoded segment of its path in the same way.
function urlForms(href) {
  let url;
  let segments;
  try {
    url = new URL(href);
    segments = url.pathname.split("/").map((segment) => forms(decodeURIComponent(segment)));
  } catch {
    // Pi tries no other spelling then, and `placeOf` says whether this one has a place.
    return [href];
  }
  const varied = segments[0].map((_, form) => {
    if (segments.every((segment) => segment[form] === segment[0])) return href;
    const other = new URL(url);
    const encoded = (segment) => encodeURIComponent(segment[form]).replace(/%3A/gi, ":");
    other.pathname = segments.map(encoded).join("/");
    return other.href;
  });
  return [href, ...varied];
}

// Makes the call name the file that the hooks see. Otherwise an entry that appears before Pi looks
// could give the call another file.
function pinPath(hooks, { toolName, input }, cwd) {
  if (toolName !== "edit" || !hooks.some(({ tool }) => tool === "FILE_EDIT")) return;
  if (!isFilled(input.path)) return;
  const place = editedPlace(input.path, cwd);
  const written = placeOf(input.path, cwd);
  if (place.type === "PLACE" && place.path !== written.path) input.path = place.path;
}

// Whether a stop hook made the model continue since the last prompt, and how often in a row
// without a tool call. The messages that several plugins add at one stop are one continuation.
function continuations(entries) {
  let active = false;
  let inARow = 0;
  let counts = true;
  let answered = true;
  for (const entry of entries.toReversed()) {
    if (entry.type === "custom_message" && entry.customType === STOP_MESSAGE) {
      active = true;
      if (counts && answered) inARow++;
      answered = false;
    } else if (entry.type === "message") {
      if (entry.message.role === "user") break;
      if (entry.message.role === "toolResult") counts = false;
      if (entry.message.role === "assistant") answered = true;
    }
  }
  return { active, inARow };
}

function lastAnswer(entries) {
  const last = entries.findLast(
    ({ type, message }) => type === "message" && message.role === "assistant",
  );
  if (last === undefined) return {};
  const texts = last.message.content.filter(({ type }) => type === "text");
  return { last_assistant_message: texts.map(({ text: part }) => part).join("") };
}

function selects(hook, call) {
  switch (call.kind) {
    case "SESSION_START":
      return startsOn(hook, call.source);
    case "PRE_TOOL":
      return hook.tool === call.tool;
    case "PROMPT_SUBMIT":
    case "STOP":
      return true;
    default:
      throw impossible(call.kind);
  }
}

function startsOn({ sources: stated }, source) {
  switch (stated.type) {
    case "EVERY":
      return true;
    case "ONLY":
      return stated.names.includes(source);
    default:
      throw impossible(stated.type);
  }
}

// --- Hooks: the process of a command -------------------------------------------------------------

export const MOST_OUTPUT = 2 ** 20;
// A longer delay makes the timer of Node fire at once.
const LONGEST_DELAY = 2 ** 31 - 1;
// The milliseconds from one look at the group of an ended command to the next one.
const BETWEEN_LOOKS = 500;

// The xchg contract states no default, so these are the ones of Claude Code.
function secondsOf({ event, timeout }) {
  switch (timeout.type) {
    case "SECONDS":
      return timeout.seconds;
    case "UNSTATED":
      return event === "PROMPT_SUBMIT" ? 30 : 600;
    default:
      throw impossible(timeout.type);
  }
}

// Each command that runs or has left a process in its group: who started it, and that group. A group
// outlives Node, so the end of Pi has to end it. The listener is there only while there is such a
// command, because Pi loads this file again for each session.
const live = new Set();

function keep(command) {
  if (live.size === 0) process.on("exit", killLive);
  live.add(command);
}

function release(command) {
  if (live.delete(command) && live.size === 0) process.off("exit", killLive);
}

function killLive() {
  for (const { group } of live) killGroup(group);
}

// Another session in the same process, as that of a subagent, keeps its commands.
function endCommandsOf(owner, reason) {
  const ends = endsWith(reason);
  for (const command of [...live]) {
    if (command.owner === owner && ends(command)) command.stop({ type: "SESSION_ENDED" });
  }
}

// Which commands end with a session. After a reload the session goes on and runs no hook of its
// start again. So what an ended command left, such as a server, then stays until Pi exits.
function endsWith(reason) {
  switch (reason) {
    case "quit":
    case "new":
    case "resume":
    case "fork":
      return () => true;
    case "reload":
      return (command) => command.runs();
    default:
      throw impossible(reason);
  }
}

// From when an interrupt counts for a hook. ENTRY also counts one that came before the hook. At a
// prompt that is the end of an older turn, and the prompt goes on to the next one. So it counts
// only from the START of the command, and the hook still decides.
function interruptCountsFrom(event) {
  switch (event) {
    case "PRE_TOOL":
    case "SESSION_START":
    case "STOP":
      return "ENTRY";
    case "PROMPT_SUBMIT":
      return "START";
    default:
      throw impossible(event);
  }
}

// What a process of the plugin finds in its environment, besides what Pi has.
const variablesOf = (root, cwd) => ({
  [NEUTRAL_NAME]: root,
  [ROOT_NAME]: root,
  CLAUDE_PLUGIN_ROOT: root,
  CLAUDE_PROJECT_DIR: cwd,
});

// Runs the command of a hook to its end, and says how it ended. It never rejects. The signal is
// that of the turn. Pi has none outside a turn, and then nothing interrupts the command.
export function runHook(
  hook,
  payload,
  { root, cwd, owner = root, signal: turn = new AbortController().signal },
) {
  return new Promise((done) => {
    if (turn.aborted && interruptCountsFrom(hook.event) === "ENTRY") {
      done({ type: "ABORTED", group: { type: "GONE" } });
      return;
    }
    let child;
    try {
      child = spawn("/bin/sh", ["-c", hook.command], {
        cwd,
        // A group of its own, so that the end of the time reaches each process in it.
        detached: true,
        env: {
          ...process.env,
          ...variablesOf(root, cwd),
        },
      });
    } catch (cause) {
      done({ type: "SYSTEM_ERROR", cause });
      return;
    }
    const output = { stdout: [], stderr: [] };
    let size = 0;
    let timer;
    let ended = false;
    const finish = (result) => {
      if (ended) return;
      ended = true;
      clearTimeout(timer);
      turn.removeEventListener("abort", interrupt);
      releaseEmpty();
      done(result);
    };
    const releaseEmpty = () => {
      if (ended && command.group.type === "EMPTY") release(command);
    };
    // The system can give the ID of an empty group to another program. So from the end of the shell
    // on this looks at the group, and after the first look that finds it empty it gets no signal.
    const watch = () => {
      if (isEmpty(command.group)) {
        command.group = { type: "EMPTY" };
        releaseEmpty();
      } else {
        setTimeout(watch, BETWEEN_LOOKS).unref();
      }
    };
    const stop = (result) => {
      const killed = killGroup(command.group);
      command.group = { type: "EMPTY" };
      releaseEmpty();
      if (ended) return;
      finish({ ...result, group: killed });
      // A process that left the group can hold these open.
      for (const stream of child.stdio ?? []) stream.destroy();
    };
    const interrupt = () => stop({ type: "ABORTED" });
    const group = child.pid === undefined ? { type: "EMPTY" } : { type: "LED", pid: child.pid };
    const command = { owner, stop, group, runs: () => !ended };
    child.on("error", (cause) => stop({ type: "SYSTEM_ERROR", cause }));
    // At the limit of open files (EMFILE, ENFILE) Node makes no stream, and only reports the error.
    if (child.stdio === undefined) return;
    keep(command);
    turn.addEventListener("abort", interrupt);
    child.on("exit", watch);
    for (const [name, chunks] of Object.entries(output)) {
      child[name].on("error", (cause) => stop({ type: "SYSTEM_ERROR", cause }));
      child[name].on("data", (chunk) => {
        size += chunk.length;
        if (size > MOST_OUTPUT) stop({ type: "TOO_MUCH_OUTPUT" });
        else chunks.push(chunk);
      });
    }
    child.on("close", (exit, signal) => {
      const stdout = Buffer.concat(output.stdout).toString();
      const stderr = Buffer.concat(output.stderr).toString();
      finish(
        signal === null
          ? { type: "RAN", exit, stdout, stderr }
          : { type: "SIGNALLED", signal, stderr },
      );
    });
    const seconds = secondsOf(hook);
    timer = setTimeout(
      () => stop({ type: "TIMED_OUT", seconds }),
      Math.min(seconds * 1000, LONGEST_DELAY),
    );
    // A command may end without reading its input. How it ends decides, and not this error.
    child.stdin.on("error", () => {});
    child.stdin.end(JSON.stringify(payload));
  });
}

// LED is a group that the shell of a command started. EMPTY has no process, never had one, or has
// got its kill.
function killGroup(group) {
  return signalGroup(group, "SIGKILL");
}

// The signal 0 reaches a group and does nothing to it.
function isEmpty(group) {
  return signalGroup(group, 0).type === "GONE";
}

function signalGroup(group, signal) {
  switch (group.type) {
    case "EMPTY":
      return { type: "GONE" };
    case "LED":
      try {
        process.kill(-group.pid, signal);
        return { type: "REACHED" };
      } catch (cause) {
        return cause.code === "ESRCH" ? { type: "GONE" } : { type: "NOT_REACHED", cause };
      }
    default:
      throw impossible(group.type);
  }
}

// --- Hooks: what a command says ------------------------------------------------------------------

// Standard output as Claude Code reads it: JSON only when it is one object and nothing else.
// OPENED is a text for Claude Code although it starts as JSON.
function readOutput(stdout) {
  const shown = stdout.trim();
  if (shown === "") return { type: "EMPTY" };
  if (!shown.startsWith("{")) return { type: "TEXT", text: shown };
  const whole = parseLine(shown);
  if (whole.type === "JSON") return { type: "OBJECT", value: whole.value };
  const cause = { type: "NOT_ONE_OBJECT", cause: whole.cause };
  if (!shown.endsWith("}")) return { type: "OPENED", text: shown, cause };
  const lines = shown
    .split("\n")
    .filter((each) => each.trim() !== "")
    .map(parseLine);
  // Lines of JSON are a log, unless one of them is meant as the answer.
  const logs = (each) => each.type === "JSON" && !answers(each.value);
  return { type: lines.length > 1 && lines.every(logs) ? "OPENED" : "BROKEN", text: shown, cause };
}

function parseLine(source) {
  try {
    return { type: "JSON", value: JSON.parse(source) };
  } catch (cause) {
    return { type: "NOT_JSON", cause };
  }
}

const ANSWERS = [
  ...["continue", "stopReason", "suppressOutput", "systemMessage", "terminalSequence"],
  ...["decision", "reason", "hookSpecificOutput"],
];
const isObject = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const answers = (value) => isObject(value) && ANSWERS.some((key) => Object.hasOwn(value, key));

const isText = (value) => typeof value === "string";
const among = (...names) => (value) => names.includes(value);
const COMMON = {
  continue: (value) => typeof value === "boolean",
  stopReason: isText,
  systemMessage: isText,
};
const BLOCKS = { decision: among("block"), reason: isText };

// The fields that this file serves for each event, and the values that are legal in them.
const ANSWER = {
  SESSION_START: { name: "SessionStart", top: COMMON, own: { additionalContext: isText } },
  PROMPT_SUBMIT: {
    name: "UserPromptSubmit",
    top: { ...COMMON, ...BLOCKS },
    own: { additionalContext: isText },
  },
  PRE_TOOL: {
    name: "PreToolUse",
    top: { ...COMMON, decision: among("approve", "block"), reason: isText },
    own: {
      additionalContext: isText,
      permissionDecision: among("allow", "deny", "ask", "defer"),
      permissionDecisionReason: isText,
      updatedInput: isObject,
    },
  },
  STOP: { name: "Stop", top: { ...COMMON, ...BLOCKS }, own: { additionalContext: isText } },
};

// Each served field that the object states, or the first one with an illegal value. An unknown
// field says nothing.
function readAnswer(kind, value) {
  const { name, top, own } = ANSWER[kind];
  const wrong = (field) => ({ type: "WRONG", cause: { type: "WRONG_FIELD", field } });
  const found = {};
  const take = (from, readers, prefix) => {
    for (const [key, isLegal] of Object.entries(readers)) {
      if (!Object.hasOwn(from, key)) continue;
      if (!isLegal(from[key])) return wrong(prefix + key);
      found[key] = from[key];
    }
    return { type: "FIELDS", fields: found };
  };
  const outer = take(value, top, "");
  if (outer.type === "WRONG" || !Object.hasOwn(value, "hookSpecificOutput")) return outer;
  const inner = value.hookSpecificOutput;
  if (!isObject(inner)) return wrong("hookSpecificOutput");
  if (inner.hookEventName !== name) return wrong("hookSpecificOutput.hookEventName");
  return take(inner, own, "hookSpecificOutput.");
}

// --- Hooks: what follows from the results --------------------------------------------------------

const label = ({ name, plugin }) => `Hook "${name}" of plugin "${plugin}"`;

// Claude Code saves a longer text in a file and passes on its path. This file saves nothing.
export const MOST_CHARACTERS = 10_000;

function capped(hook, source) {
  const characters = [...source.trim()];
  if (characters.length <= MOST_CHARACTERS) return characters.join("");
  const kept = characters.slice(0, MOST_CHARACTERS).join("");
  const counts = `${characters.length} characters, and the limit is ${MOST_CHARACTERS}`;
  return `${kept}\n[xchg cut this text. ${label(hook)} gave ${counts}.]`;
}

function describe(cause) {
  switch (cause.type) {
    case "SYSTEM_ERROR":
      return `the system could not run it (${cause.cause.message})`;
    case "SIGNALLED":
      return `the signal ${cause.signal} ended it${after(cause.stderr)}`;
    case "TIMED_OUT":
      return `it did not end within ${cause.seconds} s${survivors(cause.group)}`;
    case "SESSION_ENDED":
      return `the session ended while it ran${survivors(cause.group)}`;
    case "ABORTED":
      return `an interrupt came before it ended${survivors(cause.group)}`;
    case "TOOL_CALL_UNREADABLE":
      return `TOOL_CALL_UNREADABLE, ${cause.what}`;
    case "FILE_URL_UNREADABLE":
      return `FILE_URL_UNREADABLE, the path is no URL of a local file (${cause.cause.message})`;
    case "FILE_PATH_UNCERTAIN":
      return (
        "FILE_PATH_UNCERTAIN, this file does not exist yet under any spelling that Pi tries. " +
        "Create it first, and edit it in a later call, once you have the result of the first"
      );
    case "TOO_MUCH_OUTPUT":
      return `it wrote more than ${MOST_OUTPUT} bytes${survivors(cause.group)}`;
    case "FAILED_EXIT":
      return `it ended with the exit code ${cause.exit}${after(cause.stderr)}`;
    case "NOT_ONE_OBJECT":
      return `its output starts as JSON and is not one JSON object (${cause.cause.message})`;
    case "WRONG_FIELD":
      return `its output has no legal value in ${cause.field}`;
    default:
      throw impossible(cause.type);
  }
}

const after = (stderr) => (stderr.trim() === "" ? "" : `: ${stderr.trim()}`);

function survivors(group) {
  switch (group.type) {
    case "REACHED":
    case "GONE":
      return "";
    case "NOT_REACHED":
      return `, and its processes still run (${group.cause.message})`;
    default:
      throw impossible(group.type);
  }
}

// What one hook wants, as texts of these kinds: BLOCK is its own refusal, FAILED a failure,
// UNSERVED an answer that this file cannot follow, ASK a question to the user, END the end of the
// turn, CONTEXT a text for the model, and SHOW one for the user.
function wishes(kind, hook, result) {
  const wish = (type, source, absent) => ({
    type,
    text: capped(hook, source.trim() === "" ? absent : source),
  });
  const failed = (cause) => [wish("FAILED", `${label(hook)} failed: ${describe(cause)}`, "")];
  const refusal = (source) => wish("BLOCK", source, `${label(hook)} gave no reason.`);
  switch (result.type) {
    case "SYSTEM_ERROR":
    case "SIGNALLED":
    case "TIMED_OUT":
    case "TOO_MUCH_OUTPUT":
    case "SESSION_ENDED":
    case "ABORTED":
      return failed(result);
    case "NO_PAYLOAD":
      return failed(result.cause);
    case "RAN":
      break;
    default:
      throw impossible(result.type);
  }
  const { exit, stdout, stderr } = result;
  const output = readOutput(stdout);
  const refuses = exit === 2 && !(output.type === "EMPTY" && missesScript(kind, stderr));
  const plain = (source) => {
    if (refuses) return [refusal(stderr)];
    if (exit !== 0) return failed({ type: "FAILED_EXIT", exit, stderr });
    const reads = kind === "PROMPT_SUBMIT" || kind === "SESSION_START";
    return reads && source !== "" ? [wish("CONTEXT", source, "")] : [];
  };
  switch (output.type) {
    case "EMPTY":
      return plain("");
    case "TEXT":
      return plain(output.text);
    case "OPENED":
      // Before a tool a half answer can be a refusal, so it does not pass as a text.
      return kind === "PRE_TOOL" && !refuses ? failed(output.cause) : plain(output.text);
    case "BROKEN":
      return refuses ? [refusal(stderr)] : failed(output.cause);
    case "OBJECT":
      break;
    default:
      throw impossible(output.type);
  }
  const answer = readAnswer(kind, output.value);
  switch (answer.type) {
    case "WRONG":
      return refuses ? [refusal(stderr)] : failed(answer.cause);
    case "FIELDS": {
      // The fields alone decide, except that no field takes back the exit code 2.
      const wanted = wishesOfFields(hook, answer.fields, wish, refusal);
      return refuses && !wanted.some(({ type }) => type === "BLOCK")
        ? [refusal(stderr), ...wanted.filter(({ type }) => type !== "UNSERVED")]
        : wanted;
    }
    default:
      throw impossible(answer.type);
  }
}

// An interpreter that does not find its script also exits with 2. Claude Code takes that for a
// failure on these events, where a refusal would stop each prompt or never let the model stop.
function missesScript(kind, stderr) {
  switch (kind) {
    case "PROMPT_SUBMIT":
    case "STOP":
      return /no such file|can't open/i.test(stderr);
    case "SESSION_START":
    case "PRE_TOOL":
      return false;
    default:
      throw impossible(kind);
  }
}

function wishesOfFields(hook, fields, wish, refusal) {
  const wanted = [];
  const unserved = (what) =>
    wish("UNSERVED", `HOOK_OUTPUT_UNSUPPORTED: ${label(hook)} answered with ${what}.`, "");
  if (fields.decision === "block") wanted.push(refusal(fields.reason ?? ""));
  const reason = fields.permissionDecisionReason ?? "";
  const defers = fields.permissionDecision === "defer";
  if (Object.hasOwn(fields, "permissionDecision")) {
    switch (fields.permissionDecision) {
      case "deny":
        wanted.push(refusal(reason));
        break;
      case "defer":
        wanted.push(unserved("the decision defer, and Pi cannot resume a call"));
        break;
      case "ask":
        wanted.push(wish("ASK", reason, `${label(hook)} asks.`));
        break;
      case "allow":
        break;
      default:
        throw impossible(fields.permissionDecision);
    }
  }
  if (Object.hasOwn(fields, "updatedInput") && !defers) wanted.push(unserved("updatedInput"));
  if (fields.continue === false) {
    wanted.push(wish("END", fields.stopReason ?? "", `${label(hook)} ended the turn.`));
  }
  for (const [type, key] of [
    ["CONTEXT", "additionalContext"],
    ["SHOW", "systemMessage"],
  ]) {
    if (Object.hasOwn(fields, key) && fields[key].trim() !== "") {
      wanted.push(wish(type, fields[key], ""));
    }
  }
  return wanted;
}

const paragraphs = (...texts) => texts.flat().join("\n\n");

// The one outcome of an event from the results of all hooks of this plugin, in the order of the
// data file. So the hook that ends first decides nothing by that.
export function decide(kind, runs) {
  const all = { BLOCK: [], FAILED: [], UNSERVED: [], ASK: [], END: [], CONTEXT: [], SHOW: [] };
  for (const { hook, result } of runs) {
    for (const wanted of wishes(kind, hook, result)) all[wanted.type].push(wanted.text);
  }
  const { BLOCK, FAILED, UNSERVED, ASK, END, CONTEXT, SHOW } = all;
  const context = paragraphs(CONTEXT);
  const end = paragraphs(END);
  const shown = [...SHOW, ...FAILED];
  switch (kind) {
    case "PRE_TOOL": {
      // A hook that failed is a guard that did not decide, so the call does not run.
      const reasons = [...BLOCK, ...FAILED, ...UNSERVED];
      if (reasons.length > 0) {
        return { type: "BLOCK", reason: paragraphs(reasons, CONTEXT), end, shown: SHOW };
      }
      return ASK.length > 0
        ? { type: "ASK", question: paragraphs(ASK), context, end, shown: SHOW }
        : { type: "RUN", context, end, shown: SHOW };
    }
    case "PROMPT_SUBMIT":
      return BLOCK.length + END.length > 0
        ? { type: "REFUSE", shown: [...shown, ...BLOCK, ...END] }
        : { type: "ACCEPT", context, shown };
    case "SESSION_START":
      // Nothing can stop the start of a session.
      return { type: "START", context, shown: [...shown, ...BLOCK, ...END] };
    case "STOP":
      if (END.length > 0) return { type: "SETTLE", shown: [...shown, ...END] };
      return BLOCK.length + CONTEXT.length > 0
        ? { type: "CONTINUE", reason: paragraphs(BLOCK, CONTEXT), shown }
        : { type: "SETTLE", shown };
    default:
      throw impossible(kind);
  }
}

// --- Hooks: the handlers -------------------------------------------------------------------------

const MOST_CONTINUATIONS = 8;

// A context that Pi has replaced throws on each use. Standard error still works then.
function tell(ctx, message) {
  try {
    if (ctx.hasUI) {
      ctx.ui.notify(message, "warning");
      return;
    }
  } catch (cause) {
    console.error(`${message}\n(Pi did not show this: ${cause})`);
    return;
  }
  console.error(message);
}

// Shows the status of a hook while its command runs.
async function withStatus(ctx, hook, run) {
  switch (hook.status.type) {
    case "UNSTATED":
      return run();
    case "TEXT":
      ctx.ui.setStatus(hook.key, hook.status.text);
      try {
        return await run();
      } finally {
        ctx.ui.setStatus(hook.key, undefined);
      }
    default:
      throw impossible(hook.status.type);
  }
}

async function resultOf(ctx, hook, call, context) {
  switch (call.type) {
    case "PAYLOAD":
      return withStatus(ctx, hook, () => runHook(hook, call.payload, context));
    case "NO_PAYLOAD":
      return call;
    default:
      throw impossible(call.type);
  }
}

// The outcome of an event of Pi. The hooks of one call run together. The calls of one event,
// which are the items of an edit, come one after the other, up to the first that a hook blocks.
async function outcomeOf(kind, hooks, event, ctx, { root, owner }) {
  const session = sessionOf(ctx);
  if (kind === "PRE_TOOL") pinPath(hooks, event, session.cwd);
  const context = { root, cwd: session.cwd, owner, signal: ctx.signal };
  const runs = [];
  let outcome = decide(kind, runs);
  for (const call of payloadsFor(event, session)) {
    const selected = hooks.filter((hook) => selects(hook, call));
    const results = selected.map((hook) => resultOf(ctx, hook, call, context));
    for (const [i, result] of (await Promise.all(results)).entries()) {
      runs.push({ hook: selected[i], result });
    }
    outcome = decide(kind, runs);
    if (outcome.type === "BLOCK") break;
  }
  return outcome;
}

function serveHooks(pi, { root, plugin, hooks }) {
  const own = { root: resolve(fileURLToPath(root)), owner: Symbol(plugin) };
  const stated = hooks.flatMap(({ name, bindings: { bindings: items } }) =>
    items.map((item, i) => ({ ...item, plugin, name, key: `xchg/${plugin}/${name}/${i}` })),
  );
  const message = (customType, content, display) => ({ customType, content, display });

  // Registers a handler that never rejects: `broken` is what an error in it becomes.
  const handle = (type, act, broken) =>
    pi.on(type, async (event, ctx) => {
      try {
        return await act(event, ctx);
      } catch (cause) {
        return broken(ctx, `xchg could not serve ${type} for plugin "${plugin}": ${cause}`);
      }
    });
  // Registers a handler that gets the outcome of these hooks, unless there is none.
  const serve = (type, kind, selected, act, broken = tell) => {
    if (selected.length === 0) return;
    const decided = async (event, ctx) => {
      const outcome = await outcomeOf(kind, selected, event, ctx, own);
      for (const shown of outcome.shown) tell(ctx, shown);
      return act(outcome, event, ctx);
    };
    handle(type, decided, broken);
  };
  const of = (kind) => stated.filter(({ event }) => event === kind);

  const starts = of("SESSION_START");
  const starting = (sourcesOfEvent) =>
    starts.filter((hook) => sourcesOfEvent.some((source) => startsOn(hook, source)));
  const begin = ({ context }) => {
    if (context === "") return;
    // Without `triggerTurn: false`, a message while the model works would start another turn.
    pi.sendMessage(message(CONTEXT_MESSAGE, context, false), { triggerTurn: false });
  };
  const sourcesAtStart = SOURCES.filter((source) => source !== "COMPACT");
  serve("session_start", "SESSION_START", starting(sourcesAtStart), begin);
  serve("session_compact", "SESSION_START", starting(["COMPACT"]), begin);

  const prompts = of("PROMPT_SUBMIT");
  // The context of the prompt that Pi has accepted and not started yet.
  let waiting = "";
  serve("input", "PROMPT_SUBMIT", prompts, (outcome, event) => {
    waiting = "";
    switch (outcome.type) {
      case "REFUSE":
        return { action: "handled" };
      case "ACCEPT":
        if (event.streamingBehavior === undefined) {
          waiting = outcome.context;
        } else if (outcome.context !== "") {
          // Such a prompt joins a queue and starts nothing, so its context goes before it.
          pi.sendMessage(message(CONTEXT_MESSAGE, outcome.context, false), {
            deliverAs: event.streamingBehavior,
          });
        }
        return undefined;
      default:
        throw impossible(outcome.type);
    }
  });
  if (prompts.length > 0) {
    handle(
      "before_agent_start",
      ({ messageType }) => {
        if (messageType !== "user" || waiting === "") return undefined;
        const context = waiting;
        waiting = "";
        return { message: message(CONTEXT_MESSAGE, context, false) };
      },
      tell,
    );
  }

  const guards = of("PRE_TOOL");
  // What a call that runs still has to do with its result, by the ID of the call.
  const owed = new Map();
  const block = (reason) => ({ block: true, reason });
  const endTurn = (ctx, reason) => {
    tell(ctx, reason);
    ctx.abort();
  };
  serve(
    "tool_call",
    "PRE_TOOL",
    guards,
    async (outcome, event, ctx) => {
      // A model can use an ID again after a call that had no result.
      owed.delete(event.toolCallId);
      switch (outcome.type) {
        case "BLOCK":
          if (outcome.end !== "") {
            // Pi gives the model no reason for a call in a turn that ends, so the user gets it.
            tell(ctx, outcome.reason);
            endTurn(ctx, outcome.end);
          }
          return block(outcome.reason);
        case "ASK":
          if (!ctx.hasUI) {
            return block(`No user can answer here, so this call does not run. ${outcome.question}`);
          }
          if (!(await ctx.ui.confirm(`[plugin:${plugin}] Run this tool call?`, outcome.question))) {
            return block(`The user declined this call. ${outcome.question}`);
          }
          break;
        case "RUN":
          break;
        default:
          throw impossible(outcome.type);
      }
      if (outcome.context !== "" || outcome.end !== "") owed.set(event.toolCallId, outcome);
      return undefined;
    },
    (_ctx, reason) => block(reason),
  );
  if (guards.length > 0) {
    handle(
      "tool_result",
      (event, ctx) => {
        if (!owed.has(event.toolCallId)) return undefined;
        const { context, end } = owed.get(event.toolCallId);
        owed.delete(event.toolCallId);
        if (end !== "") endTurn(ctx, end);
        if (context === "") return undefined;
        const content = [...event.content, { type: "text", text: context }];
        // Pi drops the structured content of a result whose content changes alone.
        return event.structuredContent === undefined
          ? { content }
          : { content, structuredContent: event.structuredContent };
      },
      tell,
    );
  }

  serve("agent_before_settle", "STOP", of("STOP"), (outcome, event, ctx) => {
    switch (outcome.type) {
      case "SETTLE":
        return undefined;
      case "CONTINUE":
        if (continuations(ctx.sessionManager.getBranch()).inARow >= MOST_CONTINUATIONS) {
          const limit = `${MOST_CONTINUATIONS} times in a row`;
          tell(ctx, `Stop hooks made the model continue ${limit}, so xchg lets it stop now.`);
          return undefined;
        }
        return {
          entries: [
            ...event.entries,
            { type: "custom_message", ...message(STOP_MESSAGE, outcome.reason, true) },
          ],
          continue: true,
        };
      default:
        throw impossible(outcome.type);
    }
  });

  // Pi waits for no command of a session that it ends or replaces.
  if (stated.length > 0) {
    handle("session_shutdown", ({ reason }) => endCommandsOf(own.owner, reason), tell);
  }
}
