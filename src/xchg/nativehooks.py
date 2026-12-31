"""Read a host's hook file as bindings, and write bindings as a host's hook file.

What a host calls each event, tool, and session source is data in `names`. Each row has its
evidence in `conformance/hooks/native-names.json`. A name without a row is reported as
unmodeled and never guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import TYPE_CHECKING

from xchg.hookbinding import (
    MAX_SECONDS,
    ROOT,
    STATUS,
    Command,
    Event,
    PreTool,
    PromptSubmit,
    Seconds,
    SessionSource,
    SessionSources,
    SessionStart,
    Status,
    Stop,
    Tool,
    names_one_root,
)
from xchg.hookformat import Format, timeout
from xchg.jsonvalue import Rejected, array, dumps, load, obj, string, text

if TYPE_CHECKING:
    from collections.abc import Sequence

    from xchg.hookbinding import Binding
    from xchg.jsonvalue import Json, JsonObject


class HookHost(StrEnum):
    """A host that registers hooks through a file of commands."""

    CLAUDE = "claude"
    CODEX = "codex"
    COPILOT = "copilot"


class RootBy(Enum):
    """What puts the plugin's directory in place of the root variable in a command."""

    HOST = "HOST"
    """The host replaces the braced form as text. A shell expands only the other form."""
    SHELL = "SHELL"


class NoRow(Enum):
    """No evidence states what the host calls this."""

    NO_ROW = "NO_ROW"


@dataclass(frozen=True, slots=True)
class SourcesRow:
    """The matchers that mean one set of session sources. None is an entry without a matcher."""

    sources: SessionSources
    written: str | None
    also_read: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Names:
    form: Format
    root: str
    root_by: RootBy
    status: str | NoRow
    session_start: str | NoRow
    prompt_submit: str | NoRow
    pre_tool: str | NoRow
    stop: str | NoRow
    file_edit_tool: str | NoRow
    shell_tool: str | NoRow
    sources: tuple[SourcesRow, ...]

    def event(self, event: Event) -> str | NoRow:
        match event:
            case Event.SESSION_START:
                return self.session_start
            case Event.PROMPT_SUBMIT:
                return self.prompt_submit
            case Event.PRE_TOOL:
                return self.pre_tool
            case Event.STOP:
                return self.stop

    def tool(self, tool: Tool) -> str | NoRow:
        match tool:
            case Tool.FILE_EDIT:
                return self.file_edit_tool
            case Tool.SHELL:
                return self.shell_tool

    def sources_of(self, matcher: str | None) -> SessionSources | None:
        """The sources that a native matcher means, or None when no row has it."""
        rows = (row for row in self.sources if matcher in (row.written, *row.also_read))
        return next((row.sources for row in rows), None)

    def matcher_of(self, sources: SessionSources) -> str | NoRow | None:
        """The matcher to write for a set of sources. None is an entry without a matcher."""
        written = (row.written for row in self.sources if row.sources == sources)
        return next(written, NoRow.NO_ROW)


_EVERY = SessionSources(frozenset(SessionSource), "every source")
_STARTUP = SessionSources(frozenset({SessionSource.STARTUP}), "startup")
_EVERY_BY_NAME = "^(startup|resume|clear|compact)$"
_FILE_EDIT = "Edit|Write|MultiEdit|NotebookEdit|apply_patch"

_CLAUDE = Names(
    form=Format.CLAUDE,
    root="CLAUDE_PLUGIN_ROOT",
    root_by=RootBy.HOST,
    status="statusMessage",
    session_start="SessionStart",
    prompt_submit=NoRow.NO_ROW,
    pre_tool="PreToolUse",
    stop=NoRow.NO_ROW,
    file_edit_tool=_FILE_EDIT,
    shell_tool="Bash",
    sources=(
        SourcesRow(_EVERY, None, (_EVERY_BY_NAME,)),
        SourcesRow(_STARTUP, "startup", ()),
    ),
)
_CODEX = Names(
    form=Format.CLAUDE,
    root="PLUGIN_ROOT",
    root_by=RootBy.SHELL,
    status="statusMessage",
    session_start="SessionStart",
    prompt_submit="UserPromptSubmit",
    pre_tool="PreToolUse",
    stop="Stop",
    file_edit_tool=_FILE_EDIT,
    shell_tool=NoRow.NO_ROW,
    sources=(SourcesRow(_EVERY, None, (_EVERY_BY_NAME,)),),
)
_COPILOT = Names(
    form=Format.COPILOT,
    root="PLUGIN_ROOT",
    root_by=RootBy.SHELL,
    status=NoRow.NO_ROW,
    session_start="sessionStart",
    prompt_submit=NoRow.NO_ROW,
    pre_tool="preToolUse",
    stop=NoRow.NO_ROW,
    file_edit_tool=NoRow.NO_ROW,
    shell_tool="bash",
    sources=(SourcesRow(_EVERY, None, ()),),
)


