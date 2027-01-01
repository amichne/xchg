// The reader of extension.mjs against the documents of conformance/pi-extension.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";

import { read } from "../../src/xchg/piruntime/extension.mjs";

const DOCUMENTS = new URL("../../conformance/pi-extension/", import.meta.url);
const bytes = (name) => readFileSync(new URL(name, DOCUMENTS));
const json = (name) => JSON.parse(bytes(name));
const files = (directory) =>
  readdirSync(new URL(directory, DOCUMENTS)).filter((name) => name !== "expected.json");
const document = (value) => new TextEncoder().encode(JSON.stringify(value));

// One spelling of a JSON value, with the fields of each object in order.
const stable = (value) =>
  JSON.stringify(value, (_, item) =>
    typeof item === "object" && item !== null && !Array.isArray(item)
      ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => (a < b ? -1 : 1)))
      : item,
  );

// The document that states a value of the reader.

function stated(value) {
  if (Array.isArray(value)) return value.map(stated);
  if (value instanceof Map) return Object.fromEntries(value);
  if (typeof value !== "object") return value;
  const entries = Object.entries(value).filter(([, field]) => field.type !== "UNSTATED");
  return Object.fromEntries(entries.map(([key, field]) => [key, plain(key, field)]));
}

function plain(key, field) {
  if (key === "timeout") return field.seconds;
  if (key === "status") return field.text;
  return stated(field);
}

const valid = files("valid");

test("every directory of documents has some", () => {
  assert.ok(valid.length > 0);
  for (const directory of ["invalid", "invalid-bytes"]) {
    assert.ok(files(directory).length > 0);
    const named = Object.keys(json(`${directory}/expected.json`));
    assert.deepEqual(files(directory).sort(), named.sort());
  }
});

for (const name of valid) {
  test(`accepts valid/${name} and keeps each value`, () => {
    const data = bytes(`valid/${name}`);
    const result = read(data);
    assert.ok(result.ok, JSON.stringify(result));
    const { root, ...value } = result.value;
    assert.equal(root.href, new URL("../../src/xchg/", import.meta.url).href);
    // A Python test shows that the codec of piextension.py gives each of these files back.
    assert.equal(stable(stated(value)), stable(JSON.parse(data)));
  });
}

for (const directory of ["invalid", "invalid-bytes"]) {
  for (const [name, expected] of Object.entries(json(`${directory}/expected.json`))) {
    test(`refuses ${directory}/${name}`, () => {
      assert.deepEqual(read(bytes(`${directory}/${name}`)), { ok: false, ...expected });
    });
  }
}

const bounds = json("bounds.json");

// The document with this many repeats of a bound's text, or with this many items.
function sized({ place, part, prefix, fill }, times) {
  const whole = json(bounds.document);
  const last = place.at(-1);
  const holder = place.slice(0, -1).reduce((value, step) => value[step], whole);
  const text = prefix + fill.repeat(times);
  switch (part) {
    case "TEXT":
      holder[last] = text;
      return { whole, place };
    case "KEY":
      holder[last] = { [text]: "1" };
      return { whole, place: [...place, text] };
    case "ITEMS":
      holder[last] = Array.isArray(holder[last])
        ? Array.from({ length: times }, (_, i) => item(holder[last][0], place, i))
        : Object.fromEntries(Array.from({ length: times }, (_, i) => [`A${i}`, "1"]));
      return { whole, place };
    default:
      throw new Error(`unknown part of a bound: ${part}`);
  }
}

function item(first, place, i) {
  if (typeof first !== "object" || !("name" in first)) return first;
  const named = { ...first, name: `n${i}` };
  // A name of a server occurs once in the document.
  return place.length === 1 && place[0] === "mcp" && i > 0 ? { ...named, servers: [] } : named;
}

const path = (place) =>
  place.reduce((at, step) => at + (typeof step === "number" ? `[${step}]` : `.${step}`), "$");

for (const bound of bounds.bounds) {
  test(`holds the bound ${JSON.stringify(bound)}`, () => {
    const { part, most, prefix, fill, reason } = bound;
    const times =
      part === "ITEMS"
        ? most
        : Math.floor((most - [...prefix].length) / [...fill].length);
    const longest = read(document(sized(bound, times).whole));
    assert.ok(longest.ok, JSON.stringify(longest));
    const past = sized(bound, times + 1);
    assert.deepEqual(read(document(past.whole)), { ok: false, reason, at: path(past.place) });
  });
}

test("one bound has text outside the basic plane, which has two UTF-16 units", () => {
  assert.ok(bounds.bounds.some(({ fill }) => fill.length > [...fill].length));
});

test("__proto__ stays a name of env and of headers", () => {
  const data = bytes(bounds.document)
    .toString()
    .replace(/"(env|headers)": \{/g, '"$1": {"__proto__": "kept",');
  const result = read(new TextEncoder().encode(data));
  assert.ok(result.ok, JSON.stringify(result));
  const [stdio, http] = result.value.mcp[0].servers;
  assert.equal(stdio.env.get("__proto__"), "kept");
  assert.equal(http.headers.get("__proto__"), "kept");
});
