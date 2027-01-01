import { readFileSync } from 'node:fs';

export const description = "Hooks of three components, which no file of the source states.";

export default async function (amp) {
  // Read required context before registering anything; a missing payload fails loading.
  const instructions = [
  "rules.md"
]
    .map(path => readFileSync(new URL(path, import.meta.url), 'utf8').trim());
  for (const path of []) {
    await amp.registerSkill({ path });
  }
  amp.on('agent.start', () => instructions.length === 0 ? undefined : ({
    message: { content: instructions.join('\n\n'), display: false },
  }));
}
