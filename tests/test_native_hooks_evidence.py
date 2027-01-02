"""What the hook files show: each native name at its place, and the table in docs/evaluation.md."""

from __future__ import annotations

import ast
import json
import re
from collections import Counter
from contextlib import suppress
from datetime import date
from enum import StrEnum
from itertools import takewhile
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import pytest
from support import ROOT, case_spec

from xchg.hookbinding import (
    Command,
    Event,
    EverySource,
    Extent,
    OnlySources,
    Payload,
    PreTool,
    PromptSubmit,
    Scope,
    SessionStart,
    Stop,
    Tool,
    in_order,
)
from xchg.hookformat import Format
from xchg.jsonvalue import Rejected, array, load, obj
from xchg.nativehooks import (
    CitedRow,
    CoverageDiffers,
    CoverageNotStated,
    Documentation,
    Field,
    FileEvidence,
    HookHost,
    ListForm,
    MissingRows,
    NameTable,
    OfTool,
    Rendered,
    RepeatedCommand,
    Repository,
    SplitEvent,
    Unmodeled,
    Variable,
    cited_names,
    cited_rows,
    differences,
    names,
    parse,
    render,
    row_of,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from xchg.hookbinding import Binding
    from xchg.jsonvalue import Json, JsonObject
    from xchg.nativehooks import Difference, Entry, Meaning, NameRow, Rewrite

CASES = ROOT / "conformance/cases"
TOTALS = "| Host | Entries | Bindings | Unmodeled |\n| --- | --- | --- | --- |\n"
HEADER = "| File | Entries | Bindings | Unmodeled |\n| --- | --- | --- | --- |\n"


class Suffix(StrEnum):
    """A file that can be evidence, by its suffix. Another suffix is not a member."""

    HOOK_FILE = ".json"
    GENERATOR = ".py"


def shows(table: NameTable, host: HookHost, name: str | None, source: str, text: str) -> bool:
    """Whether a cited file states a native name. None is an entry without a matcher."""
    match Suffix(PurePosixPath(source).suffix):
        case Suffix.HOOK_FILE:
            return hook_file_shows(table, host, name, obj(load(text.encode(), source), source))
        case Suffix.GENERATOR:
            constants = (
                node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Constant)
            )
            return name in {node.value for node in constants if isinstance(node.value, str)}


def hook_file_shows(table: NameTable, host: HookHost, name: str | None, raw: JsonObject) -> bool:
    hooks = {event: groups(items) for event, items in obj(raw.get("hooks"), "hooks").items()}
    runs = [run for entries in hooks.values() for entry in entries for run in started(entry, host)]
    match table:
        case NameTable.ROOTS:
            variable = re.compile(rf"\$\{{{name}\}}|\${name}(?![A-Za-z0-9_])")
            stated = [run[field] for run in runs for field in ("command", "bash") if field in run]
            return any(isinstance(text, str) and variable.search(text) for text in stated)
        case NameTable.EVENTS:
            return any(event == name and entries for event, entries in hooks.items())
        case NameTable.TOOLS:
            return name in matchers(hooks, host, Event.PRE_TOOL)
        case NameTable.SOURCES:
            return name in matchers(hooks, host, Event.SESSION_START)
        case NameTable.STATUS:
            return any(field == name for run in runs for field in run)


def groups(items: Json) -> list[JsonObject]:
    return [obj(item, "entry") for item in array(items, "entries")]


def started(entry: JsonObject, host: HookHost) -> list[JsonObject]:
    """The hooks that an entry starts."""
    match names(host).form:
        case Format.CLAUDE:
            return groups(entry.get("hooks"))
        case Format.COPILOT:
            return [entry]


def matchers(hooks: dict[str, list[JsonObject]], host: HookHost, event: Event) -> list[Json]:
    """The matcher of each entry of an event, or None for an entry without one."""
    native = {row.native for row, _ in names(host).rows() if row.meaning is event}
    entries = [entry for key, listed in hooks.items() if key in native for entry in listed]
    assert all(entry.get("matcher", "") is not None for entry in entries), "a null matcher"
    return [entry.get("matcher") for entry in entries]


TODAY = date(2026, 12, 31)
"""The latest day on which a row can be retrieved. Whoever retrieves one later raises it."""


