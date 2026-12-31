"""A command that uses the root variable reads as a binding only in the forms of `Word`."""

from __future__ import annotations

import json
import os
import re
import subprocess
from itertools import product
from typing import TYPE_CHECKING

import pytest
from support import ROOT as REPOSITORY

from xchg.hookbinding import (
    CHARACTER,
    ROOT,
    ROOT_NAME,
    Command,
    Run,
    SessionSource,
    SessionSources,
    SessionStart,
    Word,
)
from xchg.hosts import HOSTS
from xchg.nativehooks import Feature, HookHost, Unmodeled, names, parse, render

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from xchg.jsonvalue import Json

ASCII = [chr(code) for code in range(128)]
LEGAL = "".join(char for char in ASCII if re.fullmatch(CHARACTER, char))
EXCLUDED = [char for char in ASCII if char not in LEGAL and char != " "] + ["é", "\u00a0", "\u2028"]
METACHARACTERS = "$`;&|<>(){}*?[]!#~'\"\\\n\t="
ROOT_NAMES = ("PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT", "COPILOT_PLUGIN_ROOT", "XCHG_PLUGIN_ROOT")
EVERY = SessionSources(frozenset(SessionSource), "test")


def words(word: Word, run: str) -> list[str]:
    """The instances of a form, where each run of characters is `run`, or empty when it can be."""
    parts = [
        ([run] if part is Run.SOME else ["", run]) if isinstance(part, Run) else [part]
        for part in word.value
    ]
    return ["".join(chosen) for chosen in product(*parts)]


def commands(length: int, run: str) -> list[str]:
    """Every command of up to `length` words that uses the root variable."""
    forms = [text for word in Word for text in words(word, run)]
    listed = [
        " ".join(chosen) for size in range(1, length + 1) for chosen in product(forms, repeat=size)
    ]
    return [text for text in listed if ROOT in text]


ACCEPTED = commands(3, LEGAL)
SHORT = commands(2, "a.sh")


def native(host: HookHost, texts: Iterable[str]) -> bytes:
    """A file with one entry that starts each session for every command."""
    runs: list[Json]
    match host:
        case HookHost.CLAUDE | HookHost.CODEX:
            runs = [{"hooks": [{"type": "command", "command": text}]} for text in texts]
            return json.dumps({"hooks": {"SessionStart": runs}}).encode()
        case HookHost.COPILOT:
            runs = [{"type": "command", "bash": text} for text in texts]
            return json.dumps({"version": 1, "hooks": {"sessionStart": runs}}).encode()


def bindings(texts: Iterable[str]) -> tuple[SessionStart, ...]:
    return tuple(
        SessionStart(sources=EVERY, command=Command(text, "test"), timeout=None, status=None)
        for text in texts
    )


def spellings(host: HookHost) -> tuple[str, str]:
    root = names(host).root
    return f"${{{root}}}", f"${root}"


def test_the_generated_commands_cover_every_form_and_character() -> None:
    listed = {word for text in ACCEPTED for word in text.split(" ")}
    for form in Word:
        assert any(re.fullmatch(form.pattern, word) for word in listed), form
    assert set(LEGAL) <= set("".join(listed))


def test_no_metacharacter_is_legal() -> None:
    assert set(METACHARACTERS) <= set(EXCLUDED)


@pytest.mark.parametrize("host", HookHost)
def test_every_accepted_command_reads_back(host: HookHost) -> None:
    listed = bindings(ACCEPTED)
    written = render(host, listed)
    assert isinstance(written, bytes), written
    assert parse(host, written) == listed
    for spelling in spellings(host):
        texts = [text.replace(ROOT, spelling) for text in ACCEPTED]
        assert parse(host, native(host, texts)) == listed


def test_a_shell_expands_the_variable_in_every_accepted_command() -> None:
    """The words are arguments of `printf` here, so no word of a sample runs."""
    root = "/opt/kit"
    for spelling in spellings(HookHost.CODEX):
        script = "\n".join(
            f"printf '%s ' {text.replace(ROOT, spelling)}; echo" for text in ACCEPTED
        )
        result = subprocess.run(
            ["sh", "-s"],
            input=script,
            env={"PLUGIN_ROOT": root},
            capture_output=True,
            text=True,
            check=True,
        )
        expected = [text.replace(ROOT, root).replace('"', "") + " " for text in ACCEPTED]
        assert result.stdout.splitlines() == expected


def inserted(text: str, variable: str) -> list[str]:
    """The command with each excluded character at each place that leaves the variable whole."""
    inside = {
        place
        for found in re.finditer(re.escape(variable), text)
        for place in range(found.start() + 1, found.end())
    }
    places = [place for place in range(len(text) + 1) if place not in inside]
    return [text[:place] + char + text[place:] for place in places for char in EXCLUDED]


