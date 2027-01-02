"""The Python codec and the Pkl schema accept and reject the same Pi extension data files.

`invalid` holds documents whose parsed JSON value is illegal. `invalid-bytes` holds those that a
JSON parser can turn into a legal value, such as one that keeps the last of two equal fields.
Both refuse each file of both directories.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import pytest
from support import ROOT, pkl_check, pkl_eval

from xchg import piextension
from xchg.hookbinding import Command, Payload, PreTool, Seconds, Status, Stop, Tool
from xchg.jsonvalue import load
from xchg.piextension import (
    DOCUMENT,
    Argument,
    BindingsCode,
    BindingsRefusal,
    EntryName,
    Environment,
    EnvName,
    EnvValue,
    HeaderName,
    Headers,
    HeaderValue,
    Http,
    Inside,
    InstructionRef,
    McpFile,
    NamedBindings,
    PiExtension,
    PluginName,
    PluginPath,
    PluginRoot,
    Program,
    Reason,
    Refusal,
    Refused,
    Runtime,
    ServerName,
    Stdio,
    Unstated,
    Url,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from xchg.jsonvalue import Json

DOCUMENTS = ROOT / "conformance/pi-extension"
VALID = sorted((DOCUMENTS / "valid").glob("*.json"))
REFUSED_DIRECTORIES = ("invalid", "invalid-bytes")
EXPECTED: dict[str, dict[str, str]] = {
    f"{directory}/{name}": expected
    for directory in REFUSED_DIRECTORIES
    for name, expected in json.loads((DOCUMENTS / directory / "expected.json").read_bytes()).items()
}
REPAIRED = {
    "The document is not UTF-8": (
        "encoded-surrogate",
        "invalid-utf-8-in-name",
        "invalid-utf-8-in-text",
        "overlong-slash",
    ),
    "An object has one field twice": (
        "repeated-equal-field",
        "repeated-field",
        "repeated-field-in-binding",
        "repeated-field-in-other-spelling",
        "repeated-field-in-server",
        "repeated-variable",
    ),
}
"""What `schema/Document.pkl` says about each file that Pkl's text read or parser would repair."""
SAID = {f"invalid-bytes/{name}.json": said for said, names in REPAIRED.items() for name in names}
OWNERS = (
    (r"\$", "CheckPiExtension#extension", "PiExtension#PiExtension"),
    (r"\$\.instructions\[\d+\]", "CheckPiExtension#instruction", "PiExtension#InstructionRef"),
    (r"\$\.hooks\[\d+\]", "CheckPiExtension#hook", "PiExtension#NamedBindings"),
    (r"\$\.hooks\[\d+\]\.bindings", "CheckHooks#document", "Hooks#HookBindings"),
    (r"\$\.hooks\[\d+\]\.bindings\.bindings\[\d+\]", "CheckHooks#binding", "Hooks#Binding"),
    (r"\$\.hooks\[\d+\]\.bindings.*\.sources", "CheckHooks#sources", "Hooks#OnlySources"),
    (r"\$\.mcp\[\d+\]", "CheckPiExtension#mcpFile", "PiExtension#McpFile"),
    (r"\$\.mcp\[\d+\]\.servers\[0\]", "CheckPiExtension#stdio", "PiExtension#Stdio"),
    (r"\$\.mcp\[\d+\]\.servers\[1\]", "CheckPiExtension#http", "PiExtension#Http"),
    (r"\$\.mcp\[\d+\]\.servers\[\d+\]\.cwd", "CheckPiExtension#directory", "PiExtension#Inside"),
)
"""For each object of a document, the function that reads it and the class that holds it. In each
invalid document, the first server is a process and the second one has a URL."""
SHARED = re.compile(
    r"Document#|CheckPiExtension#(?:fields|items|pairs|bounded)\b|CheckHooks#fields\b"
)
"""The functions that read a part of every object. The next location tells which object it was."""
LOCATION = re.compile(r"^at xchg\.(.+?) \(", re.MULTILINE)