def pages(host: HookHost) -> tuple[str, ...]:
    """Where a host's vendor publishes its documentation: a site, or a repository of the vendor.

    `raw.githubusercontent.com` serves the files of anyone, so its repositories are listed.
    """
    match host:
        case HookHost.CLAUDE:
            return ("https://code.claude.com/docs/",)
        case HookHost.CODEX:
            return ("https://learn.chatgpt.com/docs/", "https://developers.openai.com/")
        case HookHost.COPILOT:
            return (
                "https://raw.githubusercontent.com/github/docs/",
                "https://raw.githubusercontent.com/github/copilot-cli/",
            )


def quoted(name: str, quotation: str) -> bool:
    """Whether a quotation holds a name as a whole token.

    No character beside it can belong to a longer name or matcher. The empty matcher is `""`.
    """
    part = r"[\w|^$.*()\[\]\\-]"
    token = re.escape(name or '""')
    return re.search(f"(?<!{part}){token}(?!{part})", quotation) is not None


def plain(url: str) -> bool:
    """Whether a URL names its page as it is written.

    A client resolves a dot segment, also one with `%2e`, and can so reach another repository.
    No page that a row cites needs percent-encoding, so none is legal on any host.
    """
    return ".." not in url and "%" not in url


def documents(host: HookHost, name: str | None, evidence: Documentation) -> bool:
    """Whether a quotation can be evidence of a name. No page states an absent matcher as one."""
    return (
        name is not None
        and evidence.url.startswith(pages(host))
        and plain(evidence.url)
        and quoted(name, evidence.quotation)
        and evidence.retrieved <= TODAY
    )


def check_file(table: NameTable, row: CitedRow, cited: FileEvidence) -> bool:
    """Whether the cited file is here. When it is, it must be an input that states the name."""
    match cited.repository:
        case Repository.XCHG:
            conformance, cases, case, tree, *_ = cited.source.split("/")
            assert (conformance, cases, tree) == ("conformance", "cases", "input"), cited
            assert case_spec(ROOT / conformance / cases / case)[0] == row.host, cited
            text = (ROOT / cited.source).read_text()
            assert shows(table, row.host, row.name.native, cited.source, text), row
            if (event := row.name.event) is not None:
                assert shows(NameTable.EVENTS, row.host, event, cited.source, text), cited
            return True
        case Repository.SLOPSENTRAL | Repository.KAST:
            return False


def test_every_row_has_evidence_as_far_as_this_repository_can_check() -> None:
    """A projection passes event names through, so a golden proves no name of its host."""
    path = ROOT / "conformance/hooks/native-names.json"
    opened = 0
    for table, rows in cited_rows(load(path.read_bytes(), path.name), path.name).items():
        for row in rows:
            match row.evidence:
                case FileEvidence():
                    opened += check_file(table, row, row.evidence)
                case Documentation():
                    assert documents(row.host, row.name.native, row.evidence), row
    assert opened


def test_the_page_of_a_variable_quotes_its_whole_name() -> None:
    """A page can write a variable with its `$`, and a family with a placeholder after it."""
    path = ROOT / "conformance/hooks/native-names.json"
    for row in cited_names(load(path.read_bytes(), path.name), path.name).environment:
        cited, spelling = row.evidence, row.variable.spelling
        whole = "(?![A-Za-z0-9_])"
        ends = {Extent.NAME: whole, Extent.PREFIX: "<", Extent.TEMPLATE: whole}
        after = ends[row.variable.extent]
        assert cited.url.startswith(pages(row.host)), row
        assert plain(cited.url), row
        assert cited.retrieved <= TODAY, row
        assert re.search(f"(?<![A-Za-z0-9_]){re.escape(spelling)}{after}", cited.quotation), row


FORMS = {
    ListForm.BAR: ("is a regex string", "startup|resume|clear|compact|fork"),
    ListForm.BAR_OR_COMMA: ("separated by `\\|` or `,` with optional surrounding whitespace",),
}
"""The words of the quotations that state each form of a list."""


