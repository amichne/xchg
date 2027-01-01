"""The Pi prompt of an agent has the exact description of the agent file, or a finding says why not."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from xchg import agentfile, yamltext
from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.ir import Agent, Apps, EveryTool, InheritedModel, LocalSource, Marketplace, Plugin

if TYPE_CHECKING:
    from pathlib import Path

PROMPT = "prompts/tools-scout.md"
BODY = "Do the work.\n"
END = "\n$ARGUMENTS\n"
CONVERTED = (Code.REWRITTEN, "Converted agents/scout.md to a Pi prompt")
WHOLE = (CONVERTED[0], CONVERTED[1] + " that keeps only its description")


def projected(root: Path, document: str) -> tuple[str, list[tuple[Code, str]]]:
    """The prompt of an agent with this file, and the findings about the prompt."""
    (root / "kit/agents").mkdir(parents=True)
    _ = (root / "kit/agents/scout.md").write_bytes(document.encode())
    agent = Agent(
        "scout",
        "agents/scout.md",
        description=agentfile.description(document.encode(), "scout"),
        tools=EveryTool(),
        model=InheritedModel(),
        skills=(),
        apps=Apps.HOST_DEFAULT,
    )
    plugin = Plugin("kit", LocalSource("kit"), version="1.0.0", components=(agent,))
    projection = HOSTS["pi"].project(Marketplace("claude", "tools", (plugin,)), root)
    (prompt,) = [file.data for path, file in projection.files.items() if path.endswith(PROMPT)]
    return prompt.decode(), [
        (finding.code, finding.detail)
        for finding in projection.findings
        if finding.subject == PROMPT
    ]


def prompt(description: str, body: str = BODY) -> str:
    return f"---\ndescription: {json.dumps(description, ensure_ascii=False)}\n---\n{body}{END}"


READ = {
    "plain": ("Find files.", "Find files."),
    "plain with a comment": ("Find files. # c", "Find files."),
    "plain with a number sign": ("Find C# files.", "Find C# files."),
    "plain that wraps": ("Find\n  files\n\n  - now.\n  # c", "Find files\n- now."),
    "plain with a tab that wraps": ("Find\tthe\t\n  files.", "Find\tthe files."),
    "plain below the key": ("\n  Find\n  files.", "Find files."),
    "plain with quotes": ("Find \"a\" and 'b'.", "Find \"a\" and 'b'."),
    "double-quoted": ('"Find: files" # c', "Find: files"),
    "double-quoted below the key": ('\n  "Find files."', "Find files."),
    "double-quoted that wraps": ('"Find the files that\n  a change touches."', None),
    "double-quoted with a blank line": ('"Find \n\n  \n  files." # c', "Find\n\nfiles."),
    "double-quoted with an escaped break": ('"Find fi\\\n  les."', "Find files."),
    "double-quoted with an escaped space before a break": ('"Find\\ \n  files."', "Find  files."),
    "double-quoted with escapes": (
        r'"\x41\u00e9\U0001F600\t\"\\\/\e\_\ "',
        'A\u00e9\U0001f600\t"\\/\x1b\xa0 ',
    ),
    "double-quoted with a key inside": ('"Find\n  name: x\n  # files"', "Find name: x # files"),
    "single-quoted": ("'It''s a \\n file.'", "It's a \\n file."),
    "single-quoted that wraps": ("'Find the files that\n  a change touches.'", None),
    "single-quoted that wraps at a quote": ("'Find ''a''\n  file.'", "Find 'a' file."),
    "double-quoted that wraps below the key": (
        '\n  "Find the files that\n  a change touches."',
        None,
    ),
    "single-quoted that wraps below the key": (" # c\n  'Find\n\n  files.'", "Find\nfiles."),
    "double-quoted with a comment that touches it": ('"Find"#c', "Find"),
    "double-quoted with two halves of a character": ('"\\ud83d\\ude00"', "\U0001f600"),
    "literal with a tab": ("|\n  Find\n  \tfiles.", "Find\n\tfiles.\n"),
    "folded with a tab": (">\n  Find\n  \tfiles.\n  Now.", "Find\n\tfiles.\nNow.\n"),
    "literal below the key": ("\n  |\n  Find\n  files.", "Find\nfiles.\n"),
    "a boolean below the key": ("\n  true", "true"),
    "literal": ("|\n  Find\n    a\n\n  file.\n\n", "Find\n  a\n\nfile.\n"),
    "literal with a space in its header": ("|- \n  Find\n  files.", "Find\nfiles."),
    "literal without a last break": ("|- # c\n  Find\n  files.", "Find\nfiles."),
    "literal with each last break": ("|+\n  Find\n\n", "Find\n\n\n"),
    "literal with a depth": ("|2-\n    Find\n  files.", "  Find\nfiles."),
    "literal with a comment below": ("|\n  # Find\n# c", "# Find\n"),
    "folded": (">\n  Find\n  files.\n\n  Now.", "Find files.\nNow.\n"),
    "folded with a deeper line": (">-\n  Find\n    a\n  file\n\n    b", "Find\n  a\nfile\n\n  b"),
}
"""Each value that xchg reads, and its text in YAML. None stands for one wrapped sentence."""
SENTENCE = "Find the files that a change touches."


@pytest.mark.parametrize("ending", ["\n", "\r\n"], ids=["LF", "CRLF"])
@pytest.mark.parametrize(("value", "text"), READ.values(), ids=READ)
def test_the_prompt_has_the_description_that_yaml_gives(
    value: str, text: str | None, ending: str, tmp_path: Path
) -> None:
    document = f"---\nname: scout\ndescription: {value}\ntools: Read\n---\nDo the work.\n"
    written, findings = projected(tmp_path, document.replace("\n", ending))
    assert written == prompt(SENTENCE if text is None else text)
    assert findings == [WHOLE]


BESIDE = {
    "another string that wraps": "note: 'a\n  description: no'\n",
    "a nested key with the name": "meta:\n  description: no\n",
    "a block scalar with the name": "note: |\n  description: no\n",
}


@pytest.mark.parametrize("beside", BESIDE.values(), ids=BESIDE)
def test_only_the_top_level_key_is_the_description(beside: str, tmp_path: Path) -> None:
    written, _ = projected(
        tmp_path, f'---\n{beside}description: "Find\n  files."\n{beside}---\n{BODY}'
    )
    assert written == prompt("Find files.")


UNREAD = {
    "an unknown tag": "!a Find files.",
    "a list": "\n  - Find",
    "a list item without text on its line": "\n  -\n\n  Find",
    "a list at the left edge": "\n- Find",
    "a flow list that wraps": "[Find,\n  files]",
    "a flow list below the key": "\n  [Find]",
    "a mapping": "\n  find: files",
    "a colon in plain text that wraps": "Use when: files\n  change.",
    "a colon in text below the key": "\n  Use when: files change.",
    "a colon at the end of a plain line": "Use when:\n  files change.",
    "a list item below the text": "\n  Find\n- files",
    "text below a comment": "Find # c\n  files.",
    "text below a string": '"Find"\n  files.',
    "text after a string that wraps": "'Find\n  files' now.",
    "a string that ends at the left edge": '"Find\nfiles."',
    "an open quote that a later line closes": "'tis a file.\nnote: '",
    "a string that wraps and does not end": '"Find\n  files.',
    "a string that wraps with no YAML escape": '"Find\n  \\q"',
    "half a character": '"\\ud83d"',
    "halves of a character in the wrong order": '"\\ude00\\ud83d"',
    "a tab before the text": "Find\n\tfiles.",
    "a deeper blank line first": "|\n     \n  Find",
    "a line that is not deep enough": "|\n    Find\n  files.",
    "a depth of zero": "|0\n  Find",
    "a line break of YAML 1.1": "'Find\u2028files.'",
    "an explicit key below it": "Find\n? description\n: x",
    "a key with an escape below it": 'Find\n"descr\\x69ption": x',
    "an alias as a key below it": "Find\n*a : x",
    "a tagged key below it": "Find\n!!str description: x",
    "a list below it that holds the key": "Find\ntools: [Read,\ndescription: x]",
    "dashes at the left edge": "Find files.\n--- x",
}


@pytest.mark.parametrize("value", UNREAD.values(), ids=UNREAD)
def test_a_finding_names_a_description_that_the_prompt_does_not_have(
    value: str, tmp_path: Path
) -> None:
    written, findings = projected(tmp_path, f"---\ndescription: {value}\n---\n{BODY}")
    assert written.startswith('---\ndescription: "scout"\n---\n')
    assert written.endswith(BODY + END)
    assert sorted(findings)[1] == CONVERTED
    (code, detail), _ = sorted(findings)
    assert code is Code.DERIVED
    assert detail.startswith("The prompt has the agent's name as its description, because xchg ")


ONE_LINE = {
    "a colon": ("Use when: files change.", None),
    "a colon and a tab": ("Use when:\tfiles change.", None),
    "a colon at the end": ("Use when:", None),
    "a colon and a comment": ("Use when: files change. # c", None),
    "a colon and quotes": ('Use when: "it\'s" [late.', None),
    "an inner quote": ('Don\'t read "a" file.', None),
    "an inner bracket": ("Find [a, {b} files.", None),
    "an inner mark": ("Find & *read* !now @ > | % ` files.", None),
    "a tab": ("Find\tfiles.", None),
    "a digit first": ("3 dead code", None),
    "a version": ("1.5.2", None),
    "a dash first": ("- Find files.", None),
    "a question mark first": ("? Find files.", None),
    "a greater-than sign first": ("> Find files.", None),
    "a bar first": ("|Find files.", None),
    "a reserved mark first": ("@scout finds files.", None),
    "a percent sign first": ("%s files", None),
    "a comma first": (", files", None),
    "a bracketed word first": ("[Beta] Find files.", None),
    "a word in braces first": ("{kit}: find files.", None),
    "an emphasized word first": ("**Always** find files.", None),
    "a quoted word first": ("'Find' files.", None),
    "a quote inside single quotes": ("'It's a file.'", "It's a file."),
    "a boolean": ("true", None),
    "a word that YAML 1.1 reads as a boolean": ("no", None),
    "a number": ("1.5", None),
    "a hexadecimal number": ("0x1F", None),
    "a date": ("2027-01-01", None),
    "a time": ("2027-01-01 12:30:00 +01:00", None),
    "an equals sign": ("=", None),
    "a number and a comment": ("1.5 # c", "1.5"),
    "a list in brackets": ("[Find files]", None),
    "a mapping in braces": ("{find: files}", None),
    "a list in brackets and a comment": ("[Find] # c", None),
    "an open single quote": ("'tis a file.", None),
    "an open double quote": ('"Find files.', None),
    "an open bracket": ("[Find files.", None),
    "a bracket closed by a brace": ("[Find} files.", None),
    "a double-quoted word first": ('"Find" files.', None),
    "a double-quoted key": ('"Find": files.', None),
    "no YAML escape": ('"Find \\q"', None),
    "a number that is no character": ('"\\U00110000"', None),
    "an alias without an anchor": ("*a", None),
    "a star": ("*", None),
    "emphasis": ("**Find**", None),
    "an ampersand first": ("& files", None),
    "a control character": ("Find\x07files", None),
    "a comment": ("Find files. # c: d", "Find files."),
    "a comment after a tab": ("Find files.\t# c", "Find files."),
}
"""Plain values on one line. None stands for a value that is the text as it stands.