def owner(at: str) -> tuple[str, str] | None:
    return next(((read, held) for form, read, held in OWNERS if re.fullmatch(form, at)), None)


def split(at: str) -> tuple[str, str]:
    """The place of an object or a list, and the last step below it."""
    found = re.fullmatch(r"(.*?)(?:\.(\w+)|\[(\d+|\".*\")\])", at)
    assert found is not None, at
    return found[1], found[2] or found[3]


def located(stderr: str) -> tuple[str, str]:
    """What the error of Pkl says, and the first location that belongs to one kind of object."""
    # The next paragraph quotes the source, which states the other rules of a type too.
    message = stderr.split("\n\n", 1)[0]
    places = (re.sub(r"\.<[^>]*>", "", place) for place in LOCATION.findall(stderr))
    return message, next((place for place in places if not SHARED.match(place)), "")


def causes(reason: str, at: str) -> set[tuple[str, str]]:
    """Each place where Pkl can find this fault, with a part of what it then says."""
    above, key = split(at)
    if reason == "DUPLICATE_NAME" and at.endswith("].name") and ".headers" not in at:
        above, key = split(split(above)[0])
        files = {("PiExtension#PiExtension.mcp", "flatMap")} if key == "servers" else set[Any]()
        return files | {(f"{holder(above)}.{key}", "isDistinctBy")}
    if reason in ("UNSERVED_PAYLOAD", "INVALID_TEXT") and at.startswith("$.hooks"):
        return {("PiExtension#NamedBindings.bindings", f"binding.{key}")}
    found: set[tuple[str, str]] = set()
    if (here := owner(at)) is not None:
        found |= {(here[0], "Expected value of type `Mapping`"), (here[0], "Unknown field: ")}
        if reason == "INVALID_BINDINGS":
            found |= {(f"{here[1]}.schemaVersion", said) for said in ("this == 3", "type `Int`")}
    while (here := owner(above)) is None:
        above, key = split(above)
    read, held = here
    if key == "type" and not above.endswith(".cwd"):
        found.add(("CheckPiExtension#server", "Unknown type of MCP server: "))
    thrown = THROWN.get(key, f": {key}")
    found |= {(read, thrown), ("CheckPiExtension#hook.bindings", f"Too long: {key}")}
    forms = (of_entry(reason, at),) if reason in ENTRIES else FORMS.get(reason, ("",))
    return found | {(f"{by}.{key}", form) for by in (read, held) for form in forms}


def of_entry(reason: str, at: str) -> str:
    """The rule for the name of an entry when its name is illegal, and else the one for its value."""
    _, step = split(at)
    name = json.loads(step) if step.startswith('"') else step
    legal, of_name, of_value = ENTRIES[reason]
    return of_value if legal.fullmatch(name) else of_name


def holder(at: str) -> str:
    here = owner(at)
    assert here is not None, at
    return here[1]


def assert_located(stderr: str, reason: str, at: str) -> None:
    """Hold the error of Pkl to the JSON path and the cause that Python gives."""
    message, place = located(stderr)
    known = WHOLE.get(reason) or (WHOLE["$"] if at == "$" else causes(reason, at))
    assert any(place == where and said in message for where, said in known), (known, stderr)


