"""What happens to the file of an agent that has no tool, on a host without a form for that.

The host must not register the agent, because a file without `tools` gives it every tool. The
file can also have another use, and a file that the host does not register is only a copy.
"""

from __future__ import annotations

import re
from enum import Enum
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING
from unicodedata import normalize

from xchg.jsonvalue import Json, JsonObject, Rejected
from xchg.paths import plugin_path

if TYPE_CHECKING:
    from collections.abc import Container, Iterator, Mapping

AGENTS = "agents"
"""The field of Claude that registers agent files."""


class Fate(Enum):
    COPIED = "COPIED"
    """The host does not register the file as an agent. It stays as it is."""
    UNLISTED = "UNLISTED"
    """Only the manifest registers it, and something else uses it. It stays, and leaves the list."""
    REMOVED = "REMOVED"
    """The host would register it, and nothing else uses it."""
    CONFLICT = "CONFLICT"
    """The host registers it because of its place, and something else needs it there."""


def fate(*, scanned: bool, listed: bool, shared: bool) -> Fate:
    """`scanned`: it is where the host looks for agents. `listed`: the manifest names it as one.

    `shared`: another component, or another field of the manifest, uses the file.
    """
    match scanned, listed, shared:
        case False, False, _:
            return Fate.COPIED
        case False, True, True:
            return Fate.UNLISTED
        case _, _, False:
            return Fate.REMOVED
        case True, _, True:
            return Fate.CONFLICT


def agent_paths(value: Json, where: str) -> frozenset[str]:
    """The files that an `agents` field of Claude names, as paths in the plugin.

    It is one path or a list of paths. Each starts with `./` and ends with `.md`. The validator of
    Claude refuses any other form, such as a directory, so nobody can say what it registers.
    """
    items = value if isinstance(value, list) else [value]
    paths = [_agent_path(item) for item in items]
    known = frozenset(path for path in paths if path is not None)
    if None in paths:
        raise Rejected(
            "UNDECIDABLE_AGENT_LIST",
            f"{where} must be a path, or a list of paths, that start with './' and end with '.md', "
            "because an agent of this plugin has no tool and may not be in it",
        )
    return known


def _agent_path(item: Json) -> str | None:
    if not isinstance(item, str) or not item.startswith("./") or not item.endswith(".md"):
        return None
    try:
        return str(plugin_path(item))
    except Rejected:
        return None


def strings(value: Json) -> Iterator[str]:
    """Each string value in a JSON value, at any depth. The key of an object names a field."""
    match value:
        case str():
            yield value
        case list():
            for item in value:
                yield from strings(item)
        case dict():
            for item in value.values():
                yield from strings(item)
        case None | bool() | int() | float():
            return


def referenced(
    path: str, fields: Mapping[str, Json], path_fields: Container[str], root_name: str
) -> bool:
    """Whether a string in the fields of a manifest or an entry names the file.

    `agents` is apart, because `agent_paths` reads it, and the projection takes the file out of it.
    The root of the plugin counts as a string of its own, for a host that reads all of it. A value
    of one of the `path_fields`, or an item of its list, is a path also when it is one word.
    """
    read = {key: value for key, value in fields.items() if key != AGENTS}
    values = [text for value in read.values() for text in strings(value)]
    for key, value in read.items():
        if key in path_fields:
            items = value if isinstance(value, list) else [value]
            values += ["./" + item for item in items if isinstance(item, str)]
    return any(_names(text, path, root_name) or _is_root(text, root_name) for text in values)


def require_unnamed(withheld: Mapping[str, Fate], written: JsonObject, root_name: str) -> None:
    """Reject fields that are about to be written and name a file that the output does not have.

    A withheld file that stays can have another use, but `agents` may not name it. The root of the
    plugin is always there, so it names no missing file.
    """
    for path, decided in withheld.items():
        match decided:
            case Fate.REMOVED:
                looked_at: Json = written
            case Fate.COPIED | Fate.UNLISTED | Fate.CONFLICT:
                looked_at = written.get(AGENTS)
        for text in strings(looked_at):
            if _names(text, path, root_name):
                raise Rejected(
                    "WITHHELD_FILE_NAMED",
                    f"{text!r} would name {path}, which is no agent of the written plugin",
                )


