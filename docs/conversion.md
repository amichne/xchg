# What changes in a conversion

Read this page when a conversion reports a finding or xchg refuses your marketplace.
Each finding has a `code`, the `plugin`, the `subject` that it is about, and a `detail` in words.

## Decide what to do with a finding

| Code | What happened | What you do |
| --- | --- | --- |
| `OMITTED` | The plugin is not in the result. | Tell your users, or publish that plugin for the new host in another way. |
| `DROPPED` | The new host has no place for a value or a hook. | Decide if the plugin is still safe and useful without it. |
| `REFERENCE_ONLY` | The files are there, but the new host does not load them. | Register them yourself if the host permits it, or accept the loss. |
| `UNSUPPORTED` | The new host has no such rule, so xchg wrote the nearest one. | Check that the nearest rule is acceptable. |
| `REWRITTEN` | xchg changed a file, or a hook can behave in another way. | Read the detail. Test a hook that protects something. |
| `DERIVED` | The new host needs a value that you did not state, or it loads a file because of its location. | Check the value. Move or delete a file that must stay off. |
| `DUPLICATE_NAME` | Two plugins have a skill with the same name. On Pi, this can also be an agent. | Rename one of them. |
| `UNREAD` | `check` found a part of a hook file that xchg does not know. Another host will not get it. | Write the hook in a known form, or expect to lose it. |

Findings do not change the exit status. If a loss must stop your build, test `findings` in the build.

## Ask about one version of the host

`--host-version` says what earlier runs on the real host prove about the result:

```sh
bin/xchg convert --from claude --to codex --source ./market --out ./market-codex --host-version codex=0.180.0
```

| Verdict in `hosts` | Meaning | Result |
| --- | --- | --- |
| `VALIDATED` | Runs on this version cover the result. | The tree is written. |
| `UNVERIFIED` | Runs on this version do not cover all of it. | The tree is written, unless you add `--require-validated`. |
| `REGRESSED` | A run on this version failed. | Nothing is written. |

To ask about the version on your machine, use `codex=installed`. xchg then runs `codex --version`.
Claude and Copilot have the same form.

Runs cover hooks only, so a tree with a skill or an agent is never `VALIDATED`.
xchg gets the record of these runs from GitHub at most once a day, or once an hour for a version that it does not
know. It asks each time while a copy on your machine is unreadable. Without a network it takes the last copy, and the next command tries again. `hostRecord` in the output says which record answered and how old it is.

`bin/xchg hosts` lists each version in that record, with the result of each test case. It says nothing
about your result: only `--host-version` compares it with the cases. "Ask for a host version" in
[evaluation.md](evaluation.md) explains each result.

The record has no runs yet. Each version is `UNVERIFIED` today, and `--require-validated` always refuses.

## Skills

Every host gets every skill. xchg also keeps the rule about who can start a skill:

| You want | In `SKILL.md` | In `agents/openai.yaml` for Codex |
| --- | --- | --- |
| The user or the model starts it | Neither key | No `policy` |
| Only the user starts it | `disable-model-invocation: true` | `policy.allow_implicit_invocation: false` |
| Only the model starts it | `user-invocable: false` | Codex cannot do this. The user can start the skill too. |

If a skill has both files, they must agree.
No run has shown that Amp and Pi obey these two keys. Test a skill that only the user can start.

Codex can show another name, a short description and a first prompt for a skill, from `interface` in
`agents/openai.yaml`. Another host gets the file, and a `DROPPED` finding names what it does not show.

## Agents

| Host | Result |
| --- | --- |
| Claude, Copilot | The agent is registered with its tools and its preloaded skills. |
| Codex | Codex loads no agent from a plugin. xchg writes `agents/<name>.toml`. Copy it to `~/.codex/agents/`, or to `.codex/agents/` in a trusted project. The tool limit and the preloaded skills are lost. |
| Amp | The file is copied and not loaded. |
| Pi | The agent becomes a prompt that has every tool of the session. An agent with a tool limit also becomes a child profile for the `pi-subagents` package, which keeps the limit and names the preloaded skills. The agent must read their texts itself. The prompt loses that list. |

A model name is valid on one host only. On another host, the host chooses the model.

## Hooks

xchg translates hooks between Claude, Codex, and Copilot, and for Pi, one entry at a time.
An entry that the new host cannot run is `DROPPED`, such as a Copilot hook that reads the camelCase payload. These differences are the important ones:

