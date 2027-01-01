"""Whether Copilot registers an agent file with a header, and what a projection does without it."""

from __future__ import annotations

import json
import re
import sys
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

from xchg import agentfile, copilotheader, ir, yamltext
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected
from xchg.normal import check
from xchg.paths import Memory
from xchg.yamlspan import Halves, halves
from xchg.yamltext import Text, Unread

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection
    from xchg.jsonvalue import Json


def header(*lines: str) -> str:
    return "\n".join(["---", *lines, "---", "Body.", ""])


DESCRIBED = "description: Works."
WIDE = str(2**64)
"""The one integer that a run refuses."""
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
    "a block list": header("description:", "  - a"),
    "a block map": header("description:", "  Use when: x"),
    "a name that is a block map": header(DESCRIBED, "name:", "  a: b"),
    "a colon after an anchor": header("description: &a Use when: x"),
    "an alias of nothing in another key": header(DESCRIBED, "x: *a"),
    "a star in a list": header(DESCRIBED, "x: [a, **/*.md]"),
    "a star in a map": header(DESCRIBED, "x:", "  y: *.md"),
    "a star in a block list": header(DESCRIBED, "x:", "  - **/*.md"),
    "a star beside an anchor": header(DESCRIBED, "x: &a b", "y: **/*.md"),
    "an alias of nothing in brackets": header(DESCRIBED, "x: {a: *b}"),
    "a reserved character in brackets": header(DESCRIBED, "x: [@a]"),
    "a tab after a dash on the line of a key": header(DESCRIBED, "x: -\ta"),
    "a reserved character in another key": header(DESCRIBED, "x: @x"),
    "a number on the next line": header("description:", "  3"),
    "no description, and a name that no run covers": header("name: 00.5"),
    "a number, and a name that no run covers": header("name: 00.5", "description: 3"),
    "a key twice in braces": header(DESCRIBED, "x: {a: 1, a: 2}"),
    "a key twice in braces in a list": header(DESCRIBED, "x:", "  - [{'a': 1, \"a\": 2}]"),
    "one boolean twice": header(DESCRIBED, "FALSE: a", "false: b"),
    "a wide integer": header(DESCRIBED, f"x: {WIDE} # a"),
    "a wide integer on the next line": header(DESCRIBED, "x:", f"  {WIDE}"),
    "a wide integer in a list": header(DESCRIBED, "x:", f"  - {WIDE}"),
    "a wide integer in brackets": header(DESCRIBED, f"x: [a, {WIDE}]"),
    **{
        f"a wide integer between {opens!r} and {end!r}": header(
            DESCRIBED, *f"x: {opens}{WIDE}{end}".split("\n")
        )
        for opens, end in (
            *(("[", " ]"), ("[", "\t, a]"), ("[", "\n  , a]"), ("[[", "]]"), ("{a: ", " , b: 1}")),
            *(("[", " # a\n  ]"), ("[", "\n  # a\n  ]"), ("{a: ", " # a\n  }")),
            *(("[", ": a]"), ("[", " : b]"), ("[", ":\n  a]")),
        )
    },
    "a wide integer in braces": header(DESCRIBED, f"x: {{a: {WIDE}}}"),
    "a wide integer as a key": header(DESCRIBED, f"{WIDE}: a"),
    "a wide integer as a key in braces": header(DESCRIBED, f"x: {{{WIDE}: a}}"),
    "a wide integer as a key in a map": header(DESCRIBED, "x:", f"  {WIDE}: a"),
    "a wide integer as the description": header(f"description: {WIDE}"),
    "a wide integer as the name": header(f"name: {WIDE}", DESCRIBED),
    "a key of 1025 characters": header(DESCRIBED, "a" * 1025 + ": b"),
    "a key of 5000 characters": header("a" * 5000 + ":", DESCRIBED),
    "one integer twice": header(DESCRIBED, "x: {31: a, 0x1f: b}"),
    "one integer twice beside a float": header(DESCRIBED, "1.0: a", "1: b", "0x1: c"),
    "one octal spelling twice": header(DESCRIBED, "x: {0o17: a, 0o17: b}"),
    "one old boolean spelling twice": header(DESCRIBED, "yes: a", "yes: b"),
    "a second key without a value in braces": header(DESCRIBED, "x: {b: 1, a:}"),
    "two halves of a character in a key": header(DESCRIBED, 'x: {"\\uD83D\\uDE80": a}'),
    "two halves in a map": header(DESCRIBED, "x:", '  y: "a \\ud83d\\ude80 b" # c'),
    "two halves on a later line": header(DESCRIBED, 'x: "a', '  \\ud83d\\ude80"'),
    "two halves after a tag": header('description: !!str "\\ud83d\\ude80"'),
    "a list and a colon after it": header(DESCRIBED, "x: {a: b} : c"),
    "a string and a colon after it": header(DESCRIBED, 'x: "a": c'),
    "a tab before a key": header(DESCRIBED, "x:", "\ty: 1"),
    "a tab before text below a key": header(DESCRIBED, "x: # a", "", "\tb"),
    "a tab and a space before the first key": header(" \tname: n", " " + DESCRIBED),
    "a string that stays open": header('description: "Works.', "name: n"),
    "another string that stays open": header(DESCRIBED, "x: 'It''s", "  y: z", "z: 1"),
    "a string that stays open after an anchor": header('description: &a "Works.'),
    "a string that stays open after a tag": header('description: !!str "Works.'),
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
    "options in brackets": header(DESCRIBED, "x: [-v, --a=b, -1, ~, $x, <a|b>, =, (c), a b]"),
    "a map in a map in braces": header(DESCRIBED, "x: {a: {b: [c, {d: -e}]}, f: []}"),
    "wrapped lists in a list": header(
        DESCRIBED, "x: [", "  [--a],", "  # b", "  [b, c],", "  ] # d"
    ),
    "a tab before a comment": header("description: Works.\t# a", "x: [a]\t# b"),
    "a tab beside a key": header("description\t:\tWorks."),
    "an empty text with a tag": header("description: !!str ''"),
    "a map in braces": header(DESCRIBED, "x: {a: b, 'c d': \"e\"}", "y: {}"),
    "an anchor in another key": header(DESCRIBED, "x: &a [b]"),
    "a tag before quotes": header("description: !!str 'Works.'"),
    "an indent": header("  name: n", "  description: Works."),
    "a bracket at the left edge": header(DESCRIBED, "x: {", "  a: b", "}  # c", "y: 1"),
    "a bracket at the edge of a map": header(DESCRIBED, "x:", "  y: [", "    a", "  ]"),
    "a colon at a quoted key in braces": header(DESCRIBED, "x: {'a':b, \"c\":[d]}"),
    "a tag after a tab": header("description: !!str\tWorks."),
    "comments around the parts of a list": header(
        DESCRIBED, "x: [ ", "# a", "  'b'", '  # " c', "  , d", "", "  # e", "  ] # f", "  # g"
    ),
    "a string that ends with a line like a comment": header(DESCRIBED, 'x: ["a', '  # b"]'),
    "a line break that an escape removes": header(DESCRIBED, 'x: ["a\\', '  b", c]'),
    "a tab before a string in brackets": header(DESCRIBED, "x: [\t'a]']"),
    **{
        f"the keys {one} and {other} in braces": header(DESCRIBED, f"x: {{{one}: a, {other}: b}}")
        for one, other in (
            ("'1'", "1"),
            ("'true'", "true"),
            ("true", "1"),
            ("1", "2"),
            ("-1", "1"),
            ("1", "1.5"),
            ("1.0", "2.0"),
            (".inf", "-.inf"),
            ("yes", "no"),
            ("y", "x"),
            ("on", "false"),
            ("a", "A"),
            ("1.2.3", "1.2.4"),
            ("0x1", "0x2"),
            ("012", "a"),
            ("3 files", "3"),
        )
    },
    "the widest integers of 64 bits with a sign": header(
        DESCRIBED, f"x: [{2**63 - 1}, {-(2**63) + 1}, {hex(2**63 - 1)}]", f"{2**63 - 1}: a"
    ),
    "the integer 2^63 as a value": header(DESCRIBED, f"x: [{2**63}]", "y:", f"  - {2**63}"),
    "long spellings of small integers": header(DESCRIBED, f"x: [{1:025}, {10**18:_}]"),
    "a wide integer in quotes": header(DESCRIBED, f"x: ['{WIDE}', \"{WIDE}\"]", f"'{WIDE}': a"),
    "a wide integer in a block text": header(DESCRIBED, "x: |", f"  {WIDE}"),
    **{
        f"a wide integer before {rest!r} on lines": header(
            *(DESCRIBED, f"x: {WIDE}{rest}", "y:", f"  {WIDE}{rest}", "z:", f"  - {WIDE}{rest}"),
            f"t: &a {WIDE}{rest}",
        )
        for rest in ("#a", " ?a", " :a", "?", "?a", ":a", " [a]", ",")
    },
    "a wide integer in a text": header(f"description: {WIDE} files", f"x: a {WIDE}"),
    "a wide float": header(DESCRIBED, f"x: [{WIDE}.5, 1e300, 1e400]"),
    "long hex letters without a mark": header(DESCRIBED, "x: " + "deadbeef" * 4),
    "keys of 1024 characters": header(
        DESCRIBED,
        "a" * 1024 + ": b",
        '"' + "a" * 1022 + '": b',
        "x:",
        "  " + "a" * 1024 + ": b",
        "y: {" + "a" * 1024 + ": b}",
    ),
    "a text of 5000 characters": header("description: " + "a" * 5000, "x:", "  " + "a" * 5000),
    "a pair that no escape states": header(DESCRIBED, r"x: ['\ud83d\ude80', \ud83d\ude80]"),
    "an escaped mark before a pair": header(DESCRIBED, r'x: "\\ud83d\\ude80"'),
    "an escape of eight digits": header(DESCRIBED, r'x: ["\U0001f680", "\xe9\u2728"]'),
    "a pair in a comment": header(DESCRIBED, r'x: "a" # "\ud83d\ude80"'),
    "a merge": header("<<: {a: b}", DESCRIBED),
    "lists in lists": header(DESCRIBED, "x:", "  " + "- " * 32 + "a"),
    "a string that a later line closes": header('description: "Use when: x', "", '  and y."'),
    "two kinds of line end": "---\r\ndescription: Works.\r\n---\r\n",
}

