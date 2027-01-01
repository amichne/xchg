// Prints what the reader of extension.mjs says about each document of a file.
//
// Usage: node answers.mjs <a JSON list of documents, each as base64>
import { readFileSync } from "node:fs";

import { read } from "../../src/xchg/piruntime/extension.mjs";

const documents = JSON.parse(readFileSync(process.argv[2], "utf8"));
const answers = documents.map((document) => {
  const { value, ...answer } = read(Buffer.from(document, "base64"));
  return answer;
});
process.stdout.write(JSON.stringify(answers));