def names(host: HookHost) -> Names:
    match host:
        case HookHost.CLAUDE:
            return _CLAUDE
        case HookHost.CODEX:
            return _CODEX
        case HookHost.COPILOT:
            return _COPILOT


class Feature(StrEnum):
    """What a binding cannot state about a native entry."""

    UNKNOWN_EVENT = "UNKNOWN_EVENT"
    """The host's table has no row for the event."""
    MATCHER = "MATCHER"
    """The host's table has no row for the matcher, or for its absence, on this event."""
    EXTRA_FIELD = "EXTRA_FIELD"
    HOOK_TYPE = "HOOK_TYPE"
    """The hook is not a command."""
    POWERSHELL = "POWERSHELL"
    SEVERAL_COMMANDS = "SEVERAL_COMMANDS"
    NO_COMMAND = "NO_COMMAND"
    ROOT_VARIABLE = "ROOT_VARIABLE"
    """The command uses a root variable of another host, or expands its own in another form.

    Also: it holds quoting that can keep a shell from expanding its own.
    """
    TIMEOUT = "TIMEOUT"
    """The timeout is not whole seconds that a binding can hold."""
    STATUS = "STATUS"
    """The status is not one line of text."""


@dataclass(frozen=True, slots=True)
class Unmodeled:
    """A part of a hook file that no binding states. It names the first reason only."""

    feature: Feature
    where: str


_LITERAL = re.compile(r"['\\]|\$\$")
"""Text that can keep a shell from expanding a variable, wherever it is in the command."""


type Entry = Binding | Unmodeled


def parse(host: HookHost, data: bytes) -> tuple[Entry, ...]:
    """Each native entry in file order, after each field that belongs to no entry.

    A file of another shape rejects.
    """
    table, file = names(host), f"{host.value} hook file"
    raw = obj(load(data, file), file)
    fields = _file_fields(raw, table.form, file)
    entries: list[Entry] = [
        Unmodeled(Feature.EXTRA_FIELD, field) for field in raw if field not in fields
    ]
    for event, items in obj(raw.get("hooks"), f"{file}: hooks").items():
        for i, item in enumerate(array(items, f"{file}: {event}")):
            entries.append(_entry(item, event, _Place(file, f"{event}[{i}]"), table))
    return tuple(entries)


@dataclass(frozen=True, slots=True)
class _Place:
    file: str
    spot: str

    @property
    def full(self) -> str:
        return f"{self.file}: {self.spot}"

    def under(self, part: str) -> _Place:
        return _Place(self.file, self.spot + part)


@dataclass(frozen=True, slots=True)
class _Run:
    """What a command hook runs, whatever starts it."""

    command: Command
    timeout: Seconds | None
    status: Status | None


@dataclass(frozen=True, slots=True)
class _Fields:
    """The fields of one command hook in a format, besides its status."""

    command: str
    timeout: str
    others: frozenset[str]


_GROUPED = _Fields("command", "timeout", frozenset({"type"}))
_FLAT = _Fields("bash", "timeoutSec", frozenset({"type", "matcher"}))


def _file_fields(raw: JsonObject, form: Format, file: str) -> set[str]:
    match form:
        case Format.CLAUDE:
            return {"hooks"}
        case Format.COPILOT:
            version = raw.get("version")
            if type(version) is not int or version != 1:
                raise Rejected("INVALID_SHAPE", f"{file} must have version 1")
            return {"version", "hooks"}


def _entry(value: Json, event: str, place: _Place, table: Names) -> Entry:
    raw = obj(value, place.full)
    stated = raw.get("matcher")
    matcher = None if stated is None else string(stated, place.under(".matcher").full)
    match table.form:
        case Format.CLAUDE:
            run = _group(raw, place, table)
        case Format.COPILOT:
            run = _flat(raw, place, table)
    match run:
        case Unmodeled():
            return run
        case _Run():
            entry = _bound(event, matcher, run, place, table)
    # What a host does with a null matcher is unknown, so it does not read as an absent one.
    if "matcher" in raw and stated is None and not isinstance(entry, Unmodeled):
        return Unmodeled(Feature.MATCHER, place.under(".matcher").spot)
    return entry


