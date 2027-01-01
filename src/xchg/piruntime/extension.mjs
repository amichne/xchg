// xchg Pi extension, runtime 1. xchg owns this file.
//
// It reads `plugin.json` next to itself, which says what one plugin gives to a Pi session. The
// contract of that file is "Data file of the Pi extension" in docs/evaluation.md of xchg, and
// `read` is its only reader here. This file has the same bytes in every package.
import { readFileSync } from "node:fs";

// The contract with the data file. The first line states the same number.
const RUNTIME = 1;

// The extension that Pi loads. An error here stops Pi before a request to the model.
export default function extension(_pi) {
  const result = read(readFileSync(new URL("plugin.json", import.meta.url)));
  if (!result.ok) throw new RefusedDataFile(result);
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

// A list whose items each have a name of their own.
const distinct = (reader) => (value, at) => {
  const result = list(DATA, reader)(value, at);
  if (!result.ok) return result;
  const names = once(namesOf(result.value, at));
  return names.ok ? result : names;
};

// --- Texts ---------------------------------------------------------------------------------------

const ROOT_NAME = "PLUGIN_ROOT";
const NEUTRAL_NAME = `XCHG_${ROOT_NAME}`;
const LINE = String.raw`[^\x00-\x1f\x7f-\x9f\u2028\u2029]+`;
const WITHOUT_NUL = String.raw`[^\x00]*`;
const WHOLE_DOTS = String.raw`\.{0,2}(?![^/])`;
const OCTET = "(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])";
const LABEL = "[A-Za-z0-9_](?:[A-Za-z0-9_-]*[A-Za-z0-9_])?";
const NUMBER = "(?:[0-9]+|0[xX][0-9A-Fa-f]*)(?![A-Za-z0-9_-])";
const HOST = String.raw`(?:${OCTET}(?:\.${OCTET}){3}|(?:${LABEL}\.)*(?!${NUMBER})${LABEL})`;
const PORT =
  "(?:6553[0-5]|655[0-2][0-9]|65[0-4][0-9]{2}|6[0-4][0-9]{3}|[1-5][0-9]{4}|[1-9][0-9]{0,3})";
const PCHARS = "A-Za-z0-9._~!$&'()*+,;=:@/-";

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
  Program: {
    pattern: String.raw`(?![\t\n\r ]*(?![^\x00]))[^\x00]+`,
    longest: 4096,
    reason: "INVALID_TEXT",
    reserved: [],
  },
  Argument: { pattern: WITHOUT_NUL, longest: 32768, reason: "INVALID_TEXT", reserved: [] },
  EnvName: {
    pattern: "[A-Za-z_][A-Za-z0-9_]*",
    longest: 256,
    reason: "INVALID_ENV",
    reserved: ["CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR", ROOT_NAME, NEUTRAL_NAME],
  },
  EnvValue: { pattern: WITHOUT_NUL, longest: 32768, reason: "INVALID_ENV", reserved: [] },
  HeaderName: {
    pattern: "[!#$%&'*+.^_`|~0-9A-Za-z-]+",
    longest: 256,
    reason: "INVALID_HEADER",
    reserved: ["CONNECTION", "CONTENT-LENGTH", "HOST", "TRANSFER-ENCODING"],
  },
  HeaderValue: {
    pattern: String.raw`[\t\x20-\x7e\x80-\xff]*`,
    longest: 8192,
    reason: "INVALID_HEADER",
    reserved: [],
  },
  Url: {
    pattern:
      String.raw`(?![^/]*//[^/:?#]{254})(?![!-~]*%(?![0-9A-Fa-f]{2}))` +
      String.raw`https?://${HOST}(?::${PORT})?(?:/[%${PCHARS}]*)?(?:\?[?%${PCHARS}]*)?`,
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
      name: entryName,
      command: text(TEXTS.Program),
      args: list(DATA, text(TEXTS.Argument)),
      env: pairs(TEXTS.EnvName, TEXTS.EnvValue),
    },
    { cwd },
  ),
  HTTP: record(DATA, { type: checked, name: entryName, url: text(TEXTS.Url), headers }),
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
    namesOf(file.servers, below(below(below(at, "mcp"), i), "servers")),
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
