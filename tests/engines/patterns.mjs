// Reads conformance/patterns.json with JavaScript's RegExp and prints what it answers.
//
// Usage: node patterns.mjs <patterns.json> <the grammar text in governs.py> <the longest length>
import { readFileSync } from "node:fs";

const [path, grammar, longest] = process.argv.slice(2);
const table = JSON.parse(readFileSync(path, "utf8"));
const portable = new RegExp(`^(?:${grammar})$`, "u");

// A runtime takes a leading `(?i)` as the `i` flag. The `u` flag is always on.
function compile(pattern) {
  const folded = pattern.startsWith("(?i)");
  return new RegExp(folded ? pattern.slice(4) : pattern, folded ? "iu" : "u");
}

function accepts(pattern) {
  if (pattern.length > Number(longest) || !portable.test(pattern)) return false;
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
