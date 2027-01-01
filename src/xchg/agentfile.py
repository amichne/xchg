"""The facts of an agent that its host reads in the Markdown file of the agent."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from xchg import blockyaml, headervalue, yamltext
from xchg.frontmatter import DELIMITER, Framed, Unclear, Unframed, split
from xchg.headerkey import Absent, Found, Opaque, Undecidable, find
from xchg.ir import InheritedModel, Model, NativeModel
from xchg.jsonvalue import Rejected
from xchg.yamltext import Missing, Text, Unread

if TYPE_CHECKING:
    from xchg.frontmatter import Frame
    from xchg.yamltext import Reading


@dataclass(frozen=True, slots=True)
class Instructions:
    """What an agent is told. It has more than white space."""

    text: str

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise Rejected("INVALID_SHAPE", "the instructions of an agent are only white space")


class NoInstructions(Enum):
    """The file has only white space below its header."""

    NO_INSTRUCTIONS = "NO_INSTRUCTIONS"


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
    """What the file itself states as its description."""
    return stated(data, "description")


def stated(data: bytes, key: str) -> Reading:
    """The text that the file states for a key. An empty text states none."""
    try:
        document = data.decode("utf-8")
    except UnicodeDecodeError:
        return Unread("the file is not UTF-8")
    match frame(document):
        case Unframed():
            return Missing()
        case Unclear(reason):
            return Unread(reason)
        case Framed() as framed:
            reading = yamltext.read(framed.inner, key)
            return Missing() if reading == Text("") else reading


def body(document: str) -> str:
    """The text below the frontmatter, or the whole file when xchg does not know where it ends."""
    match frame(document):
        case Unframed() | Unclear():
            return document
        case Framed(lines, end):
            return "".join(lines[end + 1 :])


def instructions(document: str) -> Instructions | NoInstructions:
    """The body for a host that gets it in a file of another form, without the space around it."""
    text = body(document).strip()
    return Instructions(text + "\n") if text else NoInstructions.NO_INSTRUCTIONS


def frame(document: str) -> Frame:
    """Where the frontmatter is. It has one YAML document, and its last line can end in spaces."""
    found = split(_with_plain_end(document))
    if isinstance(found, Framed) and any(line.startswith(DELIMITER) for line in found.inner):
        return Unclear("the frontmatter has another line that starts with '---'")
    return found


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
                case name:
                    return model_named(host, name)


def model_named(host: str, name: str) -> Model:
    """What a host does with this name in an agent file."""
    return InheritedModel() if name == "inherit" else NativeModel(host, name)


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