YAML refuses many of them, or reads another type than text, so the value is the only text. The
others have a comment, or outer quotes, which are not in the text.
"""
NEIGHBORS = {
    "alone": "",
    "above a list that wraps": "tools: [Read,\n  Grep]\n",
    "above an anchor and a tab": "base: &a\n\tx: y\n&b name: x\n",
}


@pytest.mark.parametrize("below", NEIGHBORS.values(), ids=NEIGHBORS)
@pytest.mark.parametrize(("value", "text"), ONE_LINE.values(), ids=ONE_LINE)
def test_a_plain_value_on_one_line_keeps_its_text(
    value: str, text: str | None, below: str, tmp_path: Path
) -> None:
    document = f"---\nname: scout\ndescription: {value}\n{below}---\n{BODY}"
    written, findings = projected(tmp_path, document)
    assert written == prompt(value if text is None else text)
    assert findings == [WHOLE]


ABOVE = {
    "a list that wraps": "tools: [Read,\n  Grep]",
    "a list that ends at the left edge": "tools: [\n  Read\n]",
    "a mapping that wraps": "meta: {a: b,\n  c: d}",
    "nested brackets that wrap": "meta: {a: [b,\n  {c: d}],\n  e: []}",
    "a nested key with a list that wraps": "meta:\n  a: [b,\n    c]",
    "an item with a list that wraps": "meta:\n  - [b,\n    c]\n  - d",
    "quoted items with brackets": 'tools: ["Bash(a]", \'it\'\'s [\',\n  "\\"{"]',
    "a quoted item that wraps": "tools: ['a [\n  b', c]",
    "a bracket in a comment": "tools: [Read, # ] and [\n  Grep]",
    "quotes inside plain items": "tools: [don't, a \"b,\n  c]",
    "a mapping with quoted keys": 'meta: {"a":"}",\n  \'b\': "{"}',
    "a tag and an anchor in a list": "tools: [!!str \"[\",\n  &a ']']",
    "an anchor": "tools: &a [Read,\n  Grep]",
    "a plain value that wraps": "when_to_use: Use it's\n  \"early [and\n  'often {",
    "a double-quoted value that wraps": 'when_to_use: "Use\n  it [early\n  description: no"',
    "a single-quoted value that wraps": "when_to_use: 'Use\n  it''s {early'",
    "a nested string that wraps": "meta:\n  a: 'b\n    description: no'",
    "a string that ends at the left edge": 'when_to_use: "Use\nit"',
    "a block scalar with quotes": 'when_to_use: |\n  Use "it\n\n  [early',
    "a nested block scalar with quotes": 'meta:\n  - a: >-\n      "b\n    c: d',
    "a tab as indentation": "tools:\n\t- Read",
    "a colon in plain text": 'when_to_use: Use: "it',
    "an explicit key": "? a\n: [b,\n  c]",
    "the same key": "description: 'No.'",
    "a comment with a quote": "# Don't [",
}
"""Lines above the description that close each quote and each bracket that they open."""


@pytest.mark.parametrize("above", ABOVE.values(), ids=ABOVE)
def test_a_value_above_that_is_closed_does_not_hide_the_description(
    above: str, tmp_path: Path
) -> None:
    for number, value in enumerate(("Find files.", '"Find\n  files."')):
        written, findings = projected(
            tmp_path / str(number), f"---\nname: scout\n{above}\ndescription: {value}\n---\n{BODY}"
        )
        assert written == prompt("Find files.")
        assert findings == [WHOLE]


OPEN = {
    "a bracket": "tools: [Read,\n  Grep",
    "a bracket that another one does not close": "tools: [[Read],\n  Grep",
    "a bracket that only a quoted one could close": 'tools: [Read, "]"',
    "a brace": "meta: {a: b,",
    "a quote": "when_to_use: 'Use it",
    "a nested quote": 'meta:\n  - "Use it',
    "a quote in a bracket": 'tools: [Read, "Grep]',
    "a document end": "...",
    "a line break of YAML 1.1": "when_to_use: a\u2028b",
}


@pytest.mark.parametrize("above", OPEN.values(), ids=OPEN)
def test_a_line_above_that_can_hold_the_description_gets_a_finding(
    above: str, tmp_path: Path
) -> None:
    written, findings = projected(
        tmp_path, f"---\nname: scout\n{above}\ndescription: Find files.\n---\n{BODY}"
    )
    assert written == prompt("scout")
    assert {code for code, _ in findings} == {Code.DERIVED, Code.REWRITTEN}


def test_a_key_without_a_space_after_its_colon_has_a_description(tmp_path: Path) -> None:
    written, _ = projected(tmp_path, f"---\nname: scout\ndescription:Find files.\n---\n{BODY}")
    assert written == prompt("Find files.")


def test_an_indented_mapping_has_a_description(tmp_path: Path) -> None:
    written, _ = projected(
        tmp_path, f"---\n  name: scout\n# c\n  description: Find files.\n---\n{BODY}"
    )
    assert written == prompt("Find files.")


NO_KEY = {
    "a list that wraps": ("tools: [Read,\n  Grep]", True),
    "a nested key": ("meta:\n  description: no", True),
    "a merge": ("<<: *base", False),
    "an explicit key": ("? description\n: x", False),
    "a flow mapping": ("{description: x}", False),
    "an open bracket": ("tools: [Read", False),
}


@pytest.mark.parametrize(("text", "missing"), NO_KEY.values(), ids=NO_KEY)
def test_a_file_without_the_line_has_no_description_or_may_hide_one(
    text: str, *, missing: bool, tmp_path: Path
) -> None:
    written, findings = projected(tmp_path, f"---\n{text}\n---\n{BODY}")
    assert written == prompt("scout")
    assert ((Code.DERIVED, "The agent has no description") in findings) is missing


UNCLEAR = {
    "no closing line": "---\ndescription: Find files.\n",
    "a closing line with text": "---\ndescription: Find files.\n--- x\nWork.\n\n---\nEnd.\n",
    "a closing line with a fourth dash": "---\ndescription: Find files.\n----\nWork.\n",
    "an opening line with a comment": "--- # c\ndescription: Find files.\n---\nEnd.\n",
}


@pytest.mark.parametrize("ending", ["\n", "\r\n"], ids=["LF", "CRLF"])
@pytest.mark.parametrize("body", ["Work.\n", "Work.\n\n---\nEnd.\n", "Work.\n\n--- \nEnd.\n"])
def test_a_closing_line_can_end_in_spaces(body: str, ending: str, tmp_path: Path) -> None:
    document = f"---\ndescription: Find files.\n--- \t\n{body}".replace("\n", ending)
    written, findings = projected(tmp_path, document)
    assert written == prompt("Find files.", body.replace("\n", ending).strip() + "\n")
    assert findings == [WHOLE]


@pytest.mark.parametrize("document", UNCLEAR.values(), ids=UNCLEAR)
def test_a_prompt_keeps_the_whole_file_when_the_end_of_its_frontmatter_is_unclear(
    document: str, tmp_path: Path
) -> None:
    written, findings = projected(tmp_path, document)
    assert written == prompt("scout", document)
    assert {code for code, _ in findings} == {Code.DERIVED, Code.REWRITTEN}


SPECIAL = {
    "a line separator": (r'"a\Lb"', "a\u2028b", r"a\u2028b"),
    "a paragraph separator": (r'"a\Pb"', "a\u2029b", r"a\u2029b"),
    "a next line": (r'"a\Nb"', "a\x85b", r"a\u0085b"),
    "a byte order mark": ("a\ufeffb", "a\ufeffb", r"a\ufeffb"),
    "a delete": ("a\x7fb", "a\x7fb", r"a\u007fb"),
    "a control character": ("a\x9fb", "a\x9fb", r"a\u009fb"),
    "no character": ("a\uffffb", "a\uffffb", r"a\uffffb"),
}
"""Characters that end a line in YAML 1.1, or that a YAML reader refuses when they stand raw."""


@pytest.mark.parametrize(("value", "text", "written"), SPECIAL.values(), ids=SPECIAL)
def test_a_special_character_is_an_escape_and_reads_back(
    value: str, text: str, written: str, tmp_path: Path
) -> None:
    made, findings = projected(tmp_path, f"---\ndescription: {value}\n---\n{BODY}")
    assert made == f'---\ndescription: "{written}"\n---\n{BODY}{END}'
    assert findings == [WHOLE]
    assert yamltext.read(made.split("\n")[1:2], "description") == yamltext.Text(text)


RUN = 400_000
"""A run of spaces this long takes quadratic work minutes, and linear work milliseconds."""
LONG = {
    "single-quoted": ("'a{}b'", "a{}b"),
    "double-quoted": ('"a{}b"', "a{}b"),
    "plain": ("a{}b", "a{}b"),
    "single-quoted that wraps": ("'a{}b\n  c'", "a{}b c"),
    "double-quoted that wraps": ('"a{}b\n  c"', "a{}b c"),
    "double-quoted with an escaped break": ('"a\\\n{}b"', "ab"),
    "plain that wraps": ("a{}b\n  c", "a{}b c"),
    "spaces before a break": ("'a{}\n  c'", "a c"),
    "spaces before a comment": ("a{}# c", "a"),
}


@pytest.mark.parametrize(("value", "text"), LONG.values(), ids=LONG)
def test_a_long_run_of_spaces_is_read_in_linear_time(value: str, text: str) -> None:
    """It states no time limit. With a quadratic pattern, the suite does not end in its usual time."""
    spaces = " " * RUN
    line = f"description: {value.format(spaces)}"
    assert yamltext.read(line.split("\n"), "description") == yamltext.Text(text.format(spaces))


def test_an_alias_of_an_anchor_above_gets_a_finding(tmp_path: Path) -> None:
    written, findings = projected(tmp_path, f"---\nnote: [&a Find]\ndescription: *a\n---\n{BODY}")
    assert written == prompt("scout")
    assert {code for code, _ in findings} == {Code.DERIVED, Code.REWRITTEN}


@pytest.mark.parametrize(
    "document",
    [
        BODY,
        f"---\nname: scout\n---\n{BODY}",
        *(
            f"---\ndescription: {value}\n---\n{BODY}"
            for value in ("# c", "~", "null", "NULL # c", '""', "''", "|", ">-\n")
        ),
        f"---\ndescription:\n  null\n---\n{BODY}",
    ],
)
def test_an_agent_without_a_description_gets_its_name(document: str, tmp_path: Path) -> None:
    written, findings = projected(tmp_path, document)
    assert written == prompt("scout")
    assert (Code.DERIVED, "The agent has no description") in findings
