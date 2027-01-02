# Repository instructions

xchg converts agent plugin marketplaces through a host-neutral IR. Python is
the reference implementation. A Go port is planned, so keep the contract outside
Python.

## Always

- `schema/Ir.pkl` and `conformance/` are the contract. A change to IR shape or
  host behavior updates them in the same change as the code.
- Report losses as findings. A projection never drops a value silently.
- A projection must not make a target host run a hook, command or agent that
  the origin host did not load. Reject instead, as `STORED_HOOKS` does. Two
  exceptions exist, each with a `DERIVED` finding: a stored agent or command
  that Claude loads by location, and events of a Claude hook file that the
  catalog entry replaces. Do not add another. When xchg cannot say what a host
  does with a value, reject new cases with a named code.
- One module answers each question about a host. `src/xchg/discovery.py` says
  where a host finds components and which manifest values replace a default
  place; `agentlist.py` and `claudehooks.py` read Claude's `agents` and `hooks`
  values for it. A rule for one host's manifest never reads another host's
  manifest.
- Keep the runtime on the standard library. Development tools live in the `dev`
  dependency group.
- Goldens change only through `XCHG_UPDATE_GOLDENS=1 uv run pytest -k golden` and a
  reviewed diff.
- A new claim about what a host loads or runs comes from a run of the host's
  own binary at an exact version. Record the version and the date in
  `docs/evaluation.md`, and mark each claim that no run covers as unverified,
  with its source.

## Where things are

| To | Use |
| --- | --- |
| Say what a user must know | `README.md`, `docs/conversion.md` and `docs/producers.md`. They state what a user does and what changes for them. Mechanisms, runs and gaps go to `docs/evaluation.md` |
| Convert a marketplace | `bin/xchg convert --from HOST --to HOST --source DIR --out NEW_DIR` |
| Add or read a conformance case | `conformance/cases/<name>/`: `case.json`, `input/`, `market.ir.json` if the case starts from IR, `expected/` unless it only rejects |
| Change what one host reads or writes | `src/xchg/hosts/<host>.py` |
| Change the IR shape | `src/xchg/ir.py` with `SCHEMA_VERSION`, and `schema/Ir.pkl` with `schemaVersion` |
| Change the record of what ran on a host | `src/xchg/hostrecord.py` and `hostrecordjson.py` with `SCHEMA_VERSION`, `schema/HostRecord.pkl` with `schemaVersion`, and `conformance/host-record/` |
| Run the conversions on the real host binaries | `bin/live`, see "Live runs" in `docs/evaluation.md` |
| Record which host versions a live case validated | `bin/drift choose`, `run`, and `publish`, see "New versions of a host" in `docs/evaluation.md` |

## Before handoff

Run `bin/check`. It needs `uv` 0.12.9 or later, and Pkl 0.32 or later on
`PATH` or in `PKL_BIN`. One test needs Go and is skipped without it; CI always
runs it. CI runs `bin/check` on each exact Python in
`.github/workflows/ci.yml`. To do the same, set
`UV_PYTHON_PREFERENCE=only-managed` and `UV_PYTHON=<version>`.

Run one test with `uv run pytest -k NAME`. Report format, lint, type checking,
and tests as passed, failed, skipped, or not run.