- Copilot runs a `SessionStart` hook for every kind of session start, also if you selected only some.
- Copilot and Pi refuse a tool call when a hook before it exits with 1 or its command is missing.
- When such a hook takes longer than its timeout, Claude, Codex, and Copilot run the tool. Pi refuses the call.
- A hook for file edits can start for other tools on the new host, because the tool names differ.
- Codex runs no hook of a file that has another name beside `hooks` and `description`, such as `$schema` or `mcpServers`. Such hooks
  of a Codex plugin are `DROPPED`. When the file is `hooks/hooks.json` and no other hook file is left, Copilot would run it, so xchg refuses with `STORED_HOOKS`.
  Remove the other name to keep the hooks. If a Claude or Copilot plugin has hooks and servers in one file, give each its own file.
  xchg removes each other name for Codex, or refuses with `OUTPUT_CONFLICT` when the plugin needs it.

Amp does not run the hooks of a converted plugin. A `DROPPED` finding names each hook file that it does not
get. If xchg cannot write the file back exactly, Amp gets a copy that it does not load, and a `REFERENCE_ONLY` finding.

A finding about one hook names the file and the position of the hook, such as `hooks/hooks.json:bindings[0]`. For a
file that xchg cannot write back exactly, it names the event, such as `hooks/hooks.json:PreToolUse[0]`.

Pi has no hook file. The converted package has an extension from xchg that runs the hooks and adds the
instructions of the plugin to the system prompt. A producer can [let a hook deliver them](producers.md)
instead. On Pi, know these limits:

- A hook gets the payload of Claude Code.
- In a child of the `pi-subagents` package, only hooks before a tool run, and the instructions are absent.
  A child can run in the process of the session. It then has those hooks only when its agent belongs to
  the same plugin. The built-in `worker` runs there without them.
- A command needs the same programs as on its first host, such as `uv`.

`hooks/hooks.json` is a special place. Claude, Codex, and some Copilot plugins load it without a manifest entry.
If your source has a hook file there that its own host does not load, xchg refuses with `STORED_HOOKS` when the
new host would start to run it. Move or delete the file.

## MCP servers, commands, and other files

Claude, Codex, and Copilot load MCP servers from a plugin. On Pi, the extension from xchg starts them. On Amp, add the server to the
host configuration yourself.

Among Claude, Codex, and Copilot, xchg writes each server in the form that the new host starts. These things can change:

- **The directory.** A server that is a file of a Claude plugin starts in the directory of the plugin on Codex, and not
  in the directory where you work. Give such a server its work directory in another way.
- **The environment.** Codex passes a server only a few variables, such as `HOME` and `PATH`. If your server needs
  another one, name it: `"env": {"TOKEN": "${TOKEN}"}`. xchg then tells Codex to pass it.
- **A variable in an argument or a URL.** Codex replaces none, so a server with `${HOME}/notes` as an argument is not in the output.
  Copilot needs a complete URL before it replaces a variable. It gets `https://${HOST}/mcp`, and it does not get `${BASE}/mcp`,
  `https://a.example:${PORT}/mcp`, or `https://${HOST:-a.example}/mcp`.
- **A server that is off.** Claude has no field for it, so the server is not in the output for Claude.
- **Other fields**, such as a timeout or a list of permitted tools, are lost.

A server that cannot run as you wrote it is `DROPPED`, and the finding says why. The other servers of the file stay.

Pi does not get a server when it cannot start it as the first host does. A `DROPPED` finding then names the server and the
reason. The usual reasons are:

- A text of the server has a variable such as `${API_TOKEN}`. Add that server to the `mcp.json` of Pi.
  Only `"env": {"API_TOKEN": "${API_TOKEN}"}`, with the same name two times, is no problem, because Pi gives a server each
  variable that Pi has.
- A command or an argument has a `$NAME` that only one of the two hosts sets. State a value that is no secret in
  `env` of the server. Add a server with a secret to the `mcp.json` of Pi.
- The server uses the SSE transport.
- The name of the server has a character other than a letter, a digit, `_`, or `-`.
- The server of a Copilot plugin has a list of permitted `tools` other than `["*"]`.

From a Pi package, Claude, Codex, and Copilot get each server by the rules above. Pi gives a server all of its variables, and
Codex gives it only a few. The Codex file names each variable that the command or an argument reads as `$NAME`. A program that
reads another one needs its name in `env_vars`, so add it after the conversion.

A child of `pi-subagents` gets the tools that its agent lists. The built-in `worker` lists none of an MCP server.

