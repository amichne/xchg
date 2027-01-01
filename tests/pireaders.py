"""What Pi and its `pi-subagents` package read in a file, ported from their sources for the tests.

`substituted` follows `substituteArgs` of Pi 1.12.0. `profile` follows `parseFrontmatter` of
pi-subagents 0.91.0, which is no YAML reader. Both are JavaScript, so a pattern here names the
characters that `.`, `\\s`, and `^` mean there.
"""

from __future__ import annotations

import re

SPACE = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
LINE_ENDS = "\n\r\u2028\u2029"
_TOKEN = re.compile(
    r"\$\{([0-9]+|ARGUMENTS|@):-([^}]*)\}|\$\{@:([0-9]+)(?::([0-9]+))?\}|\$(ARGUMENTS|@|[0-9]+)"
)
_KEY = re.compile(rf"([A-Za-z0-9_-]+):[{SPACE}]*([^{LINE_ENDS}]*)")
_DEPTH = re.compile(rf"(?:^|(?<=[{LINE_ENDS}]))[ \t]+(?=[^{SPACE}])")


def substituted(body: str, arguments: list[str]) -> str:
    """The prompt that the model gets for these arguments."""
    everything = " ".join(arguments)

    def at(number: str) -> str:
        index = int(number) - 1
        return arguments[index] if 0 <= index < len(arguments) else ""

    def value(token: re.Match[str]) -> str:
        target, default, start, length, simple = token.groups()
        if target:
            return (everything if target in {"@", "ARGUMENTS"} else at(target)) or default
        if start:
            first = max(int(start) - 1, 0)
            return " ".join(arguments[first : first + int(length) if length else None])
        return everything if simple in {"@", "ARGUMENTS"} else at(simple)

    return _TOKEN.sub(value, body)


def profile(content: str) -> tuple[dict[str, str], str]:
    """The header and the body of a profile. Only the list keys differ, and no test quotes those."""
    text = content.replace("\r\n", "\n")
    end = text.index("\n---", 3)
    header: dict[str, str] = {}
    key, block, literal = "", list[str](), False

    def flush() -> None:
        if key:
            header[key] = _block(block, literal=literal)

    for line in text[4:end].split("\n"):
        trimmed = line.strip(_characters())
        if trimmed.startswith("#") and not literal:
            continue
        if key and (line[:1] in set(_characters()) or not trimmed):
            block.append(line)
            continue
        flush()
        key, block, literal = "", [], False
        found = _KEY.fullmatch(line)
        if found is None:
            continue
        raw = found[2].strip(_characters())
        quoted = raw[:1] in {'"', "'"} and raw.endswith(raw[:1])
        value = raw[1:-1] if quoted else raw
        assert quoted or raw not in {">", ">-"}, "xchg writes no folded text"
        if not value or (not quoted and raw in {"|", "|-"}):
            key, literal = found[1], bool(value)
        else:
            header[found[1]] = value
    flush()
    return header, text[end + 4 :].strip(_characters())


def _block(lines: list[str], *, literal: bool) -> str:
    assert literal or not any(lines), "xchg writes no nested value"
    raw = "\n".join(lines)
    depth = _DEPTH.search(raw)
    if depth is None:
        return raw
    start = re.compile(rf"(?:^|(?<=[{LINE_ENDS}])){depth[0]}")
    return start.sub("", raw).removeprefix("\n")


def _characters() -> str:
    """Each character that JavaScript trims."""
    return SPACE.replace("\u2000-\u200a", "".join(map(chr, range(0x2000, 0x200B))))


def names(value: str) -> list[str]:
    """`parseFrontmatterList` for a value on one line."""
    item = re.fullmatch(rf"-[{SPACE}]+(.+)", value.strip(_characters()))
    assert item is None, "xchg writes no list item"
    return [name for name in (part.strip(_characters()) for part in value.split(",")) if name]