UNDECIDED = {
    "an alias": header("name: &a x", "description: *a"),
    "an alias of a later line": header("description: *a", "name: &a x"),
    "an anchor without a value": header("description: &a"),
    "an anchor twice": header("name: &a x", "description: &a Works."),
    "an anchor and a tag": header("description: &a !!str Works."),
    "another tag": header("description: !!int 3"),
    "a tag and a list": header("description: !!str [a]"),
    "a closing bracket": header("description: ]x"),
    "an alias in brackets": header(DESCRIBED, "x: &a b", "y: [*a]"),
    "an alias in a map": header(DESCRIBED, "x: &a b", "y:", "  z: *a"),
    "a pair in a list": header(DESCRIBED, "x: [a: b]"),
    "a key alone in braces": header(DESCRIBED, "x: {a}"),
    "a dash alone in brackets": header(DESCRIBED, "x: [-]"),
    "an open list in a list": header(DESCRIBED, "x: [a, [b, c]"),
    "a list with another end": header(DESCRIBED, "x: [a}"),
    "an anchor in brackets": header(DESCRIBED, "x: [&a b]"),
    "two byte order marks": "\ufeff\ufeff" + header(DESCRIBED),
    "a byte order mark in a line": header("description: a\ufeffb"),
    "a tab after a dash": header(DESCRIBED, "x:", "  -\ta"),
    "a tab after a dash and a space": header(DESCRIBED, "x:", "  - \ta"),
    "a tab on a line alone": header(DESCRIBED, "\t", "name: y"),
    "deep brackets": header(DESCRIBED, "x: " + "[" * 99 + "]" * 99),
    "a name that no run covers": header(DESCRIBED, "name: 00.5"),
    "a later line with a colon": header("description: Use", "  when: x"),
    **{
        f"the keys {one} and {other} in braces": header(DESCRIBED, f"x: {{{one}: a, {other}: b}}")
        for one, other in (
            ("1", "1.0"),
            ("1", "+1"),
            ("0", "-0"),
            ("1.5", "1.50"),
            ("1.5", "1.5"),
            ("15", "0o17"),
            ("0b1", "1"),
            ("-0x1", "-1"),
            ("10", "012"),
            ("'012'", "012"),
            ("1000", "1_000"),
            ("90", "1:30"),
            ("yes", "true"),
            ("yes", "Yes"),
            ("no", "off"),
            ("'yes'", "yes"),
            ("tRue", "true"),
            (".inf", "+.inf"),
            (".inf", "Infinity"),
            (".nan", ".NaN"),
            ("2027-01-01", "2027-1-1"),
            ("00.5", "0.5"),
            ("0X1F", "31"),
            ("9007199254740993", "9007199254740992.0"),
            ("0x20000000000001", "9007199254740992.0"),
            ("18446744073709551617", "18446744073709551618"),
            ("<<", "<<"),
            ("'<<'", "<<"),
            ("~", "a"),
            ("nUll", "nUll"),
        )
    },
    **{
        f"the integer {number[:30]} {place}": header(DESCRIBED, line.format(number))
        for number in (
            *(str(2**63 + 1), str(2**64 - 1), str(2**64 + 1), str(2**128), "1" * 5000),
            *(str(-(2**63)), str(-(2**64)), f"+{2**63}", f"+{WIDE}", f"0{WIDE}", f"--{WIDE}"),
            *(hex(2**63), hex(2**64), oct(2**64), bin(2**64), f"-{2**64:#x}", "0X1" + "0" * 16),
            *(f"{2**64:_}", f"{2**64:#_x}"),
        )
        for place, line in {
            "as a value": "x: {}",
            "as a key": "{}: a",
            "in brackets": "x: [{}]",
            "as a key in braces": "x: {{{}: a}}",
        }.items()
        if place != "as a key" or (number[0] not in "+-" and len(number) < 1000)
    },
    **{
        f"a wide integer between {opens!r} and {rest!r}": header(
            DESCRIBED, *f"x: {opens}{WIDE}{rest}{closes}".split("\n")
        )
        for opens, closes in (("[", "]"), ("[b, ", ", c]"), ("{b: ", "}"), ("[[", "]]"))
        for rest in ("#a", " ?a", " :a", "?", ":", " [a]", "\n  : a", "\n  ?a")
    },
    "a wide integer before the end of a map in brackets": header(DESCRIBED, f"x: [{WIDE}}}]"),
    "a wide integer before the end of a list in braces": header(DESCRIBED, f"x: {{b: {WIDE}]}}"),
    "a wide integer before ': a' in braces": header(DESCRIBED, f"x: {{b: {WIDE}: a}}"),
    "a wide integer before '#a' as a key in braces": header(DESCRIBED, f"x: {{{WIDE}#a: b}}"),
    "a wide integer before ' ?a' as a key in braces": header(DESCRIBED, f"x: {{{WIDE} ?a: b}}"),
    "the integer 2^63 as a key": header(DESCRIBED, f"{2**63}: a"),
    "the integer 2^63 as a key in braces": header(DESCRIBED, f"x: {{{2**63}: a}}"),
    "a wide integer after the tag of a text": header(DESCRIBED, f"x: !!str {WIDE}"),
    "a wide integer as the description in hex": header(f"description: {2**64:#x}"),
    "a wide integer with marks as the description": header(f"description: {2**64:_}"),
    "a key and a space of 1025 characters": header(DESCRIBED, "a" * 1024 + " : b"),
    "a key of 1025 characters and spaces": header(DESCRIBED, "a b" * 342 + ": b"),
    "a key in quotes of 1025 characters": header(DESCRIBED, '"' + "a" * 1023 + '": b'),
    "a key of 1025 characters in a map": header(DESCRIBED, "x:", "  " + "a" * 1025 + ": b"),
    "a key of 1025 characters in a list": header(DESCRIBED, "x:", "  - " + "a" * 1025 + ": b"),
    "a key of 1025 characters in braces": header(DESCRIBED, "x: {" + "a" * 1025 + ": b}"),
    "a key in quotes of 1025 characters in braces": header(
        DESCRIBED, "x: {'" + "a" * 1023 + "': b}"
    ),
    "a key and a space of 1025 characters in braces": header(
        DESCRIBED, "x: {" + "a" * 1024 + " : b}"
    ),
    "a key of 1026 bytes": header(DESCRIBED, "\u00e9" * 513 + ": b"),
    "a key of 1026 bytes in braces": header(DESCRIBED, "x: {" + "\u00e9" * 513 + ": b}"),
    "one number in two forms at the top": header(DESCRIBED, "1: a", "1.0: b"),
    "one boolean twice in a map": header(DESCRIBED, "x:", "  true: a", "  True: b"),
    "a space for a value in braces": header(DESCRIBED, "x: {a: }"),
    "a line break for a value in braces": header(DESCRIBED, "x: {a:", "  }"),
    "no value before a comma": header(DESCRIBED, "x: {a:, b: 1}"),
    "a space for a value before a comma": header(DESCRIBED, "x: {a: , b: 1}"),
    "no value after a key in quotes": header(DESCRIBED, 'x: {"a":}'),
    "a space before a colon without a value": header(DESCRIBED, "x: {a :}"),
    "a colon at the end of an item": header(DESCRIBED, "x: [a:]"),
    "a first half of a character": header(r'description: "a \ud83d"'),
    "a second half of a character": header(DESCRIBED, r'x: ["\ude80"]'),
    "two halves in the wrong order": header(DESCRIBED, r'x: "\ude80\ud83d"'),
    "two halves with eight digits": header(DESCRIBED, r'x: "\U0000d83d\U0000de80"'),
    "halves of four and eight digits": header(DESCRIBED, r'x: ["\ud83d\U0000de80"]'),
    "a pair and eight digits of a half": header(DESCRIBED, r'x: "\ud83d\ude80\U0000d83d\ude80"'),
    "a merge that can give a name": header(DESCRIBED, "<<: {name: 3}"),
    "a merge that can give a description": header(DESCRIBED, "<<: {description: Other.}"),
    "a merge with an escape": header(DESCRIBED, r'<<: {"n\x61me": 3}'),
    "a merge of no map": header(DESCRIBED, "<<: 3"),
    "a merge of a list": header(DESCRIBED, "<<: [a]"),
    "two merges": header(DESCRIBED, "<<: {a: b}", "<<: {c: d}"),
    "a merge over lines": header(DESCRIBED, "<<:", "  a: b"),
    "a quoted merge of no map": header(DESCRIBED, '"<<": 3'),
    "a string that a later key closes": header('description: "Works.', 'name: "n'),
    "a string in a map that stays open": header(DESCRIBED, "x:", '  y: "a'),
    "a string in brackets that stays open": header(DESCRIBED, 'x: ["a]'),
    "text right after a colon after a list": header(DESCRIBED, "x: [a]:b"),
    "a list as a key": header(DESCRIBED, "x:", "  - [a, b]: c"),
    "an item at the left edge in brackets": header(DESCRIBED, "x: [", "a", "]"),
    "a comment in a word in brackets": header(DESCRIBED, "x: [a", "  # b", "  c]"),
    "a string that ends on a line like a comment": header(DESCRIBED, "x: ['a", "  # b' c", "  d']"),
    "such a string in a map": header(DESCRIBED, 'x: {k: "a', '  # b" c', '  d"}'),
    "such a string in a list on lines": header(DESCRIBED, "x:", '  - ["a', '    # b" c', '    d"]'),
    "a bad escape on a line like a comment": header(DESCRIBED, 'x: ["a', r"  # \d", '  d"]'),
    "a line like a comment at the left edge": header(DESCRIBED, 'x: ["a', "# b", '  d"]'),
    "such a line in single quotes": header(DESCRIBED, "x: ['a", "# b", "  d']"),
    "such a line after an escaped line break": header(DESCRIBED, 'x: ["a\\', "# b", '  d"]'),
    "a dash at the left edge in brackets": header(DESCRIBED, 'x: ["a', '- b"]'),
    "such a dash above another line": header(DESCRIBED, 'x: ["a', "- b", '  c"]'),
    "such a line at the edge of a value": header(DESCRIBED, "x:", '  ["a', "  # b", '  d"]'),
    "a comment below a part of the brackets": header(DESCRIBED, "x: [a, # b", "  c]"),
    "a key over two lines in braces": header(DESCRIBED, "x: {a", "  b: c}"),
    "a colon below its key in braces": header(DESCRIBED, 'x: {"a"', "  : c}"),
    "a word and no space in braces": header(DESCRIBED, 'x: {a:"b"}'),
    "two brackets at the left edge": header(DESCRIBED, "x: [[", "]", "]"),
    "a list that goes on after the left edge": header(DESCRIBED, "x: [[", "  a", "], b]"),
    "a bracket below plain text": header(DESCRIBED, "x: a", "]"),
    "a bracket below no key": header("]", DESCRIBED),
    "a bracket above the left edge of an item": header(DESCRIBED, "x:", "  - [", "    a", "  ]"),
    "a list of another tag": header(DESCRIBED, "x: !!map [a]"),
    "a list tag before text": header(DESCRIBED, "x: !!seq a"),
    "a map with its tag": header(DESCRIBED, "x: !!map {a: b}"),
    "a tab before a key in a map": header(DESCRIBED, "x:", "  y:", "\tz: 1"),
    "a tab below plain text": header(DESCRIBED, "x: a", "\tb"),
    "a tab in block text": header(DESCRIBED, "x: |", "  a", "  \tb"),
    "a tab in brackets": header(DESCRIBED, "x: [", "  \ta", "  ]"),
    "a tab below an item": header(DESCRIBED, "x:", "  - a", "\t- b"),
    "a tab before a comment alone": header(DESCRIBED, "x:", "\t# y"),
    "33 lists in lists": header(DESCRIBED, "x:", "  " + "- " * 33 + "a"),
    "many lists in lists": header(DESCRIBED, "x:", "  " + "- " * 800 + "a"),
    "20 maps and 13 brackets": header(
        DESCRIBED, *(" " * n + "x:" for n in range(20)), " " * 20 + "x: " + "[" * 13 + "]" * 13
    ),
    "many maps in maps": header(DESCRIBED, *(" " * n + "x:" for n in range(400))),
    "text below a string": header('description: "Works." x'),
    "an escape that YAML has not": header(r'description: "a \d"'),
    "such an escape in a list": header(DESCRIBED, r'x: ["a \d"]'),
    "a list that stays open": header(DESCRIBED, "x: [a"),
    "no key": header("Works."),
    "a list and no key": header("- description: Works."),
    "a key twice in a map": header(DESCRIBED, "x:", "  a: 1", "  a: 2"),
    "a line that is no key": header(DESCRIBED, "<example>"),
    "a key above the first one": header("  name: n", DESCRIBED),
    "a key above the first one in a map": header(DESCRIBED, "x:", "    a: 1", "  b: 2"),
    "an unusual key in a map": header(DESCRIBED, "x:", "  <e>: 1"),
    "text below a list": header(DESCRIBED, "x: [a] # b", "    c"),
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
    "u01": (False, ("description: +.5",)),
    "u02": (False, ("description: 1.e3",)),
    "u03": (False, ("description: .5e3",)),
    "u04": (False, ("description: 0",)),
    "u05": (True, ("description: 00",)),
    "u06": (True, ("description: 007",)),
    "u07": (False, ("description: 0.5",)),
    "u08": (False, ("description: 1e-3",)),
    "u09": (True, ("description: 1e400",)),
    "u10": (False, ("description: 1234567890123456789",)),
    "u11": (True, ("description: -012",)),
    "u12": (False, ("description: -0x1F",)),
    "u13": (True, ("description: +.nan",)),
    "u14": (True, ("description: -inf",)),
    "u15": (True, ("description: +1_000",)),
    "u16": (False, ("description: 0x1f",)),
    "u17": (True, ("description: 0X",)),
    "u18": (True, ("description: 0b",)),
    "u19": (True, ("description: 0o",)),
    "u20": (True, ("description: 0b2",)),
    "u21": (True, ("description: 0B11",)),
    "u22": (True, ("description: 0O17",)),
    "u23": (True, ("description: 0x1_0",)),
    "u24": (True, ("description: .iNf",)),
    "u25": (True, ("description: 1.5e",)),
    "u26": (True, ("description: 1E",)),
    "u27": (True, ("description: 1_0.5",)),
    "u28": (True, ("description: 1.2.3",)),
    "u29": (True, ("description: 1:2:3",)),
    "u30": (True, ("description: 2027-1-1",)),
    "u31": (True, ("description: --",)),
    "u32": (True, ("description: True\u00a0",)),
    "u35": (False, ("description: [a, b]",)),
    "u36": (False, ("description: {a: b}",)),
    "u37": (True, ("description: &a Some text.",)),
    "u38": (True, ("description: !!str 12",)),
    "u39": (True, ("description: !!str Tagged text.",)),
    "u40": (True, ('description: "Quoted text."',)),
    "u41": (True, ("description: 'Single quoted.'",)),
    "u42": (False, ("description: Text with: a colon.",)),
    "u43": (True, ("description: Text # with a comment",)),
    "u44": (False, ("description: -",)),
    "u45": (False, ("description: - dash then text",)),
    "u46": (False, ("description: ? question",)),
    "u47": (False, ("description: @at sign",)),
    "u48": (False, ("description: `backtick",)),
    "u49": (False, ("description: %percent",)),
    "u50": (False, ("description: *star",)),
    "u53": (True, ("description: inf",)),
    "u54": (True, ("description: nan",)),
    "u55": (False, ("description: NULL ",)),
    "u56": (False, ("description: 0.0",)),
    "u57": (False, ("description: -0",)),
    "u58": (True, ("description: 1__0",)),
    "u59": (True, ("description: 0d12",)),
    "u60": (True, ("description: ١٢",)),
    "b01": (
        True,
        (
            "description: |",
            "  Block text.",
        ),
    ),
    "b02": (
        True,
        (
            "description: >",
            "  Folded text.",
        ),
    ),
    "b03": (
        True,
        (
            "description: Plain text",
            "  that continues.",
        ),
    ),
    "b04": (
        True,
        (
            "description:",
            "  Text on the next line.",
        ),
    ),
    "q01": (
        False,
        (
            "name: 0",
            "description: Name case 1.",
        ),
    ),
    "q02": (
        True,
        (
            "name: 0b",
            "description: Name case 2.",
        ),
    ),
    "q03": (
        False,
        (
            "name: 0.5",
            "description: Name case 3.",
        ),
    ),
    "q04": (
        True,
        (
            "name: -inf",
            "description: Name case 4.",
        ),
    ),
    "q05": (
        True,
        (
            'name: ""',
            "description: Name case 5.",
        ),
    ),
    "q06": (
        False,
        (
            "name: [a]",
            "description: Name case 6.",
        ),
    ),
    "q07": (
        False,
        (
            "name: {a: b}",
            "description: Name case 7.",
        ),
    ),
    "q08": (
        True,
        (
            "name: 12 items",
            "description: Name case 8.",
        ),
    ),
    "q09": (
        False,
        (
            "name: +12",
            "description: Name case 9.",
        ),
    ),
    "q10": (
        False,
        (
            "name: 1e3",
            "description: Name case 10.",
        ),
    ),
    "q11": (
        False,
        (
            "name: False",
            "description: Name case 11.",
        ),
    ),
    "q12": (
        False,
        (
            "name: Null",
            "description: Name case 12.",
        ),
    ),
    "q13": (
        False,
        (
            "name: .nan",
            "description: Name case 13.",
        ),
    ),
    "q14": (
        False,
        (
            "name: 0b11",
            "description: Name case 14.",
        ),
    ),
    "q15": (
        False,
        (
            "name: 0o17",
            "description: Name case 15.",
        ),
    ),
    "q16": (
        False,
        (
            "name: 1.",
            "description: Name case 16.",
        ),
    ),
    "q17": (
        True,
        (
            "name: &a text",
            "description: Name case 17.",
        ),
    ),
    "q18": (
        True,
        (
            'name: "true"',
            "description: Name case 18.",
        ),
    ),
    "q19": (
        True,
        (
            "name: ٣",
            "description: Name case 19.",
        ),
    ),
    "y, run 4": (True, ("description: Control.",)),
    "k01": (
        True,
        (
            "description: Works.",
            "argument-hint: [--fix]",
        ),
    ),
    "k02": (
        True,
        (
            "description: Works.",
            "args: [--stdio]",
        ),
    ),
    "k03": (
        True,
        (
            "description: Works.",
            "mcp:",
            "  server:",
            "    args: [--stdio, -v]",
        ),
    ),
    "k04": (
        True,
        (
            "description: Works.",
            "argument-hint: --fix",
        ),
    ),
    "k05": (
        True,
        (
            "description: Works.",
            "tools: [read, search]",
        ),
    ),
    "k06": (
        True,
        (
            "description: Works.",
            "tools:",
            "  - read",
            "  - search",
        ),
    ),
    "k07": (True, ("description: Works.\t",)),
    "k08": (True, ("description: Works\twith a tab.",)),
    "k09": (
        True,
        (
            "description: Works.",
            "other:\tvalue",
        ),
    ),
    "k10": (
        True,
        (
            "description: Works.",
            "hint: {a: -b}",
        ),
    ),
    "k11": (
        True,
        (
            "description: Works.",
            "hint: [a, [b, c]]",
        ),
    ),
    "k12": (
        True,
        (
            "description: Works.",
            "hint: [ ]",
        ),
    ),
    "k13": (
        True,
        (
            "description: Works.",
            'hint: "[--fix]"',
        ),
    ),
    "k14": (
        False,
        (
            "description: Works.",
            "glob: **/*.md",
        ),
    ),
    "k15": (
        True,
        (
            "description: Works.",
            'glob: "**/*.md"',
        ),
    ),
    "k16": (
        True,
        (
            "description: Works.",
            "hint: [<file>, --all]",
        ),
    ),
    "k17": (
        True,
        (
            "description: Works.",
            "model: gpt-5.2",
            "target: vscode",
        ),
    ),
    "k18": (
        True,
        (
            "description: Works.",
            "# a comment line",
            "name: k18",
        ),
    ),
    "k19": (
        True,
        (
            "description: Works.",
            "",
            "name: k19",
        ),
    ),
    "k20": (True, ('description: Use when a "quoted" word and it\'s fine.',)),
    "y, run 5": (True, ("description: Control.",)),
    "u33": (True, ('description: ""',)),
    "u34": (True, ("description: ''",)),
    "u51": (True, ("description: |",)),
    "u52": (True, ("description: >",)),
    "run 6 m03": (True, ("description: Works.", 'meta: {"a":1}')),
    "run 6 m04": (True, ("description: Works.", 'meta: {"a": 1}')),
    "run 6 m05": (True, ("description: Works.", 'meta: {a: 1, "b": [x, "y"]}')),
    "run 6 m06": (True, ("description: Works.", "hint: [a\xa0b]")),
    "run 6 m07": (True, ("description: &a\tText after a tab.",)),
    "run 6 m09": (True, ("description: Works.", "tools: [read, search] # both")),
    "run 6 m10": (False, ("description: Works.", "hint: [a, b]: c")),
    "run 6 m11": (True, ("description: Works.", "tools:", "- read", "- search")),
    "run 6 m12": (True, ("description: Works.", "url: [https://example.com/a, ./a/b.md]")),
    "run 6 m13": (False, ("\tdescription: Works.",)),
    "run 6 m14": (False, ("description: Works.", "map:", "\tkey: value")),
    "run 6 m15": (True, ("description: Works.", "<<: {a: b}")),
    "run 6 m17": (False, ('description: "Works.',)),
    "y, run 6": (True, ("description: Control.",)),
    "run 7 n01": (True, ("description: Works.", "<<: {<<: 3}")),
    "run 7 n02": (True, ("description: Works.", "x: {<<: 3}")),
    "run 7 n06": (True, ("description: Works.", 'meta: {"a":1,"b":2}')),
    "run 7 n07": (True, ("hint: [\xa0'b]", "description: Works.")),
    "y, run 7": (True, ("description: Control.",)),
    "run 9 q02": (True, ("description: Works.", 'x: ["a', "  # b", '  d"]')),
    "run 9 q03": (True, ("description: Works.", "x: ['a", "  # b", "  d']")),
    "run 9 q04": (True, ("description: Works.", "x: [a,", "  # b", "  d]")),
    "run 9 q05": (False, ("a: &a x", "hint: *a\xa0b", "description: Works.")),
    "run 9 q06": (True, ("description: \xa0Works.",)),
    "run 9 q07": (True, ("description: Works.", 'x: {k: "a', "  # b", '  d"}')),
    "run 9 q08": (True, ('x: ["a', "  # b", '  d"]', "description: Works.")),
    "run 10 r01": (
        False,
        (
            "description: Works.",
            "x: {true: a, True: b}",
        ),
    ),
    "run 10 r02": (
        False,
        (
            "description: Works.",
            "x: {1: a, 0x1: b}",
        ),
    ),
    "run 10 r03": (
        True,
        (
            "description: Works.",
            '"1": a',
            "1: b",
        ),
    ),
    "run 10 r04": (
        False,
        (
            "description: Works.",
            "x: {a:}",
        ),
    ),
    "run 10 r05": (False, ('description: "Go \\ud83d\\ude80"',)),
    "run 10 r06": (
        False,
        (
            "description: Works.",
            'x: ["\\ud83d\\ude80"]',
        ),
    ),
    "run 10 r07": (
        True,
        (
            "description: Works.",
            'x: ["a',
            "  ---",
            '  b"]',
        ),
    ),
    "run 10 r08": (
        True,
        (
            "description: Works.",
            'x: ["a',
            '] # "]',
        ),
    ),
    "run 10 r09": (
        True,
        (
            "description: Works.",
            "x: [a",
            "  - b]",
        ),
    ),
    "run 10 r10": (
        True,
        (
            "description: Works.",
            "x: [a?b]",
        ),
    ),
    "run 10 r11": (
        True,
        (
            "description: Works.",
            'x: ["a\\',
            '  # b"]',
        ),
    ),
    "run 10 r12": (
        False,
        (
            "description: Works.",
            "true: a",
            "True: b",
        ),
    ),
    "run 10 r14": (
        False,
        (
            "description: Works.",
            "x: {a: 1, a: 2}",
        ),
    ),
    "run 12 t01": (
        True,
        (
            "description: Works.",
            "x: {.inf: a}",
        ),
    ),
    "run 12 t02": (
        True,
        (
            "description: Works.",
            "x: {.nan: a}",
        ),
    ),
    "run 12 t03": (
        True,
        (
            "description: Works.",
            "x: {.inf: a, -.inf: b}",
        ),
    ),
    "run 12 t04": (
        True,
        (
            "description: Works.",
            "null: a",
        ),
    ),
    "run 12 t05": (
        True,
        (
            "description: Works.",
            "x:",
            "  null: a",
        ),
    ),
    "run 12 t06": (
        True,
        (
            "description: Works.",
            "x: .inf",
        ),
    ),
    "run 12 t07": (
        False,
        (
            "description: Works.",
            "x: 18446744073709551616",
        ),
    ),
    "run 12 t08": (
        False,
        (
            "description: Works.",
            "x: {18446744073709551616: a}",
        ),
    ),
    "run 12 t09": (
        False,
        (
            "description: Works.",
            "a" * 1025 + ": b",
        ),
    ),
    "run 12 t10": (
        False,
        (
            "description: Works.",
            "x: {1: a, 0x01: b}",
        ),
    ),
    "run 12 t11": (
        False,
        (
            "description: Works.",
            "x: {-1: a, -1: b}",
        ),
    ),
    "run 12 t12": (
        False,
        (
            "description: Works.",
            "'a': 1",
            '"a": 2',
        ),
    ),
    "run 12 t13": (
        False,
        (
            "description: Works.",
            '"description": Other.',
        ),
    ),
    "run 12 t14": (
        False,
        (
            "description: Works.",
            'x: {"\\x61": 1, a: 2}',
        ),
    ),
    "run 12 t15": (
        False,
        (
            "description: Works.",
            "x: [{a:}]",
        ),
    ),
    "run 12 t16": (
        False,
        (
            "description: Works.",
            "x: {http://x:}",
        ),
    ),
    "run 12 t19": (
        True,
        (
            "description: Works.",
            "x: 9223372036854775808",
        ),
    ),
    "run 12 t20": (
        True,
        (
            "description: Works.",
            "a" * 1024 + ": b",
        ),
    ),
    "run 13 v13": (True, ("description: Works.", 'x: "18446744073709551616"')),
    "run 13 v15": (False, ("description: Works.", "x: &a 18446744073709551616")),
    "run 13 v16": (False, ("description: Works.", "x: [18446744073709551616]")),
    "run 13 v17": (False, ("description: 18446744073709551616",)),
    "run 13 v18": (True, ('description: "18446744073709551616"',)),
    "run 13 v24": (False, ("description: Works.", "a" * 3000 + ": b")),
    "run 14 r03": (False, ("description: Works.", "x: [18446744073709551616: a]")),
    "run 14 r04": (False, ("description: Works.", "18446744073709551616: a")),
    "run 14 r05": (False, ("description: Works.", "1" * 1025 + ": b")),
    "run 14 r06": (False, ("description: Works.", "a-_1" * 257 + ": b")),
    "run 14 r07": (False, ("description: Works.", "x:", "  - 18446744073709551616")),
    "run 14 r08": (False, ("description: Works.", "x:", "  18446744073709551616: a")),
    "run 14 r09": (False, ("description: Works.", "x: {a: 18446744073709551616}")),
    "run 14 r10": (True, ("description: Works.", "x: 18446744073709551616.0")),
    "run 14 r11": (True, ("description: Works.", '"' + "a" * 1022 + '": b')),
    "run 14 r12": (True, ("description: Works.", "x: " + "a" * 5000)),
    "run 14 r13": (False, ("description: Works.", "x: 18446744073709551616 # c")),
    "run 14 r14": (True, ("description: Works.", "x: 1.8446744073709551616e19")),
    "run 14 r16": (False, ("description: Works.", "x:", "  18446744073709551616")),
    "run 14 r17": (False, ("name: 18446744073709551616", "description: Works.")),
    "run 14 r18": (False, ("description: Works.", "x: [a, 18446744073709551616]")),
}
"""Runs of Copilot CLI 1.0.129 on 2027-01-01: whether it registered a file with these lines."""


