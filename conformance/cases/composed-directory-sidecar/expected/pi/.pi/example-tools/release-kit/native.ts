import { readFileSync } from 'node:fs';
import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';

const instructions = [
  "skills/context"
];

export default function (pi: ExtensionAPI) {
  pi.on('before_agent_start', (event) => ({
    systemPrompt: [event.systemPrompt, ...instructions.map(path =>
      readFileSync(new URL(path, import.meta.url), 'utf8').trim())].join('\n\n'),
  }));
}
