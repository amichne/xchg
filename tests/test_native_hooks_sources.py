"""A matcher can list session sources, and each host has its own way to state the list."""

from __future__ import annotations

from itertools import combinations
from typing import TYPE_CHECKING

import pytest

from xchg.hookbinding import (
    Command,
    EverySource,
    OnlySources,
    Payload,
    SessionSource,
    SessionStart,
)
from xchg.hooktranslate import Changed, Same, SourcesWidened, Translated, translate
from xchg.jsonvalue import dumps
from xchg.nativehooks import (
    Exact,
    Feature,
    HookHost,
    NoTool,
    Rendered,
    SpellingOnly,
    Unmodeled,
    parse,
    render,
)

if TYPE_CHECKING:
    from xchg.hookbinding import SessionSources
    from xchg.jsonvalue import JsonObject
    from xchg.nativehooks import Entry

CLAUDE, CODEX, COPILOT = HookHost
STARTUP, RESUME, CLEAR, COMPACT, FORK = SessionSource
ANCHORED = "^(startup|resume|clear|compact)$"
FOUR = "startup|resume|clear|compact"


def only(*sources: SessionSource) -> OnlySources:
    return OnlySources(frozenset(sources), "test")


def start(sources: SessionSources) -> SessionStart:
    return SessionStart(
        sources=sources,
        payload=Payload.SNAKE_CASE,
        command=Command("true", "test"),
        timeout=None,
        status=None,
    )


def file_with(matcher: str) -> bytes:
    """A Claude or Codex file with one session start, in the layout that `render` writes."""
    entry: JsonObject = {"matcher": matcher, "hooks": [{"type": "command", "command": "true"}]}
    return dumps({"hooks": {"SessionStart": [entry]}})


def read(host: HookHost, matcher: str) -> Entry:
    (entry,) = parse(host, file_with(matcher))
    return entry


def test_a_claude_list_reads_as_its_sources() -> None:
    assert read(CLAUDE, "startup|resume") == Exact(start(only(STARTUP, RESUME)), NoTool.NO_TOOL)


def test_a_codex_list_that_no_page_spells_out_reads_as_its_sources() -> None:
    assert read(CODEX, "startup|clear") == Exact(start(only(STARTUP, CLEAR)), NoTool.NO_TOOL)


def test_the_four_sources_of_a_codex_pattern_are_a_list_on_claude() -> None:
    translation = translate(CODEX, CLAUDE, file_with(ANCHORED))
    assert isinstance(translation, Translated)
    assert translation.data == file_with(FOUR)
    assert [type(found) for found in translation.outcomes] == [Same]


SETS = tuple(
    chosen
    for size in range(1, len(SessionSource) + 1)
    for chosen in combinations(SessionSource, size)
)
SEPARATORS = {CLAUDE: ("|", ",", ", ", " | ", " ,  "), CODEX: ("|",)}
"""How the items of a list can stand apart on each host. The first one is written."""
LISTING = tuple(SEPARATORS)


def written_as(host: HookHost, sources: tuple[SessionSource, ...]) -> str:
    """The one spelling of a set. A file for Codex shows the pattern of the four sources."""
    if (host, sources) == (CODEX, (STARTUP, RESUME, CLEAR, COMPACT)):
        return ANCHORED
    return "|".join(source.value.lower() for source in sources)


def test_there_are_31_sets_of_sources() -> None:
    assert len(set(SETS)) == 31


@pytest.mark.parametrize("sources", SETS, ids="-".join)
@pytest.mark.parametrize("host", LISTING)
def test_every_set_of_sources_has_one_written_matcher_that_reads_as_exact(
    host: HookHost, sources: tuple[SessionSource, ...]
) -> None:
    binding = start(only(*sources))
    matcher = written_as(host, sources)
    assert render(host, [binding]) == Rendered(file_with(matcher), ())
    assert read(host, matcher) == Exact(binding, NoTool.NO_TOOL)


@pytest.mark.parametrize("sources", SETS, ids="-".join)
@pytest.mark.parametrize("host", LISTING)
def test_every_other_spelling_of_a_list_reads_as_the_same_set(
    host: HookHost, sources: tuple[SessionSource, ...]
) -> None:
    binding, canonical = start(only(*sources)), written_as(host, sources)
    for separator in SEPARATORS[host]:
        for ordered in (sources, sources[::-1], (*sources, sources[0])):
            matcher = separator.join(source.value.lower() for source in ordered)
            kind = Exact if matcher == canonical else SpellingOnly
            assert read(host, matcher) == kind(binding, NoTool.NO_TOOL), matcher


@pytest.mark.parametrize(
    ("host", "matcher"),
    [
        *(
            (host, matcher)
            for host in LISTING
            for matcher in (
                "startup|foo",
                "foo|startup",
                "startup|",
                "|startup",
                "startup||resume",
                "startup|Resume",
                "startup|*",
                "startup;resume",
                "startup resume",
                "startup|^compact$",
                "startup\t|resume",
                " startup|resume",
                "startup|resume ",
                " startup",
                "|",
            )
        ),
        (CLAUDE, "startup,foo"),
        (CLAUDE, "startup, ,resume"),
        (CLAUDE, ANCHORED),
        (CODEX, "startup,resume"),
        (CODEX, "startup, resume"),
        (CODEX, "startup | resume"),
        (CODEX, "^(startup|resume)$"),
    ],
)
def test_a_list_with_another_item_or_separator_is_unmodeled_as_a_whole(
    host: HookHost, matcher: str
) -> None:
    assert read(host, matcher) == Unmodeled(Feature.MATCHER, "SessionStart[0].matcher")


def test_a_list_of_all_five_sources_is_no_missing_filter() -> None:
    five = "startup|resume|clear|compact|fork"
    for host in LISTING:
        assert read(host, five) == Exact(start(only(*SessionSource)), NoTool.NO_TOOL)
        assert render(host, [start(EverySource())]) != render(host, [start(only(*SessionSource))])


@pytest.mark.parametrize(
    ("source", "matcher", "target", "written"),
    [
        (CLAUDE, "startup|resume", CLAUDE, "startup|resume"),
        (CLAUDE, "startup|resume", CODEX, "startup|resume"),
        (CLAUDE, "startup, resume", CLAUDE, "startup|resume"),
        (CLAUDE, "resume,startup", CODEX, "startup|resume"),
        (CLAUDE, FOUR, CODEX, ANCHORED),
        (CODEX, "startup|resume", CLAUDE, "startup|resume"),
        (CODEX, ANCHORED, CODEX, ANCHORED),
        (CODEX, FOUR, CODEX, ANCHORED),
    ],
)
def test_a_translated_list_keeps_its_sources(
    source: HookHost, matcher: str, target: HookHost, written: str
) -> None:
    translation = translate(source, target, file_with(matcher))
    assert isinstance(translation, Translated)
    assert translation.data == file_with(written)
    assert [type(found) for found in translation.outcomes] == [Same]


@pytest.mark.parametrize("sources", SETS, ids="-".join)
@pytest.mark.parametrize("host", LISTING)
def test_copilot_still_runs_the_hook_of_a_list_on_every_source(
    host: HookHost, sources: tuple[SessionSource, ...]
) -> None:
    translation = translate(host, COPILOT, file_with(written_as(host, sources)))
    assert isinstance(translation, Translated)
    (found,) = translation.outcomes
    assert isinstance(found, Changed)
    assert found.differences == (SourcesWidened(only(*sources)),)
