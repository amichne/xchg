"""`bin/drift`: the commands of the job that keeps the record of validated host versions.

`choose` prints the versions that the job is to try. It starts no host.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from xchg.hostrecord import Instant, LiveHost, Version
from xchg.hostrecordjson import decode_record
from xchg.jsonvalue import Rejected, dumps, load
from xchglive import registry
from xchglive.directory import Directory
from xchglive.install import read_versions
from xchglive.livecase import load_cases
from xchglive.recording import read_sides
from xchglive.releases import Selection, candidates, named, read_listing

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from xchg.hostrecord import Record, Subject
    from xchg.jsonvalue import Json, JsonObject
    from xchglive.install import Pin
    from xchglive.recording import Side
    from xchglive.releases import Excluded, Listing, Published

    type Fetch = Callable[[str], registry.Fetched | registry.Failure]
    type Clock = Callable[[], Instant]

LIVE = Path(__file__).resolve().parents[2] / "conformance/live"
SCHEMA_VERSION = 1
LONGEST_NAME = 64
"""The most characters of an excluded name in the output. Every exact version fits."""


@dataclass(frozen=True, slots=True)
class Scheduled:
    """Every live host, and the versions that the rules of `candidates` give."""


@dataclass(frozen=True, slots=True)
class Requested:
    """What a person asks for, and no other host."""

    versions: Mapping[LiveHost, tuple[Version, ...]]


type Request = Scheduled | Requested


@dataclass(frozen=True, slots=True)
class Picked:
    """The versions that a person named. The rules did not apply, so no version has a reason."""

    chosen: tuple[Published, ...]
    contradicted: tuple[Subject, ...]


@dataclass(frozen=True, slots=True)
class HostChoice:
    host: LiveHost
    pin: Pin
    choice: Selection | Picked


@dataclass(frozen=True, slots=True)
class Choice:
    """What the next job needs to run the versions, without another look at the registry."""

    now: Instant
    sequence: int
    """Of the record that the choice stands on."""
    hosts: tuple[HostChoice, ...]


class _Mode(StrEnum):
    SCHEDULED = "SCHEDULED"
    NAMED = "NAMED"


def encode(choice: Choice) -> JsonObject:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "now": choice.now.text,
        "sequence": choice.sequence,
        "hosts": [
            {
                "host": each.host.value,
                "pin": {"package": each.pin.package, "version": each.pin.version.text},
                **_choice_json(each.choice),
            }
            for each in choice.hosts
        ],
    }


def _choice_json(choice: Selection | Picked) -> JsonObject:
    match choice:
        case Selection(chosen, excluded, contradicted):
            return {
                "mode": _Mode.SCHEDULED.value,
                "chosen": _chosen_json(chosen),
                "excluded": [_excluded_json(each) for each in excluded],
                "contradicted": _contradicted_json(contradicted),
            }
        case Picked(chosen, contradicted):
            return {
                "mode": _Mode.NAMED.value,
                "chosen": _chosen_json(chosen),
                "contradicted": _contradicted_json(contradicted),
            }


def _chosen_json(chosen: Iterable[Published]) -> list[Json]:
    return [
        {
            "version": each.version.text,
            "publishedAt": each.at.isoformat().replace("+00:00", "Z"),
        }
        for each in chosen
    ]


def _excluded_json(excluded: Excluded) -> JsonObject:
    """A name that is no version is foreign text, for a person to read. No job may use it."""
    name = str(excluded.name)
    over = len(name) - LONGEST_NAME
    return {
        "name": f"{name[:LONGEST_NAME]}... ({over} more characters)" if over > 0 else name,
        "reason": excluded.reason.value,
    }


def _contradicted_json(contradicted: Iterable[Subject]) -> list[Json]:
    """The host is the one of the entry."""
    return [
        {"version": each.version.text, "case": each.case, "basis": each.basis.text}
        for each in contradicted
    ]


def read_clock() -> Instant:
    """The one place that reads the time."""
    return Instant(datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="drift", description="Keep the record of validated host versions."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    choose = commands.add_parser("choose", help="Print the host versions to try as JSON")
    _ = choose.add_argument(
        "--record", required=True, metavar="FILE", help="The host record that says what ran"
    )
    _ = choose.add_argument(
        "--now",
        metavar="INSTANT",
        help="Replay a choice as of this second in UTC, as 2027-01-31T04:05:06Z (default: the "
        "clock). A later time than the real one lets a release in that is under 24 hours old",
    )
    _ = choose.add_argument(
        "--version",
        action="append",
        default=[],
        metavar="HOST=X.Y.Z",
        help="Choose this exact version whatever its age and its tries, and only for the named "
        "hosts. Repeat it for another version (default: what the schedule tries of each host)",
    )
    _ = choose.add_argument(
        "--listing",
        action="append",
        default=[],
        metavar="HOST=FILE",
        help="Read the registry document of a host from a file, and ask the registry nothing about "
        "it. Repeat it for another host",
    )
    return parser


def _host(name: str) -> LiveHost:
    if name not in set(LiveHost):
        raise Rejected("HOST_UNKNOWN", f"{name!r} is not one of {', '.join(LiveHost)}")
    return LiveHost(name)


def _request(arguments: Iterable[str]) -> Request:
    found: dict[LiveHost, tuple[Version, ...]] = {}
    for argument in arguments:
        name, _, version = argument.partition("=")
        host = _host(name)
        found[host] = (*found.get(host, ()), Version(version))
    return Requested(found) if found else Scheduled()


def _listings(arguments: Iterable[str]) -> dict[LiveHost, Path]:
    found: dict[LiveHost, Path] = {}
    for argument in arguments:
        name, _, path = argument.partition("=")
        host = _host(name)
        if not path:
            raise Rejected("LISTING_NOT_NAMED", f"{host} needs a file, as {host}=FILE")
        if host in found:
            raise Rejected("LISTING_REPEATED", f"{host} can have one listing")
        found[host] = Path(path)
    return found


def _wanted(request: Request) -> tuple[LiveHost, ...]:
    match request:
        case Scheduled():
            return tuple(LiveHost)
        case Requested(versions):
            return tuple(host for host in LiveHost if host in versions)


def _read(path: Path, what: str) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError as error:
        raise Rejected(f"{what}_MISSING", f"{path} is not there") from error
    except OSError as error:
        raise Rejected(f"{what}_UNREADABLE", f"{path}: {error.strerror}") from error


def _document(host: LiveHost, pin: Pin, files: Mapping[LiveHost, Path], fetch: Fetch) -> bytes:
    if host in files:
        return _read(files[host], "LISTING")
    match fetch(pin.package):
        case registry.Fetched(data):
            return data
        case (
            (
                registry.Unreachable()
                | registry.Insecure()
                | registry.HttpStatus()
                | registry.TooLarge()
                | registry.TimedOut()
                | registry.BrokenOff()
            ) as failure
        ):
            raise Rejected("REGISTRY_UNAVAILABLE", str(failure))


def _choose(
    request: Request, record: Record, listing: Listing, sides: tuple[Side, ...], now: Instant
) -> Selection | Picked:
    """A contradiction in the record makes the job fail, whoever starts it."""
    selection = candidates(record, listing, sides, now)
    match request:
        case Scheduled():
            return selection
        case Requested(versions):
            return Picked(named(listing, versions[listing.host]), selection.contradicted)


def run(argv: Sequence[str], fetch: Fetch, clock: Clock) -> Choice:
    args = _parser().parse_args(argv)
    request = _request(args.version)
    files = _listings(args.listing)
    wanted = _wanted(request)
    for host in files:
        if host not in wanted:
            raise Rejected("LISTING_UNUSED", f"{host} has a listing and no --version")
    now = clock() if args.now is None else Instant(args.now)
    record = decode_record(load(_read(Path(args.record), "RECORD"), "record"))
    pins = read_versions(LIVE / "versions.json")
    sides = tuple(side for case in load_cases(Directory(LIVE)) for side in read_sides(case))

    def choice(host: LiveHost) -> HostChoice:
        pin = pins[host]
        try:
            listing = read_listing(host, pin, _document(host, pin, files, fetch))
            return HostChoice(host, pin, _choose(request, record, listing, sides, now))
        except Rejected as error:
            raise Rejected(error.code, f"{host}: {error.message}") from error

    return Choice(now, record.sequence, tuple(choice(host) for host in wanted))


def main(
    argv: Sequence[str] | None = None, fetch: Fetch = registry.fetch, clock: Clock = read_clock
) -> int:
    try:
        choice = run(sys.argv[1:] if argv is None else argv, fetch, clock)
    except Rejected as rejection:
        print(f"drift: outcome={rejection.code} {rejection.message}", file=sys.stderr)
        return 2
    _ = sys.stdout.write(dumps(encode(choice)).decode())
    return 0
