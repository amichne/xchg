"""The form of `conformance/pi-extension/hooks`, which states what the Pi extension does with a hook.

`instructions.json` beside it states what the extension does with an instruction.

The tests in `tests/piruntime` run each case. These tests read the same files without JavaScript, so
another reader can rely on their form.
"""

from __future__ import annotations

import copy
import json
import re
from collections import Counter
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING, Any

import pytest
from support import ROOT

from xchg.hookbinding import Event, SessionSource, Tool
from xchg.jsonvalue import IDENTITY, Rejected, array, exact, load, member, obj, string, text, texts

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from xchg.jsonvalue import Json, JsonObject

CONTRACT = ROOT / "conformance/pi-extension/hooks"
GUIDANCE = "../instructions.json"
SECTION = re.compile(r"xchg-[a-z0-9_-]+")
FILES = {
    Event.PRE_TOOL: "pre-tool.json",
    Event.PROMPT_SUBMIT: "prompt-submit.json",
    Event.SESSION_START: "session-start.json",
    Event.STOP: "stop.json",
}


class OwnRule(StrEnum):
    """Whether the page of Claude Code states the rule of a case."""

    NONE = "NONE"
    DIFFERS = "DIFFERS"
    UNSTATED = "UNSTATED"


class User(StrEnum):
    """What the user does with the question of a hook."""

    AGREES = "AGREES"
    DECLINES = "DECLINES"
    ABSENT = "ABSENT"


class Source(StrEnum):
    """The JSON file that has a shape of Pi."""

    RECORDED = "recorded.json"
    FROM_SOURCE = "from-source.json"


NATIVE = {
    "PreToolUse": {"tool_name", "tool_input", "tool_use_id"},
    "UserPromptSubmit": {"prompt"},
    "SessionStart": {"source"},
    "Stop": {"stop_hook_active", "last_assistant_message"},
}
"""The fields that each event adds to the payload."""
SESSIONLESS = {"session_id", "transcript_path", "cwd", "hook_event_name"}
INPUTS = {
    "Write": {"file_path": str, "content": str},
    "Edit": {"file_path": str, "old_string": str, "new_string": str},
    "Bash": {"command": str, "timeout": int},
}
MAY_MISS = {"last_assistant_message", "timeout"}
OUTCOMES = {
    Event.PRE_TOOL: {
        "RUN": {"context", "notified", "endsTurn", "asked"},
        "BLOCK": {"reason", "notified", "endsTurn", "asked"},
    },
    Event.PROMPT_SUBMIT: {"ACCEPT": {"context", "notified"}, "REFUSE": {"notified"}},
    Event.SESSION_START: {"START": {"context", "notified"}},
    Event.STOP: {"CONTINUE": {"reason", "notified"}, "SETTLE": {"notified"}},
}
RESULTS = {
    "RAN": {"exit", "stdout", "stderr"},
    "SIGNALLED": {"signal"},
    "SYSTEM_ERROR": set[str](),
    "TIMED_OUT": {"seconds"},
    "SESSION_ENDED": set[str](),
    "ABORTED": set[str](),
}


def shapes(part: str) -> set[str]:
    """The names of the events, the sessions or the entries that the two files have."""
    return {name for file in Source for name in json.loads((CONTRACT / file).read_bytes())[part]}


SHAPES = {part: shapes(part) for part in ("events", "sessions", "history")}


def bad(where: str, what: str) -> Rejected:
    return Rejected("INVALID_SHAPE", f"{where} {what}")


def fields(raw: Json, names: set[str], where: str, optional: set[str] | None = None) -> JsonObject:
    """An object with these fields and no other one."""
    value = exact(obj(raw, where), names | (optional or set()), where)
    if missing := sorted(names - set(value)):
        raise bad(where, f"has no field {missing[0]!r}")
    return value


def tagged(raw: Json, kinds: dict[str, set[str]], where: str) -> tuple[str, JsonObject]:
    kind = text(obj(raw, where).get("type"), where)
    if kind not in kinds:
        raise bad(where, f"has the type {kind!r}")
    return kind, fields(raw, {"type", *kinds[kind]}, where)


def whole(raw: Json, least: int, where: str) -> None:
    if type(raw) is not int or raw < least:
        raise bad(where, "is no whole number in its range")


def truth(raw: Json, where: str) -> None:
    if type(raw) is not bool:
        raise bad(where, "is not true or false")


def known(part: str, raw: Json, where: str) -> None:
    if (name := text(raw, where)) not in SHAPES[part]:
        raise bad(where, f"names {name!r}, which {part} does not have")