def rewritten(text: str, name: str) -> list[str]:
    return [
        f"{name}=/opt/x; {text}",
        f"{name}=/opt/x\n{text}",
        f"{name}=/opt/x {text}",
        f"A=1 {text}",
        f"export {name}=/opt/x && {text}",
        f"unset {name}; {text}",
        f"'{text}'",
        f"echo '{text}'",
        f"$${text}",
        f"{text} $$",
        f"{text} $HOME",
        f'cat <<"EOF"\n{text}\nEOF',
        f"cat <<EOF\n{text}\nEOF",
        f"$({text})",
        f"`{text}`",
        f"# {text}",
        f" {text}",
        f"{text} ",
        f"echo  {text}",
        text.replace(name, f"{name}_X") + f" ${{{name}:-/opt/x}}",
        text.replace(name, f"{name}_X") + f" ${{{name}%/}}",
    ]


def naming(text: str) -> list[str]:
    """Commands that name a root variable outside the forms, alone and beside an accepted one."""
    return [
        command
        for name in ROOT_NAMES
        for use in (
            f"printenv {name}",
            f"echo $(({name}))",
            f"echo ${{{name}:-x}}",
            f"env | grep {name}",
            f"python3 hooks/{name}/a.py",
        )
        for command in (use, f"{text} {name}", f"{text} && {use}", f"{use}; {text}")
    ]


def hidden() -> list[str]:
    """Commands that name a root variable with something inside the name that a shell deletes."""
    split = [(name[:place], name[place:]) for name in ROOT_NAMES for place in range(1, len(name))]
    continued = ("\\\n", "\\\n\\\n")
    return [
        *(f'echo "${a}{gap}{b}"' for a, b in split for gap in continued),
        *(f'echo "${{{a}{gap}{b}}}"' for a, b in split for gap in continued),
        *(f"cat <<EOF\n${a}{gap}{b}\nEOF" for a, b in split for gap in continued),
        *(f"printenv {a}{gap}{b}" for a, b in split for gap in (*continued, "\\", "''", '""')),
        *(f"printenv {quote}{a}{quote}{b}" for a, b in split for quote in "'\""),
    ]


def foreign(host: HookHost, text: str) -> list[str]:
    """The command with the variable of another host, or the neutral one, in place of its own."""
    return [
        text.replace(ROOT, spelling)
        for name in ROOT_NAMES
        if name != names(host).root
        for spelling in (f"${{{name}}}", f"${name}")
    ]


def test_the_shared_name_is_part_of_every_root_variable() -> None:
    known = {ROOT[2:-1], *(host.convention.root_name for host in HOSTS.values())}
    assert known <= set(ROOT_NAMES)
    assert all(ROOT_NAME in name for name in ROOT_NAMES)


@pytest.mark.parametrize("host", HookHost)
def test_no_mutation_of_an_accepted_command_reads_as_a_binding(host: HookHost) -> None:
    name = names(host).root
    mutations = [
        mutation
        for variable in spellings(host)
        for text in (accepted.replace(ROOT, variable) for accepted in SHORT)
        for mutation in (*inserted(text, variable), *rewritten(text, name), *naming(text))
    ]
    mutations += [mutation for text in SHORT for mutation in foreign(host, text)]
    entries = parse(host, native(host, mutations))
    assert len(entries) == len(mutations) > len(EXCLUDED) * len(SHORT)
    bound = [
        text
        for text, entry in zip(mutations, entries, strict=True)
        if not (isinstance(entry, Unmodeled) and entry.feature is Feature.ROOT_VARIABLE)
    ]
    assert bound == []


def test_a_shell_finds_the_variable_in_every_hidden_name() -> None:
    listed = hidden()
    result = subprocess.run(
        ["sh", "-s"],
        input="\n".join(listed),
        env={"PATH": os.defpath, **dict.fromkeys(ROOT_NAMES, "/opt/kit")},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.splitlines() == ["/opt/kit"] * len(listed)


@pytest.mark.parametrize("host", HookHost)
def test_no_hidden_name_of_a_root_variable_reads_as_a_binding(host: HookHost) -> None:
    listed = hidden()
    entries = parse(host, native(host, listed))
    bound = [
        text
        for text, entry in zip(listed, entries, strict=True)
        if not (isinstance(entry, Unmodeled) and entry.feature is Feature.ROOT_VARIABLE)
    ]
    assert bound == []


def stated_commands(value: Json) -> list[str]:
    match value:
        case dict():
            own = [value[key] for key in ("command", "bash") if key in value]
            nested = [text for item in value.values() for text in stated_commands(item)]
            return [text for text in own if isinstance(text, str)] + nested
        case list():
            return [text for item in value for text in stated_commands(item)]
        case _:
            return []


def authored() -> Sequence[str]:
    """The commands with a root variable in the hook files that the cases convert."""
    files = (REPOSITORY / "conformance/cases").glob("*/input/**/*hooks.json")
    texts = {text for path in files for text in stated_commands(json.loads(path.read_bytes()))}
    return sorted(text for text in texts if ROOT_NAME in text)


def test_every_command_of_the_cases_reads_as_a_binding() -> None:
    listed = authored()
    assert listed
    for text in listed:
        host = HookHost.CLAUDE if "CLAUDE_PLUGIN_ROOT" in text else HookHost.CODEX
        braced, plain = spellings(host)
        neutral = text.replace(braced, ROOT).replace(plain, ROOT)
        assert parse(host, native(host, [text])) == bindings([neutral])
