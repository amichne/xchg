import { loadInstructions } from './hooks/load.mjs';

export const description = "Keep each plan short.";

export default async function (amp) {
  // Read required context before registering anything; a missing payload fails loading.
  const instructions = loadInstructions(new URL('.', import.meta.url), [
  "instructions/style.md"
]);
  for (const path of []) {
    await amp.registerSkill({ path });
  }
  amp.on('agent.start', () => instructions.length === 0 ? undefined : ({
    message: { content: instructions.join('\n\n'), display: false },
  }));
}
