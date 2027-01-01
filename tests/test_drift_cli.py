"""`bin/drift choose`: which host versions the scheduled job tries. No test here opens a socket."""

from __future__ import annotations

import socket
import subprocess
import sys
from dataclasses import replace
from typing import TYPE_CHECKING, Never

import pytest
from support import ROOT
from test_host_record import EMPTY, ONE, REGRESSED, TIMED_OUT, TWO, files, row
from test_live_releases import document

from xchg.hostrecord import (
    CONTRADICTION,
    Instant,
    LiveHost,
    Record,
    Result,
    Subject,
    Version,
)
from xchg.hostrecordjson import encode_record
from xchg.jsonvalue import Json, JsonObject, array, dumps, load, obj
from xchglive.directory import Directory
from xchglive.driftcli import main
from xchglive.install import read_versions
from xchglive.livecase import load_cases
from xchglive.recording import read_sides
from xchglive.registry import Fetched, HttpStatus, Unreachable
from xchglive.releases import Exclusion

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from xchg.hostrecord import Row

LIVE = ROOT / "conformance/live"
PINS = read_versions(LIVE / "versions.json")
PINNED = PINS[LiveHost.CODEX].version.text
SIDES = [
    side
    for case in load_cases(Directory(LIVE))
    for side in read_sides(case)
    if side.proof.host is LiveHost.CODEX
]
NOW = "2027-01-01T00:00:00Z"
AT_PIN = "2026-12-01T00:00:00.000Z"
BACKPORT = {"0.177.0": "2026-12-02T00:00:00.000Z", "0.176.1": "2026-12-03T00:00:00.120Z"}