def stated(raw: Json, where: str, *, system: bool) -> None:
    """One string, or a list of parts. Only an expectation can have a text of the system."""
    if isinstance(raw, str):
        return
    for part in array(raw, where):
        if isinstance(part, str):
            continue
        kinds = {"FILL": {"text", "times"}} | ({"SYSTEM_TEXT": set[str]()} if system else {})
        kind, value = tagged(part, kinds, where)
        if kind == "FILL":
            _ = text(value["text"], where)
            whole(value["times"], 1, where)


def history(raw: Json, where: str) -> None:
    """Entries of the active branch, and those of a branch that the user left.

    The second starts after the first entry of the first, and Pi wrote it before the rest of it.
    """
    for entries in fields(raw, {"active", "abandoned"}, where).values():
        for name in array(entries, where):
            known("history", name, where)


def result(raw: Json, where: str) -> None:
    kind, value = tagged(raw, RESULTS, where)
    match kind:
        case "RAN":
            whole(value["exit"], 0, where)
            stated(value["stdout"], where, system=False)
            stated(value["stderr"], where, system=False)
        case "SIGNALLED":
            if re.fullmatch("SIG[A-Z]+", text(value["signal"], where)) is None:
                raise bad(where, "names no signal")
        case "TIMED_OUT":
            whole(value["seconds"], 1, where)
        case _:
            pass


def outcome(raw: Json, event: Event, where: str) -> None:
    _, value = tagged(raw, OUTCOMES[event], where)
    for name in value.keys() & {"reason", "context"}:
        stated(value[name], where, system=True)
    for each in array(value["notified"], where):
        stated(each, where, system=True)
    if event is Event.PRE_TOOL:
        truth(value["endsTurn"], where)
        _ = texts(value["asked"], where)


def decision(event: Event, raw: Json) -> str:
    """One case of `decisions`, and its name.

    The results are those of hooks of one plugin, in the order of its data file. The first ends
    last, so the outcome cannot depend on the order of the ends.
    """
    names = {"name", "row", "rule", "results", "expected"}
    more = {Event.PRE_TOOL: {"user"}, Event.STOP: {"history"}}.get(event, set())
    value = fields(raw, names, "case", more)
    name = text(value["name"], "name")
    _ = text(value["row"], name)
    rule = fields(value["rule"], {"page", "ownRule"}, name)
    for line in array(rule["page"], name):
        whole(line, 1, name)
    if member(OwnRule, rule["ownRule"], name) is not OwnRule.UNSTATED and not rule["page"]:
        raise bad(name, "names no line of the page")
    results = array(value["results"], name)
    if not results:
        raise bad(name, "has no result")
    for each in results:
        result(each, name)
    if "user" in value:
        _ = member(User, value["user"], name)
    if "history" in value:
        history(value["history"], name)
    outcome(value["expected"], event, name)
    return name


def hook(raw: Json, where: str) -> None:
    event = member(Event, obj(raw, where).get("event"), where)
    extra = {Event.PRE_TOOL: {"tool"}, Event.SESSION_START: {"sources"}}.get(event, set())
    value = fields(raw, {"event", *extra}, where)
    if "tool" in value:
        _ = member(Tool, value["tool"], where)
    if "sources" in value:
        kind, sources = tagged(value["sources"], {"EVERY": set(), "ONLY": {"names"}}, where)
        for name in array(sources["names"], where) if kind == "ONLY" else ():
            _ = member(SessionSource, name, where)


def payload(raw: Json, where: str) -> None:
    """What the command reads.

    `{cwd}` is the directory of the session, `{parent}` the one above it, and `{home}` that of the
    user. Each can only start a text.
    """
    native = text(obj(raw, where).get("hook_event_name"), where)
    if native not in NATIVE:
        raise bad(where, f"has the event {native!r}")
    own = NATIVE[native]
    value = fields(raw, SESSIONLESS | (own - MAY_MISS), where, own & MAY_MISS)
    strings = dict(value)
    if "stop_hook_active" in strings:
        truth(strings.pop("stop_hook_active"), where)
    if "tool_input" in strings:
        tool = text(value["tool_name"], where)
        if tool not in INPUTS:
            raise bad(where, f"has the tool {tool!r}")
        kinds = INPUTS[tool]
        given = fields(strings.pop("tool_input"), set(kinds) - MAY_MISS, where, set(kinds))
        for name, item in given.items():
            if type(item) is not kinds[name]:
                raise bad(where, f"has a wrong type in {name}")
            if kinds[name] is str:
                strings[f"tool_input.{name}"] = item
    for item in strings.values():
        said = string(item, where)
        if re.search(r"\{\w+\}", re.sub(r"^\{(?:cwd|parent|home)\}", "", said)):
            raise bad(where, f"has a name for a directory in a wrong place: {said!r}")


