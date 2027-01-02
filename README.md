# xchg

Move agent plugin marketplaces between hosts. xchg ingests a native
marketplace into a host-neutral IR and projects that IR to any supported host. It
reports every value the target cannot hold.

| Host | Catalog | Plugin manifest, in the conventional directory |
| --- | --- | --- |
| `claude` | `.claude-plugin/marketplace.json` | `plugins/<name>/.claude-plugin/plugin.json` |
| `codex` | `.agents/plugins/marketplace.json` | `.agents/plugins/<name>/.codex-plugin/plugin.json` |
| `copilot` | `.github/plugin/marketplace.json` | `.github/plugin/<name>/plugin.json` |
| `amp` | `.amp/plugins/marketplace.json` | `.amp/plugins/<name>/index.js` (generated) and `package.json` |
| `pi` | `.pi/<marketplace>/marketplace.json` | `.pi/<marketplace>/<name>/package.json`, and `xchg/extension.mjs` with `xchg/plugin.json` for hooks and instructions |

A projection to another host puts each plugin in the conventional directory of the table. A
projection to the host that the marketplace came from keeps the directory that the author
chose, such as `agent-tools/` beside a Codex catalog in `.agents/plugins/`. Amp and Pi
catalogs name only directories below their own tree. An IR file with origin `amp` or `pi`
can state another directory; such a plugin goes to the conventional one, with a `DERIVED`
finding.

An IR plugin is either a directory (`LOCAL`), a host-native remote spec without components (`REMOTE`),
or `COMPOSED` from files anywhere under the marketplace root. A composed plugin
lets a producer reference shared primitives without first building a plugin
directory. See [`conformance/cases/composed-basic`](conformance/cases/composed-basic).

A `LOCAL` plugin may be in any directory below the marketplace root, with three limits:

- no part of its path is `.git`;
- it is not the directory of another plugin, and not inside one;
- it holds no file that the origin host keeps for the marketplace, such as the catalog or
  the lock.

Any other path rejects with `UNSAFE_PATH`, on ingest and in an IR file alike. In an IR file,
a kept directory can also overlap the conventional one of a `COMPOSED` plugin; that
projection rejects with `OUTPUT_CONFLICT`.

## Use