@pytest.fixture(autouse=True)
def _no_socket(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    def refuse(*arguments: object, **options: object) -> Never:
        raise AssertionError(f"a test opened a socket: {arguments} {options}")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


def no_fetch(package: str) -> Never:
    raise AssertionError(f"a test asked the registry for {package}")


def no_clock() -> Never:
    raise AssertionError("the caller stated the time")


def registry(host: LiveHost, times: dict[str, str]) -> bytes:
    """What the registry has of a host: the pinned version, then `times`."""
    pin = PINS[host]
    return document({pin.version.text: AT_PIN, **times}, name=pin.package)


class Job:
    """The files that a job gives to the command."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.record(EMPTY)

    def record(self, record: Record) -> None:
        _ = (self.folder / "record.json").write_bytes(dumps(encode_record(record)))

    def listing(self, host: LiveHost, times: dict[str, str]) -> str:
        path = self.folder / f"{host}.json"
        _ = path.write_bytes(registry(host, times))
        return f"{host}={path}"

    def listings(self, codex: dict[str, str]) -> list[str]:
        """The options for every host. Only Codex has more than its pin."""
        return [
            word
            for host in LiveHost
            for word in ("--listing", self.listing(host, codex if host is LiveHost.CODEX else {}))
        ]

    def choose(self, *options: str) -> int:
        record = str(self.folder / "record.json")
        return main(
            ["choose", "--record", record, "--now", NOW, *options], fetch=no_fetch, clock=no_clock
        )


@pytest.fixture
def job(tmp_path: Path) -> Job:
    return Job(tmp_path)


type Read = Callable[[], JsonObject]


@pytest.fixture
def printed(capsys: pytest.CaptureFixture[str]) -> Read:
    """The one document on standard output."""

    def read() -> JsonObject:
        output = capsys.readouterr()
        assert output.err == ""
        return obj(load(output.out.encode(), "output"), "output")

    return read


def hosts(output: JsonObject) -> dict[str, JsonObject]:
    entries = [obj(entry, "host") for entry in array(output["hosts"], "hosts")]
    return {str(entry["host"]): entry for entry in entries}


def versions(entry: JsonObject) -> list[Json]:
    return [obj(each, "chosen")["version"] for each in array(entry["chosen"], "chosen")]


def reasons(entry: JsonObject) -> dict[Json, Json]:
    found = [obj(each, "excluded") for each in array(entry["excluded"], "excluded")]
    return {str(each["name"]): each["reason"] for each in found}


def rows(version: str, *results: Result, digest: int = 0) -> list[Row]:
    """One row for each case of Codex and each result. `digest` tells one binary from another."""
    base = row(version)
    return [
        replace(
            base,
            subject=Subject(LiveHost.CODEX, Version(version), side.case, side.basis),
            artifact=files((ONE, TWO)[digest]),
            ran_at=Instant(f"2026-12-20T00:00:{at:02}Z"),
            result=result,
        )
        for side in SIDES
        for at, result in enumerate(results)
    ]


def test_the_command_starts_and_links_to_its_script(tmp_path: Path) -> None:
    for link, target in (("drift", "../drift.py"), ("drift.lock", "../drift.py.lock")):
        assert str((ROOT / "bin" / link).readlink()) == target
    missing = tmp_path / "record.json"
    ended = subprocess.run(
        [sys.executable, str(ROOT / "drift.py"), "choose", "--record", str(missing)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (ended.returncode, ended.stdout) == (2, "")
    assert ended.stderr.startswith("drift: outcome=RECORD_MISSING ")


def test_the_date_of_publication_selects_a_backport(job: Job, printed: Read) -> None:
    """`0.176.1` is lower than the pin and than `0.177.0`, and it appeared after both."""
    job.record(Record(7, tuple(rows("0.170.0", row("0.170.0").result))))
    assert job.choose(*job.listings(BACKPORT)) == 0
    output = printed()
    assert output["now"] == NOW
    assert output["sequence"] == 7
    assert list(hosts(output)) == [host.value for host in LiveHost]
    assert hosts(output)["codex"] == {
        "host": "codex",
        "pin": {"package": "@openai/codex", "version": PINNED},
        "mode": "SCHEDULED",
        "chosen": [
            {"version": "0.177.0", "publishedAt": "2026-12-02T00:00:00Z"},
            {"version": "0.176.1", "publishedAt": "2026-12-03T00:00:00.120000Z"},
        ],
        "excluded": [{"name": PINNED, "reason": "NOT_AFTER_BASELINE"}],
        "contradicted": [],
    }


def test_every_reason_is_in_the_output(job: Job, printed: Read) -> None:
    """One document has each reason, so a new one without a way into the output fails here."""
    day = "2026-12-05T00:00:00.000Z"
    fresh = {f"0.19{at}.0": f"2026-12-1{at}T00:00:00.000Z" for at in range(6)}
    wanted = {
        "0.181.0-linux-x64": Exclusion.PLATFORM_BUILD,
        "1.0.0+build": Exclusion.UNREADABLE_VERSION,
        "0.181.0-alpha.1": Exclusion.PRE_RELEASE,
        PINNED: Exclusion.NOT_AFTER_BASELINE,
        "0.199.0": Exclusion.UNDER_24_HOURS,
        "0.171.0": Exclusion.COVERED,
        "0.172.0": Exclusion.TRIED_THREE_TIMES,
        "0.173.0": Exclusion.CONTRADICTED,
        "0.195.0": Exclusion.OVER_THE_LIMIT,
    }
    assert set(wanted.values()) == set(Exclusion)
    others = dict.fromkeys(wanted, day) | {"0.199.0": "2026-12-31T00:00:00.001Z", PINNED: AT_PIN}
    confirmed = row("0.171.0").result
    job.record(
        Record(
            3,
            (
                *rows("0.171.0", confirmed),
                *rows("0.172.0", TIMED_OUT, TIMED_OUT, TIMED_OUT),
                *rows("0.173.0", confirmed, CONTRADICTION, digest=1),
            ),
        )
    )
    assert job.choose(*job.listings({**others, **fresh})) == 0
    codex = hosts(printed())["codex"]
    assert versions(codex) == list(fresh)[:5]
    assert reasons(codex) == {name: reason.value for name, reason in wanted.items()}
    assert codex["contradicted"] == [
        {"version": "0.173.0", "case": side.case, "basis": side.basis.text} for side in SIDES
    ]


def test_a_foreign_name_cannot_start_a_line(job: Job, capsys: pytest.CaptureFixture[str]) -> None:
    name = "latest\n::error::\u2028"
    assert job.choose(*job.listings({name: AT_PIN})) == 0
    output = capsys.readouterr().out
    assert output.isascii()
    assert not any(line.lstrip().startswith("::") for line in output.splitlines())


def test_a_name_that_a_shell_or_npm_could_obey_is_never_chosen(job: Job, printed: Read) -> None:
    names = ["1.0.0;id", "file:../x", "^1.0.0", "latest"]
    assert job.choose(*job.listings(dict.fromkeys(names, BACKPORT["0.177.0"]) | BACKPORT)) == 0
    codex = hosts(printed())["codex"]
    assert versions(codex) == ["0.177.0", "0.176.1"]
    assert reasons(codex) == {
        **dict.fromkeys(names, "UNREADABLE_VERSION"),
        PINNED: "NOT_AFTER_BASELINE",
    }


def test_a_long_foreign_name_is_cut(job: Job, printed: Read) -> None:
    names = {"x" * 64: "x" * 64, "y" * 5000: "y" * 64 + "... (4936 more characters)"}
    assert job.choose(*job.listings(dict.fromkeys(names, AT_PIN))) == 0
    assert set(reasons(hosts(printed())["codex"])) == {*names.values(), PINNED}


def test_a_person_gets_a_version_that_the_schedule_leaves_out(job: Job, printed: Read) -> None:
    """The pin, a pre-release, a release of this hour, and one with three tries."""
    alpha, young, tried = "0.181.0-alpha.1", "0.199.0", "0.172.0"
    times = {
        alpha: "2026-12-05T00:00:00.000Z",
        young: "2026-12-31T23:30:00.000Z",
        tried: "2026-12-05T00:00:00.000Z",
    }
    contradicted = rows("0.173.0", row("0.173.0").result, CONTRADICTION, digest=1)
    job.record(Record(3, (*rows(tried, TIMED_OUT, TIMED_OUT, TIMED_OUT), *contradicted)))
    wanted = [young, PINNED, alpha, tried]
    asked = [word for name in (*wanted, young) for word in ("--version", f"codex={name}")]
    assert job.choose(*asked, "--listing", job.listing(LiveHost.CODEX, times)) == 0
    found = hosts(printed())
    assert list(found) == ["codex"]
    assert versions(found["codex"]) == wanted
    assert found["codex"]["mode"] == "NAMED"
    assert "excluded" not in found["codex"]
    assert len(array(found["codex"]["contradicted"], "contradicted")) == len(SIDES)


def test_two_named_hosts_have_the_order_of_the_hosts(job: Job, printed: Read) -> None:
    asked = [f"{host}={PINS[host].version}" for host in (LiveHost.COPILOT, LiveHost.CLAUDE)]
    options = [word for each in asked for word in ("--version", each)]
    for host in (LiveHost.CLAUDE, LiveHost.COPILOT):
        options += ["--listing", job.listing(host, {})]
    assert job.choose(*options) == 0
    assert list(hosts(printed())) == ["claude", "copilot"]


def test_a_regressed_version_is_covered(job: Job, printed: Read) -> None:
    job.record(Record(1, tuple(rows("0.177.0", row("0.177.0", REGRESSED).result))))
    assert job.choose(*job.listings(BACKPORT)) == 0
    assert reasons(hosts(printed())["codex"])["0.177.0"] == "COVERED"


def test_only_a_host_without_a_listing_is_fetched(job: Job, printed: Read) -> None:
    """The time comes from the clock here, because the caller states none."""
    asked: list[str] = []

    def fetch(package: str) -> Fetched:
        asked.append(package)
        host = next(host for host, pin in PINS.items() if pin.package == package)
        return Fetched(registry(host, BACKPORT))

    arguments = ["choose", "--record", str(job.folder / "record.json")]
    listing = ["--listing", job.listing(LiveHost.CODEX, {})]
    later = Instant("2026-12-03T12:00:00Z")
    assert main([*arguments, *listing], fetch=fetch, clock=lambda: later) == 0
    assert asked == [PINS[LiveHost.CLAUDE].package, PINS[LiveHost.COPILOT].package]
    output = printed()
    assert output["now"] == later.text
    assert versions(hosts(output)["codex"]) == []
    assert versions(hosts(output)["claude"]) == ["0.177.0"]
    assert reasons(hosts(output)["claude"])["0.176.1"] == "UNDER_24_HOURS"


def test_a_host_without_a_listing_reaches_the_fetch(job: Job) -> None:
    """The guard of the tests above: it fails a test that would use the network."""
    with pytest.raises(AssertionError, match="asked the registry for @anthropic-ai"):
        _ = job.choose("--listing", job.listing(LiveHost.CODEX, {}))


@pytest.mark.parametrize(
    ("failure", "said"),
    [(HttpStatus(503), "HTTP status 503"), (Unreachable("no name"), "no connection: no name")],
)
def test_a_registry_that_does_not_answer_rejects(
    failure: HttpStatus | Unreachable, said: str, job: Job, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ["choose", "--record", str(job.folder / "record.json"), "--now", NOW]
    assert main(arguments, fetch=lambda _: failure, clock=no_clock) == 2
    printed = capsys.readouterr()
    assert printed.out == ""
    assert printed.err == f"drift: outcome=REGISTRY_UNAVAILABLE claude: {said}\n"


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (["--version", "amp=1.0.0"], "HOST_UNKNOWN 'amp'"),
        (["--version", "codex"], "VERSION_NOT_EXACT"),
        (["--version", "codex=latest"], "VERSION_NOT_EXACT 'latest'"),
        (
            ["--version", "codex=9.9.9"],
            "VERSION_NOT_LISTED codex: The registry does not list 9.9.9",
        ),
        (["--now", "2027-01-01"], "INVALID_TIME '2027-01-01'"),
        (["--listing", "amp=x.json"], "HOST_UNKNOWN 'amp'"),
        (["--listing", "codex"], "LISTING_NOT_NAMED codex"),
        (["--listing", "codex=a.json"], "LISTING_REPEATED codex"),
        (["--version", "claude=1.0.0"], "LISTING_UNUSED codex"),
    ],
)
def test_a_wrong_option_rejects(
    options: list[str], expected: str, job: Job, capsys: pytest.CaptureFixture[str]
) -> None:
    listing = ["--listing", job.listing(LiveHost.CODEX, {})]
    assert job.choose(*listing, *options) == 2
    printed = capsys.readouterr()
    assert printed.out == ""
    assert printed.err.startswith(f"drift: outcome={expected}")


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"", "INVALID_JSON"),
        (b'{"schemaVersion": 2, "sequence": 0, "rows": []}', "SCHEMA_VERSION"),
        (b'{"schemaVersion": 1, "sequence": -1, "rows": []}', "INVALID_SEQUENCE"),
    ],
)
def test_an_invalid_record_rejects_with_the_code_of_its_codec(
    data: bytes, expected: str, job: Job, capsys: pytest.CaptureFixture[str]
) -> None:
    _ = (job.folder / "record.json").write_bytes(data)
    assert job.choose(*job.listings({})) == 2
    assert capsys.readouterr().err.startswith(f"drift: outcome={expected} ")


def test_no_record_is_taken_in_place_of_the_one_that_is_named(
    job: Job, capsys: pytest.CaptureFixture[str]
) -> None:
    path = job.folder / "record.json"
    path.unlink()
    assert job.choose(*job.listings({})) == 2
    assert capsys.readouterr() == ("", f"drift: outcome=RECORD_MISSING {path} is not there\n")
    path.mkdir()
    assert job.choose(*job.listings({})) == 2
    assert "outcome=RECORD_UNREADABLE" in capsys.readouterr().err


def test_a_listing_file_rejects_by_name(job: Job, capsys: pytest.CaptureFixture[str]) -> None:
    asked = ["--version", f"codex={PINNED}", "--listing"]
    assert job.choose(*asked, f"codex={job.folder}/none") == 2
    assert "outcome=LISTING_MISSING" in capsys.readouterr().err
    assert job.choose(*asked, f"codex={job.folder}") == 2
    assert "outcome=LISTING_UNREADABLE" in capsys.readouterr().err
    _ = job.listing(LiveHost.CLAUDE, {})
    assert job.choose(*asked, f"codex={job.folder}/claude.json") == 2
    assert "outcome=WRONG_PACKAGE codex: " in capsys.readouterr().err