@pytest.mark.parametrize(("registers", "lines"), MEASURED.values(), ids=MEASURED)
def test_each_measured_header_has_the_measured_verdict(
    lines: tuple[str, ...], *, registers: bool, tmp_path: Path
) -> None:
    source = copilot(tmp_path, {}, X, Y)
    rewrite(source, Y, header(*lines))
    assert agent_paths(HOSTS["copilot"].ingest(source)) == ({X, Y} if registers else {X})


STRICTER: dict[str, tuple[str, ...]] = {
    "run 7 n03": ("description: Works.", "<<: 3"),
    "run 7 n04": ("description: Works.", "<<: {description: Other.}"),
    "run 7 n05": ("<<: {description: Other.}",),
    "run 7 n08": ("description: Works.", "x:", "  " + "- " * 33 + "a"),
    "run 7 n09": ("description: Works.", "x:", "  " + "- " * 60 + "a"),
    "run 7 n10": ("description: Works.", "x: " + "[" * 40 + "a" + "]" * 40),
    "run 7 n11": ("description: Works.", "<<: [a]"),
    "run 10 r13": ("description: Works.", "x: [a,", "b]"),
    "run 12 t17": (
        "description: Works.",
        "x: {~: a}",
    ),
    "run 12 t18": (
        "description: Works.",
        "~: a",
    ),
    "run 13 v01": ("description: Works.", "x: 9223372036854775809"),
    "run 13 v02": ("description: Works.", "x: 18446744073709551615"),
    "run 13 v03": ("description: Works.", "x: 18446744073709551617"),
    "run 13 v04": ("description: Works.", "x: 340282366920938463463374607431768211456"),
    "run 13 v05": ("description: Works.", "x: -9223372036854775808"),
    "run 13 v06": ("description: Works.", "x: -9223372036854775809"),
    "run 13 v07": ("description: Works.", "x: 0x8000000000000000"),
    "run 13 v08": ("description: Works.", "x: 0x10000000000000000"),
    "run 13 v09": ("description: Works.", "x: +18446744073709551616"),
    "run 13 v10": ("description: Works.", "x: 18_446_744_073_709_551_616"),
    "run 13 v11": ("description: Works.", "x: 018446744073709551616"),
    "run 13 v12": ("description: Works.", "x: {9223372036854775808: a}"),
    "run 13 v14": ("description: Works.", "x: !!str 18446744073709551616"),
    "run 13 v19": ("description: Works.", '"' + "a" * 1023 + '": b'),
    "run 13 v20": ("description: Works.", "x: {" + "a" * 1025 + ": b}"),
    "run 13 v21": ("description: Works.", "x:", "  " + "a" * 1025 + ": b"),
    "run 13 v22": ("description: Works.", "\u00e9" * 600 + ": b"),
    "run 13 v23": ("description: Works.", "a" * 1024 + " : b"),
    "run 14 r01": ("description: Works.", "x: [18446744073709551616#c]"),
    "run 14 r02": ("description: Works.", "x: [18446744073709551616 ?a]"),
    "run 14 r15": ("description: Works.", "x: [18446744073709551616 :a]"),
    "run 9 q01": ("description: Works.", 'x: ["a', '  # b" c', '  d"]'),
}


