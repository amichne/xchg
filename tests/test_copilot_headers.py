"""Whether Copilot registers an agent file with a header, and what a projection does without it."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from test_copilot_agents import (
    XM,
    X,
    Y,
    Z,
    agent_paths,
    copilot,
    ids,
    kit,
    refusal,
    rewrite,
    stated,
)

from xchg import ir
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected
from xchg.normal import check
from xchg.paths import Memory

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import Json


def header(*lines: str) -> str:
    return "\n".join(["---", *lines, "---", "Body.", ""])


DESCRIBED = "description: Works."
PASSED_OVER = {
    "m2 a colon in plain text": header("description: Use when: x"),
    "a colon at the end": header("description: Use when:"),
    "a colon and lines below": header("description: Use when: x", "  more"),
    "a colon in another key": header(DESCRIBED, "argument-hint: a: b"),
    "a colon in a list": header(DESCRIBED, "x:", "  - a: b: c"),
    "m3 two descriptions": header("description: One.", "description: Two."),
    "two of another key": header(DESCRIBED, "x: 1", '"x": 2'),
    "m4 only a name": header("name: n"),
    "m6 nothing": "---\n---\n",
    "only a comment": header("# description: Works."),
    "no description text": header("description:"),
    "a number on the next line": header("description:", "  3"),
    "no description, and a name that no run covers": header("name: 0"),
    "a number, and a name that no run covers": header("name: 0", "description: 3"),
    "m7 no end": "---\nname: y\ndescription: Works.\n",
}
"""Runs m2 to m7, and headers to which the same rule of YAML or of Copilot applies."""

REGISTERED = {
    "m5 only a description": header("description: Works."),
    "a colon in quotes": header('description: "Use when: x"'),
    "a colon in a comment": header("description: Works. # Use when: x"),
    "a colon in a word": header("description: Use a:b or https://x.y"),
    "a colon in a block": header("description: |", "  Use when: x"),
    "a folded block": header("description: >-", "  Use when: x", "", "  And y."),
    "quotes over two lines": header("description: 'Use when: x,", "  and y.'"),
    "plain text over two lines": header("description: Use it", "  when x."),
    "text below the key": header("description:", "  Works."),
    "lists": header(
        DESCRIBED, "tools: [read, 'search']", "x: []", "y:", "  - a", "  - b", "z:", "- c"
    ),
    "a wrapped list": header(DESCRIBED, "x: [", "  a,", "  b,", "  ]"),
    "a map of lists": header(
        DESCRIBED,
        "handoffs:",
        "  - label: Go",
        "    agent: x",
        "  # Two",
        "  - label: Stay",
        "x:",
        "  y: 1",
    ),
    "a key twice in two maps": header(
        DESCRIBED, "x:", "  description: a", "y:", "  description: b"
    ),
    "no value for another key": header(DESCRIBED, "x:", "y: ~", "z: 3"),
    "an indent": header("  name: n", "  description: Works."),
    "two kinds of line end": "---\r\ndescription: Works.\r\n---\r\n",
}

UNDECIDED = {
    "empty text": header('description: ""'),
    "a list": header("description: [a, b]"),
    "a name that is a list": header(DESCRIBED, "name: [a]"),
    "a name that is a map": header(DESCRIBED, "name:", "  a: b"),
    "a name that no run covers": header(DESCRIBED, "name: 0"),
    "a map": header("description:", "  Use when: x"),
    "a later line with a colon": header("description: Use", "  when: x"),
    "an anchor": header("description: &a Works."),
    "a tag": header("description: !!str Works."),
    "an alias": header(DESCRIBED, "x: *a"),
    "a merge": header(DESCRIBED, "<<: {a: b}"),
    "a flow map": header(DESCRIBED, "x: {a: b}"),
    "a list in a list": header(DESCRIBED, "x: [[a]]"),
    "a string that stays open": header('description: "Works.', "name: n"),
    "text below a string": header('description: "Works." x'),
    "an escape that YAML has not": header(r'description: "a \d"'),
    "such an escape in a list": header(DESCRIBED, r'x: ["a \d"]'),
    "a list that stays open": header(DESCRIBED, "x: [a"),
    "a reserved character": header("description: @x"),
    "no key": header("Works."),
    "a list and no key": header("- description: Works."),
    "a key twice in a map": header(DESCRIBED, "x:", "  a: 1", "  a: 2"),
    "a line that is no key": header(DESCRIBED, "<example>"),
    "a key above the first one": header("  name: n", DESCRIBED),
    "a key above the first one in a map": header(DESCRIBED, "x:", "    a: 1", "  b: 2"),
    "an unusual key in a map": header(DESCRIBED, "x:", "  <e>: 1"),
    "text below a list": header(DESCRIBED, "x: [a] # b", "    c"),
    "a tab in a text": header("description: a\tb"),
    "a tab before a key": header(DESCRIBED, "x:", "\ty: 1"),
    "a control character": header("description: a\x07b"),
    "a line separator": header("description: a\u2028b"),
    "a document end": header(DESCRIBED, "..."),
    "a space before it": " " + header(DESCRIBED),
    "another delimiter": header(DESCRIBED, "--- x"),
    "an end with a space after it": "---\ndescription: Works.\n--- \n",
    "an end with text": "---\ndescription: Works.\n--- x\n",
    "an end with a space before it": "---\ndescription: Works.\n  ---\n",
}


MEASURED: dict[str, tuple[bool, tuple[str, ...]]] = {
    "a": (True, ("description: Infrastructure reviewer.",)),
    "b": (True, ("description: Valid with CRLF.",)),
    "c": (
        False,
        (
            "name: 3",
            "description: Name is a number.",
        ),
    ),
    "d": (
        False,
        (
            "name:",
            "description: Name is empty.",
        ),
    ),
    "e": (True, ("description: Information desk.",)),
    "f": (True, ("description: 3D modeling helper.",)),
    "g": (True, ("description: Nano tuning.",)),
    "h": (True, ("description: .5 is a number",)),
    "i": (False, ("description: 12",)),
    "j": (False, ("description: .inf",)),
    "k": (True, ("description: -7 degrees outside.",)),
    "y, run 1": (True, ("description: Control.",)),
    "m01": (
        True,
        (
            'name: "3"',
            "description: Quoted number name.",
        ),
    ),
    "m02": (
        True,
        (
            "name: other",
            "description: Name differs from the file.",
        ),
    ),
    "m03": (False, ("description: 1e3",)),
    "m04": (False, ("description: 0x1F",)),
    "m05": (False, ("description: true",)),
    "m06": (False, ("description: null",)),
    "m07": (False, ("description: ~",)),
    "m08": (True, ('description: "12"',)),
    "m09": (True, ("description: 12 items",)),
    "m10": (True, ("description: +3 things",)),
    "m11": (True, ("description: .inf and more",)),
    "m12": (True, ("description: Infinity",)),
    "m13": (True, ("description: NaN",)),
    "m14": (False, ("description: .nan",)),
    "m15": (False, ("description: -.inf",)),
    "m16": (True, ("description: 1_000",)),
    "m17": (False, ("description: 0o17",)),
    "m18": (False, ("description: 1.5",)),
    "m19": (True, ("description: yes",)),
    "m20": (True, ("description: 2027-01-01",)),
    "m21": (
        False,
        (
            "name: true",
            "description: Name is a boolean.",
        ),
    ),
    "m22": (
        True,
        (
            "name: m22",
            "description: Name equals the file.",
        ),
    ),
    "m23": (
        True,
        (
            "name: ''",
            "description: Name is an empty quoted text.",
        ),
    ),
    "y, run 2": (True, ("description: Control.",)),
    "n01": (False, ("description: True",)),
    "n02": (False, ("description: TRUE",)),
    "n03": (False, ("description: False",)),
    "n04": (False, ("description: FALSE",)),
    "n05": (False, ("description: false",)),
    "n06": (False, ("description: Null",)),
    "n07": (False, ("description: NULL",)),
    "n08": (False, ("description: +12",)),
    "n09": (False, ("description: -12",)),
    "n10": (False, ("description: 1.",)),
    "n11": (False, ("description: .5",)),
    "n12": (False, ("description: -1.5e+3",)),
    "n13": (False, ("description: 1E3",)),
    "n14": (False, ("description: .Inf",)),
    "n15": (False, ("description: .INF",)),
    "n16": (False, ("description: +.inf",)),
    "n17": (False, ("description: -.INF",)),
    "n18": (False, ("description: .NaN",)),
    "n19": (False, ("description: .NAN",)),
    "n20": (True, ("description: 0X1F",)),
    "n21": (False, ("description: 0b11",)),
    "n22": (True, ("description: 012",)),
    "n23": (True, ("description: 1e",)),
    "n24": (True, ("description: 1:30",)),
    "n25": (True, ("description: on",)),
    "n26": (True, ("description: No",)),
    "n27": (True, ("description: TrUe",)),
    "n28": (True, ("description: nUll",)),
    "n29": (True, ("description: 0x",)),
    "n30": (True, ("description: 0o8",)),
    "n31": (False, ("description: 12 # note",)),
    "n32": (False, ("description: 12 ",)),
    "p01": (
        False,
        (
            "name: null",
            "description: Name case 1.",
        ),
    ),
    "p02": (
        False,
        (
            "name: ~",
            "description: Name case 2.",
        ),
    ),
    "p03": (
        False,
        (
            "name: 1.5",
            "description: Name case 3.",
        ),
    ),
    "p04": (
        True,
        (
            "name: yes",
            "description: Name case 4.",
        ),
    ),
    "p05": (
        True,
        (
            "name: 2027-01-01",
            "description: Name case 5.",
        ),
    ),
    "p06": (
        False,
        (
            "name: TRUE",
            "description: Name case 6.",
        ),
    ),
    "p07": (
        False,
        (
            "name: 0x1F",
            "description: Name case 7.",
        ),
    ),
    "p08": (
        False,
        (
            "name: .inf",
            "description: Name case 8.",
        ),
    ),
    "y, run 3": (True, ("description: Control.",)),
}
"""Runs of Copilot CLI 1.0.129 on 2027-01-01: whether it registered a file with these lines."""


@pytest.mark.parametrize(("registers", "lines"), MEASURED.values(), ids=MEASURED)
def test_each_measured_header_has_the_measured_verdict(
    lines: tuple[str, ...], *, registers: bool, tmp_path: Path
) -> None:
    source = copilot(tmp_path, {}, X, Y)
    rewrite(source, Y, header(*lines))
    assert agent_paths(HOSTS["copilot"].ingest(source)) == ({X, Y} if registers else {X})


def test_line_ends_of_two_characters_change_nothing(tmp_path: Path) -> None:
    """Run b: Copilot registered the file."""
    source = copilot(tmp_path, {}, X, Y)
    data = header("description: Valid with CRLF.").replace("\n", "\r\n").encode()
    _ = (tmp_path / ".github/plugin/kit" / Y).write_bytes(data)
    assert agent_paths(HOSTS["copilot"].ingest(source)) == {X, Y}


@pytest.mark.parametrize("text", PASSED_OVER.values(), ids=PASSED_OVER)
def test_a_file_that_copilot_passes_over_is_stored(text: str, tmp_path: Path) -> None:
    source = copilot(tmp_path, {}, X, Y)
    rewrite(source, Y, text)
    market = check(HOSTS["copilot"], source).market
    assert agent_paths(market) == {X}
    projection = HOSTS["copilot"].project(market, source)
    assert projection.findings == ()
    assert stated(projection) == "absent"


@pytest.mark.parametrize("text", REGISTERED.values(), ids=REGISTERED)
def test_a_file_that_copilot_reads_is_an_agent(text: str, tmp_path: Path) -> None:
    source = copilot(tmp_path, {}, X, Y)
    rewrite(source, Y, text)
    assert agent_paths(HOSTS["copilot"].ingest(source)) == {X, Y}


@pytest.mark.parametrize("text", UNDECIDED.values(), ids=UNDECIDED)
def test_a_header_that_xchg_cannot_decide_rejects(text: str, tmp_path: Path) -> None:
    source = copilot(tmp_path, {}, X, Y)
    rewrite(source, Y, text)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(source)
    assert outcome.value.code == "UNDECIDABLE_AGENTS"
    assert Y in outcome.value.message


BAD = ["No header.\n", *PASSED_OVER.values()]


@pytest.mark.parametrize("bad", BAD)
def test_a_scan_gives_the_id_to_the_first_file_before_it_reads_it(bad: str, tmp_path: Path) -> None:
    """Run m1."""
    source = copilot(tmp_path, {}, X, XM, Y)
    rewrite(source, X, bad)
    market = check(HOSTS["copilot"], source).market
    assert ids(market) == {"y": Y}
    projection = HOSTS["copilot"].project(market, source)
    assert (stated(projection), projection.findings) == ("absent", ())


@pytest.mark.parametrize("bad", BAD)
def test_a_list_gives_the_id_to_the_first_file_that_registers(bad: str, tmp_path: Path) -> None:
    """Run m8."""
    source = copilot(tmp_path, {"agents": [f"./{X}", f"./{XM}"]}, X, XM, Y)
    rewrite(source, X, bad)
    assert ids(HOSTS["copilot"].ingest(source)) == {"x": XM}


@pytest.mark.parametrize("value", [None, [f"./{X}", f"./{XM}"]])
def test_a_file_that_gets_no_id_needs_no_decision(value: Json, tmp_path: Path) -> None:
    source = copilot(tmp_path, {"agents": value}, X, XM)
    rewrite(source, XM, UNDECIDED["an anchor"])
    assert ids(HOSTS["copilot"].ingest(source)) == {"x": X}


def test_a_first_file_that_xchg_cannot_decide_rejects_in_a_list(tmp_path: Path) -> None:
    source = copilot(tmp_path, {"agents": [f"./{X}", f"./{XM}"]}, X, XM)
    rewrite(source, X, UNDECIDED["an anchor"])
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(source)
    assert outcome.value.code == "UNDECIDABLE_AGENTS"


@pytest.mark.parametrize("place", ["./agents/x.md", "./custom/x.md"])
def test_a_bad_first_file_of_a_scan_beside_a_listed_one_rejects(place: str, tmp_path: Path) -> None:
    """No run has a listed file of an id that a scan gave to a file without a good header."""
    source = copilot(tmp_path, {"agents": ["./agents", place]}, X, XM, "custom/x.md")
    rewrite(source, X, PASSED_OVER["m4 only a name"])
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(source)
    assert outcome.value.code == "UNDECIDABLE_AGENTS"


def one(root: Path, text: str, description: str, origin: str = "claude") -> ir.Marketplace:
    """A plugin with the agents X and Y, where X has this file and this description in the IR."""
    source = kit(root, (X, Y), origin=origin)
    _ = (root / "kit" / X).write_text(text)
    (plugin,) = source.plugins
    components = tuple(
        replace(part, name="x", description=description)
        if isinstance(part, ir.Agent) and part.path == X
        else part
        for part in plugin.components
    )
    return replace(source, plugins=(replace(plugin, components=components),))


NAMES = {"name: 3": "3", "name: true": "true", "name: .inf": ".inf", "name: 0": "0"}
NO_NAMES = {"name:": "x", "name: null": "x", "name: ~": "x"}


@pytest.mark.parametrize(("line", "name"), (NAMES | NO_NAMES).items())
def test_a_name_that_is_no_text_is_written_as_text(line: str, name: str, tmp_path: Path) -> None:
    """Runs c, d, m21, p01 to p08: Copilot registers no agent with the line of the origin."""
    source = one(tmp_path, header(line, "description: Works."), "Works.")
    projection = HOSTS["copilot"].project(source, tmp_path)
    assert stated(projection) == [f"./{X}", f"./{Y}"]
    (finding,) = [f for f in projection.findings if f.subject == X]
    assert finding.code.value == "REWRITTEN"
    assert "did not state the same name" in finding.detail
    (path,) = [path for path in projection.files if path.endswith(X)]
    (written,) = re.findall("^name: (.*)$", projection.files[path].data.decode(), re.MULTILINE)
    assert written == (name if line in NO_NAMES else json.dumps(name))
    assert agent_paths(HOSTS["copilot"].ingest(Memory(projection.files))) == {X, Y}


def test_an_agent_of_copilot_with_such_a_name_is_not_listed(tmp_path: Path) -> None:
    source = one(tmp_path, header("name: 3", "description: Works."), "Works.", "copilot")
    projection = HOSTS["copilot"].project(source, tmp_path)
    assert stated(projection) == [f"./{Y}"]
    (finding,) = [f for f in projection.findings if f.subject == X]
    assert finding.code.value == "REFERENCE_ONLY"
    assert "'name'" in finding.detail


@pytest.mark.parametrize(
    ("line", "text"), [("Use when: x", "Use when: x"), ("3", "3"), ("[a]", "[a]")]
)
def test_a_projection_writes_a_header_that_copilot_reads(
    line: str, text: str, tmp_path: Path
) -> None:
    source = one(tmp_path, header("name: x", f"description: {line}"), text)
    projection = HOSTS["copilot"].project(source, tmp_path)
    assert stated(projection) == [f"./{X}", f"./{Y}"]
    (finding,) = [f for f in projection.findings if f.subject == X]
    assert finding.code.value == "REWRITTEN"
    (path,) = [path for path in projection.files if path.endswith(X)]
    assert f"description: {json.dumps(text)}\n" in projection.files[path].data.decode()
    assert agent_paths(HOSTS["copilot"].ingest(Memory(projection.files))) == {X, Y}


@pytest.mark.parametrize("origin", ["claude", "codex", "copilot"])
@pytest.mark.parametrize(
    "lines",
    [
        ("name: x", "description: Works.", "x: 1", "x: 2"),
        ("name: x", "description: One.", "description: Works."),
        ("name: x", "description: Works.", "<<: {a: b}"),
    ],
)
def test_a_file_that_xchg_cannot_replace_is_reported_and_not_listed(
    lines: tuple[str, ...], origin: str, tmp_path: Path
) -> None:
    source = one(tmp_path, header(*lines), "Works.", origin)
    projection = HOSTS["copilot"].project(source, tmp_path)
    assert stated(projection) == [f"./{Y}"]
    subjects = [f.subject for f in projection.findings if f.code.value == "REFERENCE_ONLY"]
    assert subjects == [X]
    assert agent_paths(HOSTS["copilot"].ingest(Memory(projection.files))) == {Y}


ROOT: dict[str, Json] = {"a string": "./", "a list": ["./"], "with another": ["./", f"./{Y}"]}


@pytest.mark.parametrize("value", ROOT.values(), ids=ROOT)
def test_the_plugin_root_can_be_the_directory_of_the_agents(value: Json, tmp_path: Path) -> None:
    """Run m9."""
    source = copilot(tmp_path, {"agents": value}, "root.md", "bare.md", X, Y, Z)
    market = check(HOSTS["copilot"], source).market
    assert agent_paths(market) == {"root.md"} | ({Y} if value == ROOT["with another"] else set())
    projection = HOSTS["copilot"].project(market, source)
    assert (stated(projection), projection.findings) == (value, ())
    findings = HOSTS["claude"].project(market, source).findings
    assert "copilot.manifest.agents" not in [f.subject for f in findings]


@pytest.mark.parametrize(
    "value", ["/agents", "../agents", "./agents/../../x", "/", "..", ["/x.md"]]
)
def test_a_path_that_leaves_the_plugin_rejects_as_copilot_says(value: Json, tmp_path: Path) -> None:
    """Run m9b."""
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(copilot(tmp_path, {"agents": value}, Y))
    assert outcome.value.code == "UNSUPPORTED_AGENTS"
    assert "agents path escapes plugin directory" in outcome.value.message


@pytest.mark.parametrize("value", ["", ".", "a\\b", "./a//b", "./custom/../agents"])
def test_another_path_that_xchg_does_not_read_is_untested(value: Json, tmp_path: Path) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(copilot(tmp_path, {"agents": value}, Y))
    assert outcome.value.code == "UNSUPPORTED_AGENTS"
    assert "no run of Copilot CLI covers" in outcome.value.message


def test_an_agent_that_no_header_makes_valid_keeps_its_name_free(tmp_path: Path) -> None:
    """Without an agent that registers, a manifest with a fixed place rejects."""
    path = "com.github.copilot/agents/c.md"
    schema = "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json"
    source = kit(tmp_path, (path,), origin="copilot", manifest={"$schema": schema})
    _ = (tmp_path / "kit" / path).write_text(header("name: c", DESCRIBED, "x: 1", "x: 2"))
    assert refusal(source, tmp_path).code == "UNSUPPORTED_MANIFEST"