def test_the_pages_of_a_list_state_its_form() -> None:
    path = ROOT / "conformance/hooks/native-names.json"
    for listed in cited_names(load(path.read_bytes(), path.name), path.name).source_lists:
        for cited in listed.evidence:
            assert cited.url.startswith(pages(listed.host)), cited
            assert plain(cited.url), cited
            assert cited.retrieved <= TODAY, cited
        for words in FORMS[listed.form]:
            assert any(words in cited.quotation for cited in listed.evidence), listed


SCOPED = {
    Scope.EVERY_HOOK: r"your script|[Cc]ommand hooks",
    Scope.PLUGIN_HOOKS: r"[Pp]lugin(?:'s)? hook",
    Scope.SESSION_START: r"SessionStart hooks",
    Scope.TOOL_CONTEXT: r"events with a tool-use context",
    Scope.REMOTE_WEB: r"in remote web environments",
    Scope.REMOTE_CONTROL: r"has an active Remote Control connection",
    Scope.CLOUD_AGENT: r"in the sandbox|the job",
}
"""The words of a quotation that state each scope."""


def test_the_quotation_of_a_variable_states_its_scope() -> None:
    path = ROOT / "conformance/hooks/native-names.json"
    for row in cited_names(load(path.read_bytes(), path.name), path.name).environment:
        quotation, scope = row.evidence.quotation, row.variable.scope
        assert re.search(SCOPED[scope], quotation), row
        assert scope is Scope.PLUGIN_HOOKS or not re.search(SCOPED[Scope.PLUGIN_HOOKS], quotation)


def page(quotation: str, url: str = "https://code.claude.com/docs/en/hooks.md") -> Documentation:
    return Documentation(url, quotation, TODAY)


HOOKS_REFERENCE = "https://raw.githubusercontent.com/github/docs/main/hooks.md"
DOCUMENTED = [
    (HookHost.CLAUDE, "Stop", page("| `Stop` | When Claude finishes responding |")),
    (HookHost.CLAUDE, "Edit|Write", page("* `Edit|Write` and `Edit, Write` each match")),
    (HookHost.CLAUDE, "", page('| `"*"`, `""`, or omitted | Match all')),
    (HookHost.CLAUDE, "CLAUDE_PLUGIN_ROOT", page("such as ${CLAUDE_PLUGIN_ROOT}")),
    (HookHost.CODEX, "Bash", page("Match as `Bash`.", "https://learn.chatgpt.com/docs/hooks.md")),
    (HookHost.COPILOT, "Stop", page("### `agentStop` / `Stop`", HOOKS_REFERENCE)),
]
NOT_DOCUMENTED = [
    (HookHost.CLAUDE, None, page("or omitted")),
    (HookHost.CLAUDE, "Stop", page("| `SubagentStop` | When a subagent finishes |")),
    (HookHost.CLAUDE, "Stop", page("| `StopFailure` | When the turn ends |")),
    (HookHost.CLAUDE, "Edit", page("* `Edit|Write` matches either tool")),
    (HookHost.CLAUDE, "Edit|Write", page("| `Edit\\|Write` |")),
    (HookHost.CLAUDE, "Bash", page("`^Bash$` and `Bash.*` and `Bash(npm test)`")),
    (HookHost.CLAUDE, "*", page("`**`")),
    (HookHost.CLAUDE, "", page("nothing here")),
    (HookHost.CLAUDE, "PLUGIN_ROOT", page("${CLAUDE_PLUGIN_ROOT}")),
    (HookHost.CLAUDE, "Stop", page("`Stop`", "https://code.claude.com.example.org/docs/")),
    (HookHost.CLAUDE, "Stop", page("`Stop`", "https://learn.chatgpt.com/docs/hooks.md")),
    (HookHost.COPILOT, "Stop", page("`Stop`", "https://raw.githubusercontent.com/other/docs/")),
    (HookHost.COPILOT, "Stop", page("`Stop`", f"{HOOKS_REFERENCE}/../../../other/a.md")),
    *(
        (HookHost.COPILOT, "Stop", page("`Stop`", f"{HOOKS_REFERENCE}/{path}"))
        for path in ("%2e%2e/%2e%2e/%2E%2E/other/a.md", ".%2e/a.md", "%2e/a.md", "a%2Fb.md")
    ),
    (HookHost.CLAUDE, "Stop", page("`Stop`", "https://code.claude.com/docs/%2e%2e/a.md")),
    (
        HookHost.CLAUDE,
        "Stop",
        Documentation("https://code.claude.com/docs/en/hooks.md", "`Stop`", date(2027, 1, 1)),
    ),
]