@pytest.mark.parametrize("lines", STRICTER.values(), ids=STRICTER)
def test_a_measured_header_outside_the_rules_stays_in_doubt(lines: tuple[str, ...]) -> None:
    """Copilot registered each file but n05, q01, v03, v06, v08, v09, and v19 to v23.

    xchg rejects them, which loses no agent silently.
    """
    verdict = copilotheader.judge(Y, header(*lines).encode())
    assert isinstance(verdict, copilotheader.Doubtful)


@pytest.mark.parametrize(
    ("lists", "brackets", "registers"),
    [(0, 32, True), (0, 33, False), (20, 12, True), (20, 13, False), (32, 1, False)],
)
def test_one_bound_counts_lists_on_lines_and_in_brackets(
    lists: int, brackets: int, *, registers: bool
) -> None:
    text = header(DESCRIBED, "x:", "  " + "- " * lists + "[" * brackets + "]" * brackets)
    verdict = copilotheader.judge(Y, text.encode())
    assert isinstance(verdict, copilotheader.Registers if registers else copilotheader.Doubtful)


SPACES = [chr(code) for code in range(sys.maxunicode + 1) if chr(code).isspace()]
"""What Python takes for white space. YAML has only the space, the tab, and the line break."""
NEAR_A_SPACE = (
    "hint: [{}'b]",
    "hint: [a,{}'b]",
    'hint: [a{}"b]',
    "hint: [&a{}'b]",
    "hint: [a{}#b]",
    "hint: {{a:{}'b}}",
    "hint: {{{}'a: b}}",
    "hint: {}'b",
    "hint: a{}'b",
    "hint: {}[b",
    "hint: &a{}'b",
    "hint: {}|",
    "hint:{}'b",
    "hint:\n  - {}'b",
    "hint:\n  {}'b",
)


