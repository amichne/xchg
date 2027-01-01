"""No key name is invisible to a check module, and Pkl and Python admit the same paths and names."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from support import ROOT, pkl_check, pkl_eval, without_empty
from test_lock_contract import verify

from xchg import hookbinding, ir, piextension, skillfacts
from xchg.hostrecordjson import decode_output, decode_record
from xchg.hostverdict import decode_bases
from xchg.hostverdictjson import decode_verdict
from xchg.jsonvalue import Json, JsonObject, Rejected, dumps, identity, load
from xchg.paths import canonical
from xchg.piextension import BindingsRefusal, PiExtension, Refusal

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

SCHEMA = ROOT / "schema"
CONFORMANCE = ROOT / "conformance"
READER = "Document.pkl"

IMPORT = re.compile(r'^import "([^"\\]+)"$', re.MULTILINE)
SUBCLASS = re.compile(r"^(?:\w+ )*class \w+ extends [A-Z]\w*\b(?!\.)", re.MULTILINE)
LIBRARIES = {"pkl:semver"}
"""The modules of Pkl that a schema module may import. None of them parses."""
FORBIDDEN = {
    "another module": re.compile(r"\b(?:import|amends|extends)\b"),
    "a resource": re.compile(r"\bread\b\s*[?*]?\s*[(/]"),
    "a Dynamic": re.compile(r"Dynamic"),
    "a parser": re.compile(r"Parser"),
}
"""What no module but the reader may hold, in comments too, after its legal imports are taken out."""
LOCAL_CLASS = re.compile(r"\blocal\b(?:[\w\s]|/\*[\s\S]*?\*/|//.*)*\bclass\b")
"""Searched in the whole text, because a legal subclass is one of the lines taken out above."""
RENDERED = re.compile(
    r"""
