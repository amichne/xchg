# Repository instructions

xchg converts agent plugin marketplaces through a host-neutral IR. Python is
the reference implementation. A Go port is planned, so keep the contract outside
Python.

## Always

- `schema/Ir.pkl` and `conformance/` are the contract. A change to IR shape or
  host behavior updates them in the same change as the code.
- Report losses as findings. A projection never drops a value silently.
- A projection never makes a target host run a hook, command or agent that the
  origin host did not load. When xchg cannot say what a host does with a value,
  reject with a named code.
- One module answers each question about a host. `src/xchg/discovery.py` says
  where a host finds components and which manifest values replace a default
  place. A rule for one host's manifest never reads another host's manifest.
- Keep the runtime on the standard library. Development tools live in the `dev`
  dependency group.
- Goldens change only through `XCHG_UPDATE_GOLDENS=1` and a reviewed diff.
- A claim about what a host loads or runs comes from a run of the host's own
  binary at an exact version. `docs/evaluation.md` gives the version and the
  date, and marks each claim that rests only on a vendor page.

## Where things are

| To | Use |
| --- | --- |
| Convert a marketplace | `bin/xchg convert --from HOST --to HOST --source DIR --out NEW_DIR` |
| Add or read a conformance case | `conformance/cases/<name>/`: `case.json`, `input/`, `expected/` |
| Change what one host reads or writes | `src/xchg/hosts/<host>.py` |
| Change the IR shape | `src/xchg/ir.py` and `schema/Ir.pkl`, with `SCHEMA_VERSION` |
| Run the conversions on the real host binaries | `bin/live`, see "Live runs" in `docs/evaluation.md` |

## Before handoff

Run `bin/check`. It needs `uv`, and Pkl 0.32 or later on `PATH` or in
`PKL_BIN`. Run one test with `uv run pytest -k NAME`. Report format, lint, type
checking, and tests as passed, failed, skipped, or not run.
