"""What the codec of the Pi extension's data file promises for documents that no file shows."""

from __future__ import annotations

import json
from itertools import product
from random import Random
from typing import TYPE_CHECKING

import pytest

from xchg.hookbinding import (
    Command,
    EverySource,
    OnlySources,
    Payload,
    PreTool,
    PromptSubmit,
    Seconds,
    SessionSource,
    SessionStart,
    Status,
    Stop,
    Tool,
)
from xchg.paths import canonical
from xchg.piextension import (
    DOCUMENT,
    Argument,
    EntryName,
    Environment,
    Headers,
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
    decode,
    encode,
)

if TYPE_CHECKING:
    from xchg.hookbinding import Binding
    from xchg.jsonvalue import Json
    from xchg.piextension import McpServer

ROUNDS = 400
TEXTS = ("", "a", "--stdio", "${XCHG_PLUGIN_ROOT}/b", "Prüfung …", '"\\\n\t', "\u2028\x7f", "😀")
NAMES = ("a", "A", "b.c", "0", "é", "type", "default", 'q"', "😀", "\uffff")
ENV_NAMES = ("a", "A", "_", "default", "type", "b_1")
HEADER_NAMES = ("A", "b.c", "default", "`|~", "0")
HEADER_VALUES = ("", "a", "\t ", "Bearer ${TOKEN}", "ü")
PATHS = (".mcp.json", "a/b.md", "...", "a b/ü.md", "${ROOT}", "~/a", "a/C:/a")
URLS = ("http://localhost:3000", "https://a.example/mcp?b=%20", "https://127.0.0.1/")


def _names(random: Random) -> list[EntryName]:
    return [EntryName(name, DOCUMENT) for name in random.sample(NAMES, random.randint(0, 3))]


def _pairs(random: Random, names: tuple[str, ...], texts: tuple[str, ...]) -> dict[str, str]:
    return {name: random.choice(texts) for name in random.sample(names, random.randint(0, 3))}


def _path(random: Random) -> PluginPath:
    return PluginPath(random.choice(PATHS), DOCUMENT)


def _server(random: Random, name: ServerName) -> McpServer:
    if random.random() < 0.5:
        headers = Headers.of(_pairs(random, HEADER_NAMES, HEADER_VALUES), DOCUMENT)
        return Http(name, Url(random.choice(URLS), DOCUMENT), headers, DOCUMENT)
    return Stdio(
        name,
        Program(random.choice(TEXTS[1:]), DOCUMENT),
        tuple(Argument(text, DOCUMENT) for text in random.choices(TEXTS, k=random.randint(0, 3))),
        Environment.of(_pairs(random, ENV_NAMES, TEXTS), DOCUMENT),
        random.choice((Unstated(), PluginRoot(), Inside(_path(random), DOCUMENT))),
        DOCUMENT,
    )


def _binding(random: Random) -> Binding:
    payload = Payload.SNAKE_CASE
    command = Command(random.choice(("true", "${XCHG_PLUGIN_ROOT}/a", "first\nsecond")), "test")
    timeout = random.choice((None, Seconds(1, "test")))
    status = random.choice((None, Status("Prüfung …", "test")))
    match random.randrange(4):
        case 0:
            members = frozenset(random.sample(tuple(SessionSource), random.randint(1, 5)))
            return SessionStart(
                sources=random.choice((EverySource(), OnlySources(members, "test"))),
                payload=payload,
                command=command,
                timeout=timeout,
                status=status,
            )
        case 1:
            return PreTool(
                tool=random.choice(tuple(Tool)),
                payload=payload,
                command=command,
                timeout=timeout,
                status=status,
            )
        case 2:
            return PromptSubmit(payload=payload, command=command, timeout=timeout, status=status)
        case _:
            return Stop(payload=payload, command=command, timeout=timeout, status=status)


def _extension(random: Random) -> PiExtension:
    first = InstructionRef(EntryName("first", DOCUMENT), _path(random), DOCUMENT)
    return PiExtension(
        runtime=Runtime.V1,
        plugin=PluginName(random.choice(("craft", "a.b-c_1")), DOCUMENT),
        instructions=(
            first,
            *(InstructionRef(n, _path(random), DOCUMENT) for n in _names(random)),
        ),
        hooks=tuple(
            NamedBindings(n, tuple(_binding(random) for _ in range(random.randint(0, 3))), DOCUMENT)
            for n in _names(random)
        ),
        mcp=tuple(
            McpFile(
                n,
                _path(random),
                tuple(
                    _server(random, ServerName(f"{i}-{j}-A", DOCUMENT))
                    for j in range(random.randint(0, 3))
                ),
                DOCUMENT,
            )
            for i, n in enumerate(_names(random))
        ),
    )


