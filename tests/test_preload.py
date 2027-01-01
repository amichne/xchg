"""An agent's preloaded skills survive projection between hosts, or the loss is a finding."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, override

import pytest
from support import CASES, ROOT, case_spec, market

from xchg import ir, preload
from xchg.findings import Code
from xchg.hosts import HOSTS
from xchg.hosts.claude import Claude
from xchg.ir import (
    Agent,
    ComposedSource,
    EveryTool,
    FileRef,
    InheritedModel,
    Invocation,
    LocalSource,
    Marketplace,
    Plugin,
)
from xchg.jsonvalue import Rejected
from xchg.normal import check
from xchg.paths import Memory
from xchg.preload import Slot

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.hosts.base import Projection

WHERE = "kit: agents/critic.md"
SLOTS = {name: host.convention.preload for name, host in HOSTS.items()}


def framed(text: str) -> bytes:
    return f"---\nname: critic\n{text}---\nBody.\n".encode()


READ = {
    "a block list": ("skills:\n  - review\n  - plan\n", ("review", "plan")),
    "a block list at the left edge": ("skills:\n- review\n- plan\nmodel: x\n", ("review", "plan")),
    "a flow list": ("skills: [review, plan]\n", ("review", "plan")),
    "a flow list with a comment": ("skills: [ review ,plan ]  # both\n", ("review", "plan")),
    "comments between the items": ("skills: # all\n\n  # a\n  - review # b\n", ("review",)),
    "an empty flow list": ("skills: []\n", ()),
    "a quoted key": ('"skills": [review]\n', ("review",)),
    "a name that starts with a digit": ("skills: [3d-model, 2fa]\n", ("3d-model", "2fa")),
    "a name with a space": ("skills:\n  - release notes\n", ("release notes",)),
    "a name of another plugin": ("skills: [kit:review]\n", ("kit:review",)),
    "no key": ("model: x\n", ()),
    "the key in another mapping": ("metadata:\n  skills: [review]\n", ()),
    "the key in a block scalar": ("description: |\n  skills: [review]\n", ()),
}


@pytest.mark.parametrize(("text", "expected"), READ.values(), ids=READ)
def test_both_list_forms_are_read(text: str, expected: tuple[str, ...]) -> None:
    assert preload.names(framed(text), WHERE) == expected
    windows = framed(text).replace(b"\n", b"\r\n")
    assert preload.names(windows, WHERE) == expected


OTHER_SHAPES = {
    "a comma-separated scalar": "skills: review, plan\n",
    "one scalar": "skills: review\n",
    "no value": "skills:\n",
    "null": "skills: null\n",
    "a mapping": "skills:\n  review: true\n",
    "a flow mapping": "skills: {review: true}\n",
    "a quoted name": 'skills: ["review"]\n',
    "a quoted item": "skills:\n  - 'review'\n",
    "a boolean item": "skills: [true]\n",
    "a number item": "skills:\n  - 12\n",
    "a date item": "skills:\n  - 2027-01-01\n",
    "an empty item": "skills: [review, , plan]\n",
    "an empty block item": "skills:\n  -\n  - plan\n",
    "a nested list": "skills:\n  - - review\n",
    "a nested flow list": "skills: [[review]]\n",
    "an item that wraps": "skills:\n  - release\n    notes\n",
    "items at two depths": "skills:\n  - review\n    - plan\n",
    "a flow list with lines below it": "skills: [review]\n  - plan\n",
    "a flow list that wraps": "skills: [review,\n  plan]\n",
    "the key twice": "skills: [review]\nskills: [plan]\n",
    "an alias": "skills: *all\n",
    "a time item": "skills: [2001-12-14T21:59:43Z]\n",
    "a time item with a zone": "skills:\n  - 2001-12-14t21:59:43.10-05:00\n",
    "a time item with a distant zone": "skills:\n  - 2001-12-14 21:59:43.10 +5\n",
    "a base 60 item": "skills: [190:20:30]\n",
    "a base 60 item with a fraction": "skills: [190:20:30.15]\n",
    "a hexadecimal item": "skills: [0x1F]\n",
    "a null item": "skills: [~]\n",
    "an infinity item": "skills: [.inf]\n",
    "an item that is no number": "skills: [.NaN]\n",
    "a signed number item": "skills: [+1]\n",
    "a block scalar": "skills: |\n  review\n",
}


@pytest.mark.parametrize("text", OTHER_SHAPES.values(), ids=OTHER_SHAPES)
def test_any_other_shape_is_rejected_by_name(text: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = preload.names(framed(text), WHERE)
    assert outcome.value.code == "UNDECIDABLE_PRELOAD"
    assert outcome.value.message.startswith(WHERE + ": ")


WITHOUT_KEY = {
    "a wrapped quoted description": framed('description: "Look for work,\n  and report."\n'),
    "a wrapped description with the word": framed('description: "Use\n  skills: all of them"\n'),
    "an anchor": framed("description: &a Look\n"),
    "a tab as indentation": framed("tools:\n\t- Read\n"),
    "a wrapped flow list": framed("tools: [Read,\n  Grep]\n"),
    "a merge key": framed("<<: *defaults\n"),
    "a flow mapping": b"---\n{name: critic}\n---\n",
    "a merge key and the word in a sentence": framed(
        'description: "Audit skills: names"\nbase: &b {model: x}\n<<: *b\n'
    ),
    "a flow mapping and the word in a sentence": (
        b'---\n{name: critic, description: "Audit skills: names"}\n---\n'
    ),
    "a flow mapping and a longer key": b"---\n{name: critic, skills-dir: x}\n---\n",
    "an explicit key with another name": framed("? &a tools\n: [Read]\n"),
    "an alias of another name": framed("name: &k tools\n*k : [Read]\n"),
    "a compact explicit key with another name": b"---\n{?name: critic}\n---\n",
    "a question in a flow mapping": b'---\n{name: "Which skills? skills-dir"}\n---\n',
    "a flow mapping on the opening line": b"--- {name: critic}\n---\n",
    "a flow mapping on the opening line and the word in a sentence": (
        b'--- {name: critic, description: "Audit skills: names"}\n---\n'
    ),
    "a block scalar on the opening line": b"--- |\n  skills are text\n---\n",
    "a flow mapping and the word in a comment": b"---\n{name: critic}\n# Ask, skills: x\n---\n",
    "the word in a comment line in front of a quote": (
        b"---\n{name: critic}\n# Ask, skills: don't\n---\n"
    ),
    "the word in a comment line after a quote": (
        b"---\n{name: critic}\n# Don't ask, skills: x\n---\n"
    ),
    "the word in a comment line after a quote of another kind": (
        b'---\n{name: "critic"}\n# Don\'t ask, skills: x\n---\n'
    ),
    "the word in a comment line below a comment with a quote": (
        b"---\n{name: critic}\n# Don't\n# Don't ask, skills: x\n---\n"
    ),
    "a closing line with a space above bold text": (
        b"---\nname: critic\n--- \n**Check** agents, skills, hooks.\n"
    ),
    "a closing line with a space above a bullet": (
        b"---\nname: critic\n--- \n* Check agents, skills, hooks.\n"
    ),
    "a closing line with a tab": b"---\nname: critic\n---\t\nskills: how to use them\n",
    "a closing line between carriage returns": (
        b"--- # agent\nname: critic\r---\rskills: how to use them\n"
    ),
    "a byte order mark in front of a comment without the word": (
        b"---\n{name: critic}\n\xef\xbb\xbf# Don't ask\n---\n"
    ),
    "no frontmatter": b"skills: [review]\n",
    "no closing delimiter": b"---\nname: critic\n",
    "a byte order mark": b"\xef\xbb\xbf---\nname: critic\n---\nskills: [review]\n",
    "a file that is not UTF-8": b"---\nname: \xff\n---\nskills: [review]\n",
    "text that is not UTF-8": b"skills: \xff\n",
    "an empty file": b"",
}


@pytest.mark.parametrize("data", WITHOUT_KEY.values(), ids=WITHOUT_KEY)
def test_a_file_without_the_key_needs_no_readable_frontmatter(data: bytes) -> None:
    assert preload.names(data, WHERE) == ()
    assert preload.write(data, (), WHERE) == data


HIDDEN_KEY = {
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


@pytest.mark.parametrize("data", HIDDEN_KEY.values(), ids=HIDDEN_KEY)
def test_a_key_that_a_host_could_find_is_never_dropped(data: bytes) -> None:
    for refuse in (
        lambda: preload.names(data, WHERE),
        lambda: preload.write(data, (), WHERE),
    ):
        with pytest.raises(Rejected) as outcome:
            _ = refuse()
        assert outcome.value.code == "UNDECIDABLE_PRELOAD"


WORD_IN_ANOTHER_PLACE = {
    "text of a string that wraps to the left edge": framed(
        'description: "Use\nskills: all of them"\n'
    ),
    "text of a string that wraps, above a merge": framed(
        'description: "Use\n  skills: all of them"\nbase: &b {model: x}\n<<: *b\n'
    ),
    "text of a block scalar on the opening line": b"--- |\nskills: all of them\n---\n",
    "text that a colon joins to the word": b"---\nskills:review\n---\n",
    "a comment at the end of a line": b"---\n{name: critic} # Ask, skills: x\n---\n",
    "a comment line after a quote that a line above has too": (
        b"---\n{name: 'critic'}\n# Don't ask, skills: x\n---\n"
    ),
    "a key of an inner mapping": b"---\n{name: critic, metadata: {skills: 3}}\n---\n",
    "an item of a list": b"---\n{name: critic, tags: [skills]}\n---\n",
    "a value with an anchor": b"---\n{name: critic, topic: &t skills}\n---\n",
    "a whole document": b"--- !!str skills\n---\n",
    "text that is not YAML": b"---\n{name: critic, skills\n---\n",
    "the body above a rule, below a closing line with a space": (
        b"---\nname: critic\n--- \n* Check agents, skills, hooks.\n\n---\n\nMore.\n"
    ),
    "a document that the host does not read": b"---\nname: critic\n--- # b\nskills: [a]\n---\n",
    "a mapping with a tag that a reader refuses": b"---\n!!str {skills: [review]}\n---\n",
}
"""Each reason why a file rejects although no host finds the key. The documentation has the list."""


@pytest.mark.parametrize("data", WORD_IN_ANOTHER_PLACE.values(), ids=WORD_IN_ANOTHER_PLACE)
def test_the_word_in_another_place_rejects_too(data: bytes) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = preload.names(data, WHERE)
    assert outcome.value.code == "UNDECIDABLE_PRELOAD"


@pytest.mark.parametrize("wanted", [(), ("plan",), ("review", "plan"), ("release notes", "3d")])
@pytest.mark.parametrize("text", [text for text, _ in READ.values()], ids=READ)
def test_a_written_file_states_the_list(text: str, wanted: tuple[str, ...]) -> None:
    for data in (framed(text), framed(text).replace(b"\n", b"\r\n")):
        written = preload.write(data, wanted, WHERE)
        assert preload.names(written, WHERE) == wanted
        assert preload.write(written, wanted, WHERE) == written
        assert (written == data) == (preload.names(data, WHERE) == wanted)
        assert (b"\r\n" in written) == (b"\r\n" in data)
        assert written.replace(b"\r\n", b"\n").endswith(b"---\nBody.\n")


def test_the_written_form_is_a_block_list_in_place() -> None:
    data = framed("skills: [review]\nmodel: x\n")
    assert preload.write(data, ("plan", "review"), WHERE) == framed(
        "skills:\n  - plan\n  - review\nmodel: x\n"
    )
    assert preload.write(data, (), WHERE) == framed("model: x\n")
    assert preload.write(framed(""), ("plan",), WHERE) == framed("skills:\n  - plan\n")
    assert preload.write(b"Body.\n", ("plan",), WHERE) == b"---\nskills:\n  - plan\n---\nBody.\n"


EMPTIED = {
    "a comment of the list": (
        "description: |\n  text\nskills:\n  - review\n  # note\n",
        "description: |\n  text\n",
    ),
    "a comment below a list in brackets": (
        "description: |\n  text\nskills: [review]\n\n  # note\nmodel: x\n",
        "description: |\n  text\nmodel: x\n",
    ),
    "a blank line that a scalar would keep": (
        "description: |+\n  text\nskills:\n  - review\n\nmodel: x\n",
        "description: |+\n  text\nmodel: x\n",
    ),
    "a comment at the left edge, which ends the scalar": (
        "description: |+\n  text\nskills:\n  - review\n  # note\n# The model\n\nmodel: x\n",
        "description: |+\n  text\n# The model\n\nmodel: x\n",
    ),
}


@pytest.mark.parametrize(("text", "expected"), EMPTIED.values(), ids=EMPTIED)
def test_a_removed_list_leaves_no_line_to_the_scalar_above_it(text: str, expected: str) -> None:
    assert preload.write(framed(text), (), WHERE) == framed(expected)
    windows = framed(text).replace(b"\n", b"\r\n")
    assert preload.write(windows, (), WHERE) == framed(expected).replace(b"\n", b"\r\n")


def test_a_list_that_stays_keeps_the_comment_below_it() -> None:
    text = "description: |\n  text\nskills:\n  - review\n  # note\n"
    assert preload.write(framed(text), ("plan",), WHERE) == framed(text.replace("review", "plan"))


@pytest.mark.parametrize(
    ("data", "name"),
    [(framed(""), "true"), (framed(""), "a: b"), (framed('d: "a\n  b"\n'), "plan")],
)
def test_a_list_that_ingest_could_not_read_back_is_not_written(data: bytes, name: str) -> None:
    with pytest.raises(Rejected) as outcome:
        _ = preload.write(data, (name,), WHERE)
    assert outcome.value.code == "UNDECIDABLE_PRELOAD"


def agents(source: Marketplace) -> dict[tuple[str, str], tuple[str, ...]]:
    return {(p.name, a.path): a.skills for p in source.plugins for a in p.of(Agent)}


@pytest.mark.parametrize(
    ("case", "target"),
    [(case, target) for case in CASES for target in case_spec(case)[1]],
    ids=lambda value: value if isinstance(value, str) else value.name,
)
def test_a_preload_survives_a_host_pair_or_a_finding_names_it(case: Path, target: str) -> None:
    """The law for every host: what an ingest of the projection lacks, a finding names."""
    source = market(case)
    projection = HOSTS[target].project(source, case / "input")
    after = agents(HOSTS[target].ingest(Memory(projection.files)))
    lost = {
        (f.plugin, f.subject): f.detail
        for f in projection.findings
        if f.code is Code.DROPPED and " preloads " in f.detail
    }
    for (plugin, path), skills in agents(source).items():
        detail = lost.pop((plugin, path), "")
        kept = after.get((plugin, path), ())
        assert all(name in detail for name in skills if name not in kept)
        assert list(kept) == [name for name in skills if name in kept]
        if SLOTS[target] is Slot.NO_SLOT:
            assert kept == ()
            assert bool(detail) == bool(skills)
    assert lost == {}


def test_the_cases_take_a_preload_from_each_host_that_states_one_to_every_host() -> None:
    """Without a case for a pair, the law above would say nothing about it."""
    pairs = {
        (origin, target)
        for case in CASES
        if any(agents(market(case)).values())
        for origin, targets in (case_spec(case),)
        for target in targets
    }
    stating = {name for name, slot in SLOTS.items() if slot is Slot.FRONTMATTER}
    assert pairs == {(origin, target) for origin in stating for target in HOSTS}


def test_a_case_loses_a_part_of_a_list_on_each_host_that_reads_it() -> None:
    """A case that loses a whole list does not show that the other names stay."""
    case = ROOT / "conformance/cases/composed-preload-in-part"
    for target in (name for name, slot in SLOTS.items() if slot is Slot.FRONTMATTER):
        projection = HOSTS[target].project(market(case), case / "input")
        kept = agents(HOSTS[target].ingest(Memory(projection.files)))
        assert kept == {("review-kit", "agents/critic.md"): ("plan",)}


class Forgetful(Claude):
    """A host whose projection loses a preloaded skill."""

    @override
    def project(self, market: Marketplace, root: Path) -> Projection:
        plugins = tuple(
            replace(p, components=tuple(_emptied(c) for c in p.components)) for p in market.plugins
        )
        return super().project(replace(market, plugins=plugins), root)


def _emptied(component: ir.Component) -> ir.Component:
    return replace(component, skills=()) if isinstance(component, Agent) else component


def test_check_rejects_a_projection_that_loses_a_preload() -> None:
    with pytest.raises(Rejected) as outcome:
        _ = check(Forgetful(), ROOT / "conformance/cases/claude-preload/input")
    assert outcome.value.code == "NOT_NORMAL"
    assert ".skills" in outcome.value.message


def kit(root: Path, stored: str, *, skills: str = "skills") -> Marketplace:
    """A plugin that registers one skill and stores an agent file, which no component names."""
    for name, text in (("review.md", "---\nname: review\n---\n"), ("critic.md", stored)):
        _ = (root / name).write_text(text)
    plugin = Plugin(
        "kit",
        ComposedSource(),
        components=(
            ir.Skill(
                "review",
                f"{skills}/review",
                "skill",
                invocation=Invocation.IMPLICIT,
                governs=(),
            ),
        ),
        files=(FileRef("agents/critic.md", "critic.md"),),
        extensions={"copilot": {"manifest": {"agents": "./agents"}}},
    )
    (root / "skill").mkdir()
    _ = (root / "review.md").rename(root / "skill/SKILL.md")
    return Marketplace("claude", "tools", (plugin,))


@pytest.mark.parametrize("target", ["claude", "copilot"])
def test_a_finding_names_what_a_stored_agent_preloads(target: str, tmp_path: Path) -> None:
    """Only the target registers the agent, so its list starts to work there."""
    source = kit(tmp_path, "---\nname: critic\nskills: [review]\n---\n")
    projection = HOSTS[target].project(source, tmp_path)
    after = agents(HOSTS[target].ingest(Memory(projection.files)))
    assert after == {("kit", "agents/critic.md"): ("review",)}
    (detail,) = [f.detail for f in projection.findings if f.subject == "AGENT agents/critic.md"]
    assert detail.endswith("; it preloads review")


@pytest.mark.parametrize("target", ["claude", "copilot"])
@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("[plan]", "UNKNOWN_PRELOAD"),
        ("[review, review]", "DUPLICATE_PRELOAD"),
        ("review", "UNDECIDABLE_PRELOAD"),
    ],
)
def test_a_stored_agent_rejects_with_the_code_of_an_ingest(
    value: str, code: str, target: str, tmp_path: Path
) -> None:
    source = kit(tmp_path, f"---\nname: critic\nskills: {value}\n---\n")
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(source, tmp_path)
    assert outcome.value.code == code


def test_a_finding_about_a_location_names_only_a_file_that_the_output_holds() -> None:
    """Claude keeps no hook of this file, so it finds no agent where the source has the file."""
    case = ROOT / "conformance/cases/copilot-hooks-in-agents"
    projection = HOSTS["claude"].project(market(case), case / "input")
    assert not any(path.endswith("/agents/h.md") for path in projection.files)
    findings = [(f.code, f.subject) for f in projection.findings if f.plugin]
    assert findings == [(Code.DROPPED, "agents/h.md:noSuchEvent[0]")]


@pytest.mark.parametrize("target", HOSTS)
def test_an_agent_directory_cannot_state_a_list(target: str, tmp_path: Path) -> None:
    for path in ("kit/skills/review/SKILL.md", "kit/agents/team/a.md"):
        (tmp_path / path).parent.mkdir(parents=True)
        _ = (tmp_path / path).write_text("---\nname: a\n---\n")
    review = ir.Skill("review", "skills/review", invocation=Invocation.IMPLICIT, governs=())
    team = Agent(
        "team",
        "agents/team",
        description="Works.",
        tools=EveryTool(),
        model=InheritedModel(),
        skills=("review",),
    )
    source = Marketplace(
        "claude", "tools", (Plugin("kit", LocalSource("kit"), components=(review, team)),)
    )
    if target in ("codex", "amp"):
        findings = HOSTS[target].project(source, tmp_path).findings
        assert ("DROPPED", "agents/team") in [(f.code.value, f.subject) for f in findings]
        return
    with pytest.raises(Rejected) as outcome:
        _ = HOSTS[target].project(source, tmp_path)
    assert outcome.value.code == "INVALID_SHAPE"
