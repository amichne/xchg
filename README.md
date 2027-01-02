# xchg

xchg converts a plugin marketplace for one coding agent into a marketplace for another.
It works between Claude Code, Codex, GitHub Copilot, Amp, and Pi.
It tells you about each part that the other agent cannot use.

## What you need

- [uv](https://docs.astral.sh/uv/) 0.12.9 or later. uv supplies Python.
- A checkout of this repository. xchg has no separate installer.
- A marketplace directory that one of the five hosts can already use.

## Convert a marketplace

```sh
bin/xchg check   --from claude --source ./market
bin/xchg convert --from claude --to codex --source ./market --out ./market-codex
```

1. Run `check` first. It reads the marketplace, changes nothing, and names the first problem.
2. Run `convert` with an `--out` directory that does not exist yet and is outside the source.
3. Read `findings` in the output. Each finding is something that the new host does differently.
4. Install the result in the new host and try it there.

`convert` writes the complete marketplace or writes nothing. It never changes the source and
never replaces a directory. The result looks like this:

```json
{"type": "PROJECTED", "from": "claude", "to": "codex", "plugins": 2, "files": 12,
 "out": "/work/market-codex", "findings": [
   {"plugin": "remote", "code": "OMITTED", "subject": "source",
    "detail": "A claude remote source has no Codex equivalent"}]}
```

The host names are `claude`, `codex`, `copilot`, `amp`, and `pi`.

## What the new host gets

| Part | Claude | Codex | Copilot | Amp | Pi |
| --- | --- | --- | --- | --- | --- |
| Skills | Yes | Yes | Yes | Yes | Yes |
| Agents | Yes | Files that you install | Yes | Files only | Prompts, and child profiles for agents with a tool limit |
| Hooks | Yes | Yes | Yes | No | Yes |
| MCP servers | Yes | Yes | Yes | Files only | Yes, except servers that use SSE or put a variable into a text |
| Commands | Yes | Files only | Files only | Files only | Prompts |
| Plugins in another repository | Only from Claude | Only from Codex | Only from Copilot | No | No |

"Files only" means that xchg copies the files and the host does not load them.
[What changes in a conversion](docs/conversion.md) explains each row.

## What to watch for

- **A tool limit can disappear.** Codex and Amp get no tool limit for an agent, so an agent that
  could only read files can use every tool there. Look for `DROPPED` findings about an agent.
- **A guard can stop working.** A hook that protects files does not run on Amp. On Pi it runs in the
  session, and [some children of `pi-subagents`](docs/conversion.md#hooks) run without it.
- **A broken hook can stop your work on Copilot and Pi.** When a hook before a tool call exits with
  status 1 or its command is missing, they refuse the tool call. Claude Code and Codex permit it.
- **An MCP server can start in another directory on Codex.** A server that is a file of a Claude plugin
  starts in the plugin there, and not where you work. Look for `REWRITTEN` findings about the server.
- **A slow guard can let a tool call pass.** When a hook before a tool call takes longer than its timeout,
  Claude Code, Codex, and Copilot run the tool. Pi refuses it.
- **Codex agents need one more step.** Copy the converted `agents/*.toml` files to
  `~/.codex/agents/`, or to `.codex/agents/` in a trusted project.
- **Edit the source, then convert again.** An edit in a converted tree makes the next
  `verify` or conversion from that tree fail with `LOCK_MISMATCH`.
- **A conversion does not test the host.** Only a session in the new host shows that it finds
  and uses each part. You can [ask what earlier runs prove](docs/conversion.md#ask-about-one-version-of-the-host)
  about one version of the host.

## Keep a converted marketplace correct

Commit `xchg-lock.json` with the converted tree. Then run this in CI:

```sh
bin/xchg verify --from codex --source ./market-codex
```

`verify` fails when a file of a plugin was added, removed, or changed after the conversion.
For Pi it can also fail after an update of xchg, with `PI_RUNTIME_CHANGED`. Then convert again from the source.

### Convert in GitHub Actions

This repository is also an action. It runs `convert`, and the step fails when xchg refuses:

```yaml
- uses: actions/checkout@v7
- id: xchg
  uses: amichne/xchg@COMMIT
  with:
    from: claude
    to: codex
    source: market
    out: market-codex
    host-version: codex=0.180.0
- run: jq --exit-status '.findings == []' "$OUTCOME"
  env:
    OUTCOME: ${{ steps.xchg.outputs.outcome }}
```

- Write the full hash of a commit of xchg for `COMMIT`. xchg has no releases.
- `host-version` is optional, and it [asks the published record](docs/conversion.md#ask-about-one-version-of-the-host).
  So the step can fail later, without a change of yours, when a live run finds that the version lost a hook.
  The action keeps the last record in the cache of your repository, as `xchg-host-record-*`.
- With `require-validated: true`, the step also fails unless live runs validate the result for that version. No
  version has such a run yet, so this always fails today.
- The last step is optional too. It fails on each finding.
- The action puts uv 0.14.0 on the `PATH` of the later steps and sets `UV_PYTHON_INSTALL_DIR`. It runs on Linux runners; no check covers others.

## When xchg refuses

xchg refuses an input when it would have to guess. It prints a JSON object on stderr, exits with status 1,
and writes nothing:

```json
{"type": "REJECTED", "code": "UNKNOWN_PRELOAD", "message": "..."}
```

The message names the problem. [Fix a refused marketplace](docs/conversion.md#fix-a-refused-marketplace) lists
the usual causes. Wrong command arguments exit with status 2.

## Generate a marketplace from your own source

If your build creates the plugins, give xchg one JSON description and get a tree for each host.
[Generate from a description](docs/producers.md) shows the format.

To change xchg itself, start with [AGENTS.md](AGENTS.md).
