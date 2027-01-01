"""The facts of an agent that its host reads in the Markdown file of the agent."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xchg import blockyaml, headervalue, yamltext
from xchg.frontmatter import DELIMITER, Framed, Unclear, Unframed, split
from xchg.headerkey import Absent, Found, Opaque, Undecidable, find
from xchg.ir import InheritedModel, Model, NativeModel
from xchg.jsonvalue import Rejected
from xchg.yamltext import Missing, Text, Unread

if TYPE_CHECKING:
    from xchg.yamltext import Reading


def description(data: bytes, name: str) -> str:
    """The description that the file states, or the name of an agent whose file has none.

    `Agent.description` is never empty, and a host loads an agent without one. So the name takes
    its place, as it already did in a Pi prompt. `described` says whether that happened.
    """
    match described(data):
        case Text(text):
            return text
        case Missing() | Unread():
            return name


def described(data: bytes) -> Reading:
    """What the file itself states as its description. An empty text states none."""
    try:
        document = data.decode("utf-8")
    except UnicodeDecodeError:
        return Unread("the file is not UTF-8")
    reading, _ = parts(document)
    return reading


def parts(document: str) -> tuple[Reading, str]:
    """The description of an agent file, and the text below its frontmatter.

    The text is the whole file when xchg does not know where the frontmatter ends.
    """
    match split(_with_plain_end(document)):
        case Unframed():
            return Missing(), document
        case Unclear(reason):
            return Unread(reason), document
        case Framed(lines, end) as frame:
            if any(line.startswith(DELIMITER) for line in frame.inner):
                return Unread("the frontmatter has another line that starts with '---'"), document
            reading = yamltext.read(frame.inner, "description")
            return Missing() if reading == Text("") else reading, "".join(lines[end + 1 :])


def model(data: bytes, host: str, where: str) -> Model:
    """The model that the agent file names. A file that cannot hold the key names none."""
    match find(data, "model"):
        case Absent() | Unframed() | Opaque():
            return InheritedModel()
        case Undecidable(reason):
            raise Rejected("UNDECIDABLE_MODEL", f"{where}: {reason}")
        case Found(entry=entry):
            match headervalue.text(entry):
                case None:
                    raise Rejected(
                        "UNDECIDABLE_MODEL", f"{where}: 'model' must be one name on one line"
                    )
                case "inherit":
                    return InheritedModel()
                case name:
                    return NativeModel(host, name)


def _with_plain_end(document: str) -> str:
    """The document without the spaces after the `---` that closes its frontmatter.

    YAML ends the first document at that line too.
    """
    lines = blockyaml.split(document)
    if not lines or blockyaml.bare(lines[0]) != DELIMITER:
        return document
    for number, line in enumerate(lines[1:], start=1):
        bare = blockyaml.bare(line)
        if bare.rstrip(" \t") == DELIMITER:
            lines[number] = DELIMITER + line[len(bare) :]
            break
    return "".join(lines)