@pytest.mark.parametrize("line", NEAR_A_SPACE)
@pytest.mark.parametrize("space", SPACES, ids=ascii)
def test_a_header_that_registers_gives_its_description(space: str, line: str) -> None:
    """The judge and the reader of the description agree on what is a space."""
    data = header(line.format(space), DESCRIBED).encode()
    match copilotheader.judge(Y, data):
        case copilotheader.Registers():
            assert agentfile.described(data) == Text("Works.")
        case copilotheader.PassedOver() | copilotheader.Doubtful():
            pass


@pytest.mark.parametrize("space", ["\xa0", "\u3000", "\u2003"])
def test_an_unusual_space_in_brackets_is_a_character(space: str, tmp_path: Path) -> None:
    """Run 7 n07, and characters to which the same rule applies."""
    source = copilot(tmp_path, {}, Y)
    rewrite(source, Y, header(f"hint: [{space}'b]", DESCRIBED))
    market = HOSTS["copilot"].ingest(source)
    assert y_of(market).description == "Works."
    files = HOSTS["codex"].project(market, source).files
    (path,) = [path for path in files if path.endswith("y.toml")]
    assert 'description = "Works."' in files[path].data.decode()


@pytest.mark.parametrize(
    ("string", "found"),
    [
        (r'"\ud83d\ude80"', Halves.PAIRS),
        (r'"\ud83d\ud83d\ude80"', Halves.OTHER),
        (r'"\ud83d"', Halves.OTHER),
        (r'"\uDE80 \ud83d\ude80"', Halves.OTHER),
        (r'"\U0000DE80"', Halves.OTHER),
        (r'"\\ud83d \ud7ff\ue000"', Halves.NONE),
        (r"'\ud83d'", Halves.NONE),
    ],
)
def test_an_escape_can_state_half_a_character(string: str, found: Halves) -> None:
    assert halves(string) is found