WHOLE = {
    "$": {("CheckPiExtension#document", "Expected value of type `Mapping`")},
    "INVALID_JSON": {
        ("CheckPiExtension#document", "half of a surrogate pair"),
        ("CheckPiExtension#output.value", "Error parsing JSON"),
        *(("CheckPiExtension#output.value", said) for said in REPAIRED),
    },
    "EMPTY_EXTENSION": {("PiExtension#PiExtension.mcp", "!instructions.isEmpty")},
}
"""The faults that have no place below the document."""
THROWN = {"type": "Unknown type of working directory: ", "event": "Unknown hook event: "}
"""What a check says about a key in its own words. For each other key it ends with the key."""
FORMS = {
    "INVALID_NAME": (
        "matches(Hooks.line)",
        'matches(Regex("[A-Za-z0-9]',
        "matches(serverName)",
    ),
    "INVALID_TEXT": ("matches(program)", "matches(argument)", "matches(withoutNul)"),
    "UNSAFE_PATH": ("matches(pluginPath)",),
    "INVALID_URL": ("matches(module.url)",),
    "RESERVED_NAME": ("reservedEnv", "reservedHeaders"),
    "TOO_LONG": ("length <= ", "Too long: "),
    "TOO_MANY": ("length <= mostEntries",),
    "MISSING_FIELD": ("Cannot find key", "its value is undefined", ": null"),
    "UNKNOWN_FIELD": ("Unknown field: ",),
    "WRONG_TYPE": ("Expected value of type", "must not be null", ": null"),
    "UNSUPPORTED_RUNTIME": ("this == 1",),
    "UNSUPPORTED_SCHEMA_VERSION": ("this == 1",),
}
"""The rule of the schema that each reason stands for. The other reasons have one place each."""
ENTRIES = {
    "INVALID_ENV": (EnvName.pattern, "matches(envName)", "matches(envValue)"),
    "INVALID_HEADER": (HeaderName.pattern, "matches(headerName)", "matches(headerValue)"),
}
"""The legal names of an object with free names, and the rules for a name and for a value.

A location of Pkl names a class and a field. It has no index of a list and no name of an entry, so
no table here can hold Pkl to them, and only Python's place has them.
"""


@pytest.mark.parametrize("document", VALID, ids=lambda p: p.name)
def test_python_codec_gives_a_valid_document_back_byte_for_byte(document: Path) -> None:
    data = document.read_bytes()
    extension = piextension.decode(data)
    assert isinstance(extension, PiExtension), extension
    assert piextension.encode(extension) == data


@pytest.mark.parametrize("document", VALID, ids=lambda p: p.name)
def test_pkl_schema_accepts_a_valid_document_without_changing_it(document: Path) -> None:
    result = pkl_check(document, "CheckPiExtension.pkl")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == json.loads(document.read_bytes())


def test_every_invalid_document_names_an_expected_reason() -> None:
    files = {
        f"{directory}/{path.name}"
        for directory in REFUSED_DIRECTORIES
        for path in (DOCUMENTS / directory).iterdir()
    }
    assert files == {*EXPECTED, *(f"{d}/expected.json" for d in REFUSED_DIRECTORIES)}


def test_the_invalid_documents_show_every_reason() -> None:
    bounds = {bound.reason for bound in EACH_BOUND}
    assert bounds | {Reason(each["reason"]) for each in EXPECTED.values()} == set(Reason)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_python_codec_refuses_an_invalid_document_with_its_reason_and_path(name: str) -> None:
    refusal = piextension.decode((DOCUMENTS / name).read_bytes())
    assert isinstance(refusal, Refusal)
    code = {"code": refusal.code.value} if isinstance(refusal, BindingsRefusal) else {}
    assert {"reason": refusal.reason.value, **code, "at": str(refusal.at)} == EXPECTED[name]


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_pkl_schema_rejects_an_invalid_document_at_the_same_place(name: str) -> None:
    result = pkl_check(DOCUMENTS / name, "CheckPiExtension.pkl")
    assert result.returncode != 0
    assert_located(result.stderr, EXPECTED[name]["reason"], EXPECTED[name]["at"])
    assert SAID.get(name, "") in located(result.stderr)[0]