_ROOT = "\0"
"""Stands for the root variable, so that no letter of a text can be taken for it."""
_ALONE = r"(?<![\w./\0-])"
"""No longer literal path comes before."""
_FROM_ROOT = rf"(?:{_ALONE}\./|[\0}})`%]/|\$\w+/)"
"""What says that a path follows. After a variable nobody can tell which one."""
_START = rf"(?:{_FROM_ROOT}|{_ALONE}/?)"
_END = r"(?![\w-]|[./]\w)"
_ANY_ENTRY = r"[^\s/]*[*?\[{$]"
"""A pattern or a variable at the place of one name."""
_STEP_BACK = r"(?<![\w.-])\.\.(?![\w.-])"


def _names(text: str, path: str, root_name: str) -> bool:
    """Whether a part of the text can name the file, or a directory below the root that has it.

    A name that ends a longer literal path, such as `other/agents/critic.md`, is another file. One
    word, such as `agents`, is no path, so a directory needs a `/` in its name or beside it.

    A `..` can lead to each file. Where it leads depends on where the path starts, and a longer text
    does not tell. Claude refuses a manifest path with `..`, also when the file is there.
    """
    plain, parts = _plain(text, root_name), _plain(path, root_name).split("/")
    if re.search(_START + re.escape("/".join(parts)) + _END, plain):
        return True
    if re.search(_STEP_BACK, plain) or _is_pattern_for(plain, parts):
        return True
    for depth in range(1, len(parts)):
        directory = re.escape("/".join(parts[:depth]))
        bare = _START if depth > 1 else _FROM_ROOT
        below = rf"{_START}{directory}/(?:(?![\w.-])|{_ANY_ENTRY})"
        if re.search(rf"{bare}{directory}(?![\w/-]|\.\w)|{below}", plain):
            return True
    return False


def _is_pattern_for(plain: str, parts: list[str]) -> bool:
    """Whether a word is a path that starts with a pattern, such as `**/*.md`, and can match."""
    for word in re.split(r"[\s;|&()<>=:]+", plain):
        first, slash, rest = word.removeprefix("./").partition("/")
        last = rest.rsplit("/", 1)[-1]
        matches = not last or "{" in last or any(fnmatchcase(part, last) for part in parts)
        if slash and matches and re.search(r"[*?\[{}]", first):
            return True
    return False


def _is_root(text: str, root_name: str) -> bool:
    """Whether the whole text is the root of the plugin, or a part is a pattern directly in it."""
    plain = _plain(text, root_name).strip()
    whole = re.fullmatch(rf"[.\0](?:/(?:{_ANY_ENTRY}.*)?)?", plain, re.DOTALL)
    return whole is not None or re.search(rf"\0/{_ANY_ENTRY}", plain) is not None


def _plain(text: str, root_name: str) -> str:
    """One spelling for each path in a text: no quotes, one separator, and no empty step.

    Letter case goes too, because the file system of a user may not tell it apart.
    """
    name = re.escape(root_name)
    root = rf"\$\{{{name}[^}}]*\}}|\$(?:env:)?{name}\b|%{name}%"
    plain = re.sub(root, _ROOT, normalize("NFC", text), flags=re.IGNORECASE)
    plain = re.sub(r"\\(?=[\s\"'])|[\"']", "", plain).replace("\\", "/")
    plain = re.sub(r"/(?:\.?/)+", "/", plain)
    plain = re.sub(r"(?<![\w./-])\./(?:\./)*", "./", plain)
    return plain.casefold()