output \{
  value = (?:(\w+)\.)?(\w+)\(Document\.input\(\)\)
  renderer = new JsonRenderer \{ omitNullProperties = true \}
\}
\Z"""
)
"""The one end of a check: a function of it, or of a module that it imports, reads the document."""

NAMES = (
    *("default", "length", "toMap", "toTyped", "getProperty", "getClass", "output", "class"),
    *("this", "outer", "local", "hidden", "_", "", " ", "0", "a.b", "a b", "`a`", '"', "\\", "\n"),
    *("@type", "é"),
)
"""Names that mean something in Pkl or in its syntax, and some that no identifier can spell."""

DOCUMENTS = {
    "Check.pkl": ("ir/valid/*.json", "cases/*/expected/ir.json"),
    "CheckLock.pkl": ("lock/valid/*.json",),
    "CheckHooks.pkl": ("hooks/bindings/valid/*.json",),
    "CheckSkillFacts.pkl": ("skill-facts/valid/*.json",),
    "CheckHostRecord.pkl": ("host-record/record/valid/*.json",),
    "CheckHostOutput.pkl": ("host-record/output/valid/*.json",),
    "CheckHostBases.pkl": ("host-verdict/bases/valid/*.json", "live/bases.json"),
    "CheckHostVerdict.pkl": ("host-verdict/verdict/valid/*.json",),
    "CheckPiExtension.pkl": ("pi-extension/valid/*.json",),
}


def pi_extension(raw: Json) -> PiExtension:
    """The value, or a rejection with the code of the codec that refused it."""
    match piextension.decode(dumps(raw)):
        case PiExtension() as extension:
            return extension
        case BindingsRefusal(code=code, detail=detail):
            raise Rejected(code, detail)
        case Refusal(reason=reason, detail=detail):
            raise Rejected(reason, detail)


DECODE: dict[str, Callable[[Json], object]] = {
    "Check.pkl": ir.decode,
    "CheckLock.pkl": lambda raw: verify(dumps(raw)),
    "CheckHooks.pkl": lambda raw: hookbinding.decode(raw, "test"),
    "CheckSkillFacts.pkl": lambda raw: skillfacts.decode(raw, "test"),
    "CheckHostRecord.pkl": decode_record,
    "CheckHostOutput.pkl": decode_output,
    "CheckHostBases.pkl": decode_bases,
    "CheckHostVerdict.pkl": decode_verdict,
    "CheckPiExtension.pkl": pi_extension,
}

FREE: JsonObject = {"default": {"default": 1, "length": [{"default": True}]}, "toMap": "x"}
OPEN_IR: JsonObject = {
    "type": ir.TYPE,
    "schemaVersion": ir.SCHEMA_VERSION,
    "origin": "claude",
    "name": "tools",
    "extensions": FREE,
    "plugins": [
        {
            "name": "solo",
            "source": {"type": "REMOTE", "host": "claude", "spec": FREE},
            "extensions": FREE,
        }
    ],
}
LOCK_WITH_DEFAULT = CONFORMANCE / "lock/valid/file-named-default.json"
OPEN_LOCK = load(LOCK_WITH_DEFAULT.read_bytes(), "lock")
PI_WITH_DEFAULT = CONFORMANCE / "pi-extension/valid/maps-with-default.json"
OPEN_PI = load(PI_WITH_DEFAULT.read_bytes(), "pi-extension")
OPEN: dict[str, tuple[str, Json, tuple[str | int, ...]]] = {
    "Ir.Marketplace.extensions": ("Check.pkl", OPEN_IR, ("extensions",)),
    "Ir.Plugin.extensions": ("Check.pkl", OPEN_IR, ("plugins", 0, "extensions")),
    "Ir.RemoteSource.spec": ("Check.pkl", OPEN_IR, ("plugins", 0, "source", "spec")),
    "Lock.LockedPlugin.files": ("CheckLock.pkl", OPEN_LOCK, ("plugins", 0, "files")),
    "Lock.LockedPlugin.sources": ("CheckLock.pkl", OPEN_LOCK, ("plugins", 0, "sources")),
    "PiExtension.Stdio.env": ("CheckPiExtension.pkl", OPEN_PI, ("mcp", 0, "servers", 0, "env")),
    "PiExtension.Http.headers": (
        "CheckPiExtension.pkl",
        OPEN_PI,
        ("mcp", 0, "servers", 1, "headers"),
    ),
}
"""Each property whose keys belong to the author of the document: the check that reads it, a valid
document, and the place in it where an object has the key `default`."""


def modules(schema: Path) -> dict[str, Path]:
    return {path.relative_to(schema).as_posix(): path for path in sorted(schema.rglob("*.pkl"))}


def imports(schema: Path, path: Path) -> dict[str, Path]:
    """The modules of `schema` that a module imports, by the name that it gives them."""
    found = ((path.parent / target).resolve() for target in IMPORT.findall(path.read_text()))
    known = {module.resolve() for module in modules(schema).values()}
    return {target.stem: target for target in found if target in known}


def checks(schema: Path) -> dict[str, Path]:
    """Each module that imports the reader or another check.

    An import has no alias, so nothing renders what a check read without being one itself.
    """
    graph = {
        name: {target.relative_to(schema.resolve()).as_posix() for target in found.values()}
        for name, path in modules(schema).items()
        for found in [imports(schema, path)]
    }
    reached = {READER}
    while more := {name for name, targets in graph.items() if targets & reached} - reached:
        reached |= more
    return {name: path for name, path in modules(schema).items() if name in reached - {READER}}


def violations(schema: Path) -> dict[str, set[str]]:
    """What each module but the reader does that could hide a key again, as a `Dynamic` does."""
    result: dict[str, set[str]] = {}
    for name, path in modules(schema).items():
        if name == READER:
            continue
        known = imports(schema, path).values()

        def legal(found: re.Match[str], path: Path = path, known: Iterable[Path] = known) -> str:
            inside = (path.parent / found[1]).resolve() in known
            return "" if inside or found[1] in LIBRARIES else found[0]

        text = path.read_text()
        rest = SUBCLASS.sub("", IMPORT.sub(legal, text))
        found = {what for what, form in FORBIDDEN.items() if form.search(rest)}
        if LOCAL_CLASS.search(text):
            found.add("a class that reflection does not list")
        if name in checks(schema) and (
            RENDERED.search(text) is None
            or (schema / READER).resolve() not in known
            or len(re.findall(r"\bDocument\s*\.\s*input\b", text)) != 1
        ):
            found.add("another output")
        if found:
            result[name] = found
    return result


def open_maps(schema: Path, scratch: Path) -> set[str]:
    """Each property of a class in `schema` that can hold an object whose keys no class closes."""
    names = [name for name in modules(schema) if name != READER]
    probe = scratch / "open.pkl"
    _ = probe.write_text(
        OPEN_MAPS.replace(
            "IMPORTS",
            "\n".join(f'import "{(schema / n).as_uri()}" as m{i}' for i, n in enumerate(names)),
        ).replace(
            "MODULES",
            ", ".join(f'"{n.removesuffix(".pkl")}", m{i}' for i, n in enumerate(names)),
        )
    )
    result = pkl_eval(probe, "-f", "json")
    assert result.returncode == 0, result.stderr
    return set(json.loads(result.stdout)["found"])


def read_by(check: str, documents: list[str], scratch: Path) -> list[str]:
    """What the function that a check renders gives for each document: JSON, or why it refuses."""
    path = SCHEMA / check
    rendered = RENDERED.search(path.read_text())
    assert rendered is not None
    subject = imports(SCHEMA, path)[rendered[1]] if rendered[1] else path
    table = scratch / "table.json"
    _ = table.write_text(json.dumps(documents))
    probe = scratch / "probe.pkl"
    _ = probe.write_text(
        PROBE.format(reader=(SCHEMA / READER).as_uri(), subject=subject.as_uri(), entry=rendered[2])
    )
    result = pkl_eval(probe, "-f", "json", "-p", f"input={table.as_uri()}")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["answers"]


def objects(value: Json, free: set[str], at: str = "") -> Iterator[tuple[str, JsonObject]]:
    """Each object whose keys a contract closes, with its place and what tells its type."""
    if isinstance(value, dict):
        kind = value.get("type") or value.get("kind") or value.get("event")
        yield f"{at} {kind}", value
        for key, item in value.items():
            if key not in free:
                yield from objects(item, free, f"{at}.{key}")
    elif isinstance(value, list):
        for item in value:
            yield from objects(item, free, at + "[]")


def with_extra_key(check: str) -> Iterator[tuple[str, str, str]]:
    """Each kind of object in the valid documents, with each name as one more key."""
    free = {str(place[-1]) for reader, _, place in OPEN.values() if reader == check}
    seen: set[str] = set()
    for pattern in DOCUMENTS[check]:
        for path in sorted(CONFORMANCE.glob(pattern)):
            document = load(path.read_bytes(), path.name, ir.MAX_IR_DEPTH)
            for place, found in objects(document, free):
                if place in seen:
                    continue
                seen.add(place)
                for name in NAMES:
                    if name in found:
                        continue
                    found[name] = 1
                    yield place, name, dumps(document).decode()
                    del found[name]


def test_only_one_module_reads_a_document() -> None:
    assert violations(SCHEMA) == {}


def _copy(tmp_path: Path) -> Path:
    return Path(shutil.copytree(SCHEMA, tmp_path / "schema"))


FORMS = {
    'import "pkl:json"': "another module",
    'import "pkl:json" as other': "another module",
    'import "pkl:yaml"': "another module",
    'import "pkl:reflect"': "another module",
    'import "../Elsewhere.pkl"': "another module",
    'import "Document.pkl" as Other': "another module",
    'import* "*.pkl" as all': "another module",
    'local other = import("pkl:json")': "another module",
    'local other = import*("*.pkl")': "another module",
    'amends "pkl:json"': "another module",
    'extends "pkl:json"': "another module",
    'local other = read("prop:input")': "a resource",
    'local other = read?("prop:input")': "a resource",
    'local other = read*("file:/*.json")': "a resource",
    'local other = read /* */ ("prop:input")': "a resource",
    "local other = raw.toMap().toDynamic()": "a Dynamic",
    "local other = new Dynamic { ...raw }": "a Dynamic",
    "local other = raw.toMap().toTyped(Dynamic)": "a Dynamic",
    "local other = (raw) -> raw as `Dynamic`": "a Dynamic",
    "local other = new json.Parser {}": "a parser",
    "local class Hidden { other: Any }": "a class that reflection does not list",
    "local /* */ class Hidden { other: Any }": "a class that reflection does not list",
    "local class Hidden extends Typed { other: Any }": "a class that reflection does not list",
}


@pytest.mark.parametrize(("form", "what"), FORMS.items())
def test_a_module_that_could_hide_a_key_is_refused(form: str, what: str, tmp_path: Path) -> None:
    """Also in a module that is no check and in a directory below, where no name tells of it."""
    schema = _copy(tmp_path)
    (schema / "deep").mkdir()
    _ = (schema / "deep/Other.pkl").write_text(f"module xchg.Other\n\n{form}\n")
    assert violations(schema) == {"deep/Other.pkl": {what}}


def test_a_check_that_makes_a_dynamic_is_refused(tmp_path: Path) -> None:
    schema = _copy(tmp_path)
    path = schema / "CheckLock.pkl"
    text = path.read_text()
    changed = text.replace('raw["files"].toMap()', 'raw["files"].toMap().toDynamic().toMap()')
    assert changed != text
    _ = path.write_text(changed)
    hidden = pkl_eval(path, "-p", f"input={LOCK_WITH_DEFAULT.as_uri()}")
    assert hidden.returncode != 0, "the document is valid, and this check does not see its file"
    assert violations(schema) == {"CheckLock.pkl": {"a Dynamic"}}


@pytest.mark.parametrize("name", ["deep/CheckOther.pkl", "deep/Other.pkl"])
def test_a_check_in_a_directory_below_needs_a_probe(name: str, tmp_path: Path) -> None:
    schema = _copy(tmp_path)
    (schema / "deep").mkdir()
    text = (schema / "CheckHostOutput.pkl").read_text().replace('import "', 'import "../')
    _ = (schema / name).write_text(text)
    assert violations(schema) == {}
    assert checks(schema).keys() - DOCUMENTS.keys() == {name}


def test_a_check_has_one_form_of_output(tmp_path: Path) -> None:
    schema = _copy(tmp_path)
    path = schema / "CheckLock.pkl"
    _ = path.write_text(path.read_text().replace("lock(Document.input())", "Document.input()"))
    assert violations(schema) == {"CheckLock.pkl": {"another output"}}


@pytest.mark.parametrize(
    "form",
    [
        "output { value = CheckHooks.output.value }",
        "output { value = let (other = CheckHooks) other.output.value }",
        "local other = CheckHooks\noutput { value = other.output.value }",
        "value = CheckHooks.output.value",
    ],
)
@pytest.mark.parametrize("names", [{"Other.pkl"}, {"Other.pkl", "Last.pkl"}], ids=len)
def test_a_module_that_renders_what_a_check_read_is_refused(
    form: str, names: set[str], tmp_path: Path
) -> None:
    schema = _copy(tmp_path)
    _ = (schema / "Other.pkl").write_text(f'import "CheckHooks.pkl"\n\n{form}\n')
    if "Last.pkl" in names:
        _ = (schema / "Last.pkl").write_text('import "Other.pkl"\n\nvalue = Other.output.value\n')
    assert checks(schema).keys() - DOCUMENTS.keys() == names
    assert violations(schema) == {name: {"another output"} for name in names}


def test_a_check_can_call_a_function_of_another_check(tmp_path: Path) -> None:
    schema = _copy(tmp_path)
    text = (schema / "CheckHostOutput.pkl").read_text()
    text = text.replace("CheckHostRecord.storedOutput", "other").replace(
        "CheckHostRecord", "CheckHooks"
    )
    text = text.replace(
        "output {", "function other(raw: Mapping) = CheckHooks.document(raw)\n\noutput {"
    )
    _ = (schema / "CheckOther.pkl").write_text(text)
    assert violations(schema) == {}
    assert checks(schema).keys() - DOCUMENTS.keys() == {"CheckOther.pkl"}


def test_every_check_has_documents_and_a_python_reader() -> None:
    assert checks(SCHEMA).keys() == DOCUMENTS.keys() == DECODE.keys()


def test_every_open_map_has_a_document_with_the_key_default(tmp_path: Path) -> None:
    assert open_maps(SCHEMA, tmp_path) == OPEN.keys()


@pytest.mark.parametrize(
    "form",
    [
        "Mapping<String, String>",
        "Map<String, Int>?",
        "Listing<Mapping<String, Any>>",
        "String | Mapping",
        "Any",
        "unknown",
        "Object",
        "Texts",
    ],
)
def test_an_open_map_without_a_document_is_found(form: str, tmp_path: Path) -> None:
    schema = _copy(tmp_path)
    path = schema / "SkillFacts.pkl"
    text = path.read_text().replace("class SkillFacts {", f"class SkillFacts {{\n  more: {form}")
    _ = path.write_text(text + "\ntypealias Texts = Map<String, String>\n")
    assert open_maps(schema, tmp_path) - OPEN.keys() == {"SkillFacts.SkillFacts.more"}


@pytest.mark.parametrize("form", ["extensions: Mapping<String, Any>", "hidden extensions = raw"])
def test_an_open_map_of_a_module_is_found(form: str, tmp_path: Path) -> None:
    """A module is a class too, and a check can amend it."""
    schema = _copy(tmp_path)
    _ = (schema / "Other.pkl").write_text(
        f"module xchg.Other\n\nconst table: Mapping = new {{}}\nlocal raw = new Mapping {{}}\n{form}\n"
    )
    assert open_maps(schema, tmp_path) - OPEN.keys() == {"Other.extensions"}


@pytest.mark.parametrize("name", OPEN)
def test_an_open_map_keeps_the_key_default(name: str, tmp_path: Path) -> None:
    check, document, place = OPEN[name]
    found: Any = document
    for step in place:
        found = found[step]
    assert "default" in found
    _ = DECODE[check](document)
    (answer,) = read_by(check, [dumps(document).decode()], tmp_path)
    assert answer.startswith("{"), answer
    assert without_empty(json.loads(answer)) == document


@pytest.mark.parametrize("check", DOCUMENTS)
def test_no_key_name_is_invisible_at_any_object(check: str, tmp_path: Path) -> None:
    rows = list(with_extra_key(check))
    assert rows
    # Pkl trims the end of a message that it catches.
    assert [
        (place, name, answer)
        for (place, name, _), answer in zip(
            rows, read_by(check, [text for _, _, text in rows], tmp_path), strict=True
        )
        if answer != f"Unknown field: {name}".rstrip()
    ] == []
    assert {_code(DECODE[check], text.encode()) for _, _, text in rows} == {"UNKNOWN_FIELD"}


def _code(decode: Callable[[Json], object], data: bytes) -> str:
    try:
        _ = decode(load(data, "test", ir.MAX_IR_DEPTH))
    except Rejected as rejection:
        return rejection.code
    return "ACCEPTED"


REPEATED = "the repeated field"


def valid(check: str) -> Iterator[bytes]:
    for pattern in DOCUMENTS[check]:
        for path in sorted(CONFORMANCE.glob(pattern)):
            yield path.read_bytes()


def with_repeated_field(check: str) -> Iterator[tuple[str, str]]:
    """Each kind of object in the valid documents, open ones too, with its first field twice.

    The two have one value, so only the repeat is wrong. The second name is plain or escaped.
    """
    seen: set[str] = set()
    for data in valid(check):
        document = load(data, check, ir.MAX_IR_DEPTH)
        for place, found in objects(document, set()):
            if place in seen or not found:
                continue
            seen.add(place)
            name = next(iter(found))
            found[REPEATED] = found[name]
            text = dumps(document).decode()
            del found[REPEATED]
            for spelling in (json.dumps(name), f'"\\u{ord(name[0]):04x}{name[1:]}"'):
                yield place, text.replace(json.dumps(REPEATED), spelling)


@pytest.mark.parametrize("check", DOCUMENTS)
def test_no_object_has_one_field_twice(check: str, tmp_path: Path) -> None:
    rows = list(with_repeated_field(check))
    assert any(not place.startswith((".", "[")) for place, _ in rows), "the top object"
    assert any(place.startswith(".") for place, _ in rows), "an object below it"
    answers = read_by(check, [text for _, text in rows], tmp_path)
    assert [
        (place, answer)
        for (place, _), answer in zip(rows, answers, strict=True)
        if answer != "An object has one field twice"
    ] == []
    assert {_code(DECODE[check], text.encode()) for _, text in rows} == {"DUPLICATE_FIELD"}


NOT_UTF_8 = {
    "no-first-byte": b"\xff",
    "truncated": b"\xe2\x82",
    "overlong": b"\xc0\xaf",
    "surrogate": b"\xed\xa0\x80",
    "past-unicode": b"\xf5\x80\x80\x80",
}


@pytest.mark.parametrize("bad", NOT_UTF_8)
@pytest.mark.parametrize("check", DOCUMENTS)
def test_a_document_is_utf_8(check: str, bad: str, tmp_path: Path) -> None:
    """The bytes are in a string, where a reader could put U+FFFD in their place."""
    data = next(data for data in valid(check) if b'": "' in data)
    path = tmp_path / "document.json"
    _ = path.write_bytes(data.replace(b'": "', b'": "' + NOT_UTF_8[bad], 1))
    result = pkl_check(path, check)
    assert result.returncode != 0
    assert "The document is not UTF-8" in result.stderr
    assert _code(DECODE[check], path.read_bytes()) == "INVALID_JSON"


HOOKS = (CONFORMANCE / "hooks/bindings/valid/every-event.json").read_bytes()


@pytest.mark.parametrize("status", ["\ufffd", "\U0001f600", "\u00e9"])
def test_a_character_that_is_not_ascii_passes(status: str, tmp_path: Path) -> None:
    path = tmp_path / "document.json"
    _ = path.write_bytes(HOOKS.replace(b"Loading policy", status.encode()))
    result = pkl_check(path, "CheckHooks.pkl")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == json.loads(path.read_bytes())
    assert _code(DECODE["CheckHooks.pkl"], path.read_bytes()) == "ACCEPTED"


@pytest.mark.parametrize(
    "data",
    [b"\xef\xbb\xbf" + HOOKS, HOOKS + b"\0", HOOKS.decode().encode("utf-16")],
    ids=["byte-order-mark", "nul", "utf-16"],
)
def test_pkl_and_python_refuse_the_same_bytes_around_a_document(
    data: bytes, tmp_path: Path
) -> None:
    path = tmp_path / "document.json"
    _ = path.write_bytes(data)
    assert pkl_check(path, "CheckHooks.pkl").returncode != 0
    assert _code(DECODE["CheckHooks.pkl"], data) == "INVALID_JSON"


JSON_TEXTS = (
    r'{"a": {"a": [{"a": 1}, {"a": 1}]}, "b": "a"}',
    r'{"a\":": "\":", "b": "x\", \"b\": ", "c\\": "\\", "": ":", ":": ""}',
    r'{"default": null, "b" : [], "c"' + "\n\t\r :{}}",
    r'["a", ":", {"a": "b"}]',
    r'{"\u0022": 1, "\u003a": 2, "\\u0061": 3, "a": 4, "A": 5}',
    r'{"\ud83d\ude00": 1, "b": "\ud83d\ude00"}',
    '{"e\u0301": 1, "\u00e9": 2, "a\u2028": 3, "a": 4}',
    '{"a":' * 100 + "1" + "}" * 100,
    r'{"a": 1, "b": 2, "a": 1}',
    r'{"a": null, "a": null}',
    r'{"default": 1, "default": 1}',
    r'{"a\"": 1, "a\u0022": 1}',
    r'{"\/": 1, "/": 1}',
    r'{"\n": 1, "\u000A": 1}',
    r'{"": 1, "":1}',
    '{"\U0001f600": 1, "\\uD83D\\uDE00": 1}',
    r'[[{"b": [{"a": 1, "a"' + "\n\t\r :1}]}]]",
    r'{"a": {"c": 1}, "a": {"b": 1, "c": 1}}',
)


def test_pkl_and_python_find_the_same_repeated_fields(tmp_path: Path) -> None:
    table = tmp_path / "table.json"
    _ = table.write_text(json.dumps(JSON_TEXTS))
    probe = tmp_path / "probe.pkl"
    _ = probe.write_text(PARSED.format(reader=(SCHEMA / READER).as_uri()))
    result = pkl_eval(probe, "-f", "json", "-p", f"input={table.as_uri()}")
    assert result.returncode == 0, result.stderr
    found = {_code(lambda raw: raw, text.encode()) for text in JSON_TEXTS}
    assert found == {"ACCEPTED", "DUPLICATE_FIELD"}
    answers: list[str] = json.loads(result.stdout)["answers"]
    for text, answer in zip(JSON_TEXTS, answers, strict=True):
        if _code(lambda raw: raw, text.encode()) == "ACCEPTED":
            assert json.loads(answer) == json.loads(text)
        else:
            assert answer == "An object has one field twice", text


PARTS = ("", ".", "..", "a", "default", ".git", "a b", "é", "a\n", "\\", "\0")
TEXTS = sorted({f"{a}/{b}/{c}" for a in PARTS for b in PARTS for c in PARTS} | {*PARTS})


def _admits(check: Callable[[str], object], value: str) -> bool:
    try:
        _ = check(value)
    except Rejected:
        return False
    return True


def test_pkl_and_python_admit_the_same_paths_and_names(tmp_path: Path) -> None:
    table = tmp_path / "table.json"
    _ = table.write_text(json.dumps(TEXTS))
    probe = tmp_path / "probe.pkl"
    _ = probe.write_text(TYPES.format(schema=SCHEMA.as_uri()))
    result = pkl_eval(probe, "-f", "json", "-p", f"input={table.as_uri()}")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "paths": [text for text in TEXTS if _admits(canonical, text)],
        "names": [text for text in TEXTS if _admits(lambda text: identity(text, "name"), text)],
    }


PROBE = """
import "pkl:test"
import "{reader}"
import "{subject}" as Subject