def _group(raw: JsonObject, place: _Place, table: Names) -> _Run | Unmodeled:
    """A Claude or Codex entry: a matcher and the hooks that it starts."""
    listed = place.under(".hooks")
    runs = [
        _grouped(obj(item, listed.under(f"[{i}]").full), listed.under(f"[{i}]"), table)
        for i, item in enumerate(array(raw.get("hooks"), listed.full))
    ]
    extra = [field for field in raw if field not in {"matcher", "hooks"}]
    if extra:
        return Unmodeled(Feature.EXTRA_FIELD, place.under(f".{extra[0]}").spot)
    if not runs:
        return Unmodeled(Feature.NO_COMMAND, listed.spot)
    if len(runs) > 1:
        return Unmodeled(Feature.SEVERAL_COMMANDS, listed.spot)
    return runs[0]


def _grouped(raw: JsonObject, place: _Place, table: Names) -> _Run | Unmodeled:
    if not _is_command(raw, place):
        return Unmodeled(Feature.HOOK_TYPE, place.spot)
    return _run(raw, place, table, _GROUPED)


def _flat(raw: JsonObject, place: _Place, table: Names) -> _Run | Unmodeled:
    """A Copilot entry: one hook that also holds its matcher."""
    if not _is_command(raw, place):
        return Unmodeled(Feature.HOOK_TYPE, place.spot)
    if "powershell" in raw:
        return Unmodeled(Feature.POWERSHELL, place.under(".powershell").spot)
    return _run(raw, place, table, _FLAT)


def _is_command(raw: JsonObject, place: _Place) -> bool:
    return text(raw.get("type"), place.under(".type").full) == "command"


def _run(raw: JsonObject, place: _Place, table: Names, fields: _Fields) -> _Run | Unmodeled:
    """The parts of a command hook, or the first one that a binding cannot hold."""
    known = {fields.command, fields.timeout, *fields.others}
    status: Status | Unmodeled | None = None
    if not isinstance(table.status, NoRow):
        known.add(table.status)
        status = _status(raw, place.under(f".{table.status}"), table.status)
    at = place.under(f".{fields.command}")
    command = _command(text(raw.get(fields.command), at.full), at, table)
    seconds = _seconds(raw, place.under(f".{fields.timeout}"), fields.timeout)
    extra = [field for field in raw if field not in known]
    if extra:
        return Unmodeled(Feature.EXTRA_FIELD, place.under(f".{extra[0]}").spot)
    if isinstance(command, Unmodeled):
        return command
    if isinstance(seconds, Unmodeled):
        return seconds
    if isinstance(status, Unmodeled):
        return status
    return _Run(command, seconds, status)


def _command(value: str, place: _Place, table: Names) -> Command | Unmodeled:
    own = re.compile(rf"\$\{{{table.root}\}}|\${table.root}(?![A-Za-z0-9_])")
    # The neutral variable has no value on a host, so a file that holds it does not mean the root.
    if ROOT in value or not names_one_root(own.sub(" ", value)):
        return Unmodeled(Feature.ROOT_VARIABLE, place.spot)
    match table.root_by:
        case RootBy.HOST:
            for_shell = value.replace(f"${{{table.root}}}", " ")
        case RootBy.SHELL:
            for_shell = value
    if own.search(for_shell) and _LITERAL.search(value):
        return Unmodeled(Feature.ROOT_VARIABLE, place.spot)
    return Command(own.sub(ROOT, value), place.full)


def _seconds(raw: JsonObject, place: _Place, field: str) -> Seconds | Unmodeled | None:
    value = timeout(raw.get(field), place.full)
    if value is None:
        return None
    if isinstance(value, float) or not 1 <= value <= MAX_SECONDS:
        return Unmodeled(Feature.TIMEOUT, place.spot)
    return Seconds(value, place.full)


def _status(raw: JsonObject, place: _Place, field: str) -> Status | Unmodeled | None:
    stated = raw.get(field)
    if stated is None:
        return None
    value = string(stated, place.full)
    if not STATUS.fullmatch(value):
        return Unmodeled(Feature.STATUS, place.spot)
    return Status(value, place.full)


def _bound(event: str, matcher: str | None, run: _Run, place: _Place, table: Names) -> Entry:
    """The binding that the host's table gives an entry."""
    known = next((neutral for neutral in Event if table.event(neutral) == event), None)
    unmatched = Unmodeled(Feature.MATCHER, place.under(".matcher").spot)
    command, seconds, status = run.command, run.timeout, run.status
    match known:
        case None:
            return Unmodeled(Feature.UNKNOWN_EVENT, place.spot)
        case Event.SESSION_START:
            sources = table.sources_of(matcher)
            return (
                unmatched
                if sources is None
                else SessionStart(sources=sources, command=command, timeout=seconds, status=status)
            )
        case Event.PRE_TOOL:
            tool = next((kind for kind in Tool if table.tool(kind) == matcher), None)
            return (
                unmatched
                if tool is None
                else PreTool(tool=tool, command=command, timeout=seconds, status=status)
            )
        case Event.PROMPT_SUBMIT:
            return (
                PromptSubmit(command=command, timeout=seconds, status=status)
                if matcher is None
                else unmatched
            )
        case Event.STOP:
            return (
                Stop(command=command, timeout=seconds, status=status)
                if matcher is None
                else unmatched
            )


