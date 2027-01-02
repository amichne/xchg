"""The one answer to which hooks of a file Claude refuses, because of the shape of a value.

Claude checks each event alone. A value that it refuses stops every hook of the event, and the hooks
of the other events start. Measured with Claude Code 2.1.358. docs/evaluation.md has the runs under
"Hook files that Claude refuses in part".
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from xchg.jsonvalue import Json, JsonObject


def _text(value: Json) -> bool:
    return isinstance(value, str)


def _flag(value: Json) -> bool:
    return isinstance(value, bool)


def _texts(value: Json) -> bool:
    return isinstance(value, list) and all(map(_text, value))


def _time(value: Json) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and value > 0


def _shell(value: Json) -> bool:
    return value in {"bash", "powershell"} if isinstance(value, str) else False


def _url(value: Json) -> bool:
    return isinstance(value, str) and value.startswith(("http://", "https://"))


_FIELDS: Final[Mapping[str, Callable[[Json], bool]]] = {
    "if": _text,
    "timeout": _time,
    "statusMessage": _text,
    "shell": _shell,
    "args": _texts,
    "once": _flag,
    "async": _flag,
    "asyncRewake": _flag,
    "rewakeMessage": _text,
    "rewakeSummary": _text,
    "model": _text,
}
"""The fields that a hook can leave out. Claude takes any value of a field that it does not know."""
_NEEDED: Final[Mapping[str, Mapping[str, Callable[[Json], bool]]]] = {
    "command": {"command": _text},
    "prompt": {"prompt": _text},
    "agent": {"prompt": _text},
    "http": {"url": _url},
    "mcp_tool": {"server": _text, "tool": _text},
}
"""The fields that a hook of each type must have."""


def refuses_file(raw: JsonObject) -> bool:
    """Whether Claude starts no hook of the file, whatever the events hold."""
    return "description" in raw and not _text(raw["description"])


def refuses_entry(raw: JsonObject) -> bool:
    """Whether a native entry stops each hook of its event."""
    hooks = raw.get("hooks")
    return (
        ("matcher" in raw and not _text(raw["matcher"]))
        or not isinstance(hooks, list)
        or not all(map(_takes, hooks))
    )


def _takes(hook: Json) -> bool:
    if not isinstance(hook, dict):
        return False
    kind = hook.get("type")
    if not isinstance(kind, str) or kind not in _NEEDED:
        return False
    return all(name in hook and legal(hook[name]) for name, legal in _NEEDED[kind].items()) and all(
        legal(hook[name]) for name, legal in _FIELDS.items() if name in hook
    )