def test_a_description_that_xchg_cannot_read_leaves_a_doubt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No known header gets here, because the judge and the reader have the same rules."""

    def unread(_inner: list[str], _key: str) -> Unread:
        return Unread("no reading")

    monkeypatch.setattr(yamltext, "read", unread)
    verdict = copilotheader.judge(Y, header(DESCRIBED).encode())
    assert verdict == copilotheader.Doubtful("no reading")


TOOLS: dict[str, tuple[str, ...]] = {
    "run 6 m01": ("tools: [", "  read", "]"),
    "run 6 m02": ("tools: [", "  read,", "  search", "  ]"),
    "run 6 m08": ("tools: [read, search,]",),
    "run 6 m16": ("tools: !!seq [read]",),
}


@pytest.mark.parametrize("lines", TOOLS.values(), ids=TOOLS)
def test_a_tool_list_that_xchg_does_not_read_is_no_doubt_about_the_header(
    lines: tuple[str, ...], tmp_path: Path
) -> None:
    """Copilot registered each file. The rejection says that only the tools are unclear."""
    text = header(DESCRIBED, *lines)
    assert copilotheader.judge(Y, text.encode()) == copilotheader.Registers()
    source = copilot(tmp_path, {}, X, Y)
    rewrite(source, Y, text)
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS["copilot"].ingest(source)
    assert outcome.value.code == "UNDECIDABLE_TOOLS"


MARK = "\ufeff"
MARKED = header(DESCRIBED, "tools: [read]", "argument-hint: path")


def marked(root: Path, text: str = MARK + MARKED) -> Path:
    source = copilot(root, {}, X, Y)
    rewrite(source, Y, text)
    return source


def y_of(market: ir.Marketplace) -> ir.Agent:
    (found,) = (a for plugin in market.plugins for a in plugin.of(ir.Agent) if a.path == Y)
    return found


def test_the_ir_has_the_facts_below_a_byte_order_mark(tmp_path: Path) -> None:
    """Runs bom and bomtools: Copilot registered the file."""
    found = y_of(check(HOSTS["copilot"], marked(tmp_path)).market)
    assert found.description == "Works."
    assert found.tools == ir.OnlyTools((ir.Capability.READ,))


@pytest.mark.parametrize("target", ["codex", "pi"])
def test_a_header_below_a_byte_order_mark_is_no_instruction(target: str, tmp_path: Path) -> None:
    source = marked(tmp_path)
    projection = HOSTS[target].project(HOSTS["copilot"].ingest(source), source)
    suffix = {"codex": "y.toml", "pi": "-y.md"}[target]
    (path,) = [path for path in projection.files if path.endswith(suffix)]
    written = projection.files[path].data.decode()
    assert "Body." in written
    assert "argument-hint" not in written
    assert written.count("Works.") == 1


def test_codex_loses_each_other_key_below_a_byte_order_mark(tmp_path: Path) -> None:
    source = marked(tmp_path)
    projection = HOSTS["codex"].project(HOSTS["copilot"].ingest(source), source)
    details = [f.detail for f in projection.findings if f.subject == Y]
    assert any("argument-hint" in detail for detail in details)
    assert not any(f.code.value == "DERIVED" for f in projection.findings if f.subject == Y)


@pytest.mark.parametrize("target", ["claude", "codex", "pi", "amp"])
def test_another_host_gets_the_file_without_the_byte_order_mark(
    target: str, tmp_path: Path
) -> None:
    results: list[Projection] = []
    for name, text in {"plain": MARKED, "marked": MARK + MARKED}.items():
        root = tmp_path / name
        root.mkdir()
        source = marked(root, text)
        results.append(HOSTS[target].project(HOSTS["copilot"].ingest(source), source))
    plain, other = results
    assert other.files == plain.files
    (finding,) = [f for f in other.findings if f not in plain.findings]
    assert (finding.code.value, finding.subject) == ("REWRITTEN", Y)
    assert "byte order mark" in finding.detail
    assert [f for f in plain.findings if f not in other.findings] == []


@pytest.mark.parametrize("target", ["codex", "pi"])
def test_a_byte_order_mark_of_claude_stays(target: str, tmp_path: Path) -> None:
    """No run shows what Claude does with it."""
    source = one(tmp_path, MARK + header("name: x", DESCRIBED), "x", "claude")
    found = HOSTS[target].project(source, tmp_path).findings
    assert not any("reads past the byte order mark" in f.detail for f in found)


def test_copilot_gets_its_byte_order_mark_back(tmp_path: Path) -> None:
    source = marked(tmp_path)
    projection = HOSTS["copilot"].project(HOSTS["copilot"].ingest(source), source)
    (path,) = [path for path in projection.files if path.endswith(Y)]
    assert projection.files[path].data.decode() == MARK + MARKED
    assert projection.findings == ()


def test_a_new_header_has_no_byte_order_mark(tmp_path: Path) -> None:
    source = one(tmp_path, MARK + header("name: x", DESCRIBED), "Other.", "copilot")
    projection = HOSTS["copilot"].project(source, tmp_path)
    (path,) = [path for path in projection.files if path.endswith(X)]
    written = projection.files[path].data.decode()
    assert written.startswith("---\n")
    assert 'description: "Other."\n' in written
    assert DESCRIBED not in written


@pytest.mark.parametrize("line", ['""', "''", "|", ">"])
def test_the_name_stands_for_an_empty_description_with_a_finding(line: str, tmp_path: Path) -> None:
    """Runs u33, u34, u51, u52: Copilot registered the agent with an empty description."""
    source = copilot(tmp_path, {}, Y)
    rewrite(source, Y, header(f"description: {line}"))
    market = check(HOSTS["copilot"], source).market
    ((found,),) = (plugin.of(ir.Agent) for plugin in market.plugins)
    assert found.description == "y"
    assert HOSTS["copilot"].project(market, source).findings == ()
    for target in ("claude", "codex", "pi"):
        findings = HOSTS[target].project(market, source).findings
        details = [f.detail for f in findings if f.code.value == "DERIVED"]
        assert any("The agent has no description" in detail for detail in details), target


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("&a Some text.", "Some text."),
        ("!!str 12", "12"),
        ("!!str Tagged text.", "Tagged text."),
        ("Works.\t", "Works."),
        ("Works\twith a tab.", "Works\twith a tab."),
    ],
)
def test_the_ir_has_the_text_that_copilot_reads(value: str, text: str, tmp_path: Path) -> None:
    """Runs u37 to u39, k07, and k08."""
    source = copilot(tmp_path, {}, Y)
    rewrite(source, Y, header(f"description: {value}"))
    ((found,),) = (p.of(ir.Agent) for p in HOSTS["copilot"].ingest(source).plugins)
    assert found.description == text


@pytest.mark.parametrize(
    "text", [lines for registers, lines in MEASURED.values() if registers], ids=str
)
def test_a_measured_header_that_registers_gives_the_description_of_its_line(
    text: tuple[str, ...],
) -> None:
    data = header(*text).encode()
    assert not isinstance(agentfile.described(data), Unread)
    if DESCRIBED in text:
        assert agentfile.described(data) == Text("Works.")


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
    rewrite(source, XM, UNDECIDED["an alias"])
    assert ids(HOSTS["copilot"].ingest(source)) == {"x": X}


def test_a_first_file_that_xchg_cannot_decide_rejects_in_a_list(tmp_path: Path) -> None:
    source = copilot(tmp_path, {"agents": [f"./{X}", f"./{XM}"]}, X, XM)
    rewrite(source, X, UNDECIDED["an alias"])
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


NAMES = {
    "name: 3": "3",
    "name: true": "true",
    "name: .inf": ".inf",
    "name: 0": "0",
    "name: -0x1f": "-0x1f",
    f"name: {WIDE}": WIDE,
    f"name: {2**64 + 1}": str(2**64 + 1),
}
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


@pytest.mark.parametrize("name", ["0b", "-inf", "1.5e", "007", "yes", "1_000", "'3'"])
def test_a_name_that_copilot_reads_as_text_stays(name: str, tmp_path: Path) -> None:
    """Runs q02, q04, p04, and texts like them."""
    text = header(f"name: {name}", "description: Works.")
    projection = HOSTS["copilot"].project(one(tmp_path, text, "Works."), tmp_path)
    assert stated(projection) == [f"./{X}", f"./{Y}"]
    assert [f for f in projection.findings if f.subject == X] == []
    (path,) = [path for path in projection.files if path.endswith(X)]
    assert projection.files[path].data.decode() == text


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
        ("name: x", "description: Works.", "<<: [a]"),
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