class Field(Enum):
    STATUS = "status"


type Row = Event | Tool | SessionSources | Field
"""What a neutral value needs a row for."""


@dataclass(frozen=True, slots=True)
class MissingRows:
    """The host's table has no name for a part of a binding."""

    host: HookHost
    rows: tuple[Row, ...]


@dataclass(frozen=True, slots=True)
class SplitEvent:
    """A host file states an event once, so it cannot hold another event inside its entries."""

    host: HookHost
    event: Event


@dataclass(frozen=True, slots=True)
class LiteralRoot:
    """Quoting can make the host's shell read the root variable in a command as text."""

    host: HookHost
    command: Command


type Refused = MissingRows | LiteralRoot | SplitEvent


@dataclass(frozen=True, slots=True)
class _Stated:
    """A binding in a host's names."""

    event: str
    matcher: str | None
    command: str
    timeout: int | None
    status: tuple[str, str] | None
    """The field and its text."""


def render(host: HookHost, bindings: Sequence[Binding]) -> bytes | Refused:
    """The host's file for the bindings, or what the host cannot state."""
    table = names(host)
    entries: dict[str, list[Json]] = {}
    rows: list[Row] = []
    split: list[Event] = []
    for binding in bindings:
        match _stated(binding, table):
            case _Stated() as stated:
                if stated.event in entries and stated.event != next(reversed(entries)):
                    split.append(binding.event)
                entries.setdefault(stated.event, []).append(_native(stated, table.form))
            case tuple() as missing:
                rows += [row for row in missing if row not in rows]
    if rows:
        return MissingRows(host, tuple(rows))
    literal = next((b.command for b in bindings if _reads_as_text(b.command, table)), None)
    if literal is not None:
        return LiteralRoot(host, literal)
    if split:
        return SplitEvent(host, split[0])
    hooks: JsonObject = dict(entries.items())
    match table.form:
        case Format.CLAUDE:
            return dumps({"hooks": hooks})
        case Format.COPILOT:
            return dumps({"version": 1, "hooks": hooks})


def _reads_as_text(command: Command, table: Names) -> bool:
    match table.root_by:
        case RootBy.HOST:
            return False
        case RootBy.SHELL:
            return ROOT in command.text and _LITERAL.search(command.text) is not None


def _stated(binding: Binding, table: Names) -> _Stated | tuple[Row, ...]:
    missing: list[Row] = []
    event = table.event(binding.event)
    if isinstance(event, NoRow):
        missing.append(binding.event)
    matcher = None
    match binding:
        case SessionStart():
            matcher = table.matcher_of(binding.sources)
            if isinstance(matcher, NoRow):
                missing.append(binding.sources)
        case PreTool():
            matcher = table.tool(binding.tool)
            if isinstance(matcher, NoRow):
                missing.append(binding.tool)
        case PromptSubmit() | Stop():
            pass
    status = None
    if binding.status is not None:
        if isinstance(table.status, NoRow):
            missing.append(Field.STATUS)
        else:
            status = (table.status, binding.status.text)
    if isinstance(event, NoRow) or isinstance(matcher, NoRow) or missing:
        return tuple(missing)
    command = binding.command.text.replace(ROOT, f"${{{table.root}}}")
    seconds = None if binding.timeout is None else binding.timeout.count
    return _Stated(event, matcher, command, seconds, status)


def _native(stated: _Stated, form: Format) -> JsonObject:
    matcher: JsonObject = {} if stated.matcher is None else {"matcher": stated.matcher}
    status: JsonObject = {} if stated.status is None else dict((stated.status,))
    match form:
        case Format.CLAUDE:
            return {**matcher, "hooks": [{**_written(stated, _GROUPED), **status}]}
        case Format.COPILOT:
            return {**_written(stated, _FLAT), **matcher, **status}


def _written(stated: _Stated, fields: _Fields) -> JsonObject:
    run: JsonObject = {"type": "command", fields.command: stated.command}
    return run if stated.timeout is None else {**run, fields.timeout: stated.timeout}