def mapping(raw: Json) -> str:
    """One case of `payloads.json`, and its name."""
    names = {"name", "hook", "event", "session", "history", "expected"}
    value = fields(raw, names, "case")
    name = text(value["name"], "name")
    hook(value["hook"], name)
    kind, sent = tagged(value["event"], {"RECORDED": {"name"}, "CHANGED": {"name", "input"}}, name)
    known("events", sent["name"], name)
    if kind == "CHANGED":
        # A model can write any input, so its fields are open.
        _ = obj(sent["input"], name)
    known("sessions", value["session"], name)
    history(value["history"], name)
    kind, expected = tagged(value["expected"], {"RUNS": {"payloads"}, "BLOCKED": {"reason"}}, name)
    if kind == "RUNS":
        for each in array(expected["payloads"], name):
            payload(each, name)
    else:
        stated(expected["reason"], name, system=True)
    return name


def source(raw: Json, file: Source) -> None:
    """A file with shapes of Pi. Each of them says which run or which declaration it is from."""
    origin = {Source.RECORDED: "run", Source.FROM_SOURCE: "source"}[file]
    value = fields(raw, {"note", "events", "sessions", "history"}, file)
    _ = texts(value["note"], file)
    for name, each in obj(value["events"], file).items():
        shape = fields(each, {origin, "event"}, name)
        _ = text(shape[origin], name)
        _ = text(obj(shape["event"], name).get("type"), name)
    for name, each in obj(value["sessions"], file).items():
        shape = fields(each, {origin, "header", "env"}, name, {"file"})
        _ = text(shape[origin], name)
        header = {"type", "version", "id", "timestamp", "cwd"}
        _ = fields(shape["header"], header, name, {"parentSession"})
        for variable in texts(shape["env"], name):
            if re.fullmatch(r"\w+=.*", variable) is None:
                raise bad(name, "has a variable without a value")
        if "file" in shape:
            _ = text(shape["file"], name)
    for name, each in obj(value["history"], file).items():
        held = "entry" if "entry" in obj(each, name) else "message"
        shape = fields(each, {origin, held}, name)
        _ = text(shape[origin], name)
        _ = obj(shape[held], name)


def guidance(raw: Json) -> str:
    """One case of `instructions.json`, and its name."""
    value = fields(raw, {"name", "plugin", "files", "session", "prompt", "expected"}, "case")
    name = text(value["name"], "name")
    if IDENTITY.fullmatch(text(value["plugin"], name)) is None:
        raise bad(name, "names no plugin")
    if not [string(each, name) for each in array(value["files"], name)]:
        raise bad(name, "has no file")
    known("sessions", value["session"], name)
    prompts = {"OF_PI": set[str](), "REPLACED": {"text"}, "SHARED": {"section", "text"}}
    _, prompt = tagged(value["prompt"], prompts, name)
    if "text" in prompt:
        _ = string(prompt["text"], name)
    kinds = {"SECTION": {"section", "text"}, "PROMPT": {"text"}, "NOTHING": set[str]()}
    _, expected = tagged(value["expected"], kinds, name)
    for each in expected.values():
        _ = text(each, name)
    for each in (prompt, expected):
        if "section" in each and SECTION.fullmatch(text(each["section"], name)) is None:
            raise bad(name, "has a section that Pi refuses")
    return name


def document(name: str) -> JsonObject:
    return obj(load((CONTRACT / name).read_bytes(), name), name)


def cases() -> Iterator[tuple[str, Callable[[Json], str], Json]]:
    """Each case with its file and the function that reads it."""
    for event, file in FILES.items():
        value = fields(document(f"decisions/{file}"), {"event", "cases"}, file)
        assert value["event"] == event.value
        for case in array(value["cases"], file):
            yield file, partial(decision, event), case
    value = fields(document("payloads.json"), {"cases"}, "payloads.json")
    for case in array(value["cases"], "payloads.json"):
        yield "payloads.json", mapping, case
    value = fields(document(GUIDANCE), {"cases"}, GUIDANCE)
    for case in array(value["cases"], GUIDANCE):
        yield GUIDANCE, guidance, case


