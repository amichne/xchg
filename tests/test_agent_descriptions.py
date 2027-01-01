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
    "an anchor": ("---\ndescription: &a Find.\n---\n", "scout"),
    "no closing line": ("---\ndescription: Find.\n", "scout"),
}


@pytest.mark.parametrize(("document", "text"), DESCRIBED.values(), ids=DESCRIBED)
def test_an_agent_is_described_by_its_file_or_its_name(document: str, text: str) -> None:
    assert agentfile.description(document.encode(), "scout") == text


def test_a_file_that_is_not_utf_8_leaves_the_name() -> None:
    assert agentfile.description(b"---\ndescription: \xff\n---\n", "scout") == "scout"