@pytest.mark.parametrize(("host", "name", "evidence"), DOCUMENTED)
def test_a_vendor_page_that_quotes_the_whole_name_is_evidence(
    host: HookHost, name: str | None, evidence: Documentation
) -> None:
    assert documents(host, name, evidence)


@pytest.mark.parametrize(("host", "name", "evidence"), NOT_DOCUMENTED)
def test_another_page_name_or_day_is_no_evidence(
    host: HookHost, name: str | None, evidence: Documentation
) -> None:
    assert not documents(host, name, evidence)


def grouped(
    event: str, command: str = "true", *, matcher: str = "x", field: str = "timeout"
) -> str:
    """A Codex file with one entry."""
    run = {"type": "command", "command": command, field: 1}
    return json.dumps({"hooks": {event: [{"matcher": matcher, "hooks": [run]}]}})


def flat(event: str, **fields: str) -> str:
    """A Copilot file with one entry."""
    return json.dumps({"version": 1, "hooks": {event: [{"type": "command", **fields}]}})


CODEX, COPILOT = HookHost.CODEX, HookHost.COPILOT
EVIDENCE = [
    (NameTable.EVENTS, CODEX, "Stop", "a.json", grouped("Stop")),
    (NameTable.EVENTS, COPILOT, "preToolUse", "a.json", flat("preToolUse")),
    (NameTable.TOOLS, CODEX, "Edit|Write", "a.json", grouped("PreToolUse", matcher="Edit|Write")),
    (NameTable.TOOLS, COPILOT, "bash", "a.json", flat("preToolUse", matcher="bash")),
    (NameTable.SOURCES, CODEX, "startup", "a.json", grouped("SessionStart", matcher="startup")),
    (NameTable.SOURCES, COPILOT, None, "a.json", flat("sessionStart")),
    (NameTable.ROOTS, CODEX, "PLUGIN_ROOT", "a.json", grouped("Stop", '"$PLUGIN_ROOT/a"')),
    (
        NameTable.ROOTS,
        COPILOT,
        "PLUGIN_ROOT",
        "a.json",
        flat("preToolUse", bash="${PLUGIN_ROOT}/a"),
    ),
    (NameTable.STATUS, CODEX, "statusMessage", "a.json", grouped("Stop", field="statusMessage")),
    (
        NameTable.STATUS,
        CODEX,
        "statusMessage",
        "a.py",
        "for key in ('timeout', 'statusMessage'): ...",
    ),
]
NO_EVIDENCE = [
    (NameTable.EVENTS, CODEX, "Stop", "a.json", grouped("SubagentStop")),
    (NameTable.EVENTS, CODEX, "Stop", "a.json", grouped("PreToolUse", "echo Stop", matcher="Stop")),
    (NameTable.EVENTS, CODEX, "Stop", "a.json", '{"description": "Stop", "hooks": {"Stop": []}}'),
    (
        NameTable.EVENTS,
        CODEX,
        "Stop",
        "a.py",
        "# Stop\nevents = 'SubagentStop', 'Stop it'; Stop = 1",
    ),
    (NameTable.TOOLS, CODEX, "Edit", "a.json", grouped("PreToolUse", matcher="Edit|Write")),
    (NameTable.TOOLS, CODEX, "Edit", "a.json", grouped("PostToolUse", matcher="Edit")),
    (NameTable.TOOLS, COPILOT, "bash", "a.json", flat("preToolUse", bash="true")),
    (NameTable.SOURCES, CODEX, "startup", "a.json", grouped("SessionStart", matcher="^startup$")),
    (NameTable.SOURCES, CODEX, "startup", "a.json", grouped("Stop", matcher="startup")),
    (NameTable.SOURCES, CODEX, None, "a.json", grouped("SessionStart", matcher="startup")),
    (NameTable.SOURCES, CODEX, None, "a.py", "matcher = None"),
    (NameTable.ROOTS, CODEX, "PLUGIN_ROOT", "a.json", grouped("Stop", '"$CLAUDE_PLUGIN_ROOT/a"')),
    (NameTable.ROOTS, CODEX, "PLUGIN_ROOT", "a.json", grouped("Stop", '"$PLUGIN_ROOT_X/a"')),
    (NameTable.ROOTS, CODEX, "PLUGIN_ROOT", "a.json", grouped("Stop", "printenv PLUGIN_ROOT")),
    (NameTable.STATUS, CODEX, "statusMessage", "a.json", grouped("Stop", "echo statusMessage")),
    (NameTable.STATUS, CODEX, "statusMessage", "a.json", grouped("statusMessage")),
]


