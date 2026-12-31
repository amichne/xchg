"""A command that uses the root variable reads as a binding only in the forms of `Word`."""

from __future__ import annotations

import json
import os
import re
import subprocess
from itertools import product
from string import ascii_letters, digits
from typing import TYPE_CHECKING

import pytest
from support import ROOT as REPOSITORY

from xchg.hookbinding import (
    NEUTRAL_NAME,
    ROOT_NAME,
    Command,
    EverySource,
    Part,
    Payload,
    Root,
    SessionStart,
    Word,
)
from xchg.hosts import HOSTS
from xchg.jsonvalue import dumps
from xchg.nativehooks import (
    Exact,
    Feature,
    HookHost,
    NoTool,
    Rendered,
    Unmodeled,
    names,
    parse,
    render,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path

    from xchg.jsonvalue import Json

# Both alphabets are written out. Taken from the grammar, they would widen together with it.
LEGAL = ascii_letters + digits + "_./-"
PRINTABLE = "!\"#$%&'()*+,:;<=>?@[\\]^`{|}~"
CONTROLS = [chr(code) for code in (*range(32), 127)]
EXCLUDED = [*PRINTABLE, *CONTROLS, "é", "\u0663", "\u00a0", "\u2028"]
"""No character here is legal. The space is absent, because it separates two words."""
ROOT_NAMES = ("PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT", "COPILOT_PLUGIN_ROOT", "XCHG_PLUGIN_ROOT")


def words(word: Word, run: str) -> list[str]:
    """The instances of a form, where each run of characters is `run`, or empty when it can be."""
    return ["".join(chosen) for chosen in product(*(choices(part, run) for part in word.value))]


def choices(part: Part | str, run: str) -> list[str]:
    match part:
        case Part.ANY:
            return ["", run]
        case Part.SOME:
            return [run]
        case Part.ROOT:
            return [root.neutral for root in Root]
        case str():
            return [part]


def commands(length: int, run: str) -> list[str]:
    """Every command of up to `length` words that uses the root variable."""
    forms = [text for word in Word for text in words(word, run)]
    listed = [
        " ".join(chosen) for size in range(1, length + 1) for chosen in product(forms, repeat=size)
    ]
    return [text for text in listed if NEUTRAL_NAME in text]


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


def bindings(host: HookHost, texts: Iterable[str]) -> tuple[SessionStart, ...]:
    """What the file of `native` reads as."""
    match host:
        case HookHost.CLAUDE | HookHost.CODEX:
            payload = Payload.SNAKE_CASE
        case HookHost.COPILOT:
            payload = Payload.CAMEL_CASE
    return tuple(
        SessionStart(
            sources=EverySource(),
            payload=payload,
            command=Command(text, "test"),
            timeout=None,
            status=None,
        )
        for text in texts
    )


def exact(listed: Iterable[SessionStart]) -> tuple[Exact, ...]:
    return tuple(Exact(binding, NoTool.NO_TOOL) for binding in listed)


def renamed(text: str, name: str, own: str = NEUTRAL_NAME) -> str:
    """The command with another root variable, in the spellings of the original."""
    for root in Root:
        text = text.replace(root.of(own), root.of(name))
    return text


def test_the_generated_commands_cover_every_form_and_character() -> None:
    listed = {word for text in ACCEPTED for word in text.split(" ")}
    for form in Word:
        assert any(re.fullmatch(form.pattern, word) for word in listed), form
    assert set(LEGAL) <= set("".join(listed))


def test_the_two_alphabets_and_the_space_are_all_of_ascii() -> None:
    ascii_only = [char for char in EXCLUDED if char.isascii()]
    assert sorted([*LEGAL, *ascii_only, " "]) == [chr(code) for code in range(128)]


@pytest.mark.parametrize("host", HookHost)
def test_every_accepted_command_reads_back(host: HookHost) -> None:
    listed = bindings(host, ACCEPTED)
    written = render(host, listed)
    assert isinstance(written, Rendered), written
    assert parse(host, written.data) == exact(listed)


@pytest.mark.parametrize("host", HookHost)
def test_a_file_of_accepted_commands_is_written_back_byte_for_byte(host: HookHost) -> None:
    data = dumps(
        json.loads(
            native(host, [renamed(text, names(host).root.written.native) for text in ACCEPTED])
        )
    )
    entries = parse(host, data)
    listed = [entry.binding for entry in entries if isinstance(entry, Exact)]
    assert len(listed) == len(entries) == len(ACCEPTED)
    assert render(host, listed) == Rendered(data, ())


def expanded(text: str, root: str) -> str:
    """What a shell gives for an accepted command, where `root` is the plugin's directory."""
    for spelling in Root:
        text = text.replace(spelling.neutral, root)
    return text.replace('"', "")


def test_a_shell_expands_the_variable_in_every_accepted_command() -> None:
    """The words are arguments of `printf` here, so no word of a sample runs."""
    root = "/opt/kit"
    result = subprocess.run(
        ["sh", "-s"],
        input="\n".join(f"printf '%s ' {renamed(text, ROOT_NAME)}; echo" for text in ACCEPTED),
        env={ROOT_NAME: root},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.splitlines() == [f"{expanded(text, root)} " for text in ACCEPTED]


PROGRAM = """#!/bin/sh
printf '%s\\n' "$0" "$@"
"""


@pytest.mark.parametrize("host", HookHost)
def test_a_shell_runs_the_first_word_with_the_expanded_words(
    host: HookHost, tmp_path: Path
) -> None:
    """Each command runs alone, as a host runs it, and the program reports what it received."""
    kit, single, name = tmp_path / "kit", tmp_path / "single", names(host).root.written.native
    paths = ("a.sh", "hooks/a-b_C.9")
    for program in (single, *(kit / path for path in paths)):
        program.parent.mkdir(parents=True, exist_ok=True)
        _ = program.write_text(PROGRAM)
        program.chmod(0o755)
    ran: set[str] = set()
    for path in paths:
        for text in commands(2, path):
            first = expanded(text.split(" ")[0], "")
            if first == "/":
                continue  # A path that ends in a slash is a directory, so no program has it.
            # Where the first word is the variable alone, the variable itself names a program.
            root = str(kit if first else single)
            result = subprocess.run(
                ["/bin/sh", "-c", renamed(text, name)],
                cwd=kit,
                env={name: root, "PATH": str(kit)},
                capture_output=True,
                text=True,
                check=True,
            )
            program, *arguments = expanded(text, root).split(" ")
            # A shell finds a name without a slash through PATH.
            found = program if "/" in program else f"{kit}/{program}"
            assert result.stdout.splitlines() == [found, *arguments], text
            ran.add(text.split(" ")[0])
    forms = {form for form in Word for word in ran if re.fullmatch(form.pattern, word)}
    assert forms == set(Word)


def inserted(text: str, name: str) -> list[str]:
    """The command with each excluded character at each place that leaves the variable whole."""
    inside = {
        place
        for found in re.finditer("|".join(re.escape(root.of(name)) for root in Root), text)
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
    """The command with a variable that the host does not have, or with the neutral one."""
    own = {name.native for name in names(host).root.all}
    return [renamed(text, name) for name in ROOT_NAMES if name not in own]


def test_the_shared_name_is_part_of_every_root_variable() -> None:
    known = {NEUTRAL_NAME, *(host.convention.root_name for host in HOSTS.values())}
    assert known <= set(ROOT_NAMES)
    assert all(ROOT_NAME in name for name in ROOT_NAMES)


@pytest.mark.parametrize("host", HookHost)
def test_no_mutation_of_an_accepted_command_reads_as_a_binding(host: HookHost) -> None:
    name = names(host).root.written.native
    mutations = [
        mutation
        for text in (renamed(accepted, name) for accepted in SHORT)
        for mutation in (*inserted(text, name), *rewritten(text, name), *naming(text))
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
        neutral = renamed(text, NEUTRAL_NAME, own=names(host).root.written.native)
        assert parse(host, native(host, [text])) == exact(bindings(host, [neutral]))
