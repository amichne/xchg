"""The tools that an agent file allows, in the `tools` key that Claude and Copilot read.

One `ToolTable` for each host says which of its tools make each capability. Ingest and projection
both use it. `docs/evaluation.md` has the same tables, with the page of the vendor.

A `tools` value that were lost here would give the agent every tool. So a value that `read`
cannot decide rejects, and so does a file in which a host could find the key and xchg does not.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from xchg import headervalue
from xchg.frontmatter import Unframed
from xchg.headerkey import Absent, Found, Opaque, Undecidable, find
from xchg.ir import Capability, EveryTool, NativeTools, OnlyTools, Tools
from xchg.jsonvalue import Rejected

KEY = "tools"
DENIED = "disallowedTools"
"""The key of Claude for tools that the agent must not use. The IR has no field for it."""

type Tool = tuple[str, ...]
"""The names that one tool of a host has. The first one is the name that xchg writes."""


class Form(Enum):
    """How the documentation of a host writes the value."""

    COMMA_STRING = "COMMA_STRING"
    FLOW_LIST = "FLOW_LIST"


class NoAgentFile(Enum):
    """xchg knows no agent file of the host, so the host reads no fact of an agent."""

    NO_AGENT_FILE = "NO_AGENT_FILE"


@dataclass(frozen=True, slots=True)
class ToolTable:
    """For each capability, the tools of a host that it takes all of."""

    host: str
    read: tuple[Tool, ...]
    search: tuple[Tool, ...]
    file_edit: tuple[Tool, ...]
    command: tuple[Tool, ...]
    any_case: bool
    """Whether the host ignores the case of a name. The table has each name in lower case then."""
    form: Form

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
    read=(("Read",),),
    search=(("Grep",), ("Glob",)),
    file_edit=(("Edit",), ("Write",)),
    command=(("Bash",),),
    any_case=False,
    form=Form.COMMA_STRING,
)
COPILOT = ToolTable(
    "copilot",
    read=(("read",),),
    search=(("search",),),
    file_edit=(("edit",),),
    command=(("execute", "shell", "bash"),),
    any_case=True,
    form=Form.FLOW_LIST,
)


def read(data: bytes, table: ToolTable, where: str) -> Tools:
    """The tools that the agent file allows. A file that cannot hold the key allows every one."""
    match find(data, KEY):
        case Absent() | Unframed() | Opaque():
            return EveryTool()
        case Undecidable(reason):
            raise _undecidable(where, reason)
        case Found(entry=entry):
            listed = headervalue.texts(entry)
            text = headervalue.text(entry)
            if listed == ():
                raise Rejected(
                    "EMPTY_TOOLS",
                    f"{where}: {KEY!r} is an empty list, and the IR has no agent without a tool",
                )
            if listed is not None:
                names = listed if all(_names(item) == (item,) for item in listed) else None
            else:
                names = None if text is None else _names(text)
            if names is None:
                raise _undecidable(
                    where,
                    f"{KEY!r} must be names with commas between them on one line, or a list of names",
                )
            return table.meaning(names)


def spelled(tools: Tools, table: ToolTable) -> str | None:
    """The value that states the tools on the host, or None when it needs no key."""
    match tools:
        case EveryTool():
            return None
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
