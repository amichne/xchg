# Generate from a description

Use this page if a program of yours creates plugins for several hosts.
You write one JSON file, the IR, and xchg writes the tree of each host.

```sh
bin/xchg ingest  --from claude --source ./market > market.ir.json
bin/xchg project --to codex --ir market.ir.json --source ./market --out ./market-codex
```

`ingest` prints the IR of a marketplace that you already have. Use it as your first example.
`--source` is the directory that the paths in the IR start from.

## Choose how a plugin gets its files

| `source.type` | Use it when |
| --- | --- |
| `LOCAL` | The plugin has its own directory. |
| `COMPOSED` | The plugin is a list of files from different directories, such as skills that several plugins share. |
| `REMOTE` | The plugin is in another repository. Only its own host gets it. |

[`conformance/cases/composed-basic`](../conformance/cases/composed-basic) is a small complete example of `COMPOSED`.

A file in `files` of a `COMPOSED` plugin goes to every host. To give it to one host, add `"host": "amp"`, for example.
The other hosts do not get it, and a `DROPPED` finding says so.

## State each fact

The IR has no defaults for facts that change behavior. You must state:

- for a skill: `invocation` (`IMPLICIT`, `EXPLICIT_ONLY`, or `MODEL_ONLY`) and `governs`, which can be empty;
- for an agent: `description`, `tools`, `model`, `skills`, and `apps`.

```json
{"kind": "SKILL", "name": "deliver", "path": "skills/deliver", "invocation": "EXPLICIT_ONLY",
 "governs": [{"action": "COMMAND", "pattern": "\\bgit\\s+push\\b", "example": "git push -u origin topic"}]}
```

`governs` names the file edits (`EDIT`) and shell commands (`COMMAND`) that the skill has the procedure for.
`pattern` is a [portable regular expression](evaluation.md#portable-regular-expressions). `example` is one line that it must find.
xchg puts these facts in `skill.json` beside `SKILL.md`, so your own hooks can read them. No host uses that file.

A `HOOK_BINDINGS` component states hooks without a hook file. Claude, Codex, and Copilot each get their own hook
file for it. Pi gets them in the extension that xchg writes. Amp gets no file, and a `DROPPED` finding for each
component. A finding about one hook names the path and the binding, such as `hooks/guard.hooks.json:bindings[0]`.
[`conformance/cases/ir-hook-bindings`](../conformance/cases/ir-hook-bindings) is an example.

A session start hook can print the same text that an `INSTRUCTION` component holds. Amp runs no hook, so it needs the
component. On Pi, the extension would then give the model the text a second time. State that the hook delivers it:

```json
"extensions": {"pi": {"entrypoint": {"instructions": "FROM_HOOKS"}}}
```

The hooks that Pi runs must cover each of the five session sources. If they do not, xchg rejects the plugin with
`INVALID_EXTENSION`. [What the model gets](evaluation.md#what-the-pi-extension-does-with-an-instruction) then
differs in some points, such as what a hook that fails does.

## Put the Claude bundles on another branch

To keep the catalog on your default branch and the bundles out of it, publish the projected tree on a branch of
its own, and write a second catalog that points to it:

```sh
bin/xchg project --to claude --ir market.ir.json --source ./market --out ./bundles
bin/xchg project --to claude --ir market.ir.json --source ./market --out ./catalog \
  --bundles-url https://github.com/example/market.git --bundles-ref bundles
```

1. Commit all of `./bundles` at the root of the branch `bundles`.
2. Copy `./catalog/.claude-plugin/` to the default branch.

Write both from the same IR. An entry names the directory of its bundle, so a new plugin needs both.

## Say how a plugin looks in a list

`presentation` is optional. State only the values that you want to choose yourself:

```json
"presentation": {"displayName": "Release Notes", "category": "Developer Tools", "brandColor": "#1F6FEB",
                 "defaultPrompts": ["Draft the notes of this release."]}
```

`privacyPolicy` and `termsOfService` are links. Put the link to your website in `homepage` of the plugin.
Codex gets every value, and at most three prompts. Claude gets the name and the category, and Copilot the category.
A `DROPPED` finding names each value that a host does not get.

A skill can have a `presentation` too. Only Codex gets its values:

```json
"presentation": {"displayName": "Release Notes", "shortDescription": "Draft the notes of a release",
                 "defaultPrompt": "Use $release-notes to draft the notes."}
```

Write each value on one line with one space between words. The name has at most 64 characters, and each other
value at most 1024. xchg writes them to `agents/openai.yaml` of the skill, so you need no such file.

## Check your file

With [Pkl](https://pkl-lang.org) 0.32 or later, you can check a file without xchg:

```sh
pkl eval -p input=file:///absolute/path/market.ir.json schema/Check.pkl
```

| Document | Schema | Check |
| --- | --- | --- |
| IR | [`schema/Ir.pkl`](../schema/Ir.pkl) | `schema/Check.pkl` |
| `xchg-lock.json` | [`schema/Lock.pkl`](../schema/Lock.pkl) | `schema/CheckLock.pkl` |
| `skill.json` | [`schema/SkillFacts.pkl`](../schema/SkillFacts.pkl) | `schema/CheckSkillFacts.pkl` |

The schema version of the IR changes when its shape changes. xchg refuses a file with an earlier version.

## Get the same bytes each time

The same IR and files always give the same tree. xchg reads no clock and no Git state.
To record where a tree came from, state `provenance` in the IR. xchg copies it to `xchg-lock.json`.