OTHER_CAUSE = {
    "invalid/equals-in-env-name.json": ("INVALID_ENV", "$.mcp[0].servers[0].env.A"),
    "invalid/nul-in-env.json": ("INVALID_ENV", '$.mcp[0].servers[0].env["A=B"]'),
    "invalid/colon-in-header-name.json": ("INVALID_HEADER", "$.mcp[0].servers[1].headers.A"),
    "invalid/cr-in-header.json": ("INVALID_HEADER", '$.mcp[0].servers[1].headers["A:"]'),
    "invalid/drive-instruction-path.json": ("INVALID_NAME", "$.instructions[0].name"),
    "invalid/drive-cwd.json": ("UNSAFE_PATH", "$.mcp[0].source"),
    "invalid/javascript-url.json": ("INVALID_TEXT", "$.mcp[0].servers[0].command"),
    "invalid/reserved-header-Host.json": ("INVALID_HEADER", "$.mcp[0].servers[1].headers.Host"),
    "invalid/unknown-field-in-http.json": ("UNKNOWN_FIELD", "$.mcp[0].servers[0].timeout"),
    "invalid/without-args.json": ("MISSING_FIELD", "$.mcp[0].servers[0].env"),
    "invalid/camel-case-payload.json": (
        "INVALID_TEXT",
        "$.hooks[0].bindings.bindings[0].command",
    ),
}


@pytest.mark.parametrize("name", sorted(OTHER_CAUSE))
def test_an_error_of_pkl_for_another_cause_is_not_taken(name: str) -> None:
    result = pkl_check(DOCUMENTS / name, "CheckPiExtension.pkl")
    with pytest.raises(AssertionError):
        assert_located(result.stderr, *OTHER_CAUSE[name])


class Part(StrEnum):
    TEXT = "TEXT"
    KEY = "KEY"
    ITEMS = "ITEMS"


@dataclass(frozen=True)
class Bound:
    """The longest text, the longest key, or the most items at one place of a document."""

    place: tuple[str | int, ...]
    part: Part
    most: int
    prefix: str
    fill: str
    reason: Reason

    @property
    def at_most(self) -> int:
        """How often the longest legal value repeats `fill`."""
        return (
            self.most
            if self.part is Part.ITEMS
            else (self.most - len(self.prefix)) // len(self.fill)
        )

    def document(self, times: int) -> tuple[bytes, str]:
        """The document with that many, and the place that a refusal names."""
        document: Any = json.loads((DOCUMENTS / BOUNDS["document"]).read_bytes())
        found = document
        for step in self.place[:-1]:
            found = found[step]
        last = self.place[-1]
        at = DOCUMENT
        for step in self.place:
            at /= step
        text = self.prefix + self.fill * times
        match self.part:
            case Part.TEXT:
                found[last] = text
            case Part.KEY:
                found[last] = {text: "1"}
                at /= text
            case Part.ITEMS if isinstance(found[last], dict):
                found[last] = {f"A{i}": "1" for i in range(times)}
            case Part.ITEMS:
                found[last] = [_named(found[last][0], i) for i in range(times)]
                if self.place == ("mcp",):
                    for file in found[last][1:]:
                        file["servers"] = []
        return json.dumps(document).encode(), str(at)


def _named(item: Json, i: int) -> Json:
    return {**item, "name": f"n{i}"} if isinstance(item, dict) and "name" in item else item


BOUNDS = json.loads((DOCUMENTS / "bounds.json").read_bytes())
EACH_BOUND = [
    Bound(
        tuple(bound["place"]),
        Part(bound["part"]),
        bound["most"],
        bound["prefix"],
        bound["fill"],
        Reason(bound["reason"]),
    )
    for bound in BOUNDS["bounds"]
]


@pytest.mark.parametrize("bound", EACH_BOUND, ids=str)
def test_both_readers_admit_the_bound_and_refuse_one_past_it(bound: Bound, tmp_path: Path) -> None:
    path = tmp_path / "document.json"
    data, _ = bound.document(bound.at_most)
    _ = path.write_bytes(data)
    extension = piextension.decode(data)
    assert isinstance(extension, PiExtension), extension
    result = pkl_check(path, "CheckPiExtension.pkl")
    assert result.returncode == 0, result.stderr

    data, at = bound.document(bound.at_most + 1)
    _ = path.write_bytes(data)
    refusal = piextension.decode(data)
    assert isinstance(refusal, Refusal)
    assert (refusal.reason, str(refusal.at)) == (bound.reason, at)
    result = pkl_check(path, "CheckPiExtension.pkl")
    assert result.returncode != 0
    if at.endswith(".bindings.bindings"):
        assert located(result.stderr)[1] == "PiExtension#NamedBindings.bindings"
    else:
        assert_located(result.stderr, bound.reason, at)


