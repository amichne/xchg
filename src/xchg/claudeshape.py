"""The one answer to which hooks of a file Claude refuses, because of the shape of a value.

Claude checks each event alone. A value that it refuses stops every hook of the event, and the hooks
of the other events start. Measured with Claude Code 2.1.358. docs/evaluation.md has the runs under
"Hook files that Claude refuses in part".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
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
    return isinstance(value, str) and value in {"bash", "powershell"}


def _failure(value: Json) -> bool:
    return isinstance(value, str) and value in {"block", "continue"}


def _object(value: Json) -> bool:
    return isinstance(value, dict)


def _headers(value: Json) -> bool:
    return isinstance(value, dict) and all(map(_text, value.values()))


_URL: Final = re.compile(r"([a-z][a-z0-9+.-]*):(.*)", re.DOTALL | re.IGNORECASE)
_HOST: Final = re.compile(
    r"[/\\]*(?:[^/\\?#]*@)?([^/\\?#@\s:<>^|%\[\]]+)(?::([0-9]{0,5}))?(?:[/\\?#].*)?", re.DOTALL
)
_WITH_HOST: Final = frozenset({"http", "https", "ftp", "ws", "wss"})
_LAST_PORT: Final = 65535


def _url(value: Json) -> bool:
    """A URL as browsers read one. It can have any scheme. An IPv6 address has no run, and is refused
    here."""
    found = _URL.fullmatch(value.strip()) if isinstance(value, str) else None
    if found is None:
        return False
    scheme, rest = found.groups()
    if scheme.lower() not in _WITH_HOST:
        return True
    host = _HOST.fullmatch(rest)
    return host is not None and int(host[2] or 0) <= _LAST_PORT


type _Fields = Mapping[str, Callable[[Json], bool]]


@dataclass(frozen=True, slots=True)
class _Shape:
    """What Claude takes in a hook of one type. It takes any value of each other field."""

    needed: _Fields
    optional: _Fields


_EVERY: Final[_Fields] = {"if": _text, "timeout": _time, "statusMessage": _text, "once": _flag}
_SHAPES: Final[Mapping[str, _Shape]] = {
    "command": _Shape(
        {"command": _text},
        {
            **_EVERY,
            "shell": _shell,
            "args": _texts,
            "async": _flag,
            "asyncRewake": _flag,
            "rewakeMessage": _text,
            "rewakeSummary": _text,
            "onFailure": _failure,
        },
    ),
    "prompt": _Shape({"prompt": _text}, {**_EVERY, "model": _text, "continueOnBlock": _flag}),
    "agent": _Shape({"prompt": _text}, {**_EVERY, "model": _text}),
    "http": _Shape(
        {"url": _url},
        {**_EVERY, "onFailure": _failure, "headers": _headers, "allowedEnvVars": _texts},
    ),
    "mcp_tool": _Shape({"server": _text, "tool": _text}, {**_EVERY, "input": _object}),
}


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
    shape = _SHAPES.get(kind) if isinstance(kind, str) else None
    return (
        shape is not None
        and all(name in hook and legal(hook[name]) for name, legal in shape.needed.items())
        and all(legal(hook[name]) for name, legal in shape.optional.items() if name in hook)
    )
