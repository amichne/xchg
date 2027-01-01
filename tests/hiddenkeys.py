"""Agent files in which a YAML reader could find a key that xchg does not read there."""

from __future__ import annotations


def framed(text: str) -> bytes:
    return f"---\nname: critic\n{text}---\nBody.\n".encode()


_SKILLS = {
    "below a wrapped description": framed('description: "a\n  b"\nskills: [review]\n'),
    "at the left edge of an open quote": framed('description: "a\nskills: [review]\nb"\n'),
    "with an escape": framed('"sk\\x69lls": [review]\n'),
    "as an explicit key": framed("? skills\n: [review]\n"),
    "in a flow mapping": b"---\n{name: critic, skills: [review]}\n---\n",
    "in a merged mapping": framed("base: &b\n  skills: [review]\n<<: *b\n"),
    "after an anchor": framed("&a skills: [review]\n"),
    "as an explicit key on the next line": framed("?\n  skills\n: [review]\n"),
    "as an explicit key with an anchor": framed("? &a skills\n: [review]\n"),
    "as an explicit key with a tag": framed("? !!str skills\n: [review]\n"),
    "as an explicit key with two properties": framed("? !!str &a 'skills' # k\n: [review]\n"),
    "as an explicit key in a block scalar": framed("? |-\n  skills\n: [review]\n"),
    "as an explicit key that wraps": framed('? "ski\\\n  lls"\n: [review]\n'),
    "as an explicit key after a tab": framed("?\tskills\n: [review]\n"),
    "as an alias": framed("name: &k skills\n*k : [review]\n"),
    "as an alias of a quoted value": framed("name: &k\t'skills'\n*k : [review]\n"),
    "as an alias of a list item": framed("names:\n  - &k skills\n*k : [review]\n"),
    "as an explicit alias": framed("name: &k skills\n? *k\n: [review]\n"),
    "after a tag": framed("!!str skills: [review]\n"),
    "below an anchor": framed("&a\nskills: [review]\n"),
    "on its own line in a flow mapping": b"---\n{name: critic,\n  'skills'\n  : [review]}\n---\n",
    "after an anchor in a flow mapping": b"---\n{&a skills : [review]}\n---\n",
    "without a value in a flow mapping": b"---\n{name: critic, skills}\n---\n",
    "in a merged flow mapping": framed("base: &b {skills: [review]}\n<<: *b\n"),
    "as an explicit key in a merged mapping": framed(
        "base: &b\n  ? skills\n  : [review]\n<<: *b\n"
    ),
    "in a merged list of mappings": framed("base: &b\n  - skills: [review]\n<<: *b\n"),
    "in an indented mapping": b"---\n  name: critic\n  skills: [review]\n---\n",
    "after a byte order mark": b"\xef\xbb\xbf---\nskills: [review]\n---\n",
    "after a commented delimiter": b"--- # agent\nskills: [review]\n---\n",
    "without a closing delimiter": b"---\nskills: [review]\n",
    "in a file that is not UTF-8": b"---\nname: \xff\nskills: [review]\n---\n",
    "after an unusual line break": framed("name: a\rskills: [review]\n"),
    "below dashes that only YAML 1.1 puts on a line": framed(
        "name: a\u2028---\nskills: [review]\n"
    ),
    "as a compact explicit key": b'---\n{?"skills": [review]}\n---\n',
    "as a compact explicit key without quotes": b"---\n{?skills: [review]}\n---\n",
    "as a compact explicit key after a comma": b"---\n{name: critic,?'skills': [review]}\n---\n",
    "as a compact explicit key on its own line": b"---\n{\n?skills\n: [review]}\n---\n",
    "as a compact explicit key with an escape": b'---\n{?"sk\\x69lls": [review]}\n---\n',
    "as a compact explicit key that wraps": b'---\n{?"ski\\\n  lls": [review]}\n---\n',
    "as a compact explicit key in a merged mapping": framed(
        "base: &b {?skills: [review]}\n<<: *b\n"
    ),
    "in a flow mapping on the opening line": b"--- {name: critic, skills: [review]}\n---\n",
    "in a flow mapping that starts on the opening line": (
        b"--- {name: critic,\n  skills: [review]}\n---\n"
    ),
    "in a flow mapping after a tab": b"---\t{skills: [review]}\n---\n",
    "in a flow mapping after a tag and an anchor": b"--- !!map &a {skills: [review]}\n---\n",
    "below a tag on the opening line": b"--- !!map\n  name: critic\n  skills: [review]\n---\n",
    "in a block mapping on the opening line": b"--- skills: [review]\n---\n",
    "on a second opening line": b"---\n\n--- {skills: [review]}\n---\n",
    "below a second opening line": b"---\n--- # agent\n  skills: [review]\n---\n",
    "below a document end": b"---\n...\n  skills: [review]\n---\n",
    "below a directive": b"---\n%YAML 1.1\n--- # agent\n  skills: [review]\n---\n",
    "after a byte order mark below the delimiter": (b"---\n\xef\xbb\xbfskills: [review]\n---\n"),
    "after a byte order mark that hides the depth": (
        b"---\n\xef\xbb\xbf  name: critic\n  skills: [review]\n...\n---\n"
    ),
    "on a line of a flow mapping that a byte order mark starts": (
        b"---\n{name: x,\n\xef\xbb\xbf# a, skills: [review]}\n---\n"
    ),
    "after a byte order mark in a flow mapping": (
        b"---\n{name: x,\n\xef\xbb\xbfskills: [review]}\n---\n"
    ),
    "beside a key that a byte order mark moves": (
        b"---\n\xef\xbb\xbfname: x\n skills: [review]\n---\n"
    ),
    "beside an indented key that a byte order mark moves": (
        b"---\n\xef\xbb\xbf  name: x\n   skills: [review]\n---\n"
    ),
    "below a comment after a byte order mark": (
        b"---\n\xef\xbb\xbf# a\n  skills: [review]\n...\n---\n"
    ),
    "in an indented second document": (b"---\nname: x\n--- # two\n  skills: [review]\n---\n"),
    "in an indented document below a document end": (
        b"---\nname: x\n...\n  skills: [review]\n---\n"
    ),
    "below a second opening line with a space": b"---\n--- \nskills: [review]\n---\n",
    "below a delimiter that ends at a carriage return": (
        b"---\nname: x\r---\rskills: [review]\n---\n"
    ),
    "after a string that wraps at a number sign": (
        b'---\n{name: "a\n  # b", skills: [review]}\n---\n'
    ),
    "after a second string that opens on a wrapped line with a number sign": (
        b"---\n{name: \"a\n  # b\", note: 'c\n  # d', skills: [review]}\n---\n"
    ),
    "above a document end": b"--- {skills: [review]}\n...\nmore\n---\n",
    "after dashes in a wrapped description": framed(
        'description: "a\n  ---\n  b"\nskills: [review]\n'
    ),
}
"""Each form for the key `skills`."""


def hidden(key: str) -> dict[str, bytes]:
    """The same forms for another key, also where an escape or a line break is in the word."""
    spellings = (
        ("sk\\x69lls", f"{key[:2]}\\x{ord(key[2]):02x}{key[3:]}"),
        ("ski\\\n  lls", f"{key[:3]}\\\n  {key[3:]}"),
        ("skills", key),
    )
    forms: dict[str, bytes] = {}
    for name, data in _SKILLS.items():
        document = data
        for old, new in spellings:
            document = document.replace(old.encode(), new.encode())
        assert document != data or key == "skills", name
        forms[name] = document
    return forms