@pytest.mark.parametrize("times", [2_000, 200_000])
def test_a_text_far_past_its_bound_reaches_no_pattern(times: int, tmp_path: Path) -> None:
    """Java's engine fails on a long text, and that is no answer of the schema."""
    path = tmp_path / "document.json"
    for bound in EACH_BOUND:
        if bound.part is Part.TEXT:
            data, at = bound.document(times + bound.at_most)
            _ = path.write_bytes(data)
            refusal = piextension.decode(data)
            assert isinstance(refusal, Refusal), at
            result = pkl_check(path, "CheckPiExtension.pkl")
            assert result.returncode != 0, at
            assert_located(result.stderr, refusal.reason, at)


def unbounded(value: Json, at: tuple[str | int, ...] = ()) -> Iterator[tuple[Any, Part]]:
    """Each place of a document that needs a bound: a free text, a free name, a list, or a map."""
    if isinstance(value, dict):
        if at[-1:] in (("env",), ("headers",)):
            yield from ((at, Part.KEY), (at, Part.ITEMS))
        for key, item in value.items():
            yield from unbounded(item, (*at, key))
    elif isinstance(value, list):
        yield at, Part.ITEMS
        for i, item in enumerate(value):
            yield from unbounded(item, (*at, i))
    elif isinstance(value, str) and at[-1] not in ("type", "event", "payload", "tool"):
        yield at, Part.TEXT


def test_every_text_and_list_of_the_contract_has_a_bound() -> None:
    """The document has every field. The test above holds both readers to the bound of each place."""
    document = json.loads((DOCUMENTS / BOUNDS["document"]).read_bytes())
    sizes = (Reason.TOO_LONG, Reason.TOO_MANY)
    stated = {(bound.place, bound.part) for bound in EACH_BOUND if bound.reason in sizes}
    assert stated == set(unbounded(document))


def test_a_refused_binding_keeps_the_code_and_the_place_of_its_own_codec() -> None:
    """For each document that `hookbinding` refuses, inside a data file."""
    directory = ROOT / "conformance/hooks/bindings/invalid"
    outer = json.loads((DOCUMENTS / "valid/hooks-only.json").read_bytes())
    seen: set[BindingsCode] = set()
    for name, code in json.loads((directory / "expected.json").read_bytes()).items():
        outer["hooks"][0]["bindings"] = load((directory / name).read_bytes(), name)
        refusal = piextension.decode(json.dumps(outer).encode())
        assert isinstance(refusal, BindingsRefusal), name
        assert refusal.code == code, name
        seen.add(refusal.code)
        # No step of the place is left in the message after the place.
        rest = refusal.detail.removeprefix(str(refusal.at))
        assert rest != refusal.detail, name
        assert rest.startswith((" ", "[] ")), (name, refusal.detail)
    assert seen == set(BindingsCode)


def test_pkl_and_python_state_the_same_patterns(tmp_path: Path) -> None:
    probe = tmp_path / "probe.pkl"
    _ = probe.write_text(PROBE.format(schema=(ROOT / "schema/PiExtension.pkl").as_uri()))
    result = pkl_eval(probe, "-f", "json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        **{
            kind.__name__: kind.pattern.pattern
            for kind in TEXT_KINDS
            if kind not in (EntryName, PluginName)
        },
        "reservedEnv": sorted(EnvName.reserved),
        "reservedHeaders": sorted(HeaderName.reserved),
    }


TEXT_KINDS = (
    *(EntryName, PluginName, PluginPath, ServerName, Program, Argument),
    *(EnvName, EnvValue, Url, HeaderName, HeaderValue),
)