@pytest.mark.parametrize(("table", "host", "name", "source", "text"), EVIDENCE)
def test_a_name_at_its_place_is_evidence(
    table: NameTable, host: HookHost, name: str | None, source: str, text: str
) -> None:
    assert shows(table, host, name, source, text)


@pytest.mark.parametrize(("table", "host", "name", "source", "text"), NO_EVIDENCE)
def test_a_name_in_another_place_or_word_is_no_evidence(
    table: NameTable, host: HookHost, name: str | None, source: str, text: str
) -> None:
    assert not shows(table, host, name, source, text)


def hook_files() -> list[Path]:
    """Every JSON file that states hooks, whatever its name is."""
    found: list[Path] = []
    for path in sorted(CASES.rglob("*.json")):
        document = load(path.read_bytes(), path.name)
        if isinstance(document, dict) and isinstance(document.get("hooks"), dict):
            found.append(path)
    return found


def host_of(path: Path) -> str:
    """The host whose tree holds a file. An input tree belongs to the origin of its case."""
    case, tree, *rest = path.relative_to(CASES).parts
    return rest[0] if tree == "expected" else case_spec(CASES / case)[0]


def row(path: Path, host: HookHost) -> str:
    name = f"`{path.relative_to(CASES).as_posix()}`"
    try:
        entries = parse(host, path.read_bytes())
    except Rejected as rejection:
        return f"| {name} | none | none | rejects with `{rejection.code}` |\n"
    return counted(name, entries)


def total(host: HookHost) -> str:
    """The entries of a host in every file that has the shape of its hook files."""
    entries: list[Entry] = []
    for path in hook_files():
        if host_of(path) == host.value:
            with suppress(Rejected):
                entries += parse(host, path.read_bytes())
    return counted(host.value.capitalize(), entries)


def counted(name: str, entries: Sequence[Entry]) -> str:
    features = Counter(e.feature.value for e in entries if isinstance(e, Unmodeled))
    shown = ", ".join(f"`{name}` {count}" for name, count in sorted(features.items()))
    bound = len(entries) - features.total()
    return f"| {name} | {len(entries)} | {bound} | {shown or 'none'} |\n"


def test_the_documented_table_has_the_outcome_of_every_hook_file() -> None:
    hosts = {host.value: host for host in HookHost}
    rows = [row(path, hosts[name]) for path in hook_files() if (name := host_of(path)) in hosts]
    assert documented(HEADER) == rows


def test_the_document_totals_the_entries_of_each_host() -> None:
    assert documented(TOTALS) == [total(host) for host in HookHost]


MATCHERS = (
    "| Host | Event | Matcher | Means | Row | Covers |\n| --- | --- | --- | --- | --- | --- |\n"
)
REWRITES = (
    "| Host | Means | Read | Written as | Covers | Reported |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
)


def code(text: str) -> str:
    """Text as code in a cell of a table."""
    return "`" + text.replace("|", "\\|") + "`"


def meant(meaning: Meaning) -> str:
    match meaning:
        case EverySource():
            return code("EVERY")
        case OnlySources():
            return code(f"ONLY {', '.join(in_order(meaning))}")
        case Variable() | Event() | Tool() | Field():
            return code(meaning.name)


def spelled(name: NameRow) -> str:
    match name.native:
        case None:
            return "no matcher"
        case "":
            return "an empty matcher"
        case str() as native:
            return code(native) if name.event is None else f"{code(name.event)} {code(native)}"


