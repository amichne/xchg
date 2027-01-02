"""The one answer to whether Codex refuses a hook file, because of the shape of a value.

Codex reads the file as a whole. One value that it refuses stops every hook of it. Measured with
Codex 0.180.0. docs/evaluation.md has the runs under "Hook files that a host refuses".
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from xchg.jsonvalue import Json, JsonObject

FIELDS: Final = frozenset({"hooks", "description"})
"""The names that a file can have. Codex starts no hook of a file with another one."""
_LAST_TIME: Final = 2**64 - 1


def refuses(raw: JsonObject) -> bool:
    """Whether Codex starts no hook of the file.

    It passes over an event that it does not know. xchg has no list of those, so it checks each one.
    """
    events = raw.get("hooks")
    return (
        not raw.keys() <= FIELDS
        or not _text_or_null(raw.get("description"))
        or not isinstance(events, dict)
        or not all(map(_takes_entries, events.values()))
    )


def _takes_entries(entries: Json) -> bool:
    return isinstance(entries, list) and all(map(_takes_entry, entries))


def _takes_entry(entry: Json) -> bool:
    if not isinstance(entry, dict) or not _text_or_null(entry.get("matcher")):
        return False
    hooks = entry.get("hooks", [])
    return isinstance(hooks, list) and all(map(_takes_hook, hooks))


def _takes_hook(hook: Json) -> bool:
    """Codex passes over each field that is not named here, whatever its value is."""
    match hook:
        case {"type": "command", "command": str()}:
            return (
                _common(hook)
                and isinstance(hook.get("async", False), bool)
                and hook.get("onFailure") in (None, "block", "continue")
            )
        case {"type": "mcp_tool", "server": str(), "tool": str()}:
            return _common(hook) and _takes_input(hook.get("input", {}))
        case {"type": "prompt" | "agent"}:
            return True
        case _:
            return False


def _common(hook: JsonObject) -> bool:
    time = hook.get("timeout")
    return _text_or_null(hook.get("statusMessage")) and (
        time is None
        or (isinstance(time, int) and not isinstance(time, bool) and 0 <= time <= _LAST_TIME)
    )


def _takes_input(value: Json) -> bool:
    return isinstance(value, dict) and not any(map(_has_null, value.values()))


def _has_null(value: Json) -> bool:
    match value:
        case None:
            return True
        case list():
            return any(map(_has_null, value))
        case dict():
            return any(map(_has_null, value.values()))
        case str() | bool() | int() | float():
            return False


def _text_or_null(value: Json) -> bool:
    return value is None or isinstance(value, str)
