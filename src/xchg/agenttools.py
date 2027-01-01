"""The tools that an agent file allows, in the `tools` key that Claude and Copilot read.

One `ToolTable` for each host says which of its tools make each capability. Ingest and projection
both use it. `EQUIVALENTS` says which names of Claude and Copilot mean the same, and `translated`
takes a list of names to the other host by it. `docs/evaluation.md` has the same tables, with the
page of the vendor.

A `tools` value that were lost here would give the agent every tool. So a value that `read`
cannot decide rejects, and so does a file in which a host could find the key and xchg does not.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from xchg import headervalue
from xchg.frontmatter import Unframed
from xchg.headerkey import Absent, Found, Opaque, Undecidable, find
from xchg.ir import Capability, EveryTool, NativeTools, NoTool, OnlyTools, Tools
from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from xchg.blockyaml import Entry

KEY = "tools"
DENIED = "disallowedTools"
"""The key of Claude for tools that the agent must not use. The IR has no field for it.

A list is read without them. So the key says something of its own only where no list stands.
"""
RENAMED = {"Task": "Agent"}
"""Each former name of a tool of Claude that its agent files can still have."""
_SERVER = "mcp__"
"""The start of an entry for an MCP server of Claude, or for one of its tools."""

type Tool = tuple[str, ...]
"""The names that one tool of a host has. The first one is the name that xchg writes."""


class Form(Enum):
    """How the documentation of a host writes the value."""

    COMMA_STRING = "COMMA_STRING"
    FLOW_LIST = "FLOW_LIST"


class Names(Enum):
    """Whose names a table has. `EQUIVALENTS` has one column for each."""

    CLAUDE = "CLAUDE"
    COPILOT = "COPILOT"


class Unspelled(Enum):
    """Why no text states the tools in an agent file."""

    NO_KEY_NEEDED = "NO_KEY_NEEDED"
    """A file without the key says it."""
    NO_FORM = "NO_FORM"
    """The documentation of the host has no form for it."""


class EmptyList(Enum):
    """What the documentation of a host says about a `tools` list without a name."""

    NO_TOOL = "NO_TOOL"
    UNDOCUMENTED = "UNDOCUMENTED"


class NoAgentFile(Enum):
    """No file in a plugin registers an agent on the host, so the host reads no fact of one there."""

    NO_AGENT_FILE = "NO_AGENT_FILE"
    """It registers none from a file that xchg writes."""
    OUTSIDE_PLUGINS = "OUTSIDE_PLUGINS"
    """It registers one from another place, and only an agent with instructions."""


@dataclass(frozen=True, slots=True)
class ToolTable:
    """For each capability, the tools of a host that it takes all of."""

    host: str
    names: Names
    read: tuple[Tool, ...]
    search: tuple[Tool, ...]
    file_edit: tuple[Tool, ...]
    command: tuple[Tool, ...]
    any_case: bool
    """Whether the host ignores the case of a name. The table has each name in lower case then."""
    form: Form
    empty: EmptyList
    denied: str | None
    """The key for tools that the agent must not use. None for a host without one."""
    every: str | None
    """The name that, alone in a list, means every tool as no key does. None without such a name."""

    def of(self, capability: Capability) -> tuple[Tool, ...]:
        match capability:
            case Capability.READ:
                return self.read
            case Capability.SEARCH:
                return self.search
            case Capability.FILE_EDIT:
                return self.file_edit
            case Capability.SHELL:
                return self.command

    def meaning(self, names: tuple[str, ...]) -> Tools:
        """What the host reads in a list with these names."""
        return EveryTool() if names == (self.every,) else self.limited(names)

    def limited(self, names: tuple[str, ...]) -> OnlyTools | NativeTools:
        """The capabilities that are exactly these tools, or else the names as they stand.

        A list with a part of a capability, such as `Grep` without `Glob`, is no capability. To
        write one would give the agent a tool that its author left out.
        """
        stated = {name.lower() if self.any_case else name for name in names}
        whole = tuple(
            capability
            for capability in Capability
            if all(not stated.isdisjoint(tool) for tool in self.of(capability))
        )
        known = {name for capability in whole for tool in self.of(capability) for name in tool}
        return OnlyTools(whole) if stated and stated <= known else NativeTools(self.host, names)


CLAUDE = ToolTable(
    "claude",
    Names.CLAUDE,
    read=(("Read",),),
    search=(("Grep",), ("Glob",)),
    file_edit=(("Edit",), ("Write",)),
    command=(("Bash",),),
    any_case=False,
    form=Form.COMMA_STRING,
    empty=EmptyList.UNDOCUMENTED,
    denied=DENIED,
    every=None,
)
COPILOT = ToolTable(
    "copilot",
    Names.COPILOT,
    read=(("read",),),
    search=(("search",),),
    file_edit=(("edit",),),
    command=(("execute", "shell", "bash"),),
    any_case=True,
    form=Form.FLOW_LIST,
    empty=EmptyList.NO_TOOL,
    denied=None,
    every="*",
)


@dataclass(frozen=True, slots=True)
class Equivalent:
    """One tool of Copilot, and the tools of Claude that its documentation says are the same."""

    copilot: str
    aliases: tuple[str, ...]
    """The compatible aliases on the page of Copilot. Copilot ignores the case of each name."""
    claude: tuple[str, ...]
    """The tools that Claude gets for it."""
    claude_also: tuple[str, ...] = ()
    """Other names of Claude that Copilot reads as this tool."""

    def is_named(self, names: Names, name: str) -> bool:
        """Whether a name in an agent file of this host means this tool."""
        match names:
            case Names.CLAUDE:
                return name in (*self.claude, *self.claude_also)
            case Names.COPILOT:
                return name.lower() in {alias.lower() for alias in (self.copilot, *self.aliases)}

    def written(self, names: Names) -> tuple[str, ...]:
        """The names that an agent file of this host gets for it."""
        match names:
            case Names.CLAUDE:
                return self.claude
            case Names.COPILOT:
                return (self.copilot,)

    def parts(self, names: Names) -> tuple[str, ...]:
        """The separate tools of the host that are this one. Each alias of Copilot is all of it."""
        match names:
            case Names.CLAUDE:
                return self.claude
            case Names.COPILOT:
                return ()


EQUIVALENTS = (
    Equivalent("execute", ("shell", "Bash", "powershell"), ("Bash",), ("PowerShell",)),
    Equivalent("read", ("Read", "NotebookRead"), ("Read",), ("NotebookRead",)),
    Equivalent(
        "edit",
        ("Edit", "MultiEdit", "Write", "NotebookEdit"),
        ("Edit", "Write"),
        ("MultiEdit", "NotebookEdit"),
    ),
    Equivalent("search", ("Grep", "Glob"), ("Grep", "Glob")),
    Equivalent("agent", ("custom-agent", "Task"), ("Agent",), ("Task",)),
    Equivalent("web", ("WebSearch", "WebFetch"), ("WebSearch", "WebFetch")),
    Equivalent("todo", ("TodoWrite",), ("TodoWrite",)),
)
"""The table "Tool aliases" of Copilot. The page of Claude says that `Task` is now `Agent`."""


@dataclass(frozen=True, slots=True)
class Added:
    """A tool of the target that does more than the names of the list that it stands for."""

    names: tuple[str, ...]
    written: str
    more: tuple[str, ...]
    """The tools of the origin that the list does not name, and that the target gives with it."""


@dataclass(frozen=True, slots=True)
class Translated:
    """A list of names for another host. It is never `EveryTool`, so no limit is lost."""

    tools: NoTool | OnlyTools | NativeTools
    left_out: tuple[str, ...]
    """The names without an equivalent, which the agent does not get."""
    added: tuple[Added, ...]
    """Each name whose nearest equivalent is a larger tool."""


def equivalent(names: Names, name: str) -> Equivalent | None:
    return next((row for row in EQUIVALENTS if row.is_named(names, name)), None)


def translated(tools: NativeTools, target: ToolTable) -> Translated:
    """The list in the names of another host, each by `EQUIVALENTS` and by nothing else.

    The IR can name a host without a table. None of its names has an equivalent.
    """
    source = next((table for table in (CLAUDE, COPILOT) if table.host == tools.host), None)
    listed = tuple(dict.fromkeys(tools.names))
    rows = {name: None if source is None else equivalent(source.names, name) for name in listed}
    used = tuple(dict.fromkeys(row for row in rows.values() if row is not None))
    names = tuple(name for row in used for name in row.written(target.names))
    return Translated(
        target.limited(names) if names else NoTool(),
        tuple(name for name, row in rows.items() if row is None),
        ()
        if source is None
        else tuple(
            Added(named, ", ".join(row.written(target.names)), more)
            for row in used
            for named in (tuple(name for name in listed if rows[name] == row),)
            for more in (_unnamed(row.parts(source.names), named),)
            if more
        ),
    )


def _unnamed(parts: tuple[str, ...], named: tuple[str, ...]) -> tuple[str, ...]:
    tools = {RENAMED.get(name, name) for name in named}
    return tuple(part for part in parts if part not in tools)


def read(data: bytes, table: ToolTable, where: str) -> Tools:
    """The tools that the agent file allows. A file that cannot hold the key allows every one.

    A list is without each tool that the file denies. `EVERY` without a tool has no value in the
    IR, so a denial without a list is not read here.
    """
    match find(data, KEY):
        case Absent() | Unframed() | Opaque():
            return EveryTool()
        case Undecidable(reason):
            raise _undecidable(where, reason)
        case Found(entry=entry):
            names = _listed(entry, KEY, where)
            if not names:
                return _empty(table, where)
            denied = () if table.denied is None else _denied(data, table.denied, where)
            left = tuple(name for name in names if not any(_denies(one, name) for one in denied))
            return table.meaning(left) if left else NoTool()


def _denied(data: bytes, key: str, where: str) -> tuple[str, ...]:
    match find(data, key):
        case Absent() | Unframed() | Opaque():
            return ()
        case Undecidable(reason):
            raise _undecidable(where, reason)
        case Found(entry=entry):
            return _listed(entry, key, where)


def _denies(denied: str, name: str) -> bool:
    """Whether Claude removes a listed name. An entry for a part of a tool removes the whole one."""
    tool, listed = _tool(denied), _tool(name)
    if not tool.startswith(_SERVER):
        return tool == listed
    server = tool.removesuffix("*").removesuffix("__")
    if tool != server:
        return listed == server or listed.startswith(server + "__")
    return listed == tool or ("__" not in tool[len(_SERVER) :] and listed.startswith(tool + "__"))


def _tool(name: str) -> str:
    """The tool of an entry, without the part in parentheses and by its present name."""
    tool = name.partition("(")[0].strip()
    return RENAMED.get(tool, tool)


def _listed(entry: Entry, key: str, where: str) -> tuple[str, ...]:
    """The names in the value of a key. An empty list has none."""
    listed = headervalue.texts(entry)
    if listed is not None:
        names = listed if all(_names(item) == (item,) for item in listed) else None
    else:
        text = headervalue.text(entry)
        names = None if text is None else _names(text)
    if names is None:
        raise _undecidable(
            where, f"{key!r} must be names with commas between them on one line, or a list of names"
        )
    return names


def _empty(table: ToolTable, where: str) -> NoTool:
    match table.empty:
        case EmptyList.NO_TOOL:
            return NoTool()
        case EmptyList.UNDOCUMENTED:
            raise Rejected(
                "EMPTY_TOOLS",
                f"{where}: {KEY!r} is an empty list, and the documentation of {table.host} does "
                "not say what that means",
            )


def spelled(tools: Tools, table: ToolTable) -> str | Unspelled:
    """The value that states the tools on the host, or why no value does."""
    match tools:
        case EveryTool():
            return Unspelled.NO_KEY_NEEDED
        case NoTool():
            match table.empty:
                case EmptyList.NO_TOOL:
                    return "[]"
                case EmptyList.UNDOCUMENTED:
                    return Unspelled.NO_FORM
        case OnlyTools(capabilities):
            names = tuple(tool[0] for name in capabilities for tool in table.of(name))
        case NativeTools(names=names):
            pass
    match table.form:
        case Form.COMMA_STRING:
            return headervalue.spelled(", ".join(names))
        case Form.FLOW_LIST:
            return f"[{', '.join(headervalue.spelled_in_flow(name) for name in names)}]"


def _names(text: str) -> tuple[str, ...] | None:
    """Split a text at each comma outside parentheses, as in `Agent(worker, researcher), Read`."""
    names, depth = [""], 0
    for char in text:
        depth += (char == "(") - (char == ")")
        if depth < 0:
            return None
        if char == "," and depth == 0:
            names.append("")
        else:
            names[-1] += char
    stripped = tuple(name.strip() for name in names)
    return stripped if depth == 0 and all(stripped) else None


def _undecidable(where: str, reason: str) -> Rejected:
    return Rejected("UNDECIDABLE_TOOLS", f"{where}: {reason}")