PROBE = """
import "{schema}"

PluginPath = PiExtension.pluginPath.pattern
ServerName = PiExtension.serverName.pattern
Program = PiExtension.program.pattern
Argument = PiExtension.argument.pattern
EnvName = PiExtension.envName.pattern
EnvValue = PiExtension.envValue.pattern
Url = PiExtension.url.pattern
HeaderName = PiExtension.headerName.pattern
HeaderValue = PiExtension.headerValue.pattern
reservedEnv = PiExtension.reservedEnv
reservedHeaders = PiExtension.reservedHeaders
"""

NAME = EntryName("name", DOCUMENT)
PATH = PluginPath("instructions/style.md", DOCUMENT)
STYLE = InstructionRef(NAME, PATH, DOCUMENT)
SERVER_NAME = ServerName("name", DOCUMENT)
SERVER = Http(
    SERVER_NAME, Url("https://example.com/mcp", DOCUMENT), Headers.of({}, DOCUMENT), DOCUMENT
)
GUARD = PreTool(
    tool=Tool.FILE_EDIT,
    payload=Payload.SNAKE_CASE,
    command=Command("true", "test"),
    timeout=Seconds(1, "test"),
    status=Status("Checking", "test"),
)
CAMEL = Stop(payload=Payload.CAMEL_CASE, command=GUARD.command, timeout=None, status=None)
NUL = Stop(payload=Payload.SNAKE_CASE, command=Command("a\0", "test"), timeout=None, status=None)
type Fields = dict[str, object]
type Build = Callable[..., object]
STDIO: Fields = {
    "name": SERVER_NAME,
    "command": Program("index-server", DOCUMENT),
    "args": (Argument("--stdio", DOCUMENT),),
    "env": Environment.of({}, DOCUMENT),
    "cwd": Unstated(),
    "where": DOCUMENT,
}
HTTP: Fields = {
    "name": SERVER_NAME,
    "url": SERVER.url,
    "headers": SERVER.headers,
    "where": DOCUMENT,
}
FILE: Fields = {"name": NAME, "source": PATH, "servers": (SERVER,), "where": DOCUMENT}
INSTRUCTION: Fields = {"name": NAME, "path": PATH, "where": DOCUMENT}
BINDINGS: Fields = {"name": NAME, "bindings": (GUARD,), "where": DOCUMENT}
ENVIRONMENT: Fields = {
    "entries": frozenset({(EnvName("A", DOCUMENT), EnvValue("", DOCUMENT))}),
    "where": DOCUMENT,
}
HEADERS: Fields = {
    "entries": frozenset({(HeaderName("A", DOCUMENT), HeaderValue("", DOCUMENT))}),
    "where": DOCUMENT,
}
EXTENSION: Fields = {
    "runtime": Runtime.V1,
    "plugin": PluginName("craft", DOCUMENT),
    "instructions": (STYLE,),
    "hooks": (),
    "mcp": (),
}
COMPLETE: list[tuple[Build, Fields]] = [
    (Stdio, STDIO),
    (Http, HTTP),
    (McpFile, FILE),
    (InstructionRef, INSTRUCTION),
    (NamedBindings, BINDINGS),
    (Environment, ENVIRONMENT),
    (Headers, HEADERS),
    (PiExtension, EXTENSION),
]
NO_VARIABLE = ("${", "${}", "${A", "a${1}", "${A-b}", "${A.B}", "${A:-${B}}", "${A} ${ B }")
"""Texts with a `${` that starts no variable. No host gives one a meaning that another has."""
URLS = ("ftp://${A}", "https://a/${A}#${1}", "a${A}", "https://a/${A} b", "${A:-b c}")
ILLEGAL_TEXTS: list[tuple[Build, Reason, tuple[str, ...]]] = [
    (EntryName, Reason.INVALID_NAME, ("", "a\n", "a\0", "\x85", "\u2028")),
    (PluginName, Reason.INVALID_NAME, ("", "a/b", ".craft", "a\n", "é")),
    (
        PluginPath,
        Reason.UNSAFE_PATH,
        (
            "",
            "/",
            "/a",
            ".",
            "..",
            "a/..",
            "a/../b",
            "a\\b",
            "a//b",
            "a/",
            "./a",
            "a\0",
            "C:/a",
            "C:a",
            "a:",
            "${XCHG_PLUGIN_ROOT}",
            "a/${XCHG_PLUGIN_ROOT}/b",
            "a\n/..",
            "a%2fb",
            "a?b",
            "a#b",
            "a\tb",
            " a",
            "a ",
            "C|/a",
        ),
    ),
    (Program, Reason.INVALID_TEXT, ("", "\0", "a\0b", " ", "\t\r\n", "~", "~/a", *NO_VARIABLE)),
    (Argument, Reason.INVALID_TEXT, ("\0", "a\n\0", "~", "~/", "~/a", *NO_VARIABLE)),
    (ServerName, Reason.INVALID_NAME, ("", "a b", "a.b", "a\n", "é")),
    (EnvName, Reason.INVALID_ENV, ("", "A=B", "1", "A-B", "A\n", "é", "A\0")),
    (EnvValue, Reason.INVALID_ENV, ("\0", *NO_VARIABLE)),
    (
        Url,
        Reason.INVALID_URL,
        ("", "javascript:x", "file:///", "https://a@b", "https://a/\n", *URLS),
    ),
    (HeaderName, Reason.INVALID_HEADER, ("", "A\r\nB", "A:", "A\n", "é")),
    (
        HeaderValue,
        Reason.INVALID_HEADER,
        ("\r", "a\n", "\0", "\x1f", "\x7f", "\u0100", *NO_VARIABLE),
    ),
]
LEGAL_TEXTS: list[tuple[Build, tuple[str, ...]]] = [
    (EntryName, (" ", "Prüfung \ufffd 😀")),
    (PluginPath, ("...", ".a", "..a/b..", "a/b:c", "~/a", "a b", "a/b|c", "${CLAUDE_PLUGIN_ROOT}")),
    (Program, ("${XCHG_PLUGIN_ROOT}/a", " a\n", "~a", "a/~/b", "${A:-~/b}")),
    (Argument, ("", "a\nb", "~a", "--at=~/b", "$${A}{b} ${a_1:-$ b\nc:-}${B}", "$")),
    (ServerName, ("-", "_", "Review-Index_2")),
    (EnvValue, ("", "a=b\n", "${A}")),
    (Url, ("${A}", "${A:-https://a}/b", "https://a${B}/c?d=${E}")),
    (HeaderValue, ("", "\t ", "\x80\xff", "Bearer ${A}")),
]
WRONG_TYPES: list[tuple[Build, Fields, str, tuple[object, ...]]] = [
    *(
        (kind, {"text": "a", "where": DOCUMENT}, "text", (None, 1, b"a", NAME))
        for kind, *_ in ILLEGAL_TEXTS
    ),
    *((kind, fields, "name", ("a", PATH, None)) for kind, fields in COMPLETE if "name" in fields),
    (Stdio, STDIO, "command", ("a", NAME, None)),
    (Stdio, STDIO, "args", (["a"], ("a",), (NAME,), None)),
    (Stdio, STDIO, "env", ({}, SERVER.headers, None)),
    (Stdio, STDIO, "cwd", ("a", None, PATH, PluginRoot)),
    (Inside, {"where": DOCUMENT}, "path", ("a", NAME, None)),
    (Http, HTTP, "url", ("https://a", NAME, None)),
    (Http, HTTP, "headers", ({}, Environment.of({}, DOCUMENT), None)),
    (McpFile, FILE, "source", ("a", NAME, None)),
    (McpFile, FILE, "servers", ([SERVER], (STYLE,), None)),
    (InstructionRef, INSTRUCTION, "path", ("a", NAME, None)),
    (NamedBindings, BINDINGS, "bindings", ([GUARD], (STYLE,), None)),
    (Environment, ENVIRONMENT, "entries", ({}, HEADERS["entries"], frozenset({("A", "")}))),
    (Headers, HEADERS, "entries", ((), ENVIRONMENT["entries"], frozenset({"ab"}))),
    (PiExtension, EXTENSION, "runtime", (1, True, None)),
    (PiExtension, EXTENSION, "plugin", ("craft", NAME, None)),
    (PiExtension, EXTENSION, "instructions", ([STYLE], (GUARD,), None)),
    (PiExtension, EXTENSION, "hooks", ((STYLE,), None)),
    (PiExtension, EXTENSION, "mcp", ((SERVER,), None)),
]
FIRST, SECOND = (McpFile(EntryName(n, DOCUMENT), PATH, (SERVER,), DOCUMENT) for n in "ab")
ILLEGAL: list[tuple[Build, Fields, str, object, Reason]] = [
    *(
        (kind, {"where": DOCUMENT}, "text", text, reason)
        for kind, reason, texts in ILLEGAL_TEXTS
        for text in (*texts, "\ud800")
    ),
    *(
        (kind, fields, field, value, Reason.WRONG_TYPE)
        for kind, fields, field, values in WRONG_TYPES
        for value in values
    ),
    (NamedBindings, BINDINGS, "bindings", (GUARD, NUL), Reason.INVALID_TEXT),
    (NamedBindings, BINDINGS, "bindings", (GUARD, CAMEL), Reason.UNSERVED_PAYLOAD),
    (NamedBindings, BINDINGS, "bindings", (GUARD,) * 257, Reason.TOO_MANY),
    (Stdio, STDIO, "args", (Argument("", DOCUMENT),) * 257, Reason.TOO_MANY),
    (PiExtension, EXTENSION, "mcp", (FIRST, SECOND), Reason.DUPLICATE_NAME),
    *((kind, {"where": DOCUMENT}, "text", "a" * 40_000, Reason.TOO_LONG) for kind in TEXT_KINDS),
    *(
        (kind, {"where": DOCUMENT}, "text", name.title(), Reason.RESERVED_NAME)
        for kind in (EnvName, HeaderName)
        for name in kind.reserved
    ),
    (McpFile, FILE, "servers", (SERVER, SERVER), Reason.DUPLICATE_NAME),
    (PiExtension, EXTENSION, "instructions", (STYLE, STYLE), Reason.DUPLICATE_NAME),
    (PiExtension, EXTENSION, "instructions", (), Reason.EMPTY_EXTENSION),
    (
        Environment,
        ENVIRONMENT,
        "entries",
        frozenset((EnvName("A", DOCUMENT), EnvValue(v, DOCUMENT)) for v in "12"),
        Reason.DUPLICATE_NAME,
    ),
    (
        Headers,
        HEADERS,
        "entries",
        frozenset((HeaderName(n, DOCUMENT), HeaderValue("", DOCUMENT)) for n in "aA"),
        Reason.DUPLICATE_NAME,
    ),
]


@pytest.mark.parametrize(("build", "fields", "field", "value", "reason"), ILLEGAL)
def test_no_owned_type_constructs_from_an_illegal_value(
    build: Build, fields: Fields, field: str, value: object, reason: Reason
) -> None:
    with pytest.raises(Refused) as refused:
        _ = build(**{**fields, field: value})
    assert refused.value.refusal.reason is reason
    assert refused.value.code == reason


@pytest.mark.parametrize(("build", "fields"), COMPLETE)
def test_every_owned_type_constructs_from_legal_values(build: Build, fields: Fields) -> None:
    assert build(**fields) == build(**fields)


@pytest.mark.parametrize(("build", "text"), [(b, t) for b, texts in LEGAL_TEXTS for t in texts])
def test_a_text_type_admits_an_unusual_but_safe_text(build: Build, text: str) -> None:
    assert build(text, DOCUMENT) == build(text, DOCUMENT)


def test_two_kinds_of_text_are_never_equal() -> None:
    assert EnvValue("a", DOCUMENT) != Argument("a", DOCUMENT)