Codex and Copilot take one MCP file. When `plugin.json` of Claude names a second one beside `.mcp.json`, their `.mcp.json` gets
the servers of both, and a finding says so. Copilot also finds `.github/mcp.json` when a plugin has no usable `.mcp.json`. On
Claude, Codex, and Pi the servers of that file start too. For Claude, remove a broken `.mcp.json` first. Servers that `plugin.json` states itself go to `.mcp.json` too, also for Pi.

Claude loads commands, and Pi gets each one as a prompt. To reach every host, write a skill in place of a command.

In a hook, xchg changes the plugin root variable for the new host, such as `${CLAUDE_PLUGIN_ROOT}` to `${PLUGIN_ROOT}`.

Each other file is copied without a change.

## Plugins in another repository

A catalog entry can name a repository in place of a directory. xchg does not download it.
The entry stays when you convert to the same host. For another host it is `OMITTED`.

## Fix a refused marketplace

| Code | Cause | Fix |
| --- | --- | --- |
| `OUTPUT_EXISTS` | The `--out` directory exists. | Name a new directory. |
| `LOCK_MISMATCH` | A file changed after xchg wrote the tree. | Convert again from the source. To keep the edit, delete `xchg-lock.json`. |
| `PI_RUNTIME_CHANGED`, `UNSUPPORTED_ENTRYPOINT` | Another version of xchg wrote the Amp or Pi package, or somebody changed it. | Convert again from the source with this version. |
| `NOT_NORMAL` | The host accepts the catalog, but xchg would write it in another way. | Change the value that the message names. |
| `UNKNOWN_PRELOAD` | An agent lists a skill that its own plugin does not have. | Add the skill to the plugin, or remove the name. |
| `DUPLICATE_PRELOAD` | An agent lists a skill twice. | Remove one. |
| `CONFLICTING_POLICY` | Two files of a skill disagree about who can start it. | Make them agree. |
| `UNINVOCABLE_SKILL` | Neither the user nor the model can start the skill. | Remove one of the two keys. |
| `UNDECIDABLE_...` | The text at the top of a file has a form that xchg cannot read without a guess. | Use the [plain form](#write-files-that-every-host-reads-the-same-way). |
| `STORED_HOOKS` | The new host would load a hook file that the source host ignores. In an IR document: the source host loads a hook file that no component names. | Move or delete the file, or add the component. |
| `STORED_SERVERS` | The new host would start an MCP file that the source host ignores. In an IR document: the source host starts an MCP file that no component names. | Move or delete the file, or add the component. |
| `UNSUPPORTED_SERVERS` | Claude does not install a plugin whose `mcpServers` is a path without `./`, or has a server with a wrong field, such as a `url` without a `type`. Or a server of a Copilot plugin has an international domain name that xchg cannot check. | Write the path as `./servers.json`. Correct the server that the message names. Write the domain name in small letters, or use another one. |
| `HOST_REGRESSED` | A run on the host version that you named failed. | Use another version of the host. |
| `HOST_UNVERIFIED` | You used `--require-validated`, and no runs cover the result. | Remove the option, and test the result in the host. |
| `UNSUPPORTED_HOOKS` | The plugin registers hooks in a form that xchg does not know, or that Claude refuses. | Name one hook file in the manifest. For Claude, start the path with `./` and end it with `.json`, and give each event of inline hooks a list. |
| `UNSAFE_PATH` | A plugin is outside the marketplace, inside another plugin, or in `.git`. Or an IR or a manifest puts a part of a plugin in `.git`. | Give each plugin its own directory in the marketplace, and give each file a place outside `.git`. |
| `MISSING_FILE` | The catalog or a manifest names a file that does not exist. | Add the file or correct the path. |
| `OUTPUT_CONFLICT` | Two parts need the same output file with different content. | Give each part its own file. |
| `NON_FINITE_NUMBER`, `LONE_SURROGATE`, `DUPLICATE_FIELD`, `NESTING_TOO_DEEP`, `NOT_UTF_8` | The file is not clean JSON or text. | Correct the file that the message names. |

## Write files that every host reads the same way

- Write each key at the top of `SKILL.md` and of an agent file on one line, as `key: value`.
- Put a value that contains a colon or `#` in double quotes, and close the quotes on the same line.
- Use spaces for indentation.
- Write `true` and `false` without quotes.
- Write a list with one plain name on each line, or in brackets on one line:

```yaml
skills:
  - review
  - plan
```