The command needs [uv](https://docs.astral.sh/uv/) and no other runtime
dependencies.

```sh
bin/xchg ingest  --from claude --source ./market > market.ir.json
bin/xchg check   --from claude --source ./market
bin/xchg project --to codex --ir market.ir.json --source ./market --out /tmp/codex
bin/xchg convert --from claude --to codex --source ./market --out /tmp/codex
```

`--out` must be a new directory outside the source. xchg builds the whole
tree beside it, then renames it into place atomically. It never replaces an
existing directory.

`project` and `convert` print one JSON outcome to stdout and exit 0:

```json
{"type": "PROJECTED", "from": "claude", "to": "codex", "plugins": 2, "files": 10,
 "out": "/tmp/codex", "findings": [
   {"plugin": "formatter", "code": "OMITTED", "subject": "source",
    "detail": "A claude remote source has no Codex equivalent"}]}
```

With `--host-version`, both also say what the record of live runs proves for the projected tree on one
version of the target host. A known regression rejects with `HOST_REGRESSED` and writes nothing:

```sh
bin/xchg convert --from claude --to codex --source ./market --out /tmp/codex \
  --host-version codex=0.180.0
```

The verdict is in the field `hosts`. `--require-validated` also rejects a tree that the record does not
verify, with `HOST_UNVERIFIED`. The shipped record has no rows yet, so each version is `UNVERIFIED`.
[Ask for a host version](docs/evaluation.md#ask-for-a-host-version) has the outcomes and the limits.

`check` proves that a tree is in normal form and writes nothing. It ingests the tree,
projects it to the same host in memory, ingests that projection, and requires an
identical IR. A difference rejects with `NOT_NORMAL` and names the first changed value.
A skill name that two plugins register is a finding:

```json
{"type": "CHECKED", "host": "amp", "marketplace": "workshop", "plugins": 2, "findings": [
  {"plugin": "", "code": "DUPLICATE_NAME", "subject": "plan",
   "detail": "Skill registered by craft and craft-lite"}]}
```

`check` also reads each hook file that a Claude, Codex, or Copilot tree registers. A value that
xchg does not model is an `UNREAD` finding. The same host gets it back unchanged, and a projection
to another of these hosts drops it:

```json
{"plugin": "notes", "code": "UNREAD",
 "subject": "hooks/session.hooks.json:SessionStart[2].hooks[0].additionalContextLimit",
 "detail": "UNMODELED EXTRA_FIELD: xchg does not model this part, so a projection to another host with hook files drops the entry"}
```

A build that allows no `UNREAD` finding refuses each hook outside the model in these files. `check`
exits 0 with findings, so the build must read them. A registered hook file that xchg cannot read as
its host's format rejects. `check` does not read hooks that a manifest holds inline or names in a
list on Claude and Copilot, or a `hooks` key of a catalog entry.

A rejection prints `{"type": "REJECTED", "code": ..., "message": ...}` to stderr and
exits 1, leaving no output behind. Usage errors exit 2.

Every JSON file that xchg reads must hold only finite numbers. `NaN`, `Infinity`, and a
number too large for a double reject with `NON_FINITE_NUMBER` and name the file. So do a
string with half of a surrogate pair, such as `"\ud800"` (`LONE_SURROGATE`), an object that
holds one name twice (`DUPLICATE_FIELD`), and more than 100 levels of nested objects and
arrays (`NESTING_TOO_DEEP`). An IR file may hold 105, because the IR wraps a manifest's
values in five more levels. A Pkl check also refuses an object that holds one name twice
and a file that is not UTF-8. It does not check the surrogate pair or the depth. A file that
xchg must rewrite and that is not UTF-8 rejects with `NOT_UTF_8`.

## Locks

Every projection writes `xchg-lock.json` beside the host catalog. The lock
records each local plugin's directory, the SHA-256 of every file below it, and which
files are executable. It also carries the IR's `provenance`, a source digest and a
timestamp stated by the producer. xchg never invents either value.

Ingest checks a tree against its lock whenever one is present. Any added, removed,
or changed file, or a changed executable bit, rejects the ingest with
`LOCK_MISMATCH`. `verify` runs the same check and also requires a lock:

```sh
bin/xchg verify --from codex --source /tmp/codex
```

```json
{"type": "VERIFIED", "host": "codex", "marketplace": "example-tools", "plugins": 1}
```

A lock shows that the bytes match the projection. It does not show that a host
loads them.

## Findings

| Code | Meaning |
| --- | --- |
| `DERIVED` | A required target field, or a skill's `skill.json`, was synthesized, only the target registers a skill or another stored file, or an Amp or Pi catalog cannot name the plugin's directory |
| `DROPPED` | A value has no slot on the target, such as the skills that an agent preloads, or the target cannot hold a hook |
| `REFERENCE_ONLY` | The files are copied, but the target does not register them, or xchg carries a `skills` path unread |
| `OMITTED` | A whole plugin is absent |
| `REWRITTEN` | Payload bytes changed, such as a root variable, a skill's invocation policy, its `skill.json`, or the `skills` of an agent file, or a kept hook can do something else on the target |
| `UNSUPPORTED` | The target cannot apply a policy; the nearest one was written |
| `DUPLICATE_NAME` | `check` only: two plugins with components register a skill under the same name |
| `UNREAD` | `check` only: xchg does not model a value of a registered hook file |

Some hosts register a file only because of where it is. A Codex plugin that stores
`agents/reviewer.md` has no such agent, but Claude registers it. Each stored agent, command, or
MCP file that a projection turns on this way gets a `DERIVED` finding whose subject is the kind
and the path:

```json
{"plugin": "release-kit", "code": "DERIVED", "subject": "AGENT agents/reviewer.md",
 "detail": "The target registers this file because of its location, but the source has no AGENT component at this path"}
```

To keep such a file off, move or remove it in the source. xchg copies it either way.

A hook file is the exception, because a hook runs a command. Claude and Codex load `hooks/hooks.json`
when no manifest value replaces it, and so does Copilot with a legacy manifest, which may also have
the file at `hooks.json`. With an Agent Plugins manifest, Copilot loads
`com.github.copilot/hooks/hooks.json`. With version 1.1.0 of that manifest it also loads a root
`hooks.json`, which xchg does not model and rejects with `UNSUPPORTED_HOOKS`. A projection that would leave a stored hook file at such a
place, where the target loads it and the IR has no hook component, rejects with `STORED_HOOKS`.
`docs/evaluation.md` has the places of each host and the values that replace them.

An agent file for Copilot is the other exception. A projection lists the agent files of the IR in
`agents` of a legacy manifest, so Copilot registers those and no stored file. For a plugin without an
agent, an empty list turns off the stored files in `agents/`.
[Agents that Copilot registers](docs/evaluation.md#agents-that-copilot-registers) has the rule.

Between Claude, Codex, and Copilot a projection translates each registered hook file entry by entry.
The target file has the target's names for events, tools, and the plugin root. Each entry that the
target cannot hold is `DROPPED`. Each kept entry that can do something else there is `REWRITTEN`.
The subject is the file and the entry, and the detail names the reason or each difference:

```json
{"plugin": "review-kit", "code": "REWRITTEN", "subject": "hooks/hooks.json:SessionStart[0]",
 "detail": "SOURCES_WIDENED STARTUP to EVERY: the hook runs on every session source"}
```

When the target can hold no hook of a plugin, its manifest names no hook file. A hook file that
would be translated at its own path is then absent. It stays, without its hooks, when another
component or a path for the target names the file or a directory that holds it.
Copilot gets no `hooks.json`, and the source hook files stay in the plugin as files that it does not
register. Claude keeps the source files in the same way when a plugin has several, except one at
`hooks/hooks.json`, which Claude would load by its location. A registered hook file that xchg cannot
read as its host's format fails the projection, and `check` rejects it.
[Projected hook files](docs/evaluation.md#projected-hook-files) has the rules and the limits.

An IR can also state hooks itself, in a `HOOK_BINDINGS` component without a file. Claude, Codex, and
Copilot each get their own hook file for them, and the subject of a finding is then the path and the
binding, such as `hooks/guard.hooks.json:bindings[0]`. Amp gets no file, and a `DROPPED` finding
for each component. [Bindings in a projection](docs/evaluation.md#bindings-in-a-projection) has the rules.

Pi has no hook file. Its package gets an extension that xchg owns, which runs the hooks with the payload
of Claude Code and adds the instructions of the plugin to the system prompt. These differences
from the origin matter most, and a finding names each one:

- A hook before a tool that fails blocks the call on Pi.
- A hook that reads the camelCase payload of Copilot is `DROPPED`.
- The `pi-subagents` package can run a child in the process of the session. Such a child has the hooks of a
  plugin only when its agent belongs to that plugin. An agent of another plugin or package, such as the
  built-in `worker`, runs there without them.

A command of a hook needs the same programs on Pi as on its origin, such as `uv`.
[Hooks and instructions in a Pi package](docs/evaluation.md#hooks-and-instructions-in-a-pi-package) has the
rules.

A same-host projection of a native tree in normal form changes nothing, so it produces no
findings, with two exceptions.
Codex cannot apply `MODEL_ONLY`, so each `convert` to Codex and each `check` of a Codex tree
reports `UNSUPPORTED` for a skill whose `skill.json` states it. A `skills` manifest value that
xchg carries unread is reported as `REFERENCE_ONLY`.

A catalog entry comes back with exactly its own keys. An entry without a `description`, or a
Codex entry without a `policy`, stays without one, and an entry whose `description` differs
from the plugin manifest's keeps it. A key that xchg does not know, such as a `ref` in the
local `source` of a Codex entry, comes back on the same host and is reported as `DROPPED` on
every other one. Only a plugin from another host, or a composed one, gets a new entry that
xchg fills from the IR.

`DUPLICATE_NAME` covers only plugins whose components the IR lists. xchg does not fetch a
`REMOTE` plugin, so it cannot see the skill names inside one.

## Skill invocation

Each `SKILL` component states who may start the skill. A component of another kind
cannot hold the field.

```json
{"kind": "SKILL", "name": "review", "path": "skills/review", "invocation": "EXPLICIT_ONLY", "governs": []}
```

| `invocation` | Claude, Copilot, Amp, Pi: `SKILL.md` frontmatter | Codex: `agents/openai.yaml` |
| --- | --- | --- |
| `IMPLICIT`: the user or the model | neither key below, or its opposite value | no `policy`, or `allow_implicit_invocation: true` |
| `EXPLICIT_ONLY`: only the user | `disable-model-invocation: true` | `policy.allow_implicit_invocation: false` |
| `MODEL_ONLY`: only the model | `user-invocable: false` | none; written as `IMPLICIT` with an `UNSUPPORTED` finding |

Projection writes the policy where the target reads it. Ingest rejects a skill whose
policy is not certain:

| Code | Meaning |
| --- | --- |
| `CONFLICTING_POLICY` | `SKILL.md` and `agents/openai.yaml` are both present and disagree, or [`skill.json`](#skill-facts) disagrees with either |
| `UNINVOCABLE_SKILL` | The frontmatter stops both the user and the model |
| `UNDECIDABLE_POLICY` | xchg cannot read the file's YAML without a guess, such as a quoted boolean, a tab as indentation, or a quote or bracket that does not close on its line |

The two files must agree, so every host reads both. An `agents/openai.yaml` that xchg
cannot decide rejects the ingest from Claude, Copilot, Amp, and Pi as well as from Codex.

## Skill facts

Each `SKILL` component also states the actions it governs: the edits and commands that it
has the procedure for. `governs` is required and may be empty.

```json
{"kind": "SKILL", "name": "deliver", "path": "skills/deliver", "invocation": "IMPLICIT",
 "governs": [{"action": "EDIT", "pattern": "\\.kts?$", "example": "src/main/kotlin/Order.kt"}]}
```

No host has a field for these actions, so they travel in `skill.json`, beside `SKILL.md`.
The file states a skill's facts in one encoding for every host. All four keys are required,
and no other key is accepted.

```json
{"type": "SKILL_FACTS", "schemaVersion": 1, "invocation": "EXPLICIT_ONLY", "governs": [
  {"action": "COMMAND", "pattern": "\\bgit\\s+push\\b", "example": "git push -u origin topic"}]}
```

`pattern` is a regular expression, searched anywhere in the edited path (`EDIT`) or in the
shell command (`COMMAND`). `example` is one line of printable ASCII that the pattern finds.

Ingest reads the file on every host. A skill without one governs nothing. Projection copies
it, writes it when the IR states governed actions and the payload has no file, and rewrites
it when it disagrees with the IR. Codex cannot apply `MODEL_ONLY`, but `skill.json` keeps
it: a Codex tree that has the file ingests with the policy that the author stated.

A malformed file is rejected, and the message names the file:

| Code | Meaning |
| --- | --- |
| `INVALID_PATTERN` | The pattern is malformed, outside the [portable subset](docs/evaluation.md#portable-regular-expressions), or over one of its limits on repeats and alternatives |
| `EXAMPLE_MISMATCH` | The example is not one line of printable ASCII, has more than 256 characters, or is not found by the pattern |
| `UNSUPPORTED_SKILL_FACTS` | `type` or `schemaVersion` is not the one above |

## Preloaded skills

Each `AGENT` component states the skills that the agent starts with. `skills` is required and
may be empty. Each name is the name of a `SKILL` component of the same plugin, stated once.

```json
{"kind": "AGENT", "name": "critic", "path": "agents/critic.md",
 "description": "Find what a change misses.",
 "tools": {"type": "ONLY", "names": ["READ", "SEARCH"]},
 "model": {"type": "INHERIT"},
 "skills": ["review", "plan"],
 "apps": "HOST_DEFAULT"}
```

`description`, `tools`, `model`, and `apps` are required too. `apps` is `OFF` for an agent that uses no
app connector of its session. [Facts of an agent](docs/evaluation.md#facts-of-an-agent)
has their values, the tool names of each host, and each rejection and finding.

| Host | Where the list is | Projection |
| --- | --- | --- |
| Claude, Copilot | `skills` in the frontmatter of the agent file | The file states the list of the IR. A file with another list is `REWRITTEN` |
| Codex, Amp | xchg knows no field | Each agent with a list is `DROPPED`, with the names of its skills |
| Pi | `skills` in the child profile of an agent with a tool limit | The profile names each skill that it can, and one `UNSUPPORTED` finding says that the agent must read their texts itself. Each other skill is `DROPPED` with the reason. The prompt has no list, which is `DROPPED` too |

Ingest reads a block list with one plain name on each line, or a list in brackets on one line:

```yaml
skills:
  - review
  - plan
```

An agent file without the key preloads nothing. It rejects only when xchg cannot read its
frontmatter and the word `skills` is where a YAML reader could find a key. A list that the IR
cannot hold rejects, and the message names the file or the agent:

| Code | Meaning |
| --- | --- |
| `UNKNOWN_PRELOAD` | A name is no skill that the same plugin registers |
| `DUPLICATE_PRELOAD` | The list holds a name twice |
| `DUPLICATE_AGENT` | An IR file states two agents at one path, so one file would hold two lists |
| `UNDECIDABLE_PRELOAD` | `skills` has another form, such as `review, plan`, a quoted name, or a name that YAML reads as another type, such as `true`; or xchg cannot read the frontmatter around it without a guess |

A skill that Claude or Copilot does not register after a projection, because of its directory,
leaves the list with a `DROPPED` finding. An agent that the target does not register gets one for
its whole list.
[Preloaded skills](docs/evaluation.md#preloaded-skills) has the sources and the limits.

Codex registers no agent from a plugin. A projection to Codex writes each agent as the TOML file that
Codex reads in `$CODEX_HOME/agents/` or `.codex/agents/`, such as `agents/critic.toml` for
`agents/critic.md`, and a `REFERENCE_ONLY` finding says so. xchg does not install it. An agent without
instructions keeps its Markdown file, because Codex registers none.
[Agent files of Codex](docs/evaluation.md#agent-files-of-codex) has the rule.

## Contract

- [`schema/Ir.pkl`](schema/Ir.pkl) defines the IR. `schema/Check.pkl` validates an
  IR file: `pkl eval -p input=file:///abs/market.ir.json schema/Check.pkl`.
- [`schema/Lock.pkl`](schema/Lock.pkl) defines the lock. `schema/CheckLock.pkl`
  validates a lock file the same way.
- [`schema/SkillFacts.pkl`](schema/SkillFacts.pkl) defines `skill.json`.
  `schema/CheckSkillFacts.pkl` validates a file the same way.
- [`conformance/`](conformance) holds the executable specification. Each case has
  native input trees, plus either the golden IR, projections, and findings, or the
  code that its ingest (`"rejects"` in `case.json`), its `check` (`"checkRejects"`), or
  each listed projection (`"projectRejects"`) must reject with. There are also IR,
  lock, and `skill.json` documents, and a table of patterns, that every implementation
  must accept or reject.
- [`docs/evaluation.md`](docs/evaluation.md) explains the design, the decision to use
  Pkl, the gaps in v0, and the path to a Go implementation.

## Develop

```sh
bin/check   # uv sync, ruff format and lint, strict pyright, pytest
```

`bin/live` converts the cases of `conformance/live`, runs them on the real Claude, Codex, and Copilot
binaries with a fake model provider, and compares which hooks ran. It needs Node.js and about 1 GB:

```sh
export XCHG_LIVE_HOSTS=/path/for/the/binaries
bin/live --install   # the exact versions of conformance/live/versions.json, from npm
bin/live
```

To try another version of a host, name it. Only the sides of that host run:

```sh
bin/live --install --host codex=0.181.0
bin/live --host codex=0.181.0 --report report.json   # what ran, and what each host did
```

[Live runs](docs/evaluation.md#live-runs) says what this proves and what it does not.

The tests need Pkl 0.32 or later on `PATH`, or `PKL_BIN` set to its path. CI pins
0.33.0. One test needs Go; without it on `PATH` that test is skipped, except in CI. To
regenerate the goldens after an intended change, run
`XCHG_UPDATE_GOLDENS=1 uv run pytest -k golden`, then review the diff.

`bin/check` takes a compatible Python that `uv` finds. CI runs it on an exact upstream CPython for
each supported minor version; the matrix in [`ci.yml`](.github/workflows/ci.yml) states them. To run
it as CI does, name one of them, with a `uv` that is recent enough to offer it:

```sh
UV_PYTHON_PREFERENCE=only-managed UV_PYTHON=<version> bin/check
```
