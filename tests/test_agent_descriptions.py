"""Every ingested agent has a description, from its file or, without one there, from its name."""

from __future__ import annotations

import pytest

from xchg import agentfile

DESCRIBED = {
    "a plain line": ("---\ndescription: Find files.\n---\nGo.\n", "Find files."),
    "text with line breaks": ("---\ndescription: |\n  Find\n  files.\n---\n", "Find\nfiles.\n"),
    "a closing line with a space": ("---\ndescription: Find.\n--- \nGo.\n", "Find."),
    "no frontmatter": ("Go.\n", "scout"),
    "no key": ("---\nname: x\n---\n", "scout"),
    "no value": ("---\ndescription:\n---\n", "scout"),
    "an empty string": ('---\ndescription: ""\n---\n', "scout"),
    "an empty block scalar": ("---\ndescription: |\n---\n", "scout"),
    "an anchor": ("---\ndescription: &a Find.\n---\n", "Find."),
    "an anchor before quotes": ("---\ndescription: &a 'Find.'\n---\n", "Find."),
    "an anchor before a block": ("---\ndescription: &a |-\n  Find.\n---\n", "Find."),
    "the tag of a text": ("---\ndescription: !!str 12\n---\n", "12"),
    "the tag of a text before a null": ("---\ndescription: !!str ~\n---\n", "~"),
    "an anchor before a null": ("---\ndescription: &a ~\n---\n", "scout"),
    "an anchor before a list": ("---\ndescription: &a [b]\n---\n", "scout"),
    "an anchor before no YAML": ("---\ndescription: &a b: c\n---\n", "scout"),
    "an anchor and a tag": ("---\ndescription: &a !!str b\n---\n", "scout"),
    "another tag": ("---\ndescription: !x Find.\n---\n", "scout"),
    "no closing line": ("---\ndescription: Find.\n", "scout"),
}


@pytest.mark.parametrize(("document", "text"), DESCRIBED.values(), ids=DESCRIBED)
def test_an_agent_is_described_by_its_file_or_its_name(document: str, text: str) -> None:
    assert agentfile.description(document.encode(), "scout") == text


def test_a_file_that_is_not_utf_8_leaves_the_name() -> None:
    assert agentfile.description(b"---\ndescription: \xff\n---\n", "scout") == "scout"
