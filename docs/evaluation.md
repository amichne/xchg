# Design and evidence

This page is for people who change xchg. It records the rules that each host module follows, the runs
that support them, and the gaps. To use xchg, read the [README](../README.md) and
[What changes in a conversion](conversion.md).

Projection is lossy, so **every loss must be explicit**. xchg reports each one as a finding.

## What v0 proves

| Claim | Evidence |
| --- | --- |
| Claude and Codex marketplaces ingest into one IR | `conformance/cases/*/expected/ir.json` |
| The IR projects to either host | Golden trees under `conformance/cases/*/expected/<host>/` |
| A same-host projection is lossless | `test_projecting_to_the_origin_host_round_trips` re-ingests to an identical IR, and reports only what the case states: a policy that the host cannot apply, or a `skills` value that xchg carries unread |
| A catalog entry comes back on its own host with exactly its keys | `test_each_key_of_a_catalog_entry_comes_back_or_is_rejected_by_name` leaves out each optional key and adds unknown ones, on every host; the `*-bare-entry`, `codex-source-keys`, and `pi-entry-keys` cases |
| Cross-host losses are reported | Golden `<host>.findings.json` per case |
| Python and the Pkl schema agree on the IR | `test_ir_contract.py`: both accept the valid documents and reject every document in `conformance/ir/invalid` |
| Python and the Pkl schema agree on `skill.json` and on its patterns | `test_skill_facts_contract.py`: both read every document in `conformance/skill-facts` and every row of `conformance/patterns.json` the same way |
| No pattern can hold an ingest | `test_pattern_cost.py`: patterns at every limit decode against 256 characters in a process with a time limit |
| xchg's own search answers like Python `re` for every part of the grammar | `test_pattern_grammar.py`: patterns made from the grammar text are searched in every ASCII character, and a part of the grammar that no pattern uses fails |
| JavaScript and Go search the portable patterns like Python and Pkl | `tests/engines`: JavaScript reads every row of `conformance/patterns.json` and of a generated table, and Go every accepted row |
| A skill's invocation policy survives every host pair, or the loss is a finding | `test_projection_writes_the_policy_in_the_target_encoding` over the `*-invocation` cases |
| Every set of policy files has one stated result on each host | `test_policy_table.py` compares the table in [What each host accepts](#what-each-host-accepts) with ingest |
| The actions a skill governs survive every host pair, with its policy | `test_a_projection_ingests_to_the_same_facts` over the `*-governs` cases |
| The skills that an agent preloads survive a projection, or the loss is a finding | `test_a_preload_survives_a_host_pair_or_a_finding_names_it` over every case and each target that the case lists. `test_the_cases_take_a_preload_from_each_host_that_states_one_to_every_host` holds the cases to each pair from Claude or Copilot to a host; no other ingest gives an agent |
| A projection ingests on its target | `test_the_projection_ingests_on_its_target` over every case and target |
| `check` accepts only a tree that its own host's projection gives back unchanged | Golden `check.json` per ingest case; the `claude-without-owner` case rejects with `NOT_NORMAL`, for its owner alone |
| `check` reports every registered hook entry that the hook model cannot read | `test_check_reports_exactly_the_entries_that_the_model_cannot_read` compares its findings with `parse` for every ingest case of Claude, Codex, and Copilot |
| A same-host projection keeps the plugin directory that the author chose | The `claude-authored-directory` and `codex-authored-directory` cases come back byte for byte; `test_places.py` covers every pair of hosts |
| The authored directory changes nothing for another host | `codex-authored-directory` projects to Claude and Copilot exactly like the same plugin in the conventional Codex directory |
| A stored file that only the target registers is a finding | `test_a_finding_names_each_component_that_only_the_target_registers` ingests the projection of every case on every host; `test_found_by_location.py` has one plugin for each host and kind that is found by location, like the `codex-stored-components` and `composed-stored-agent` cases |
| Copilot registers exactly the agents of the IR from a manifest that xchg writes | `test_copilot_agents.py`, by the rule that the runs of Copilot CLI gave; the `claude-listed-agents`, `composed-stored-agent`, and `codex-stored-components` cases |
| Output is never partial or replacing | CLI tests for existing, nested, symlinked, and missing-component inputs |
| Every projection is locked, and drift is rejected | `xchg-lock.json` in every golden tree; the `codex-lock-drift` case rejects with `LOCK_MISMATCH` |
| Provenance passes through unchanged | The `codex-locked` case carries `provenance` from its input lock to the IR and to both projections |
| Reprojecting a locked tree is byte-identical | `test_reprojecting_a_locked_projection_is_byte_identical` |

Slopsentral's published Copilot tree (5 plugins, 547 files) passed the same manual
round trip through `copilot`: no findings, every file JSON-equal, and `verify`
accepted the result.

A manual run on Slopsentral's published Codex tree also passed: five plugins and 534
files went through `convert --from codex --to codex` with no findings. Every
manifest came back JSON-equal to the original. It does not run in CI. After the
provenance slice, the same tree (now 545 files) also passed `verify`, and
reprojecting the locked output was byte-identical.

None of this shows that a host loads the output. `bin/live` shows it for the hooks of Claude,
Codex, Copilot, and Pi, and for the start of an MCP server of Claude, Codex, and Copilot: see
[Live runs](#live-runs). `claude plugin validate` and the discovery of skills and agents remain
separate evidence.

## Design

**Referential IR.** The IR names components by path inside each plugin directory. It
does not embed file bytes, and only a `HOOK_BINDINGS` component states its content. `origin` records
whose conventions those bytes follow, so a projection knows what to translate. For example, it rewrites
`${CLAUDE_PLUGIN_ROOT}` to `${PLUGIN_ROOT}` in hook files, and states [MCP servers](#mcp-servers) anew.

**Composed plugins.** A producer such as Slopsentral may have no plugin directory at
all. Its plugins reference shared primitives under `source/`. A plugin with source
`COMPOSED` gives each component a `source` path relative to the marketplace root, except a
`HOOK_BINDINGS` component, which has no file.
Its `files` list support files that are copied but not registered. Projection
copies each source to its `path`. Two sources may place the same path only with
identical bytes; otherwise projection rejects with `OUTPUT_CONFLICT`. The lock
records every placement under `sources`, so a projected file can be traced to its
authored origin. Ingest never produces a composed plugin: a projected tree is its
own source.

**Plugin directories.** The path of a `LOCAL` plugin is checked when a `Marketplace` is
built, which every ingest and the IR decoder do. The rule is about the origin host, because
only a projection to that host may write the plugin back at its own path. A path rejects
with `UNSAFE_PATH` when it is not relative and normalized, has a `.git` part, equals or is
inside the directory of another plugin, or is in the way of a file that the host keeps for
the marketplace: the catalog, the lock, and Pi's aggregate package. A plugin next to the
catalog is fine, and Codex, Copilot, Amp, and Pi conventionally put it there. `Ir.pkl` has
the same rule and the same table of files. One consequence: a catalog that lists two plugins
with one shared directory does not ingest.

`decide_place` in `hosts/base.py` is the only code that chooses where a plugin goes. It
returns a `Place`, and a host module writes plugin files through one. A test holds every
file of every case to the decided places and the host's own files.

- When the origin is the target and the plugin is `LOCAL`, the place is the authored path.
- In every other case it is the target's conventional directory, `layout.py`'s `plugins`
  and the plugin name. Another host's directories mean nothing to the target.
- Amp and Pi catalogs name a plugin by its path below the host's tree. Ingest therefore
  never gives them another path, but an IR file can. That plugin goes to the conventional
  directory with a `DERIVED` finding. A rejection would refuse a producer whose bytes follow
  the Amp or Pi conventions and whose sources are elsewhere, and only the directory is lost.
- A composed plugin of the same marketplace still goes to its conventional directory. If that
  overlaps an authored one, projection rejects with `OUTPUT_CONFLICT`.

Copilot's `metadata.pluginRoot` is part of the same choice. A Copilot-to-Copilot projection
keeps it, or its absence, and writes a bare source only for a plugin below it. A projection
from another host states `.github/plugin`.

**Component paths.** A component names a file or a directory. A projection that only
copies or references a directory keeps it. One that must read the component's text rejects
a directory with `INVALID_SHAPE`, for example a hook file that changes format or an agent
that becomes a Pi prompt. So does an instruction directory on Amp or Pi, because the
generated entrypoint reads each instruction as a file, unless a loader or a runtime reads
it instead. A component inside a path that its origin host owns, such as a Claude hook
file under `.claude-plugin/`, also rejects with `INVALID_SHAPE`, on every target.
Projection regenerates that directory and does not copy it, so the file would be lost.

**One file of two components.** The IR accepts two components that read one file, such as a skill at
`skills/review` and an agent at `skills/review/SKILL.md`. A projection that only copies the file keeps
both. One that must change it for the facts of a skill or an agent rejects with `OUTPUT_CONFLICT`,
because the writer does not know the other component. The header of an agent has no
`disable-model-invocation`, so a skill that only a person may start would let the model start it. A
translated hook file has no header at all, so an agent in it would get every tool. To keep the keys of
the skill would end only the first case. The rule has no exception for a kind: a skill is in its
`SKILL.md`, `agents/openai.yaml`, and `skill.json`, also when only the target registers it, an agent is
in its one file, and each other component is in its file or in every file of its directory.
`StatedFiles` in `hosts/base.py` is the only way to write such facts, and it holds the rule.

**What a host finds by location.** A host registers a component in one of two ways: its
manifest or entrypoint names the path, or the file is at a place where the host looks.
`location` in `discovery.py` is the only table of those places. Every ingest finds its
components through it, and a test compares the table with what each ingest finds in a plugin
that holds a file at, beside, and below every place.

| Host | Kind | Place |
| --- | --- | --- |
| Claude | `SKILL` | `skills/<name>/SKILL.md` |
| Claude | `AGENT` | `agents/*.md`, or those of them that `agents` in the manifest or the entry names. Claude also reads the subfolders, and a projection counts an agent there as registered |
| Claude | `COMMAND` | `commands/**/*.md` |
| Claude | `HOOKS` | `hooks/hooks.json`, also when the manifest names another hook file. Without a `plugin.json`, inline hooks in the entry replace it |
| Claude | `MCP` | `.mcp.json`, also when the manifest names another MCP file |
| Codex | `MCP` | `.mcp.json`, unless `mcpServers` in the manifest is an object or a path with `./` |
| Copilot, legacy manifest | `MCP` | the first usable one of `.mcp.json` and `.github/mcp.json`, also when the manifest names another MCP file |
| Codex, Copilot | `SKILL` | `<name>/SKILL.md` in the directory that the manifest names in `skills` |
| Copilot, legacy manifest | `AGENT` | `agents/*.md`, or what `agents` in the manifest names in place of them: files, or `*.md` in a directory. Only files with frontmatter, and one for each agent name |
| Copilot, Agent Plugins manifest | `AGENT` | `com.github.copilot/agents/*.md` |
| Codex | `HOOKS` | `hooks/hooks.json`, unless the manifest has `hooks` |
| Copilot, legacy manifest | `HOOKS` | `hooks.json` or `hooks/hooks.json`, unless the manifest has `hooks` |
| Copilot, Agent Plugins manifest | `HOOKS` | `com.github.copilot/hooks/hooks.json` |

Amp and Pi find nothing by location. The table states what xchg's ingest does. Runs of Codex and
Copilot confirm the rows for their hooks, see "Default places of hook files". Runs of Claude and Codex confirm the rows
for `MCP`, see [Default places of MCP files](#default-places-of-mcp-files). Runs of Copilot also confirm
the rows for its agents, see [Agents that Copilot registers](#agents-that-copilot-registers).
No native host has confirmed the other rows here.

Projection therefore can turn on a file that the origin only stored, such as an agent or an MCP
server. It asks the same table about the target manifest that it writes, and reports each such
file as `DERIVED`, with the kind and the path as the subject. The files are copied, because
the origin's author put them there, and they are not translated, because no component says
which format they have. Two kinds are exceptions. A hook file rejects, as
[Default places of hook files](#default-places-of-hook-files) says, and so does an MCP file that the origin does not start. A projection to Copilot turns on no stored agent file, as
[Agents that Copilot registers](#agents-that-copilot-registers) says. A component
that names a directory registers no file in it, so the files that the target finds there are
reported too. A stored skill has its own finding; see the invocation policy below.

**Shared fields plus host extensions.** Fields every host spells the same way are
first-class: name, version, description, author, homepage, repository, license,
keywords, and components. Everything else is kept verbatim under
`extensions.<host>.<section>`. A same-host projection restores those values. A
cross-host projection reports each one as `DROPPED`, unless an IR field already
holds the same value.

**No key of a catalog entry is lost or invented.** Every key of a native catalog entry, and
of its `source` object, is one of three: modeled by the IR, kept in the host's extension and
written back by a same-host projection, or rejected by name. A same-host projection adds no
key to an entry. The `entry_keys` of each host's `Convention` list the modeled keys, and
ingest and projection both read that list:

| Host | Modeled | Any other entry key | Any other key of a `source` object |
| --- | --- | --- | --- |
| Claude, Copilot | `name`, `source` | `extensions.<host>.entry` | Kept whole: every object is a `REMOTE` source |
| Codex | `name`, `source`; `source` and `path` in a local `source` | `extensions.codex.entry` | `extensions.codex.source`; a remote object is kept whole |
| Amp, Pi | `name`, `path` | `extensions.<host>.entry` | An object as `path` rejects with `INVALID_SHAPE` |

An entry is not a copy of the manifest. It may leave out a `description` that the manifest
has, or word it differently: the IR's `description` is the manifest's, and
`extensions.<host>.entry` holds what the entry says. For a `LOCAL` plugin of the target's own
host, an absent section says that the entry holds nothing more, so projection fills nothing. A
plugin from another host, or a composed one, has no entry yet, and projection fills a new one:
a description on Claude, the shared fields on Copilot, and a policy and a category on Codex.

The rule is about keys. Projection writes `name` and the location first, and it may spell the
same location in another way, such as `./plugins/kit/` as `./plugins/kit`. What a native host
does with an unknown key is unverified.

**Findings, not silence.** Each projection returns findings, and `check` adds its own. There are
eight codes:

| Code | Meaning |
| --- | --- |
| `DERIVED` | A required target field was synthesized, such as a Claude owner, a Codex interface, the description of a Pi prompt that xchg cannot read, or the policy of a skill that only the target registers; an agent file states the name of the agent as its description; only the target registers a stored file; or a skill's `skill.json` was written |
| `DROPPED` | A value has no slot on the target, such as the skills that an agent preloads on Codex or the model of another host, or the target cannot hold a hook |
| `REFERENCE_ONLY` | The files are in the output, but the target does not register them, such as the agent files that xchg writes for Codex; or, on the same host, a `skills` manifest value is copied and the skills under it are unread |
| `OMITTED` | A whole plugin is absent, such as a GitHub source on Codex |
| `REWRITTEN` | Payload bytes changed or gave way to hooks of the IR, such as a root variable, merged hook files, a skill's invocation policy, its `skill.json`, or the header of an agent file; or a hook that the target file holds can do something else there |
| `UNSUPPORTED` | The target cannot apply a policy, such as `MODEL_ONLY` on Codex, or `Grep` without `Glob` for an agent on Copilot; the nearest one was written |
| `DUPLICATE_NAME` | Two plugins register a skill under the same name, which only `check` reports; or an aggregate package of Pi has the agent or the skill of another plugin under the same name |
| `UNREAD` | xchg does not model a value of a registered hook file; only `check` reports it |

**One type per component kind.** Every component has a name and a path, and every kind but
`HOOK_BINDINGS` has a source in a composed plugin. Anything else is a fact of one kind and a required field on
that kind's type, in `Ir.pkl` and in `ir.py`. `SKILL` has two, `invocation` and `governs`, and an optional
`presentation`.
`AGENT` has five: `description`, `tools`, `model`, `skills`, and `apps`. A document that omits one, or that
gives one to another kind, does not decode. Schema version 2 introduced the facts of a skill,
version 3 the skills of an agent, version 4 its description, tools, and model, version 5 its
`apps`, version 6 the kind `HOOK_BINDINGS`, version 7 the `presentation` of a plugin, version 8 the
`host` of a support file, and version 9 the `presentation` of a skill. Documents of an earlier version are rejected, because a reader cannot know what they
left out.

**Hooks as a file or as bindings.** Two kinds hold hooks. `HOOKS` is a file in the form of the
origin host. `HOOK_BINDINGS` states the hooks in the IR itself. An ingest gives it for a hook file that
xchg can write back with the same bytes, as [Bindings from an ingest](#bindings-from-an-ingest) says, and for the
hooks that the extension of xchg runs on Pi:

| Field | Meaning |
| --- | --- |
| `name` | as for every kind |
| `path` | the file that a host gets when it has one hook file for each component |
| `bindings` | a whole `HOOK_BINDINGS` document of `schema/Hooks.pkl`, version 3; see [Hook bindings](#hook-bindings) |

A document that breaks one of these rules is rejected, and the Python types refuse the same values:

| Rule | Code |
| --- | --- |
| The component states at least one binding | `EMPTY_HOOKS` |
| No other component of the plugin has its path | `DUPLICATE_HOOKS` |
| No entry of `files` in a `COMPOSED` plugin has its path | `OUTPUT_CONFLICT` |
| The nested document has the type `HOOK_BINDINGS` and version 3 | `UNSUPPORTED_HOOK_BINDINGS` |
| The component has no `source`, in a `COMPOSED` plugin too, and no other unknown field | `UNKNOWN_FIELD` |

A projection writes the hooks for its target, as
[Bindings in a projection](#bindings-in-a-projection) says. An IR document with the kind projects to
every host, also to its origin.

The IR does not check that the origin host can state each binding. An IR from Claude can hold the
payload `CAMEL_CASE`, which no Claude hook gets. `SourceBindings` has that rule
([Hooks without a hook file](#hooks-without-a-hook-file)), and every projection takes the bindings
through it. The rule reads the table of native names. A schema module reads no file, so a Pkl copy
of the rule would be a second author, and the two contracts could then disagree on a document.

**Invocation policy.** Ingest parses the policy once from the file that the host reads:
SKILL.md frontmatter, or `agents/openai.yaml` for Codex. Later steps use only the typed
value. A skill directory can hold both files, and projection leaves the other host's
file in place, so the two must agree:

- Frontmatter hosts read an absent key as `IMPLICIT`. An `openai.yaml` that forbids
  implicit invocation therefore conflicts with a `SKILL.md` that says nothing.
- Codex does not read the frontmatter. A `SKILL.md` that says nothing does not
  conflict there, and frontmatter without an `openai.yaml` has no effect.
- The files are compared on model invocation only, because `openai.yaml` cannot say
  anything about the user.
- Every host reads both files at ingest, because the encodings must agree. An
  `agents/openai.yaml` that xchg cannot decide therefore rejects with
  `UNDECIDABLE_POLICY` on every host, not only on Codex.

Claude, Codex, and Copilot find skills by scanning a directory, so a target can register
a skill that the origin only stored. The IR holds no component for it. Projection reads
its facts from the origin's files, states its policy in the target's encoding, and reports
the skill as `DERIVED`. If those files leave the policy uncertain, or its `skill.json` is
malformed or disagrees, projection rejects with the code that ingest would use. A skill that
the target does not scan is copied unchanged.

Codex and Copilot name that directory in the plugin manifest. It comes from the skill
components, or else from the `skills` value that the IR keeps for the host under
`extensions.<host>.manifest`. Claude always scans `skills`. xchg models one skills directory
per plugin; other registered paths are carried unread on the same host and rejected across
hosts. The IR keeps the value unless skill components stand for it: a Codex or Copilot path
with no `<name>/SKILL.md` directly below it stays as it was spelled. A kept value returns to
its own host unchanged, if it is a path or a list of paths and each one is the plugin
directory or a path in it that projection copies: outside every path that the host owns,
such as `.claude-plugin/`, and outside `.git`. It also gets one `REFERENCE_ONLY` finding,
unless it names that one directory. The test reads a path in its normalized form, so
`./more/../skills/` counts as `skills`. A path that is empty or absolute, that holds a
backslash or a control character, or that leads out of the plugin rejects with
`INVALID_EXTENSION`, and so does any other value, null and an object included. From another
origin, a value that does not name that one directory rejects with `INVALID_EXTENSION`,
because the target would register skills whose policy nothing stated. No finding,
`DUPLICATE_NAME` included, covers the skills under an unread path. The guarantee covers
xchg's own ingest of the projected tree: that ingest registers only skills whose policy the
projection stated. It does not cover what a native host loads, or a `skills` value that a
catalog entry holds.

The runtime has no YAML parser. `blockyaml.py` reads top-level `key: value` lines and
rejects a document with `UNDECIDABLE_POLICY` unless every line stands alone. A quote or a
flow collection (`[...]`, `{...}`) that does not close on its own line rejects at every
nesting level, and so does a tag, an anchor, or an alias. This includes a quoted
description or a list that YAML allows to wrap. A tab in the space before a line rejects,
even in a block scalar. Inside a flow collection, a quote in the
middle of a plain value also rejects: `[don't]` is legal YAML, but `[a", "b]` leaves a
string open that a line reader would see as closed.

**Skill facts.** A skill's facts also have one encoding that belongs to no host:
`skill.json` beside `SKILL.md`, defined by `schema/SkillFacts.pkl`. A tool that runs in an
installed plugin, such as a hook before an edit or a command, can read it without knowing
the host. `skillfacts.py` decodes it into `SkillFacts`. Its `Pattern` and `GovernedAction`
values reject at construction, so later code never checks a pattern or an example again.

- Ingest takes `governs` from the file, and a skill without the file governs nothing. No
  host states these actions itself, so there is nothing to compare them with.
- The file's `invocation` is a third encoding of the policy. On every host, each other
  encoding that is present must agree with it, or ingest rejects with `CONFLICTING_POLICY`.
  This includes frontmatter keys on Codex, which that host does not read: without the file
  they have no effect there, and with it a contradiction shows that one of them is wrong. A
  key that is absent from the frontmatter says nothing on Codex.
- [What each host accepts](#what-each-host-accepts) lists the result for every set of files.
- Projection leaves every encoding that is present in agreement. One tree is the exception:
  a Codex tree projected to Codex keeps frontmatter that Codex ignores as it is.
- Codex can apply only the nearest policy to `MODEL_ONLY`, so it cannot contradict that
  value. Ingest keeps `MODEL_ONLY` from the file. Every projection to Codex reports
  `UNSUPPORTED` for the skill, and so does every `check` of a Codex tree that holds it. The
  finding describes the target, so it does not depend on who wrote the tree or on a lock. A
  `MODEL_ONLY` skill without the file still comes back from Codex as `IMPLICIT`.
- Projection makes the file state what the IR states. It writes a missing file only when
  `governs` is not empty.

### Portable regular expressions

A governed action's pattern is authored once and searched by several engines: Python `re`,
JavaScript `RegExp` with the `u` flag, Go RE2, and Pkl's Java engine. The pattern may
therefore use only syntax that means the same in all of them. Everything in this list is
accepted, and everything else is rejected with `INVALID_PATTERN`:

| Part | Syntax |
| --- | --- |
| Flag | `(?i)`, only at the start. JavaScript takes it as the `i` flag, not as pattern text. |
| Literal | A printable ASCII character other than `\ ^ $ . \| ? * + ( ) [ ] { }`, or one of those or `/` after a backslash |
| Escape | `\n` `\r` `\t` `\d` `\D` `\w` `\W` `\s` `\S`, and `.` |
| Class | `[...]` and `[^...]` with literals, ranges, and the escapes above. `\ ^ [ ]` need a backslash, and every other special character, such as `.`, is a literal; a hyphen is first, last, or escaped; `&&`, `\|\|`, and `~~` are rejected. |
| Assertion | `^` `$` `\b`, never repeated |
| Group | `(...)` and `(?:...)`, with alternation by `\|` |
| Repeat | After one character, escape, or class: `*` `+` `?` `{n}` `{n,}` `{n,m}`, each also lazy, with counts up to 999. After a group: only `?` and `??`. |
| Length | At most 256 characters, for the pattern and for its example |
| Unbounded repeats | At most 6 of `*`, `+`, and `{n,}`, lazy or not |
| Other variable quantifiers | At most 6 of `?` and `{n,m}` with `n < m`, lazy or not, after a character or a group |
| Alternation | At most 12 `\|`, and at most 4 groups that hold a `\|` at any depth |

A group takes no unbounded repeat, because a repeat inside another one, such as `(a+)+$`,
makes a backtracking engine try every way to split the text. It takes no count, because RE2
limits nested counts.

Lookahead, lookbehind, backreferences, named groups, atomic groups, possessive
quantifiers, and other inline flags are the common exclusions. `governs.py` and `Ir.pkl`
hold the same grammar text and limits, and a test compares the two. `conformance/patterns.json` has
accepted patterns with texts that each one finds or misses, and rejected patterns with the
reason. The tests give that table, and a generated one of 1500 accepted patterns whose
answers come from Python `re`, to each engine:

- xchg and Pkl judge and search every row, and so does JavaScript, on the Node release
  that `uv.lock` pins. Python `re` searches every accepted row.
- Go compiles and searches the accepted rows. It does not judge the rejected ones, because
  the grammar text itself uses lookahead. It runs on the Go release of the CI image, which
  nothing here pins. A machine without Go skips this test, but CI fails without it.

The subset does not make every search equal. The engines agree on one line of printable
ASCII, U+0020 to U+007E, so an example may hold nothing else: another character, such as a
tab, rejects with `EXAMPLE_MISMATCH`. A path or a command that a hook receives can hold other
text, and there the engines differ:

- `\d`, `\w`, `\s`, `\b`, and `(?i)` cover ASCII only in xchg. JavaScript also counts
  Unicode spaces as `\s`. With `(?i)`, JavaScript and Go also match `K` and `S` with the
  Kelvin sign and the long s. Go does not count a vertical tab as `\s`.
- With line breaks, Python's `$` also matches before a final newline, and JavaScript's `.`
  stops at more characters than a newline.

A runtime that searches a pattern, such as a hook, must therefore:

- split a command with several lines, and search each line on its own;
- in JavaScript, remove a leading `(?i)` and pass the `i` flag, and always pass the `u` flag;
- treat an answer for a line with other characters as unproven. xchg gives no guarantee that
  another engine answers the same.

**What a search can cost.** Repeats in a row, such as `a*a*a*a*a*$`, make a backtracking
engine try every split of the text. On 256 characters that miss, Python `re` and Node need
about one second for four such repeats and about one minute for five. Each consumer has a
different guarantee:

- xchg searches each example with its own matcher in `governs.py`. It advances the set of
  all reached positions through the pattern at once, so it never tries a split again. The
  number of steps is at most the length of the pattern times the length of the example.
  Ingest, `check`, `convert`, and `verify` therefore cannot be held by a pattern. Python's
  `re` runs only the fixed expressions of the grammar.
- A hook runtime with a backtracking engine, such as Python or JavaScript, gets the limits in
  the table. They bound how fast the number of splits grows with the length of the line: at
  most as a power of 13, one for each variable quantifier and one for the start of the
  match. That is not a time limit: six repeats need an estimated 40 minutes on 256
  characters. Such a hook must limit the length of each line that it searches, and must stop a
  search that takes too long. xchg applies neither to it.
- A runtime with a linear engine, such as Go RE2, needs neither.
- The Pkl schema searches with Java's engine, which backtracks. Limit the time of the `pkl`
  process for a document from an author whom you do not trust. Its own `--timeout` does not
  interrupt a search.

### Facts of an agent

An `AGENT` component states what its host reads in the agent file: `description`, `tools`, `model`,
[`skills`](#preloaded-skills), and [`apps`](#app-connectors-of-an-agent). Each one is required, so no fact is absent without a word.

| Field | Values |
| --- | --- |
| `description` | Text that is not empty. It can have line breaks and any other character that JSON holds, because a block scalar gives such a text. A host file always has it on one line, as a string with escapes |
| `tools` | `EVERY`: the agent has every tool of the host. `NONE`: it has no tool. `ONLY` with `names`: some of `READ`, `SEARCH`, `FILE_EDIT`, and `SHELL`, in this order and each once, so one set has one spelling. `NATIVE` with `host` and `names`: the tool names of one host as they stand |
| `model` | `INHERIT`: the host chooses. `NATIVE` with `host` and `name`: a name that is good on that host only |
| `apps` | `HOST_DEFAULT`: the author states nothing, and the host decides. `OFF`: the agent uses no app connector of its session |

A document with an illegal value rejects: `EMPTY_DESCRIPTION`, `EMPTY_TOOLS` for a list without a
name, `DUPLICATE_TOOL`, `UNORDERED_TOOLS`, and `UNKNOWN_CAPABILITY`. `Ir.pkl` has the same rules.

The documentation of the hosts was read on 2027-01-01. No host session ran, so each row is a
documentation fact.

| Host | Key | What the documentation says | Page |
| --- | --- | --- | --- |
| Claude | `tools` | "Tools the subagent can use, as a comma-separated string such as `Read, Grep, Bash` or a YAML list. Inherits every tool available to subagents if omitted." | <https://code.claude.com/docs/en/sub-agents.md> |
| Claude | `model` | "Model to use: `sonnet`, `opus`, `haiku`, `fable`, a full model ID such as `claude-opus-5-5`, or `inherit`." | the same |
| Claude | both, in a plugin | `tools` and `model` are in the list "Supported fields" | <https://code.claude.com/docs/en/plugins/components.md> |
| Copilot | `tools` | "Supports both a comma separated string and yaml string array. If unset, defaults to all tools." "All aliases are case insensitive" | <https://raw.githubusercontent.com/github/docs/main/content/copilot/reference/custom-agents-configuration.md> |
| Copilot | `tools`, without a name | "Use an empty list (`tools: []`) to disable all tools for the agent." "Omit the `tools` property entirely or use `tools: ["*"]` to enable all available tools." | the same |
| Claude | `tools`, without a name | The page does not name an empty list. A list in which no name is a tool "usually fails to launch" | <https://code.claude.com/docs/en/sub-agents.md> |
| Copilot | `model` | "If unset, inherits the default model." | <https://raw.githubusercontent.com/github/docs/main/content/copilot/reference/custom-agents-configuration.md> |

**Names of tools.** `agenttools.py` has one table for each host, and a test compares it with this
one. A capability stands for all the tools in its cell. Of a tool with several names, any one
counts, and projection writes the first.

| Capability | Claude | Copilot |
| --- | --- | --- |
| `READ` | `Read` | `read` |
| `SEARCH` | `Grep` and `Glob` | `search` |
| `FILE_EDIT` | `Edit` and `Write` | `edit` |
| `SHELL` | `Bash` | `execute`, `shell`, or `bash` |

The names of Claude are those of its page. xchg compares the names of Copilot without their case, as
its page says. In this table Copilot has only its own names and two aliases of the shell. A Copilot
list with another compatible alias, such as `Grep`, `Write`, or `powershell`, stays `NATIVE` at
ingest, and a projection to Claude translates it by the next table.

**Equivalent names.** The page of Copilot has the table "Tool aliases": for each of its tools, the
"compatible aliases", most of which are names of Claude. This is the one documented relation between
the names of the two hosts. `EQUIVALENTS` in `agenttools.py` holds it, and a test compares it with
this table. Claude gets the third column. The fourth has other names of Claude with the same
equivalent: its page says that `Task` is an alias of `Agent`, which Copilot reads as its own `agent`,
and that `PowerShell` is a tool, which Copilot reads as `powershell`.

| Copilot | Compatible aliases | Written for Claude | Also read from Claude |
| --- | --- | --- | --- |
| `execute` | `shell`, `Bash`, `powershell` | `Bash` | `PowerShell` |
| `read` | `Read`, `NotebookRead` | `Read` | `NotebookRead` |
| `edit` | `Edit`, `MultiEdit`, `Write`, `NotebookEdit` | `Edit`, `Write` | `MultiEdit`, `NotebookEdit` |
| `search` | `Grep`, `Glob` | `Grep`, `Glob` | none |
| `agent` | `custom-agent`, `Task` | `Agent` | `Task` |
| `web` | `WebSearch`, `WebFetch` | `WebSearch`, `WebFetch` | none |
| `todo` | `TodoWrite` | `TodoWrite` | none |

An equivalent can be a larger tool: `Grep` of Claude becomes `search`, which also finds files by
name, and comes back as `Grep, Glob`. Copilot has no smaller tool, and it reads the name `Grep`
itself in this way. When a list names only some of the tools in the third column, an `UNSUPPORTED`
finding gives the names, the tool of Copilot, and the rest of the column. `ONLY` has no such finding,
because a capability is the whole column. No finding says that `edit` and `execute` also cover
`NotebookEdit` and `PowerShell`.

**Ingest.** Only the ingests of Claude and Copilot give an agent.

- A list of tools is `ONLY` when it has every tool of some capabilities and no other tool. `Grep`
  without `Glob` is `NATIVE`: as `SEARCH` it would come back with a tool that its author left out.
  One unknown name, such as `WebFetch`, makes the whole list `NATIVE`. So no name is lost, and a
  name never stands beside a capability that the host would read in another way.
- `["*"]` on Copilot is `EVERY`, because its page gives both spellings for it. `*` beside another name
  stays `NATIVE`.
- `disallowedTools` of Claude takes its tools out of a list: "A tool listed in both is removed." So
  `tools: Read, Bash` with `disallowedTools: Bash` is `ONLY` with `READ`, and a list that loses each
  name is `NONE`. An entry for a part of a tool, such as `Bash(git push *)`, "still removes the whole
  tool". `mcp__github` removes each tool of the server, and `mcp__*` those of every server. `Task`
  and `Agent` are one tool. One tool that is denied beside a whole server, as `mcp__x__a` beside
  `mcp__x__*`, stays in the list, because no name says the rest. A value of `disallowedTools` that
  xchg cannot read rejects beside a list, with `UNDECIDABLE_TOOLS`.
- `disallowedTools` without `tools` is `EVERY`. The IR has no value for every tool except some.
- No key gives `EVERY` and `INHERIT`. So does `model: inherit`.
- `tools` can be names with commas between them, a list in brackets, or a block list. Each name is
  plain or quoted, and each value or item is on one line. A comma in parentheses is a part of a
  name, as in `Agent(worker, researcher)`. `model` is one plain or quoted name.
- `tools: []` on Copilot is `NONE`. On Claude it rejects with `EMPTY_TOOLS`, because the page does not
  say what it means.
- Any other value rejects, with `UNDECIDABLE_TOOLS` or `UNDECIDABLE_MODEL`. Before the IR had these
  facts, xchg copied such a file. A lost `tools` line would give the agent every tool, so none of
  these reads as absent:
  - a key without a value: `tools:` or `model:` alone, `null`, or an empty string;
  - a number, a boolean, a mapping, an anchor, an alias, a tag, or a block scalar;
  - a list or a text that wraps;
  - an item with a comma, as in `tools: [Agent(a, b)]`, where YAML itself splits the list inside the
    parentheses, or an item such as `- Read, Grep`;
  - a string with an escape that JSON does not have;
  - a key that stands twice;
  - `tools` or `model` in frontmatter in which xchg refuses any line, above the key or below it. The
    reader takes whole frontmatter or none. So `tools: Read` rejects beside a quoted `description`
    that wraps, a value with an anchor or a tag, a merge, or a bracket
    that wraps, though each is good YAML;
  - a key that a host could find in frontmatter that xchg cannot take apart at all, by the rules of
    [Preloaded skills](#preloaded-skills).
- A list in `model`, which Copilot documents, rejects: the IR holds one name.
- An agent whose file states no description, or one that xchg cannot read, gets its name as the
  description. Both hosts document the key as required, but a tree without it ingested before the
  IR had the field. The page of Claude says that an agent whose frontmatter does not parse "can
  still load", without its fields. Ingest has no findings, so Pi reports the name as `DERIVED`, as
  before.

**Projection of an agent file.** `agentheader.py` is the only writer, for Claude and Copilot alike.
A file in which the target already reads the facts of the IR keeps its bytes, so a projection to
the same host changes nothing. Any other file is `REWRITTEN`, and the finding names the facts that
differ. The header has this form, and the body follows it without the blank lines above it:

```yaml
name: critic
description: "Find what a change misses."
tools: Read, Grep, Glob
model: sonnet
skills:
  - review
```

- `tools` is the comma-separated string of Claude. Copilot gets a list in brackets, as in
  `tools: [read, search]`. `EVERY`, `INHERIT`, and an empty list of skills write no line.
- `name` in a composed plugin is the name in the IR. In a local plugin the name that the file states
  stays, because ingest names an agent after its file and does not compare the two.
- The other keys of the file follow with their bytes when the target is the host of the source.
  Another host gets none of them, and a `DROPPED` finding names each key. So a file with such a key
  is rewritten even if its facts agree. The key `disallowedTools`
  of a Claude file
  has a finding only when the agent has `EVERY` tool. The finding then says that the target denies
  none of them. Beside a list nothing is lost, because the IR has the list without these tools. Copilot
  has no such key, so there it takes no tool. Claude as the target does not get it, and the finding
  says that Copilot does not read it.
- A `NATIVE` list of another host is translated name by name with the table of equivalent names. A
  name without an equivalent is left out: a server such as `mcp__docs__*` or `docs/*`, a part of a
  tool such as `Bash(git log *)`, or `Skill`. A `DROPPED` finding for each says that the agent does
  not get it. So the list can become shorter, and it never becomes `EVERY`.
- When no name has an equivalent, the agent has no tool. Copilot gets `tools: []`. Claude has no
  documented form for it, and a file without the key would give the agent every tool. So Claude may
  not register the agent, and a `DROPPED` finding names it. The same holds for `NONE`.

  The file stays with its bytes, and is `REFERENCE_ONLY`, so another component, a hook, or a
  manifest field can still use it. When a plugin has such an agent, `plugin.json` gets a list in
  `agents`. It has the file of each other agent that Claude registered before, also in a subfolder,
  sorted by path, and it is `[]` when there is none. A path that the author listed stays when the IR
  has no agent for it. So does a file below `agents/` of a local Claude plugin. A plugin in which each
  agent has a form gets no list.
- What Claude registers was measured with Claude Code 2.1.358, by `claude plugin validate`, and by
  `claude plugin details` after an installation from a local marketplace:

  | `agents` in | Value | Claude registers |
  | --- | --- | --- |
  | neither | | Each `.md` file below `agents/`, at every depth |
  | `plugin.json` | a list, also `[]` | The files in the list, and no other file below `agents/` |
  | the catalog entry | a list, also `[]` | Its files too, beside the scan or the list of `plugin.json` |

  `ClaudeAgents` in `discovery.py` is the one author of this rule. So a file below `agents/` that the
  list of `plugin.json` lacks is no component for an ingest. An ingest has no findings, so `check` and
  each projection of the ingested plugin report the file as `REFERENCE_ONLY`.
- An entry cannot stop the scan. So the list of an entry goes to `plugin.json` when an agent has no
  tool, with a `REWRITTEN` finding.
- A plugin without `plugin.json` gets one for the list, with a `DERIVED` finding. Before, its entry was
  its manifest. Nine fields move from the entry to the new file when the entry has them: `channels`,
  `experimental`, `lspServers`, `mcpServers`, `monitors`, `network`, `types`, `userConfig`, and
  `workflows`. The list in `agents` goes there too. Each other field stays in the entry, such as
  `category` and `dependencies`, except `strict` in the case below. The finding names each of the nine
  that moves, with its reason. The table has those and the fields that join. The vendor text is the page on marketplaces, in "How an entry
  combines with plugin.json". Measured means that `claude plugin details` of Claude Code 2.1.358 listed
  it after an installation. That command does not show whether a server or a hook then starts.

  | Field of the entry | Place | Beside a `plugin.json`, measured | Vendor text |
  | --- | --- | --- | --- |
  | `agents` | the new list | Its files are registered too | Joins |
  | `hooks` | entry | Its events are listed | Joins, and replaces the matchers of `plugin.json` for the same event |
  | `skills` | entry | Its skills are listed beside those of `skills/` | Joins |
  | `commands` | entry | The commands of `commands/` stay listed, and are not listed when the key is in `plugin.json`. A command file that the key itself names was not listed in either place, nor without a `plugin.json` | Joins |
  | `outputStyles`, `themes` | entry | Not measured | Joins |
  | `mcpServers` | moves | An inline server is listed when the plugin has no `.mcp.json`, and is not listed beside one. A path to another file lists nothing | Does not apply |
  | `lspServers` | moves | An inline server is listed when the plugin has no `.lsp.json`, and is not listed beside one. A path to another file lists nothing, and it lists nothing without a `plugin.json` either | Does not apply |
  | `userConfig`, `channels` | moves | Not measured | Does not apply |
  | `experimental`, `monitors`, `network`, `types`, `workflows` | moves | Not measured | Not among the fields that join |

  So Claude does list some servers of an entry beside a `plugin.json`, against the vendor text. In the
  entry and in the new file, a list of paths and inline servers gives what its items give. In the
  new file the inline servers of both fields were listed beside those of the default files, as they
  were without a `plugin.json`, and so was an MCP file that the field names. Claude does not install a plugin whose entry has another
  value there, such as `null`, a number, or a list in a list.
- The new `plugin.json` can uncover hooks that the entry hides. `claude plugin details` of Claude Code
  2.1.358 listed these events for a plugin with `SessionStart` in `hooks/hooks.json`:

  | `hooks` of the entry | Without `plugin.json` | With one |
  | --- | --- | --- |
  | an object with `Stop` | `Stop` | `SessionStart`, `Stop` |
  | none, or `{}` | `SessionStart` | `SessionStart` |
  | a path or a list, which Claude reports as an error | `SessionStart` | `SessionStart` |

  No form of `plugin.json` keeps the first row as it was. Its `hooks` key adds to the default file: both
  events were listed for `{}`, `[]`, an object, and the path of another file. So a plugin in the first
  row that needs the new file rejects with `HIDDEN_HOOKS`, also when the IR has the hook file as a
  component. [Hooks of a Claude entry](#hooks-of-a-claude-entry) has the rule without the new file.
  Only an IR document gets there. An ingested agent of Claude has no tool only when its own
  file says so, and then no list is needed.
- `strict: false` stays in an entry. Only when the entry still has one of the joined fields does Claude
  refuse the plugin, so then the key goes, with a `DROPPED` finding, and Claude joins the two.
- Claude names a scanned agent with its subfolders, as in `kit:review:critic`, and a listed one without
  them, as in `kit:critic`. A `REWRITTEN` finding names each agent that loses them. xchg does not look
  for two listed agents that get one name this way.
- An `agents` value is a path or a list of paths, each from `./` to `.md`. Claude refuses any other
  form, such as a directory. When an agent of the plugin has no tool, such a value rejects with
  `UNDECIDABLE_AGENT_LIST`. Otherwise it stays as it is, and counts as no list.
- The list is made from the agents with tools. A path of the author is compared with each agent as
  parsed segments, in Unicode NFC and without letter case, because a disk can ignore both. One that is
  an agent must be spelled like it. So beside `agents/critic.md` without a tool, `./Agents/critic.md`
  and `./agents/./critic.md` reject with `UNDECIDABLE_AGENT_LIST`. So does a plugin in which the path
  of an agent with tools differs from it only in letter case.
- The model of another host has no slot. It is `DROPPED` with its name.
- On Codex, Amp, and Pi no file in a plugin registers an agent. `tools` other than `EVERY` and `model`
  other than `INHERIT` are `DROPPED` there, one finding for each, and the finding for the tools says
  that the agent gets every tool. The same is true for a `disallowedTools` key of an agent
  of Claude with `EVERY` tool. Amp gets a copy of the file, and Pi a copy, a prompt, and for a tool
  limit [a profile for `pi-subagents`](#agent-profiles-of-pi). The findings for Pi are about the
  prompt, and the profile has its own.
  [Agent files of Codex](#agent-files-of-codex) has what Codex gets.
- Pi takes the description of a prompt from the IR. It reads the agent file only for its body and to
  say in a `DERIVED` finding why the description is the name of the agent.
- `model: inherit` does not reach another host. The pages of Copilot do not have the word.
- A file without a description gets the name of the agent as one on another host, because both hosts
  require the key. The finding is `DERIVED`. When the file has a description that xchg cannot read, a
  header that must change for another reason gets the name too, and the finding gives the cause.
  A header that Copilot may not register, such as one with `description: !x Look.`, always changes for Copilot. Otherwise
  the file keeps its text, which the host may read.
- A file whose header must change rejects with `UNDECIDABLE_AGENT_HEADER` when xchg cannot tell its
  keys: a key that stands twice, a merge, an explicit key, a flow mapping, a second document, an unusual line break, or an
  anchor in a removed value that a kept key can use. When such a file already has the facts, it is
  copied. On another host a `DROPPED` finding then says that its other keys are unknown.
- xchg reads the written file again. A value that would not come back rejects with the code that
  ingest gives for it, such as `UNDECIDABLE_TOOLS` for a Copilot tool name with a comma outside
  parentheses.
- A directory that is an agent cannot state `tools`, `model`, or `skills`. It rejects with
  `INVALID_SHAPE` when it must.

### App connectors of an agent

A session can have app connectors, such as one for GitHub, and a connector can write. `apps` with
`OFF` says that an agent uses none of them. Only the agent file of Codex has a documented key for
it. The pages of Codex were read on 2027-01-01:

| Key | What the documentation says | Page |
| --- | --- | --- |
| `features.apps` in a custom agent file | "To reduce a custom agent's capabilities, set supported feature keys to `false`: `features.shell_tool`, `features.apps`, `features.plugins`, `features.memories`, or `features.request_permissions_tool`." | <https://developers.openai.com/codex/subagents.md> |
| `features.apps` | "Enable app (connector) integrations (stable; on by default)." | <https://developers.openai.com/codex/config-reference.md> |

- The IR has no `ON`. The page lets an agent file reduce what the session has, and does not say
  what `true` does there. A document with `ON`, a boolean, or a table of a host rejects with
  `INVALID_SHAPE`. The message names the value, or says that it must be a string. The other four
  keys have no field in the IR.
- Codex gets the table `[features]` with `apps = false` for `OFF`, and no table for `HOST_DEFAULT`.
- Every other target gets a `DROPPED` finding for each agent with `OFF`, also when it is the origin
  host. So does Codex for an agent without instructions, which gets no TOML file. The finding says
  that the host has no field, or that it does not register the agent.
- Ingest gives `HOST_DEFAULT` for each agent of Claude and Copilot, because their agent files have no
  such key. Ingest of Codex, Amp, and Pi gives no agent. So only a producer that writes the IR itself
  states `OFF`. A stored TOML file with the key keeps its bytes, as the next section says.

That Codex 0.180.0 registers an agent file with the table was measured, as the next section says. The
effect of the key was not: no run had an app connector, so that the agent then gets no tool of a
connector is a claim of the documentation only.

### Agent profiles of Pi

Pi has no agent of its own. xchg writes each agent as a prompt, which runs in the session of the
user with every tool. For an agent with a tool limit, which is each `tools` value other than
`EVERY`, it also writes `subagents/<agent>.md` for `pi-subagents`, a package of a third party:

```markdown
---
name: critic
description: "Find what a change misses."
tools: read, grep, find, ls
acceptanceRole: read-only
systemPromptMode: append
allowNestedSubagents: false
skills: review
---
```

The instructions follow. The `package.json` of the plugin has
`"pi-subagents": {"agents": ["./subagents"]}`, and the aggregate one names the directory of each
plugin with a profile.

| Capability | Tools of Pi | Role |
| --- | --- | --- |
| `READ` | `read` | `read-only` |
| `SEARCH` | `grep`, `find`, `ls` | `read-only` |
| `FILE_EDIT` | `edit`, `write` | `writer` |
| `SHELL` | `bash` | `writer` |

An agent is a `writer` when one of its capabilities is. `NONE` gives an empty `tools` value and
`read-only`. Names of Claude and Copilot go through the table of equivalents, as for Copilot. One
without a tool of Pi, such as `WebFetch`, is `DROPPED`. One that is a part of a capability, such as
`Grep` without `Glob`, gets the whole one, and that is `UNSUPPORTED`.

Run with Pi 1.12.0, `pi-subagents` 0.91.0, and a scripted model provider, 2027-01-01:

| Input | What happened |
| --- | --- |
| A prompt without a placeholder | What the user typed was lost, without a message |
| `$ARGUMENTS` in a prompt | Replaced by what the user typed |
| `$1` and `$@` in the text of a prompt | Replaced too, so `awk $1` became `awk check` |
| `tools: read, grep, find, ls` | The child got these and `contact_supervisor`, and no other tool |
| `tools: [read, grep]` | The launch failed |
| A description in double quotes | The outer quotes went, and `\"` stayed `\"` |
| `description: "Fix: one "defect"."` | `Fix: one "defect".` |
| A description of two lines after <code>&#124;-</code> | Both lines, and the line break at the end |
| `${0:-$}1` in the text of a prompt | `$1`, also when the user typed two words |
| `$1` in the text of a profile | It stayed `$1` |
| `${1:x}` in the text of a prompt | It stayed `${1:x}` |
| A `name` with a line break, a `description` line, and `---` | The header ended there, and the child had every tool |
| A `name` with U+2028 | The package listed no such agent |
| `a.chain.md` | The package listed no such agent |
| The name `codex-exec`, `claude-code`, or `cursor-agent` | The package refused the file |
| The name `scout`, which a built-in agent has | The profile took its place |
| An empty `tools` value | The child had no tool at all |
| `skills: lab-skill` | The prompt of the child had the name, description, and location of the skill |
| `skills: [lab-skill]`, or a name that Pi does not find | The child had no skill, and only a `skillsWarning` event says so |
| `systemPromptMode: append` | The instructions followed the system prompt of Pi |
| `acceptanceRole: writer` | The child was told to give a report in JSON. With `read-only` it was not |
| A `model` that Pi does not know | The launch failed |
| A package without the key `pi-subagents` | It registered no agent |
| The aggregate package | It registered each agent with a profile, and not the others |
| A file without a header, a `name`, or a `description` | The package skipped it, without a message |

These rules come from the sources of the two versions. Where the table has no row, they are
unverified:

- Pi replaces `$ARGUMENTS`, `$@`, `$1`, and the forms `${1:-x}` and `${@:2}` anywhere in a prompt,
  once. The default in `${1:-x}` goes to the next `}` of the prompt, and without one Pi replaces nothing. `${N:-x}` gives `x` when there is no argument `N`, and there is never one with the number 0.
  So `${0:-$}` gives a dollar sign, and xchg writes it for the sign of each such text in the
  instructions. The finding is `REWRITTEN` and names the texts. `$HOME` stays as it is. The profile
  needs no escape: the package replaces nothing in the instructions.
- The command `/prompt-workflow` of the package has another rule. It reads the prompts of the package
  itself, of the user, and of the project, and not those of another package. So it does not see what
  xchg writes, unless someone copies the file to a `prompts` directory. There it replaces `$1` after
  `${0:-$}`, so `${0:-$}1` becomes the first argument. The escapes of `$ARGUMENTS`, `$@`, and the
  forms in braces still give the text.
- The package removes the outer quotes of a description and decodes nothing. So xchg writes a
  description on one line between double quotes as it stands, also with a quote or a backslash,
  which is then no YAML. It writes one with line breaks as a block after `|-`. The reader takes the
  depth of the first line from each line, and it drops a line with a carriage return, U+2028, or
  U+2029. A description with one of these, or with more lines of which the first is empty or starts
  with space, has no form.
- The package takes any text of the `name` line, and it does not compare it with the name of the file.
  Its only rule for the characters of a name is the one for a capability ceiling: 1 to 128 of `A-Z`,
  `a-z`, `0-9`, `_`, `.`, `:`, and `-`.
- Without the key `tools`, the child has the default tools.
- The package finds a skill by the name of its directory, and not by the `name` in `SKILL.md`. It looks
  in every installed package, in the project, and in the directory of the user. A project skill wins
  over one of a package, and the first skill of a package wins over a later one.
- For a child with skills and a limit without `read`, the package adds `read`.
- It hides a skill with `disable-model-invocation: true` from every child.
- Of two agents with one name, the package keeps the first in the order of the listed directories. An
  agent of a package takes the place of a built-in one of the same name: `advisor`, `delegate`,
  `evidence-auditor`, `oracle`, `researcher`, `reviewer`, `scout`, `worker`, `claude-code-writer`,
  `codex-exec-writer`, or `cursor-agent-writer`. This holds in each session that has the package, and
  xchg reports nothing, because the agent of the source loses nothing.
- For the name `delegate` only, the package gives the child the context files of the project when the
  profile does not say otherwise. xchg does not write that key, so an agent with this name gets them.

The package loads each Markdown file below the directory as an agent. So another file there, or
another `pi-subagents` value in `extensions.pi.package`, rejects with `OUTPUT_CONFLICT` when xchg
writes a profile. Two plugins can have an agent with one name, and each works alone. In the aggregate
package only the first is registered, so the other one gets a `DUPLICATE_NAME` finding on its
profile. An agent whose skill is the one of another plugin there gets the same code.

`skills` names the directories of the skills that the agent preloads, with commas between them. The
child gets less than a preload, because it must read the text of a skill itself, and an
`UNSUPPORTED` finding says so. The line leaves a skill out, with a `DROPPED` finding, when

- the limit has no `READ`, because the package would add a tool that the author left out;
- only the user may start the skill, because the package hides it;
- the name of its directory has a comma, a line break, space around it, or a quote at its start, or
  the reader takes it for a list item or a block;
- another skill of the plugin has the same directory name, and comes first.

An agent with a tool limit gets no profile, and a `DROPPED` finding with the reason, when

- its name is outside the rule above, or has a colon, which some systems refuse in the name of a file.
  The header is no YAML and has no escape, so a line break in a name could end the header and remove
  the limit;
- its name ends in `.chain`, because the package reads `.chain.md` as another kind of file;
- its name is `claude-code`, `codex-exec`, or `cursor-agent`, which the package reserves;
- no form of the header gives its description back.

It then has only the prompt, which runs with every tool. The prompt states its description as a JSON
string, in which each line break is an escape. An agent name with a `/` or a `\` rejects with
`UNSAFE_PATH`, because it would choose the directory of the prompt.

The model is `DROPPED` on the profile, because a name of another host makes the launch fail.

Ingest gives a `COMMAND` for the prompt and no `AGENT` for the profile. The profile stays a file of
the plugin, and the key of `package.json` goes to `extensions.pi.package`, so Pi gets both back. On
another host the key is `DROPPED`, and the profile is a file that nothing registers.

### Agent files of Codex

Codex reads an agent from a TOML file, and not from a plugin. So a projection writes each agent in
that form, and an installer outside xchg puts the file in place:

```toml
name = "critic"
description = "Find what a change misses."
developer_instructions = "# Critic\n\nRead the change.\n"
```

Run with Codex CLI 0.180.0 and a scripted model provider, 2027-01-01:

| Place of the file | Registered |
| --- | --- |
| `agents/*.toml`, `agents/*.agent.toml`, and `agents/*.md` of a plugin, with and without an `agents` value in the manifest | No |
| `$CODEX_HOME/agents/*.toml`, also `*.agent.toml` | Yes, and a request of the agent had its instructions |
| `.codex/agents/*.toml` of a trusted project | The same. An untrusted project registers none |
| `[agents.<name>] config_file` in the configuration | The same |
| A Markdown file in `agents/` of `$CODEX_HOME` or of the project | No |

The same version on the same day read files with these contents in `$CODEX_HOME/agents/`:

| Content of the file | Registered |
| --- | --- |
| Each file that xchg wrote for the cases of `conformance/`, with instructions | Yes, and a request of the agent had its instructions |
| A `name` with a hyphen | Yes |
| `developer_instructions` is `""`, `"\n"`, or `" "`, or the key is absent | No |
| `description` is `""`, or the key is absent | No |
| The three keys, and a table `[features]` with `apps = false` | Yes, and a request of the agent had its instructions |
| The three keys and an unknown one | No |
| No `name` | Not measured |

`agenttoml.py` is the one writer of the file, and this is the rule:

- The file has the path of the agent with `.toml` for `.md`, so `agents/critic.agent.md` gives
  `agents/critic.agent.toml`. A path that does not end with `.md`, such as a directory, rejects with
  `INVALID_SHAPE`. A stored file at the new path with other bytes rejects with `OUTPUT_CONFLICT`.
- It takes the place of the Markdown file, which Codex does not read. The Markdown file stays when
  another component, a skill directory that Codex scans, or a kept manifest path has it too.
- `name` follows the rule for a written header: the IR for a composed plugin, and for a local one
  the name that the file states. When xchg cannot read that one, the file has the name in the IR, with
  a `DERIVED` finding. `description` is the one in the IR. When one of the two is only white
  space, the file has the name in the IR, with a `DERIVED` finding. A composed agent whose name in the
  IR is only white space rejects with `INVALID_SHAPE`.
- `developer_instructions` is the text below the header without the white space around it, and with one
  line break at the end, as in a Pi prompt. When xchg cannot tell where the header ends, it is the
  whole file.
- An agent with only white space below the header gets no TOML file, because Codex registers none
  without instructions. Its Markdown file stays as it is, and the `REFERENCE_ONLY` finding gives this
  reason. The `DROPPED` findings for its tools, model, skills, and `apps` say that Codex has no such
  agent.
- Each value is a basic string on one line. It is the JSON string of the value, except that U+007F is
  written as `\u007f`, because TOML does not allow it as it is. A test reads every Unicode character
  back with `tomllib`.
- An agent with `OFF` in `apps` gets the table `[features]` with `apps = false` after the three keys,
  and nothing else of that table. The file has no other key. So it has no tool limit and no `model`.
  Each agent with a file has one `REFERENCE_ONLY` finding with the places where Codex registers the file.
  `DROPPED` findings name the
  tools, the model, the preloaded skills, and each other key of the header, because no copy of the
  header is left.
- Ingest gives no `AGENT` component for a TOML file below `agents/` of a Codex plugin, because Codex
  does not load it from there. So no fact of the IR comes from it, also not `apps`, and no finding
  names it. Every projection copies it with its bytes. The `codex-stored-agent-file` case has two,
  and one of them has `apps = false`.

No run covers which other characters Codex takes as white space, a blank `description` or `name`
other than `""`, or two agents with one name.

### Limits of agent files

An agent of Claude with `disallowedTools` and no `tools` is `EVERY` in the IR, and only
the finding of a projection to another host names the key. No Claude or Copilot session has loaded a written file.

### Agents that Copilot registers

Each row has the basis "Run with Copilot CLI 1.0.129 and a scripted model provider, 2027-01-01". The
session event `session.custom_agents_updated` listed the agents. The plugins had `x.agent.md` and `y.md` in
`agents/`, `z.agent.md` and `w.md` in `custom/`, and in some runs one more `.md` file in a subfolder.

The last column has the labels of the runs, as in the log of the lab, which is not in the repository.

| Manifest | `agents` in the manifest | Registered | Run |
| --- | --- | --- | --- |
| Legacy | No value, or `null` | Each `.md` file directly in `agents/` | f1, h1b |
| Legacy | `[]` | None | h1 |
| Legacy | `"./agents/x.agent.md"`, or a list of files, also in two directories | Exactly these files, plain `.md` files too | f2, f4, f5, h4 |
| Legacy | `"./custom"` | Each `.md` file directly in `custom/`, and none in `agents/` | f3 |
| Legacy | `["./custom", "./agents/y.md"]` | The files directly in `custom/`, and `y.md` | h9 |
| Legacy | `["./custom", "./agents"]` | The files directly in both directories | j1 |
| Legacy | `["./agents/y.md", "./agents/y.md"]`, or `["./custom", "./custom/w.md"]` | Each file once | j2, j3 |
| Legacy | `"./pack.md"`, which is a directory with `p.md` | `p.md`. The name of the directory has no effect | j8 |
| Legacy | `{"paths": ["./custom"]}`, or `{"paths": ["./agents/y.md"]}` | The files directly in `agents/`, and those that the paths name, each once | k1, k2 |
| Legacy | One of these paths without `./` | The same | h5, h5b, h5c |
| Legacy | An absent directory or an absent file | None, also not the files in `agents/` | h8, h8b |
| Legacy | `["./agents/n.txt"]` | None, also not the files in `agents/`: "is not a markdown file" | j5 |
| Legacy | `["../other/o.md"]` | None, also not the files in `agents/`: "agents path escapes plugin directory" | j9c |
| Legacy | `3`, or `{"x": "./agents/x.agent.md"}` | None, also not the files in `agents/`: "Invalid agents object form: expected { paths: string[] }" | j9b, j9 |
| Legacy | No value, with `n.txt`, `u.MD`, and a `.md` file without frontmatter in `agents/` | None of these three, but the other files there | j5b, j7 |
| Legacy | No value, with `x.md` and `x.agent.md` in `agents/` | One agent `x`, from `x.agent.md` | j6 |
| Legacy | `["./agents/x.md", "./agents/x.agent.md"]` | One agent `x`, from the first file | k3 |
| Legacy | No value, with an `x.agent.md` without frontmatter and a valid `x.md` in `agents/` | No agent `x`, but the other files there | m1 |
| Legacy | `["./agents/x.agent.md", "./agents/x.md"]` with the same two files | One agent `x`, from `x.md` | m8 |
| Legacy | `"./"`, with `root.md` in the root of the plugin | `root.md`, and none in `agents/` | m9 |
| Legacy | `"/agents"` | None, also not the files in `agents/`: "agents path escapes plugin directory" | m9b |
| Legacy | No value, with `com.github.copilot/agents/c.agent.md` | Only the files in `agents/` | j4 |
| Legacy, or no manifest and `strict: false` | No value, and `agents` in the catalog entry | Each `.md` file directly in `agents/`. Copilot ignores the entry | h6, h6b |
| Agent Plugins 1.0.0 and 1.1.0 | No value | Each `.md` file directly in `com.github.copilot/agents/`, and none in `agents/` | h7, h7c, i1, i2 |
| Agent Plugins 1.0.0 | A list of a file | None of it: `unknown field "agents" (ignored)` | h7b |

No file in a subfolder of any of these directories registered (runs h2, h3, i1, and i2). The name of an agent is that of its file
without `.md` or `.agent.md`. A `name` line gives only the name for display: `file-a.md` with
`name: named-b` registered as `file-a` (run k4).

Each of these headers stood in a file of `agents/`, beside a valid file that registered:

| Header | Registered | Warning | Run |
| --- | --- | --- | --- |
| Only `description` | The agent | None | m5 |
| Only `name`, or no line between the two `---` | None | "description: Required" | m4, m6 |
| `description: Use when: x` | None | "mapping values are not allowed in this context" | m2 |
| Two `description` lines | None | "duplicate entry with key" | m3 |
| No closing `---` | None | "missing or malformed YAML frontmatter" | m7 |
| `description: Valid with CRLF.`, in a file with CRLF line ends | The agent | None | b |
| A UTF-8 byte order mark before the first `---`, also with `tools: [read]` | The agent | None | bom, bomtools |

Copilot takes a plain value for a text or for another kind. It registered an agent with a text as its
`description`, and none with another kind. These runs are also with Copilot CLI 1.0.129 from 2027-01-01:

| Plain `description` | Registered |
| --- | --- |
| `true`, `True`, `TRUE`, `false`, `False`, `FALSE` | None |
| `null`, `Null`, `NULL`, `~` | None |
| `12`, `+12`, `-12`, `1.5`, `1.`, `.5`, `-1.5e+3`, `1e3`, `1E3`, `0x1F`, `0o17`, `0b11` | None |
| `0`, `-0`, `0.5`, `0.0`, `+.5`, `1.e3`, `.5e3`, `1e-3`, `0x1f`, `-0x1F`, `1234567890123456789` | None |
| `.inf`, `.Inf`, `.INF`, `+.inf`, `-.inf`, `-.INF`, `.nan`, `.NaN`, `.NAN` | None |
| `12 # note`, and `12` with a space after it | None |
| `"12"` in quotes | The agent |
| `yes`, `on`, `No`, `TrUe`, `nUll`, `Infinity`, `NaN` | The agent |
| `012`, `0X1F`, `0x`, `0o8`, `1e`, `1_000`, `2027-01-01`, `1:30` | The agent |
| `00`, `007`, `-012`, `1e400`, `+.nan`, `.iNf`, `inf`, `-inf`, `nan`, `+1_000`, `1__0`, `1_0.5`, `0x1_0`, `0d12` | The agent |
| `0X`, `0b`, `0o`, `0b2`, `0B11`, `0O17`, `1.5e`, `1E`, `1.2.3`, `1:2:3`, `2027-1-1`, `--`, `١٢` | The agent |
| `True` with a no-break space after it | The agent, with the description `True` |
| `12 items`, `+3 things`, `-7 degrees outside.`, `.5 is a number`, `.inf and more`, `3D modeling helper.` | The agent |
| `Infrastructure reviewer.`, `Information desk.`, `Nano tuning.` | The agent |
| `&a Some text.`, `!!str Tagged text.`, `!!str 12` | The agent, with the text after the anchor or the tag |
| `""`, `''`, or only <code>&#124;</code> or `>` | The agent, with an empty description |
| `[a, b]`, `{a: b}` | None |
| `-`, `- dash then text`, `? question`, `@at sign`, a backtick and text, `%percent`, `*star` | None |

A `name` must be a text too when the header has one. With `0`, `3`, `+12`, `0.5`, `1.`, `1.5`, `1e3`, `true`,
`TRUE`, `False`, `null`, `Null`, `~`, `0x1F`, `0o17`, `0b11`, `.inf`, `.nan`, `[a]`, `{a: b}`, or nothing after `name:`, Copilot
registered no agent. With `"3"`, `"true"`, `""`, `''`, `yes`, `2027-01-01`, `0b`, `-inf`, `12 items`, `٣`, `&a text`, or another
name than that of the file, it registered one under the name of the file.

A key other than `description` and `name` decides only whether the header is YAML that Copilot reads. These
runs, also with Copilot CLI 1.0.129 from 2027-01-01, had a good `description` beside the line:

| Line | Registered | Run |
| --- | --- | --- |
| `argument-hint: [--fix]`, `args: [--stdio]`, `hint: [<file>, --all]`, `hint: [ ]` | The agent | k01, k02, k16, k12 |
| `args: [--stdio, -v]` in a map in a map | The agent | k03 |
| `hint: [a, [b, c]]`, `hint: {a: -b}` | The agent | k11, k10 |
| `argument-hint: --fix`, `hint: "[--fix]"`, `model: gpt-5.2`, `target: vscode` | The agent | k04, k13, k17 |
| `tools: [read, search]`, and the same list on lines of its own | The agent | k05, k06 |
| A comment, or an empty line | The agent | k18, k19 |
| `other:` with a tab before its value | The agent | k09 |
| `glob: **/*.md` | None | k14 |
| `glob: "**/*.md"` | The agent | k15 |
| `tools: [`, `  read`, and `]` at the left edge, each on a line | The agent | 6-m01 |
| `tools: [`, `  read,`, `  search`, and `]` after two spaces, each on a line | The agent | 6-m02 |
| `meta: {"a":1}`, `meta: {"a": 1}`, `meta: {a: 1, "b": [x, "y"]}`, `meta: {"a":1,"b":2}` | The agent | 6-m03, 6-m04, 6-m05, 7-n06 |
| `hint: [a b]` with a no-break space between the letters | The agent | 6-m06 |
| `hint: [ 'b]` with a no-break space before the quote, above `description: Works.` | The agent, with the description `Works.` | 7-n07 |
| `tools: [read, search,]`, `tools: [read, search] # both`, `tools: !!seq [read]` | The agent | 6-m08, 6-m09, 6-m16 |
| `tools:` with `- read` and `- search` below it, at the left edge | The agent | 6-m11 |
| `url: [https://example.com/a, ./a/b.md]` | The agent | 6-m12 |
| `<<: {a: b}`, `<<: {<<: 3}`, `x: {<<: 3}` | The agent | 6-m15, 7-n01, 7-n02 |
| `hint: [a, b]: c` | None | 6-m10 |
| `map:`, and below it `key: value` after a tab | None | 6-m14 |

Three more runs had only the `description`. With a tab between `&a` and the text, Copilot registered the agent
with that text (6-m07). With a tab before `description:` (6-m13), and with `description: "Works.` (6-m17), it
registered none.

xchg is stricter than Copilot for these headers. It cannot say what Copilot does with them, by the rules below, so an
ingest rejects with `UNDECIDABLE_AGENTS`. Each run but the last had `description: Works.` above the line:

| Line | Registered | Run |
| --- | --- | --- |
| `<<: 3`, `<<: [a]` | The agent | 7-n03, 7-n11 |
| `<<: {description: Other.}` | The agent, with the description `Works.` | 7-n04 |
| `x:`, and below it an item after 33 or 60 dashes | The agent | 7-n08, 7-n09 |
| `x:` with `a` in 40 pairs of square brackets | The agent | 7-n10 |
| Only `<<: {description: Other.}` | None | 7-n05 |

A ninth set has a line that starts with `#` below an open bracket, with Copilot CLI 1.0.129 from 2027-01-01. In a string in
quotes, that line is text. Copilot registered the agent for `x: ["a`, `  # b`, `  d"]` above or below the `description`, for
the same lines with single quotes, for `x: {k: "a`, `  # b`, `  d"}`, and for `x: [a,`, `  # b`, `  d]`, where the line is a comment
(9-q02, q03, q04, q07, q08). It registered none for `x: ["a`, `  # b" c`, `  d"]`, because the string ends before ` c` (9-q01).
xchg cannot say that one. Two more runs had a no-break space. After `a: &a x`, Copilot registered none for `hint: *a b` with that space
before the `b` (9-q05). A `description` of U+00A0 and `Works.` registered, and Copilot shows both, also the U+00A0 (9-q06).

An eighth set has 49 files, with U+00A0, U+3000, U+2003, U+0085, U+2028, U+2029, and U+FEFF in seven places each:

| Place | U+00A0, U+3000, U+2003 | U+0085, U+2028, U+2029 | U+FEFF |
| --- | --- | --- | --- |
| After the bracket of `hint: ['b]`, above a `description` | The agent | None | The agent |
| At the end of a plain `description`, or at the start of one in quotes | The agent | The agent | The agent |
| Between `a` and `description: Works.` on a line of `hint:` | None | The agent | None |
| Before `description:` at the start of its line | None | The agent | The agent |
| In the place of the space after `description:`, or before its colon | None | None | None |

So the first three are characters of a text, also before a quote. Copilot kept them in the `description`, and the IR has the same text.
xchg decides their first three rows. It cannot say the rest, which is every file with one of the other four characters.

A tenth set has 14 files, with Copilot CLI 1.0.129 from 2027-01-01. Each has `description: Works.` above the line, but 10-r05. xchg says the
same as Copilot for 13 of them, and cannot say 10-r13:

| Line | Copilot | xchg | Run |
| --- | --- | --- | --- |
| `x: {true: a, True: b}` | None | Passed over | 10-r01 |
| `x: {1: a, 0x1: b}` | None | Passed over | 10-r02 |
| `"1": a`, `1: b` | The agent | Registers | 10-r03 |
| `x: {a:}` | None | Passed over | 10-r04 |
| Only `description: "Go \ud83d\ude80"` | None | Passed over | 10-r05 |
| `x: ["\ud83d\ude80"]` | None | Passed over | 10-r06 |
| `x: ["a`, `  ---`, `  b"]` | The agent | Registers | 10-r07 |
| `x: ["a`, `] # "]` | The agent | Registers | 10-r08 |
| `x: [a`, `  - b]` | The agent | Registers | 10-r09 |
| `x: [a?b]` | The agent | Registers | 10-r10 |
| `x: ["a\`, `  # b"]` | The agent | Registers | 10-r11 |
| `true: a`, `True: b` | None | Passed over | 10-r12 |
| `x: [a,`, `b]` | The agent | Cannot say | 10-r13 |
| `x: {a: 1, a: 2}` | None | Passed over | 10-r14 |

So Copilot compares the values of two keys: `true` and `True` are one boolean, `1` and `0x1` are one integer, and `"1"` is a string
beside the integer `1`. `Key` in `copilotflow.py` is this value. It is `Sure` for a string in quotes, a boolean, a decimal
integer of at most 15 digits, one that starts with `0x` and has at most 13 digits, and a word that no reader of YAML takes for another value. Every other key is `Unsure`,
with each value that it can have: a float, `+1`, `-0`, `0o17`, `0b1`, `012`, `1_000`, `1:30`, a date, `.inf`, `.nan`, null, and `yes`, `no`, `on`, `off`, `y`, and
`n`. Two keys with one sure value are one key. Two that can have one value are a doubt.

An eleventh set has 24 files for the forms whose answer this rule changed. xchg says the same as Copilot for the five that it
decides, and cannot say the other 19:

| Line | Copilot | xchg | Run |
| --- | --- | --- | --- |
| `x: {b: 1, a:}` | None | Passed over | 11-s06 |
| `"true": a`, `true: b` | The agent | Registers | 11-s13 |
| `0o17: a`, `0o17: b` | None | Passed over | 11-s20 |
| `x: {"\ud83d\ude80": a}` | None | Passed over | 11-s23 |
| `x: ["\U0001f680", "\xe9"]` | The agent | Registers | 11-s24 |
| `x: {a: }`, `x: {a: , b: 1}`, `x: {"a":}` | The agent | Cannot say | 11-s01, 11-s03, 11-s04 |
| `x: {a:, b: 1}`, `x: {a :}` | None | Cannot say | 11-s02, 11-s05 |
| `x: {1: a, 1.0: b}`, `x: {10: a, 012: b}`, `x: {1_000: a, 1000: b}` | The agent | Cannot say | 11-s07, 11-s11, 11-s17 |
| `x: {yes: a, true: b}`, `x: {2027-01-01: a, 2027-1-1: b}` | The agent | Cannot say | 11-s12, 11-s18 |
| `1.5: a`, `1.5: b` and `012: a`, `012: b` | None | Cannot say | 11-s08, 11-s19 |
| `x: {1: a, +1: b}`, `x: {15: a, 0o17: b}`, `x: {.inf: a, +.inf: b}` | None | Cannot say | 11-s09, 11-s10, 11-s16 |
| `yes: a`, `"yes": b` | None | Cannot say | 11-s14 |
| `x:`, `  true: a`, `  True: b` | None | Cannot say | 11-s15 |
| `x: "\U0000d83d\U0000de80"`, `x: ["\ud83d"]` | None | Cannot say | 11-s21, 11-s22 |

A twelfth set has 20 files with a good `description` above the line, for two limits of Copilot and for forms like those above. xchg says
the same as Copilot for 18 of them, and cannot say the other two:

| Line | Copilot | xchg | Run |
| --- | --- | --- | --- |
| `x: 18446744073709551616`, `x: {18446744073709551616: a}` | None | Passed over | 12-t07, 12-t08 |
| `x: 9223372036854775808` | The agent | Registers | 12-t19 |
| A plain key of 1025 letters `a`, then `: b` | None | Passed over | 12-t09 |
| The same with 1024 letters | The agent | Registers | 12-t20 |
| `x: {.inf: a}`, `x: {.nan: a}`, `x: {.inf: a, -.inf: b}`, `x: .inf` | The agent | Registers | 12-t01, 12-t02, 12-t03, 12-t06 |
| `null: a`, also in a map below `x:` | The agent | Registers | 12-t04, 12-t05 |
| `x: {1: a, 0x01: b}`, `x: {-1: a, -1: b}` | None | Passed over | 12-t10, 12-t11 |
| `'a': 1`, `"a": 2` | None | Passed over | 12-t12 |
| `"description": Other.` | None | Passed over | 12-t13 |
| `x: {"\x61": 1, a: 2}` | None | Passed over | 12-t14 |
| `x: [{a:}]`, `x: {http://x:}` | None | Passed over | 12-t15, 12-t16 |
| `x: {~: a}`, `~: a` | The agent | Cannot say | 12-t17, 12-t18 |

A thirteenth set has 24 files and a fourteenth has 18, for the same two limits. N is 2^64 as the decimal integer
`18446744073709551616`. xchg says the same as Copilot for 21 of them, and cannot say the other 21:

| Line | Copilot | xchg | Run |
| --- | --- | --- | --- |
| `x: N`, `name: N`, or `N: a`, `x: &a N`, `x: N # c`, and N below `x:`, as a text, an item, or a key | None | Passed over | 13-v15, 14-r04, 14-r07, 14-r08, 14-r13, 14-r16, 14-r17 |
| `x: [N]`, `x: [a, N]`, `x: [N: a]`, `x: {a: N}` | None | Passed over | 13-v16, 14-r18, 14-r03, 14-r09 |
| Only `description: N` | None | Passed over | 13-v17 |
| Only `description: "N"`, and `x: "N"` | The agent | Registers | 13-v18, 13-v13 |
| `x: N.0`, `x: 1.8446744073709551616e19` | The agent | Registers | 14-r10, 14-r14 |
| `x:` with 5000 letters | The agent | Registers | 14-r12 |
| A plain key of 3000 letters, 1025 digits, or 1028 letters, digits, `-`, and `_` | None | Passed over | 13-v24, 14-r05, 14-r06 |
| A key of 1022 letters in quotes | The agent | Registers | 14-r11 |
| `x: [N#c]`, `x: [N ?a]`, `x: [N :a]` | The agent | Cannot say | 14-r01, 14-r02, 14-r15 |
| `x:` with 2^63 + 1, 2^64 - 1, 2^128, -2^63, `0x8000000000000000`, N with `_`, or N after a `0` | The agent | Cannot say | 13-v01, 13-v02, 13-v04, 13-v05, 13-v07, 13-v10, 13-v11 |
| `x: {9223372036854775808: a}`, `x: !!str N` | The agent | Cannot say | 13-v12, 13-v14 |
| `x:` with 2^64 + 1, -2^63 - 1, `0x10000000000000000`, or `+N` | None | Cannot say | 13-v03, 13-v06, 13-v08, 13-v09 |
| A key of 1023 letters in quotes, 600 `é`, or 1024 letters and a space before the colon | None | Cannot say | 13-v19, 13-v22, 13-v23 |
| A plain key of 1025 letters in braces or in an inner map | None | Cannot say | 13-v20, 13-v21 |

`Limit` in `copilotflow.py` has both limits. Copilot refuses the plain integer 2^64, as a value and as a key. It takes 2^63 as a value.
The runs show no rule for the other integers from 2^63 on, so xchg cannot say them, in any spelling and with either sign, or 2^63 as a key.
Copilot refuses a plain key of more than 1024 ASCII letters, digits, `-`, and `_` at the top level. xchg counts the bytes before the
colon, with quotes and a space. Each run with a long key fits that count. But only keys of ASCII letters, plain or in quotes, have runs on both sides of
the limit, and the quotes have one on each side. So xchg cannot say a longer key in quotes, in braces, in an inner map, with another character, or
with a space before its colon. An integer in quotes is a text, and a value has no limit of length that a run shows.

In brackets, the limit is only for a word that is the whole plain value: after it comes a comma, the closing bracket, a comment after a space, or, in a list, a
colon on its line with a space or a line break after it. YAML reads `N#c`, `N ?a`, and `N :a` as one text each. xchg cannot say any word before such a mark, and the three runs with an integer
are too few for a rule about the marks.

A fifteenth set has 15 files, for N in brackets after this rule. xchg says the same as Copilot for 8 of them, and cannot say the other 7:

| Line | Copilot | xchg | Run |
| --- | --- | --- | --- |
| `x: [N # c` and then `]`, `, a]`, or `b]` on the next line; `x: [N`, `# c`, `]` on three lines | None | Passed over | 15-w01, 15-w02, 15-w03, 15-w04 |
| `x: {a: N # c` and then `}` on the next line | None | Passed over | 15-w05 |
| `x: [N : a]`, `x: [N:` and then `a]` on the next line, `x: {N: a: b}` | None | Passed over | 15-w06, 15-w07, 15-w08 |
| `x: [N?]`, `x: {a: N#c}` | The agent | Cannot say | 15-w09, 15-w13 |
| `x: [N:]`, `x: [N [a]]`, `x: [N` and then `: a]` on the next line, `x: {a: N: b}`, `x: [N}]` | None | Cannot say | 15-w10, 15-w11, 15-w12, 15-w14, 15-w15 |

A sixteenth set has 12 files, for N in brackets in the places that had a certain answer and no run. xchg says the same as Copilot for all of them:

| Line | Copilot | xchg | Run |
| --- | --- | --- | --- |
| `x: [N` and then `a]` on the next line, which is one text | The agent | Registers | 16-y01 |
| `x: [N: ]`, `x: [N: , a]`, `x: [N ]`, and `x: [N` with a tab before `# c` and then `]` on the next line | None | Passed over | 16-y02, 16-y03, 16-y10, 16-y04 |
| `x: [[N]]`, `x: [{a: N}]`, `x: {a: [N]}`, `x: {a: {b: N}}`, `x: {N : a}` | None | Passed over | 16-y05, 16-y06, 16-y07, 16-y09, 16-y08 |
| `x: {a: N` and then `}` on the next line, `x: [a, N` and then `]` on the next line | None | Passed over | 16-y11, 16-y12 |

A `description` with a tab after it or in it registered too (runs k07 and k08). The log of the runs does not show
which text Copilot has for the tab in it. xchg keeps the tab, as `yamltext.py` reads it.

The `tools` line of an agent file limited the tools (runs f6 and f7). With `tools: [read, search]` the model was
offered `view`, `grep`, and `glob` in a delegated task. In a session that ran as the agent it was also
offered `skill` and `sql`, and `bash` was refused.

`copilot_agents` in `src/xchg/discovery.py` is the one parser of a manifest. It gives `CopilotAgents`, the
places that the manifest names, in their order. `copilot_registers` there compares them with the files of a
plugin, and only it says which files register. An ingest, `check`, and each projection ask both.
`copilotheader.py` is the one judge of a header: Copilot registers the file, passes over it, or xchg cannot
say.

- **Registers**: each value has a form that xchg knows, `description` is a text, also an empty one, and so is a
  `name`. The forms are plain, quoted, and block text, lists and maps in brackets or on lines of their own, each in
  another one too. Before the value of a top-level key, one anchor, `!!str` before a text, or `!!seq` before a `[` can
  stand. The bracket that ends a value can stand alone at the left edge. `copilotflow.py` reads the
  brackets. A word there can start with each character that is no mark of YAML, and with `-`. `SPACES` in `yamlspan.py` says what
  a space is for each reader of a header: the space, the tab, and the line break of YAML. Each other character that looks
  like a space, such as a no-break space, is a part of a word. A merge `<<` counts as another key when its value is one map in braces without `name`,
  `description`, or a backslash.
- **Passed over**: no frontmatter, no closing line, no `description`, a `description` or `name` that is null,
  a boolean, a number, a list, or a map, and a key that stands twice at the top level or in
  braces. Also a key with a plain
  value that has `: ` or ends with `:`, or with a value that is `-` or `?` alone or before a space. So is a value that
  starts with `@`, a backtick, or `%`, with a `*` that no name of an alias follows, such as `**/*.md`, or with an alias
  in a header without `&`. So is a string or a bracket that ends on the line of its key with `: ` after it, a string of
  a top-level key that no line of the header closes, and a tab before the first key or before the first content below a key. So
  is a plain key with its colon directly before a `}`, as in `{a:}`, and a string in double quotes with the two halves of a character, as
  in `\ud83d\ude80`. So are the plain integer 2^64 and a long plain key at the top level, by the limits above.
- **Cannot say**: everything else. A doubt in one place counts for the whole header. These forms have one:
  - a file that is not UTF-8, a first or last `---` with a space or text beside it, another line that starts with
    `---` or `...`, and two byte order marks;
  - a control character, a line break of YAML 1.1, a byte order mark, or another character that YAML refuses in the
    header;
  - a tab between a dash and its item, on a line without content, before a later line of a value, and before a line
    of a block whose first line has an indent;
  - a line, at the top or in an inner map, that is no plain `key: value`, such as an explicit key, `<example>`, a key
    with an escape, or a list as a key;
  - a line that is less deep than the first one of its block, a line in a list that is no item, and an item or a deeper line
    above the first key;
  - a merge with another value than a map in braces, with `name`, `description`, or a backslash in it, and two merges;
  - two keys of one map that can be the same one, such as `1` and `1.0`, a map on lines of its own below a key or in a list that
    states a key twice, and more than 32 lists and maps in each other, on lines of their own and in brackets
    together;
  - an alias beside an `&`, an alias with an unusual character in its name, an anchor that stands twice, has no value, or
    is not at a top-level key, and two marks before one value;
  - a tag that is not at a top-level key, `!!str` before a bracket or without a value, `!!seq` before something else than a
    `[`, and each other tag, also `!!map`;
  - a string that stays open in an inner map, a list, or brackets, a string that only a line of a later key closes,
    text after a string other than `: `, and an escape that YAML does not have, and half a character that stands alone or has eight digits,
    as in `\U0000d83d`;
  - a plain text with `: ` on a later line, with text below its comment, or with a mark of YAML at its start that no rule above
    has, such as `]` or `,`;
  - a block text with a line that is less deep than its first one, or with a deeper blank line above that;
  - a list or a map in brackets that does not end, that has text after it other than `: `, or that has a line at the left edge
    with more than its last bracket, or a line with `#` first there in a string;
  - in brackets, a pair in a list, a key without a colon on its line, any other key without a value, as in `{a: }`, `{a:, b: 1}`, and `{"a":}`, a comment in the middle of a word, an empty item, a `-` alone, an anchor, a tag, a `#`, a `?` or
    `:` before a mark, another mark of YAML at the start of a word, and a string with such an escape;
  - another integer from 2^63 on, `!!str` before one, and another key of more than 1024 bytes, by the limits above;
  - a plain `description` or `name` that is `UNMEASURED`, and a `description` of which xchg cannot read the text.

The verdict is only about the header. Copilot registers a file with a wrapped `tools` list, a comma after the last tool, or
`!!seq`, but xchg does not read the tools there, so an ingest rejects with `UNDECIDABLE_TOOLS`.

`unmarked` in `copilotheader.py` is the one place that removes a byte order mark, and only the first one. The judge, an
ingest, and a projection from Copilot read each agent file through it. So the description, the tools, and the instructions are
the same as without the mark. A projection to Copilot writes the bytes of the author with the mark, because Copilot
reads past it. A header that xchg writes has none. Another host gets the file without the mark, because no run shows that
it reads past one, and a `REWRITTEN` finding says so.

Copilot registers an agent with an empty `description`. `Agent.description` in the IR is never empty, so it has the
name of the agent. Ingest has no findings. A projection to Claude, Codex, or Pi writes the name and reports it as
`DERIVED`. Amp registers no agent, which a `REFERENCE_ONLY` finding says.

`resolve` in `copilotscalar.py` gives the kind of a plain value from these runs:

- A decimal integer is a number without a zero before another digit. `0` alone is a number.
- A float is a number when it is finite. So `1e400` is a text, and `1e309` too.
- `0x`, `0o`, and `0b` in lower case with digits of their base start a number, with a sign too: `+0x1F`, `-0b11`, and
  `-0o17` count as `-0x1F` does.
- `.inf` has a sign or none, and `.nan` has none. Only the three spellings of the runs count.
- Null and a boolean are only the words of the runs, and every other value is a text.

It gives `UNMEASURED` for these forms. The runs show no rule for the first, and no run covers the others:

- an integer of 2^63 or more in size, in any base;
- a float with a zero before another digit, such as `00.5` or `01e3`;
- a number after two signs, such as `+-12`;
- a sign after the prefix of a base, such as `0x-1F`.

In a scan, `x.agent.md` has its name before Copilot reads it. So when Copilot passes over it, `x.md` does not
register either. In a list, the first file of a name that Copilot can read registers.

**Ingest.** It takes the files that Copilot registers. The name of the component is that of the file, so the
`name` line stays only in the file. Every other file is a stored one.

- A value that Copilot refuses rejects with `UNSUPPORTED_AGENTS`: a number, an object without `paths`, and a
  path that is absolute or leaves the plugin. Copilot registers nothing for it, so the source is broken.
- An absent path that ends with `.md` rejects with `MISSING_COMPONENT`, like an absent hook file, although
  Copilot only registers nothing. Another absent path can be a directory and is accepted.
- A file that exists and that Copilot passes over, because of its name or its header, is
  accepted and gives no agent. Like every stored file, Claude can register it because of its place in
  `agents/`, and the projection reports that as `DERIVED`.
- The IR keeps the value of the author in `extensions.copilot.manifest`, unless a projection would write
  the same value. Without a value, it keeps `"agents": "DEFAULT"` in `extensions.copilot` when a
  projection would write one. So Copilot gets its manifest back.
- Another host reports the value as `DROPPED` only when the agents of the IR do not say the same, such as
  for an absent directory. It always reports the value of a catalog entry, and of an Agent Plugins
  manifest, which Copilot ignores.

**Projection to a legacy manifest.** Copilot registers each agent of the IR whose file ends with `.md` and has
a header that Copilot reads, in any directory, and no other file. Another agent is `REFERENCE_ONLY`. So is each agent after
the first one, in the order of the paths, whose files give one name on Copilot.

- With agents, the manifest lists their files. A file that is only stored stays a file.
- xchg writes a new header for an agent of another host when Copilot would not surely read the one that is
  there, such as `description: Use when: x` or `name: 3`. A name that Copilot reads as text, such as `0b`, stays. A `REWRITTEN` finding says so. When xchg cannot take the
  header apart, such as one with a key twice, the file stays as it is. The manifest then does not list it,
  and the agent is `REFERENCE_ONLY` with the reason.
- Without agents, the manifest gets `"agents": []` when a stored file would register by default, as in
  `codex-stored-components`. Otherwise it gets no value.
- A value that the IR keeps for the manifest is written when it registers exactly the agents. Any other
  one is replaced by the list, with a `DROPPED` finding. A `DEFAULT` that the rest of the IR contradicts
  rejects with `INVALID_EXTENSION`.

**Projection to an Agent Plugins manifest.** This happens only when the IR keeps the `$schema` of one. No
field names the agents there, so xchg writes none. The projection rejects with `UNSUPPORTED_MANIFEST` when
an agent of the IR is not directly in `com.github.copilot/agents/`, or when another `.md` file is. A run
that finds a field of this format which turns such a file off could remove the second rejection.

**Limit.** When the name of an agent in the IR is not the one that its file gives it on Copilot, such as
`x.agent` from `agents/x.agent.md` of Claude, no finding says so.

**No run covers** these forms:

- Another object with `paths`: one with a second key, an empty list, or something else than a list of paths.
  Neither does a run cover a boolean, or a list with something that is no path. An ingest rejects each one
  with `UNSUPPORTED_AGENTS`.
- One agent name from files in two directories, or from a file that a list names and another one that a
  scan finds. An ingest rejects it with `UNDECIDABLE_AGENTS`. A projection lists only one of the files.
- A header of which xchg cannot say what Copilot does, by the list above, frontmatter that does not start on
  a plain first line, and a file that is not UTF-8. An ingest rejects each one with `UNDECIDABLE_AGENTS`, or
  with the code of a fact that xchg cannot read there. A file that gets no name needs no decision.
- A key other than `description` that stands twice, a `:` at the end of a plain value, and `: ` in the value
  of another key. xchg applies the measured rule.
- A value of a key other than `description` and `name` that is good YAML and that Copilot could refuse, such as `model: 3`. xchg takes the
  file as an agent.
- A path in another spelling, such as `"."`, an empty text, or one with `..` that stays in the plugin. An
  ingest rejects it with `UNSUPPORTED_AGENTS`.
- A scan beside another place in one list, when the first file of a name in that scan has a bad header.
  xchg applies the rule of a single scan.
- A file `.MD` that a list names. xchg registers none.
- A symbolic link. xchg rejects each one in a plugin.
- For an Agent Plugins manifest, two files of one name and a file without frontmatter. xchg applies the rule of
  the legacy manifest.

### Preloaded skills

An agent can start with the whole text of some skills in its context. `Agent.skills` holds their
names in the order of the author. Each name is the name of a `SKILL` component of the same plugin,
and no name is there twice. `Plugin` checks both when it is built, so ingest and the IR decoder
reject the same lists, with `UNKNOWN_PRELOAD` and `DUPLICATE_PRELOAD`. One file states one list, so
two `AGENT` components of a plugin never share a path; the decoder rejects them with
`DUPLICATE_AGENT`. A `REMOTE` plugin has no components, because xchg never fetches it, so it has no
list to lose. A document that gives it one rejects with `INVALID_SHAPE`. `Ir.pkl` has the same rules.

The documentation of the hosts was read on 2027-01-01. No host session ran, so each row is a
documentation fact.

| Host | What the documentation says | The slot in xchg |
| --- | --- | --- |
| Claude | The agent key `skills` is a YAML list of skill names, also for the agents of a plugin. The full content of each listed skill is injected, for the first 32 distinct names. A missing skill is skipped with a warning in the debug log | Frontmatter |
| Copilot | The changelog of CLI 1.0.22 (2026-04-09): "Custom agents can now declare a `skills` field to eagerly load skill content into agent context at startup". The reference of VS Code for a custom agent file: an array of skill names, for the Copilot harness only | Frontmatter |
| Codex | No preload: "Skills inherit from the parent" | None |
| Pi | No built-in agents and no preload | None |
| Amp | No `skills` field was found, but the pages of Amp were not reached, so this is unconfirmed | None |

The documentation of Copilot disagrees with itself: the two GitHub reference tables of agent keys
have no `skills`. xchg follows the changelog, which names the version that added the key.

**Ingest.** `preload.py` is the only reader, for Claude and Copilot alike. `headerkey.py` finds the
key for it, and the keys `tools` and `model` by the same rules. The reader accepts a block list
with one plain name on each line, and a list in brackets on one line.

- Every other form of the value rejects with `UNDECIDABLE_PRELOAD`. Both hosts document a list, so
  a scalar such as `review, plan` is one of these forms: a reader that takes it for a string has
  one name, and a reader that splits it has two. A quoted name, and a plain value that a YAML
  reader can take for null, a boolean, a number, a date, or a time, reject too.
- The frontmatter around the key goes through `blockyaml.py`, like that of a skill. So a key below
  a quoted description that wraps rejects.
- A file without the key preloads nothing. When xchg cannot read its frontmatter as
  above, it does not guess, so it rejects each file in which a YAML reader could find the key. It
  looks for either of two forms:
  - A top-level line starts with `skills:`, quoted or not. Top-level means no deeper than the first
    line. So a line of a string that wraps to the left edge counts.
  - A top-level line starts with `{`, `<<`, `&`, `*`, `!`, or a `?` that stands alone, and the word
    `skills` is anywhere in the frontmatter where a whole scalar can be. There it starts a line, or
    follows a bracket, a comma, a `?` or `-`, an anchor, or a tag, and it ends the line or comes
    before a colon, a comma, a bracket, or a comment. A `?` can touch the word, because
    `{?skills: [review]}` states the key. So `description: "Audit skills: names"` above
    `<<: *b` does not reject, but it does when the sentence wraps in front of `skills`.

  The text after `---` or `...` on one line is a top-level line too, so
  `--- {name: critic, skills: [review]}` rejects. Those two marks and a `%` directive are not the
  first line that gives the depth. The search ends where xchg closes the frontmatter, at a `---`
  that stands alone on its line. A `---` with text after it, or a `...`, does not end it, so the
  word in a second YAML document counts, also when that document is indented. A `--- ` with only a
  space or a tab after it closes the frontmatter for some hosts. It ends the search when no plain
  `---` follows, because then no host reads the text below it as frontmatter. When a plain one
  follows, a host can read up to there, and so does the search. So a file still rejects when it
  has a `--- ` closing line, a `---` rule in its body, and above that rule a body line such as
  `* Check agents, skills, hooks.`. Without any closing line the search goes to the end of the
  file. YAML 1.1 ends a line at more characters than YAML 1.2, and the search looks at the lines of
  both.

  Readers disagree on a byte order mark below the first line. PyYAML takes it as content. libyaml
  skips it at the start of any line, and counts it as a column. The search follows both, so these
  reject: `skills: [review]` after a mark, and ` skills: [review]` below `name: x` after a mark,
  where the space and the mark have the same width.

  A line that starts with `#` can be text of a string that wraps. Such a string opens on a line
  above and ends at a quote of the same kind, so the search reads the line only from a quote on
  that a line above has too. Otherwise no reader finds the key in the line, so
  `# Ask, skills: don't` below `{name: critic}` does not reject. A `#` after a byte order mark is
  content for PyYAML, so the search reads that whole line.

  The search does not parse YAML. So a file in which no host finds the key rejects too, when the
  word has one of the two forms but is:
  - text of a longer scalar: a string that wraps in front of the word, a block scalar, or
    `skills:review` without a space;
  - in a comment at the end of a line, or in a `#` line after a quote that a line above has too;
  - a key of an inner mapping, as in `{metadata: {skills: 3}}`;
  - a whole value or list item, as in `{tags: [skills]}`, or a whole document;
  - in text that is not YAML, such as a bracket that does not close;
  - in the body, when the frontmatter has no closing line, or when its closing line has a space at
    the end and a `---` rule stands below the word;
  - a top-level key that the host does not get: in a document that it does not read, or in a
    mapping that its reader refuses, as in `!!str {skills: [review]}`.
- A name that is no skill of the plugin rejects. This is how `invocation` treats an input that the
  IR cannot hold, and ingest has no findings. Claude would skip such a name.

**Projection.** Claude and Copilot get the list of the IR in the block form, in the header that
[Facts of an agent](#facts-of-an-agent) describes. A file that already states exactly this list, in
either form, keeps it. A list with a name that the file cannot state as plain text, such as `true`,
rejects with `UNDECIDABLE_PRELOAD`. A host
without a slot gets one `DROPPED` finding for each agent that preloads a skill, with the agent and
the names. Codex gets [a file of its own form](#agent-files-of-codex), and the agent file is copied as
it is to the others. Codex and Amp do not register the agent. Pi registers a
prompt that xchg converts from it, and the prompt does not hold the list.
[The profile](#agent-profiles-of-pi) of an agent with a tool limit names the skills.

A host finds a preloaded skill by its name. When the target registers no such skill of the plugin,
because it does not look in that directory or the directory has another name, the name leaves the
file with a `DROPPED` finding. So the projection ingests on its target. When the target does not
register the agent itself, because of its directory, the `DROPPED` finding names the whole list. An agent file that only the target
registers has no list in the IR. Its `DERIVED` finding names what it preloads, and a list that
ingest would reject rejects the projection with the same code.

**Limits.**

- The documentation of Claude does not say whether an agent of a plugin names a skill of its own
  plugin as `review` or as `review-kit:review`. Its example has plain names. xchg reads and writes
  plain names, and the other form rejects with `UNKNOWN_PRELOAD`. This is unverified natively.
- The IR cannot name a skill of another plugin, of the user, or of the project. An agent that
  preloads one rejects at ingest. The same is true for a skill below a `skills` path that xchg
  carries unread.
- xchg knows a skill by the name of its directory. A different `name` in `SKILL.md` has no effect.
- A list of more than 32 names is written whole. No finding says that Claude reads only the first
  32.
- The IR has no delegation class for an agent, because no host has a parameter for one. The other
  keys of an agent file, such as `color`, are copied and have no field in the IR.

### Checks of a tree

**Normal form.** `check` applies the same-host round trip to any tree, in memory. A tree is
not normal when the projection must add or merge a value: a Claude catalog without the owner
that Claude requires, or two Claude hook files that become one. The directory of a plugin is
never a reason. It
compares the two typed marketplaces whole, so a fact added to one component kind is
covered as soon as a host ingests it. The law is about the IR: it does not compare
payload bytes or JSON formatting, and it does not show that a host loads the tree. How a
host resolves a name that two plugins register is unverified natively, so `check` reports
`DUPLICATE_NAME` and does not reject it. The finding covers only plugins with components: a
`REMOTE` plugin has none, so a skill name that it shares goes unreported.

**Hooks outside the model.** A same-host projection copies a hook file and does not read it. `check`
also reads each hook file that a Claude, Codex, or Copilot tree registers, which is each `HOOKS`
component of the IR. It reports one `UNREAD` finding for each value that `parse` gives as
`Unmodeled`; see [Hook bindings](#hook-bindings). The same host gets the value back unchanged. A
projection to another of these three hosts reports it as `DROPPED` with the same subject.

- The detail has `UNMODELED` and the feature, such as `POWERSHELL` or `EXTRA_FIELD`.
- A part of a command makes that command unread, and the subject names its first such part. A reason that is
  about the whole entry comes once.
- A field of the file that belongs to no hook is a value of its own. It stays in the file on another
  host only when something else uses the file.
- A hook that reads as `SpellingOnly` or `Respelled` has no finding, because a binding states it.
- A registered hook file that `parse` rejects as malformed rejects the `check`, with the code and
  the message of a projection to another of these hosts. `check` accepted such a file before it read
  hook files. The `codex-malformed-hooks` case has one.
- A hook file that the host only stores is not read. One at a default place of the host is registered,
  so it is read.
- Amp and Pi register no hook file, so `check` adds nothing there.
- `check` does not read a `hooks` value that the IR keeps in `extensions`. That is an object or a
  list in the manifest of a Claude or Copilot plugin, or any `hooks` key of a catalog entry. No
  finding names such a value. A hook file that it hides has one, as the next section says.

A consumer who allows no `UNREAD` finding has a build that refuses each hook outside the model in
the files of the `HOOKS` components. The exit code of `check` stays 0 with findings, so the build
must read them. The `codex-unread-hooks` case has two `UNREAD` findings in two files.

### Hooks of a Claude entry

`ClaudeHooks` in `src/xchg/discovery.py` is the one author of which hook files Claude loads, and
`read` in `src/xchg/claudehooks.py` is the one reading of the entry. An ingest, `check`, each
projection, and the `HIDDEN_HOOKS` rule ask them. This was measured with Claude Code 2.1.358, by
`claude plugin details`, which lists hooks, and by `claude --init-only`, which runs those of
`SessionStart` and `Setup`. Each cell below was seen in a run, except the two that say otherwise:

| `plugin.json` | `hooks` of the entry | `hooks/hooks.json` | Another hook file |
| --- | --- | --- | --- |
| absent | none, or `{}` | Runs | Nothing can name it, so there was no run |
| absent | a path or a list, which Claude reports as an error | Runs | Is refused |
| absent | an object with an event, also with an empty list | Is replaced | Nothing can name it, so there was no run |
| present | any of these | Runs, except an event that the object of the entry has too | Runs when `plugin.json` names it, with the same exception. Seen with an object in the entry |

With a `plugin.json`, a path or a list in the entry is an error too, and with `strict: false` in the
entry a `hooks` object, also `{}`, keeps the whole plugin from loading: "Plugin p has conflicting
manifests". The vendor page says the same. xchg does not model that, and reads such a plugin as if the
key were absent.

- A replaced `hooks/hooks.json` is no component for an ingest. The file is copied, and `check` and each
  projection report it as `REFERENCE_ONLY`. The `claude-entry-hooks` case has one.
- On Codex and Copilot the file would be at a default place, so a projection to them rejects. The
  `claude-stored-hooks` case has one.
- The IR has no component for the inline hooks. Another host loses them, and the `DROPPED` finding
  names their events and says that they do not run there.
- Without a `plugin.json`, a projection to Claude never writes the path of a hook file into the entry.
  The inline hooks of the entry stay, and a component that Claude then does not load is
  `REFERENCE_ONLY`. The `ir-entry-hooks` case has one.
- A file `.claude-plugin/plugin.json` that such a plugin stores would change what Claude loads, so it
  rejects with `OUTPUT_CONFLICT`. Only an IR document of another origin gets there. The
  `ir-stored-claude-manifest` case has one.

With a `plugin.json`, an event that the entry also has runs only the hooks of the entry, also when its
list there is empty. An ingest still takes the whole file as a component, so another host gets hooks of
that event that Claude did not run. `check` and a projection to Claude name these events of the file in
a `REFERENCE_ONLY` finding, and every other projection in a `DERIVED` one. `HIDDEN_HOOKS` does not use
the exception: it also rejects when the entry has every event of the file, where the new `plugin.json`
would uncover nothing.

### Hooks of a Claude manifest

`refused` in `src/xchg/claudehooks.py` says with which `hooks` Claude does not install the plugin.
This was measured on 2027-01-02 with Claude Code 2.1.358 through `bin/live`. Each plugin had a
`hooks/hooks.json` for four events, and the session ran the fake model:

| `hooks` in `plugin.json` | Claude |
| --- | --- |
| absent, `{}`, `[]`, or `[{}]` | Runs the default file |
| an object with hooks, `"./extra.json"`, or a list with one of these | Runs the default file and the other hooks. A file that a list names twice runs once |
| `"./gone.json"` without such a file, a file that is not JSON, an object with an unknown event or a value that is no list | Runs the default file |
| `null`, a number, a boolean, `""`, `"extra.json"`, a path that does not end in `.json` as written here, or a list with such an item or with a list | Refuses to install the plugin: `has an invalid manifest file`, `Validation errors: hooks` |

In the catalog entry Claude refuses the same values: `This plugin's marketplace entry is invalid`. It was run
there with most of them, with and without a `plugin.json`. The items of a list were run only beside one, except `[5]`. There Claude also reads the shape of inline hooks, alone and in a list. These
ran beside a `plugin.json`:

| Inline hooks in the entry | Claude Code 2.1.358 |
| --- | --- |
| `{"Stop": 5}`, `{"Stop": null}`, `{"Stop": [5]}`, `{"Stop": [{}]}`, `{"Stop": [{"hooks": [{}]}]}`, `[{"Stop": 5}]`, `{"hooks": {"Stop": [...]}}` | Refuses to install the plugin |
| An event that Claude does not know, or a hook with the `type` `other` | Refuses to install the plugin. xchg accepts one with a list of well-formed groups, because it does not know each event and type of Claude |
| `{}`, `[]`, `[{}]`, `{"Stop": []}`, `[{"Stop": [...]}]`, `"./extra.json"`, `["./extra.json"]` | Installs the plugin. What runs is in [Hooks of a Claude entry](#hooks-of-a-claude-entry) |

No hook of a refused plugin runs. So for a plugin whose files are in the marketplace, an ingest rejects what
Claude refuses with `UNSUPPORTED_HOOKS`, and so does a projection to Claude that would write it, as for a hook
file of Codex at `hooks/guard`. The cases `claude-entry-hooks-path-without-json`
and `codex-hook-file-without-json` have one each. When an IR by
hand from Claude keeps such a value, or has a hook component whose path does not end in `.json`, a projection to
any host rejects with `INVALID_EXTENSION`.

xchg rejects some values with which Claude installs the plugin. They are about a single path in
`plugin.json`, which an ingest gives as a component. A path that leaves the plugin is `UNSAFE_PATH`. Without the
named file a projection rejects with `MISSING_COMPONENT`, and a file that is not JSON rejects when a projection
or `check` reads it. A list stays as it is.

### Default places of hook files

Three hosts load a hook file that no manifest names. `location` in `src/xchg/discovery.py` is the one
author of these places, for an ingest and for a projection, and `hooks_rule` there says which value of a
manifest replaces them:

| Host | Place | What replaces it | Basis |
| --- | --- | --- | --- |
| Claude | `hooks/hooks.json` | No manifest. Without one, the inline hooks of the entry | Measured, see the section above |
| Codex | `hooks/hooks.json` | In `hooks` of the manifest, a path that starts with `./` or a list of such paths | Run with Codex 0.180.0 and a scripted model provider, 2027-01-01 |
| Copilot, legacy manifest | `hooks.json` or `hooks/hooks.json` | In `hooks` of the manifest, a path to a file that exists, or inline hooks | Run with Copilot CLI 1.0.129 and a scripted model provider, 2027-01-01 |
| Copilot, Agent Plugins manifest | `com.github.copilot/hooks/hooks.json`. With version 1.1.0 also a root `hooks.json`, which xchg rejects | Nothing | Run with Copilot CLI 1.0.129 and a scripted model provider, 2027-01-01, with versions 1.0.0 and 1.1.0 |

Codex gives other `hooks` values a meaning that xchg does not model. Codex 0.180.0 did this, and an
Agent Plugins `$schema` in the manifest changed nothing:

| Value of `hooks` | What Codex 0.180.0 ran |
| --- | --- |
| `null`, `[]` | The default file |
| A path without `./` | The default file. In a list, it ignored only that item |
| An event map without an outer `hooks` key | The default file |
| An object with an outer `hooks` key, alone or in a list | The hooks in the value, and not the default file |
| `{}`, `[{}]`, `[null]`, or a list with a path and an inline object | No hook, without a message |
| A path with `./` to a file that is absent | No hook of that path, and not the default file |

`codex_hooks` in `src/xchg/discovery.py` is the one parser of this value. An ingest rejects each form
that xchg does not model with `UNSUPPORTED_HOOKS`, also without a default file, and the message says
what Codex did. A projection to Codex rejects such a value of an IR document with `INVALID_EXTENSION`.
`null` and `[]` are the exception: without a default file they say the same as no value, so xchg accepts
them there, and an ingest keeps none. Beside a default file an ingest rejects them with
`UNSUPPORTED_HOOKS`, and a projection with `STORED_HOOKS`. A value that no run covers, such as a number,
rejects like the others.

Of Copilot CLI 1.0.129, xchg does not model these results:

- With both legacy files, it ran only `hooks.json`, without a message.
- With a path to an absent file, it ran the default `hooks.json`. So each projection from Copilot rejects
  with `INVALID_EXTENSION` when the IR keeps such a path beside a default file, and
  a path in a source rejects with `MISSING_COMPONENT`.
- Inline hooks ran as an event map. In an object with an outer `hooks` key no hook ran, and no default
  file. xchg registers neither form as a component, and another host reports the value as `DROPPED`.
- With an Agent Plugins 1.1.0 manifest it also ran a root `hooks.json` in the portable form, which has a
  `$schema` and entries with `command` and `args`, beside the file in `com.github.copilot`. So a root
  `hooks.json` in such a plugin rejects with `UNSUPPORTED_HOOKS`, in an ingest and as a stored file in a
  projection, whatever its form. With 1.0.0 it did not run the root file, so xchg only copies it.

For an empty value, `null`, or a list, no page of Copilot says what it does, and no run covers it.

`copilot_manifest` reads the format of a Copilot manifest from its `$schema`. It applies to Copilot
only: the same `$schema` in a manifest of Codex or Claude says nothing about its hooks. Copilot
"recognizes the canonical `$schema` values for Agent Plugins" 1.0.0 and 1.1.0, and "a manifest without
one of these exact values uses the legacy format".

- In an Agent Plugins manifest, `hooks` is no field: "Unknown top-level fields are reported and
  ignored." Copilot CLI 1.0.129 did that. So an ingest registers only the file in `com.github.copilot`.
  The value stays in the extension, and another host reports it as `DROPPED`. The `copilot-agent-plugin`
  case has an ignored `hooks.json`.
- Copilot rejects a plugin with another version of Agent Plugins, so xchg rejects it with
  `UNSUPPORTED_MANIFEST`. With 2.0.0, Copilot CLI 1.0.129 loaded nothing. That a URL below
  `https://agent-plugins.org/schemas/` is such a version is an assumption.
- For Copilot, xchg writes the manifest fields that the IR keeps for Copilot. So a plugin that had an
  Agent Plugins manifest there gets its `$schema` back, as in the `copilot-agent-plugin` case. An IR
  document that keeps no such `$schema` for Copilot, such as an ingest from another host, gets a legacy
  manifest. An IR document with the `$schema` and a hook file at another place than
  `com.github.copilot/hooks/hooks.json` rejects with `UNSUPPORTED_MANIFEST`.
- Only the hooks and the [agents](#agents-that-copilot-registers) of this format are modeled. Its fixed `skills/`, its `mcp.json`, and the
  commands, rules, and LSP servers in `com.github.copilot` are not, so such files are only copied. Nor
  is the `plugin.json` at the root that Codex reads `extensions.com.openai` from.
- Copilot ignores the `skills` field of such a manifest, but xchg still registers the skills that it
  names, so another host can get skills that Copilot did not load.

Copilot has more than one place for a manifest, and xchg reads only the `plugin.json` at the root. The
page gives the order "`.plugin/plugin.json`, `plugin.json`, `.github/plugin/plugin.json`, or
`.claude-plugin/plugin.json`" for legacy plugins, and a root manifest of Agent Plugins "takes
precedence" over the others. Copilot CLI 1.0.129 kept this order. So a legacy manifest at the root
beside a `.plugin/plugin.json` rejects with `UNSUPPORTED_MANIFEST`, because xchg cannot say what Copilot
loads. A projection to Copilot rejects the same when the plugin stores a file there, because Copilot
would read it in place of the written manifest. A plugin whose only manifest is at
`.github/plugin/plugin.json` or `.claude-plugin/plugin.json` loads in Copilot, and xchg rejects it with
`MISSING_FILE`.

A catalog entry of Copilot may have `hooks` too: "Path to hooks configuration or inline hooks object."
But in Copilot CLI 1.0.129 the value never ran: not as a path or inline, alone or beside files, with
`strict: false`, or without a manifest. The default file or the `hooks` of the manifest ran instead. The
page and the run disagree, so xchg does not model the value beside a default file, and rejects the two
together with `UNDECIDABLE_HOOKS`. In each other plugin it keeps the value for Copilot, and another host
reports it as `DROPPED`. The runs had legacy plugins only.

- An ingest takes the file at such a place as a component. When a Copilot manifest has a value that no
  page explains, and there is a file at such a place, it rejects with `UNDECIDABLE_HOOKS`.
- The extension of the host then has `"hooks": "DEFAULT"`, so a projection to the same host writes no
  `hooks` value that the author did not write. An IR document in which the mark has another value, or
  stands beside a `hooks` value of the manifest or without exactly one hook component at such a place,
  rejects with `INVALID_EXTENSION` in a projection to that host. An Agent Plugins manifest needs no
  mark.
- A projection rejects with `STORED_HOOKS` when it would leave a file at such a place that the target
  loads and that xchg did not register there. That is any stored file, whatever its origin. With a hook
  component for the target, Codex and Copilot get a `hooks` value, which replaces the default, so the
  file is copied. Claude rejects also then.
- So does a source file at `hooks/hooks.json` when Copilot can hold none of its hooks. Nothing is
  written to `hooks.json` then, and Copilot would load the file of the origin, whose hooks the findings
  report as `DROPPED`.
- A legacy Copilot plugin with a file at both places and no `hooks` value rejects with
  `UNDECIDABLE_HOOKS`, in an ingest and so in `check` and every projection. Copilot CLI 1.0.129 ran only
  `hooks.json`, and xchg does not model that. An earlier xchg carried both as stored files.

**Slopsentral's policy becomes input.** Slopsentral computes a Codex category, brand
color, or default prompt and writes it to `extensions.codex`. xchg emits it and
derives nothing. The source graph, evidence checks, and adapter text stay in
Slopsentral.

### Default places of MCP files

Claude Code 2.1.358, Codex 0.180.0, and Copilot CLI 1.0.129 started these servers on 2027-01-02, for a plugin that has a
`.mcp.json`:

| `mcpServers` in `plugin.json` | Claude | Codex | Copilot |
| --- | --- | --- | --- |
| absent | those of `.mcp.json` | those of `.mcp.json` | those of `.mcp.json` |
| a path such as `./servers.json` | those of both files | those of the named file | those of `.mcp.json` |
| an object | those of both | those of the object | those of `.mcp.json` |
| a list | those of `.mcp.json` and of each item | those of `.mcp.json` | those of `.mcp.json` |
| a path to an absent or broken file | those of `.mcp.json` | none | those of `.mcp.json` |
| `servers.json`, without `./` | does not install the plugin | those of `.mcp.json` | those of `.mcp.json` |
| a path with `..`, such as `./a/../servers.json` | those of `.mcp.json` | those of `.mcp.json` | those of `.mcp.json` |
| null, a number, or a path outside the plugin | not run | those of `.mcp.json` | not run |

Copilot has a second default place, `.github/mcp.json`. It starts the servers of one source: the first usable one of `.mcp.json`,
`.github/mcp.json`, and then the value of the manifest. On 2027-01-02 these plugins ran on Copilot 1.0.129:

| `.mcp.json` | `.github/mcp.json` | `mcpServers` in `plugin.json` | Copilot starts the servers of |
| --- | --- | --- | --- |
| absent | usable | absent | `.github/mcp.json` |
| absent | usable | a path to another file, or an object | `.github/mcp.json` |
| absent | usable | `./.github/mcp.json` | `.github/mcp.json` |
| absent | with a wrong entry | a path to another file | the named file |
| usable | usable | absent | `.mcp.json` |
| with a wrong entry | usable | absent | `.github/mcp.json` |
| without a server | usable | absent | none |

Other arrangements with `.github/mcp.json` had no run, such as a list in the manifest, a file that is no JSON, or an object
beside a file with a wrong entry. xchg takes the same order for them, and that is unverified.

Claude and Codex do not read `.github/mcp.json` by its place, so their manifest names the file when Copilot starts it. Claude
also reads `.mcp.json`. So a plugin with a broken `.mcp.json` beside the other file rejects with `STORED_SERVERS` for Claude,
because xchg does not model which broken files start nothing there. Remove the broken file.

A plugin of another host can have `.github/mcp.json`, such as a copy of a whole repository. Copilot would start
servers that the origin does not. So the projection to Copilot rejects with `STORED_SERVERS` when the output has no
usable `.mcp.json`, and the file is usable and states a server, has another field and no `mcpServers`, or takes the place of
another MCP file.

A file is not usable when it is absent, is no JSON object, or has a wrong entry. Each of these made an entry wrong in a run: no
command and no URL, an `env` or a header that is no text, `args` that are no list of texts, a `cwd` that is no text, an
unknown `type`, a `timeout` that is no whole number above 0, `tools` that are no list of texts, and null for one of these or
for `disabled`.

A `url` is wrong when it is no URL by the rules of the web, as `new URL` of JavaScript has them. 33 forms had a run. Copilot checks
the text before it replaces a variable. So `http://${HOST}:8080/x` is fine, and `${BASE}/x`, `http://a:${PORT}/x`, and
`http://${HOST:-localhost}:8080/x` are wrong. Copilot gets no server with such a URL, and the finding `DROPPED` names it.
`src/xchg/weburl.py` has the rules. `new URL` in Node 22 gave the same answer for each of the 290,000 random texts on which it
has one. It has none for some international domain names, such as one with a letter that is written from right to left. Then
Copilot does not get the server, and a Copilot plugin with it rejects with `UNSUPPORTED_SERVERS`.

Three forms do not spoil the file: an entry with an empty command starts nothing and the others
start, an empty `cwd` is the directory of the session, and the others start beside an HTTP server with one header in two cases.
A file without servers, such as `{}`, is usable too.

When two sources on Claude have a server with one name, the manifest wins over `.mcp.json`, and a later item of a list
wins over an earlier one. An entry of the named file that Claude cannot start, such as one with a URL and no `type`, or an
empty one, does not win: the server of `.mcp.json` started in each of ten runs. The others are an entry
that is a number, an empty command, `args` that are a text, a number in `env`, and the types `odd`, `local`, and `websocket`. The types
`ws`, `sse-ide`, `ws-ide`, `sdk`, and `claudeai-proxy` do win, in one run each on 2027-01-02. xchg models none of these five,
so a server with one is `DROPPED`, and so is the server of `.mcp.json` with its name. The same holds for an empty `url` with
the type `http` or `sse`, also in one run each. Codex starts one server for each name in
the whole session, also across plugins.

So the IR has an `MCP` component for each default file and for the file that the manifest names, when the host starts it.
Claude's `.mcp.json` comes first. Claude passes over a named file that is absent or broken, and the value then stays in
`extensions`. A path without `./` rejects with `UNSUPPORTED_SERVERS` for Claude.
`mcpServers` in `extensions.codex` or `extensions.copilot` is `DEFAULT` when that host starts a default file although its manifest does
not name it, and a projection to the same host then adds no field.

- **To Claude or Copilot.** They would start a `.mcp.json` that Codex does not start, and no manifest keeps them from that. So the
  projection rejects with `STORED_SERVERS`. Remove the file, or name it in the manifest. With an object in the manifest it
  does not reject, because the output then has the servers of the object in that file.
- **From Claude to Codex or Copilot.** They start one MCP file. When Claude starts two, `.mcp.json` of the output gets the
  servers of both. A name in both is the server of the named file, also when that server cannot run on the target and is
  `DROPPED`. When Claude cannot start the one of the named file, it is the server of `.mcp.json`. A `REWRITTEN` finding says where
  the servers are.
- **From Amp or Pi.** They start no MCP file of a package, so a stored one rejects with `STORED_SERVERS` for Claude, Codex,
  and Copilot. For Amp this had no run. A file without a server is no reason to
  reject, and in a package for Pi that xchg writes, the file has only the servers that Pi starts.
- **With an Agent Plugins manifest of Copilot**, no run shows an MCP file that Copilot finds by its place, so xchg takes none.

An IR document of Claude, Codex, or Copilot without a component for a default file that its host starts rejects with
`STORED_SERVERS` too. A composed plugin has no origin that starts its files, so it rejects only for a target that would start
the file, which is Claude, Codex, or Copilot. Add an `MCP` component for the file.

**Inline servers.** The IR has no component for the servers that a manifest states itself, so the value stays in `extensions`,
and the same host gets it back as it is. For another host, `Builder.plugins` gives the plugin a `.mcp.json` with each
server that the origin starts, and then each rule for a file holds. `src/xchg/inlineservers.py` says which ones:

- **Claude.** Those of `.mcp.json`, then those of each item of the value, and a later one wins for one name. An item is an
  object or a path to a file. Without a `plugin.json`, the value of the catalog entry counts in the same way.
- **Codex.** Only those of the object. Codex reads no list.
- **Copilot, legacy manifest.** Those of the object, only without a usable default file.

A finding `REWRITTEN` names the field and each server that another one replaces. That server did not run before, so it is
no loss. `DROPPED` names a file that the origin passes over. Amp
gets the file, which it does not load. In these cases the value stays in `extensions` with a
`DROPPED` finding, and a stored `.mcp.json` that only the target would start still rejects with `STORED_SERVERS`:

- A list has another item, such as a path to a bundle or one with `..`. No run has such an item. Codex and Copilot then
  still get the servers of `.mcp.json`, also one that a readable item of the list replaces.
- The manifest of Copilot is an Agent Plugins manifest. No run shows that Copilot starts the servers of its object.
- `.mcp.json` is a hook file of the plugin. Codex starts no hook of a file that also has servers. A server of this file
  that an inline one replaces then still goes to the target.
- The IR has an `MCP` component that the manifest beside the value contradicts.

These runs of Claude 2.1.358 are from 2027-01-02. Of two objects in a list, the server of the later one started. In a list, a file
in `.claude-plugin/` and a path such as `././named.json` counted, and an absent or broken file was passed over. An
inline server that Claude cannot read stops the whole plugin with `mcpServers: Invalid input`, so xchg rejects it with
`UNSUPPORTED_SERVERS`:

| Inline server | Claude 2.1.358 |
| --- | --- |
| No `type` and a `url`, no field, a number, or an empty `command` | Does not install the plugin |
| `args` is a text, has a number, or is `null` | Does not install the plugin |
| `env` has a number, or `env`, `headers`, or `type` is `null` | Does not install the plugin |
| `type` is `odd` or `local`, or `stdio` without a `command` | Does not install the plugin |
| `type` is `http` without a `url`, with a number as `url`, or with a number in `headers` | Does not install the plugin |
| `command` and `url` without a `type`, a `command` of one space, `type` is `streamable-http`, or a name with a dot and a space | Installs it, and the other server starts |
| `type` is `http` and `url` is empty | Installs it. In place of a server of `.mcp.json` with its name, neither starts |

In a list and in a catalog entry, these had a run and gave the same: a URL without a `type`, a number, an empty
`command`, `args` as a text, and the type `odd`. The live case `claude-inline-servers` covers an object and a path in a
list on Claude, Codex, Copilot, and Pi. The rule for an object of Codex or Copilot comes from the table above, and no
live case converts one.

## What each host accepts

The table has every set of states that the policy files of one skill can be in, with the
policy that ingest reads from it or the code that it rejects with. The first column is the
`invocation` in `skill.json`. The next two are the keys in the `SKILL.md` frontmatter. An
`agents/openai.yaml` without a policy allows implicit invocation. A test writes the table, so
it changes only with the behavior.

One decision needs its reason. On Codex, a `skill.json` that says `MODEL_ONLY` is accepted
beside a `SKILL.md` that says nothing, with an `agents/openai.yaml` that allows implicit
invocation or with none. The other hosts reject the same files, because there an absent
`user-invocable` means that the user may start the skill. Codex has no way to state that
the user may not, so nothing in such a tree contradicts the file. A rejection would refuse a
tree for a fact that its host cannot express, and `UNSUPPORTED` reports the loss instead.

| `skill.json` | `disable-model-invocation` | `user-invocable` | `agents/openai.yaml` | Claude, Copilot, Amp, Pi | Codex |
| --- | --- | --- | --- | --- | --- |
| no file | absent | absent | no file | IMPLICIT | IMPLICIT |
| no file | absent | absent | allows | IMPLICIT | IMPLICIT |
| no file | absent | absent | forbids | CONFLICTING_POLICY | EXPLICIT_ONLY |
| no file | absent | false | no file | MODEL_ONLY | IMPLICIT |
| no file | absent | false | allows | MODEL_ONLY | IMPLICIT |
| no file | absent | false | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| no file | absent | true | no file | IMPLICIT | IMPLICIT |
| no file | absent | true | allows | IMPLICIT | IMPLICIT |
| no file | absent | true | forbids | CONFLICTING_POLICY | EXPLICIT_ONLY |
| no file | false | absent | no file | IMPLICIT | IMPLICIT |
| no file | false | absent | allows | IMPLICIT | IMPLICIT |
| no file | false | absent | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| no file | false | false | no file | MODEL_ONLY | IMPLICIT |
| no file | false | false | allows | MODEL_ONLY | IMPLICIT |
| no file | false | false | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| no file | false | true | no file | IMPLICIT | IMPLICIT |
| no file | false | true | allows | IMPLICIT | IMPLICIT |
| no file | false | true | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| no file | true | absent | no file | EXPLICIT_ONLY | IMPLICIT |
| no file | true | absent | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| no file | true | absent | forbids | EXPLICIT_ONLY | EXPLICIT_ONLY |
| no file | true | false | no file | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| no file | true | false | allows | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| no file | true | false | forbids | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| no file | true | true | no file | EXPLICIT_ONLY | IMPLICIT |
| no file | true | true | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| no file | true | true | forbids | EXPLICIT_ONLY | EXPLICIT_ONLY |
| IMPLICIT | absent | absent | no file | IMPLICIT | IMPLICIT |
| IMPLICIT | absent | absent | allows | IMPLICIT | IMPLICIT |
| IMPLICIT | absent | absent | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | absent | false | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | absent | false | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | absent | false | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | absent | true | no file | IMPLICIT | IMPLICIT |
| IMPLICIT | absent | true | allows | IMPLICIT | IMPLICIT |
| IMPLICIT | absent | true | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | false | absent | no file | IMPLICIT | IMPLICIT |
| IMPLICIT | false | absent | allows | IMPLICIT | IMPLICIT |
| IMPLICIT | false | absent | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | false | false | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | false | false | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | false | false | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | false | true | no file | IMPLICIT | IMPLICIT |
| IMPLICIT | false | true | allows | IMPLICIT | IMPLICIT |
| IMPLICIT | false | true | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | true | absent | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | true | absent | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | true | absent | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | true | false | no file | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| IMPLICIT | true | false | allows | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| IMPLICIT | true | false | forbids | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| IMPLICIT | true | true | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | true | true | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| IMPLICIT | true | true | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | absent | absent | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | absent | absent | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | absent | absent | forbids | CONFLICTING_POLICY | EXPLICIT_ONLY |
| EXPLICIT_ONLY | absent | false | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | absent | false | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | absent | false | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | absent | true | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | absent | true | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | absent | true | forbids | CONFLICTING_POLICY | EXPLICIT_ONLY |
| EXPLICIT_ONLY | false | absent | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | false | absent | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | false | absent | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | false | false | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | false | false | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | false | false | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | false | true | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | false | true | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | false | true | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | true | absent | no file | EXPLICIT_ONLY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | true | absent | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | true | absent | forbids | EXPLICIT_ONLY | EXPLICIT_ONLY |
| EXPLICIT_ONLY | true | false | no file | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| EXPLICIT_ONLY | true | false | allows | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| EXPLICIT_ONLY | true | false | forbids | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| EXPLICIT_ONLY | true | true | no file | EXPLICIT_ONLY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | true | true | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| EXPLICIT_ONLY | true | true | forbids | EXPLICIT_ONLY | EXPLICIT_ONLY |
| MODEL_ONLY | absent | absent | no file | CONFLICTING_POLICY | MODEL_ONLY |
| MODEL_ONLY | absent | absent | allows | CONFLICTING_POLICY | MODEL_ONLY |
| MODEL_ONLY | absent | absent | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | absent | false | no file | MODEL_ONLY | MODEL_ONLY |
| MODEL_ONLY | absent | false | allows | MODEL_ONLY | MODEL_ONLY |
| MODEL_ONLY | absent | false | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | absent | true | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | absent | true | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | absent | true | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | false | absent | no file | CONFLICTING_POLICY | MODEL_ONLY |
| MODEL_ONLY | false | absent | allows | CONFLICTING_POLICY | MODEL_ONLY |
| MODEL_ONLY | false | absent | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | false | false | no file | MODEL_ONLY | MODEL_ONLY |
| MODEL_ONLY | false | false | allows | MODEL_ONLY | MODEL_ONLY |
| MODEL_ONLY | false | false | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | false | true | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | false | true | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | false | true | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | true | absent | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | true | absent | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | true | absent | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | true | false | no file | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| MODEL_ONLY | true | false | allows | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| MODEL_ONLY | true | false | forbids | UNINVOCABLE_SKILL | UNINVOCABLE_SKILL |
| MODEL_ONLY | true | true | no file | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | true | true | allows | CONFLICTING_POLICY | CONFLICTING_POLICY |
| MODEL_ONLY | true | true | forbids | CONFLICTING_POLICY | CONFLICTING_POLICY |

### A catalog for bundles on a branch

`project --to claude` with `--bundles-url` and `--bundles-ref` writes the catalog and its lock, and no
bundle. `bundles.py` first makes the whole projection, so the findings are the same and each entry has the
same keys. It then replaces the place of each bundle with a `git-subdir` source that has the URL, the ref, and
the same directory. A plugin that has a remote source already keeps it. `conformance/bundles/` holds the cases:
`case.json` names a case of `conformance/cases/`, the URL, and the ref.

The place of the bundles is an option and no value of the IR, because it says where one run publishes its
output, and the IR says what the plugins are. Only Claude has the option. Every other target rejects with
`UNSUPPORTED_SOURCE`. Without one of the two options, xchg rejects with `MISSING_OPTION`.

No run of `bin/live` installs a plugin from a `git-subdir` source, because a live case has no network. That
Claude takes the four keys `source`, `url`, `path`, and `ref` comes from
<https://code.claude.com/docs/en/plugins/marketplace-reference>, read on 2027-01-02. It is unverified here.
With `--host-version`, xchg judges the catalog alone, and not the hooks and agents of the bundles.

### How a plugin looks in a list

`presentation` of a plugin holds six optional values. It is absent when the plugin states none. No value
changes what a host loads or runs. The website is not among them, because `homepage` of the plugin is that link.

| `presentation` | Codex | Claude | Copilot | Amp, Pi |
| --- | --- | --- | --- | --- |
| `displayName` | `interface.displayName` of the manifest | `displayName` of the manifest | `DROPPED` | `DROPPED` |
| `category` | `category` of the entry and `interface.category` | `category` of the entry | `category` of the entry | `DROPPED` |
| `brandColor` | `interface.brandColor` | `DROPPED` | `DROPPED` | `DROPPED` |
| `defaultPrompts` | `interface.defaultPrompt` | `DROPPED` | `DROPPED` | `DROPPED` |
| `privacyPolicy` | `interface.privacyPolicyURL` | `DROPPED` | `DROPPED` | `DROPPED` |
| `termsOfService` | `interface.termsOfServiceURL` | `DROPPED` | `DROPPED` | `DROPPED` |

For Codex, xchg still derives each other key of an `interface` from the shared metadata, and the display
name and the category too when the plugin does not state them. A `DERIVED` finding says so.

An ingest takes a value into `presentation` only when a projection to the same host gives the same value
back. Every other value stays in the extension of its host:

- a Codex category that the entry and the `interface` do not both state, with one text;
- a Codex color that is not `#` and six hexadecimal digits, and a `defaultPrompt` that is one string, or a
  list of no prompt or of more than three;
- each other key of an `interface`, such as `logo` or `capabilities`;
- the `displayName` of a Claude manifest when the entry has one too. Claude shows the one of the entry, so
  that one is in `presentation`, and another host has a `DROPPED` finding when the two differ.

When a kept value of an extension contradicts the `presentation`, a `DROPPED` finding names the value that the
output loses, or the one of the `presentation` that the host does not show. A kept value of a catalog entry wins, as it does on the host. Else `presentation` wins.

A `REMOTE` plugin has no `presentation`, because xchg writes it as its host states it. Its category or name
stays in the extension of that host.

These results come from runs on 2027-01-02, without an account:

| Host | Result |
| --- | --- |
| Codex CLI 0.180.0, `plugin/list` and `plugin/read` of its app server | It returns each value of the table. The `category` of the entry wins over the one of the `interface`, and one of the two is enough. A `defaultPrompt` that is one string is a list of one. Of four prompts it returns the first three, and a prompt of 129 characters whole. It returns the color `green` and a link with `ftp://` without a check. |
| Claude Code 2.1.358, `plugin details` and `plugin validate` | It shows `displayName`, and the one of the entry wins. For `category` in `plugin.json`, `validate` says that Claude ignores it at load time and that it belongs in the entry. No view of the run showed the category of an entry. |
| Copilot CLI 1.0.129, `plugin marketplace browse`, `plugin list`, and the `/plugin` view | It refuses a marketplace whose entry has a `category` that is not a string. No view showed a category. It ignores `displayName` in the entry and in the manifest. |

No run covers Amp and Pi. That neither has a place for these values comes from the files that xchg writes for
them. So on Claude and Copilot the category is a value that the host accepts, and no claim that a user sees it.

### How a skill looks in a list

`presentation` of a `SKILL` holds three optional values. It is absent when the skill states none.

| `presentation` | `interface` of `agents/openai.yaml`, for Codex | Limit | Claude, Copilot, Amp, Pi |
| --- | --- | --- | --- |
| `displayName` | `display_name` | 64 characters | `DROPPED` |
| `shortDescription` | `short_description` | 1024 characters | `DROPPED` |
| `defaultPrompt` | `default_prompt` | 1024 characters | `DROPPED` |

The IR holds a value only as Codex shows it: one line, one space between words, and no control character. So
xchg writes no value that Codex changes or ignores.

An ingest from Codex reads the three values, joins white space as Codex does, and leaves out a value that
Codex ignores. These stay only in the file:

- a plain value that can be a number or a date, because it starts with a digit, a sign or a point;
- a text with a control character, U+FFFE or U+FFFF;
- each other key, such as `brand_color` or `icon_small`;
- the whole `interface` when its form is not clear. It is a flow map or a null, a key of it or of the file
  repeats, or a value beside or in it is no text that each YAML reader accepts. Codex ignores most of these files.

xchg does not check the block or the bracket of another key of the file, such as `dependencies`. When that is no
YAML, Codex ignores the file and xchg reads the values.

A projection to Codex changes only the lines whose value differs, and creates the file when a skill has none.
A comment behind a replaced value goes. A new `interface` stands first in the file. A `DERIVED` finding names
each of the three values that xchg reads in the file and the IR does not state. When the origin is a host that does not read the
file, it names the other keys too.

A projection to another host has one `DROPPED` finding for each skill, with the keys that have no place. When
the skill has the file, it goes along, and its values agree with the IR. When xchg must write a value and the
form of the `interface` is not clear, the projection rejects with `UNDECIDABLE_POLICY`. So does a file without
an `interface` in which a key repeats or a value is no text, because Codex can ignore it.

These results come from two runs of Codex CLI 0.180.0 on 2027-01-02, with `skills/list` of its app server and
without an account. They had 62 forms of the file:

- It removes white space around a value, and joins each run of it to one space. A tab, a line break and a
  no-break space count. Then it counts the characters, and an emoji is one.
- It ignores an empty value, a name of 65 characters, and a description or a prompt of 1025.
- It ignores the whole file when a key of `interface` or `dependencies` repeats, when `policy` is malformed, and
  when one value is no YAML, such as `Use: x`. An escape for half of a surrogate pair does the same. A key that it
  does not know can repeat. A malformed `brand_color` removes only the color.
- A `#` line in a block scalar is text. A plain text that goes on below a `#` line is no YAML.
- It reads `NULL` and `~` as no value, and `True` and `5` as the texts `True` and `5`. xchg keeps a number in the
  file, because no run covers how Codex prints every number.

Another run installed the Codex tree of the case `composed-skill-presentation`. Codex returned each value of the
IR for both skills, and the color that only the file states.

No run covers whether another host shows a value of this file. The text `openai.yaml` is in the package of Codex
and not in those of Claude Code 2.1.358 and Copilot CLI 1.0.129, which is a hint and no proof.

### A support file of one host

A file in `files` of a composed plugin can name a `host`. Only that host gets the file, and every other
projection has a `DROPPED` finding with its path. Without a `host`, every host gets it.

It exists for a file that only the runtime of one host loads, such as the module that
`extensions.amp.entrypoint.instructionLoader` names. Without it, a producer had to keep one IR document for
each host, or put the module in the tree of every host. Two hosts can each have a file of their own at one
path. A file for every host and one for a host at the same path are two sources for it, so the projection to
that host rejects with `OUTPUT_CONFLICT`, unless the bytes and the modes are equal.

Two inputs reject with `INVALID_SHAPE`. One is a file that the target gets at a path that the origin
owns, such as `index.js` of Amp, with or without a `host`: no projection copies that path, so the file would be lost. The other is a file of one host
inside or around a skill that only the target finds by its location. That file can hold the policy of the skill, and
a `SKILL` component states the policy instead.

xchg does not know the name of every host, so a `host` that is not one of the five is no error. No host then
gets the file, and each projection reports it. A value that the IR keeps in an extension can name the path of a
file that the host does not get, and only some of these values are checked. An ingest never gives a `host`,
because it reads a plugin that has its own directory, and such a plugin has no `files`.

## Hook bindings

`src/xchg/hookbinding.py` models one hook registration without a host, and
`schema/Hooks.pkl` is its contract. A projection between Claude, Codex, and Copilot goes through it;
see [Projected hook files](#projected-hook-files).

| Event | What it adds |
| --- | --- |
| `SESSION_START` | `sources`: `EVERY`, or `ONLY` with at least one of `STARTUP`, `RESUME`, `CLEAR`, `COMPACT`, `FORK` |
| `PROMPT_SUBMIT` | nothing |
| `PRE_TOOL` | `tool`: `FILE_EDIT` or `SHELL` |
| `STOP` | nothing |

`EVERY` is an entry without a filter. It includes each source that a host adds later. `ONLY`
includes the sources that it names and no other, even when it names all five.

Every binding has a `payload`, which states how the JSON that its command receives spells the
fields: `SNAKE_CASE`, as in `session_id`, or `CAMEL_CASE`, as in `sessionId`. A field with a name of
one word can have the same name in both: Copilot sends `cwd`, `timestamp`, and `prompt` under
both. A field with a longer name has another name in each, so a command that reads `session_id`
finds nothing under `CAMEL_CASE`. An equal name does not mean an equal value either, because
Copilot documents `timestamp` as a number under `CAMEL_CASE` and as ISO 8601 text under
`SNAKE_CASE`. The payload is therefore part of what the hook means.

The schema version is 3. A document of an earlier version rejects with
`UNSUPPORTED_HOOK_BINDINGS`, because it does not say something that its author knew. A document of
version 2 does not say which payload its commands read. Version 1 had one list of sources, in
which all four sources of that time meant every source, and does not say which of `EVERY` and
`ONLY` was meant.

Every binding also has a `command`, and can have a `timeout` in whole seconds and a `status` of
one line. A binding without one of these two leaves the field out; null is not legal.
`${XCHG_PLUGIN_ROOT}`, or `$XCHG_PLUGIN_ROOT`, stands for the plugin's directory in a command.

`src/xchg/nativehooks.py` reads and writes the hook files of Claude, Codex, and Copilot.
`parse` gives each command of an entry as a binding with a report of what `render` would change in it, or
names the first feature that a binding cannot hold. `render` gives a file with a note for each matcher
that does not surely cover its tool, or refuses and names what the host cannot state.
`src/xchg/hooktranslate.py` turns the file of one host into the file of another, and a projection
between these hosts calls it. No evidence
states what a host does with a null matcher, timeout, or status, so none of them reads as an
absent field.

A command that uses a root variable is legal only in a closed set of forms, because no list of
the ways to hide or reassign a variable is complete. The whole command is one line of words
with one space between two words. `Word` in `src/xchg/hookbinding.py` states the words, and
`rooted` in `schema/Hooks.pkl` states the same pattern:

| Word | Example |
| --- | --- |
| Plain: ASCII letters, digits, `_`, `.`, `/`, `-` | `python3` |
| The root variable, alone or before `/` and more of these characters | `${XCHG_PLUGIN_ROOT}/hooks/a.sh` |
| The same in double quotes | `"${XCHG_PLUGIN_ROOT}/hooks/a.sh"` |

In these forms no earlier assignment, quoting, or second command can change what the variable
means. `parse` accepts each variable that the host's table has, with or without braces, and
reads every other command that uses a root variable as `ROOT_VARIABLE`. The neutral command
keeps the braces, or their absence, of each occurrence. `render` writes one variable for each
host, so it gives an accepted command back to its host unchanged when the command uses that
variable. A neutral command outside the forms does not construct, so `render` never gets one.
The forms are those that the known hook files need. They leave out some commands that a shell
would expand, such as one with `--repo=.`, a space inside quotes, or a second variable.

A command uses a root variable when its text holds `PLUGIN_ROOT` anywhere, which every host's
name and the neutral one contain. `printenv PLUGIN_ROOT` therefore reads as `ROOT_VARIABLE`,
because it means something else on a host with another name, and so do a variable that the
host does not have and a longer name such as `$MY_PLUGIN_ROOT`. A command without that text
passes unchanged.

That search ignores every backslash, quote, and newline (`quoting` in `schema/Hooks.pkl`),
because a shell deletes them inside a name. It deletes a backslash and the newline after it
before it finds the words, so a name that continues on the next line is still the name, and
`printenv PLUGIN_"ROOT"` passes `PLUGIN_ROOT`. In single quotes, and in a here-document with a
quoted delimiter, a shell keeps the backslash and the newline. Such a command reads as
`ROOT_VARIABLE` too, although it does not use the variable. The search cannot find a name that
the command computes when it runs, as with `eval`, an indirect or partial name such as
`"${KIND}_ROOT"`, a file name pattern, or an escape such as `$'\137'`. Such a command passes
unchanged.

Claude's [plugin reference](https://code.claude.com/docs/en/plugins-reference) says that
Claude replaces `${CLAUDE_PLUGIN_ROOT}` as text before a shell runs the command, and exports the
variable to the command's process, where a shell expands `$CLAUDE_PLUGIN_ROOT`. The forms are
the same for all three hosts, because in them the text replacement and the shell's expansion
both give the plugin's directory. This assumes a directory path without spaces or shell
metacharacters. Tests expand the accepted forms with `sh`, and run a program whose path is the
first word of a command to see the arguments that it gets. No test here has run a command on a
native host.

What each host calls an event, a tool, or a set of sources is in
`conformance/hooks/native-names.json`, schema version 5. No Pkl schema describes that file;
`cited_names` in `src/xchg/nativehooks.py` is its only reader and rejects every other version with
`UNSUPPORTED_NATIVE_NAMES`. In version 2 a neutral value had one written row on a host, and since
version 3 it has one for each payload. Version 4 adds the table `environment`, which a reader of
version 3 rejects as an unknown field. Version 5 adds `sourceLists`, which states how a host
[lists session sources](#lists-of-session-sources), and has no row for a set that such a list
states. Each row has an `evidence` of one of two kinds:

- `FILE`: a `repository` (`xchg`, `slopsentral`, or `kast`) and a `source` in it, which is a
  hook file that someone wrote for that host, or a generator that writes the literal name for
  that host. That is evidence that someone uses the name. A hook file must hold the name at its
  place: as the key of an event that has entries, as the matcher of an entry of the right event,
  as the expanded variable in a command, or as a field of a hook. A generator must hold it as a
  whole string literal. The tests here open the sources of `xchg` rows only; nothing here checks
  the rows of the other two repositories.
- `DOCUMENTATION`: the `url` of a page of the vendor, a `quotation` from it that holds the name,
  and the day it was `retrieved`. That is evidence that the vendor states the name.

No test in this repository can prove a documentation row, because no test uses the network and a
page can change. The tests check only that the page belongs to the vendor, that the quotation
holds the name as a whole token, and that the day is not in the future. No native host has run
any of these names, or a rendered file. `names` gives each name with its kind of evidence, so a
caller can tell a name that someone uses from one that is only documented.

The pages of a vendor are a closed list:

| Host | Pages |
| --- | --- |
| Claude | `https://code.claude.com/docs/` |
| Codex | `https://learn.chatgpt.com/docs/`, `https://developers.openai.com/` |
| Copilot | `github/docs` and `github/copilot-cli` under `https://raw.githubusercontent.com/` |

The table `environment` has the environment variables that a vendor says its host sets for hook
commands, besides the root variables:

| Host | Scope | Variables |
| --- | --- | --- |
| Claude | `EVERY_HOOK` | `CLAUDE_PROJECT_DIR` |
| Claude | `PLUGIN_HOOKS` | `CLAUDE_PLUGIN_DATA`, `CLAUDE_PLUGIN_OPTION_<KEY>` |
| Claude | `SESSION_START` | `CLAUDE_ENV_FILE` |
| Claude | `TOOL_CONTEXT` | `CLAUDE_EFFORT` |
| Claude | `REMOTE_WEB` | `CLAUDE_CODE_REMOTE` |
| Claude | `REMOTE_CONTROL` | `CLAUDE_CODE_BRIDGE_SESSION_ID` |
| Codex | `PLUGIN_HOOKS` | `PLUGIN_DATA`, `CLAUDE_PLUGIN_DATA` |
| Copilot | `EVERY_HOOK` | `COPILOT_HOOK_DIR`, `COPILOT_HOOK_DEPTH` |
| Copilot | `PLUGIN_HOOKS` | `COPILOT_PLUGIN_DATA`, `CLAUDE_PLUGIN_DATA`, `CLAUDE_PROJECT_DIR`, `{{project_dir}}`, `{{plugin_data_dir}}` |
| Copilot | `CLOUD_AGENT` | `GITHUB_COPILOT_API_TOKEN`, `GITHUB_COPILOT_GIT_TOKEN`, `COPILOT_AGENT_PROMPT` |

Such a row has no `written`, because a variable has no neutral value here and `render` keeps it as
its author wrote it. Its evidence is always `DOCUMENTATION`: a file can show only that someone
reads a variable. Its `extent` is `NAME` for one variable, or `PREFIX` for each name that starts
with the text, which only `CLAUDE_PLUGIN_OPTION_` needs, or `TEMPLATE` for a text in double braces
that the host itself replaces in a hook file. A host has one row for each name.

The `scope` of a row states for which hooks the vendor says that the host sets the variable. Where
a page leaves that open, the row has the narrower scope. `PLUGIN_HOOKS` are the hooks that a
plugin brings, `SESSION_START` and `TOOL_CONTEXT` those of some events, and `REMOTE_WEB`,
`REMOTE_CONTROL`, and `CLOUD_AGENT` those of some sessions. `EVERY_HOOK` covers every scope, and
each other scope covers only itself.

A projection writes the names of this table, or passes the names of an Amp or Pi tree through
unread. So generated output, or a test of it, is never evidence for its host. The hook file of
another host is no evidence either.

`parse` reads every spelling that has a row, and every list of session sources. Each row also states
`written`, which has one meaning: a host has exactly one written row for each neutral value and
payload that `render` can write there, and `render` uses that row. A set of several session sources
can have no row, and then `render` writes it as a list. What `render` refuses has no written row,
and every other row is read-only. The payload of an event is in its row, and a matcher of a tool has
the payload of the event that it belongs to. A row of a root variable, of session sources, or of a
status serves every payload that the host sends. `cited_rows` enforces this: a table with two
written rows for one value and payload of a host, or with written rows other than those that
`render` uses, rejects with `WRITTEN_NAME_CONFLICT`. So does a table with another form of a list
than the one that `parse` and `render` use. A test compares the written rows with the output of
`render` for every host, neutral value, and payload, which includes each of the 31 sets of session
sources.

A spelling with `FILE` evidence is preferred as the written one. `parse` reads a spelling as the
neutral value that its row gives, and gives the binding the payload of the event that it read.
`render` writes one spelling for each value and payload. So a file that uses a read-only spelling
is not written back as it was. `parse` reports this with each binding, as one of three cases:

| Case | What `render` does with the binding on the same host |
| --- | --- |
| `Exact` | It gives the entry back: every spelling in it is the written one |
| `SpellingOnly` | It writes another spelling, and the table states no difference between the two |
| `Respelled` | It writes an entry that can mean something else |

Each case also has the `coverage` of the matcher that was read, or `NO_TOOL` for an entry whose
event starts for no tool. Coverage is explained below. A `Respelled` has at least one of these
differences:

| Difference | Meaning |
| --- | --- |
| `CoverageDiffers` | The two matchers have different coverages, so the hook changes its reach |
| `CoverageNotStated` | The matcher changes and neither coverage is stated, so its reach can change |

A caller that takes the binding of a `Respelled` and ignores its differences drops a reported loss.
The function `differences` computes them from the rows of the table and nothing else. A rewrite on
the same host never changes the payload, and `render` refuses nothing that `parse` read there. These
are all the read-only spellings that have a row, with what `differences` reports for each. "Covers"
is the coverage of a tool's matcher before and after, which is explained below.

| Host | Means | Read | Written as | Covers | Reported |
| --- | --- | --- | --- | --- | --- |
| Claude | `FILE_EDIT` | `PreToolUse` `Edit\|Write` | `PreToolUse` `Edit\|Write\|NotebookEdit` | `NARROWER` to `EXACT` | `CoverageDiffers` `NARROWER` to `EXACT` |
| Claude | `FILE_EDIT` | `PreToolUse` `Edit, Write` | `PreToolUse` `Edit\|Write\|NotebookEdit` | `NARROWER` to `EXACT` | `CoverageDiffers` `NARROWER` to `EXACT` |
| Claude | `SHELL` | `PreToolUse` `^Bash$` | `PreToolUse` `Bash` | `NARROWER` to `NARROWER` | `SpellingOnly` |
| Claude | `EVERY` | `*` | no matcher | not a tool | `SpellingOnly` |
| Claude | `EVERY` | an empty matcher | no matcher | not a tool | `SpellingOnly` |
| Codex | `ROOT` | `CLAUDE_PLUGIN_ROOT` | `PLUGIN_ROOT` | not a tool | `SpellingOnly` |
| Codex | `FILE_EDIT` | `PreToolUse` `Edit\|Write` | `PreToolUse` `Edit\|Write\|MultiEdit\|NotebookEdit\|apply_patch` | `NOT_STATED` to `NOT_STATED` | `CoverageNotStated` |
| Codex | `FILE_EDIT` | `PreToolUse` `apply_patch` | `PreToolUse` `Edit\|Write\|MultiEdit\|NotebookEdit\|apply_patch` | `NOT_STATED` to `NOT_STATED` | `CoverageNotStated` |
| Codex | `FILE_EDIT` | `PreToolUse` `^apply_patch$` | `PreToolUse` `Edit\|Write\|MultiEdit\|NotebookEdit\|apply_patch` | `EXACT` to `NOT_STATED` | `CoverageDiffers` `EXACT` to `NOT_STATED` |
| Codex | `FILE_EDIT` | `PreToolUse` `Edit` | `PreToolUse` `Edit\|Write\|MultiEdit\|NotebookEdit\|apply_patch` | `NOT_STATED` to `NOT_STATED` | `CoverageNotStated` |
| Codex | `FILE_EDIT` | `PreToolUse` `Write` | `PreToolUse` `Edit\|Write\|MultiEdit\|NotebookEdit\|apply_patch` | `NOT_STATED` to `NOT_STATED` | `CoverageNotStated` |
| Codex | `SHELL` | `PreToolUse` `^Bash$` | `PreToolUse` `Bash` | `EXACT` to `NOT_STATED` | `CoverageDiffers` `EXACT` to `NOT_STATED` |
| Codex | `EVERY` | `*` | no matcher | not a tool | `SpellingOnly` |
| Codex | `EVERY` | an empty matcher | no matcher | not a tool | `SpellingOnly` |
| Codex | `ONLY COMPACT` | `^compact$` | `compact` | not a tool | `SpellingOnly` |
| Copilot | `ROOT` | `COPILOT_PLUGIN_ROOT` | `PLUGIN_ROOT` | not a tool | `SpellingOnly` |
| Copilot | `ROOT` | `CLAUDE_PLUGIN_ROOT` | `PLUGIN_ROOT` | not a tool | `SpellingOnly` |

A projection to the same host keeps the bytes of the author, so it makes none of these rewrites. A
projection to another of the three hosts writes that host's names through the translator.
These rewrites need more explanation:

- The page of Codex calls a matcher a "regex string" and does not say whether it must match the
  whole name. If it need not, the written `Bash` and `Edit|Write|MultiEdit|NotebookEdit|apply_patch`
  also match a tool such as `mcp__x__Edit_page`, which `^Bash$` and `^apply_patch$` do not. The
  same question is open for `compact`, which is written for `^compact$`. The table has no coverage
  for session sources, so that rewrite reads as `SpellingOnly`.
- Codex documents that it also sets `CLAUDE_PLUGIN_ROOT`, and the changelog of Copilot CLI
  lists `PLUGIN_ROOT`, `COPILOT_PLUGIN_ROOT`, and `CLAUDE_PLUGIN_ROOT`. `render` writes
  `PLUGIN_ROOT` for both.

A matcher of a tool belongs to one spelling of its event, so its row states that spelling as
`native`. A row holds an exact matcher string that is documented or used. Only a list of session
sources is derived from the grammar of a host. Claude reads a list of exact names or an unanchored
regular expression, Codex a regular expression, and Copilot a regular expression that must match the
whole name, in camelCase, or a Claude matcher under the PascalCase event.

| Host | Event | Matcher | Means | Row | Covers |
| --- | --- | --- | --- | --- | --- |
| Claude | `PreToolUse` | `Edit\|Write\|NotebookEdit` | `FILE_EDIT` | written | `EXACT` |
| Claude | `PreToolUse` | `Edit\|Write` | `FILE_EDIT` | read-only | `NARROWER` |
| Claude | `PreToolUse` | `Edit, Write` | `FILE_EDIT` | read-only | `NARROWER` |
| Claude | `PreToolUse` | `Bash` | `SHELL` | written | `NARROWER` |
| Claude | `PreToolUse` | `^Bash$` | `SHELL` | read-only | `NARROWER` |
| Codex | `PreToolUse` | `Edit\|Write\|MultiEdit\|NotebookEdit\|apply_patch` | `FILE_EDIT` | written | `NOT_STATED` |
| Codex | `PreToolUse` | `Edit\|Write` | `FILE_EDIT` | read-only | `NOT_STATED` |
| Codex | `PreToolUse` | `apply_patch` | `FILE_EDIT` | read-only | `NOT_STATED` |
| Codex | `PreToolUse` | `^apply_patch$` | `FILE_EDIT` | read-only | `EXACT` |
| Codex | `PreToolUse` | `Edit` | `FILE_EDIT` | read-only | `NOT_STATED` |
| Codex | `PreToolUse` | `Write` | `FILE_EDIT` | read-only | `NOT_STATED` |
| Codex | `PreToolUse` | `Bash` | `SHELL` | written | `NOT_STATED` |
| Codex | `PreToolUse` | `^Bash$` | `SHELL` | read-only | `EXACT` |
| Copilot | `preToolUse` | `bash` | `SHELL` | written | `NARROWER` |
| Copilot | `PreToolUse` | `Edit\|Write` | `FILE_EDIT` | written | `EXACT` |
| Copilot | `PreToolUse` | `Bash` | `SHELL` | written | `EXACT` |

"Covers" is the `coverage` of the row. It compares the tools that the matcher matches with the
tools of the host that change a file (`FILE_EDIT`) or run a shell command (`SHELL`), as far as
the vendor's pages name them:

| Coverage | Meaning |
| --- | --- |
| `EXACT` | The matcher matches these tools and no other |
| `NARROWER` | It leaves out at least one of them |
| `WIDER` | It also matches another tool; no row states this today |
| `NOT_STATED` | The page does not say enough to tell |

`names` gives the coverage with each matcher, and `parse` reports where `render` would change it.
Two matchers that are both `NARROWER` count as the same coverage, although the table does not say
that they leave out the same tools. The only rewrite of that kind is `^Bash$` to `Bash` on Claude,
and the quotations of the two rows give both spellings the same meaning. The values rest on these
statements, and no test here can prove them:

- Claude, `FILE_EDIT`: the
  [permissions page](https://code.claude.com/docs/en/permissions.md) says "`Edit` rules apply to all
  built-in tools that edit files", and the
  [tools reference](https://code.claude.com/docs/en/tools-reference.md) lists these tools for such a
  rule as "Edit, Write, NotebookEdit". `Edit|Write|NotebookEdit` therefore covers the value, and
  `Edit|Write` and `Edit, Write` leave out `NotebookEdit`. A file edit from another host starts for
  a notebook edit on Claude. A shell command that changes a file belongs to `SHELL`.
- Claude, `FILE_EDIT`: no page that was read holds the text `Edit|Write|NotebookEdit`. The row cites
  a hook file that was written for a case of this repository. The hooks page states the form, a
  "list of exact strings separated by `\|` or `,`", and the tools reference states each name.
- Claude, `SHELL`: the pages also name `PowerShell`, which both matchers here leave out.
- Codex: it edits files through `apply_patch`, which matches as `apply_patch`, `Edit`, or `Write`,
  and every shell command matches as `Bash`. A matcher between `^` and `$` therefore covers its
  value. For every other matcher the open question about the whole name decides.
- Copilot, `PreToolUse`: the page maps `create` to `Write`, `edit`, `str_replace_editor`, and
  `apply_patch` to `Edit`, and `bash` and `powershell` to `Bash`.
- Copilot, `preToolUse`: the matcher must match the whole runtime name, so `bash` leaves out
  `powershell`.

The live cases `claude-file-edit` and `codex-file-edit` ran on 2027-01-02. When the model made a file,
the written matcher started the hook on each of the three hosts, and the one for `Bash` did not. The same
hooks ran on Pi, which has no matcher. On Codex, `Edit|Write` and `^apply_patch$` both started it. These
runs do not show which other tools a matcher starts for, so they change no coverage.

Each row of an event has a `payload`, which states what the host sends to a hook under that
spelling. A row without it, or with another value, rejects. It rests on the vendor's page even
where the name rests on a file:

| Host | Spelling of the event | Payload | What the page says |
| --- | --- | --- | --- |
| Claude | every one | `SNAKE_CASE` | "Hook events receive these fields as JSON", with `session_id`, `transcript_path`, and `hook_event_name` |
| Codex | every one | `SNAKE_CASE` | "Every command hook receives one JSON object on `stdin`", with the same three fields |
| Copilot | camelCase | `CAMEL_CASE` | "Configure the event name in camelCase (for example, `sessionStart`). Fields use camelCase." |
| Copilot | PascalCase | `SNAKE_CASE` | "Configure the event name in PascalCase (for example, `SessionStart`). Fields use snake_case" |

`render` writes the spelling of an event under which the host sends the payload of the binding.
Copilot has one for each payload. Under `PreToolUse` its payload names the tool `Bash`, as Claude
does, and under `preToolUse` it names it `bash`. Claude and Codex have no spelling for
`CAMEL_CASE`. This is what `render` writes for a hook of each kind without a filter of sources and
without a status. The host that the hook comes from matters only through the payload, which is
`SNAKE_CASE` for a hook from Claude, from Codex, or from a PascalCase event of Copilot. A coverage
in parentheses is in a note:

| Hook | Payload | Claude | Codex | Copilot |
| --- | --- | --- | --- | --- |
| `SESSION_START` | `SNAKE_CASE` | `SessionStart` | `SessionStart` | `SessionStart` |
| `PROMPT_SUBMIT` | `SNAKE_CASE` | `UserPromptSubmit` | `UserPromptSubmit` | `UserPromptSubmit` |
| `PRE_TOOL` `FILE_EDIT` | `SNAKE_CASE` | `PreToolUse` `Edit\|Write\|NotebookEdit` | `PreToolUse` `Edit\|Write\|MultiEdit\|NotebookEdit\|apply_patch` (`NOT_STATED`) | `PreToolUse` `Edit\|Write` |
| `PRE_TOOL` `SHELL` | `SNAKE_CASE` | `PreToolUse` `Bash` (`NARROWER`) | `PreToolUse` `Bash` (`NOT_STATED`) | `PreToolUse` `Bash` |
| `STOP` | `SNAKE_CASE` | `Stop` | `Stop` | `Stop` |
| `SESSION_START` | `CAMEL_CASE` | refused | refused | `sessionStart` |
| `PROMPT_SUBMIT` | `CAMEL_CASE` | refused | refused | `userPromptSubmitted` |
| `PRE_TOOL` `FILE_EDIT` | `CAMEL_CASE` | refused | refused | refused |
| `PRE_TOOL` `SHELL` | `CAMEL_CASE` | refused | refused | `preToolUse` `bash` (`NARROWER`) |
| `STOP` | `CAMEL_CASE` | refused | refused | `agentStop` |

`render` returns a `Rendered`, which holds the bytes of the file and the notes together. A
`CoverageNote` names a binding by its position, its tool, and the coverage of the matcher that was
written for it: `NARROWER`, `WIDER`, or `NOT_STATED`. An `EXACT` matcher gets no note. A caller that
takes the bytes and ignores the notes drops a reported loss. Events, sets of session sources, and
root variables have no coverage in the table, so no note speaks of them. A note compares the
matcher with the tool, so a file that `parse` read as `Exact` can get notes on the same host too.

`render` refuses with `MissingRows`, which names every part of a binding that the host has no row
for: the payload `CAMEL_CASE` on Claude and Codex, the tool together with its payload for
`FILE_EDIT` with `CAMEL_CASE` on Copilot, and there also a set of named sources or a status. One
missing part hides no other: a file edit with `CAMEL_CASE` and a status is refused on Copilot with
the tool and the status. A session start with `CAMEL_CASE` for `STARTUP` and `RESUME` is refused on
Claude and Codex with the payload only, because both can list the two sources. A matcher of a tool
belongs to a spelling of its event, so a tool before whose call the host never sends the payload is
named beside that payload. A file states each spelling of an event once, so entries of one spelling
around another one do not fit into a file in their order. `render` refuses them with `SplitEvent`,
which names the event and its payload. For Claude it refuses a command that
an equal one before it has for the same event with `RepeatedCommand`. The two spellings of one event on Copilot are two keys, so a
file can hold both.

`translate` in `src/xchg/hooktranslate.py` takes a source host, a target host, and the source file.
It gives each entry that `parse` reads one outcome, in the order of the file and with its
position. One entry that the target cannot hold does not stop the others:

| Outcome | Meaning |
| --- | --- |
| `Same` | The target file holds the entry, and the table states no difference in its meaning |
| `Changed` | The target file holds the entry, but its hook can do something else there; `differences` has at least one of those below |
| `Dropped` with `Unmodeled` | `parse` found no binding for the entry, and the reason names the feature |
| `Dropped` with `NotWritten` | The target cannot hold a needed part of the binding, and the reason has the whole refusal, such as each missing row or an equal command that the file has |

| Difference | Meaning |
| --- | --- |
| `NotProven` | The hook can start for other tools; it has the coverage that was read and the one that was written |
| `SourcesWidened` | The hook runs on every session source, so it runs more often; it has the sources that were read |
| `StatusNotWritten` | The target shows no status message for the hook; it has the text that was left out |
| `StatusNotAlwaysShown` | The target holds the status message, and shows none in its print and JSON modes; it has the text |
| `FailureBlocks` | A hook that fails before a tool blocks the call on the target and not on the source; it has the ways to fail for which the evidence says so, as `ways` in `case.json`: `EVERY_WAY`, `EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL`, `EXIT_1_ABSENT_OR_SIGNAL`, or `TIMEOUT` |
| `FailureAllows` | A hook that fails before a tool blocks the call on the source and not on the target; it has `ways` too |
| `FailureNotMeasured` | A hook that fails before a tool does the same on both sides in the ways that were measured, and nothing says what it does in another way; `ways` is `EXIT_1_ABSENT_TIMEOUT_OR_SIGNAL` |
| `NotDocumented` | The command names a host variable, and no page says that the target sets it |
| `NarrowerScope` | The command names a host variable that the target may not set for a hook for which the source sets it; it has the scope on the source and the one on the target |
| `WiderScope` | The command names a host variable that the target sets for more hooks than the source; it has the scope on the source, or `NO_ROW` where no page of the source names the variable, and the one on the target |

One `Changed` can have several differences, in the order of this table: `NotProven` or
`SourcesWidened`, then `StatusNotWritten` or `StatusNotAlwaysShown`, then `FailureBlocks`,
`FailureAllows`, or `FailureNotMeasured`, then one of the last three for each variable, by name. Only
[hooks without a hook file](#hooks-without-a-hook-file) have `StatusNotAlwaysShown`. `FailureBlocks`,
`FailureAllows`, and `FailureNotMeasured` come from the table in [What a failed hook does](#what-a-failed-hook-does).
[Parts that a translation can leave out](#parts-that-a-translation-can-leave-out) states when a hook
is kept without a part.

The result is `Translated`, with the bytes and all outcomes, or `NothingKept`, with the dropped
entries and no bytes. A caller writes no file for `NothingKept`. A source file without entries
gives `NothingKept` too. Neither one constructs with a position that is left out or repeated.

This Claude file has an entry of each kind:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "startup",
        "hooks": [
          {
            "type": "command",
            "command": "echo ready"
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Edit|Write",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/guard.py"
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "echo done"
          }
        ]
      }
    ]
  }
}
```

| Position | Entry | To Copilot | To Codex |
| --- | --- | --- | --- |
| 0 | `SessionStart` `startup` | `Changed`: `SourcesWidened` from `STARTUP` | `Same` |
| 1 | `PreToolUse` `Edit\|Write` | `Changed`: `NARROWER` to `EXACT`, and `FailureBlocks` | `Changed`: `NARROWER` to `NOT_STATED`, and `FailureNotMeasured` |
| 2 | `PostToolUse` `Bash` | `Dropped`: `UNKNOWN_EVENT` | `Dropped`: `UNKNOWN_EVENT` |

Copilot gets this file, in which the session start has no matcher:

```json
{
  "version": 1,
  "hooks": {
    "SessionStart": [
      {
        "type": "command",
        "bash": "echo ready"
      }
    ],
    "PreToolUse": [
      {
        "type": "command",
        "bash": "python3 ${PLUGIN_ROOT}/hooks/guard.py",
        "matcher": "Edit|Write"
      }
    ]
  }
}
```

Codex gets this one:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "startup",
        "hooks": [
          {
            "type": "command",
            "command": "echo ready"
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Edit|Write|MultiEdit|NotebookEdit|apply_patch",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ${PLUGIN_ROOT}/hooks/guard.py"
          }
        ]
      }
    ]
  }
}
```

The command of this Claude entry names a variable that Claude sets for its hooks:

```json
{
  "hooks": {
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"$CLAUDE_PROJECT_DIR\"/.claude/hooks/check.sh"
          }
        ]
      }
    ]
  }
}
```

For Codex it is `Changed` with `NotDocumented` `CLAUDE_PROJECT_DIR`. No page of Codex names that
variable, and where it is not set the command runs `/.claude/hooks/check.sh`. The file holds the
command as its author wrote it. For Copilot it is `Changed` with `NarrowerScope`, `EVERY_HOOK` to
`PLUGIN_HOOKS`: the changelog of Copilot CLI says only that plugin hooks receive the variable, and
Claude sets it for every hook. A hook file does not tell whether it belongs to a plugin.

These rules decide an outcome:

- A hook whose payload the target never sends is dropped. No row says how to give a command the
  fields of the other payload, so it is never written under the other spelling of its event.
- Each coverage counts the tools of its own host. Only `EXACT` on both sides proves that the two
  matchers match the same tools. `NARROWER` on both sides does not, because each one can leave out
  another tool. An entry without a tool has no coverage to compare.
- A command that names a variable of the table `environment`, from whichever host, is `Changed`
  unless both hosts have a row for that name with the same scope. A command can test whether a
  variable is set, so a target that sets it for more hooks is a change too:
  `[ -n "$CLAUDE_PROJECT_DIR" ]` is false on Codex and true on Claude. `CLAUDE_PLUGIN_DATA` is
  `Same` on each host, where all rows have `PLUGIN_HOOKS`. The two rows decide the difference:

  | Source | Target | Difference |
  | --- | --- | --- |
  | any scope or no row | no row | `NotDocumented` |
  | no row | any scope | `WiderScope` |
  | a scope | the same scope | none |
  | a scope | another one that covers it | `WiderScope` |
  | a scope | another one that does not cover it | `NarrowerScope` |

- The name of a variable counts wherever the command spells it and no letter, digit, or underscore
  follows, so `$NAME`, `${NAME:-x}`, `printenv NAME`, and `env | grep NAME` all count. What stands
  before it makes no difference, as in `grep -eNAME` and `grep '\bNAME='`. A name that a shell joins
  from parts counts too. Quotes make no difference:
  `sh -c '$CLAUDE_PROJECT_DIR/a'` passes the name to a program that reads it, and Claude's plugin
  reference says that `${...}` references resolve anywhere in a command. A name that is only text,
  as in `echo NAME`, counts too, and so does the end of another name, as in `$MY_NAME`. That can
  report a change where there is none. The search finds the exact spelling of a name, in the same
  case, with no letter, digit, or underscore after it. A pattern that matches the variable in
  another way is missed and can give `Same`. Examples are `grep 'CLAUDE_PROJECT_DIR_*='`, `grep
  CLAUDE_PROJECT`, and `grep -i claude_project_dir`. The search goes from left to right, takes the
  longest name at each place, and does not search it again, so `$CLAUDE_PLUGIN_DATA` holds no
  `PLUGIN_DATA`. A template counts with spaces inside its braces and before any character, so a
  Copilot command with `{{project_dir}}` is `Changed` for Claude and Codex.
- A variable without a row passes as the user's own, whatever its prefix is: `$CLAUDE_FOO` is
  `Same`. No page that was read reserves a prefix for its host.
- A file that is translated to its own host is judged by the report of `parse`. `Exact` and
  `SpellingOnly` become `Same`, whatever their coverage and their variables are. `Respelled`
  becomes `Changed`, because the written matcher can match other tools: Codex `^Bash$` is written as
  `Bash`.
- The kept entries never change their order. An entry that would reopen an event which the target
  file has left is dropped with `SplitEvent`. No file leads to that today, because a file states
  each spelling of an event once, and each payload has its own spelling of an event. Several files
  that become one do not lead to it either; see [Projected hook files](#projected-hook-files).

The target file reads back as the kept bindings in their order, each without the parts that its
differences name. Tests check this with generated
files for each of the nine pairs of hosts. Each directory in `conformance/hooks/translations` is a
case for every implementation: `case.json` has the two hosts, the result, and the outcome of each
entry as codes, `input.json` is the source file, and `expected.json` is the target file byte for
byte. In place of `input.json`, a case can have `bindings.json`, a `HOOK_BINDINGS` document for
which `source` names the origin. For the target `pi`, `expected.json` is such a document with the
kept bindings. A `case.json` with `rejects` names the code with which the source itself rejects. No Pkl schema describes `case.json`. The translator has these limits:

- The bytes are not the bytes of the source file, even on the same host. `render` writes its own
  layout and the written spelling of each name.
- `Same` speaks of what the table states. It does not prove that an absent timeout means the same
  default on both hosts, that a variable without a row has a value on the target, or that the
  command itself does the same there. For a variable with a row it proves that both hosts are
  documented to set it for the same hooks. The table has no coverage for session
  sources and no evidence from a native host that ran a hook.
- A variable that is documented on both hosts can have another value on each one.
- A name that the command computes when it runs is not found, as with `"${KIND}_DIR"`, and neither
  is one that only a program or script which the command starts reads. A pattern that matches a
  variable in another way than by the exact spelling of its name, as in the examples above, is not
  found either. Then `Same` can be wrong.
- A file of a shape that `parse` rejects gives no outcomes, and one malformed entry is enough, such
  as a command hook without a command.
- When a JSON object has the same key twice, the reader keeps only the last one. The entries under
  the first one reach neither `parse` nor an outcome.
- An outcome has the place of an entry in the file only when `parse` could not model it. The others
  have the position and the binding. `translate_files` adds the place of every entry.

#### Hooks without a hook file

Two functions in `src/xchg/hooktranslate.py` take several sources of hooks. `translate_files` writes
the file of a host, and `serve` gives bindings for an `Extension`, a target that xchg is to serve
without a hook file. Its only member is `PI`. Both decide each entry in the same way. A source is a
`SourceFile`, for a `HOOKS` component, or `SourceBindings`, for a `HOOK_BINDINGS` component, which
states the bindings and their origin. A projection to Pi calls `serve`, unless the producer has
[a runtime of its own](#hooks-and-instructions-in-a-pi-package).

A `SourceBindings` exists only when its origin can state each of its bindings. For a host that is what
`render` writes, and for Pi what `serve` keeps. Any other binding rejects with
`UNSUPPORTED_HOOK_ORIGIN`, because a target would run a hook that the origin never loads. A Claude
binding with the payload `CAMEL_CASE` is one, and so is a Copilot binding with a status message or
with named session sources.

A binding has no matcher that was read. Its coverage is the one of the matcher that its origin writes
for the tool, so it has the outcome of the file that the origin would have for it. For a binding from
Pi the coverage is `EXACT`.

For the target `PI` these rules apply. They are the contract for the extension of xchg. The runs in
[Hooks and instructions in a Pi package](#hooks-and-instructions-in-a-pi-package) cover only what that
section names:

| Part of a hook | On Pi |
| --- | --- |
| each event and set of session sources | is kept |
| a status message | is kept with `StatusNotAlwaysShown`, unless the source is Pi |
| a tool | is kept with the coverage `EXACT`, because the target compares the neutral tool. So a matcher of the source with another coverage gives `NotProven` (`TOOLS_NOT_PROVEN`), such as `NARROWER` to `EXACT` from Claude |
| the payload `SNAKE_CASE` | is kept |
| the payload `CAMEL_CASE` | drops the hook with the missing rows, as on Claude and Codex |
| `PRE_TOOL` from Claude or Codex | is kept with `FailureBlocks` |
| `PRE_TOOL` from Copilot | is kept with `FailureBlocks` at a timeout |
| `CLAUDE_PROJECT_DIR` in a command | has the scope `EVERY_HOOK`, so a command from Codex or Copilot gets `WiderScope` (`VARIABLE_WIDER_SCOPE`), and one from Claude has no difference |
| another variable of the table `environment` | is `NotDocumented` |

Pi's documentation of extensions is the source for the status message: `ctx.hasUI` is `false` in
print mode and JSON mode, and `setStatus` needs it.

`normal_form` in `src/xchg/nativehooks.py` tells whether a hook file can become bindings without a
loss. It gives the bindings only when every entry is `Exact` and `render` writes the same bytes, and
else a `NotNormal`: `UNREADABLE`, `NO_ENTRY`, `NOT_EXACT`, or `OTHER_BYTES`. An ingest asks it for each
registered hook file.

#### What a failed hook does

`failed_hook` states one fact for each side: what becomes of the tool call when the hook before it
fails. A hook fails when its command does not start, runs out of time, or ends with a status that
does not decide about the call. The contract for the Pi extension also counts a command that a signal
ends and one that writes more than 1 MiB of output. A `FailureFact` cannot be stated without at least
one evidence, and an assumption is none. So a new side needs evidence before the code type-checks.

| Evidence | Ground | Ways to fail that it covers |
| --- | --- | --- |
| `Documentation` | a quoted page of the vendor | taken for every way. Claude's page, quoted below, states exit codes other than 0 and 2, and a timeout. A signal and too much output are taken as covered, without a quotation |
| `Specified` | the contract of xchg's own extension | every way |
| `Measured` | the named cases of `conformance/live`, which `bin/live` runs on the real host | the hook exits with 1, its command is absent, it runs past its stated timeout, or `SIGKILL` ends its shell |

| Side | The call | Evidence |
| --- | --- | --- |
| Claude | `ALLOWS` | `Documentation`: its [hook reference](https://code.claude.com/docs/en/hooks), read on 2027-01-01; `Measured`: `claude-failed-tool-hook` and `claude-failed-file-hook` |
| Codex | `ALLOWS` | `Measured`: `codex-failed-tool-hook` and `codex-failed-file-hook` |
| Copilot | `BLOCKS_UNLESS_TIMED_OUT`: the call runs when the hook runs out of time | `Measured`: `copilot-failed-tool-hook`, `copilot-failed-tool-hook-snake-case`, and `copilot-failed-file-hook` |
| Pi | `BLOCKS` | `Specified`: the contract for the extension in "Hooks without a hook file"; `Measured`: `pi-failed-tool-hook` and `pi-failed-file-hook` |

A test reads the `tool-hook.json` of each named case. The case must be for the host of the row, and have
the ways to fail that the row names. Each result that it expects must agree with the row: `TOOL_RAN`
with `ALLOWS`, and `TOOL_HELD` with `BLOCKS`. With `BLOCKS_UNLESS_TIMED_OUT` it is `TOOL_RAN` for
`TIMED_OUT` and `TOOL_HELD` for each other way. The versions and the dates are in
[A hook that fails before a tool](#a-hook-that-fails-before-a-tool).

Claude's page calls an exit code other than 0 and 2 a "Non-blocking error", after which the "action
proceeds" unless the hook has `"onFailure": "block"` or another stated exception applies. A binding
cannot hold that field, so `parse` reads an entry with it as `EXTRA_FIELD`. The page also says that
on `PreToolUse` a hook that timed out "doesn't block the tool call", with the same exception.

A hook before a tool that goes from a side that allows the call to one that blocks it gets
`FailureBlocks`, and one that goes the other way gets `FailureAllows`. One that goes between two sides with the same
fact gets `FailureNotMeasured` (`FAILURE_NOT_MEASURED`), unless the evidence of both covers every way. This holds for every pair of
sides, and for files and bindings alike:

| From | To Claude | To Codex | To Copilot | To Pi |
| --- | --- | --- | --- | --- |
| Claude | none | `FailureNotMeasured` | `FailureBlocks` | `FailureBlocks` |
| Codex | `FailureNotMeasured` | none | `FailureBlocks` | `FailureBlocks` |
| Copilot | `FailureAllows` | `FailureAllows` | none | `FailureBlocks` at a timeout |
| Pi | `FailureAllows` | `FailureAllows` | `FailureAllows` at a timeout | none |

So a projection from Codex to Copilot reports each guard, because a guard whose command cannot start
stops every call on Copilot. In the other direction, a guard that denied the call by failing lets it pass,
and the finding says so.

When one side has only `Measured`, the finding names the measured ways that it speaks of, and
says that no run covers another exit code or too much output. Copilot differs from Claude and Codex in
each measured way but a timeout, and from Pi only at a timeout. The tool-hook cases behind it call
the shell tool and the tool that makes a file, and the table takes their result for every tool. Each guard of these cases has a stated timeout. For a
binding without one, the default of each host decides, and no run compared the defaults.

Nothing is reported in two cases: the source and the target are the same side, which is one program, or
both sides have the same fact and evidence for every way. No pair of two sides is in the second case today.
For every other pair a finding names what is known. So a guard from Pi, which blocks the call at a
timeout by contract, gets `FailureAllows` with `TIMEOUT` on Copilot, because Copilot lets the call run
then. The hook is kept with each of these differences, because a dropped guard protects nothing on the
target.

### Names without a row

These candidates are not confirmed, so they have no row:

- A camelCase Copilot matcher for `FILE_EDIT`. The documentation lists the tool names `create`
  and `edit` but states no matcher for file edits, so only a hook with the payload `SNAKE_CASE`
  can ask for them.
- A filter by session source on Copilot. The documentation lists the events that accept a
  matcher, and a session start is not one of them.
- A status field on Copilot. A hook there prints its progress instead.
- `MultiEdit` on any host: Claude's permissions page names only a "legacy `MultiEdit`", and the
  tools reference does not list it. It stays in the Codex row that a file shows.
- `Write|Edit|NotebookEdit` on Claude is documented, but only for hooks of the Agent SDK.
- A null matcher on any host.
- `Bash|PowerShell` and `Bash.*` on Claude are documented, but they match more than `SHELL` does.
- `Write|Edit` on Codex is documented, but only for another event.

`docs.github.com` was not read. The rows for Copilot cite the source files of that site, and the
changelog, each at a fixed commit.

### Lists of session sources

A matcher of Claude or Codex can list several session sources. The table has no row for each set.
It has one row for each single source and, in `sourceLists`, the `form` of a list for each host:

| Host | Form | Between two items | Example |
| --- | --- | --- | --- |
| Claude | `BAR_OR_COMMA` | `\|` or `,`, with any number of spaces on both sides | `startup, resume` |
| Codex | `BAR` | `\|` | `startup\|resume` |
| Copilot | no entry | no list | none |

The evidence of a form is a list of quotations from the pages of the vendor:

- Claude: a matcher of only letters, digits, `_`, `-`, spaces, `,`, and `|` is an "Exact string, or
  list of exact strings separated by `\|` or `,` with optional surrounding whitespace". The page
  names the values `startup`, `resume`, `clear`, `compact`, and `fork`. A space is the only
  whitespace among those characters, so a list with a tab is unmodeled.
- Codex: "The `matcher` field is a regex string that filters when hooks fire." Its examples are
  `startup|resume` and `startup|resume|clear|compact|fork`. A comma or a space in a regular
  expression stands for itself, so neither one separates two sources. The page does not say whether
  the expression must match the whole source. No documented source contains the name of another one,
  so the list means the same set of these five in both cases.

An item is the written matcher of one source. `matcher_of` in `src/xchg/nativehooks.py` decides the
one spelling that `render` writes for a set. A set with a row gets the written spelling of its row,
which is `^(startup|resume|clear|compact)$` for those four sources on Codex, because a hook file
shows it. Every other set gets its names with `|` between them, in the order `startup`, `resume`,
`clear`, `compact`, `fork`. `parse` reads a list in one of three ways:

| Matcher | Claude | Codex |
| --- | --- | --- |
| the written spelling | `Exact`: `startup\|resume` | `Exact`: `startup\|clear` |
| another order, a repeated name, or another separator of the form | `SpellingOnly`: `startup, resume` | `SpellingOnly`: `clear\|startup` |
| a list with any other item | `MATCHER`: `startup\|foo` | `MATCHER`: `startup, resume` |

An unknown or empty item makes the whole matcher unmodeled, because the known names alone are
another set. A space before the first item or after the last one does the same, since the page of
Claude does not clearly allow it there. On Codex `startup|resume|clear|compact` reads as
`SpellingOnly`, because the row of that set has the pattern.

This is every matcher that means a set of session sources:

| Host | Every source | Named sources |
| --- | --- | --- |
| Claude | no matcher; also reads `*` and an empty one | all 31 sets, as a list |
| Codex | no matcher; also reads `*` and an empty one | all 31 sets, as a list; also reads `^compact$`, and has the pattern for the four sources |
| Copilot | no matcher | none |

A list of all five sources is `ONLY`, and an entry without a matcher is `EVERY`. No native host has
run a hook with any of these lists.

### Projected hook files

A projection from one of Claude, Codex, and Copilot to another one translates every hook file that
the source registers and that the IR has as a `HOOKS` component.
[Bindings in a projection](#bindings-in-a-projection) is about the other hooks. `hook_route` in
`src/xchg/hosts/base.py` decides which pairs of hosts do this.
`translate_files` reads the bytes of the author, and keeps the outcomes of each file apart. A
projection takes these bytes before it changes any file, and it takes each path once, also when
several components name it. When several files become one, it groups their hooks by event. The
events stand in the order in which the files first name them, and the hooks of one event in the
order of the files. So a hook is lost because of another file only when that one has an equal command for
the same event, and the target would not run both as the source does.

| Target | One hook file | Several hook files |
| --- | --- | --- |
| Claude | is translated at its path | become `hooks/hooks.json`. From Claude itself, see [below](#hook-files-of-the-origin) |
| Codex | is translated at its path | are each translated at their path |
| Copilot | becomes `hooks.json` | become `hooks.json` |

When several files become one, or a file becomes `hooks.json` on Copilot, the source files stay in
the plugin as files that the target does not register. They keep the shape and the names of the
origin, and only their root variable is rewritten.

`findings` gives each outcome one finding or none, and its subject is the path of the source file
with the place of the entry:

| Outcome | Finding | Detail |
| --- | --- | --- |
| `Same` | none | none |
| `Changed` | `REWRITTEN` | each difference by its code, with its values |
| `Dropped` with `Unmodeled` | `DROPPED` | `UNMODELED` and the feature; the subject names the part |
| `Dropped` with `NotWritten` | `DROPPED` | `MISSING_ROWS` and each row, or `SPLIT_EVENT` or `REPEATED_COMMAND` and the event |

The codes are those of `case.json` in `conformance/hooks/translations`. A command that names the
root variable gets the target's spelling, and the file has a `REWRITTEN` finding for that.

When the target can hold no entry of a file, the file is not written and the manifest does not name
it. When the hook files become one document and no entry is kept, no document is written. The target
then registers no hook.

A hook file can have a second use: another component names it or a directory that holds it, or a
path that the IR keeps for the target does. One file can be the hook file and the MCP file of a
Claude plugin, for example. A kept `skills` value of `./style` holds `style/h.json`. A kept value is
a path in each field that the target reads as one, and in another field when it starts with `./`. So
a category such as `hooks` holds no file. Only a string, or a string in a list, directly in the
`manifest` or `entry` section counts. A projection never removes a file with a second use. It
writes the translated `hooks` into it, or an empty object when the target can hold no hook. Every
other field stays, and no finding calls it dropped. The file is registered as a hook file only when
a hook is kept. No page that was read says whether a host accepts such other fields in a hook file. Runs do:
Codex starts no hook beside them, so such a file with a hook rejects for Codex. Claude and Copilot start each one.

In the names and values of these other fields, the variable that the source host writes for the
plugin root becomes the one of the target, with the same `REWRITTEN` finding as in a command. This
is the same for every reason why the file has a second use.

The `path_fields` of a `Convention` in `src/xchg/hosts/base.py` are the fields that a host reads as
a path. The page about the plugin manifest of each vendor is the evidence:

- Claude: "Every component key accepts a path relative to the plugin root." These keys are `agents`,
  `commands`, `hooks`, `lspServers`, `mcpServers`, `outputStyles`, `skills`, and `workflows`. The
  type of `types` is "Path". "A top-level `themes` key still loads", and so does `monitors`.
- Codex: a hook field "can be a single path, an array of paths," or inline hooks. An example has
  `"apps": "./.app.json"`. `onboardingSkill` is a "path relative to the plugin root". The page says
  that a manifest declares `skills: "./skills/"`. It says that the manifest references `.mcp.json`,
  but not by which field, so the evidence for `mcpServers` is only what the Codex module reads.
- Copilot: the table "Component path fields" lists `agents`, `skills`, `commands`, `hooks`,
  `extensions`, `mcpServers`, and `lspServers`.

Claude and Codex want each path to start with `./`. A path without it still keeps its file, and the
manifest gets the value as the IR spells it. For [bindings](#bindings-in-a-projection) from Claude such a
path in `hooks` rejects, because Claude [refuses the plugin](#hooks-of-a-claude-manifest). In `hooks` of Codex such a path
rejects, because Codex 0.180.0 ignores it. No page that was read states these fields for Amp and Pi, and
no projection to them asks for the fields.

The same rewrite applies to a source file that stays beside a merged document, and to an MCP file for
Amp and Pi, which do not read it. For Claude, Codex, and Copilot, [MCP servers](#mcp-servers) has the rule.
It changes only the strings that name the variable, and every other byte of the file stays. When
the rewrite makes two names of one object equal in any of these files, at any depth, the projection
rejects with `OUTPUT_CONFLICT` and names both, because the file can hold only one of the two values.

An MCP file that is no JSON document, such as one with comments, is rewritten as text, and nothing
looks for equal names in it. A document that xchg refuses to read, for example because of its depth,
rejects with the code of that refusal when it names the variable. Without the variable it is copied.

The spelling `COPILOT_PLUGIN_ROOT` stays in these fields without a finding, as it does in an MCP
file. The page that states this variable is about hook commands, so only a hook command with it is
rewritten.

The IR can keep a `hooks` value for the target in the `manifest` or `entry` section of `extensions`.
`register_hooks` in `src/xchg/hosts/base.py` decides which hook files are written, and it checks
this value on every host other than the origin. A path stays when the projection writes a hook file
for the target there, or when it is another file of the plugin, because the author of the IR wrote
that one for the target. Every other path is removed and reported as `DROPPED`. That includes a
source hook file that only lies beside `hooks.json`, because it has the names of the origin. An
inline value names no file. When the projection writes its own `hooks` value, that one replaces the
value, and a `DROPPED` finding for `<host>.manifest.hooks` has the value that is gone. Without one, the
inline value stays.

Both hooks of `copilot-basic` are dropped for Claude and Codex: one has a PowerShell command, and
the other reads a camelCase payload.

These limits apply:

- A hook file that `parse` rejects as malformed fails the projection of the marketplace with the
  code of that rejection, and the message names the file. A Copilot file without `version` 1 is one.
  A projection to the same host copies such a file, and `check` rejects it with the same code.
- A hook file that states no hook, such as `{"hooks": {}}`, stays a registered file that states none.
  An event without an entry is not written.
- An entry with several commands gives a binding for each, and the target file has an entry for each. The
  host of the source starts each one: Claude Code 2.1.358 and Codex 0.180.0 ran both commands of a
  `PreToolUse` entry in the [tool-hook cases](#a-hook-that-fails-before-a-tool) on 2027-01-02. In the cases
  one command passes and the other blocks. No run covers two that answer with different JSON. The hook file
  itself stays a file in the IR, because `render` would write another layout.
- Equal commands for one event are one hook where the host runs them once. These are runs by hand with
  `bin/live` on 2027-01-02, with two equal commands for each of the four modeled events, in one entry and in
  two:

  | Host | The equal commands that ran |
  | --- | --- |
  | Claude Code 2.1.358 | the last one that the event starts, in one entry and in two |
  | Codex 0.180.0 | each one |
  | Copilot 1.0.129 and Pi 1.12.0, which got an entry or a binding for each | each one |

  That it is the last one is from `PreToolUse` with the timeouts 1 and 60 in both orders and a command that
  takes 4 seconds. With the matchers `Bash` and `Bash|Edit`, or `startup` and `startup|resume`, one event starts
  both and the last one ran. With `Bash` and `Edit` both stay. Another timeout, status, `async` or `shell` makes
  no second hook, and another `if` or `args` does.

  From Claude, a command that an equal one replaces is `UNMODELED REPEATED_COMMAND`. Of two that one event starts,
  the one with more session sources converts, whichever is last, because the other one would lose starts. Of two
  with equally many it is the last one. When a later one with the same matcher has no binding, none converts. When
  its matcher has another text, the earlier one converts: the command still runs once, but with the fields of
  the earlier one.

  A target file gets the first of equal commands, and each later one is dropped with `REPEATED_COMMAND`, in two
  cases. Claude would leave one of them out without a word, so a later hook is lost with the session sources that
  only it has. Copilot has no filter for session sources. When one of two equal session starts names its sources,
  Copilot would start both for each start, and the source starts only one of them for some. So Copilot gets the
  first one. It drops each later one too that is equal to a hook whose sources were lost, and that can lose starts:
  when the source starts both for the same named source, and when several hooks for every source follow a named one.
  In each other case Codex, Copilot and Pi get a command as often as it is stated.

  xchg compares the commands of one hook file of Claude. No run covers equal commands of two hook files or of two
  plugins. They are two hooks for xchg, and the two cases above apply to them.
- **Hook files that a host refuses.** One value that Claude refuses stops every hook of its event, and the hooks
  of the other events start. Runs of Claude 2.1.358 on 2027-01-02 with one file for each value gave this rule:

  | Hook | Must have | Checked when present |
  | --- | --- | --- |
  | every type | a known `type` | `if`, `timeout`, `statusMessage`, `once` |
  | `command` | `command` | `shell`, `args`, `async`, `asyncRewake`, `rewakeMessage`, `rewakeSummary`, `onFailure` |
  | `prompt` | `prompt` | `model`, `continueOnBlock` |
  | `agent` | `prompt` | `model` |
  | `http` | `url` | `headers`, `allowedEnvVars`, `onFailure` |
  | `mcp_tool` | `server`, `tool` | `input` |

  A checked field stops the event when it is null or has another type. A `timeout` of 0 or below, the shell `zsh`, and an
  `onFailure` other than `block` and `continue` stop it too, and so does a null `matcher`. A URL
  needs a scheme, and with `http`, `https` or `ftp` also a host without a space and a port up to 65535. A field
  that is not in the row of its type stops nothing, also with the value null, and an unknown event stops nothing. A
  `description` of the file that is no text stops all its hooks.

  Codex 0.180.0 reads a file as a whole, so one value that it refuses stops every hook of the file. Runs on the same day
  gave these values: a known event that is no list; a `matcher` or `description` that is a number; an unknown or absent `type`,
  and `http` is unknown to it; a `command` without its text; an `mcp_tool` without its names, or with an `input` that is no
  object or has a null; on a `command`, an `async` that is no boolean and an `onFailure` other than null, `block` and
  `continue`; and for `command` and `mcp_tool` a `statusMessage` that is a number and a `timeout` that is below 0, past 64
  bits, or not written as an integer. It passes over each other field, whatever its value is, and over an event that it does not know.

  `src/xchg/claudeshape.py` and `src/xchg/codexshape.py` hold these rules. The other hooks that such a value stops are
  `UNMODELED REFUSED_EVENT`, so no target runs a hook that the source did not start. When the value has a type that the
  reader refuses, such as a text for `timeout` or a missing `type`, the whole file rejects. These cases go the safe way
  without a run: a URL counts as refused when its form is not one that Claude took, such as an address in IPv6, a user name,
  or the scheme `ws`, and so does a wrong value in an event that Codex may not know.

  Codex also starts no hook of a file that has another name beside `hooks` and `description`. The names `note`, `version`,
  `$schema`, and `mcpServers` each had a run, and Claude and Copilot start the hooks beside them. So a hook of such a Codex file is
  `UNMODELED REFUSED_EVENT` too. When another part of a plugin needs fields in a hook file, a projection to Codex rejects with
  `OUTPUT_CONFLICT`. Another file of the same plugin stays in force: with the case
  `codex-refused-hook-file`, the hooks of its second file alone ran on Codex, Claude, Copilot, and Pi.

  One gap is older and still open. What Copilot does with a refused value had no run, so a
  Copilot file loses only the hook that has it.
- `Same` has no finding, although the translator writes its own layout and the target's spelling of
  each matcher.
- A stored hook file that the source does not register is copied, unless the target would load it.

A test projects every case to both other hosts. The target can read each entry of every hook file
that stands for a component of the source. Every path that a manifest or a catalog entry names in a path field of its host exists.
When the two hosts have different root variables, no projected hook file or MCP file names the one
of the source.

### Bindings from an ingest

The ingests of Claude, Codex, and Copilot give a registered hook file to the IR as `HOOK_BINDINGS` when
no byte is lost by it. `bind_hooks` in `src/xchg/hosts/base.py` decides it. Every other hook file stays a
`HOOKS` component, and its projections do what they did before. A file becomes bindings when all of these
hold:

| Rule | Else, for example |
| --- | --- |
| `normal_form` gives its bindings | an entry that no binding can hold, other white space, or a file that `parse` rejects. An ingest does not reject that file, and `check` does |
| It is not executable, as no written hook file is. Like a lock, this looks at the executable bit alone, so the umask of a checkout changes nothing | a file with the mode 0755 |
| No other component names the file or a directory that holds it | an MCP component at the same path, a file below a skill, or a path that a Codex manifest lists twice |

These rules are about the whole plugin, and when one does not hold, every hook file of it stays:

- `admit_bindings` accepts the bindings for the origin, and no host finds a component of another kind at
  the path. So no tree that projects with its files starts to reject.
- `kept_hooks` knows what the `hooks` value of the manifest loads. Inline hooks are not known in this
  way.
- A kept `hooks` value of the origin names no absent file, because a projection of bindings removes such
  a path, also for the origin.

Claude's default file and a second one that the manifest names both become bindings, and
[each comes back at its path](#hook-files-of-the-origin). Claude's ingest does not model a `hooks` list:
the files of a list are no components. So beside a list that names another file, the default file stays a
`HOOKS` component, and the value and all files of the list come back as they were.

No target has a copy of a file that became bindings. So a command that reads its own hook file, such as
`jq . ${CLAUDE_PLUGIN_ROOT}/hooks/hooks.json`, does not find it on a host that gets another path, and no
finding says so.

Inline hooks of a catalog entry or of a manifest, and PowerShell commands, have no bindings. Amp
gives none, and Pi has [its own way](#hooks-and-instructions-in-a-pi-package). `test_ingest_hook_bindings.py` compares the projection of the bindings to the origin with the
one of the files, for each place and each form of a manifest and an entry in its tables.

### Bindings in a projection

No projection copies a file of the source for a `HOOK_BINDINGS` component. Each projection, whatever
its target, gives the bindings to `translate_files` as `SourceBindings`, in the order of the components
and beside the files of `HOOKS` components. Nothing renders them to the form of the origin first. `Builder` in
`src/xchg/hosts/base.py` makes this list for every target. The matcher that the origin would write for
a tool is what a finding compares with the matcher of the target.

| Target | File | Manifest |
| --- | --- | --- |
| Claude | one hook component: its path; several: `hooks/hooks.json`; from Claude itself see [below](#hook-files-of-the-origin) | `hooks` for another path than the default |
| Codex | one file for each component, at its path | `hooks` lists them, or the plugin has the mark of the default place |
| Copilot | `hooks.json`; from Copilot itself the path of the component | `hooks`, except in an Agent Plugins manifest |
| Amp | none | none |
| Pi | `xchg/plugin.json` has the bindings of every component, see [below](#hooks-and-instructions-in-a-pi-package) | `pi.extensions` lists `xchg/extension.mjs` |

Hook components are those of both kinds, so a plugin can mix them. Every written file has the mode
0644 and the root variable of the target. A projection to the origin writes what `render` writes for
that host, with the hooks grouped by event, and has no finding for them.

A component with bindings has a file only on a host that registers it. So nothing stays at its path
beside `hooks/hooks.json` or `hooks.json`, or on Amp or Pi. A target that can hold none of the
bindings gets no file either, and its manifest names none.

| Case | Finding or rejection |
| --- | --- |
| A hook is kept and can do something else on the target | `REWRITTEN`, `<path>:bindings[<index>]`, each difference |
| The target cannot hold a hook | `DROPPED`, `<path>:bindings[<index>]`, the reason |
| The target is Amp, or Pi with a runtime of the producer | one `DROPPED` for each component, `<path>`, with the number of its hooks |
| A `LOCAL` plugin stores a file at the path | The file is not copied. `REWRITTEN`, `<path>`, when it has other bytes than the origin would get for the bindings. For Pi that is every file |
| A kept `hooks` value names a path at which the projection writes no file | `DROPPED`, also on the origin host |
| The origin is Amp, or it cannot state a binding | rejects with `UNSUPPORTED_HOOK_ORIGIN`, for every target |
| A directory in `files` of a `COMPOSED` plugin holds a file at the path | rejects with `OUTPUT_CONFLICT`. The IR sees only the entry of `files`, so a projection decides |
| The path is a directory of the plugin, or is below one of its files | rejects with `OUTPUT_CONFLICT` |
| The path is inside `.git` | rejects with `UNSAFE_PATH` when the `Marketplace` is built, as for a component or file of every kind |
| The origin would not load the hooks from there | rejects for every target, see below |
| The origin or the target finds a component of another kind at the path, such as a skill | rejects with `MISPLACED_HOOKS` |
| Any host reads a manifest, a generated entrypoint, a marketplace file, `.mcp.json`, `.github/mcp.json`, `.lsp.json` or `mcp.json` at the path | rejects with `MISPLACED_HOOKS`, for every target |
| The path is `skill.json` or `agents/openai.yaml` beside a `SKILL.md`, where xchg reads the facts of that skill | rejects with `MISPLACED_HOOKS`, for every target |

A target must not run a hook that the origin does not load. So `admit_bindings` in
`src/xchg/hosts/base.py` asks the rule of the origin, with the manifest that the IR keeps for it, before a
projection to any host. The code is the one of a projection to the origin:

| Origin | Rejects | Code |
| --- | --- | --- |
| Claude | The `hooks` value of the manifest or of the entry is one that [Claude refuses](#hooks-of-a-claude-manifest), or the path of a hook component does not end in `.json` | `INVALID_EXTENSION` |
| Claude | The catalog entry is the manifest, and its inline hooks replace every hook file, or the path of a hook component is not `hooks/hooks.json` | `INVALID_EXTENSION` |
| Claude, Copilot | The plugin stores a hook file at a place that the origin loads by itself, and no component stands for it | `STORED_HOOKS` |
| Claude, Codex, Copilot | The kept `hooks` value of the manifest loads other files than the hook components say | `INVALID_EXTENSION` |
| Codex | The mark of the default place contradicts the path, or xchg does not model the kept `hooks` value | `INVALID_EXTENSION` |
| Copilot | The Agent Plugins manifest cannot name the path, its version is not supported, or Copilot reads another manifest first | `UNSUPPORTED_MANIFEST` |
| Copilot | The mark of the default place contradicts the path | `INVALID_EXTENSION` |
| Copilot | The plugin has a second hook component | `INVALID_SHAPE` |
| Copilot | The catalog entry has `hooks` beside a file at the default place | `UNDECIDABLE_HOOKS` |
| Copilot | Copilot also loads a root `hooks.json` in the portable form | `UNSUPPORTED_HOOKS` |

When the extension of the origin keeps a `hooks` value for the manifest, `kept_hooks` in
`src/xchg/discovery.py` says which files the origin loads because of it. They must be exactly the paths
of the hook components, of both kinds. An inline value, a path that no component has, and a component
that the value does not name all reject. So does a spelling that xchg cannot say the origin loads: for
Claude and Codex a path without `./`. Copilot takes both spellings. Claude also loads `hooks/hooks.json`
beside each value [with which it installs the plugin](#hooks-of-a-claude-manifest), so the value need not name
that one. An Agent Plugins manifest of Copilot has no `hooks` field, so a value there says nothing.

Claude refuses a plugin whose manifest names a hook path without `./`, so an ingest and
each projection reject it.

The rule asks about the path of each component. So a Claude plugin without a `plugin.json` cannot have
two of them, although a projection to Claude merges several into the one file that it loads.

A hook file must not become a manifest or a list of servers either. `readers` in the same module has the
places of all five hosts, also those that only Copilot reads, such as `.plugin/plugin.json`. The rule of
the origin comes first: from Copilot, bindings at `.plugin/plugin.json` reject with
`UNSUPPORTED_MANIFEST`, because Copilot would read them in place of its manifest. From another origin
they are `MISPLACED_HOOKS`.

Pi has no hook file and no manifest value about hooks, so its only rule is the one of `SourceBindings`.
For the target Claude the rule about the catalog entry holds too.

A plugin without bindings has the rules of the table above too when the target is another host than the origin. Those with
`MISPLACED_HOOKS` are for bindings only. The case
`ir-entry-hooks-to-another-host` shows one of them for each target. Without them, a target would run a file that the
origin does not load, or a file that the origin loads would lose its hooks with no finding. These rules hold too:

| The plugin has | Code |
| --- | --- |
| A kept `hooks` path to a stored file that no component has | `INVALID_EXTENSION` |
| `.plugin/plugin.json`, which Copilot reads before the legacy manifest at the root | `UNSUPPORTED_MANIFEST` |
| A default hook file of Copilot beside a `hooks` path without a file. Copilot then runs the default file | `INVALID_EXTENSION`, or `UNSAFE_PATH` for a path that is not in the plugin |
| A root `hooks.json` beside an Agent Plugins manifest of version 1.1.0. Copilot loads it in the portable form | `UNSUPPORTED_HOOKS` |

A list of paths in the manifest of Claude stays a loss with the finding `DROPPED`, because the ingest makes no component
of them. For a composed plugin the rules see the files of the target, so a file that only one host gets can reject
although the origin does not get it. No ingest gives such a plugin.

A projection to the origin has fewer of them, because the same host decides again: the one of the kept `hooks` value, the
one of the mark of the default place, and the one of a stored file that the origin loads by itself. From Claude, the one
about a value that Claude refuses and the one about the end of each path hold too. There, a component that Claude does
not load because of its catalog entry stays a file, and the finding is `REFERENCE_ONLY`.

The rule of the kept value has one exception. Claude's ingest models no list and no inline hooks, and keeps them beside
the component at `hooks/hooks.json`. Claude loads that file with each such value that it accepts. So the value comes
back as it was, and another target reports it as `DROPPED`. Each other target gets the file, because Claude runs it beside
each [value with which it installs the plugin](#hooks-of-a-claude-manifest).

A component of a Claude plugin with a `plugin.json` and no kept value is no contradiction at any path that ends in
`.json`. An ingest turns a path in `hooks` into the component, so the component says that the manifest names it.

The Claude rule follows [Hooks of a Claude entry](#hooks-of-a-claude-entry). Beside a `plugin.json`
inline hooks replace single events, which gives the same finding as for a file.

The findings about a changed payload file do not speak of bindings, because there is no such file:
`Merged`, `Translated`, and the one about a root variable appear for `HOOKS` files only. In a mix their
number counts the files. A stored hook file that the target would load beside the written one rejects
with `STORED_HOOKS`, as in every projection.

#### Hook files of the origin

A projection to the origin registers each hook as often as the origin loaded it. This holds for files,
for bindings, and for a mix:

- Codex gets one file for each component, and its manifest lists each path once.
- Copilot loads the hooks of one component, which has its file at its path.
- Claude gets each component at its path when its manifest can register them so. That is when the kept
  `hooks` value loads exactly the files of the components, and then the value stays as it is. Without
  such a value it is when one component only is not at `hooks/hooks.json`, and then `hooks` names it. So
  the default file and a second one that the manifest names come back with their bytes. The
  `ir-hook-bindings-second-file` case has both.
- Any other set of several components for Claude becomes `hooks/hooks.json`. The manifest then names no
  hook file, because Claude would run the hooks twice.

No host ran the files of the cases `ir-hook-bindings*`. They come from the same writer as the hook
files that the runs cover.

#### Hooks and instructions in a Pi package

A package of a plugin with a hook that Pi can serve, or with an instruction, has two more files. Its
`package.json` lists the first one in `pi.extensions`, and so does the package of the whole marketplace.

- `xchg/extension.mjs` is a copy of `src/xchg/piruntime/extension.mjs`, equal in every package.
- `xchg/plugin.json` is the [data file](#data-file-of-the-pi-extension) of the plugin.

`src/xchg/hosts/pientry.py` writes and reads both. `Builder.serve_hooks` decides each hook with the
function `serve`. The package has no file of a hook component from Claude, Codex or Copilot, because Pi
reads none. One that [something else names](#projected-hook-files) keeps its other fields. A hook file that
is no component, or that comes from Amp or Pi, stays as a file.

| Case | Finding or rejection |
| --- | --- |
| A hook file with a hook that Pi can serve. A `HOOK_BINDINGS` component has no such finding, because no file changes | `REWRITTEN`, `<path>` |
| A hook file without one. For a `HOOK_BINDINGS` component only the next row holds | `DROPPED`, `<path>` |
| A hook that can do something else on Pi, or that Pi cannot serve | `REWRITTEN` or `DROPPED`, `<path>` with the place of the hook, as for every target |
| A hook runs before a tool | `UNSUPPORTED`, `xchg/plugin.json`: the children in which it does not run |
| Two hook components or two instructions have one name, or a name cannot be the name of a file | `DERIVED`, `<path>`, with the name in the data file |
| A `HOOKS` component of an origin that registers no hook file | `REFERENCE_ONLY`, `<path>` |
| The plugin has a file of its own at or below `native.ts`, `xchg/extension.mjs` or `xchg/plugin.json`, also when Pi gets no extension | rejects with `OUTPUT_CONFLICT` |
| A file of the plugin is in place of the directory `xchg` that Pi needs | rejects with `OUTPUT_CONFLICT` |
| The origin does not load the hook file | rejects, with the code of the [rule of the origin](#bindings-in-a-projection) |
| A value breaks a limit of the data file, such as a command over 8192 characters | rejects with the code of the limit |

**Children.** The `pi-subagents` package runs a child in the process of the session or in one of its own.
One in its own process loads the packages of the user, and so the hooks. One in the process of the session
loads only what its profile names. So when a hook runs before a tool, each profile that xchg writes for the
plugin has the line `subagentOnlyExtensions: ../xchg/extension.mjs`. A profile names
no other plugin, because the user can install one plugin without the others.

Runs by hand on 2027-01-01 with the real Pi 1.12.0 in print mode, `pi-subagents` 0.91.0, and a fake provider
installed the aggregate package of the case `claude-hooks-to-pi`, whose guard blocks each `write`:

| Who calls `write` | The guard |
| --- | --- |
| The session | blocks, and the next request to the model has its text |
| The agent `editor` of the plugin, as a child in the process of the session | blocks |
| The same, with the line `subagentOnlyExtensions` removed by hand | does not run, and the file is there |
| The agent `editor` in the background | blocks |
| The built-in agent `worker` in the process of the session | does not run, and the file is there |
| The agent `worker` in the background | blocks |

That a guard runs only once in a background child is from the source of Pi, which drops a second path to one
file. No run counted it.

**Ingest.** In the package of a plugin, xchg accepts only an extension that it writes itself, because it cannot
say what other code does:

| Package | Rejects with |
| --- | --- |
| `xchg/extension.mjs` has other bytes than the file of this version, or is executable | `PI_RUNTIME_CHANGED` |
| `xchg/plugin.json` is refused, is for another plugin, names an instruction at a path that Pi owns, has another layout, or is executable | `UNSUPPORTED_PI_EXTENSION` |
| An MCP file that `xchg/plugin.json` names is absent, is at a path that Pi owns, or has other bytes than xchg writes for the servers there | `UNSUPPORTED_PI_EXTENSION` |
| `pi.extensions` lists another file, or lists none while a file is at or below one of the three places | `UNSUPPORTED_ENTRYPOINT` |
| `native.ts` has no runtime of the producer, as xchg wrote it for instructions before | `UNSUPPORTED_ENTRYPOINT` |
| One of the two files is absent | `MISSING_FILE` |
| `xchg/plugin.json` is no JSON document that xchg reads | the code of the reader, such as `INVALID_JSON` |
| An instruction is not UTF-8, or is absent | `NOT_UTF_8` or `INVALID_SHAPE` |
| A file with the name `hooks` leaves no path for a hook component | `OUTPUT_CONFLICT` |

Two things are not checked. xchg writes the `pi` block, `version`, `type` and `keywords` of the aggregate
package new, so an extension that someone added there is lost without a finding. And a profile without the line
`subagentOnlyExtensions` stays as it is, so the guard does not run in that child.

Each hook of the data file becomes a `HOOK_BINDINGS` component with the path `hooks/<name>.json`, or with a
number after the name when the package has a file there, or stores a skill whose
facts xchg would read there, as the case `pi-hooks-beside-a-stored-skill` shows. The data file has the components
in the order of `hooks/<name>.json`, without the number, so a projection back to Pi gives equal bytes. A change of the extension in a later version of
xchg makes older packages reject. Convert them again from their origin.

**A runtime of the producer.** With `extensions.pi.entrypoint.runtime` the package keeps its `native.ts`,
which calls that runtime. It has no file of xchg, and its hook files stay. The rule about a hook
file that the origin does not load does not hold here, except that a hook file that Codex refuses stays out. Slopsentral has this form until
it takes the extension of xchg.

#### MCP servers in a Pi package

Pi reads no MCP file of a package. So the extension registers the servers of each `MCP` component, and
`src/xchg/mcpservers.py` decides which ones. `src/xchg/hostservers.py` reads the file as its host does, for Pi as for
each other target. Pi gets a server only when it then starts as the origin starts it.
Each other server, and each field without an effect, is `DROPPED` with its place in the file, such as
`.mcp.json:index.cwd`.

The MCP file stays in the package and has the servers that Pi starts, in one layout, with a `REWRITTEN` finding
when that changes it, or when it was executable. When Pi gets none of them, the file has no server, so a later
conversion starts none either. Ingest compares it with the data file. The root variable in it is
`${PLUGIN_ROOT}`.

A conversion from the package to Claude, Codex, or Copilot writes the file with the rules of [MCP servers](#mcp-servers), as
from each other host. `mcpservers.package` reads the file, and `hostservers.write` states each server:

| In the package | For Claude | For Codex | For Copilot |
| --- | --- | --- | --- |
| `${PLUGIN_ROOT}` in a text | `${CLAUDE_PLUGIN_ROOT}` | a path from the directory where the server starts, which is then in the plugin. In the middle of a name, the server is dropped | `${PLUGIN_ROOT}` |
| `cwd` in the plugin | `sh` goes to the directory and then starts the server | relative to the plugin, such as `.` or `./bin` | below `${PLUGIN_ROOT}` |
| no `cwd` | no `cwd` | no `cwd`, but `.` for a server with the root in a text | `.`, the directory of the session |
| `headers` | `headers` | `http_headers` | `headers` |
| The name of a variable in `command` or `args` that only Pi or only the target sets, such as `$CLAUDE_MODEL`, or `PLUGIN_ROOT` also without a `$`, and that `env` does not state | the server is dropped | the server is dropped | the server is dropped |
| `$PLUGIN_ROOT` in `env` or a header. In a URL, the server is dropped in place of the part | that part is dropped | that part is dropped | a copy, because Copilot sets it |
| `$TOKEN` in a text, a variable of the session | a shell there gets it | `env_vars` names it, so a shell gets it | Copilot puts the value there, and a finding says so |

A server of Codex 0.180.0 had only `HOME`, `PATH`, `PWD` and `TMPDIR` in its environment, and the variables that `env_vars`
names. Pi passes its whole environment, and the package has no such list. So a server that needs a variable which its
`command` and `args` do not name starts without it on Codex. A program that reads a variable in its own code does not say so in the file. A name that `env`
of the server states is the same on each host. Pi refuses the names of its own variables there.

On 2027-01-02 the packages that xchg made from the live cases `codex-mcp-servers` and `copilot-mcp-servers` went on to Claude
2.1.358, Codex 0.180.0, and Copilot 1.0.129. Each server started in the same directory and with the same data as on its
first host. On Codex this needed `"env_vars": ["XCHG_LIVE_LOG"]` by hand in each server, because the program writes to the
file that this variable names. Without it, the run on Codex failed.

For Amp the file only gets the root variable of the target.

A file stays `REFERENCE_ONLY` with a reason in these cases, and Pi starts none of its servers:

- Pi can have none of its servers.
- Another component names the file too, so it cannot be rewritten.
- The component is a directory, or `xchg/plugin.json` cannot state its path, such as one with a `#`.
- The origin is Amp, which has no MCP component.
- xchg cannot read the file, or cannot say what the host does with it, such as a file with one field twice.
- The package has a runtime of the producer.

The live cases `claude-mcp-servers`, `codex-mcp-servers`, and `copilot-mcp-servers` also ran on Pi 1.12.0 on 2027-01-02:
each server started in the same directory and with the same data as on its first host.

The hosts read the same file in different ways. Runs of Claude 2.1.358 and Codex 0.180.0 on 2027-01-02 give these
rules. Those for Copilot are in [MCP servers](#mcp-servers):

| In the file | Claude | Codex | For Pi |
| --- | --- | --- | --- |
| The servers below `mcpServers`, or at the top | both forms run | both forms run | both forms are read |
| Another name beside an `mcpServers` object | starts no server | starts no server | dropped |
| Another name beside `mcpServers: null` | not run | starts the server | Pi starts no server of the file |
| `cwd` | no effect: the server runs in the directory of the session | inside the directory of the plugin; absent, the directory of the session | dropped from Claude, kept from Codex. Outside the plugin, or with a `~`, the server is dropped |
| `${CLAUDE_PLUGIN_ROOT}` | expands | stays literal | written as the root of the plugin from Claude |
| `${NAME}` and `${NAME:-text}` | expand in `args`, `env`, `headers`, and `url` | stay literal | the server is dropped, from each host |
| `env` with `"NAME": "${NAME}"`, or `NAME` in `env_vars` of Codex, for a variable that no host sets itself | the server gets the variable | `env_vars` gives it | the server starts, because Pi gives it the whole environment. `env_vars` is dropped. So is `env.NAME` from Claude and Copilot: when the variable is not set, the server on Pi has none, and not the text |
| `$NAME`, a leading `!` | literal | literal | literal |
| `$NAME` in `command` or `args` | a shell there gets the variable | as Claude | the server is dropped when only one of the two hosts sets the variable |
| A leading `~` or `~/` in `command` or `args` | literal | not run | the server is dropped, because Pi puts the home directory there |
| `disabled: true` | the server runs | the server runs | dropped, and the server starts |
| `enabled: false` | the server runs | the server does not run | from Claude dropped, and the server starts. From Codex the server is dropped |
| `url` without `type` | does not run | runs | as the origin does |
| `type: "sse"` | uses the transport SSE | runs as HTTP | dropped from Claude, which has no equal transport on Pi |
| `headers` | sent | no effect | sent from Claude, dropped from Codex |
| `http_headers` | not run | sent | sent from Codex |
| A server name with a space or a `.` | runs | does not run with a space | the server is dropped, because Pi refuses the name |

Claude joins the servers of `mcpServers` in `plugin.json` with those of `.mcp.json`. For one name it starts the server of
the manifest, which can be inline or in a file that the manifest names. In a plugin without `plugin.json`, `mcpServers` of
the catalog entry has this effect. Claude 2.1.358 started these on 2027-01-02, in all
three forms: an object, a path, and a list of both. So Pi does not get a server of `.mcp.json` whose name
`mcpServers` states too. [Default places of MCP files](#default-places-of-mcp-files) says how inline servers and a list get to Pi. When xchg cannot read a file that the field names, Pi gets no server of `.mcp.json`, because each can have
that name. A server that Claude cannot start, such as one with a URL and no `type`, takes no name. One path in `plugin.json` to a file that is
absent, or one with `..`, changes nothing, because Claude passes over it. A path in the catalog entry, below `.claude-plugin/`, or not in
its normal form keeps the doubt, and so does a file that is no JSON, which can be a bundle. These had no run alone.

Pi gets none of the servers of one plugin whose names it takes for equal. A server that was lost counts too when it is in
another file with exactly the same name and its host can start it.

From Copilot, each root variable becomes the one of the package, and a server without `cwd` starts in the plugin. One wrong
entry takes the other servers of its file, as on Copilot. `timeout` is dropped, and so is `tools` when it is `["*"]`. That this
value permits every tool is from the documentation of Copilot and had no run. Another `tools` drops the server.

A variable of a plugin counts also without the `$`, as in `printenv CLAUDE_PLUGIN_DATA`. That Claude gives a server the
`CLAUDE_PLUGIN_OPTION_` variables had no run, and xchg takes them for set there and not on Pi. xchg does not know a variable
that the script of the command sets, or a text that no shell reads, so these also drop a server.

A field that xchg does not know drops the server, because it can change what starts. Pi gets no time limit of a
server, so `startup_timeout_sec` is dropped and the server starts.

Two plugins can have a server with one name. Pi also takes `-` and `_` for the same character in it. Then only the first
plugin that loads gets its server, and the second plugin has a `DUPLICATE_NAME` finding.

These limits apply:

- A server with a variable of the user in another text than the one of the same name in `env` does not start on Pi. Add it to
  the `mcp.json` of Pi.
- A server on Claude gets `CLAUDE_PLUGIN_DATA`, and Pi has no such directory. A program that reads it by itself can fail.
- Pi gives a server the whole environment of its process. What Claude withholds was not run.
- One MCP file can have at most 256 servers for Pi. More reject the conversion with a named code.
- From the code of Pi 1.12.0 and without a run: what it does with `cwd`, with a leading `~`, and with a server of the same
  name in its `mcp.json`. A reload and a change of the session had no run either.

### Hook files in the cases

Amp is outside this model because it registers no hook file, so a hook file in its tree is
`REFERENCE_ONLY` or belongs to no component. Pi is outside it because an extension runs its hooks.
Amp's 11 hook files and Pi's 6 hook files in the cases are therefore not in the table.

This is what every other hook file under `conformance/cases` reads as, with the host whose
tree holds it. A Copilot tree also carries the `HOOKS` files of its origin in the origin's shape.
Copilot does not register those, and they reject. `ROOT_VARIABLE` marks a Claude tree that
carries a hook file which its Amp or Codex source does not register, with `PLUGIN_ROOT` as the
variable.

`POWERSHELL` marks an entry with a second command, which a binding cannot hold. The Claude and
Codex trees of `copilot-basic` have no hook file, because neither host can hold one of its hooks.

| Host | Entries | Bindings | Unmodeled |
| --- | --- | --- | --- |
| Claude | 95 | 83 | `EXTRA_FIELD` 5, `REPEATED_COMMAND` 2, `ROOT_VARIABLE` 2, `UNKNOWN_EVENT` 3 |
| Codex | 77 | 61 | `EXTRA_FIELD` 9, `REFUSED_EVENT` 6, `UNKNOWN_EVENT` 1 |
| Copilot | 45 | 43 | `POWERSHELL` 2 |

The files that reject are not in these totals.

| File | Entries | Bindings | Unmodeled |
| --- | --- | --- | --- |
| `amp-basic/expected/claude/plugins/craft/hooks/scope.hooks.json` | 1 | 0 | `ROOT_VARIABLE` 1 |
| `amp-basic/expected/codex/.agents/plugins/craft/hooks/scope.hooks.json` | 1 | 1 | none |
| `amp-basic/expected/copilot/.github/plugin/craft/hooks/scope.hooks.json` | none | none | rejects with `INVALID_SHAPE` |
| `amp-loader/expected/claude/plugins/craft/hooks/scope.hooks.json` | 1 | 0 | `ROOT_VARIABLE` 1 |
| `amp-loader/expected/codex/.agents/plugins/craft/hooks/scope.hooks.json` | 1 | 1 | none |
| `amp-loader/expected/copilot/.github/plugin/craft/hooks/scope.hooks.json` | none | none | rejects with `INVALID_SHAPE` |
| `claude-basic/expected/claude/plugins/review-kit/hooks/hooks.json` | 1 | 1 | none |
| `claude-basic/expected/codex/.agents/plugins/review-kit/hooks/hooks.json` | 1 | 1 | none |
| `claude-basic/expected/copilot/.github/plugin/review-kit/hooks.json` | 1 | 1 | none |
| `claude-basic/input/plugins/review-kit/hooks/hooks.json` | 1 | 1 | none |
| `claude-edit-guard/expected/claude/plugins/guard-kit/hooks/hooks.json` | 3 | 3 | none |
| `claude-edit-guard/expected/codex/.agents/plugins/guard-kit/hooks/hooks.json` | 3 | 3 | none |
| `claude-edit-guard/expected/copilot/.github/plugin/guard-kit/hooks/hooks.json` | none | none | rejects with `INVALID_SHAPE` |
| `claude-edit-guard/expected/copilot/.github/plugin/guard-kit/hooks.json` | 3 | 3 | none |
| `claude-edit-guard/input/plugins/guard-kit/hooks/hooks.json` | 3 | 3 | none |
| `claude-entry-hooks/expected/claude/plugins/review-kit/hooks/hooks.json` | 1 | 1 | none |
| `claude-entry-hooks/input/plugins/review-kit/hooks/hooks.json` | 1 | 1 | none |
| `claude-entry-hooks-path-without-json/input/kit/hooks/hooks.json` | 1 | 1 | none |
| `claude-hooks-beside-servers/input/plugins/kit/kit.json` | 2 | 1 | `EXTRA_FIELD` 1 |
| `claude-hooks-to-pi/expected/claude/plugins/guard-kit/hooks/hooks.json` | 7 | 5 | `REPEATED_COMMAND` 1, `UNKNOWN_EVENT` 1 |
| `claude-hooks-to-pi/input/plugins/guard-kit/hooks/hooks.json` | 7 | 5 | `REPEATED_COMMAND` 1, `UNKNOWN_EVENT` 1 |
| `claude-stored-hooks/input/plugins/review-kit/hooks/hooks.json` | 1 | 1 | none |
| `codex-authored-directory/expected/claude/plugins/compass/hooks/hooks.json` | 1 | 1 | none |
| `codex-authored-directory/expected/codex/agent-tools/hooks/hooks.json` | 1 | 1 | none |
| `codex-authored-directory/expected/copilot/.github/plugin/compass/hooks.json` | 1 | 1 | none |
| `codex-authored-directory/input/agent-tools/hooks/hooks.json` | 1 | 1 | none |
| `codex-basic/expected/claude/plugins/notes/hooks/session.hooks.json` | 1 | 1 | none |
| `codex-basic/expected/codex/.agents/plugins/notes/hooks/session.hooks.json` | 1 | 1 | none |
| `codex-basic/expected/copilot/.github/plugin/notes/hooks.json` | 1 | 1 | none |
| `codex-basic/input/.agents/plugins/notes/hooks/session.hooks.json` | 1 | 1 | none |
| `codex-edit-guard/expected/claude/plugins/guard-kit/hooks/edits.hooks.json` | 1 | 1 | none |
| `codex-edit-guard/expected/codex/.agents/plugins/guard-kit/hooks/edits.hooks.json` | 1 | 1 | none |
| `codex-edit-guard/input/.agents/plugins/guard-kit/hooks/edits.hooks.json` | 1 | 1 | none |
| `codex-hooks-path-without-dot/input/.agents/plugins/notes/hooks/session.hooks.json` | 1 | 1 | none |
| `codex-lock-drift/input/.agents/plugins/notes/hooks/session.hooks.json` | 1 | 1 | none |
| `codex-locked/expected/claude/plugins/notes/hooks/session.hooks.json` | 1 | 1 | none |
| `codex-locked/expected/codex/.agents/plugins/notes/hooks/session.hooks.json` | 1 | 1 | none |
| `codex-locked/input/.agents/plugins/notes/hooks/session.hooks.json` | 1 | 1 | none |
| `codex-malformed-hooks/input/.agents/plugins/notes/hooks/session.hooks.json` | none | none | rejects with `INVALID_SHAPE` |
| `codex-refused-hook-file/expected/claude/plugins/notes/hooks/first.hooks.json` | 3 | 2 | `EXTRA_FIELD` 1 |
| `codex-refused-hook-file/expected/claude/plugins/notes/hooks/hooks.json` | 3 | 3 | none |
| `codex-refused-hook-file/expected/codex/.agents/plugins/notes/hooks/first.hooks.json` | 3 | 0 | `EXTRA_FIELD` 1, `REFUSED_EVENT` 2 |
| `codex-refused-hook-file/expected/codex/.agents/plugins/notes/hooks/second.hooks.json` | 3 | 3 | none |
| `codex-refused-hook-file/expected/copilot/.github/plugin/notes/hooks/first.hooks.json` | none | none | rejects with `INVALID_SHAPE` |
| `codex-refused-hook-file/expected/copilot/.github/plugin/notes/hooks.json` | 3 | 3 | none |
| `codex-refused-hook-file/input/.agents/plugins/notes/hooks/first.hooks.json` | 3 | 0 | `EXTRA_FIELD` 1, `REFUSED_EVENT` 2 |
| `codex-refused-hook-file/input/.agents/plugins/notes/hooks/second.hooks.json` | 3 | 3 | none |
| `codex-stored-components/expected/claude/plugins/release-kit/hooks/hooks.json` | 1 | 1 | none |
| `codex-stored-components/expected/codex/.agents/plugins/release-kit/hooks/hooks.json` | 1 | 1 | none |
| `codex-stored-components/expected/copilot/.github/plugin/release-kit/hooks.json` | 1 | 1 | none |
| `codex-stored-components/input/.agents/plugins/release-kit/hooks/hooks.json` | 1 | 1 | none |
| `codex-unread-hooks/expected/claude/plugins/notes/hooks/hooks.json` | 4 | 4 | none |
| `codex-unread-hooks/expected/claude/plugins/notes/hooks/session.hooks.json` | 3 | 2 | `EXTRA_FIELD` 1 |
| `codex-unread-hooks/expected/claude/plugins/notes/hooks/turn.hooks.json` | 3 | 2 | `EXTRA_FIELD` 1 |
| `codex-unread-hooks/expected/codex/.agents/plugins/notes/hooks/session.hooks.json` | 3 | 2 | `EXTRA_FIELD` 1 |
| `codex-unread-hooks/expected/codex/.agents/plugins/notes/hooks/turn.hooks.json` | 3 | 2 | `EXTRA_FIELD` 1 |
| `codex-unread-hooks/input/.agents/plugins/notes/hooks/session.hooks.json` | 3 | 2 | `EXTRA_FIELD` 1 |
| `codex-unread-hooks/input/.agents/plugins/notes/hooks/turn.hooks.json` | 3 | 2 | `EXTRA_FIELD` 1 |
| `composed-basic/expected/claude/plugins/craft/hooks/scope.hooks.json` | 1 | 1 | none |
| `composed-basic/expected/codex/.agents/plugins/craft/hooks/scope.hooks.json` | 1 | 1 | none |
| `composed-basic/expected/copilot/.github/plugin/craft/hooks/scope.hooks.json` | none | none | rejects with `INVALID_SHAPE` |
| `composed-basic/expected/copilot/.github/plugin/craft/hooks.json` | 1 | 1 | none |
| `composed-basic/input/source/hooks/scope.hooks.json` | 1 | 1 | none |
| `copilot-agent-plugin/expected/claude/plugins/review-kit/com.github.copilot/hooks/hooks.json` | 1 | 1 | none |
| `copilot-agent-plugin/expected/claude/plugins/review-kit/hooks.json` | none | none | rejects with `INVALID_SHAPE` |
| `copilot-agent-plugin/expected/codex/.agents/plugins/review-kit/com.github.copilot/hooks/hooks.json` | 1 | 1 | none |
| `copilot-agent-plugin/expected/codex/.agents/plugins/review-kit/hooks.json` | none | none | rejects with `INVALID_SHAPE` |
| `copilot-agent-plugin/expected/copilot/.github/plugin/review-kit/com.github.copilot/hooks/hooks.json` | 1 | 1 | none |
| `copilot-agent-plugin/expected/copilot/.github/plugin/review-kit/hooks.json` | 1 | 1 | none |
| `copilot-agent-plugin/input/.github/plugin/review-kit/com.github.copilot/hooks/hooks.json` | 1 | 1 | none |
| `copilot-agent-plugin/input/.github/plugin/review-kit/hooks.json` | 1 | 1 | none |
| `copilot-agent-plugin-root-hooks/input/.github/plugin/review-kit/com.github.copilot/hooks/hooks.json` | 1 | 1 | none |
| `copilot-agent-plugin-root-hooks/input/.github/plugin/review-kit/hooks.json` | 1 | 1 | none |
| `copilot-basic/expected/copilot/.github/plugin/pair/hooks.json` | 2 | 1 | `POWERSHELL` 1 |
| `copilot-basic/input/.github/plugin/pair/hooks.json` | 2 | 1 | `POWERSHELL` 1 |
| `ir-entry-hooks/expected/claude/plugins/review-kit/hooks/hooks.json` | 1 | 1 | none |
| `ir-entry-hooks/expected/claude/plugins/review-kit/kept/hooks.json` | 1 | 1 | none |
| `ir-entry-hooks/input/source/kept.json` | 1 | 1 | none |
| `ir-entry-hooks/input/source/stored.json` | 1 | 1 | none |
| `ir-entry-hooks-to-another-host/input/source/kept.json` | 1 | 1 | none |
| `ir-entry-hooks-to-another-host/input/source/stored.json` | 1 | 1 | none |
| `ir-hidden-hooks/input/source/hooks.json` | 1 | 1 | none |
| `ir-hook-bindings/expected/claude/plugins/kit/hooks/hooks.json` | 7 | 7 | none |
| `ir-hook-bindings/expected/codex/kit/hooks/conduct.hooks.json` | 3 | 3 | none |
| `ir-hook-bindings/expected/codex/kit/hooks/guard.hooks.json` | 2 | 2 | none |
| `ir-hook-bindings/expected/codex/kit/hooks/route.hooks.json` | 2 | 2 | none |
| `ir-hook-bindings/expected/copilot/.github/plugin/kit/hooks.json` | 7 | 7 | none |
| `ir-hook-bindings-beside-file/expected/claude/kit/hooks/hooks.json` | 3 | 3 | none |
| `ir-hook-bindings-beside-file/expected/claude/kit/hooks/native.json` | 1 | 1 | none |
| `ir-hook-bindings-beside-file/expected/codex/.agents/plugins/kit/hooks/native.json` | 1 | 1 | none |
| `ir-hook-bindings-beside-file/expected/codex/.agents/plugins/kit/hooks/review.hooks.json` | 2 | 2 | none |
| `ir-hook-bindings-beside-file/expected/copilot/.github/plugin/kit/hooks/native.json` | none | none | rejects with `INVALID_SHAPE` |
| `ir-hook-bindings-beside-file/expected/copilot/.github/plugin/kit/hooks.json` | 3 | 3 | none |
| `ir-hook-bindings-beside-file/input/kit/hooks/native.json` | 1 | 1 | none |
| `ir-hook-bindings-camel-case/expected/claude/plugins/kit/hooks/turns.json` | 1 | 1 | none |
| `ir-hook-bindings-camel-case/expected/codex/.agents/plugins/kit/hooks/turns.json` | 1 | 1 | none |
| `ir-hook-bindings-camel-case/expected/copilot/kit/hooks/turns.json` | 3 | 3 | none |
| `ir-hook-bindings-in-directory/input/source/hooks/turns.json` | 1 | 1 | none |
| `ir-hook-bindings-second-file/expected/claude/kit/hooks/hooks.json` | 2 | 2 | none |
| `ir-hook-bindings-second-file/expected/claude/kit/hooks/native.json` | 1 | 1 | none |
| `ir-hook-bindings-second-file/expected/codex/.agents/plugins/kit/hooks/hooks.json` | 2 | 2 | none |
| `ir-hook-bindings-second-file/expected/codex/.agents/plugins/kit/hooks/native.json` | 1 | 1 | none |
| `ir-hook-bindings-second-file/expected/copilot/.github/plugin/kit/hooks/native.json` | none | none | rejects with `INVALID_SHAPE` |
| `ir-hook-bindings-second-file/expected/copilot/.github/plugin/kit/hooks.json` | 3 | 3 | none |
| `ir-hook-bindings-second-file/input/kit/hooks/native.json` | 1 | 1 | none |
| `ir-hook-bindings-stored-default/input/kit/hooks/hooks.json` | 1 | 1 | none |
| `ir-hook-bindings-stored-file/expected/claude/plugins/kit/hooks/turns.json` | 1 | 1 | none |
| `ir-hook-bindings-stored-file/expected/codex/kit/hooks/turns.json` | 1 | 1 | none |
| `ir-hook-bindings-stored-file/expected/copilot/.github/plugin/kit/hooks.json` | 1 | 1 | none |
| `ir-hook-bindings-stored-file/input/kit/hooks/turns.json` | 1 | 1 | none |
| `ir-hooks-kept-value-names-a-part/input/kit/hooks/a.json` | 1 | 1 | none |
| `ir-hooks-kept-value-names-a-part/input/kit/hooks/b.json` | 1 | 1 | none |
| `ir-hooks-kept-value-names-a-part/input/kit/hooks/hooks.json` | 1 | 1 | none |
| `ir-hooks-kept-value-names-another-file/input/kit/hooks/a.json` | 1 | 1 | none |
| `ir-hooks-kept-value-names-another-file/input/kit/hooks/x.json` | 1 | 1 | none |
| `ir-hooks-stored-default-file/input/kit/hooks/a.json` | 1 | 1 | none |
| `ir-hooks-stored-default-file/input/kit/hooks/hooks.json` | 1 | 1 | none |
| `ir-shared-hook-file/expected/claude/plugins/review-kit/kit.json` | 1 | 0 | `EXTRA_FIELD` 1 |
| `ir-shared-hook-file/input/.agents/plugins/review-kit/kit.json` | 2 | 0 | `EXTRA_FIELD` 1, `REFUSED_EVENT` 1 |
| `ir-shared-hook-file-bare-path/expected/claude/plugins/review-kit/kit.json` | 0 | 0 | none |
| `ir-shared-hook-file-bare-path/input/.agents/plugins/review-kit/kit.json` | 1 | 0 | `UNKNOWN_EVENT` 1 |
| `ir-shared-hook-file-collision/input/.agents/plugins/review-kit/kit.json` | 3 | 0 | `EXTRA_FIELD` 2, `REFUSED_EVENT` 1 |
| `ir-shared-hook-file-directory/expected/codex/.agents/plugins/review-kit/style/kit.json` | 0 | 0 | none |
| `ir-shared-hook-file-directory/input/plugins/review-kit/style/kit.json` | 1 | 0 | `UNKNOWN_EVENT` 1 |
| `ir-stored-claude-manifest/input/source/stored.json` | 1 | 1 | none |
| `pi-basic/expected/claude/plugins/craft/hooks/scope.hooks.json` | 1 | 1 | none |
| `pi-basic/expected/codex/.agents/plugins/craft/hooks/scope.hooks.json` | 1 | 1 | none |
| `pi-basic/expected/copilot/.github/plugin/craft/hooks/scope.hooks.json` | none | none | rejects with `INVALID_SHAPE` |
| `pi-basic/expected/copilot/.github/plugin/craft/hooks.json` | 1 | 1 | none |
| `pi-extension-basic/expected/claude/plugins/guard-kit/hooks/hooks.json` | 5 | 5 | none |
| `pi-extension-basic/expected/codex/.agents/plugins/guard-kit/hooks/context.json` | 4 | 4 | none |
| `pi-extension-basic/expected/codex/.agents/plugins/guard-kit/hooks/guard.json` | 2 | 2 | none |
| `pi-extension-basic/expected/copilot/.github/plugin/guard-kit/hooks.json` | 5 | 5 | none |
| `pi-hooks-beside-a-stored-skill/expected/claude/plugins/kit/hooks/skill-2.json` | 1 | 1 | none |
| `pi-hooks-beside-a-stored-skill/expected/codex/.agents/plugins/kit/hooks/skill-2.json` | 1 | 1 | none |
| `pi-hooks-beside-a-stored-skill/expected/copilot/.github/plugin/kit/hooks.json` | 1 | 1 | none |

### Parts that a translation can leave out

When the target has no row for one part of a hook, `translate` keeps the hook without that part and
names the difference, if that part is on a closed list. The list has two parts: named session
sources and a status message. A hook is kept when every row that it lacks is for a part on the list.
Any other missing row drops the hook. An entry that `parse` could not model and an entry that would
split an event are dropped too, and so is a second equal command that would start once more than on the source. `optional_part` in `src/xchg/hooktranslate.py` decides for every
kind of row whether its part is on the list:

| Missing row | The hook | Difference |
| --- | --- | --- |
| named session sources | is written for every source | `SourcesWidened` |
| a status message | is written without the message | `StatusNotWritten` |
| a payload | is dropped, because the command reads the fields of that payload | none |
| a tool for a payload | is dropped, because it would run for other tools | none |

A tool matcher is not on the list. A hook that blocks one tool would run for every tool without its
matcher, and could block all of them. A hook that runs on more session sources runs the same command
more often. A command that must run only on `startup` needs a review on the target.

A part with a row on the target is always written. So a translation to the same host leaves nothing
out. Claude and Codex have a matcher for every set of named sources, so a hook that goes from one to
the other keeps its sources. Copilot has none, so there Claude `startup|resume` runs on every
source. When a needed part has no row either, the hook is dropped and the reason names
every missing part. No file leads to that today: only Copilot has a payload that another host never
sends, and its files hold no session source and no status message.

`render` and `Writer` leave nothing out. They refuse a binding with a part that has no row, and
`translate` gives `Writer` the binding without it.

## MCP servers

`src/xchg/hostservers.py` reads the servers of an MCP file as one host starts them, and writes them in
the form of another host. Claude, Codex, and Copilot all load the file that a manifest names in
`mcpServers`. They differ in what a server gets. Scratch cases measured this on 2027-01-02 with Claude
Code 2.1.358, Codex 0.180.0, and Copilot 1.0.129 through `bin/live`. Each server logged its directory and its
environment, and a local HTTP server logged the headers.

| Question | Claude | Codex | Copilot |
| --- | --- | --- | --- |
| Where does a server start? | in the directory of the session; `cwd` has no effect | without `cwd` in the directory of the session; else in `cwd`, which is relative to the plugin | without `cwd` in the plugin; with `"."` in the directory of the session; with `${PLUGIN_ROOT}/sub` there |
| What does it replace in `command`, `args`, `env`, `url`, and a header? | `${NAME}` and `${NAME:-default}` | nothing | `${NAME}`, `${NAME:-default}`, and `$NAME` |
| How does a server find its plugin? | `${CLAUDE_PLUGIN_ROOT}`, also in its environment | only through a relative path and `cwd` | `${PLUGIN_ROOT}`, `${COPILOT_PLUGIN_ROOT}`, and `${CLAUDE_PLUGIN_ROOT}`, also in its environment |
| What is an unset variable? | the text stays | not passed | the text stays |
| Which environment does it get? | the whole one | `HOME`, `PATH`, and a few more; `env_vars` names others | the whole one |
| What turns a server off? | nothing; `disabled` and `enabled` have no effect | `"enabled": false` | `"disabled": true` |
| What opens a URL? | `type` `http`, `streamable-http`, or `sse`; not a URL without a `type` | a `url`, as streamable HTTP, whatever the `type` is | a `url` without a `type`, or one of the three types |
| What does an entry with a command and a URL, and no `type`, do? | starts the command | nothing | starts the command |
| Which names start? | each that was tried | ASCII letters, digits, and `_`, `.`, `/`, `:`, `@`, `-`; not one with a space or an `é` | each that was tried |
| What does a switch do that is the text `"true"` or `"false"`? | nothing | the server does not start | no server of the file starts |
| Which fields hold headers? | `headers` | `http_headers`, `env_http_headers`, and `bearer_token_env_var`; `headers` has no effect | `headers` |
| What does one wrong server do? | the others start | the others start | no server of the file starts |

Each host also reads a file that has the servers without the field `mcpServers`. None reads a file with a
comment or a comma after the last item. Copilot starts no server of a file that also has an entry without a
command and a URL. A manifest of Copilot in the form of Agent Plugins starts no file that it names in `mcpServers`, so
there xchg neither reads nor writes the field.

Before this rule, xchg changed only the name of the root variable, and said that the expansion is unverified. The
three live cases ran on that version too, and each conversion had a server that did not start, or that started
in another directory.

**The rule.** The reader gives each server a command or a URL, the directory where it starts, and each
text in parts: plain text, the root of the plugin, and variables. The writer states the same parts:

- **The directory of the plugin, for Claude.** Claude has no field for it, so the command becomes
  `sh -c 'cd "$CLAUDE_PLUGIN_ROOT" && exec "$0" "$@"'` with the old command as its arguments. The reader knows
  this form, so the way back gives the old command.
- **A file of the plugin, for Codex.** The root becomes a relative path, and the server starts in the
  plugin. That is another directory than on Claude, and a finding says so. A text where no relative path fits, such
  as `file://${CLAUDE_PLUGIN_ROOT}/a`, leaves the server out. A path in an argument or in `env` has its own finding, because a
  server that changes its directory cannot use it.
- **A variable, for Codex.** `"env": {"T": "${T}"}` becomes `"env_vars": ["T"]`. So does a `$T` in the command or an argument that
  no host replaces, because a shell of the server can read it there. The server `shell` of the live case `claude-mcp-servers`
  has one, and on Codex it did not work without the name (2027-01-02). `HOME`, `PATH`, `PWD`, and `TMPDIR` need none. xchg reads no shell: it takes each `$NAME`
  and `${NAME`, also in single quotes or for a variable of the text itself, and not `printenv NAME`. It adds no name that starts with `CODEX_`, because
  the value of Codex can be another one.
  A header that is one variable, or
  `Bearer ${T}` in `Authorization`, goes to the field of Codex for it. Any other variable is lost in `env` and in a header.
  In the command, an argument, or the URL it leaves the server out.
- **A variable that only the origin sets**, such as `CLAUDE_PROJECT_DIR`, leaves the server out, also when a
  shell would read it from the command or an argument. In `env` and in a header only that part is lost.
- **A variable without braces, for Claude.** Copilot replaces `$NAME`, and Claude only `${NAME}`. The text gets the braces,
  and a finding says that an unset variable leaves another text.
- **A header from a variable, from Codex.** When the variable is not set, Codex leaves a header of `env_http_headers` out, and
  does not open a server with `bearer_token_env_var`. Claude and Copilot send the text `${NAME}`, and a finding says so.
  The finding about the file says it for a conversion to Codex, and also that Codex does not pass an unset name of `env_vars` that `env` stated.
- **Plain text that only the target replaces**, such as `$HOME` in a command of Claude for Copilot, stays, and a
  finding names it.
- **A server that the origin does not start** stays out, because the target must not start it either. So
  does one that is off, for Claude, and one whose name or whose two equal headers no run covers.
- **Any other field** is lost, and a finding names it. Among these are the timeouts and the lists of tools, for which
  no run shows a form on another host.

| Code | Subject | When |
| --- | --- | --- |
| `REWRITTEN` | the file | a server changed its form; for Codex the detail says which variables it passes, also when the file stays as it is |
| `REWRITTEN` | `file:server` | something does not do the same on the target |
| `DROPPED` | `file:server` | the server, or a part of it, is not in the output |
| `DROPPED` | the file | no host reads the file |

The projection to the origin itself copies the file, byte for byte.

These limits apply:

- A server that reads a variable without naming it in the file gets none on Codex. xchg cannot see that, so
  the finding about the file states it for each conversion to Codex.
- The same is true for a variable that only the origin sets, such as `PLUGIN_ROOT` of Copilot on Claude, and for this
  one no finding says it. A name in `env_vars` of Codex is not in the file of another host, because those pass every variable. On
  the way back to Codex it is gone.
- A file with a number that is not finite, half of a surrogate pair, or more than 100 levels rejects. No run shows
  what a host does with it.
- The cases show that a server starts, and where. They do not show that the host uses its tools.
- A server that writes to a relative path writes into the installed plugin when it starts there.
- [Default places of MCP files](#default-places-of-mcp-files) says which files each host reads.
- Servers inside a manifest go into `.mcp.json`, as "Inline servers" in the same section says.
- Amp reads no MCP file, and gets it with its name of the root variable. For Pi, see
  [MCP servers in a Pi package](#mcp-servers-in-a-pi-package).

## Data file of the Pi extension

xchg serves the hooks, the instructions, and the MCP servers of a plugin on Pi with an extension that it owns. The extension is one JavaScript file with the same bytes in every package, and a data file,
`xchg/plugin.json`, that says what one plugin gives to it. This section is the contract of the data
file. The JavaScript file is `src/xchg/piruntime/extension.mjs`. It reads and checks the data file,
[adds its instructions to the system prompt](#what-the-pi-extension-does-with-an-instruction), and
[runs its hooks](#what-the-pi-extension-does-with-a-hook), and
[registers its MCP servers](#what-the-pi-extension-does-with-an-mcp-server).
[Hooks and instructions in a Pi package](#hooks-and-instructions-in-a-pi-package) says which package has the
files.

`schema/PiExtension.pkl` is the contract, schema version 1, and `src/xchg/piextension.py` has the
types and the only Python codec. `read` in the JavaScript file is the third reader. All three give
the same answer for each document in `conformance/pi-extension`. An `expected.json` names the reason
and the place of each refusal. `test_pi_extension_contract.py` holds the error of Pkl to the same
place and cause. `test_pi_runtime.py` holds JavaScript to the same reason and path, and to the
answer of Python for each change of one value or field in the documents that it varies. The factory
of the extension throws for a data file that `read` refuses.

```json
{
  "type": "PI_EXTENSION",
  "schemaVersion": 1,
  "runtime": 1,
  "plugin": "craft",
  "instructions": [{"name": "style", "path": "instructions/style.md"}],
  "hooks": [
    {
      "name": "scope",
      "bindings": {"type": "HOOK_BINDINGS", "schemaVersion": 3, "bindings": []}
    }
  ],
  "mcp": [
    {
      "name": "craft",
      "source": ".mcp.json",
      "servers": [
        {
          "type": "STDIO",
          "name": "review-index",
          "command": "${XCHG_PLUGIN_ROOT}/bin/index-server",
          "args": ["--stdio"],
          "env": {}
        }
      ]
    }
  ]
}
```

- `runtime` is the version of the contract with the JavaScript file, which states the same number.
  Only 1 exists.
- Every field is required except the `cwd` of a server and the `timeout` and `status` of a binding.
  Null is not legal. An unknown field refuses at every level. So a document states an empty list, as
  [hook bindings](#hook-bindings) do.
- A number is an integer without a fraction and an exponent, so `1.0` and `1e0` are not 1.
- An integer with more than 4300 digits refuses with `INVALID_JSON` at `$`. The number is the default
  of the Python interpreter, and the JavaScript reader states the same one. No field admits such an
  integer in any case. The codec does not fix the number, so with another `PYTHONINTMAXSTRDIGITS`
  Python can give another reason and place, and it never accepts such a document. Pkl has no such
  limit and refuses the integer at its field.
- `instructions`, `hooks`, and `mcp` have one entry for each component. A name occurs once in a
  list. The IR does not demand that: two MCP files of a Claude plugin both have the name `mcp`. A
  projection must give them different names. A name of a server occurs once in the whole document, and
  `-` and `_` are one character there, because Pi names a tool `mcp__<server>__<tool>` with `_` for both.
- `bindings` is a whole document of `schema/Hooks.pkl`, schema version 3, which is its only author.
  This contract refuses three things that it admits: a NUL in a command (`INVALID_TEXT`), a text or a
  list past its bound, and the payload `CAMEL_CASE` (`UNSERVED_PAYLOAD`), because the runtime sends
  only `SNAKE_CASE`. A projection leaves such a hook out and reports it.
- A document needs at least one instruction, binding, or MCP server. An entry without a binding or
  a server is legal next to one of these, because its component can be empty too.

An MCP server has one of two forms, and only these fields:

| `type` | Fields | Optional |
| --- | --- | --- |
| `STDIO` | `name`, `command`, `args`, `env` | `cwd` |
| `HTTP` | `name`, `url`, `headers` | none |

Pi runs the command and opens the URL of a server, and the JavaScript file checks nothing again after
`read`. So each text has a closed set of legal values, a type in `piextension.py`, and the same
pattern in all three readers:

| Text | Type | Legal | Longest | Refused with | Expanded by the runtime |
| --- | --- | --- | --- | --- | --- |
| `name` of an entry | `EntryName` | one line: at least one character, no control character, no U+2028 or U+2029 | 128 | `INVALID_NAME` | no |
| `name` of a server | `ServerName` | ASCII letters, digits, `_`, and `-`, the only ones that Pi takes | 128 | `INVALID_NAME` | no |
| `plugin` | `PluginName` | an identity of the IR: ASCII letters, digits, `.`, `_`, `-`, the first a letter or a digit | 128 | `INVALID_NAME` | no |
| `path`, `source`, and the `path` in a `cwd` | `PluginPath` | a normalized path below the directory of the plugin: no `/` at the start or the end, no empty, `.`, or `..` segment, no backslash, `%`, `?`, `#`, or control character, no space at an end of the path, no `:` or `\|` in the first segment, no `XCHG_PLUGIN_ROOT` | 1024 | `UNSAFE_PATH` | no |
| `command` | `Program` | no NUL, and not only spaces, tabs, and line breaks; no `~` alone or `~/` at the start | 4096 | `INVALID_TEXT` | yes |
| an item of `args` | `Argument` | no NUL; no `~` alone or `~/` at the start; an empty text is a legal argument | 32768 | `INVALID_TEXT` | yes |
| a name in `env` | `EnvName` | `[A-Za-z_][A-Za-z0-9_]*`, except the reserved names below | 256 | `INVALID_ENV` | no |
| a value in `env` | `EnvValue` | no NUL | 32768 | `INVALID_ENV` | yes |
| `url` | `Url` | see below | 8000 | `INVALID_URL` | no |
| a name in `headers` | `HeaderName` | a token of RFC 9110, except the reserved names below; `A` and `a` are one name, and it occurs once | 256 | `INVALID_HEADER`, `DUPLICATE_NAME` | no |
| a value in `headers` | `HeaderValue` | tab, U+0020 to U+007E, and U+0080 to U+00FF, each as one byte; so no CR, LF, or NUL | 8192 | `INVALID_HEADER` | no |

A longer text refuses with `TOO_LONG`, and a list or an object with more than 256 entries with
`TOO_MANY`. The bound comes before the pattern, except that Pkl reads `plugin` with the pattern of
the IR first, which repeats no group. The document as a whole has no bound in bytes: xchg writes it,
and a reader holds all of it in memory. The unit is a Unicode code point, so JavaScript counts
`[...text].length`. The command of a hook has at most 8192 characters, and its status 1024. The
bounds are larger than the known files need, and small enough that Java's engine, which recurses for
each repeat of a group, never fails on one. Three follow a standard or a limit: a path to a program
has at most 4096 bytes on Linux, a command line 32767 characters on Windows, and RFC 9110 asks each
reader to take a URL of 8000 octets. `conformance/pi-extension/bounds.json` lists each bound, and
the tests of the three readers make the documents at the bound and one past it.

The runtime resolves each path against the root directory of the plugin, which is the parent of the
directory `xchg` that holds the data file and the JavaScript file. As a URL, the base is that of the
root directory with its final slash: in the JavaScript file, `new URL("../", import.meta.url)` and
not `import.meta.url`, which would look for `instructions/style.md` in `xchg`. A path is a file
name, and `new URL(path, base)` names the same file, because every character that a URL gives
another meaning refuses: `%2e%2e/x` leaves the directory in that reading, and `a#b` names `a`. So a
file with one of these characters in its name is a loss of the projection.

The reserved names refuse with `RESERVED_NAME`, in upper and lower case: HTTP has one header for
all spellings of a name, and `env` has the same rule, so no name that differs only in case can be
taken for a reserved one. In `env` they are `XCHG_PLUGIN_ROOT`,
`PLUGIN_ROOT`, `CLAUDE_PLUGIN_ROOT`, and `CLAUDE_PROJECT_DIR`. A server gets the
values that [a hook gets](#what-the-pi-extension-does-with-a-hook). In `headers` they are `Host`, `Content-Length`, `Transfer-Encoding`,
and `Connection`, which the HTTP client sets. `__proto__` is a legal name in both. So the JavaScript
reader copies these objects into a `Map` or an object without a prototype, because a plain object
loses that name.

A URL starts with `http://` or `https://` in lower case. Its host has at most 253 characters, as a
name in DNS has. It is an IPv4 address of four decimal numbers, or a name of ASCII letters, digits,
`_`, and `-` whose last label is no number. A port is from 1 to 65535. The path and the query have
the characters of RFC 3986, with `%` only before two hexadecimal digits. A user or a password
refuses, because a secret does not belong in a generated file, and so does a fragment, which no
server gets. An IPv6 address, a dot at the end of a name, and a name outside ASCII are outside the
contract.

In a text that the last column marks with "yes", the runtime puts the absolute path of the plugin's
directory in place of each `${XCHG_PLUGIN_ROOT}`, and changes nothing else. These are `command`,
each item of `args`, and each value in `env`. The design did not name the texts, so the contract has
the smallest set: what a process gets. The runtime expands no other spelling and no other variable:
`$XCHG_PLUGIN_ROOT`, `${CLAUDE_PLUGIN_ROOT}`, and `${TOKEN}` stay as they are. So a projection must
write the neutral variable in place of the root variable of a host. Two rules follow for a
projection:

- A `${VAR}` in a `url` refuses, because a brace is not legal there.
- A `${VAR}` in the value of a header is legal and stays literal text, so the server gets it as it is.

The `cwd` of a server has three states:

| `cwd` | Meaning |
| --- | --- |
| absent | The document says nothing about the directory. The runtime passes no `cwd`, and the host's default applies. |
| `{"type": "PLUGIN_ROOT"}` | The directory of the plugin itself, as `"${CLAUDE_PLUGIN_ROOT}"` states in a file of Claude. |
| `{"type": "INSIDE", "path": "servers/index"}` | A directory below the directory of the plugin. |

A bare string refuses with `WRONG_TYPE`, and another `type` with `UNKNOWN_DIRECTORY`. A projection
reports a directory outside the plugin as a loss, and so each other field or transport of a host's
`.mcp.json`.

`encode` gives one form: fields in the order of the example, `env` and `headers` in the order of their
names, an indent of two spaces, and a line break at the end. `decode` also takes another form of the
same document: another order of fields, other whitespace, and escapes such as `"\u0063raft"`. It
gives the value or a `Refusal` with a `Reason`, a path such as `$.mcp[0].servers[1].name`, and a
detail, and raises nothing. A refused binding gives a `BindingsRefusal`: its reason is
`INVALID_BINDINGS`, its `code` is the one of `hookbinding`, and its path leads to the value inside the
bindings. For an unknown field that path ends at the object that holds it.

### Files that a parser repairs

A JSON parser can turn an illegal file into a legal value. `conformance/pi-extension/invalid-bytes`
holds such files, with their own `expected.json`, and the JavaScript reader refuses them too. It
takes the grammar from `JSON.parse` and then walks the same text for what that hides:

| In the file | What `JSON.parse` or a text read does |
| --- | --- |
| one field twice in an object, in any spelling | keeps the last one |
| half of a surrogate pair, as in `\ud800` | gives a string that UTF-8 cannot hold |
| bytes that are not UTF-8 | replaces them with U+FFFD |
| a byte order mark | can remove it |
| `1.0` or `1e0` for an integer | gives 1 |

Python and Pkl refuse each of these files. U+FFFD itself is legal.

## What the Pi extension does with an instruction

The extension puts the texts of the instructions into the system prompt of each run, as one section
of their plugin. `conformance/pi-extension/instructions.json` is the contract: each case has the
files of the instructions and what Pi then has.

- The section is named `xchg-` and the plugin. Pi takes only lower-case letters, digits, `_`, and `-`
  there, so each other character and `_` become their code in hexadecimal between two `_`. `My.Craft`
  has the section `xchg-_4d_y_2e__43_raft`, and no other name of a plugin has it.
- The texts come in the order of the data file, with an empty line between two. A byte order mark
  goes, and so do spaces, tabs, carriage returns and line feeds around a text. Other white space
  stays. A file without text adds nothing.
- Two packages can have a plugin with the same name, as those of two marketplaces. The section then
  holds the texts of both, in the order in which Pi loads them. A
  text that the section already has as whole paragraphs does not come again.
- Pi records the section once in a session, and again when it changes. An extension that
  puts a whole prompt in place of that of Pi makes Pi ignore every section. After such an extension
  the texts follow its prompt, unless it already holds them. Before it, that extension decides what it keeps.
- A [child session](#events-of-pi) gets no instruction. Its agent has its own.
- The extension reads the files when Pi loads it, so a change of a file counts from the next load,
  such as a `/reload`. When a file is absent or is no UTF-8, the extension throws. Pi then does not
  start. A `/reload` goes on without the extension: Pi names the error, and the session has neither
  the instructions nor **the hooks** of that plugin. The same holds for a data file that the
  extension refuses.

**A hook can deliver the texts.** A producer that wants one delivery on each host can load its
instructions with a session start hook. The extension would then add each text a second time. With
`extensions.pi.entrypoint.instructions` as `FROM_HOOKS`, it adds none of the plugin, and each text has a
`REFERENCE_ONLY` finding. An IR document for several hosts needs this, because Amp runs no hook and gets
the same `INSTRUCTION` components. xchg does not read what the command prints, so it takes the word of the
producer for that. It checks that Pi runs a `SESSION_START` hook of the plugin for each of the five
sources. Without one, with another value, or beside `runtime`, the projection rejects with
`INVALID_EXTENSION`. An ingest never gives this value. The cases are `ir-instructions-from-*`.

What the model gets then differs from the section above:

- The text is a message of the session, at the place where the session started. It is not in the system prompt.
- The hook runs again when a session resumes, forks, clears or compacts. The extension adds the joined text
  of the plugin's hooks only when it differs from the latest one that the model still gets, so an equal text
  comes once for a plugin name. If one of the hooks prints another text each time, such as the time, the joined
  text comes again at each start. Two packages that have a plugin of one name each add their text once.
- A start whose hooks print nothing, or fail, leaves the earlier text in the session.
- During a compaction in the middle of a run, Pi holds a message back until the turn ends. Two packages with
  the same plugin then do not see the text of each other, and the session holds it two times. A text that Pi
  holds back can also come after a newer one.
- A hook for `STARTUP` and `RESUME` without `COMPACT` can leave the session without its text after a compaction,
  until the next resume. `FROM_HOOKS` requires all five sources, so this is only for other plugins.
- The hook does not run at a `/reload`, so a change of a file counts from the next start.
- A hook that fails adds no text, and Pi continues. The user reads the cause.

`xchg/plugin.json` of such a package names no instruction. An ingest of it reads the files as plain files
of the plugin, and a projection of that result to Amp has no instruction.

The case of a start was run by hand on 2027-01-02 with the real Pi 1.12.0 in print mode: the first request
had each text one time, and with a hook that could not start it had none. After each of two resumes, the
session still had each text one time. Before the extension asked for the held text, it had three copies.
No run with Pi covers a fork, a compaction or a `/reload`: what this list says about them is from the source
of Pi 1.12.0 and of the extension.

Runs by hand with the real Pi 1.12.0 in print mode, on 2027-01-01, had the section in both requests of
one prompt, with the texts of two packages that have one name of a plugin, and with equal texts
once. With an absent file, Pi ended with 1 before a request. No run covers a replaced prompt, a
child, a reload, or a second prompt in a session. What this section says about them is from the
source of that version: `core/system-prompt.js`, `core/extensions/runner.js`, `core/agent-session.js` and
`main.js`.

## What the Pi extension does with an MCP server

The extension registers each server of the data file when a session starts, and Pi 1.12.0 starts it, lists its tools, and
ends it with the session. Without a stated `cwd`, the server runs in the directory of the session. Pi treats a value
of `env` and `headers` as a template: it expands `$NAME` and `${NAME}`, and it runs a value that starts with `!` as a shell
command. So the extension writes `$$` for each `$` and `$!` for a leading `!`, and the server gets the text of the data file.
A `STDIO` server also gets the four reserved variables of `env`.

When Pi refuses a server, for example because another package has its name, the user gets the message `MCP server "index" of
plugin "craft" does not start:` with the reason, and the other servers start. A server with the same name in the `mcp.json` of
the user takes precedence.

Runs on 2027-01-02 used Pi 1.12.0, `pi-subagents` 0.91.0, a fake model, and a package that xchg converted from a Claude
plugin with one stdio server and one HTTP server:

| Run | Result |
| --- | --- |
| A session starts | each server started once, in the directory of the session |
| `args` with the plugin root, `$HOME`, `$$`, and `!x` | the root was expanded, and the others were literal |
| `env` with `!echo ran` and `$HOME and $$5` | literal, and no command ran |
| The header `X-Team: !echo $HOME` | literal in each request |
| The model calls `tools.mcp__review_index__look` in `codemode` | the server `review-index` answered |
| The built-in agent `worker` as a child, in the process of the session and in the background | it had no MCP tool, and no second server started |
| An agent of the plugin whose profile loads the extension for a hook, both ways | the same, and the hook blocked its call |
| An agent of the user that selects `mcp:review-index`, called by the first answer of the model | `pi-subagents` refused the call, because the server was still connecting or is not offered. Which one is not known |

These things have no run: a session in interactive mode, a server that ends early, and an agent without a list of tools.

## What the Pi extension does with a hook

The extension runs the command of a hook as Claude Code runs it, and turns the answer into what Pi
can do. Its tests replay events to it, and run real shell scripts.

Three runs by hand with the real Pi 1.12.0 in print mode, a fake provider, and one package cover this
much, on 2027-01-01. A package with one hook for each event got `SessionStart`, `UserPromptSubmit`,
`PreToolUse`, and `Stop`, in this order. A guard of `write` that ends with 2 kept the file from the
disk, and the next request to the model held its stderr. `SIGTERM` during a guard that sleeps for 60
seconds ended Pi within a second, with the exit code 143, and no process of the guard stayed. A
process that a guard left in its group ended with Pi. No test repeats these runs yet.

`conformance/pi-extension/hooks` is the contract of this section, for each reader that is to do the
same. `payloads.json` states what a command gets for an event of Pi, and `decisions` what Pi gets
for a result of the command, with one file for each event. `recorded.json` holds the events that Pi
1.12.0 gave in lab runs on 2027-01-01. `from-source.json` holds those that no run recorded, with
shapes from the type declarations of that version. `test_pi_hook_contract.py` checks the form of the
cases, and the tests of the extension run each of them. The rules for processes and for files on
disk are behavior of the shipped JavaScript file, and `tests/piruntime/hooks.test.mjs` tests them
there.

In a case, a text is one string or a list of its parts. `FILL` is a part that repeats, and
`SYSTEM_TEXT` a message of the system or of its JSON parser, which can be any. `{cwd}`, `{parent}`,
and `{home}` at the start of a text are the directory of the session, the one above it, and that of
the user. Each whole text is part of the contract, so another reader gives the same words. The hooks
of a case are `hook-0`, `hook-1`, and so on, of a plugin `craft`, and the texts hold these names. A
case without `user` has one that agrees to a question, and a case without `history` has a session
without entries. `abandoned` holds the entries of a branch that the user left: it starts after the
first entry of `active`, and Pi wrote it before the rest of `active`. Several `results` are those of
hooks in the order of the data file, and the first hook ends last. `row` is the row of a table
below.

The rules for the answer are those of the page `https://code.claude.com/docs/en/hooks.md`, read on
2027-01-01. Each case in `decisions` names the lines of that page, and says in `ownRule` where the
page states no rule or xchg differs from it. They are what the vendor documents, and no run of
Claude here confirms them.

### Events of Pi

| Event | Pi event | Fields of the payload |
| --- | --- | --- |
| `SESSION_START` | `session_start`, and `session_compact` for `COMPACT` | `source` |
| `PROMPT_SUBMIT` | `input`; `before_agent_start` adds the context | `prompt` |
| `PRE_TOOL` | `tool_call`; `tool_result` adds the context | `tool_name`, `tool_input`, `tool_use_id` |
| `STOP` | `agent_before_settle` with the outcome `completed` | `stop_hook_active`, `last_assistant_message` |

Each payload also has `session_id`, `transcript_path`, `cwd`, and `hook_event_name` with the name of
Claude Code, such as `PreToolUse`. The transcript is the session file of Pi, in the form of Pi. The
path is empty for a session that Pi does not save. The factory registers handlers only for the
events that the hooks and the instructions of the data file need.

- Sources: `startup` is `STARTUP`, `resume` is `RESUME`, `new` is `CLEAR`, and `fork` is `FORK`. A
  `startup` whose session already holds a message is `RESUME`, because Pi reports that for a session
  that its command line resumes. That counts a message on an abandoned branch too, because the
  session is the same one. A `reload` runs no hook.
- An input that an extension sends runs no hook.
- `write` is `Write`, and `bash` is `Bash` with its timeout in milliseconds. `edit` is one `Edit`
  for each item of `edits`. Another tool runs no hook. `file_path` is the file that Pi changes, see
  [below](#the-file-of-a-call).
- `stop_hook_active` is true when a stop hook of any xchg extension made the model continue since
  the last prompt. This field, `last_assistant_message`, and the limit of continuations come from
  the active branch of the session alone.
- In a child session only `PRE_TOOL` hooks run. A child is a process with `PI_SUBAGENT_CHILD=1`, or
  a session whose file is in the directory that has the name of its parent's file. The second is how
  `pi-subagents` 0.91.0 stores its sessions, which it does not document.

The hooks of one call run at the same time, as on Claude Code. The items of an `edit` come one after
the other, up to the first that a hook blocks. The outcome follows from all results in the order of
the data file, so it does not depend on which hook ends first.

### The file of a call

The extension finds the file by the rule of Pi 1.12.0, read from its `paths.js`, `path-utils.js`,
`write.js`, and `edit.js`. No run compares the two, and another version of Pi can have another rule.

- For both tools, `~` and a path that starts with `~/` are in the home directory, a path that starts
  with `file://` is the path of that URL, and each other path starts at the directory of the
  session. `write` takes this place and no other spelling.
- `edit` takes the first spelling that names an entry, also a link without a target. It tries the
  path as written; with U+202F before `AM.` or `PM.`; in the form NFD; with U+2019 for each `'`; and
  with both of the last two. Then it tries the same five with a plain space for each Unicode space.
  For a `file://` URL it changes the decoded segments. At an error other than `ENOENT` it stops.
- When `edit` finds another spelling than the written one, the extension puts the found path into
  the call. So an entry that appears after the hooks ran does not give the call another file.
- When there are other spellings and none names an entry, the call blocks with
  `FILE_PATH_UNCERTAIN`. A URL that names no local file blocks with `FILE_URL_UNREADABLE`.
- This also blocks an `edit` that could succeed. Pi asks about all parallel calls of one answer
  before it runs any. So with `write it's.txt` and `edit it's.txt` in one answer, the file does not
  exist yet when the hooks see the `edit`. The reason tells the model to create the file first, and
  to edit it in a later call.
- A hook gets the path of a symbolic link and not its target, and `edit` and `write` change the
  target. A guard that protects a file by its path has to resolve the links itself.
- A call without the input that its tool needs blocks with `TOOL_CALL_UNREADABLE`: an `edit` without
  a path, without an item, or with an item without both texts; a `write` without a path or content;
  a `bash` without a command or with a timeout that is no number. These three blocks need a hook for
  the tool.
- Two differences stay. When another process, or another call of the same answer, removes the found
  file before `edit` looks, `edit` can take a later spelling. And an extension that runs after this
  one can change the call.

### Results of a command

| Result | `PRE_TOOL` | `PROMPT_SUBMIT` | `SESSION_START` | `STOP` |
| --- | --- | --- | --- | --- |
| Exit 0 without output | runs | continues | continues | stops |
| Exit 0 with a text | runs, text not used | text is context | text is context | stops, text not used |
| Exit 0 with `{}` or only unknown fields | runs | continues | continues | stops |
| Exit 2 | blocks, the model reads stderr | refused, the user reads stderr | the user reads stderr | continues with stderr |
| `additionalContext` | follows the result of the tool | context | context | continues with it |
| `systemMessage` | the user reads it | the user reads it | the user reads it | the user reads it |
| `decision: "block"` | blocks with `reason` | refused, the user reads `reason` | not used | continues with `reason` |
| `continue: false` | runs, then the turn ends | refused | the user reads `stopReason` | stops |
| `permissionDecision: "deny"` | blocks with its reason | | | |
| `permissionDecision: "ask"` | asks the user, and blocks where no user can answer | | | |
| `permissionDecision: "defer"`, `updatedInput` | blocks with `HOOK_OUTPUT_UNSUPPORTED` | | | |
| `permissionDecision: "allow"`, `decision: "approve"` | runs | | | |
| Failure | blocks | the user reads the cause, continues | the user reads the cause, continues | the user reads the cause, stops |

- Output is JSON only when it is one object with nothing but whitespace around it. Its fields then
  decide with every exit code. With exit 2 the refusal also stays, except that `continue: false`
  lets the model stop. A reason in the JSON takes the place of stderr.
- Of several decisions, a refusal wins over `ask`, and `ask` over `allow`. The reason holds each
  refusal. Each `additionalContext` is delivered, and for a blocked call it follows the reason.
- A guard must print the JSON alone. After a line of text, `"deny"` is part of a plain text, and the
  call runs, as on Claude Code. Before one, it is a failure, and the call blocks.
- "The user reads" is a notification of Pi, or standard error in a session without a user interface.
- An unknown field is not used. A `hookSpecificOutput` must name its event in `hookEventName`.
- After 8 continuations in a row without a tool call, the model stops, and the user reads that. The
  continuations of all xchg extensions count together.
- A turn that ends at a blocked call gives the model the text of Pi in place of the reason, so the
  user reads the reason.

### Failures

| Failure | When |
| --- | --- |
| `SYSTEM_ERROR` | The command does not start |
| `SIGNALLED` | A signal ends it |
| `TIMED_OUT` | Its time is over |
| `SESSION_ENDED` | Its session ends first |
| `ABORTED` | The user interrupts the turn. Pi reports that at no `STOP` |
| `TOO_MUCH_OUTPUT` | It writes more than 1 MiB to both streams together |
| `FAILED_EXIT` | It ends with a code other than 0 and 2, and without one valid object |
| `NOT_ONE_OBJECT` | It ends with such a code or 0, and its JSON is not one object |
| `WRONG_FIELD` | It ends with such a code or 0, and a field of its JSON has no legal value |

**A hook that fails before a tool blocks the call on Pi.** The reason names the hook and the cause.
Claude Code lets the call run unless the hook sets `onFailure`. This is a decision of xchg: a guard
that did not decide allows nothing. Two texts also fail only before a tool, where Claude Code reads
them as plain text: one that starts with `{` and does not end with `}`, and lines of JSON objects
that set no field. An error in the extension itself blocks the call too. In each other event the
user reads the cause, and Pi continues.

An interpreter that does not find its script ends with 2. As on Claude Code, that is a failure and
no refusal for `PROMPT_SUBMIT` and `STOP`, when the command printed nothing and its stderr says
`No such file` or `can't open`.

### Process

- The command runs with `/bin/sh -c` in the directory of the session, and gets the payload on
  standard input. It inherits the whole environment of Pi, and that includes the provider keys that
  Pi holds. `XCHG_PLUGIN_ROOT`, `PLUGIN_ROOT`, and `CLAUDE_PLUGIN_ROOT` are the directory of the
  plugin, and `CLAUDE_PROJECT_DIR` is the directory of the session.
- The contract of the hook bindings states no default for an absent `timeout`. The extension takes
  those of Claude Code: 30 seconds for `PROMPT_SUBMIT`, and 600 for the other events. At the end of
  the time it kills the process group of the command.
- The extension also kills the groups of its commands when Pi reports `session_shutdown`, and when
  the process of Pi exits. That includes the group of a command that has ended and left a process in
  the background, such as a server that a `SESSION_START` hook starts. A command still survives when
  Pi ends without an exit of Node: by `SIGKILL`, by a crash of Node itself, or by a signal that Pi
  does not handle, such as `SIGINT` in print mode.
- An interrupt of the turn, as by Esc, kills the group too. Pi gives `ctx.signal` to a handler while
  the model or its tools work. That covers each `tool_call`, a `session_compact` between two
  requests of a turn, and an `input` that joins a running turn. The call then blocks. After the
  other two Pi continues. Esc while the hook of a prompt runs ends the hook, and Pi accepts the
  prompt; for a prompt after Esc the hook runs and decides, also while the old turn winds down.
- Pi 1.12.0 gives no signal to `agent_before_settle`, and none to a `session_compact` before the
  first request of a turn, after its last one, or by `/compact`. An interrupt does not stop those
  hooks. To quit or to change the session, Pi first waits for such a handler, and only then reports
  `session_shutdown`. So it stalls until the hooks end: for each plugin at most the longest timeout
  of its hooks for the event, which is 600 seconds without a stated one, and the plugins come one
  after the other. A second `SIGTERM` ends the print mode at once.
- Pi waits for no hook of `session_start`, or of an `input` outside a turn. `session_shutdown` ends
  them.
- A process that leaves the group with `setsid` survives the timeout, an interrupt, and the end of
  Pi.
- When the shell of a command has ended and its group is empty, the extension sends that group no
  signal again, because the system can give its ID to another program. It looks at the end of the
  shell, and then each half second until the group is empty. One case remains: a group becomes empty
  and the system gives out its ID again between two looks. The extension then takes the new group for
  the old one, and a later kill reaches it. While Pi is suspended, as by Ctrl+Z, that time is longer.
- A reload of Pi ends the commands that run. What an ended command left in its group stays, because
  the session goes on and no hook of its start runs again. It then ends when the process of Pi exits,
  and not with the session.
- A text of a hook has at most 10,000 characters. Claude Code saves a longer one to a file and gives
  the model the path. The extension saves nothing: it keeps the first 10,000 characters and adds a
  line with the whole number and the limit. The page states the limit for context, `systemMessage`,
  and plain output. The extension applies it to reasons and causes too.

### Not served

- `updatedInput` and `defer`.
- Events that the hook bindings do not model, such as `PostToolUse`.
- `CLAUDE_ENV_FILE` and `CLAUDE_PLUGIN_DATA`, which the extension does not set. A value that Pi
  itself has stays.
- The transcript in the form of Claude Code, and fields that Pi cannot give, such as
  `permission_mode`, `prompt_id`, and `agent_id`.
- `suppressOriginalPrompt`, `terminalSequence`, `initialUserMessage`, `sessionTitle`, `watchPaths`,
  and `reloadSkills`.
- A hook that leaves a process in the background with its output open. Claude Code waits for at most
  10 seconds after the command ends. The extension waits until the time of the hook is over, and the
  hook then fails.
- Windows, and the PowerShell tool of Pi.

## Live runs

`bin/live` runs the real binaries of Claude, Codex, Copilot, and Pi on the cases in `conformance/live`.
It is apart from `bin/check`, because the binaries take about 1 GB. `bin/check` runs the unit tests
of its pure parts, and holds the differences that each case names to the findings of xchg.

For each case, the origin host installs the input tree and each target host installs the tree that
xchg wrote. Every host then runs the same scripted session. Each hook command appends one line to
a log: a marker that the hook file passes, and the JSON that the host sent to the command. The event
comes from that JSON, so a hook that moved to another event is visible. Two comparisons follow:

1. **Expected against observed.** The hooks that ran are the ones that `case.json` lists for the
   host. A hook that runs twice counts twice.
2. **Peer against peer.** The target ran the same hooks as the origin. The case can name a
   difference, together with the finding that announces it, as plugin, code, and subject. A
   difference without a name fails. So do a name that the hosts do not show, and a finding that xchg
   does not report.

| Case | Origin | Targets | What it proves |
| --- | --- | --- | --- |
| `claude-default-file` | Claude | Codex, Copilot, Pi | `hooks/hooks.json` beside a `plugin.json` runs on all four |
| `claude-file-edit` | Claude | Codex, Copilot, Pi | a hook before `Edit\|Write` runs when the model makes a file, and one before `Bash` does not |
| `codex-default-file` | Codex | Claude, Copilot, Pi | `hooks/hooks.json` runs on Codex when the manifest names no hook file, and on each target |
| `codex-file-edit` | Codex | Claude, Copilot, Pi | the hooks before `^apply_patch$` and before `Edit\|Write` both run when the model makes a file, and one before `Bash` does not |
| `claude-mcp-servers` | Claude | Codex, Copilot, Pi | a server that is a file of the plugin and one that is not both start, the first on Codex in the plugin and not in the session. A third one starts whose shell reads a variable of the session |
| `codex-mcp-servers` | Codex | Claude, Copilot, Pi | servers in the plugin, in a directory of it, and in the session start in the same place on each host |
| `copilot-mcp-servers` | Copilot | Claude, Codex, Pi | the same for the forms of Copilot |
| `claude-two-mcp-files` | Claude | Codex, Copilot | the servers of `.mcp.json` and of the file that the manifest names all start |
| `codex-default-mcp-file` | Codex | Claude, Copilot | the servers of `.mcp.json` start when the manifest names no file |
| `copilot-two-mcp-files` | Copilot | Claude, Codex | the server of `.mcp.json` starts when the manifest names another file, and the one of that file starts neither on Claude nor on Copilot |
| `copilot-github-mcp-file` | Copilot | Claude, Codex, Pi | the same for the server of `.github/mcp.json` |
| `codex-own-file` | Codex | Claude, Copilot, Pi | the one file that the manifest names runs, and another stored file does not |
| `codex-own-file-beside-default` | Codex | none, so no peer comparison | a file that the manifest names replaces `hooks/hooks.json` on Codex |
| `codex-two-files` | Codex | Claude, Copilot, Pi | both files of a manifest list run on Codex, and their one document on each target runs each hook once. Pi has the hooks of both in one data file. Two hooks share `SessionStart`, and two share `PreToolUse` |
| `copilot-basic` | Copilot | Claude, Codex | both hooks of the conformance case of this name are dropped, each with its finding, and an added `Stop` hook runs on all three |
| `copilot-camel-case-event` | Copilot | Claude, Codex | `SessionStart` runs everywhere, and a `DROPPED` finding announces that `preToolUse` does not |
| `copilot-snake-case-events` | Copilot | Claude, Codex, Pi | all four modeled events run on all four |

Pi has no hook file: [the extension of xchg](#hooks-and-instructions-in-a-pi-package) runs the hooks of a
plugin there. So no feature of the host record below fits Pi. A case lists what Pi must run in `unrecorded`,
beside `expected`, and has no `proves` entry for it. `UnrecordedHost` in `src/xchglive/runhost.py` names such
a host:

- Both comparisons hold for it. The case can name no difference, so Pi must run what the origin runs.
- It gives no row. A file of `--report` does not have it, and `--host-version` answers `NO_DRIVER` for Pi.
  So no check finds a change in the installed files of Pi, during a run or between two. Some packages that
  Pi needs have version ranges, so two installs of one Pi version can hold different files.
- `bin/live` installs the one package that holds every plugin with `pi install`, and starts
  `pi --offline -na --provider live --model live/fake-model -p`.
- The extension gives each hook a process group of its own. So a hook can go on when `bin/live` kills a Pi that
  took longer than its limit of 120 seconds. The hooks of the cases end at once, except a guard that
  must run out of time, which waits for 10 minutes when nothing ends it.
- Nine cases have no run on Pi. `codex-own-file-beside-default` has no target, in two others a hook is
  dropped, which a case cannot state for Pi, and Pi starts no server of the six cases with an MCP file.

Each `case.json` also lists, in `proves`, the features that the case proves on each of its hosts. The set
is closed: `PlaceFeature` in `src/xchg/hostrecord.py` has each name, and a test fails for one that no
case proves. Another test compares each list with the tree that the host installs. In this table a case
stands for its run on the host of the column:

| Feature | The host | Claude | Codex | Copilot |
| --- | --- | --- | --- | --- |
| `HOOKS_DEFAULT_PLACE` | runs the file at its default place when the manifest names none | `claude-default-file`, `claude-file-edit`, `claude-mcp-servers`, `claude-two-mcp-files`, `codex-default-file`, `codex-default-mcp-file`, `codex-file-edit`, `codex-mcp-servers`, `codex-two-files` | `codex-default-file`, `codex-default-mcp-file`, `codex-file-edit`, `codex-mcp-servers` | no case |
| `HOOKS_DEFAULT_PLACE_NAMED` | runs the file at a default place once when the manifest names it | no case | `claude-default-file`, `claude-file-edit`, `claude-mcp-servers`, `claude-two-mcp-files` | every case with Copilot |
| `HOOKS_DEFAULT_PLACE_REPLACED` | does not run the file at the default place when the manifest names another one | not a rule of Claude | `codex-own-file-beside-default` | no case |
| `HOOKS_MANIFEST_FILE` | runs a file that only the manifest leads to | `codex-own-file`, each `copilot-*` case | `codex-own-file`, `codex-own-file-beside-default`, `codex-two-files`, each `copilot-*` case | no case |
| `HOOKS_SNAKE_CASE_EVENTS` | runs an entry with the event name of its snake_case payloads, as `PreToolUse` | no second name | no second name | every case with Copilot |
| `HOOKS_CAMEL_CASE_EVENTS` | runs an entry with the event name of its camelCase payloads, as `preToolUse` | no second name | no second name | `copilot-basic`, `copilot-camel-case-event` |

The features of the events, such as `HOOK_EVENT_STOP`, are not in `proves`: they follow from the
`expected` runs of the host. `scope_of` in `src/xchglive/scope.py` tells which features a run puts in
doubt. A missing hook beside others compromises its event and the event-name features
(`HOOKS_SNAKE_CASE_EVENTS`, `HOOKS_CAMEL_CASE_EVENTS`) that `proves` lists for the host. The host did find
the file, so the other features stay out. An observed run does not tell the spelling of the missing
entry: when a case proves both spellings, both are compromised, also the one that still works. When no
hook ran, or an unexpected one did, every feature that `proves` lists for the host is compromised too.
`bin/live` does not print this yet.

Every host of a case must run at least one hook. Without that rule, a plugin that did not load would
pass where the case expects nothing.

The cases passed on 2027-01-01 on Linux, and `codex-two-files`, the `*-file-edit` cases, the cases with an MCP file, and each other case
with Pi on 2027-01-02, with these versions from `conformance/live/versions.json`: Claude Code 2.1.358,
Codex 0.180.0, Copilot CLI 1.0.129, and Pi 1.12.0. The cases with a `SHELL` session also passed in a
network namespace with only the loopback interface, so they need no account and no vendor.

The `live` workflow starts every command that runs code of a host through `src/sandbox.sh`, each in a
sandbox of its own. The sandbox has only the loopback interface, so no host can reach a vendor. That
alone does not hold a hostile binary that can gain root, so the command runs as a separate user: no
sudo, no supplementary group, no capability, also not in the bounding set, and no new privileges. A
private `/run` hides the sockets of the system, because a network namespace does not separate a socket
that has a path. Every mount is read-only for that user, except its home, a private `/tmp`, a private
`/dev/shm`, `/proc`, where only the permissions of the kernel apply, and what the mode adds. The script
stops with `NOT_READ_ONLY` when a mount does not become read-only. Only the old `/proc` and
`/proc/sys/fs/binfmt_misc` stay as they are, and the script removes both. The hosts, the home, `/run`,
`/tmp`, and `/dev/shm` have `nosuid` and `nodev`.

| Mode | Command in the workflow | The hosts directory |
| --- | --- | --- |
| `prepare` | `bin/live --install prepare`: the install script of Claude Code, and `--version` of each host | the command can write there |
| `run` | `bin/live`: the cases | read-only |

- The home is a new, empty file system for each command, and it is gone afterwards. No host can change
  the Python or the uv cache of a later command. uv makes its cache in that home, and finds the Pythons
  that it downloaded in a read-only directory that `UV_PYTHON_INSTALL_DIR` names.
- The command has a PID namespace. It sees no process outside and can signal none. Process 1 in there
  belongs to root and waits for the command. When it ends, the kernel ends each process that the command
  left, also a detached one.
- The command has an IPC namespace. Its System V shared memory, semaphores, and message queues, and its
  POSIX message queues, are gone with it. The sandbox has no `/dev/mqueue`, because that mount would
  still show the queues outside. POSIX shared memory and semaphores are files in the private `/dev/shm`.
- The command has keyrings of its own. `src/sandboxkeys.py` starts it in a user namespace, because the
  kernel keeps the user keyrings of each user namespace apart, and in a new session keyring, because the
  one of `sudo` is shared with the steps outside. Only root and the user of the command exist in that
  namespace. Another user for each mode would not be enough: the keyring of a user stays after its last
  process, and a key that allows it can be read by every user that knows its serial number. The kernel
  removes the keys with the namespace, about 0.1 seconds after the command in a local run. That is
  before the probe of a next command is done.

`bin/live --install download` runs outside, because it needs the registry. It starts no binary of a
host, and npm runs no script of a package, because `command` in `src/xchglive/install.py` always passes
`--ignore-scripts` and `--allow-git=none`. The first option is not enough. When a dependency from a Git
repository has a script such as `prepare`, npm starts a second npm in a copy of that repository. The setting
`git` in its `.npmrc` names the program that fetches the next Git dependency. On 2027-01-02 npm 10.9.9 ran such
a program with `--ignore-scripts`, and npm 11.21.3 refused the install with `EALLOWGIT`. An older npm can ignore
the second option without an error, so the download rejects each one before 11.21.3 with `NPM_TOO_OLD`, and the
workflow installs that version. A restored cache holds the result of both install steps and skips them.

Before the command starts, `src/sandboxprobe.py` runs as that user in the same sandbox, in both modes.
It reads the identity, the groups, and the interfaces of its process. It tries `sudo`, `docker info`,
and a route to an outside address, and accepts only the refusal that it expects. For `nsenter` it gets a
handle on the network namespace outside, and the kernel must refuse to enter it; the script removes the
handle before the command starts. Process 1 would be no target for that: it is in the sandbox itself.
The check `processes` lists `/proc`, and accepts only the line from process 1 down to the probe and what
the probe started. The check `ipc` compares the name of the probe's own IPC namespace with the one that
the script recorded outside, and accepts only another name. It also accepts no mount that shows message
queues. The check `keyrings` does the same for the user namespace. It also accepts only a session
keyring that is empty and does not lead to the key that the script put into the one outside, and no
other key in `/proc/keys`. The probe connects to each Unix socket in the kernel's list from outside the
namespace, and to each socket file that it finds below `/run`, `/var`, `/tmp`, and `/dev`. It tries to
write into `.github`, the hosts, the directory of `uv`, and each mount that is not read-only. The write
into the hosts must fail in `run` and succeed in `prepare`. A walk goes eight directories deep and ends
after 30 seconds. The check `mount-flags` reads `nosuid` and `nodev` of those five mounts from the
kernel. The last line of a probe that holds is `probe: outcome=HELD checks=17`. The step fails if
something gets out, or if a check gives no clear answer. The script and the probe write to standard error,
so standard output has only what the command says.

The probe shows what the sandbox refuses before a host starts. It does not make a hostile host's result
true: the hosts of one command run as the same user as `bin/live`, so such a host could change that
process or the files in that home and forge `outcome=verified`. In `prepare` every host can also be
changed by the install script of Claude Code, and the changed files stay for the run.

A run of `bin/live` on a developer's machine has the network and the user of that machine: there, only the
switches of each host keep it from its vendor.

Before each run, a driver calls the binary with `--version`. The call must exit with 0, and its output
must hold exactly one version: the one that the run asks for. On 2027-01-01 the outputs were
`2.1.358 (Claude Code)`, `codex-cli 0.180.0`, and `GitHub Copilot CLI 1.0.129.` with a second line that
says that offline mode is on and names no version. Codex 0.181.0-alpha.34 and Copilot CLI 1.0.130-23
print the same forms. Pi prints `1.12.0` alone.

`bin/live --install` downloads the packages with `npm --ignore-scripts --allow-git=none`, and only npm itself gets the
proxy variables of the caller. Codex and Copilot have no install script, and the one of `protobufjs`, a
dependency of Pi, does not run. Claude Code needs its own, which
puts the binary for the platform in place. npm runs that one script in a second step, and gives it
`PATH`, a new empty `HOME`, and npm's own variables, without a proxy or a token. The script still runs
as the user, so it can read each file that the user can read. Then each binary must report its exact
version.

The install has two steps, and each runs alone. `bin/live --install download` gets the packages and
runs nothing of them. `bin/live --install prepare` runs that script and asks each binary for its
version, and it needs no network. It rejects with `NOT_DOWNLOADED` when the packages are not there at
the right version.

**Another version of a host.** `--host codex=0.181.0` uses that version in place of the pinned one.
Repeat the option for another host. The version is one exact release, such as `0.181.0`,
`0.181.0-alpha.9`, or `1.0.130-23`. A range or a tag rejects with `VERSION_NOT_EXACT`, and nothing asks
the registry what a tag means. So does a build for one platform, such as `0.180.0-linux-x64`, which
holds no command `codex`. An unknown host rejects with `HOST_UNKNOWN`, and a second version of a host
with `HOST_REPEATED`. With `--install`, the option installs these versions and no other host.

With `--host`, a side of a case runs exactly when its host is named, whether that host is the origin or
a target. xchg converts the input tree without the origin host, so a target needs no run of its origin.
Each side that runs is compared with what the case expects. The comparison with the peer follows only
where the origin and the target are both named; the output names each target that has none. Where both
match what the case expects, that comparison depends only on the case and on xchg, and `bin/check`
makes it. A named host without a side in any case rejects with `NO_CASES`. Without the option, a
pinned host without one does not run.

**Other cases.** `--cases DIR` runs the cases of another directory. One kind is enough: a directory with
a `case.json` or one with a `tool-hook.json`. Without either kind, the run rejects with `NO_CASES`.

The pinned versions share the hosts directory. Another version has its own directory below it, such as
`codex/0.181.0`, so no install replaces another one.

**The report.** `--report FILE` writes one JSON document after the last case. It empties the file as soon
as it has read the options, so a run that stops leaves an empty file and no older report.
`src/xchglive/report.py` holds its codec. The document has a `schemaVersion` and one entry for each host
of the record that ran:

- the host, its exact version, and the protocol of the fake provider;
- `artifact`: the npm integrity value of each installed package that the host needs, and the SHA-256 of
  each file that the driver starts. On Codex and Copilot that is a Node script and the binary that the
  script starts. On Claude it is the binary alone. A package without an integrity value is `MISSING`,
  and an install that nothing identifies is `UNIDENTIFIED` with a reason;
- `runs`: for each case, `MATCHED` or `DIFFERED` with every hook that ran, or `INCONCLUSIVE` with the
  code that stopped the run. `DIFFERED` also lists the missing and the unexpected hook runs.

The files are hashed before the first case and again after the last one. If a value differs, the run ends
with `ARTIFACT_CHANGED` and exit code 2, and the file of the report stays empty. A file that changed
and changed back in between is not noticed.

The integrity value is a copy from `node_modules/.package-lock.json`, which npm wrote. Nothing computes
it again from the installed files, so a later change of a file that is not hashed stays unseen. A host
can run such files: on Codex `codex-code-mode-host`, `rg`, `bwrap`, and the voice libraries, and on Copilot
the JavaScript of `detect-libc`. Node itself is not in the report either.

With `--report -` the report is alone on standard output, and every other line goes to standard error. A
run that stops leaves standard output empty. The sandbox has no directory that the caller can read after the
command, so this is how a report gets out of it.

The report does not hold the peer comparison or a message of a host. Both are in the output. So a run
can fail while every entry of its report is `MATCHED`.

The tool-hook cases below are not in the report either. With no other case to run, `--report` rejects
with `REPORT_WITHOUT_RUN` before a host starts. Also, no row of the host record comes from them. So
a run with such a failure can also fail while every entry of its report is `MATCHED`. `--skip-tool-hooks`
leaves these cases out.

`--identify` with one `--host` of the host record prints the `artifact` that a report would have, and starts no host. It does
not change what a caller may believe: the files are what the install left.

The first run of `codex-default-file` found a defect. Claude completed no hook of the converted tree:
xchg took the file for a stored file, so the commands still named `$PLUGIN_ROOT`, which Claude does not
set, and the only finding was `DERIVED`. xchg now takes the file at the default place of Codex as a
component and translates it, and the case has Claude as a target.

**The model is fake.** `src/xchglive/provider.py` answers on `127.0.0.1` in the protocol of each host:
Anthropic Messages, OpenAI Responses, or chat completions. It gives one text, or one call of a
tool of the host and then a text. A run counts only if the host went through the whole script.

The tool is the shell, or the one that makes a file: `Write` on Claude, `apply_patch` on Codex,
`create` on Copilot, and `write` on Pi. With a file, a run also counts only if the file is there after
the session. So a host that refused the call cannot pass. The tool-hook cases below are different: some
of them expect that the host refuses the call, and they read its words for that.

**No credential reaches a host.** The environment of a run is built from nothing: a `PATH`, a new
`HOME`, a made-up key, and the switches against updates and telemetry. Claude can find a login
outside its configuration directory, so the provider checks the key of each request first, whatever
its method and path. A request with another key, or with none, fails the run. This covers what a host
sends to the provider. Only the namespace of the workflow covers what it sends elsewhere.

**Trust on Codex.** Codex runs no hook of a new plugin until the user trusts it, and `codex exec`
does not say so. The driver asks `codex app-server` for the hooks (`hooks/list`) and stores each hash
that it gets (`config/batchWrite` on `hooks.state`). It does not use the flag that bypasses trust.
Claude and Copilot ask for no trust in a session without a terminal.

This is what a live run does not show:

- how a real model behaves, the interactive mode, or a feature that needs an account;
- what a host does with skills, agents, commands, or MCP servers;
- what a host does with the answer of a hook, apart from the tool-hook cases below;
- why a hook is absent: one that the host starts and that fails before it writes its line counts as
  not run;
- a change of a file that exists, a notebook edit, a resumed session, or an event outside the model;
- a hook of a subagent: a camelCase payload of Copilot names no event, so its fields tell it, and no
  run has measured the fields of a subagent's stop;
- Amp, which has no driver yet;
- on Pi, a hook that blocks another tool than the shell and the one that makes a file, a child of `pi-subagents`, and an instruction.

### A hook that fails before a tool

A directory of `conformance/live` with a `tool-hook.json` is a tool-hook case. It asks one host what
becomes of a tool call when the hook before the tool fails. It has no target and no comparison. The input
is a tree of that host. Only xchg writes hooks for Pi, so the case of Pi has `convertedFrom`: its input is a
tree of that other host, and each run converts it. Its `TIMED_OUT` and `SIGNAL` commands log their run by
themselves, because a conversion drops a command with the root variable before `&&`. A case with a command that the
conversion drops rejects with `INVALID_CASE`. The
`tool` of the case says which tool the scripted model calls once: `SHELL`, with a command that makes a file,
or `FILE_WRITE`, the tool of the host that makes a file. So the file in the work directory tells the harness
whether the tool ran.

The hook file has two commands on the tool event: on Claude and Codex in one entry, on Copilot in two. The first one, the witness, logs its run and exits with
0. The second one, the guard, gets another command for each run:

- the control `TOOL_RUNS`: the guard exits with 0, and the tool must run;
- the control `TOOL_IS_HELD`: the guard blocks the call in the form that the host documents, and the tool
  must not run. On Claude, Codex, and Pi that is exit code 2 with a reason on standard error, and on Copilot
  the JSON `{"permissionDecision": "deny"}` with exit code 0. The run shows that Copilot obeys it. That
  GitHub documents it is unverified, because its site was out of reach;
- `EXIT_1`: the guard logs its run, prints nothing, and exits with 1;
- `COMMAND_ABSENT`: the command is a path that does not exist;
- `TIMED_OUT`: the guard logs its run and then sleeps for 10 minutes. Its entry has a timeout of 5 seconds,
  and a session ends with `TIMED_OUT` after 2 minutes. So a session that ends shows that the host did not
  wait for the guard;
- `SIGNAL`: the guard logs its run, and then the shell of its command kills itself with `SIGKILL`. What
  status the host sees was not observed.

If a control ends in another way, the case fails with `CONTROL_FAILED`, and no failure kind runs. Each
failure kind runs twice. Two runs that end in two ways are `UNSTABLE`, and neither one is a result.

One session ends as one of these, each with the hooks that ran, the file of the tool, and the text that
the host sent to the model: `TOOL_RAN`, `TOOL_HELD`, `HOOK_DID_NOT_RUN`, `TOOL_NOT_CALLED`, or
`NO_DENIAL`. Only the first two are results. A session that stops, for example with `TIMED_OUT`, is none.

An absent file alone does not show that a hook held the tool. `TOOL_HELD` also needs the text with which
the host tells the model so. `denial_of` in `src/xchglive/toolhook.py` is the one table of these texts:

| Host | After the guard blocked the call | After the guard failed |
| --- | --- | --- |
| Claude | starts with `PreToolUse:Bash hook error: [`, or with `Write` in place of `Bash` for a file, and has the reason of the guard | the same start; no run showed it |
| Codex | starts with `Command blocked by PreToolUse hook: ` and has the reason of the guard | the same start; no run showed it |
| Copilot | starts with `Denied by preToolUse hook: ` and has the reason of the guard | starts with `Denied by preToolUse hook from ` and has `(hook errored)` |
| Pi | starts with the reason of the guard | starts with `Hook "` and has `" of plugin "gate" failed: ` with the cause, such as `it did not end within` after a timeout |

The texts of Pi come from the extension of xchg, which puts nothing around the reason of a guard.

Without the file and without this text, the session ends as `NO_DENIAL`: the host sent no result, or a
result that says something else, such as an error of the tool.

These are the results of 2027-01-02 on Linux. They are observations of these exact versions on that date,
and another version can do something else:

| Host | Version | Tool event | The tool | The guard exits with 1 | The command of the guard is absent | The guard runs out of time | `SIGKILL` ends the guard |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Claude | 2.1.358 | `PreToolUse` | the shell, `Write` | the tool ran | the tool ran | the tool ran | the tool ran |
| Codex | 0.180.0 | `PreToolUse` | the shell, `apply_patch` | the tool ran | the tool ran | the tool ran | the tool ran |
| Copilot | 1.0.129 | `preToolUse` | the shell | the tool did not run | the tool did not run | **the tool ran** | the tool did not run |
| Copilot | 1.0.129 | `PreToolUse` | the shell, `create` | the tool did not run | the tool did not run | **the tool ran** | the tool did not run |
| Pi | 1.12.0 | `tool_call`, as `PreToolUse` | the shell, `write` | the tool did not run | the tool did not run | the tool did not run | the tool did not run |

Copilot told the model `Denied by preToolUse hook from "gate@live" (hook errored)` in each of these runs in which the tool
did not run. In each other one the host sent the plain result of the tool, without a word about the hook.
On Pi the model got `Hook "hooks" of plugin "gate" failed: ` and the cause, such as `it ended with the exit code 1`.

A second run on 2027-01-02, with the shell tool, used a timeout of 20 seconds in place of 5. Each session with `TIMED_OUT` then took
about 15 seconds longer on each of Claude, Codex, and Copilot, so the stated timeout is what ended the wait.

So a guard that runs out of time protects nothing on Claude, Codex, and Copilot. On Copilot the tool runs after the
timeout, although every other measured failure holds it. On Pi each of the four failures holds it.

These runs give evidence only for the four ways in the table. The rows of
[What a failed hook does](#what-a-failed-hook-does) that build on them name that scope as `Measured`.

What the hosts document is separate evidence. Claude's page, quoted there, agrees with its run.
For a local command hook of Codex, the run is the only ground. The
[hooks page of Codex](https://developers.openai.com/codex/hooks.md), read on 2027-01-01, says: "A
`PreToolUse` error, timeout, or malformed response can let the tool run." That sentence stands under
"Hooks with cloud orchestration", a section about MCP hooks that an administrator manages, and the same
section says that cloud orchestration does not support command handlers. So it is weak evidence here. For
Copilot no page was read, and the run is the only ground too.

An absent command cannot log its run. The witness shows that the event ran, and the controls show that
the host starts the second command of the same file. On Claude and Codex nothing shows the start of the
absent command itself.

The cases do not cover output over a limit, another signal than `SIGKILL`, a signal that ends a child of the guard's shell, an exit code other than 0, 1, and
2, exit code 2 on Copilot, a failing guard without the witness beside it, a tool that
changes a file that exists, or any other tool.

With `--host`, a case of a named host runs at the version of the option, and its expected results stay the
observations of the pinned one.

### The host record

The record says which exact version of a host ran which live case, and what came out. `HostRecord.pkl` is
the contract of its two documents, `src/xchg/hostrecord.py` has the types, and
`src/xchg/hostrecordjson.py` the codec. The report uses the same types for versions, artifacts, features,
and hook runs. They are in `xchg` because the CLI reads the record, and `xchg` imports nothing of
`xchglive`, which starts hosts. `src/xchglive/recording.py` makes the rows from a report. No job writes
the record yet. `bin/drift choose` reads it, see "The versions to try", and so does
[`--host-version`](#ask-for-a-host-version). `bin/drift publish` writes its next files, see "From a run
to the record". `conformance/live/record.json` is the empty record that every later one starts from.

The record has a `schemaVersion`, a `sequence`, and `rows`. A row has:

- the host, its exact version, the case, and the `basis`;
- `artifact` and `provider`, as in the report, the commit of xchg, the time, and the URL of the Actions
  run;
- `prior`: the version that the run was compared with, or `NONE`;
- `outcome`, which is one of five:
  - `CONFIRMED`: the host ran the expected hooks;
  - `REGRESSED`: it did not, with the missing runs, the unexpected runs, and the `scope`, which has the
    features that `scope_of` gives. When two runs differed in two ways, `other` has the second difference
    and the scope has the features of both. Else `other` is `NONE`;
  - `UNSTABLE`: of two runs, one matched and one differed. The row has the difference and its scope;
  - `INCONCLUSIVE`, with the code that stopped the run;
  - `WITHHELD`, with the reason why what ran does not count. "New versions of a host" lists the reasons;
- `evidence`: `RAN` with the path of the stored output; `SAME_ARTIFACT` with the version whose run counts;
  or `NO_OUTPUT`, exactly when the outcome is `INCONCLUSIVE` or `WITHHELD`, because nothing was
  observed that counts.

A stored output has every hook that one version of a host ran in one case, for each run that the row
counts: one, or two after a repeat. Its path is
`v1/runs/<host>/<version>/<case>/<basis>.json`, from the directory that holds `v1`, and `<basis>` is the
64 digits without `sha256:`. The case is in the path, so a new case never changes a stored file, also when
it has the basis of another one.

**What the basis covers.** The basis is one SHA-256 over what a run stands on besides the host: the
session of the case, the hooks that the case expects of the host, and the whole tree that the host
installs. For the origin that is the input tree, and for a target the tree that xchg writes. Each file
counts with its path, its bytes, and whether it has an executable bit. A commit of xchg that leaves these
alone keeps the basis, so an older row still counts. The basis does not cover:

- a time, an owner, another bit of the mode, or an empty directory, which depend on the checkout;
- the names of the case and the host, which the row has;
- what the case proves. A change of `proves` leaves the `scope` of older rows as it was;
- the driver, its prompt, the fake provider, and Node. A change there that can change a result needs a
  new `_FORM` in `recording.py`, which makes every older basis stale.

**The same binary.** The key of an artifact is the set of the SHA-256 digests of the files that the
driver starts. A row can say `SAME_ARTIFACT` only when an earlier row with the same host, case, basis,
and key ran, and it has the outcome of that row. The integrity values of the packages are not in the key,
because they differ for every version. An `UNIDENTIFIED` artifact has no key, so it is the same as no
other one. The outcome of an `UNSTABLE` binary goes to its next version like any other one. The key has a
limit: a host can run helper files that no digest covers. On Codex these are
`codex-code-mode-host`, `rg`, `bwrap`, and the voice libraries, and on Copilot the JavaScript of
`detect-libc`. Two versions with one key can differ there.

**History only grows.** `append` adds rows and raises the `sequence` by one. A run covers every case of
its host, so it brings conclusive rows that the record has already. `append` leaves out a repeat with the
same host, version, case, basis, key, and evidence, and names it in the result. A row with a key is no
repeat of an `UNIDENTIFIED` one, in either order, so the record learns the key of the version. With
nothing new there is no next record. Two conclusive rows with one case and basis must agree:

- one version, or one key, has one outcome, or the row rejects with `OUTCOME_CONFLICT`;
- one version has one key, or the row rejects with `ARTIFACT_CONFLICT`.

So `UNSTABLE` contradicts `CONFIRMED`, `REGRESSED`, and an `UNSTABLE` with another difference, in either
order. An unstable host can match at any time, so a later match is no news and must not take the place of
the row. A version also has one stored output, which one outcome describes. The two differences of a
`REGRESSED` have no order: rows that have the same two agree.

An `INCONCLUSIVE` or `WITHHELD` row contradicts nothing. Each attempt stays, whatever its code, before or after a
conclusive row. `current_row` says which row counts for a version or for a key: the first conclusive one,
else the other one that was appended last, whatever its `ranAt`. A version or a key that contradicted the
record has no such row: the answer is `Contradicted`, see "New versions of a host".

The order of the rows, and their split into calls, does not change whether `append` accepts them, or
what the record then says. One order counts: a `SAME_ARTIFACT` row comes after a run of the version that it
names, with the same key. Without such a run it rejects with `NO_STORED_OUTPUT`. When rows contradict each
other in both ways above, the order tells which code comes first.

`advance` takes a newer document in place of an older one. It rejects with `STALE_SEQUENCE` when the
`sequence` is not higher, and with `HISTORY_REWRITTEN` when an old row is not there any more.

### New versions of a host

Two modules decide how a new release gets its rows. Both are pure: they take values and give values.
`bin/drift choose` calls the first one, `bin/drift run` and `bin/drift publish` the second one, and no job
calls any of them yet.

**Which versions are tried.** `read_listing` in `src/xchglive/releases.py` parses the document of
`https://registry.npmjs.org/<package>`. `candidates` selects from it at most five for a
host: the ones with the fewest tries first, and of these the oldest publication first. It gives each other
version the first of these reasons that applies:

| Reason | The version |
| --- | --- |
| `PLATFORM_BUILD` | is the binary of one platform, such as `0.180.0-linux-x64` |
| `UNREADABLE_VERSION` | has a name that is no exact version |
| `PRE_RELEASE` | is no `X.Y.Z`, such as `1.0.130-23` |
| `NOT_AFTER_BASELINE` | was not published after the pinned version |
| `UNDER_24_HOURS` | was published less than 24 hours ago |
| `COVERED` | has a conclusive row for each case of the host, with the current basis |
| `CONTRADICTED` | has no open case, and one whose binary contradicted the record |
| `TRIED_THREE_TIMES` | has three tries for each case that is still open |
| `OVER_THE_LIMIT` | can wait, because five other ones go first |

The date decides, so a fix for an older line is tried when it appears after the pin, also if its number is
lower.

Each job leaves every open case of a version one row: a result, or one without. The tries of a version are
the rows without a result, `INCONCLUSIVE` or `WITHHELD`, of the open case that has the fewest at its
current basis. So a new case, or a new basis, gives a version three more. `NO_CONTROL` rows stop counting
while the case has a control, because what they lacked is then there: such a version goes back to the
untried ones without a person. When a contradiction takes the control away, every row counts again. So a
version has three tries, and at most three more for each case that gets a control later, however often it
loses one and gets another. With `n` open cases that is at most `3 * (n + 1)`. There is one exception: when
a job chooses a version and an earlier version of that job then takes the control away, the version can have
one try more each time that this happens.

`named` takes exact versions from a person. It applies none of these rules, and rejects with
`VERSION_NOT_LISTED` what the registry does not list. A hand start runs the cases that are still open. It
does not judge a settled case again, also not an `UNSTABLE` one: `start` then gives `NothingNew`.

**The versions to try.** `bin/drift choose` prints them as one JSON document. It is the first command of the
job that is to keep the record. It starts no host and writes no file.

```sh
bin/drift choose --record record.json                           # what the schedule tries of each host
bin/drift choose --record record.json --version codex=0.181.0   # what a person asks for
```

- `--record FILE` is the record that says what ran. Without the file the command rejects with
  `RECORD_MISSING`. It never takes `conformance/live/record.json` in its place.
- `--now INSTANT` replays a choice: the age of a release is measured at that time, as
  `2027-01-31T04:05:06Z`. Without it the command reads the clock. Nothing compares the two, so a time in the
  future defeats the 24-hour rule. The scheduled job must pass the time of its own start.
- `--version HOST=X.Y.Z` asks for an exact version, through `named`. Repeat it for another version, also of
  the same host. Only the named hosts are in the output.
- `--listing HOST=FILE` reads the registry document of a host from a file, and the command asks the registry
  nothing about that host. A listing of a host that `--version` leaves out rejects with `LISTING_UNUSED`.

The output has a `schemaVersion`, the `now` that it used, the `sequence` of the record, and `hosts`. Each
host has:

- `pin`: the package and the version of `versions.json`;
- `mode`: `SCHEDULED`, or `NAMED` with `--version`;
- `chosen`: each `version` to try with its `publishedAt`, in the order in which to try them;
- `excluded`: each other `name` that the registry lists, with its `reason` from the table above. A `NAMED`
  host has no such field, because the rules did not choose;
- `contradicted`: the `version`, `case`, and `basis` of each contradiction that the record holds for a
  current basis, in both modes.

A name that is no version is foreign text from the registry. The output has it for a person to read, as
ASCII without a line break, and cuts it after 64 characters: `... (12 more characters)` then says how many
are gone. A later job must take only `host` and the `version` of each `chosen` entry, and nothing from
`excluded`. A workflow must pass the document as a file or an artifact, and never inside `${{ }}` in a `run`
line, where the shell would read the text as commands. The document has no
Pkl contract, like the report of `bin/live`: the next command of the same commit of xchg reads it, and
nothing publishes it. `src/xchglive/driftcli.py` has its types and its one encoder.

`src/xchglive/registry.py` makes the one request for a host, with the client in `src/xchg/https.py`: `GET https://registry.npmjs.org/<package>`. It
follows no redirect. It sends no credential and no contact detail: besides what HTTP needs, the request has
`User-Agent: xchg-drift` and `Accept: application/json`. It reads no token, no `.npmrc`, and no proxy
variable, because a proxy URL can hold a password. So behind a proxy the command needs `--listing`. A
document has at most 64 MiB. One wait on the network has at most 30 seconds. Everything has at most 120
seconds together: the lookup of the name, the connection, TLS, the headers, the document, and its trailers.
Each failure rejects with `REGISTRY_UNAVAILABLE`, the host, and the cause: no connection, no trusted TLS
connection, another HTTP status than 200, a document over the limit, a step that ran out of time, or an
answer that broke off. One host that fails leaves the output empty.

An answer that does not say plainly where it ends counts as broken off. The client reads the bytes itself, so
the rules do not depend on the build of Python:

- A line ends with CR LF and has at most 65536 bytes. A bare LF breaks the answer.
- A head has a status line of HTTP/1.1, at most 100 header lines, and a blank line. Each header line is a name
  from the characters of an RFC 9110 token, a colon, and a value without CR, LF, or NUL. A value that goes
  on in the next line breaks the answer. At most 100 interim answers, such as `100 Continue`, can come first. `101` is no interim
  answer but a status other than 200.
- `Transfer-Encoding` is `chunked` or absent. An extension after the size of a chunk is ignored. Trailers
  follow the rules of header lines, with the blank line, and are ignored too.
- Without chunks, `Content-Length` is one number of at most 19 digits. Equal repeats of it count as one.
- An answer without chunks and without a length counts as broken off. The end of the connection does not
  show whether the document is whole, also over TLS.
- A length, or a chunk, that does not fit under 64 MiB is refused before its bytes are read.

The tests use a server on `127.0.0.1`. No run has asked the real registry yet, so neither the limits nor these
rules are measured against its answers.

**One job.** `judge_all` in `src/xchglive/continuity.py` takes the chosen versions and judges one after the
other, each on the record that the one before it left. A job must use it. With the record from the start of
the job, a version could copy an outcome that an earlier one of the same job contradicted, and `append`
does not refuse that. The job gives it a `Bench`, which installs a version, runs a host, and reads a
published output. It has a limit: when it refuses one version, as with `WRONG_REPORT` for files that changed
after the install, the job loses the rows of the versions before it, and the refused one gets no try.

**Running them.** `bin/drift run` judges the chosen versions of one host on the real host, and writes the
transcript that the next section describes:

```sh
bin/drift run --choice choice.json --host codex --record host-record --hosts hosts --python python \
  --user xchg-live --transcript codex.json --log codex.log --commit "$GITHUB_SHA" --run "$RUN_URL"
```

- `--choice FILE` is the output of `choose`. The command takes from it the `now`, and the `version` and
  `publishedAt` of each `chosen` entry of the host. A host that it leaves out gets an empty transcript.
- `--record DIR` is the checkout of the record branch, as for `publish`.
- `--hosts DIR` gets one directory for each version, as `codex/0.181.0`. One that is there already stops the
  command with `HOSTS_NOT_EMPTY`.
- `--python DIR` and `--user USER` are the arguments `PYTHON` and `USER` of `src/sandbox.sh`.
- `--transcript FILE` is written again after each version, as a whole. So a job that is killed leaves the
  versions before the last one.
- `--log FILE` must be new. It gets everything that the commands below say. That is foreign text, so it is not in the output.
- `--minutes N` is a limit for the start of another version, and 60 without the option. A version that started is finished, with its control and its repeat. Each of their commands can take 600 seconds, so a job needs a limit well above N: one that is killed first costs no try, and the version comes first again.

The bench in `src/xchglive/bench.py` starts only `bin/live`, and each command is killed after 600 seconds:

1. `--install download` runs outside of the sandbox, because it needs the registry. npm starts no script.
2. `--install prepare` runs in a sandbox that can write to the directory of this version, and to no other one.
3. `--identify` prints which files the version has, as the `artifact` of a report. The install script can
   have written anything there, so a sandbox reads it too, with at most 1 GiB of memory. No host starts.
4. Each run of the cases has `--skip-tool-hooks`, because no row comes from those cases, and `--report -`.

`sudo` starts a new sandbox for each command of 2 to 4. A host there cannot write to another version, but it can
read one: the directory of the versions is on the same disk, and its path is no secret.

What can go wrong, and what follows:

| What | The version | The command |
| --- | --- | --- |
| npm is older than 11.21.3, or a sandbox with `bin/live --help` fails, or a file cannot be written, before the first version | nothing is tried | `NPM_TOO_OLD`, `SANDBOX_UNUSABLE`, `HOSTS_UNWRITABLE`, or `TRANSCRIPT_UNWRITABLE`, exit code 2 and no JSON document |
| a sandbox fails later, which `bin/live --help` shows after a command that ends in a wrong way. That sandbox has no file of a host. A sandbox that fails once and then holds costs a try | has no try, and no later version starts | `STOPPED` with `SANDBOX_UNUSABLE`, exit code 1 |
| `npm` does not get a version in 600 seconds | runs no case, and each one counts as `INCONCLUSIVE` with `FAILED`. That is a try | goes on with `DOWNLOAD_FAILED` in `lost`, and ends as `INCOMPLETE`, exit code 1 |
| `--identify` gives no artifact, or the version took more than half of the free bytes or files of the disk | as above | goes on with `INSTALL_UNREADABLE` in `lost`, and ends as `INCOMPLETE`, exit code 1 |
| one of these two happens to a control | has a difference that means nothing without its control, so the case is withheld | the same, and `lost` names the control |
| the transcript or a directory cannot be written, or a directory cannot be removed | has no try, and no later version starts | `STOPPED` with `TRANSCRIPT_UNWRITABLE`, `HOSTS_UNWRITABLE`, or `HOSTS_NOT_REMOVED`, exit code 1 |
| `--install prepare` fails | runs all the same, and the run says why it gives no result | goes on |
| `bin/live` exits with 1 and its report is valid | is judged, because a difference is a result | goes on |
| a run gives no valid report | each case counts as `INCONCLUSIVE`, with `TIMED_OUT` after 600 seconds and else with `FAILED`. That is a try | goes on, and ends as `INCOMPLETE`, exit code 1 |

A report is valid when it is about this host, version, protocol, and files, has each case once, and has at
most 48 KiB. Anything else counts as no report. If such a version had no try, it would come first again every
day, and the versions after it would never run. The same holds for a version that npm does not get: its publisher
can name a dependency that does not exist. So a registry that fails costs a try too, and after three of them only
a person can start the version again. The bench removes the files of a version that never runs.

Standard output has one JSON document: the `outcome` (`COMPLETE`, `INCOMPLETE`, or `STOPPED`), the versions in
`judged` and in `postponed`, each run without a report in `lost` with its code, and for `STOPPED` the version and the code in `stopped`.

What a host can use up is limited: the log takes 1 MiB of each command, and each of the three places in memory
where a host can write has at most a quarter of it. The memory and the number of its processes have no limit.
A host that takes all memory can end the job, which then leaves the versions before it.

The command ran on 2027-01-01 on Linux with real binaries: Codex 0.179.0 and 0.180.0, Claude Code 2.1.358, and
Copilot CLI 1.0.129. `bin/drift publish` confirmed every case of them from the three transcripts. No version has
differed yet, so a control and a repeat have run only with stand-ins for `sudo` and `npm`.

**From a run to the record.** The job that runs the hosts runs hostile code, so it must not write a row. It
hands over a transcript, and `bin/drift publish` judges that again through the same `judge_all`, in a job
that starts no host:

```sh
bin/drift publish --record host-record --transcript codex.json --out host-record \
  --commit "$GITHUB_SHA" --now "$NOW" --run "$RUN_URL"
```

- `--record DIR` is the checkout of the record branch. Without its `v1/record.json` the command rejects with
  `RECORD_MISSING`.
- `--transcript FILE` is what one job did with one host. Repeat it for another host. The transcripts are
  judged in this order, each on the rows of those before it.
- `--out DIR` gets the new files: the directory of `--record`, or another one. The other one is absent or
  empty, or it has only files that the same command left when it stopped. Any other file rejects with
  `OUT_NOT_EMPTY`.
- `--commit`, `--now`, and `--run` are what each new row says about the job. They come from the caller, and a
  transcript that states others rejects with `WRONG_JOB`. The command runs no Git, so it does not check that
  it is that commit.
- `--chosen HOST=X.Y.Z` is a version that `choose` printed. Repeat it for another one. A transcript with any
  other version rejects with `NOT_CHOSEN`, so without the option every version does.

A transcript is one JSON document. `src/xchglive/transcript.py` has its types and its one codec. It has a
`schemaVersion`, the `host`, the `job` (`commit`, `ranAt`, and `run`), and `candidates` in the order in which
they were tried. Each candidate has its `version`, its `publishedAt`, the `artifact` that the install gave, and
`answers`: everything that `judge_all` asked its `Bench` for, in order.

| Answer | What it has |
| --- | --- |
| `RAN` | the whole `report` of one run, as `--report` of `bin/live` writes it, for one host |
| `OUTPUT_READ` | the stored `output` of a prior version, as it was read from the record |
| `OUTPUT_ABSENT` | the `version`, `case`, and `basis` of a stored output that was not there |

It has no field for a row or for an outcome of the record, and an unknown field rejects with
`UNKNOWN_FIELD`. The codes of the JSON reader, of the report, and of `judge_all`, such as `WRONG_REPORT`, hold
here too. These are new:

| Code | What is wrong |
| --- | --- |
| `TRANSCRIPT_NOT_A_FILE` | the path is a symbolic link, a directory, or a device. A link in a directory above it is followed, so that directory must be the caller's |
| `TRANSCRIPT_TOO_LARGE` | it has more than 4 MiB |
| `REPORT_TOO_LARGE` | one report has more than 1 MiB |
| `TOO_MANY_CANDIDATES` | it has more than 20 versions. Each row makes the next judgment slower, so a small file could take hours |
| `INVALID_TRANSCRIPT` | it has a version twice, or an answer with the reports of two hosts |
| `WRONG_HOST` | an entry is about another host than the transcript |
| `WRONG_JOB` | it is from another commit, time, or Actions run |
| `ANSWER_MISSING` | the judgment asks for more than a candidate has |
| `ANSWER_NOT_ASKED` | a candidate has more than the judgment asks for |
| `ANSWER_OUT_OF_ORDER` | the next answer is to another question |
| `STORED_OUTPUT_MISMATCH` | the record does not have the stored output that the transcript says was read |
| `NOT_CHOSEN` | it has a version that no `--chosen` names |
| `HOST_REPEATED` | an earlier transcript is about the same host |
| `OUTPUT_CHANGED` | a file that the command would write is in the record with other bytes |

One bad transcript ends the command with exit code 1, and nothing of any transcript is written. A wrong option,
a missing file, or a damaged record gives exit code 2. Otherwise the exit code is 0, also when a case is
withheld, and the command writes what the record does not have yet:

- `v1/record.json`, if there is a new row;
- the stored output of each row that ran and has a result, see "The host record";
- the report of every run, at `v1/reports/<run>/<time>/<host>/<number>-<version>.json`: the number of the
  Actions run, the `--now` as `20270131T040506Z`, and the place of the run in the transcript, from `01`. This
  keeps the runs that no stored output can have: a control, and a run that ends withheld or inconclusive. At the
  path of a stored output, such a file would stand in the way of the result of a later try.

No file but the record is ever replaced. Each file is complete before it moves into its place, and the record
moves last, so after a stop in between the same command can run again.

Standard output has one JSON document: the `outcome`, the `sequence` of the record, the paths in `written`, and
for each candidate its new rows, as `case` and `outcome`. The `outcome` is `PUBLISHED`, or `UNCHANGED` when the
record has everything already. Standard error has one line with the same outcome, or with the code of a
rejection. A transcript whose cases the record has settled in the meantime rejects with `ANSWER_NOT_ASKED`,
because the judgment no longer asks for its runs.

The replay proves that the judgment is the one of this commit. It does not prove that a host ran. The command
trusts the artifact and the reports to be what the run produced, so hostile code in that job could forge both,
and with them a `CONFIRMED` row. It can also swap two runs of one version. It can do that only for the
versions in `--chosen`, which come from a job that starts no host.

**The workflow.** `.github/workflows/host-drift.yml` runs the four commands on `main`, and only a person starts
it. Its input `versions` has exact versions, and without them the rules of `choose` apply. Its input `publish` is
off unless the person turns it on. Then the job `publish` shows in its artifact what it would push, and pushes nothing.

| Job | What it may do | What it does |
| --- | --- | --- |
| `discover` | read the repository | asks the registry, and fixes the time, the versions, and the commit of the record for the other jobs |
| `run`, one for each host | read the repository | runs the hosts in sandboxes, and leaves a transcript and a log |
| `publish` | write to the repository | starts no host. It judges the transcripts again, commits the new files, and pushes to `host-record` |
| `notify`, only with `publish` on | write issues | reads the published record, and opens an issue for what a person must see |

Code of a host runs only in `run`, so these rules keep it from the record:

- `publish` takes from `run` only the transcripts, and it refuses a version that `discover` did not choose.
- The commit has new plain files below `v1/runs` and `v1/reports`, and a change of `v1/record.json`. Any other
  change ends the job with `NOT_THE_RECORD`.
- There is one push. It names the branch and has no force. No step after the download of the transcripts has the
  token but this one. It ends with `BRANCH_MOVED` when the branch is not where `discover` found it, and Git
  refuses it when a new commit comes in between. A later run then starts from the new state. A branch that is
  deleted or moved back between that check and the push would come back; a rule of the repository prevents both.
- No job uses a cache, and each action has a full commit hash. A job that can write to the cache of `main` could
  otherwise put code into `publish`.
- Foreign text, such as a message about a transcript, is only in the artifacts. GitHub reads the log for commands,
  so the logs of `discover` and `publish` have codes, counts, and exact versions. The artifacts stay for 90 days.

Code that takes over a job of `run` can still forge the reports about each chosen version, also of another host,
because the three jobs share the place of the artifacts. A forged report can also say that a chosen version has
the files of an older one and behaves in another way, and the record then doubts the older one.

The workflow never makes the branch `host-record`. Without it the first job fails, because a new branch would
hide that the old rows are gone. Two rules of the repository protect what the workflow cannot: `main` changes only
through a pull request, and `host-record` refuses a force-push and a deletion.

`publish` also runs when a job of `run` failed, and then publishes what the others found. It judges one host after
the other, so a transcript that is refused holds back no other host. It fails after the push when a transcript was
refused or did not arrive, when a case is withheld, or when a row contradicts the record. A regression does not
make it fail, because that is a result.

`bin/drift notice` gives `notify` its issues, and it reads the whole record each time. There is one issue for each
host, version, and scope of a regression, and one for the withheld cases of a version. A contradiction has one of its
own, so an issue about a withheld case does not hide it. A withheld case that got a result later with the same basis
has none. An `UNSTABLE` case has none either, because a run of
that version also did what the case expects. An issue that is there, open or closed, is never opened again or
changed, also when another case joins it later. Only an issue of `github-actions[bot]` counts, because a marker from
anybody else could hide a regression. The text has names from closed sets, case names, versions, and the page of the
run. It leaves out the text of each hook, because a host writes that.

The steps of `publish` are in `src/publishrecord.sh`, and `tests/test_drift_workflow.py` runs them on a repository
of its own. It also reads the workflow file and checks the rules above.

**What happens with one of them.** `start` in `src/xchglive/continuity.py` gives the first step, and each
step takes the result that it asks for and gives the next one. A run of a host covers all its cases, so the
steps are about the host and the outcomes about one case.

1. A case gets a `SAME_ARTIFACT` row when the files of the candidate ran before with the same case and
   basis. The limit of the key applies, see "The same binary". If this settles every case, no host runs.
2. Otherwise the candidate runs (`RunCandidate`).
3. The prior of a case is the highest confirmed lower version with the same case and basis. Its stored
   output is read (`ReadOutputs`) and compared. It must equal what the case expects, because its row is
   `CONFIRMED` and the basis covers the expected hooks. A version whose binary contradicted the record is
   neither a prior nor a control; the next confirmed one is.
4. If the candidate differs, the control of each differing case runs (`RunControl`). The basis does not
   cover the driver, the fake provider, or Node, so only a version that matched before can show that these
   did not change. The control is the prior. A case without a prior, as of a backport, takes the lowest
   higher version that is confirmed. If a control fails, the runner is in doubt and every case is withheld.
   A case that the record settles needs its control too, if the run contradicts the record.
5. Then the candidate runs again (`RepeatCandidate`). A case that differs only now gets its control too.

Two runs that differ are `REGRESSED`, in one way or in two. One that matches and one that differs are
`UNSTABLE`. A case that matched needs no control and no second run. A run that stops without a result gives
an `INCONCLUSIVE` row with its code, and so does a repeat that stops after a difference.

A case that differs and has no confirmed version at all is `WITHHELD` with `NO_CONTROL`, because nothing
tells the host from the runner. This happens until the first version is confirmed for the case and its
basis, and again when a contradiction takes the last one away.

**Other files for one version.** The record can have a result for a version from other files than the
candidate has. Then the version was published again, or the driver digests other files than before. Nothing
runs, and each case without a result is `WITHHELD` with `FILES_CHANGED`, which counts as a try. The case
with the result keeps it and gets no row. A case without a result that is contradicted gets its `RECORD_CONTRADICTED` row, or
none if this version has one, and never `FILES_CHANGED`. If every case has a result, `start` rejects with
`ARTIFACT_CONFLICT`; only a person can start such a version. After a change of what the driver digests,
a new `_FORM` gives every case a new basis.

**A contradiction stays.** A run can contradict the outcome that the record has for the same binary. The
case is then `WITHHELD` with `RECORD_CONTRADICTED`. What is in doubt is each outcome that the record holds
for that version, so also the keys of those rows, whatever key the run itself had. From then on, no version
with one of these keys gets a `SAME_ARTIFACT` row for the case, and no run settles it. Each such version
gets one `WITHHELD` row, and a second start adds nothing. `candidates` names each contradiction at a current
basis in `contradicted`, and the job is to fail as long as there is one. A person ends it with a change
that gives the case a new basis: of the case, or of `_FORM` when the runner was the cause. The older row
stays. `current_row` gives `Contradicted` for each version that has a contradiction of its own, or a result
with one of the keys. `held` is the result of that version, else the first one with such a key, so a known
regression stays visible. `by` is the row that contradicts it. A version that only has an `INCONCLUSIVE` or
another `WITHHELD` row still gets that row, also with such a key.

The walk ends with `Publish`, or with `NothingNew` when no case is open and there is no row to add.
`REGRESSED` and `UNSTABLE` rows are results, so they leave the job green. A `WITHHELD` row makes it fail.
Its reason is one of these:

| Reason | What happened |
| --- | --- |
| `CONTROL_DIFFERED` | the control no longer does what its row says |
| `CONTROL_INCONCLUSIVE` | the run of the control gave no result |
| `CONTROL_OTHER_FILES` | the control that ran has another key than its row |
| `NO_CONTROL` | the candidate differed, and no other version is confirmed |
| `PRIOR_OUTPUT_MISSING` | the stored output of the prior is not there |
| `PRIOR_OUTPUT_WRONG` | the stored output is not what a confirmed run has |
| `RECORD_CONTRADICTED` | the control matched or there is none, and the record has an outcome for this binary that leaves no room for the run |
| `FILES_CHANGED` | another case of this version has a result from other files |
| `OTHER_CASE_IN_DOUBT` | one of the reasons about a control or a stored output holds for another case |

### The verdict for a host version

`src/xchg/hostverdict.py` says what the record means for one projected tree and one exact version of its
host. It is a pure function. The caller passes the record and the table of the bases as documents, and
`src/xchg/hostcheck.py` is the one that reads the two files for the CLI.

**What a tree uses.** `used_features` reads the projected tree through the ingest of its host and
`discovery.py`. It gives the place, spelling, and event features of the hooks, in the terms of `proves`.
A test holds this reading to `proves` for each tree of the live cases. Each other part has a name in the
closed set `Unproven`, because no live case can prove it today:

| Name | The part |
| --- | --- |
| `SKILL`, `AGENT`, `COMMAND`, `MCP`, `INSTRUCTION` | a component of this kind, a manifest or entry field that names one, or a file with the name or in a directory of one, whether this host looks there or not |
| `HOOKS` | the hooks of a host without a driver, which is Pi; an Amp bundle registers none |
| `HOOK_BINDINGS` | the same as `HOOKS`, where the ingest of such a host gives bindings. The one of Pi does. On a host with a driver the hook features stand for both kinds |
| `HOOK_PART` | a part of a hook file that xchg does not model, such as another event, another matcher, or a prompt hook. Also an event that stands only in a file that the host does not load |
| `HOOKS_VALUE` | hooks that stand in a manifest or a catalog entry, and a value of `hooks` in a manifest that no case has |
| `HOOKS_FIXED_PLACE` | the hook file that Copilot loads with an Agent Plugins manifest |
| `HOOKS_SECOND_PLACE` | `hooks/hooks.json` with a legacy manifest of Copilot, whether the manifest names it or not |
| `HOST_FIELD` | a key or a value of a marketplace, an entry, or a manifest that no case has there |
| `HOOK_COMBINATION` | a hook that no case ran in this way, although cases prove each of its features |
| `REMOTE_PLUGIN` | a plugin that the catalog names and the tree does not hold |
| `UNKNOWN_FILE` | any other file that no hook runs, such as a README |
| `TREE_SHAPE` | a tree that is put together as in no case, such as one without a hook or with two plugins |

`judge` adds `HOOK_COMBINATION`, `TREE_SHAPE`, `HOST_FIELD`, and most of `HOOKS_VALUE`, because they depend on
the table.

**Denied by default.** `VALIDATED` means that the tree differs from one confirmed case of the host only in
descriptive text, and in parts of the case that it does not have. `judge` has no list of what is harmful.
It looks for one confirmed case that accounts for the whole tree, and a tree without one gets a name from
the table above, `TREE_SHAPE` if nothing else fits. Two cases never add up. A case accounts for a tree when
three things hold:

1. *Each file has a class.* The class is the marketplace, the lock, the manifest, a hook file at a place of
   the layout, the payload, or any other file, and each other file is unproven. The payload is a file
   directly in `hooks`, where each case has its own, that the command of a loaded hook names after a
   variable. In another directory, such as `bin`, a host can read a file for its own reasons. An
   ingest verified the lock, no host knows it, and each host has a case with one and a case without.
2. *The frame is equal.* The frame has the marketplace, the entry, the manifest, the value of `hooks`, and
   the path and the top level of each hook file. The values are raw: `hooks/own.json` and
   `./hooks/own.json` are two values. A tree with another number of plugins than one has no frame.
3. *Each hook is equal to one of the case.* A hook has its event, place, spelling, and layout, and all that
   the hook files hold for the event: each entry with each key, in each file and under each name.

Only this text is masked. `masks` in `hostverdict.py` is the one table of it, and a test holds these rows to
that function. Each key has exactly one form. A value of any other form or type is raw, and so is a key that
is not here:

| Object | Key | Form | Can be absent | Hosts |
| --- | --- | --- | --- | --- |
| marketplace | `interface.displayName` | `LINE` | no | codex |
| marketplace | `metadata.description` | `LINE` | yes | claude, copilot |
| marketplace | `name` | `NAME` | no | claude, codex, copilot |
| marketplace | `owner.name` | `LINE` | no | claude, copilot |
| entry | `description` | `LINE` | no | claude, copilot |
| entry | `name` | `PLUGIN_NAME` | no | claude, codex, copilot |
| entry | `source` | `ROOT` | no | claude, copilot |
| entry | `source.path` | `ROOT` | no | codex |
| entry | `tags` | `LINES` | yes | copilot |
| entry | `version` | `VERSION` | no | copilot |
| manifest | `author.name` | `LINE` | yes | claude, codex, copilot |
| manifest | `description` | `LINE` | no | claude, codex, copilot |
| manifest | `interface.developerName` | `LINE` | no | codex |
| manifest | `interface.displayName` | `LINE` | no | codex |
| manifest | `interface.longDescription` | `LINE` | no | codex |
| manifest | `interface.shortDescription` | `LINE` | no | codex |
| manifest | `keywords` | `LINES` | yes | claude, codex, copilot |
| manifest | `license` | `LINE` | yes | claude, codex, copilot |
| manifest | `name` | `PLUGIN_NAME` | no | claude, codex, copilot |
| manifest | `tags` | `LINES` | yes | copilot |
| manifest | `version` | `VERSION` | no | claude, codex, copilot |

**A text that stands twice.** The entry and the manifest both have `name`. On Claude both also have
`description`, and on Copilot `version`, `description`, and `tags`. A host can compare the two, so each such
text is masked only together: a tree whose entry says another thing than its manifest, or where only one of
them has the key, differs from a case that has them equal. It is `UNVERIFIED` with `HOST_FIELD`. These are
the pairs of texts in a tree that are equal in the live cases:

| Pair | Equal in the cases | Rule |
| --- | --- | --- |
| `name` of the entry and of the manifest | each one | equal, else the ingest rejects with `NAME_MISMATCH` |
| `name` of the entry and the directory of the plugin, which is the last segment of `source` or `source.path` | each one | equal, by the form `ROOT` |
| `version` of the entry and of the manifest (Copilot) | each one | equal |
| `description` of the entry and of the manifest (Claude, Copilot) | each one | equal |
| `tags` of the entry and of the manifest (Copilot) | each one that has them | equal, or in neither |
| `shortDescription`, `longDescription`, and `description` of a Codex manifest | each one that has them | not compared: three texts with three uses in one file |
| `author.name` of the manifest and `owner.name` of the marketplace, or `developerName` | each one that has both | not compared: the author of a plugin and the owner of a marketplace can be two people |

The forms are strict:

| Form | The value |
| --- | --- |
| `LINE` | a string: one line of printable characters that is not blank |
| `LINES` | a list with one or more such strings, and nothing else |
| `VERSION` | a string: three numbers with dots between them |
| `NAME` | a string that matches `[a-z0-9-]{1,64}`, which is the form of the name in each case |
| `PLUGIN_NAME` | the same, and equal to the `name` of the entry |
| `ROOT` | a string: a path whose last segment is the `name` of the entry, in that form. The path before it is raw |

`VALIDATED` takes on trust that no host decides by such a value whether it runs a hook. Each one is a label, a
text about the origin, or a text for a list or a search. No case has a name of another form, such as
`my.notes`, and a host can limit its names, so a plugin with one is `UNVERIFIED`.

In a hook entry, the text of `command` or `bash` is masked too, because the shell reads it. Raw are each
variable, as `$X`, `${X}`, or `{{x}}`, and whether the file behind it is there and can run.

`category`, `strict`, `policy`, `capabilities`, a matcher, and a timeout are raw. `homepage`, `repository`, and
`$schema` are in no case, so a plugin with one of them is `UNVERIFIED`.

**What can be validated today.** A tree with one plugin, with hooks in one of these forms, with the files
that they run, and with nothing else. It can have fewer events than the row, with each left out in every
file. The matcher of a tool event is the one of the case. A plugin with a skill, an agent, a README, or
another file is always `UNVERIFIED`, and the live cases themselves have skills. So no ordinary plugin gets
`VALIDATED` before a live case observes a skill. A test holds this table to the cases:

| Host | `hooks` in the manifest | Hook files | Events | Variables of the commands |
| --- | --- | --- | --- | --- |
| claude | `"./hooks.json"` | `hooks.json` | SessionStart | `$CLAUDE_PLUGIN_ROOT` |
| claude | `"./hooks.json"` | `hooks.json` | SessionStart, UserPromptSubmit, PreToolUse, Stop | `$CLAUDE_PLUGIN_ROOT` |
| claude | `"./hooks.json"` | `hooks.json` | Stop | `$CLAUDE_PLUGIN_ROOT` |
| claude | `"./hooks/own.json"` | `hooks/own.json` | SessionStart, UserPromptSubmit, PreToolUse, Stop | `$CLAUDE_PLUGIN_ROOT` |
| claude | none | `hooks/hooks.json` | SessionStart, PreToolUse, Stop | `$CLAUDE_PLUGIN_ROOT` |
| claude | none | `hooks/hooks.json` | SessionStart, PreToolUse, Stop | `${CLAUDE_PLUGIN_ROOT}` |
| claude | none | `hooks/hooks.json` | SessionStart, UserPromptSubmit, PreToolUse, Stop | `$CLAUDE_PLUGIN_ROOT` |
| claude | none | `hooks/hooks.json` | SessionStart, UserPromptSubmit, PreToolUse, Stop | `${CLAUDE_PLUGIN_ROOT}` |
| codex | `"./hooks/own.json"` | `hooks/hooks.json`, `hooks/own.json` | SessionStart, UserPromptSubmit, PreToolUse, Stop | `$PLUGIN_ROOT` |
| codex | `"./hooks/own.json"` | `hooks/own.json` | SessionStart, UserPromptSubmit, PreToolUse, Stop | `$PLUGIN_ROOT` |
| codex | `["./hooks.json"]` | `hooks.json` | SessionStart | `$PLUGIN_ROOT` |
| codex | `["./hooks.json"]` | `hooks.json` | SessionStart, UserPromptSubmit, PreToolUse, Stop | `$PLUGIN_ROOT` |
| codex | `["./hooks.json"]` | `hooks.json` | Stop | `$PLUGIN_ROOT` |
| codex | `["./hooks/first.hooks.json", "./hooks/second.hooks.json"]` | `hooks/first.hooks.json`, `hooks/second.hooks.json` | SessionStart, PreToolUse, SessionStart, PreToolUse, Stop | `$PLUGIN_ROOT` |
| codex | `["./hooks/hooks.json"]` | `hooks/hooks.json` | SessionStart, PreToolUse, Stop | `${PLUGIN_ROOT}` |
| codex | `["./hooks/hooks.json"]` | `hooks/hooks.json` | SessionStart, UserPromptSubmit, PreToolUse, Stop | `${PLUGIN_ROOT}` |
| codex | none | `hooks/hooks.json` | SessionStart, PreToolUse, Stop | `$PLUGIN_ROOT` |
| codex | none | `hooks/hooks.json` | SessionStart, UserPromptSubmit, PreToolUse, Stop | `$PLUGIN_ROOT` |
| copilot | `"./hooks.json"` | `hooks.json` | SessionStart, PreToolUse, Stop | `$PLUGIN_ROOT` |
| copilot | `"./hooks.json"` | `hooks.json` | SessionStart, UserPromptSubmit, PreToolUse, Stop | `$PLUGIN_ROOT` |
| copilot | `"./hooks.json"` | `hooks.json` | SessionStart, UserPromptSubmit, PreToolUse, Stop | `${PLUGIN_ROOT}` |
| copilot | `"./hooks.json"` | `hooks.json` | SessionStart, preToolUse | `$PLUGIN_ROOT` |
| copilot | `"./hooks.json"` | `hooks.json` | preToolUse, Stop | `$PLUGIN_ROOT` |
| copilot | `"./hooks.json"` | `hooks.json`, `hooks/hooks.json` | SessionStart, PreToolUse, Stop | `$PLUGIN_ROOT` |
| copilot | `"./hooks.json"` | `hooks.json`, `hooks/hooks.json` | SessionStart, PreToolUse, Stop | `${PLUGIN_ROOT}` |

The cases behind these rows also have parts that no run observes, such as a skill. A tree that lacks such a
part can be `VALIDATED`, see the limits below.

**One hook, one combination.** A host must find the file, read the event name, and start the hook for one
hook at a time. Two features that two hooks prove say nothing about a third hook that needs both. On
Copilot, `copilot-basic` runs `sessionStart`, `preToolUse`, and `Stop`. That proves the camelCase spelling
and the `Stop` event, and says nothing about `agentStop`, so a tree with that hook is `UNVERIFIED`.

**One layout.** A host decides about one hook file with the manifest and the other files in view. The
layout has what the manifest says: `NO_MANIFEST` (only Claude takes such a plugin), `NOT_NAMED` (no `hooks`
key), `ONE_PATH`, `PATH_LIST`, or `OTHER`. It also has each hook file that the host loads, and each other
file at a place where the host can look by itself:

- `LOADED`: the host loads it;
- `LEFT_OUT`: it has the format of the host, and by the rules of `discovery.py` the host does not load it;
- `FOREIGN`: it is a whole hook file in the format of another host, such as the one of Claude that a
  projection leaves in a Copilot plugin;
- `UNREADABLE`: it is any other file, so nothing says what the host makes of it.

A path that only a manifest leads to is `ELSEWHERE`.

`tests/test_hook_shapes.py` keeps the rule. It changes each value, each key, each file, the places and the
events of the hooks, and the number of plugins in the tree of each case. A second reader that shares no
code with `used_features` compares the raw files. With every case confirmed, a changed tree is `VALIDATED`
only when that reader finds a case with the same shape.

**One place, one path.** A feature for a default place stands for one path of a host. Claude and Codex have
one, `hooks/hooks.json`. Copilot has two with a legacy manifest. It takes the root `hooks.json` first, and
every live case names that one, so only the root file counts as `HOOKS_DEFAULT_PLACE` or
`HOOKS_DEFAULT_PLACE_NAMED`. The other one is `HOOKS_SECOND_PLACE`, and when a manifest names it beside a
root file, the tree also uses `HOOKS_DEFAULT_PLACE_REPLACED`. `HOOKS_MANIFEST_FILE` covers every path
that is no default place, because only the value of the manifest leads there.

These limits remain:

- `HOOKS_DEFAULT_PLACE_REPLACED` has no case on Copilot. No case has a second file beside the root file, in
  the format of Copilot or of Claude. Such a tree is `UNVERIFIED`. A projection to Copilot writes one for a
  source hook file at `hooks/hooks.json` that stays a `HOOKS` component, as in the conformance case
  `claude-edit-guard`.
- The text of a command and the content of a payload are not compared. The claim is that the host starts the
  hook, and it says nothing about what the hook does.
- The length of a masked line has no limit here, and a host can have one.
- Removal of a skill or an agent is assumed to change no hook. So a tree without the ones of the confirmed
  case can be `VALIDATED`, and no run shows that tree.
- Reserved names are not modeled. A host can keep a name of a marketplace or a plugin for itself, no case
  shows that, and names are masked.

**The current bases.** A row counts only at the basis that its case has now. `conformance/live/bases.json`
has that basis for each case on each host, and in `proves` the hook behind each expected run: its event,
its places and spelling, its layout, and a digest of its entries. `frame` has the digests of the frame. The marker of the run tells the entry, and a
run that fits no hook, or hooks of two kinds, rejects with `UNCLEAR_PROOF`. The file names no commit of
xchg, so nothing can tell that it belongs to another one: the runtime must read the table of its own
checkout, and never a fetched one.
`src/xchglive/bases.py` is its one author. When a case, or the tree that xchg writes for it, changes, a
test fails with `STALE_BASES` and names the command that writes the file again, the one for the goldens.

**The verdict.** `judge` takes what the record says of each case of the host for each binary that the
version has:

- `REGRESSED`: a row says `REGRESSED`, and its scope has a feature that the tree uses. The verdict has
  each such regression with the features in common and the version of its row. Of more rows of one case with
  the same outcome, one is kept: the one of this version, else the first in the record. When two runs differed in two ways, `other` has the second
  difference, and the features are the ones of both. A contradiction of such a row does not clear it.
- `VALIDATED`: one case that accounts for the tree, as above, is `CONFIRMED`, and no part is unproven. For
  no case of the host and no binary of the version does a withheld row or a contradiction stand, as the
  table below says, or an unstable row in a feature that the tree uses.
- `UNVERIFIED`, with each reason that holds, in this order:
  1. `NO_DRIVER`: no live run starts the host (Amp and Pi), so no reason about a run is there too;
  2. `NOT_RUN`: a case that accounts for the tree has no row for this version;
  3. `STALE_BASIS`: such a case has rows for this version, and only at another basis;
  4. `INCONCLUSIVE`: each run of such a case gave no observation;
  5. `WITHHELD`: a case of the host was to run, and the record does not count what happened;
  6. `UNSTABLE`: of two runs of a case, one matched and one differed;
  7. `CONTRADICTED`: a run of this binary had another outcome than the record, so the outcome is in doubt;
  8. `REGRESSED_ELSEWHERE`: such a case regressed, but not in a feature that the tree uses. Its row is
     not `CONFIRMED`, so it proves nothing, and it does not reject either;
  9. `UNPROVEN_FEATURES`: the tree uses a part, a feature on this host, or a hook that no case shows. The
     verdict names each one.

Reasons 5 to 7 have an item in `doubts` for each case:

| Reason | In `doubts` |
| --- | --- |
| `WITHHELD` | the case, the reason of the row, such as `NO_CONTROL`, the version of the row, and the run |
| `UNSTABLE` | the case, every feature in the scope of the row, the difference, the version of the row, and the run |
| `CONTRADICTED` | the case; `held`, which is the outcome in doubt: the one of this version, else the first one that the record has for the same binary at another version, as `CONFIRMED`, `REGRESSED`, or `UNSTABLE`, or `NONE` when it has none; and `by`, the version and the run that say otherwise. The version can be another one with the same binary |

A contradicted case is there once for each `held`. So a run of one binary that contradicts the row of another
binary at the same version gives two doubts when the verdict is about that version: one with the outcome of
the other binary, and one with `NONE` for the binary that ran.

A withheld or contradicted case, and a case that is unstable in a feature that the tree uses, count against
each tree, also when another case is confirmed. A withheld row and a contradiction have no scope, so nothing
bounds the doubt. When the contradicted case holds a regression in other features, `REGRESSED_ELSEWHERE`
comes with it, also beside a confirmed case. Each other reason of 2 to 8 is there only when no case that
accounts for the tree is confirmed. For a tree that no case accounts for, it is there when no case of the
host is confirmed.

**Which row of a case stands.** A binary can have more than one row for a case and a basis, at one version or
at more. One stands, and only the third line of this table looks at the order of two rows. The rows are the
ones of this version, and the ones of its other versions except `CONFIRMED` and `INCONCLUSIVE`:

| Rows of the case | The row that stands |
| --- | --- |
| a contradiction (`WITHHELD` with `RECORD_CONTRADICTED`) and any other row | the contradiction, with the outcome that it puts in doubt |
| a conclusive row, and a `WITHHELD` or `INCONCLUSIVE` one | the conclusive row: `CONFIRMED`, `REGRESSED`, or `UNSTABLE` |
| two `WITHHELD` rows | the newest |
| a `WITHHELD` and an `INCONCLUSIVE` row | the `WITHHELD` row |
| only `INCONCLUSIVE` rows | no row: the reason is `INCONCLUSIVE` |
| none at this version, and a `REGRESSED`, `UNSTABLE`, or `WITHHELD` one or a contradiction at another one | the row of the other version. `NOT_RUN` holds too |
| only `INCONCLUSIVE` ones at this version, and such a row at another one | the row of the other version. `INCONCLUSIVE` holds too |
| a `CONFIRMED` one at this version, and a `WITHHELD` one at another one | the `CONFIRMED` row, as inside one version |
| a `WITHHELD` one at this version, and a `CONFIRMED` one at another one | the `WITHHELD` row: the other version clears only itself |
| none or only `INCONCLUSIVE` ones at this version, and its binary `CONFIRMED` at another one | no row: a confirmed row counts only for its own version |

Two conclusive rows of one binary have one outcome, or the record rejects the second. A row at another basis stands for
nothing.

So a run without a result never changes what the record says. An `INCONCLUSIVE` row at any place in the record
leaves the verdict as it is, with one exception that changes no more than the name of a reason. For a case
without a row at the current basis, one at that basis makes `NOT_RUN` or `STALE_BASIS` an `INCONCLUSIVE`, and
for a case without any row of the version, one at another basis makes `NOT_RUN` a `STALE_BASIS`. The other
exception is the first run that shows a binary of the version: from then on, what the record says against
that binary counts, and that never makes a version `VALIDATED`.

**The record speaks of binaries.** The binaries of a version are the keys in all its rows at the current
basis of each case, whatever the case and the result. What the record says of a case for a binary counts for
each version that has it, from the row of any version. `_Local` in `hostverdict.py` names all that is about
one version only, and a type check fails for a new kind of a result that is on neither side:

- `CONFIRMED`: it proves only a version that has its row, which can be a `SAME_ARTIFACT` copy. Else one run
  would fill in other versions;
- `NOT_RUN`, `STALE_BASIS`, and `INCONCLUSIVE`: they say that this version has no result for the case.

A confirmed version does not clear a withheld row of another version of its binary, by design: the withheld
row is a try without an answer, since nothing told the host from the runner, and that version is tried again
when there is a control.

So two versions that each have one binary, the same one, and the same confirmed cases have the same type of verdict and regressions in
the same features, whatever other rows the record has at either one.

Two kinds of a row say nothing about a binary of another version. An artifact without a key proves no
sameness: a version with one can be `VALIDATED` while another one with the same file is `REGRESSED`. And a
row at another basis is about another tree or session.

A version that was published again can have rows with two binaries. Then what the record says of either one
counts. The record rejects two conclusive rows of one case with two keys at one version, and accepts them
for two cases, or when one of them has no result. One case can then have two regressions in an answer, from
two versions. A binary can also contradict the row that another binary has at the same version. Then it is in
doubt at each of its versions, and the outcome of the other binary counts only where that one is. A row of this version without a key can be of any of its binaries, so it counts for each one.

A `SAME_ARTIFACT` row counts as the outcome that it has, and is the only way for a confirmed outcome to reach
another version. Nothing fills in a version from its neighbors: between two confirmed versions, one
without a row is `NOT_RUN`.

**What the shipped cases cannot tell apart.** A host that loses only its `Stop` hooks should not affect a
plugin that uses only `SessionStart`. With the cases of today the verdict is coarser. On Claude and Codex,
`copilot-basic` has only a `Stop` hook. Without it nothing runs, so `HOOKS_MANIFEST_FILE` is in doubt, and
each plugin that uses that feature is `REGRESSED`. On Copilot, a lost event puts each spelling that the
case proves in doubt, so each plugin with an event name of that spelling is `REGRESSED`. A plugin at the
default place of Claude or Codex is `UNVERIFIED` with `REGRESSED_ELSEWHERE`, because each case for that
place has a `Stop` hook. `tests/test_live_bases.py` holds these results.

### Ask for a host version

`project` and `convert` take `--host-version HOST=X.Y.Z`. `HOST` is the host of `--to`, and the version is
one exact version: no range and no tag. It can also be the word `installed`, see below. xchg computes the projection, judges its files
against the record, and only then writes `--out`. The outcome gets a field `hosts` with one verdict, and
the findings stay as they are. `--require-validated` also rejects what the record does not verify.

| Verdict | `--host-version` | With `--require-validated` |
| --- | --- | --- |
| `VALIDATED` | exit 0, the tree is written | exit 0, the tree is written |
| `UNVERIFIED` | exit 0, the tree is written | exit 1, `HOST_UNVERIFIED`, nothing is written |
| `REGRESSED` | exit 1, `HOST_REGRESSED`, nothing is written | exit 1, `HOST_REGRESSED`, nothing is written |

Both rejections have `hosts` too, with each case and feature that regressed, or each reason and unproven
part. This is the field of a run on 2027-01-01, for the tree of `claude-default-file` without its skill:

```sh
bin/xchg convert --from claude --to codex --source ./market --out /tmp/codex --host-version codex=0.180.0
```

```json
{
  "hosts": [
    {
      "host": "codex",
      "version": "0.180.0",
      "type": "UNVERIFIED",
      "reasons": [
        "NOT_RUN"
      ],
      "unproven": [],
      "doubts": []
    }
  ]
}
```

A regression that the record holds only for an older basis of the case, as after a change of what xchg
writes for it, does not reject: a tree that only this case accounts for is `UNVERIFIED` with `STALE_BASIS`
and is written, and `--require-validated` rejects it.

Each version gives `NOT_RUN` today, because the published record has no rows yet. Amp and Pi give `NO_DRIVER`.

**The installed version.** `--host-version codex=installed` runs `codex --version` and takes the version that
it prints. Claude and Copilot have the same form. This is the only place where xchg starts a host, and only for
this word. Amp and Pi have no record, so the word gives `INVALID_HOST_VERSION` for them.

- xchg takes the first `codex` in an absolute folder of `PATH`. The command gets only these folders and starts
  in `/`, because the working directory can be the marketplace. So a relative
  folder of `PATH` and a version file there have no effect. An absolute folder of `PATH` counts, also one
  inside the marketplace.
- The command gets `PATH`, `HOME`, `TMPDIR`, and four `XDG` directories, and no other variable. So no token and
  no proxy is in its environment. It can still read the files in `HOME`, as when you start it.
- A version manager can give another version than in your project, because it does not see the files there or
  its other variables. The verdict names the version that xchg found.
- The command must end with 0 within 30 seconds, and its output must have exactly one version. All else gives
  `INSTALLED_VERSION_UNKNOWN`, and nothing is written.

The tests use scripts that print the lines under "Live runs". No test asks an installed host.

**Which record.** The workflow "Host drift" publishes the record on the branch `host-record`. With
`--host-version`, xchg gets `https://raw.githubusercontent.com/amichne/xchg/host-record/v1/record.json` and keeps
a copy in `$XDG_CACHE_HOME/xchg`, or in `~/.cache/xchg` without that variable. The request names no host, no
version, and nothing of the tree. `bases.json` always comes from the checkout. Only `xchg hosts` and a
command with `--host-version` make the request or open these files.

- The copy answers for 24 hours. For a version that it has no row of, it answers for one hour. After that xchg
  asks again, with the `ETag` of the copy, so GitHub sends the record only if it changed.
- A record never goes back. One with a lower `sequence`, or one that lost or changed a row, is not taken. The name
  of the copy has its `sequence`, so a slow command cannot put an older one over a newer one. A copy that this
  xchg cannot read, for example from a newer xchg, counts as none, and `problems` says so. An older copy
  beside it does not count as fresh, so xchg asks each time.
- The cases and their bases are the ones of the checkout. A row of a case that the checkout does not have says
  nothing, and a row at a newer basis is `STALE_BASIS`. So update xchg to get the answer of each new case.
- When the request fails, the copy counts, however old it is, and without a copy the record in the checkout. The
  request has at most 10 seconds and uses no proxy, as in the request to npm. Each later command asks again.
- For Amp and Pi there is no request, because no record has a row of them.

The outcome has a field `hostRecord` beside `hosts`:

| Field | Meaning |
| --- | --- |
| `from` | `PUBLISHED`: GitHub sent it or confirmed it for this command. `CACHE`: the copy. `BUNDLED`: the checkout |
| `sequence` | The number of the record. Each published one has a higher one |
| `checkedAt` | When it was the published one. A bundled record has none |
| `newestRun` | The newest `ranAt`, which tells how old the record is. A record without rows has none |
| `problems` | Why the record can be old: `NOT_FETCHED`, `NOT_A_RECORD`, `NOT_NEWER`, `CACHE_UNREADABLE`, or `CACHE_UNWRITABLE`, each with a message |

A problem does not change the exit status. On 2027-01-02 a run got the record from GitHub, and the next run
took the copy. A request with the `ETag` got the status 304.

**All versions.** `xchg hosts` lists each version that has a row, with each live case of the checkout for that
host. A case that the checkout does not have is not shown. `says` has the kind of each fact that the verdict takes
from the record for that case:

| `says` | Meaning |
| --- | --- |
| `CONFIRMED` | This version, or a copy with the same files, ran the hooks that the case expects |
| `REGRESSED` | The host did something else than the case expects |
| `UNSTABLE` | Of two runs, one matched and one differed |
| `CONTRADICTED` | A run disagreed with the record, so the outcome is in doubt. A `REGRESSED` or `UNSTABLE` outcome stays beside it |
| `WITHHELD` | A result does not count, because the runner or the record was in doubt |
| `INCONCLUSIVE` | No run of this version gave a result |
| `STALE_BASIS` | This version has only rows for another form of the case. If the checkout is old, update xchg |
| `NOT_RUN` | Nobody tried this case on this version |

A case can say two things. `REGRESSED`, `UNSTABLE`, `CONTRADICTED`, and `WITHHELD` are about the files of the host, so
they also come from another version with the same files. And a version that was published again has the results of
both. The list leaves out the features that a regression is about and the reason of a withheld row.

- The list says nothing about a tree. A version with `CONFIRMED` for each case is still `UNVERIFIED` for a tree
  with a skill. Only `--host-version` compares the tree with the cases.
- The list takes a copy of the record that is up to 24 hours old. So a new version can be missing, and
  `--host-version` with that version asks again after one hour.

**What it proves.** Only hooks. A skill, an agent, a command, or any other part is unproven, so a tree with
one is never `VALIDATED`. "The verdict for a host version" has the whole list.

| Code | Meaning |
| --- | --- |
| `INVALID_HOST_VERSION` | The value is not `HOST=X.Y.Z` with a known host and one exact version, or `installed` for a host with a record |
| `INSTALLED_VERSION_UNKNOWN` | For `HOST=installed`, the command of the host is not there, fails, or names no single version |
| `HOST_VERSION_MISMATCH` | The host is not the one of `--to` |
| `REPEATED_HOST_VERSION` | The option is there more than once |
| `MISSING_HOST_VERSION` | `--require-validated` is there without `--host-version` |
| `HOST_RECORD_UNAVAILABLE` | A file of the checkout is missing or invalid. The message names the file and the reason |

## Pkl as the IR contract

**Decision:** `schema/Ir.pkl` is the language-neutral IR contract. It replaces a
hand-written JSON Schema.

Pkl expresses the IR's constraints directly. Examples are identities, normalized
relative paths, closed component kinds, the discriminated source union, and unique
plugin names.

Caveat: Pkl checks constraints when it evaluates a value, not when host-language
code compiles. Generated bindings such as `pkl-gen-go` carry the *shape*: structs,
optional fields, and literal unions. Refinements such as `String(matches(...))`
become plain strings in the generated code. That leaves two ways to enforce
refinements:

1. Decode through the Pkl evaluator at runtime. This is what `pkl-go` does, and it
   needs the `pkl` binary.
2. Reimplement the checks in the native decoder. Shared fixtures keep the two
   honest. v0 does this.

`schema/Document.pkl` is the only module that reads a document for a check. It gives each object as a
`Mapping`, because a `Dynamic` has a hidden property `default` and so hides a field of that name:
an unknown field passed, and a lock lost the digest of a file named `default`.

It also refuses two things that Pkl passes over in silence, as the Python readers do:

- Bytes that are not UTF-8. Pkl puts U+FFFD in their place, so the text must give the same bytes back.
  This covers truncated and overlong sequences, surrogates, and values past U+10FFFF.
- A repeated field. The parser keeps the last one, so the value must have as many fields as the text
  states. Two spellings of one name, such as `"a"` and `"\u0061"`, count as a repeat.

Two refusals of Python have no check in Pkl: an escape for half of a surrogate pair
(`LONE_SURROGATE`), and more than 100 levels of objects and arrays, or 105 in an IR file
(`NESTING_TOO_DEEP`). Pkl's own parser stops at a deeper level.

`test_schema_checks.py` holds every other module below `schema/` to these rules:

- It imports only modules of `schema/` and `pkl:semver`, without an alias. Its text has no `read(`, no
  `Dynamic`, no `Parser`, and no local class.
- A module that imports `Document.pkl` or another check is a check. Its one output is a function of
  `Document.input()`. It needs valid documents and a Python reader in the test. Each kind of object
  in those documents gets each name in `NAMES` as one more key, and Pkl and Python must both refuse it.
- A property that can hold an object without a class, such as a `Mapping` or `Any`, needs a document
  with the key `default` there, and the check must give that key back. The test finds these
  properties with `pkl:reflect`.

The test does not see a class that no valid document uses. Nor does it see an untyped `new { … }`, which
Pkl makes a `Dynamic`.

Pkl is less suited to the ingestion and projection logic itself. That logic walks
files, rewrites bytes, merges hook documents, and works in both directions. It
stays in code.

## Provenance

xchg projects every file, then digests the final bytes into the lock, in one pass.
Three rules define the lock:

- **Each file has a digest.** A component-level lock depends on what
  the target registers. Codex does not register Claude agents, so re-ingesting a
  Codex projection finds fewer components than the IR that produced it. Per-file
  digests are host-neutral, name the exact file that drifted, and catch added files.
- **Executable bits are locked.** Git preserves them, and a script that loses its
  bit breaks as surely as one whose bytes change.
- **Provenance is input.** `sourceDigest` and `generatedAt` come from the IR,
  stated by the producer. xchg reads no clock and no Git state, so identical
  inputs give identical locks.

Ingest verifies a lock whenever one is present. A stale lock fails loudly rather
than passing on provenance that no longer describes the tree. To re-ingest an
edited tree on purpose, delete its lock.

## Gaps in v0

- **Hosts.** Claude, Codex, Copilot, Amp, and Pi are covered. Decision
  (2026-11-30): xchg generates entrypoints from the IR, and Slopsentral
  supplies only policy through extensions. Pi's hook runtime (`adapter.ts`,
  `controls.ts`) manages Slopsentral's private Python runtime and settings. It stays
  a Slopsentral file that the IR names. xchg generates the entrypoint that
  loads it.
- **Pi conventions (unverified natively).** Taken from Slopsentral's `Pi.pkl`:
  - The tree is `.pi/<marketplace>`. It holds a `{name, plugins: [{name, path}]}`
    catalog and an aggregate `<marketplace>-pi` package that lists every plugin's
    resources. Each skill name appears once.
  - Each plugin is a `<marketplace>-pi-<plugin>` package with `keywords:
    ["pi-package", ...]` and a `pi` block of skills, prompts, and extensions.
  - Agents become `prompts/<marketplace>-<agent>.md` with only a `description`, and the last line
    `$ARGUMENTS`. Commands are registered as prompts unchanged.
    [Agent profiles of Pi](#agent-profiles-of-pi) has the runs for both, and the escape.
  - The description is the text that a YAML reader gives for the key. `yamltext.py` reads a
    plain, single-quoted, or double-quoted value, on one line or wrapped, and a block scalar
    (`|` or `>`). The value can start on the line of the key or below it. A comment is no
    part of the text. The prompt states the text in double quotes on one line,
    with `\u` escapes for the characters that end a line in YAML 1.1 or that YAML refuses raw.
  - A value on one line for which YAML has no text goes to the prompt as the line stands. YAML
    refuses `Use when: files change`, `[Beta] Find files`, `'tis a file`, and `@scout finds files`.
    It reads `true`, `1.5`, `2027-01-01`, and `[Find files]` as another type. In
    `'It's a file'` the outer quotes go. A comment stays in a line that YAML refuses and after a
    list or a mapping in brackets.
  - An agent without a description gets its name in the prompt, with a `DERIVED` finding. So does
    one whose description is null or empty: no value, `~`, `null`, `""`, or a block scalar without
    text.
  - These descriptions also get the name of the agent, and a `DERIVED` finding with the reason:
    - A value that starts with a tag (`!`) other than `!!str`, or with two marks, such as an anchor (`&a`) and a
      tag. The text after one anchor, or after `!!str`, is read. Also an alias (`*a`) when a line
      above has its anchor. Readers differ on another tag, and the line is not the text.
    - A list, a mapping, or a tag or an anchor below the key, and a list in brackets that wraps.
    - A value on more lines that YAML refuses: text with a colon and a space, text below a comment
      or below the end of a string, a string that does not end, and an unknown escape. The first
      line is not the whole value.
    - A string or a text that goes on at the left edge, or after a tab at the start of a line.
      YAML 1.2 refuses it, and some readers accept it.
    - A block scalar with a line that is not as deep as its text, or with a deeper blank line
      above the text.
    - Half of a surrogate pair (`"\ud83d"`), which UTF-8 cannot hold.
    - A value, or a line above it, with a character that ends a line in YAML 1.1 only.
    - A description below a quote or a bracket that no line closes before it, or below `...`.
      `yamlspan.py` follows each value above to its end, so one that wraps and ends is no
      obstacle.
    - A description above a line that can state the key again: an explicit key (`?`), an alias,
      a string with an escape, or this key or a quoted key after a tag or an anchor. Of two plain
      `description` lines, the last one counts.
    - A file without a plain `description` line in which another line can hide the key: one of
      the lines above, a merge (`<<`), or a mapping in braces.
  - When xchg cannot tell where the frontmatter ends, the prompt has the whole agent file below
    the name, and the same finding. This is so without a closing `---`, with text after the
    dashes of the first or the closing line, and with a space after the first `---`. Spaces
    after the closing one are no obstacle.
  - With `extensions.pi.entrypoint.runtime`, `native.ts` calls that module's
    `register` with Slopsentral's adapter JSON. Only `SessionStart`,
    `UserPromptSubmit`, and `Stop` command hooks at `hooks/<name>.hooks.json`
    register. Matchers are reported as `DROPPED`, and timeouts default to 30.
  - Without a runtime, the package has the
    [extension of xchg](#hooks-and-instructions-in-a-pi-package).
  - The API import, `@earendil-works/pi-coding-agent`, is copied from Slopsentral.
  - Slopsentral-only details stay in Slopsentral and arrive through
    `extensions.pi.package` or a Pi-specific IR: `engines`, the empty root
    `AGENTS.md`, `native-inventory.json`, and the filter that drops `-context`
    hooks. The lock covers what `native-inventory.json` did.
- **Amp conventions (unverified natively).** Taken from Slopsentral's `harness/amp`
  branch:
  - The catalog is `{name, plugins: [{name, path}]}`.
  - Each bundle has a `package.json` with `type: module` and an `index.js`.
  - `index.js` registers every skill and returns every instruction as hidden
    `agent.start` context. It uses Slopsentral's template text exactly.
  - The optional `extensions.amp.entrypoint.skillResultGuidance` adds Slopsentral's
    text to scripted skill loads.
  - The optional `extensions.amp.entrypoint.instructionLoader` names a module inside
    the plugin that exports `loadInstructions(baseUrl, paths)`. `index.js` imports it
    and uses the blocks it returns in place of reading each instruction file. The
    path must name a plugin file, or projection rejects with `INVALID_EXTENSION`.
  - Ingest accepts only an `index.js` that xchg would generate; otherwise it
    rejects with `UNSUPPORTED_ENTRYPOINT`.
  - Slopsentral's `capabilities.json` is Slopsentral's own declaration. It arrives
    as a composed file, not as xchg output.
- **Invocation policy (unverified natively).** No native host has loaded a projected
  policy in a test here. For Amp and Pi, it is also unverified that the host reads
  `disable-model-invocation` and `user-invocable` from the frontmatter at all. The
  policy covers skills only; the invocation of commands and agents is not modeled.
- **Preloaded skills (unverified natively).** No host has loaded a projected list in a test here.
  [Preloaded skills](#preloaded-skills) has the documentation that each slot comes from and the
  limits.
- **Governed actions.** xchg carries them and enforces nothing. No hook here reads
  `skill.json`, and no native host has loaded a skill directory that holds one. A tool that
  already uses the name `skill.json` for another format conflicts: ingest rejects the file.
- **Hook semantics.** Between Claude, Codex, and Copilot a projection writes the
  target's names; see [Projected hook files](#projected-hook-files). So does one from or to Pi,
  except with a runtime of the producer. There, and for Amp, a
  copied hook file keeps its event names and matchers without validation. The `${PLUGIN_ROOT}`
  variable for Codex and Copilot is taken from Slopsentral's current output.
- **Claude custom paths.** Custom `commands`, `agents`, and `skills` paths, and
  inline `hooks` objects, are kept only as extensions. A custom `skills`
  path is carried unread by a Claude-to-Claude projection.
- **Codex agents.** An `agents/*.toml` file in a Codex tree is copied, and ingest gives no `AGENT` component for it.
- **Copilot conventions.** All of the following are taken from Slopsentral's published
  `.github/plugin` tree. Runs of Copilot CLI cover only the places of
  [hook files](#default-places-of-hook-files) and [agents](#agents-that-copilot-registers):
  - `plugin.json` sits at the plugin root.
  - A projected catalog uses bare sources under `metadata.pluginRoot`.
  - Each plugin registers one skills directory and one `hooks.json`
    (`{"version": 1, "hooks": {Event: [{"type": "command", "bash", "matcher", "timeoutSec"}]}}`).
  - Commands are not registered.
  - An agent file of another host gets the header that
    [Facts of an agent](#facts-of-an-agent) describes.

- **Hook translation for Amp, and for Pi with a runtime of the producer.** `hookformat.py` converts the
  shape of a file. Only command hooks cross between the Claude and Copilot formats. The core
  fields are the command, matcher, and timeout. Anything else, such as Codex
  `statusMessage` or Copilot `powershell`, is reported as `DROPPED`.
- **Formatting.** Round trips are equal as JSON, not byte for byte.
- **Instructions.** `INSTRUCTION` is an IR kind. Claude, Codex, and Copilot have no
  native instruction registration, so they report it as `REFERENCE_ONLY`.
  Slopsentral delivers instructions on those hosts through its own hooks and
  `AGENTS.md` adapter, which stay Slopsentral policy. Amp and Pi register them.
- **Remote sources.** They are carried but never fetched. A cross-host remote
  source is omitted, even when the target could express an equivalent Git source.

## Next slices

1. **Git source mapping.** Map Claude `github` and `url` sources to their Codex
   equivalents where one exists.
2. **Go port.** Generate structs from `Ir.pkl` with `pkl-gen-go`. Port `jsonvalue`,
   `ir`, the hosts, and `publish`, in that order. Run the same `conformance/`
   directory. `golang.org/x/sys/unix` exposes the exclusive rename calls on Darwin
   and Linux. The port is done when the Go binary passes every case and the Python
   tree can be deleted.

The Go port stays cheap because the contract does not live in Python. It lives in
`schema/Ir.pkl`, `conformance/`, and the CLI's JSON outcomes.