def covers(name: NameRow) -> str:
    return code(name.detail.coverage.value) if isinstance(name.detail, OfTool) else ""


def test_the_document_lists_every_matcher_of_a_tool() -> None:
    assert documented(MATCHERS) == [
        f"| {host.value.capitalize()} | {code(name.event)} | {code(name.native)} "
        f"| {meant(name.meaning)} | {'written' if name.written else 'read-only'} "
        f"| {covers(name)} |\n"
        for host in HookHost
        for name, _ in names(host).rows()
        if name.event is not None and name.native is not None
    ]


def rewritten(host: HookHost, rewrite: Rewrite) -> str:
    """The row of a spelling that `render` writes in another way."""
    read, _ = row_of(rewrite)
    (after,) = [
        name
        for name, _ in names(host).rows()
        if (name.meaning, name.event, name.written) == (read.meaning, read.event, True)
    ]
    change = [cell for name in (read, after) if (cell := covers(name))]
    cells = (
        host.value.capitalize(),
        meant(read.meaning),
        spelled(read),
        spelled(after),
        " to ".join(change) or "not a tool",
        ", ".join(map(reported, differences(rewrite))) or "`SpellingOnly`",
    )
    return f"| {' | '.join(cells)} |\n"


def reported(difference: Difference) -> str:
    match difference:
        case CoverageDiffers(read=read, written=written):
            return f"`CoverageDiffers` {code(read.value)} to {code(written.value)}"
        case CoverageNotStated():
            return "`CoverageNotStated`"


def test_the_document_lists_every_spelling_that_is_rewritten_and_what_parse_reports() -> None:
    assert documented(REWRITES) == [
        rewritten(host, rewrite)
        for host in HookHost
        for rewrite in names(host).rewrites()
        if rewrite.read != rewrite.written
    ]


TARGETS = "| Hook | Payload | Claude | Codex | Copilot |\n| --- | --- | --- | --- | --- |\n"
TRUE = Command("true", "test")


def hooks(payload: Payload) -> dict[str, Binding]:
    """One hook of each kind, by its name in the table."""
    starts = SessionStart(
        sources=EverySource(), payload=payload, command=TRUE, timeout=None, status=None
    )
    return {
        "`SESSION_START`": starts,
        "`PROMPT_SUBMIT`": PromptSubmit(payload=payload, command=TRUE, timeout=None, status=None),
        **{
            f"`PRE_TOOL` {code(tool.value)}": PreTool(
                tool=tool, payload=payload, command=TRUE, timeout=None, status=None
            )
            for tool in Tool
        },
        "`STOP`": Stop(payload=payload, command=TRUE, timeout=None, status=None),
    }


def target(host: HookHost, binding: Binding) -> str:
    """What `render` writes for a hook: its event, its matcher, and the note on the matcher."""
    match render(host, [binding]):
        case Rendered(data=data, notes=notes):
            ((event, listed),) = obj(obj(load(data, "file"), "file")["hooks"], "hooks").items()
            (entry,) = groups(listed)
            cells = (event, entry.get("matcher"))
            noted = [f"({code(note.coverage.value)})" for note in notes]
            return " ".join([code(name) for name in cells if isinstance(name, str)] + noted)
        case MissingRows() | SplitEvent() | RepeatedCommand():
            return "refused"


def test_the_document_shows_what_render_writes_for_each_kind_of_hook() -> None:
    assert documented(TARGETS) == [
        f"| {name} | {code(payload.value)} "
        f"| {' | '.join(target(host, binding) for host in HookHost)} |\n"
        for payload in Payload
        for name, binding in hooks(payload).items()
    ]


def documented(header: str) -> list[str]:
    """The rows of the table in docs/evaluation.md that has this header."""
    _, found, rest = (ROOT / "docs/evaluation.md").read_text().partition(header)
    assert found, header
    return list(takewhile(lambda line: line.startswith("|"), rest.splitlines(keepends=True)))


def test_the_document_counts_the_hook_files_of_the_hosts_outside_this_model() -> None:
    outside = Counter(map(host_of, hook_files()))
    document = (ROOT / "docs/evaluation.md").read_text()
    for host in ("Amp", "Pi"):
        assert f"{host}'s {outside[host.lower()]} hook files" in document
