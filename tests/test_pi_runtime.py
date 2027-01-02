"""The JavaScript file of the Pi extension, which is the third reader of its data file.

`tests/piruntime` holds the tests in JavaScript. They need no tool but Node, which `uv.lock` pins
for pyright. The tests here compare the file with what Python states.
"""

from __future__ import annotations

import base64
import json
import re
from typing import TYPE_CHECKING, Any

import pytest
from nodejs_wheel import node
from support import ROOT

from xchg import hookbinding, piextension
from xchg.jsonvalue import MAX_DEPTH
from xchg.piextension import BindingsRefusal, PiExtension, Runtime

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from xchg.jsonvalue import Json

EXTENSION = ROOT / "src/xchg/piruntime/extension.mjs"
TESTS = ROOT / "tests/piruntime"
DOCUMENTS = ROOT / "conformance/pi-extension"


def run(*arguments: str) -> str:
    result = node(
        list(arguments),
        return_completed_process=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    return str(result.stdout)


def entries(name: str) -> int:
    """How many documents or bounds a file of the contract names."""
    listed = json.loads((DOCUMENTS / name).read_bytes())
    return len(listed.get("bounds", listed))


JAVASCRIPT_TESTS = {
    # One test for each document and each bound, and three others.
    "contract.test.mjs": 3
    + len(list((DOCUMENTS / "valid").glob("*.json")))
    + entries("invalid/expected.json")
    + entries("invalid-bytes/expected.json")
    + entries("bounds.json"),
    # One test for each case, and one for the tables of the documentation. The number is stated, so
    # a case that somebody deletes fails here. The same holds for the payloads.
    "decisions.test.mjs": 181,
    "factory.test.mjs": 15,
    "hooks.test.mjs": 76,
    # Fourteen cases and four others.
    "instructions.test.mjs": 18,
    # One test for each case, and one for the files of the contract.
    "payloads.test.mjs": 86,
    # Eleven cases, six texts that a variable makes illegal, and two others.
    "servers.test.mjs": 19,
}
"""How many tests each file has. Node counts a file without a test as one that passes."""


@pytest.mark.parametrize("name", JAVASCRIPT_TESTS)
def test_javascript_tests_pass(name: str) -> None:
    report = run("--test", "--test-reporter=tap", str(TESTS / name))
    counts = {key: int(n) for key, n in re.findall(r"^# (\w+) (\d+)$", report, re.MULTILINE)}
    del counts["suites"]
    expected = JAVASCRIPT_TESTS[name]
    none = dict.fromkeys(("fail", "cancelled", "skipped", "todo"), 0)
    assert counts == {"tests": expected, "pass": expected, **none}, report


def test_every_javascript_test_file_runs() -> None:
    assert {p.name for p in TESTS.glob("*.test.mjs")} == set(JAVASCRIPT_TESTS)


def test_a_text_far_past_its_bound_is_refused_without_a_list_of_its_characters() -> None:
    """The heap of this process holds the text, and no array with an entry for each character."""
    document = json.loads((DOCUMENTS / "valid/every-field.json").read_bytes())
    document["plugin"] = "PLUGIN"
    before, after = json.dumps(document).split("PLUGIN", 1)
    program = f"""
        import {{ read }} from {json.dumps(EXTENSION.as_uri())};
        const answers = [2 * 128 + 1, 64_000_000].map((units) => read(Buffer.from(
            {json.dumps(before)} + "a".repeat(units) + {json.dumps(after)})));
        process.stdout.write(JSON.stringify(answers));
    """
    answers = json.loads(run("--max-old-space-size=128", "--input-type=module", "-e", program))
    assert answers == [{"ok": False, "reason": "TOO_LONG", "at": "$.plugin"}] * 2


def stated(name: str) -> Any:  # noqa: ANN401 - a JSON value of the file.
    """A constant that the JavaScript file exports."""
    program = f"import {{ {name} }} from {json.dumps(EXTENSION.as_uri())};"
    return json.loads(
        run("--input-type=module", "-e", f"{program} process.stdout.write(JSON.stringify({name}))")
    )


def test_the_first_line_states_the_runtime_that_python_accepts() -> None:
    data = EXTENSION.read_bytes()
    first = re.match(
        r"// xchg Pi extension, runtime (\d+)\. xchg owns this file\.\n", data.decode()
    )
    assert first is not None
    # Each other number refuses in `runtime-0.json` and `runtime-2.json`, so this one is the
    # constant of the file too.
    assert [int(first[1])] == [runtime.value for runtime in Runtime]
    assert data.endswith(b"\n")
    assert not data.endswith(b"\n\n")
    assert b"\r" not in data


def test_javascript_and_python_state_the_same_texts() -> None:
    kinds = (
        *(piextension.EntryName, piextension.PluginName, piextension.PluginPath),
        *(
            piextension.ServerName,
            piextension.Program,
            piextension.Argument,
            piextension.EnvName,
            piextension.EnvValue,
        ),
        *(piextension.HeaderName, piextension.HeaderValue, piextension.Url),
    )
    assert stated("TEXTS") == {
        kind.__name__: {
            "pattern": kind.pattern.pattern,
            "longest": kind.longest,
            "reason": kind.reason.value,
            "reserved": sorted(kind.reserved),
        }
        for kind in kinds
    }
    assert stated("ROOTED") == hookbinding.ROOTED.pattern


VALUES: tuple[Json, ...] = (
    *(None, True, 0, 1, 3, 1.0, 2**31 - 1, 2**31, 10**400, "", "a", " ", "a\nb", "\0", "/a", "😀"),
    *("PLUGIN_ROOT", '"$XCHG_PLUGIN_ROOT"/a', "$XCHG_PLUGIN_ROOT/a", "${XCHG_PLUGIN_ROOT}", "STOP"),
    *("constructor", "__proto__", "ONLY", "EVERY", "STDIO", "HTTP", "INSIDE", "CAMEL_CASE"),
    *([], {}, ["a"], ["FORK", "STARTUP"], ["CLEAR", "FORK"], {"type": "EVERY"}, {"a": 1}),
    *({"b": "\0", "1": "\0"}, {"aB": "", "AB": "", "Ab": ""}, {"\uffff\x7f": 1, "😀": 1, "é\n": 1}),
)
"""What takes the place of each value of a document."""
NAMES = ("a", "\uffff", "😀", "__proto__", "constructor", "default", "1")
"""The name of one more field of each object. They differ in order between UTF-8 and UTF-16."""
TEXTS = (
    *("", " ", "1", "[", "]", "{}{}", "[1,]", "nul", "'a'", "\ufeff{}", "\xa0{}", "{}\x0c", '"\t"'),
    *("NaN", "[Infinity]", "-Infinity", "[1e999]", "[-1e999]", "[1e308]", "01", "+1", ".5", "1."),
    *(f"[{sign}{'1' * digits}]" for sign in ("", "-") for digits in (4300, 4301)),
    *("[" * depth + "]" * depth for depth in (MAX_DEPTH, MAX_DEPTH + 1, 20_000)),
    *(r'["\ud800"]', r'["\ud83d\ude00"]', r'["\ude00\ud83d"]', r'["\ud83d", "\ude00"]'),
    *(r'["\u12"]', r'["\x"]', '["[\\"{"]', '"a\x7f\u2028"', '{"a":1,"\\u0061":1}'),
    f'["{"a" * 20_000_000}"]',
    *('[{"a":{"a":1}},{"a":1}]', '{"__proto__":1,"__proto__":2}', "٣", "[-0]", "[1e-999]"),
)
"""Whole files. Most are no data file, so the two readers must agree why."""


def variations(value: Json) -> Iterator[Json]:
    """The value with one change at one place: another value, or one field or item more or less."""
    yield from VALUES
    match value:
        case dict():
            for name in NAMES:
                yield {**value, name: 1}
                yield {**value, "\ue000": 1, name: 1}
            for key, item in value.items():
                yield {name: other for name, other in value.items() if name != key}
                for other in variations(item):
                    yield {**value, key: other}
        case list():
            for i, item in enumerate(value):
                yield [*value, item]
                for other in variations(item):
                    yield [*value[:i], other, *value[i + 1 :]]
        case _:
            pass


def questions() -> list[bytes]:
    documents = [
        json.loads((DOCUMENTS / "valid" / name).read_bytes())
        for name in ("every-field.json", "every-part.json")
    ]
    outer = json.loads((DOCUMENTS / "valid/hooks-only.json").read_bytes())
    inner = sorted((ROOT / "conformance/hooks/bindings").glob("*valid/*.json"))
    for path in inner:
        bindings = json.loads(path.read_bytes())
        documents.append({**outer, "hooks": [{"name": "a", "bindings": bindings}]})
    changed = [other for document in documents for other in variations(document)]
    return [*(json.dumps(each).encode() for each in changed), *(text.encode() for text in TEXTS)]


def said(data: bytes) -> dict[str, object]:
    match piextension.decode(data):
        case PiExtension():
            return {"ok": True}
        case BindingsRefusal(reason=reason, at=at, code=code):
            return {"ok": False, "reason": reason.value, "code": code.value, "at": str(at)}
        case refusal:
            return {"ok": False, "reason": refusal.reason.value, "at": str(refusal.at)}


def test_javascript_answers_like_python_for_each_change_of_a_document(tmp_path: Path) -> None:
    """Beyond the documents of the contract: which of two faults comes first, and its place."""
    asked = questions()
    path = tmp_path / "documents.json"
    _ = path.write_text(json.dumps([base64.b64encode(data).decode() for data in asked]))
    answers = json.loads(run(str(TESTS / "answers.mjs"), str(path)))
    assert len(answers) == len(asked) > 0
    different = [
        (data[:300], python, javascript)
        for data, javascript in zip(asked, answers, strict=True)
        if (python := said(data)) != javascript
    ]
    assert different == []