def _shuffled(value: Json, random: Random) -> Json:
    """The same JSON value with the fields of each object in another order."""
    match value:
        case dict():
            keys = random.sample(tuple(value), len(value))
            return {key: _shuffled(value[key], random) for key in keys}
        case list():
            return [_shuffled(item, random) for item in value]
        case _:
            return value


@pytest.mark.parametrize("seed", range(4))
def test_decode_inverts_encode_and_encode_gives_one_form(seed: int) -> None:
    random = Random(seed)  # noqa: S311 - a fixed seed gives every run the same documents.
    for _ in range(ROUNDS):
        extension = _extension(random)
        data = encode(extension)
        assert decode(data) == extension
        other = json.dumps(_shuffled(json.loads(data), random)).encode()
        reread = decode(other)
        assert isinstance(reread, PiExtension), reread
        assert reread == extension
        assert encode(reread) == data


def test_a_canonical_document_has_the_form_of_the_other_contracts() -> None:
    server = Http(
        ServerName("a_b-1", DOCUMENT),
        Url("https://a.example", DOCUMENT),
        Headers.of({"b": "1", "a": "2"}, DOCUMENT),
        DOCUMENT,
    )
    file = McpFile(
        EntryName("craft", DOCUMENT), PluginPath(".mcp.json", DOCUMENT), (server,), DOCUMENT
    )
    extension = PiExtension(
        runtime=Runtime.V1,
        plugin=PluginName("craft", DOCUMENT),
        instructions=(),
        hooks=(),
        mcp=(file,),
    )
    assert encode(extension).decode() == CANONICAL


def test_decode_takes_another_spelling_that_encode_never_writes() -> None:
    other = CANONICAL.replace("craft", "\\u0063raft").replace("\n", "\r\n\t").encode()
    extension = decode(other)
    assert isinstance(extension, PiExtension), extension
    assert encode(extension).decode() == CANONICAL


def test_every_admitted_path_is_one_that_the_shared_rule_admits() -> None:
    parts = ("", ".", "..", "a", "a:", "...", "\\", "\0", "\n")
    admitted = 0
    for path in ("/".join(p) for n in (1, 2, 3) for p in product(parts, repeat=n)):
        try:
            _ = PluginPath(path, DOCUMENT)
        except Refused:
            continue
        admitted += 1
        assert canonical(path) == path
    assert admitted == sum(2 * 3**n for n in range(3))


CANONICAL = """{
  "type": "PI_EXTENSION",
  "schemaVersion": 1,
  "runtime": 1,
  "plugin": "craft",
  "instructions": [],
  "hooks": [],
  "mcp": [
    {
      "name": "craft",
      "source": ".mcp.json",
      "servers": [
        {
          "type": "HTTP",
          "name": "a_b-1",
          "url": "https://a.example",
          "headers": {
            "a": "2",
            "b": "1"
          }
        }
      ]
    }
  ]
}
"""


@pytest.mark.parametrize(
    ("data", "detail"),
    [
        (b"", "INVALID_JSON"),
        (b"{", "INVALID_JSON"),
        (b"\xff", "INVALID_JSON"),
        (b"\xef\xbb\xbf{}", "INVALID_JSON"),
        (b'{"runtime": NaN}', "NON_FINITE_NUMBER"),
        (b'{"runtime": 1, "runtime": 1}', "DUPLICATE_FIELD"),
        (b'{"plugin": "\\ud800"}', "LONE_SURROGATE"),
        (b"[" * 5000, "NESTING_TOO_DEEP"),
    ],
)
def test_bytes_that_are_no_json_document_are_refused_at_the_root(data: bytes, detail: str) -> None:
    refusal = decode(data)
    assert isinstance(refusal, Refusal)
    assert (refusal.reason, str(refusal.at)) == (Reason.INVALID_JSON, "$")
    assert refusal.detail.startswith(f"{detail}: ")


def test_a_later_document_is_refused_for_its_version_and_not_for_its_new_fields() -> None:
    refusal = decode(b'{"type": "PI_EXTENSION", "schemaVersion": 2, "runtime": 2, "policy": {}}')
    assert isinstance(refusal, Refusal)
    assert refusal.reason is Reason.UNSUPPORTED_SCHEMA_VERSION


@pytest.mark.parametrize("name", ["a.b", "a[0]", "", 'q"'])
def test_a_path_quotes_a_key_that_is_no_plain_word(name: str) -> None:
    assert str(DOCUMENT / "env" / name / 0) == f"$.env[{json.dumps(name)}][0]"
