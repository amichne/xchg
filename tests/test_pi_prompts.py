"""The Pi prompt of an agent has the exact description of the agent file, or a finding says why not."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.ir import Agent, LocalSource, Marketplace, Plugin

if TYPE_CHECKING:
    from pathlib import Path

PROMPT = "prompts/tools-scout.md"
BODY = "Do the work.\n"
CONVERTED = (Code.REWRITTEN, "Converted agents/scout.md to a Pi prompt")
WHOLE = (CONVERTED[0], CONVERTED[1] + " that keeps only its description")


def projected(root: Path, document: str) -> tuple[str, list[tuple[Code, str]]]:
    """The prompt of an agent with this file, and the findings about the prompt."""
    (root / "kit/agents").mkdir(parents=True)
    _ = (root / "kit/agents/scout.md").write_bytes(document.encode())
    agent = Agent("scout", "agents/scout.md", skills=())
    plugin = Plugin("kit", LocalSource("kit"), version="1.0.0", components=(agent,))
    projection = HOSTS["pi"].project(Marketplace("claude", "tools", (plugin,)), root)
    (prompt,) = [file.data for path, file in projection.files.items() if path.endswith(PROMPT)]
    return prompt.decode(), [
        (finding.code, finding.detail)
        for finding in projection.findings
        if finding.subject == PROMPT
    ]


def prompt(description: str, body: str = BODY) -> str:
    return f"---\ndescription: {json.dumps(description, ensure_ascii=False)}\n---\n{body}"


READ = {
    "plain": ("Find files.", "Find files."),
    "plain with a comment": ("Find files. # c", "Find files."),
    "plain with a number sign": ("Find C# files.", "Find C# files."),
    "plain that wraps": ("Find\n  files\n\n  - now.\n  # c", "Find files\n- now."),
    "plain below the key": ("\n  Find\n  files.", "Find files."),
    "plain with quotes": ("Find \"a\" and 'b'.", "Find \"a\" and 'b'."),
    "double-quoted": ('"Find: files" # c', "Find: files"),
    "double-quoted below the key": ('\n  "Find files."', "Find files."),
    "double-quoted that wraps": ('"Find the files that\n  a change touches."', None),
    "double-quoted with a blank line": ('"Find \n\n  \n  files." # c', "Find\n\nfiles."),
    "double-quoted with an escaped break": ('"Find fi\\\n  les."', "Find files."),
    "double-quoted with escapes": (
        r'"\x41\u00e9\U0001F600\t\"\\\/\e\N\_\ "',
        'A\u00e9\U0001f600\t"\\/\x1b\x85\xa0 ',
    ),
    "double-quoted with a key inside": ('"Find\n  name: x\n  # files"', "Find name: x # files"),
    "single-quoted": ("'It''s a \\n file.'", "It's a \\n file."),
    "single-quoted that wraps": ("'Find the files that\n  a change touches.'", None),
    "single-quoted that wraps at a quote": ("'Find ''a''\n  file.'", "Find 'a' file."),
    "empty": ('""', ""),
    "literal": ("|\n  Find\n    a\n\n  file.\n\n", "Find\n  a\n\nfile.\n"),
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
    "an anchor": "&a Find files.",
    "a tag": "!!str Find files.",
    "an alias": "*a",
    "a list": "\n  - Find",
    "a list item without text on its line": "\n  -\n\n  Find",
    "a flow list": "[Find]",
    "a mapping": "\n  find: files",
    "a colon in plain text that wraps": "Use when: files\n  change.",
    "a colon in text below the key": "\n  Use when: files change.",
    "a colon at the end of a plain line": "Use when:\n  files change.",
    "a tab in plain text that wraps": "Find\tthe\n  files.",
    "a list item below the text": "\n  Find\n- files",
    "a boolean": "true",
    "a null": "null",
    "a number": "1.5",
    "a date": "2027-01-01",
    "a time": "2027-01-01 12:30:00 +01:00",
    "a base 60 number": "12:30",
    "an exponent": "1e3",
    "text below a comment": "Find # c\n  files.",
    "text after a double-quoted string": '"Find" files.',
    "an open quote": "'tis a file.",
    "an open bracket": "[Find files.",
    "a flow mapping": "{find: files}",
    "a flow list with a comment that touches it": "[Find]#c",
    "text after a string that wraps": "'Find\n  files' now.",
    "a string that ends at the left edge": '"Find\nfiles."',
    "a string that does not end": '"Find\n  files.',
    "no YAML escape": '"Find \\q"',
    "half a character": '"\\ud83d"',
    "a deeper blank line first": "|\n     \n  Find",
    "a line that is not deep enough": "|\n    Find\n  files.",
    "an empty block scalar": "|\n",
    "a depth of zero": "|0\n  Find",
    "a line break of YAML 1.1": "'Find\u2028  files.'",
    "a control character": '"Find\x07"',
    "the key twice": "Find\ndescription: files",
    "the key twice above a list that wraps": "Find\ndescription: files\ntools: [Read,\n  Grep]",
    "an explicit key above a list that wraps": "Find\n? description\n: x\ntools: [Read,\n  Grep]",
    "dashes at the left edge": "Find files.\n--- x",
}


@pytest.mark.parametrize("value", UNREAD.values(), ids=UNREAD)
def test_a_finding_names_a_description_that_the_prompt_does_not_have(
    value: str, tmp_path: Path
) -> None:
    written, findings = projected(tmp_path, f"---\ndescription: {value}\n---\n{BODY}")
    assert written.startswith(prompt("scout", ""))
    assert written.endswith(BODY)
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
    "a comment": ("Find files. # c: d", "Find files."),
    "a comment after a tab": ("Find files.\t# c", "Find files."),
}
"""Plain values on one line. None stands for a value that is the text as it stands.

YAML refuses many of them, so the value is their only reading. The others have a comment, or
outer quotes, which are not in the text.
"""
NEIGHBORS = {
    "alone": "",
    "above a list that wraps": "tools: [Read,\n  Grep]\n",
    "above an anchor and a tab": "base: &a\n\tx: y\n",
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


def test_a_list_that_wraps_above_the_description_can_hold_it(tmp_path: Path) -> None:
    _, findings = projected(
        tmp_path, f"---\ntools: [Read,\n  Grep]\ndescription: Find files.\n---\n{BODY}"
    )
    assert {code for code, _ in findings} == {Code.DERIVED, Code.REWRITTEN}


UNCLEAR = {
    "no closing line": "---\ndescription: Find files.\n",
    "a closing line with a space": "---\ndescription: Find files.\n--- \nWork.\n\n---\nEnd.\n",
    "an opening line with a comment": "--- # c\ndescription: Find files.\n---\nEnd.\n",
}


@pytest.mark.parametrize("document", UNCLEAR.values(), ids=UNCLEAR)
def test_a_prompt_keeps_the_whole_file_when_the_end_of_its_frontmatter_is_unclear(
    document: str, tmp_path: Path
) -> None:
    written, findings = projected(tmp_path, document)
    assert written == prompt("scout", document)
    assert {code for code, _ in findings} == {Code.DERIVED, Code.REWRITTEN}


@pytest.mark.parametrize(
    "document", [BODY, f"---\nname: scout\n---\n{BODY}", f"---\ndescription: # c\n---\n{BODY}"]
)
def test_an_agent_without_a_description_gets_its_name(document: str, tmp_path: Path) -> None:
    written, findings = projected(tmp_path, document)
    assert written == prompt("scout")
    assert (Code.DERIVED, "The agent has no description") in findings
