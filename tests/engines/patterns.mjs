// Reads conformance/patterns.json with JavaScript's RegExp and prints what it answers.
//
// Usage: node patterns.mjs <patterns.json> <the regular expressions and limits of governs.py, as JSON>
import { readFileSync } from "node:fs";

const [path, grammar] = process.argv.slice(2);
const { portable: tokens, token, unbounded, variable, limits, longest } = JSON.parse(grammar);
const table = JSON.parse(readFileSync(path, "utf8"));
const portable = whole(tokens);

function whole(source) {
  return new RegExp(`^(?:${source})$`, "u");
}

function cost(pattern) {
  const found = [...pattern.matchAll(new RegExp(token, "gu"))];
  const repeats = found.flatMap((t) => [t[2], t[5]]).filter(Boolean);
  let outline = found.map((t) => (t[3] ? "(" : t[4] ? ")" : t[6] ? "|" : "")).join("");
  const bars = outline.split("|").length - 1;
  for (let before = ""; before !== outline; ) {
    before = outline;
    outline = outline.replace(/\([^()|]*\)/g, "");
  }
  return {
    "unbounded repeats": repeats.filter((r) => whole(unbounded).test(r)).length,
    "other variable quantifiers": repeats.filter((r) => whole(variable).test(r)).length,
    "groups with alternatives": outline.split("(").length - 1,
    "alternation bars": bars,
  };
}

// A runtime takes a leading `(?i)` as the `i` flag. The `u` flag is always on.
function compile(pattern) {
  const folded = pattern.startsWith("(?i)");
  return new RegExp(folded ? pattern.slice(4) : pattern, folded ? "iu" : "u");
}

function accepts(pattern) {
  if (!pattern || pattern.length > longest || !portable.test(pattern)) return false;
  if (Object.entries(cost(pattern)).some(([name, count]) => count > limits[name])) return false;
  try {
    compile(pattern);
    return true;
  } catch (error) {
    if (error instanceof SyntaxError) return false;
    throw error;
  }
}

const finds = (row) => (text) => compile(row.pattern).test(text);
const patterns = (rows) => rows.map((row) => row.pattern);

console.log(
  JSON.stringify({
    accepted: patterns(table.accepted).filter(accepts),
    found: table.accepted.flatMap((row) => row.found.filter(finds(row))),
    rejected: patterns(table.rejected).filter((pattern) => !accepts(pattern)),
    absent: table.accepted.flatMap((row) => row.absent.filter((text) => !finds(row)(text))),
  }),
);
