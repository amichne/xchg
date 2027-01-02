"""`bin/drift`: the commands of the job that keeps the record of validated host versions.

`choose` prints the versions that the job is to try. `run` judges them on real hosts, in sandboxes, and
writes down in a transcript what the hosts did. `publish` judges that again and writes the files of the
record. `notice` prints the issues that a person must see. Only `run` starts a host.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from xchg.hostrecord import ActionsRun, Commit, Instant, LiveHost, Version, advance, output_path
from xchg.hostrecordjson import decode_record, encode_output, encode_record
from xchg.jsonvalue import Rejected, array, dumps, load, member, obj, text
from xchglive import notice, registry, transcript
from xchglive.bench import HostBench, Places
from xchglive.continuity import Job, judge_all
from xchglive.directory import Directory
from xchglive.install import read_versions
from xchglive.livecase import load_cases
from xchglive.recording import read_sides
from xchglive.releases import Published, Selection, candidates, named, read_listing

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence

    from xchg.hostrecord import Record, Row, Subject
    from xchg.jsonvalue import Json, JsonObject
    from xchglive.bench import Lost
    from xchglive.continuity import Judged
    from xchglive.install import Pin
    from xchglive.recording import Side
    from xchglive.releases import Excluded, Listing
    from xchglive.transcript import Transcript

    type Fetch = Callable[[str], registry.Fetched | registry.Failure]
    type Clock = Callable[[], Instant]

LIVE = Path(__file__).resolve().parents[2] / "conformance/live"
SCHEMA_VERSION = 1
LONGEST_NAME = 64
"""The most characters of an excluded name in the output. Every exact version fits."""
RECORD = PurePosixPath("v1/record.json")


class _Command(StrEnum):
    CHOOSE = "choose"
    RUN = "run"
    PUBLISH = "publish"
    NOTICE = "notice"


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


def read_seconds() -> float:
    """The clock for `--minutes`. It never goes back."""
    return time.monotonic()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="drift", description="Keep the record of validated host versions."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    choose = commands.add_parser(_Command.CHOOSE, help="Print the host versions to try as JSON")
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
    _run_options(
        commands.add_parser(_Command.RUN, help="Run the chosen versions of one host in sandboxes")
    )
    _publish_options(
        commands.add_parser(_Command.PUBLISH, help="Turn transcripts of runs into record files")
    )
    notice_ = commands.add_parser(_Command.NOTICE, help="Print the issues to open as JSON")
    _ = notice_.add_argument(
        "--record", required=True, metavar="FILE", help="The host record that is published"
    )
    _ = notice_.add_argument(
        "--issues",
        required=True,
        metavar="FILE",
        help="Every issue of the repository, open or closed, as `gh api --paginate --slurp` prints "
        "them. What has an issue of the workflow is left out",
    )
    return parser


def _run_options(run: argparse.ArgumentParser) -> None:
    for name, metavar, said in (
        ("--choice", "FILE", "What `choose` printed"),
        ("--host", "HOST", "Run the chosen versions of this host"),
        ("--record", "DIR", f"The checkout of the record branch, with {RECORD}"),
        ("--hosts", "DIR", "Install each version into a directory of its own below this one"),
        ("--python", "DIR", "The directory of the Pythons that uv installed, or an empty one"),
        ("--user", "USER", "The user that runs the hosts. It must not be root"),
        ("--transcript", "FILE", "Write what the hosts did here, again after each version"),
        ("--log", "FILE", "Write what each command says here, and nowhere else"),
        ("--commit", "SHA", "The commit of xchg that this command is"),
        ("--run", "URL", "The Actions run that this command is part of"),
    ):
        _ = run.add_argument(name, required=True, metavar=metavar, help=said)
    _ = run.add_argument(
        "--minutes",
        type=int,
        default=60,
        metavar="N",
        help="Start no other version after this time. One that started is finished (default: 60)",
    )


def _publish_options(publish: argparse.ArgumentParser) -> None:
    _ = publish.add_argument(
        "--record",
        required=True,
        metavar="DIR",
        help=f"The checkout of the record branch, with {RECORD}",
    )
    _ = publish.add_argument(
        "--transcript",
        required=True,
        action="append",
        metavar="FILE",
        help="What a job did with one host. Repeat it for another host",
    )
    _ = publish.add_argument(
        "--chosen",
        action="append",
        default=[],
        metavar="HOST=X.Y.Z",
        help="A version that `choose` printed. Repeat it for another one. A transcript with any "
        "other version is refused",
    )
    _ = publish.add_argument(
        "--out",
        required=True,
        metavar="DIR",
        help="Write the new files here: the directory of --record, or one that has no other file",
    )
    _ = publish.add_argument(
        "--commit", required=True, metavar="SHA", help="The commit of xchg that this command is"
    )
    _ = publish.add_argument(
        "--now", required=True, metavar="INSTANT", help="The time that `choose` printed"
    )
    _ = publish.add_argument(
        "--run", required=True, metavar="URL", help="The Actions run that started the hosts"
    )


def _host(name: str) -> LiveHost:
    if name not in set(LiveHost):
        raise Rejected("HOST_UNKNOWN", f"{name!r} is not one of {', '.join(LiveHost)}")
    return LiveHost(name)


def _versions(arguments: Iterable[str]) -> dict[LiveHost, tuple[Version, ...]]:
    found: dict[LiveHost, tuple[Version, ...]] = {}
    for argument in arguments:
        name, _, version = argument.partition("=")
        host = _host(name)
        found[host] = (*found.get(host, ()), Version(version))
    return found


def _request(arguments: Iterable[str]) -> Request:
    found = _versions(arguments)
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


def _sides() -> tuple[Side, ...]:
    return tuple(side for case in load_cases(Directory(LIVE)) for side in read_sides(case))


def _record(path: Path) -> Record:
    return decode_record(load(_read(path, "RECORD"), "record"))


def _chosen(args: argparse.Namespace, fetch: Fetch, clock: Clock) -> Choice:
    request = _request(args.version)
    files = _listings(args.listing)
    wanted = _wanted(request)
    for host in files:
        if host not in wanted:
            raise Rejected("LISTING_UNUSED", f"{host} has a listing and no --version")
    now = clock() if args.now is None else Instant(args.now)
    record = _record(Path(args.record))
    pins = read_versions(LIVE / "versions.json")
    sides = _sides()

    def choice(host: LiveHost) -> HostChoice:
        pin = pins[host]
        try:
            listing = read_listing(host, pin, _document(host, pin, files, fetch))
            return HostChoice(host, pin, _choose(request, record, listing, sides, now))
        except Rejected as error:
            raise Rejected(error.code, f"{host}: {error.message}") from error

    return Choice(now, record.sequence, tuple(choice(host) for host in wanted))


@dataclass(frozen=True, slots=True)
class Told:
    """What a transcript said, and the judgment of this command about it."""

    transcript: Transcript
    judged: Judged
    new: tuple[Row, ...]
    """What `judged` adds to the rows of the transcripts before this one."""


@dataclass(frozen=True, slots=True)
class Publication:
    record: Record
    files: Mapping[PurePosixPath, bytes]
    """What the checkout does not have yet, and the record last: then a write that stops in between
    leaves no row without its output. Empty if nothing is new."""
    told: tuple[Told, ...]


@dataclass(frozen=True, slots=True)
class Refused:
    """One transcript does not count, so nothing of any transcript is written."""

    path: Path
    reason: Rejected


class _Published(StrEnum):
    PUBLISHED = "PUBLISHED"
    UNCHANGED = "UNCHANGED"


class _Conflict(StrEnum):
    HOST_REPEATED = "HOST_REPEATED"
    NOT_CHOSEN = "NOT_CHOSEN"
    OUTPUT_CHANGED = "OUTPUT_CHANGED"


def _stored(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _added(checkout: Path, files: Mapping[PurePosixPath, bytes]) -> dict[PurePosixPath, bytes]:
    """The files that are not there yet. What is there stays as it is."""
    found = {name: _stored(checkout / name) for name in files}
    for name, data in found.items():
        if data is not None and data != files[name]:
            raise Rejected(_Conflict.OUTPUT_CHANGED, f"{name} is there with other bytes")
    return {name: files[name] for name, data in found.items() if data is None}


def _received(path: Path) -> Transcript | Refused:
    try:
        return transcript.decode(transcript.read_file(path))
    except Rejected as error:
        return Refused(path, error)
    except FileNotFoundError as error:
        raise Rejected("TRANSCRIPT_MISSING", f"{path} is not there") from error
    except OSError as error:
        raise Rejected("TRANSCRIPT_UNREADABLE", f"{path}: {error.strerror}") from error


def _publication(
    paths: Iterable[Path],
    chosen: Mapping[LiveHost, tuple[Version, ...]],
    checkout: Path,
    job: Job,
) -> Publication | Refused:
    """Judge every transcript on the rows of those before it. This writes nothing."""
    held = record = _record(checkout / RECORD)
    sides = _sides()
    files: dict[PurePosixPath, bytes] = {}
    told: list[Told] = []
    for path in paths:
        match _received(path):
            case Refused() as refused:
                return refused
            case transcript.Transcript() as received:
                pass
        if received.host in {each.transcript.host for each in told}:
            repeated = f"{received.host} has a transcript already"
            return Refused(path, Rejected(_Conflict.HOST_REPEATED, repeated))
        for each in received.tried:
            if each.candidate.release.version not in chosen.get(received.host, ()):
                other = f"{received.host} {each.candidate.release.version} is no --chosen version"
                return Refused(path, Rejected(_Conflict.NOT_CHOSEN, other))
        try:
            judged = transcript.replay(
                record, received, sides, job, lambda each: _stored(checkout / output_path(each))
            )
            outputs = {each.path: dumps(encode_output(each)) for each in judged.recorded.outputs}
            files |= _added(checkout, outputs | transcript.report_files(received))
        except Rejected as error:
            return Refused(path, error)
        except OSError as error:
            raise Rejected("RECORD_UNREADABLE", f"{checkout}: {error.strerror}") from error
        told.append(Told(received, judged, judged.record.rows[len(record.rows) :]))
        record = judged.record
    if record != held:
        files[RECORD] = dumps(encode_record(advance(held, record)))
    return Publication(record, files, tuple(told))


def _check_out(out: Path, checkout: Path, files: Mapping[PurePosixPath, bytes]) -> None:
    """Another directory with files could hold an older record, or outputs that nobody checked.

    What a stopped command left there is part of `files`, so the same command can finish it.
    """
    try:
        if out == checkout or not out.exists():
            return
        if out.is_dir() and all(_planned(each, out, files) for each in out.rglob("*")):
            return
    except OSError as error:
        raise Rejected("OUT_UNWRITABLE", f"{out}: {error.strerror}") from error
    raise Rejected("OUT_NOT_EMPTY", f"{out} has another file, and is not the directory of --record")


def _planned(path: Path, out: Path, files: Mapping[PurePosixPath, bytes]) -> bool:
    if path.is_symlink():
        return False
    if path.is_dir():
        return True
    data = files.get(PurePosixPath(path.relative_to(out)))
    return data is not None and path.is_file() and path.read_bytes() == data


def _write(files: Mapping[PurePosixPath, bytes], out: Path) -> None:
    """Write every byte beside `out` before the first file moves into it."""
    try:
        with tempfile.TemporaryDirectory(dir=out.parent, prefix=".drift-") as staging:
            moves: list[tuple[Path, Path]] = []
            for at, (name, data) in enumerate(files.items()):
                moves.append((Path(staging) / str(at), out / name))
                _ = moves[-1][0].write_bytes(data)
            for stage, target in moves:
                target.parent.mkdir(parents=True, exist_ok=True)
                _ = stage.replace(target)
    except OSError as error:
        raise Rejected("OUT_UNWRITABLE", f"{out}: {error.strerror}") from error


def _publication_json(publication: Publication, outcome: _Published) -> JsonObject:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "outcome": outcome.value,
        "sequence": publication.record.sequence,
        "written": [name.as_posix() for name in publication.files],
        "hosts": [_told_json(each) for each in publication.told],
    }


def _told_json(told: Told) -> JsonObject:
    """The outcome of a case is the one of its row, in the words of the record."""
    record, new = told.judged.record, set(told.new)
    shown = [
        (row.subject, obj(value, "row").get("outcome"))
        for row, value in zip(
            record.rows, array(encode_record(record)["rows"], "rows"), strict=True
        )
        if row in new
    ]
    return {
        "host": told.transcript.host.value,
        "candidates": [
            {
                "version": version.text,
                "cases": [
                    {"case": subject.case, "outcome": outcome}
                    for subject, outcome in shown
                    if subject.version == version
                ],
            }
            for version in (each.candidate.release.version for each in told.transcript.tried)
        ],
    }


def _publish(args: argparse.Namespace) -> Publication | Refused:
    job = Job(Commit(args.commit), Instant(args.now), ActionsRun(args.run))
    checkout, out = Path(args.record).resolve(), Path(args.out).resolve()
    chosen = _versions(args.chosen)
    publication = _publication(map(Path, args.transcript), chosen, checkout, job)
    match publication:
        case Publication(files=files):
            _check_out(out, checkout, files)
            if files:
                _write(files, out)
        case Refused():
            pass
    return publication


class _Ran(StrEnum):
    COMPLETE = "COMPLETE"
    INCOMPLETE = "INCOMPLETE"
    """Each version was judged, and a run gave no report. Its cases count as inconclusive."""
    STOPPED = "STOPPED"
    """One version stopped the job and has no try."""


@dataclass(frozen=True, slots=True)
class Stopped:
    version: Version
    reason: Rejected


@dataclass(frozen=True, slots=True)
class Leg:
    """What the job of one host did. The transcript has each judged version."""

    host: LiveHost
    judged: tuple[Version, ...]
    postponed: tuple[Version, ...]
    lost: tuple[Lost, ...]
    stopped: Stopped | None

    @property
    def outcome(self) -> _Ran:
        if self.stopped is not None:
            return _Ran.STOPPED
        return _Ran.INCOMPLETE if self.lost else _Ran.COMPLETE


def _releases(data: bytes, host: LiveHost) -> tuple[Instant, tuple[Published, ...]]:
    """Take the time and the chosen versions of one host from what `encode` wrote, and nothing else.

    A host that the choice leaves out has no version.
    """
    raw = obj(load(data, "choice"), "choice")
    version = raw.get("schemaVersion")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise Rejected("SCHEMA_VERSION", f"choice.schemaVersion must be {SCHEMA_VERSION}")
    entries = [obj(each, "choice.hosts[]") for each in array(raw.get("hosts"), "choice.hosts")]
    chosen = [
        obj(each, "choice.hosts[].chosen[]")
        for entry in entries
        if member(LiveHost, entry.get("host"), "choice.hosts[].host") is host
        for each in array(entry.get("chosen"), "choice.hosts[].chosen")
    ]
    return Instant(text(raw.get("now"), "choice.now")), tuple(
        Published(
            host,
            Version(text(each.get("version"), "choice.hosts[].chosen[].version")),
            transcript.read_time(text(each.get("publishedAt"), "choice.hosts[].chosen[].at")),
        )
        for each in chosen
    )


def _save(path: Path, data: bytes) -> None:
    """Replace the file as a whole, so a job that is killed leaves the last complete one."""
    part = path.with_name(f"{path.name}.part")
    try:
        _ = part.write_bytes(data)
        _ = part.replace(path)
    except OSError as error:
        raise Rejected("TRANSCRIPT_UNWRITABLE", f"{path}: {error.strerror}") from error


def _new_log(path: Path) -> Path:
    try:
        path.touch(exist_ok=False)
    except OSError as error:
        raise Rejected("LOG_UNWRITABLE", f"{path}: {error.strerror}") from error
    return path


def _run(args: argparse.Namespace) -> Leg:
    host, checkout, file = _host(args.host), Path(args.record).resolve(), Path(args.transcript)
    now, releases = _releases(_read(Path(args.choice), "CHOICE"), host)
    transcript.check_count(len(releases))
    record, sides = _record(checkout / RECORD), _sides()
    job = Job(Commit(args.commit), now, ActionsRun(args.run))
    places = Places(Path(args.hosts).resolve(), Path(args.python).resolve(), args.user, checkout)
    began = read_seconds()
    _save(file, transcript.encode(transcript.Transcript(host, job, ())))
    started: list[Version] = []
    judged: list[Version] = []
    with _new_log(Path(args.log)).open("ab") as log:
        bench = HostBench(places, sides, log)
        recorder = transcript.Recorder(bench)

        def offered() -> Iterator[Published]:
            """`judge_all` asks for the next version when it is done with the one before."""
            for release in releases:
                if read_seconds() - began >= args.minutes * 60:
                    return
                started.append(release.version)
                yield release
                _save(file, transcript.encode(recorder.transcript(job, host)))
                judged.append(release.version)

        stopped = None
        if releases:
            bench.check_runner()
        try:
            _ = judge_all(record, offered(), sides, job, recorder)
        except Rejected as error:
            stopped = Stopped(started[-1], error)
    postponed = tuple(each.version for each in releases[len(started) :])
    return Leg(host, tuple(judged), postponed, tuple(bench.lost), stopped)


def _leg_json(leg: Leg) -> JsonObject:
    shown: JsonObject = {
        "schemaVersion": SCHEMA_VERSION,
        "outcome": leg.outcome.value,
        "host": leg.host.value,
        "judged": [each.text for each in leg.judged],
        "postponed": [each.text for each in leg.postponed],
        "lost": [{"version": each.version.text, "code": each.code} for each in leg.lost],
    }
    if leg.stopped is not None:
        shown["stopped"] = {"version": leg.stopped.version.text, "code": leg.stopped.reason.code}
    return shown


def _report_leg(leg: Leg) -> int:
    _print(_leg_json(leg))
    said = f"{leg.host}, {len(leg.judged)} judged, {len(leg.postponed)} postponed"
    _say(leg.outcome, said)
    if leg.stopped is not None:
        _say(leg.stopped.reason.code, f"{leg.stopped.version}: {leg.stopped.reason.message}")
    return 0 if leg.outcome is _Ran.COMPLETE else 1


def _notice(args: argparse.Namespace) -> JsonObject:
    there = notice.known(_read(Path(args.issues), "ISSUES"))
    new = [each for each in notice.notices(_record(Path(args.record))) if each.key not in there]
    return {
        "schemaVersion": SCHEMA_VERSION,
        "issues": [{"title": each.title, "body": each.body} for each in new],
    }


def _say(code: str, message: str) -> None:
    print(f"drift: outcome={code} {message}", file=sys.stderr)


def _print(document: JsonObject) -> None:
    _ = sys.stdout.write(dumps(document).decode())


def _report(publication: Publication | Refused) -> int:
    match publication:
        case Refused(path, reason):
            _say(reason.code, f"{path}: {reason.message}")
            return 1
        case Publication(record, files):
            outcome = _Published.PUBLISHED if files else _Published.UNCHANGED
            _print(_publication_json(publication, outcome))
            _say(outcome, f"sequence {record.sequence}, {len(files)} files written")
            return 0


def main(
    argv: Sequence[str] | None = None, fetch: Fetch = registry.fetch, clock: Clock = read_clock
) -> int:
    args = _parser().parse_args(argv)
    try:
        match _Command(args.command):
            case _Command.CHOOSE:
                _print(encode(_chosen(args, fetch, clock)))
                return 0
            case _Command.RUN:
                return _report_leg(_run(args))
            case _Command.PUBLISH:
                return _report(_publish(args))
            case _Command.NOTICE:
                _print(_notice(args))
                return 0
    except Rejected as rejection:
        _say(rejection.code, rejection.message)
        return 2