// A value is lazy, so only its rendering applies every rule.
local function answer(text) =
  let (failure = test.catchOrNull(() -> render(text)))
    if (failure == null) render(text) else failure
local function render(text) =
  new JsonRenderer {{ omitNullProperties = true }}
    .renderDocument(Subject.{entry}(Document.parse(text)))

answers = Document.input().toList().map((text) -> answer(text))
"""

PARSED = """
import "pkl:test"
import "{reader}"

local function render(text) = new JsonRenderer {{ omitNullProperties = false }}.renderDocument(Document.parse(text))

answers = Document.input().toList().map((text) ->
  let (failure = test.catchOrNull(() -> render(text)))
    if (failure == null) render(text) else failure
)
"""

OPEN_MAPS = """
import "pkl:reflect"
IMPORTS

local modules = Map(MODULES).mapValues((_, m) -> reflect.Module(m))
local closed = modules.values.flatMap((m) -> m.classes.values.add(m.moduleClass)).toSet()
local plain = List("String", "Int", "Float", "Number", "Boolean", "Null")
local lists = List("List", "Listing", "Set")

// Every type that is not known to be closed counts as open.
local function isOpen(type: reflect.Type): Boolean =
  if (type is reflect.StringLiteralType || type is reflect.NothingType) false
  else if (type is reflect.NullableType) isOpen(type.member)
  else if (type is reflect.UnionType) type.members.any((member) -> isOpen(member))
  else if (type is reflect.DeclaredType)
    let (of = type.referent)
      if (of is reflect.TypeAlias) isOpen(of.referent)
      else if (lists.contains(of.name))
        type.typeArguments.isEmpty || type.typeArguments.any((item) -> isOpen(item))
      else !plain.contains(of.name) && !closed.contains(of)
  else true

local function openOf(at: String, of: reflect.Class): List<String> =
  of.properties.values.filter((p) -> isOpen(p.type)).map((p) -> "\\(at).\\(p.name)")

// A module is a class too. Its constants hold no document, and each one has an `output`.
local function openOfModule(at: String, of: reflect.Class): List<String> =
  let (data = of.properties.filter((name, p) -> !p.allModifiers.contains("const") && name != "output"))
    data.values.filter((p) -> isOpen(p.type)).map((p) -> "\\(at).\\(p.name)")

found =
  modules.entries.flatMap((m) ->
    openOfModule(m.key, m.value.moduleClass)
      + m.value.classes.values.flatMap((c) -> openOf("\\(m.key).\\(c.name)", c))
  )
"""

TYPES = """
import "{schema}/Document.pkl"
import "{schema}/Ir.pkl"

local texts = Document.input().toList()
paths = texts.filter((text) -> text is Ir.RelativePath)
names = texts.filter((text) -> text is Ir.Identity)
"""