def repeated(names: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The names that one file has more than once."""
    return [name for name, count in Counter(names).items() if count > 1]


def test_the_directory_has_these_files_alone() -> None:
    found = {str(each.relative_to(CONTRACT)) for each in CONTRACT.rglob("*") if each.is_file()}
    assert found == {"payloads.json", *Source, *(f"decisions/{name}" for name in FILES.values())}
    assert set(FILES) == set(Event)


def test_each_case_has_its_form_and_a_name_of_its_own() -> None:
    names = [(file, read(case)) for file, read, case in cases()]
    assert {file for file, _ in names} == {"payloads.json", GUIDANCE, *FILES.values()}
    assert repeated(names) == []
    assert repeated([*names, names[0]]) == [names[0]]


def without_enum(value: Json, *at: str | int) -> Iterator[tuple[tuple[str | int, ...], Json]]:
    """The value with a string outside its closed set, for each string of one, and its place."""
    match value:
        case dict():
            for key, item in value.items():
                if (*at, key) == ("event", "input"):
                    continue
                if key in CLOSED and isinstance(item, str):
                    yield (*at, key), {**value, key: "OTHER"}
                for place, other in without_enum(item, *at, key):
                    yield place, {**value, key: other}
        case list():
            for i, item in enumerate(value):
                for place, other in without_enum(item, *at, i):
                    yield place, [*value[:i], other, *value[i + 1 :]]
        case _:
            pass


def test_a_fault_in_an_instruction_case_is_refused() -> None:
    case = obj(array(document(GUIDANCE)["cases"], GUIDANCE)[0], GUIDANCE)
    refused: JsonObject = {**obj(case["expected"], GUIDANCE), "section": "xchg-My"}
    others: list[tuple[JsonObject, str]] = [
        ({**case, "plugin": "my craft"}, "names no plugin"),
        ({**case, "files": []}, "has no file"),
        ({**case, "expected": refused}, "a section that Pi refuses"),
    ]
    _ = guidance(case)
    for other, cause in others:
        with pytest.raises(Rejected, match=cause):
            _ = guidance(other)


CLOSED = {"type", "ownRule", "user", "event", "tool", "session", "hook_event_name", "tool_name"}
"""The fields of a case whose text is from a closed set."""


def test_a_text_outside_its_closed_set_is_refused() -> None:
    seen: set[str | int] = set()
    for _, read, case in cases():
        for place, other in without_enum(case):
            seen.add(place[-1])
            with pytest.raises(Rejected):
                _ = read(other)
    assert seen == CLOSED


@pytest.mark.parametrize("file", Source)
def test_each_shape_of_pi_has_its_form(file: Source) -> None:
    source(document(file), file)


@pytest.mark.parametrize("file", Source)
def test_a_fault_in_a_shape_of_pi_is_refused(file: Source) -> None:
    """Each field of the file, of an event, a session and an entry. Below them Pi has the say."""
    whole_file = document(file)
    others: list[JsonObject] = [{**whole_file, "unknown": 1}]
    others += [{k: v for k, v in whole_file.items() if k != name} for name in whole_file]
    for part in SHAPES:
        shapes_of_part = obj(whole_file[part], part)
        for name, each in shapes_of_part.items():
            shape = obj(each, name)
            changed: list[JsonObject] = [
                {**shape, "unknown": 1},
                *({**shape, key: None} for key in shape),
            ]
            changed += [
                {k: v for k, v in shape.items() if k != key} for key in shape.keys() - {"file"}
            ]
            for other in changed:
                others.append({**whole_file, part: {**shapes_of_part, name: other}})
    for other in others:
        with pytest.raises(Rejected):
            source(other, file)


def test_no_shape_has_two_authors() -> None:
    for part in SHAPES:
        recorded, unrecorded = (obj(document(file)[part], part) for file in Source)
        assert recorded.keys() & unrecorded.keys() == set()


def objects(value: Json, *at: str | int) -> Iterator[tuple[str | int, ...]]:
    """The place of each object of a case, except below the input that a model writes."""
    match value:
        case dict():
            yield at
            for key, item in value.items():
                if (*at, key) != ("event", "input"):
                    yield from objects(item, *at, key)
        case list():
            for i, item in enumerate(value):
                yield from objects(item, *at, i)
        case _:
            pass


def faults(case: Json) -> Iterator[tuple[str, Json]]:
    """The case with one fault: an unknown field, one that is absent, or a value of another type."""
    for at in objects(case):

        def changed(change: Callable[[Any], object], at: tuple[str | int, ...] = at) -> Json:
            other: Any = copy.deepcopy(case)
            held = other
            for step in at:
                held = held[step]
            _ = change(held)
            return other

        yield f"{at} with more", changed(lambda held: held.update({"unknown": 1}))
        here: Any = case
        for step in at:
            here = here[step]
        for key in here:
            if key not in {*MAY_MISS, "user", "history"}:
                yield f"{at} without {key}", changed(lambda held, key=key: held.pop(key))
            yield (
                f"{at} with null in {key}",
                changed(lambda held, key=key: held.update({key: None})),
            )


def test_a_fault_at_any_place_of_any_case_is_refused() -> None:
    accepted: list[str] = []
    count = 0
    for _, read, case in cases():
        for name, other in faults(case):
            count += 1
            try:
                accepted.append(f"{read(other)}: {name}")
            except Rejected:
                continue
    assert accepted == []
    assert count > 0
