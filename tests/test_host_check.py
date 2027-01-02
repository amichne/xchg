"""`--host-version`: what the record proves for a projected tree, before the tree is written."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from typing import TYPE_CHECKING, Never

import pytest
from support import ROOT, tree

from xchg.cli import main
from xchg.discovery import HostName
from xchg.hookbinding import Event
from xchg.hostcheck import Bundled, Invalid, Loaded, Missing, Need, Newest, bundled, read
from xchg.hostrecord import (
    ActionsRun,
    Basis,
    Commit,
    Concluded,
    Confirmed,
    EventFeature,
    Executable,
    FileDigest,
    Grown,
    Identified,
    Instant,
    LiveHost,
    NoIntegrity,
    NoPrior,
    Package,
    Provider,
    Ran,
    Record,
    Regressed,
    Row,
    Run,
    Subject,
    Version,
    append,
)
from xchg.hostrecordjson import encode_record
from xchg.hostverdict import Reason, Unproven, decode_bases
from xchg.hostverdictjson import (
    StatedRegressed,
    StatedUnverified,
    StatedValidated,
    StatedVerdict,
    decode_verdict,
)
from xchg.https import Fetched, Unreachable
from xchg.jsonvalue import JsonObject, array, dumps, load, obj
from xchg.publishedrecord import Library, NoCache
from xchglive.install import read_versions

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xchg.hostcheck import RecordSource
    from xchg.https import Etag, NoEtag

LIVE = ROOT / "conformance/live"
PINS = read_versions(LIVE / "versions.json")
CASE = "claude-default-file"
LOST = Regressed((Run(Event.STOP, "default-stop"),), (), frozenset({EventFeature.HOOK_EVENT_STOP}))
EMPTY = (
    "The shipped record has rows now. test_the_shipped_record_verifies_no_version_yet and the example "
    "in docs/evaluation.md, 'Ask for a host version', describe the empty record, and so does "
    "docs/conversion.md, 'Ask about one version of the host'. Make them say what "
    "the new rows prove, add a VALIDATED run on the shipped files, and then replace this test."
)


def rows(
    host: LiveHost, outcome: Confirmed | Regressed, basis: Basis | None = None
) -> Iterable[Row]:
    """A run of the pinned version: this outcome for `CASE`, and each other case confirmed.

    The row of `CASE` stands on its current basis, or on the one that the test gives.
    """
    bases = decode_bases(load((LIVE / "bases.json").read_bytes(), "bases.json"))
    pin = PINS[host]
    for case in bases.of(host):
        yield Row(
            Subject(
                host, pin.version, case.case, basis if basis and case.case == CASE else case.basis
            ),
            Identified(
                (Package(pin.package, NoIntegrity()),),
                (Executable(f"bin/{host}", FileDigest("sha256:" + "1" * 64)),),
            ),
            Commit("0" * 40),
            Provider.RESPONSES,
            Instant("2027-01-02T03:04:05Z"),
            ActionsRun("https://github.com/o/r/actions/runs/1"),
            NoPrior(),
            Concluded(outcome if case.case == CASE else Confirmed(), Ran()),
        )


def recorded(
    folder: Path, host: LiveHost, outcome: Confirmed | Regressed, basis: Basis | None = None
) -> Bundled:
    """The shipped bases beside a record of this run."""
    grown = append(Record(0, ()), rows(host, outcome, basis))
    assert isinstance(grown, Grown)
    folder.mkdir()
    _ = shutil.copy(LIVE / "bases.json", folder)
    _ = (folder / "record.json").write_bytes(dumps(encode_record(grown.record)))
    return Bundled(folder)


def hooks_only(root: Path) -> Path:
    """The tree of `CASE` without its skill, so that a live case has each part of it."""
    source = root / "source"
    _ = shutil.copytree(LIVE / CASE / "input", source)
    shutil.rmtree(source / "plugins/review-kit/skills")
    return source


@dataclass(frozen=True, slots=True)
class Outcome:
    exit: int
    stdout: str
    stderr: str

    @property
    def json(self) -> JsonObject:
        """A projection is on stdout and a rejection on stderr, and the other one is empty."""
        assert bool(self.stdout) != bool(self.stderr)
        return json.loads(self.stdout or self.stderr)

    @property
    def verdict(self) -> StatedVerdict:
        hosts = self.json["hosts"]
        assert isinstance(hosts, list)
        (only,) = hosts
        return decode_verdict(only)


@dataclass(frozen=True, slots=True)
class Cli:
    capture: pytest.CaptureFixture[str]
    out: Path

    def convert(
        self, source: Path, target: str, *options: str, record: RecordSource, origin: str = "claude"
    ) -> Outcome:
        return self._run(["convert", "--from", origin], source, target, options, record)

    def project(self, source: Path, target: str, *options: str, record: RecordSource) -> Outcome:
        """Ingest a Claude tree into an IR file, and project that file."""
        assert main(["ingest", "--from", "claude", "--source", str(source)]) == 0
        document = self.out.with_suffix(".ir.json")
        _ = document.write_text(self.capture.readouterr().out)
        return self._run(["project", "--ir", str(document)], source, target, options, record)

    def by(
        self, command: str, source: Path, target: str, *options: str, record: RecordSource
    ) -> Outcome:
        run = {"convert": self.convert, "project": self.project}[command]
        return run(source, target, *options, record=record)

    def _run(
        self,
        start: list[str],
        source: Path,
        target: str,
        options: Iterable[str],
        record: RecordSource,
    ) -> Outcome:
        places = ("--to", target, "--source", str(source), "--out", str(self.out))
        code = main([*start, *places, *options], lambda: record)
        seen = self.capture.readouterr()
        return Outcome(code, seen.out, seen.err)


@pytest.fixture
def cli(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> Cli:
    return Cli(capsys, tmp_path / "out")


def pinned(host: LiveHost) -> tuple[str, str]:
    return "--host-version", f"{host}={PINS[host].version}"


REQUIRE = "--require-validated"
BOTH_COMMANDS = pytest.mark.parametrize("command", ["convert", "project"])


@pytest.mark.parametrize("host", LiveHost)
def test_a_confirmed_tree_is_validated_on_each_live_host(
    host: LiveHost, cli: Cli, tmp_path: Path
) -> None:
    known = recorded(tmp_path / "record", host, Confirmed())
    result = cli.convert(hooks_only(tmp_path), host, *pinned(host), REQUIRE, record=known)
    assert result.exit == 0
    assert result.verdict == StatedValidated(host, PINS[host].version)
    assert cli.out.is_dir()


# Each verdict, with and without the flag: exit code, `type`, code, and whether `--out` exists.
TABLE = {
    ("VALIDATED", Need.REPORT): (0, "PROJECTED", None, True),
    ("VALIDATED", Need.VALIDATED): (0, "PROJECTED", None, True),
    ("UNVERIFIED", Need.REPORT): (0, "PROJECTED", None, True),
    ("UNVERIFIED", Need.VALIDATED): (1, "REJECTED", "HOST_UNVERIFIED", False),
    ("REGRESSED", Need.REPORT): (1, "REJECTED", "HOST_REGRESSED", False),
    ("REGRESSED", Need.VALIDATED): (1, "REJECTED", "HOST_REGRESSED", False),
}


def type_of(verdict: StatedVerdict) -> str:
    match verdict:
        case StatedValidated():
            return "VALIDATED"
        case StatedUnverified():
            return "UNVERIFIED"
        case StatedRegressed():
            return "REGRESSED"


def test_the_table_has_each_verdict_with_and_without_the_flag() -> None:
    assert set(TABLE) == set(product(("VALIDATED", "UNVERIFIED", "REGRESSED"), Need))


@BOTH_COMMANDS
@pytest.mark.parametrize(("verdict", "need"), TABLE)
def test_the_verdict_and_the_flag_decide_the_outcome(
    command: str, verdict: str, need: Need, cli: Cli, tmp_path: Path
) -> None:
    host = LiveHost.CODEX
    records = {
        "VALIDATED": lambda: recorded(tmp_path / "record", host, Confirmed()),
        "UNVERIFIED": bundled,
        "REGRESSED": lambda: recorded(tmp_path / "record", host, LOST),
    }
    flags = {Need.REPORT: (), Need.VALIDATED: (REQUIRE,)}[need]
    result = cli.by(
        command, hooks_only(tmp_path), host, *pinned(host), *flags, record=records[verdict]()
    )
    seen = (result.exit, result.json["type"], result.json.get("code"), cli.out.exists())
    assert seen == TABLE[verdict, need]
    assert type_of(result.verdict) == verdict
    assert not list(tmp_path.glob(".xchg-*"))


def test_a_regression_names_its_case_and_features(cli: Cli, tmp_path: Path) -> None:
    host = LiveHost.CODEX
    known = recorded(tmp_path / "record", host, LOST)
    result = cli.convert(hooks_only(tmp_path), host, *pinned(host), record=known)
    assert isinstance(result.verdict, StatedRegressed)
    (only,) = result.verdict.regressions
    assert (only.case, only.features) == (CASE, LOST.scope)
    assert only.difference.missing == LOST.missing
    assert CASE in str(result.json["message"])


@pytest.mark.parametrize("host", LiveHost)
def test_the_shipped_record_verifies_no_version_yet(
    host: LiveHost, cli: Cli, tmp_path: Path
) -> None:
    source = hooks_only(tmp_path)
    expected = StatedUnverified(
        HostName(host.value), PINS[host].version, (Reason.NOT_RUN,), frozenset(), ()
    )
    refused = cli.convert(source, host, *pinned(host), REQUIRE, record=bundled())
    assert (refused.exit, refused.json["code"]) == (1, "HOST_UNVERIFIED")
    assert refused.verdict == expected
    assert not cli.out.exists()

    told = cli.convert(source, host, *pinned(host), record=bundled())
    assert told.exit == 0
    assert told.verdict == expected
    assert cli.out.is_dir()


def test_the_shipped_record_has_no_rows_yet() -> None:
    shipped = read(bundled())
    assert isinstance(shipped, Loaded), shipped
    assert (shipped.record.sequence, len(shipped.record.rows)) == (0, 0), EMPTY


@pytest.mark.parametrize("version", ["99.0.0", "0.181.0-alpha.9"])
def test_another_version_than_the_recorded_one_is_not_run(
    version: str, cli: Cli, tmp_path: Path
) -> None:
    known = recorded(tmp_path / "record", LiveHost.CODEX, Confirmed())
    option = ("--host-version", f"codex={version}")
    result = cli.convert(hooks_only(tmp_path), "codex", *option, record=known)
    assert isinstance(result.verdict, StatedUnverified)
    assert result.exit == 0
    assert result.verdict.version == Version(version)
    assert result.verdict.reasons == (Reason.NOT_RUN,)


def test_a_regression_at_an_older_basis_is_stale(cli: Cli, tmp_path: Path) -> None:
    """Every other case is confirmed at its current basis, and none of them has this tree."""
    host = LiveHost.CODEX
    older = Basis("sha256:" + "0" * 64)
    known = recorded(tmp_path / "record", host, LOST, older)
    source = hooks_only(tmp_path)
    refused = cli.convert(source, host, *pinned(host), REQUIRE, record=known)
    assert (refused.exit, refused.json["code"]) == (1, "HOST_UNVERIFIED")
    assert not cli.out.exists()

    told = cli.convert(source, host, *pinned(host), record=known)
    assert told.exit == 0
    assert cli.out.is_dir()
    for result in (refused, told):
        assert isinstance(result.verdict, StatedUnverified)
        assert result.verdict.reasons == (Reason.STALE_BASIS,)


@pytest.mark.parametrize(
    ("case", "origin", "host", "part"),
    [
        *((CASE, "claude", host, Unproven.SKILL) for host in LiveHost),
        ("codex-default-file", "codex", LiveHost.CODEX, Unproven.HOST_FIELD),
    ],
)
def test_a_part_that_no_run_observes_is_named(  # noqa: PLR0913 - a case, its host, and two fixtures.
    case: str, origin: str, host: LiveHost, part: Unproven, cli: Cli, tmp_path: Path
) -> None:
    """The record confirms the case, and still not the parts of its tree that are no hooks."""
    known = recorded(tmp_path / "record", host, Confirmed())
    source = LIVE / case / "input"
    options = (*pinned(host), REQUIRE)
    result = cli.convert(source, host, *options, record=known, origin=origin)
    assert result.json["code"] == "HOST_UNVERIFIED"
    assert isinstance(result.verdict, StatedUnverified)
    assert Reason.UNPROVEN_FEATURES in result.verdict.reasons
    assert part in result.verdict.unproven


@pytest.mark.parametrize("host", [HostName.AMP, HostName.PI])
@pytest.mark.parametrize(("flags", "code"), [((), None), ((REQUIRE,), "HOST_UNVERIFIED")])
def test_a_host_that_no_run_starts_has_no_driver(
    host: HostName, flags: tuple[str, ...], code: str | None, cli: Cli
) -> None:
    options = ("--host-version", f"{host}=1.0.0", *flags)
    result = cli.convert(LIVE / CASE / "input", host, *options, record=bundled())
    assert (result.exit, result.json.get("code")) == (1 if code else 0, code)
    assert cli.out.exists() is (code is None)
    assert isinstance(result.verdict, StatedUnverified)
    assert result.verdict.reasons == (Reason.NO_DRIVER, Reason.UNPROVEN_FEATURES)


@BOTH_COMMANDS
@pytest.mark.parametrize(
    ("options", "code"),
    [
        *(
            (("--host-version", value), "INVALID_HOST_VERSION")
            for value in (
                "codex=installed",
                "codex=latest",
                "codex=0.180",
                "codex=v0.180.0",
                "codex=^0.180.0",
                "codex= 0.180.0",
                "codex=",
                "codex",
                "=0.180.0",
                "",
                "vscode=1.0.0",
                "Codex=0.180.0",
            )
        ),
        (("--host-version", "claude=2.1.358"), "HOST_VERSION_MISMATCH"),
        (
            ("--host-version", "codex=0.180.0", "--host-version", "codex=0.181.0"),
            "REPEATED_HOST_VERSION",
        ),
        (
            ("--host-version", "codex=0.180.0", "--host-version", "claude=2.1.358"),
            "REPEATED_HOST_VERSION",
        ),
        ((REQUIRE,), "MISSING_HOST_VERSION"),
    ],
)
def test_options_that_ask_no_clear_question_are_rejected(
    command: str, options: tuple[str, ...], code: str, cli: Cli
) -> None:
    result = cli.by(command, LIVE / CASE / "input", "codex", *options, record=bundled())
    assert (result.exit, result.json["code"]) == (1, code)
    assert "hosts" not in result.json
    assert not cli.out.exists()


@pytest.mark.parametrize(
    ("values", "message"),
    [
        (["codex=installed"], "one exact version"),
        (["codex=0.180.0", "claude=2.1.358"], "takes one --host-version, for the host of --to"),
    ],
)
def test_a_rejected_value_says_what_to_give(values: list[str], message: str, cli: Cli) -> None:
    options = [f"--host-version={value}" for value in values]
    result = cli.convert(LIVE / CASE / "input", "codex", *options, record=bundled())
    assert message in str(result.json["message"])


@pytest.mark.parametrize("command", ["ingest", "check", "verify"])
def test_only_a_projection_takes_the_option(command: str) -> None:
    options = ["--from", "claude", "--source", str(LIVE / CASE / "input")]
    with pytest.raises(SystemExit) as stopped:
        _ = main([command, *options, *pinned(LiveHost.CLAUDE)])
    assert stopped.value.code == 2


@BOTH_COMMANDS
@pytest.mark.parametrize("name", ["record.json", "bases.json"])
@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (None, "does not exist"),
        (b"{", "INVALID_JSON"),
        (b'{"schemaVersion": 99}', "SCHEMA_VERSION"),
    ],
)
def test_a_record_that_cannot_be_read_rejects_and_names_the_reason(  # noqa: PLR0913 - a file, its data, and two fixtures.
    command: str, name: str, data: bytes | None, reason: str, cli: Cli, tmp_path: Path
) -> None:
    known = recorded(tmp_path / "record", LiveHost.CODEX, Confirmed())
    path = known.folder / name
    path.unlink()
    if data is not None:
        _ = path.write_bytes(data)
    assert isinstance(read(known), Missing if data is None else Invalid)
    result = cli.by(command, hooks_only(tmp_path), "codex", *pinned(LiveHost.CODEX), record=known)
    assert (result.exit, result.json["code"]) == (1, "HOST_RECORD_UNAVAILABLE")
    message = str(result.json["message"])
    assert str(path) in message
    assert reason in message
    assert not cli.out.exists()


def test_a_directory_in_place_of_the_record_is_invalid(tmp_path: Path) -> None:
    (tmp_path / "record.json").mkdir()
    found = read(Bundled(tmp_path))
    assert isinstance(found, Invalid)
    assert found.path == tmp_path / "record.json"


def test_project_answers_as_convert_does(cli: Cli, tmp_path: Path) -> None:
    source = hooks_only(tmp_path)
    known = recorded(tmp_path / "record", LiveHost.CODEX, Confirmed())
    converted = cli.convert(source, "codex", *pinned(LiveHost.CODEX), record=known)
    written = tree(cli.out)
    shutil.rmtree(cli.out)
    assert cli.project(source, "codex", *pinned(LiveHost.CODEX), record=known) == converted
    assert tree(cli.out) == written


WATCHED = """
import json, sys
seen = []
def watch(event, args):
    if event == "open" and isinstance(args[0], (str, bytes)):
        seen.append(args[0] if isinstance(args[0], str) else args[0].decode())
    elif event.startswith("socket."):
        seen.append(event)
sys.addaudithook(watch)
sys.path.insert(0, sys.argv[1])
from xchg.cli import main
from xchg.hostcheck import bundled
code = main(sys.argv[3:], bundled)
with open(sys.argv[2], "w") as stream:
    json.dump(seen, stream)
raise SystemExit(code)
"""


def watched(source: Path, out: Path, *options: str) -> tuple[JsonObject, set[str]]:
    """Run the command in a process that reports each file it opens and each use of a socket.

    The result has the files of the contract that it opened, and each socket event.
    """
    log = out.with_suffix(".log")
    arguments = ("convert", "--from", "claude", "--to", "codex", "--source", source, "--out", out)
    result = subprocess.run(
        [sys.executable, "-c", WATCHED, ROOT / "src", log, *arguments, *options],
        cwd=source.parent,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    seen = [str(each) for each in json.loads(log.read_text())]
    assert any(Path(each).is_relative_to(source) for each in seen), "the watch saw no file"
    contract = ROOT / "conformance"
    marked = {
        each for each in seen if each.startswith("socket.") or Path(each).is_relative_to(contract)
    }
    return json.loads(result.stdout), marked


def test_without_the_option_nothing_reads_the_record(tmp_path: Path) -> None:
    """The run with the option shows that the watch would see the two files."""
    source = hooks_only(tmp_path)
    plain, opened = watched(source, tmp_path / "plain")
    assert opened == set()
    asked, opened = watched(source, tmp_path / "asked", *pinned(LiveHost.CODEX))
    assert opened == {str(LIVE / "record.json"), str(LIVE / "bases.json")}

    assert list(plain) == ["type", "from", "to", "plugins", "files", "out", "findings"]
    assert list(asked) == [*plain, "hosts", "hostRecord"]
    assert {**asked, "out": plain["out"]} == {
        **plain,
        "hosts": asked["hosts"],
        "hostRecord": asked["hostRecord"],
    }
    assert tree(tmp_path / "plain") == tree(tmp_path / "asked")


@pytest.mark.parametrize("command", ["ingest", "check", "verify", "convert", "project"])
def test_without_the_option_no_command_asks_for_a_record(
    command: str, cli: Cli, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def record() -> Bundled:
        pytest.fail("nothing asked about a host version")

    source = LIVE / CASE / "input"
    assert cli.convert(source, "claude", record=bundled()).exit == 0
    document = tmp_path / "market.ir.json"
    assert main(["ingest", "--from", "claude", "--source", str(source)]) == 0
    _ = document.write_text(capsys.readouterr().out)
    target = ("--to", "codex", "--out", str(tmp_path / "other"))
    options = {
        "ingest": ("--from", "claude"),
        "check": ("--from", "claude"),
        "verify": ("--from", "claude"),
        "convert": ("--from", "claude", *target),
        "project": ("--ir", str(document), *target),
    }
    assert main([command, "--source", str(cli.out), *options[command]], record) == 0


@BOTH_COMMANDS
def test_the_published_record_decides_and_its_copy_answers_offline(
    command: str, cli: Cli, tmp_path: Path
) -> None:
    """The bundled record is empty, so each verdict here comes from the published one."""
    source = hooks_only(tmp_path)
    published = recorded(tmp_path / "published", LiveHost.CODEX, LOST).folder / "record.json"
    answers = iter([Fetched(published.read_bytes()), Unreachable("no name")])
    times = iter([datetime(2027, 1, 3, tzinfo=UTC), datetime(2027, 1, 5, tzinfo=UTC)])
    known = Newest(
        bundled(), Library(tmp_path / "cache", lambda _: next(answers), lambda: next(times))
    )
    for origin, problems in (("PUBLISHED", []), ("CACHE", ["NOT_FETCHED"])):
        result = cli.by(command, source, "codex", *pinned(LiveHost.CODEX), record=known)
        assert (result.exit, result.json["code"]) == (1, "HOST_REGRESSED")
        told = obj(result.json["hostRecord"], "hostRecord")
        assert (told["from"], told["checkedAt"]) == (origin, "2027-01-03T00:00:00Z")
        listed = [obj(each, "problem")["code"] for each in array(told["problems"], "problems")]
        assert listed == problems
        assert not cli.out.exists()


@pytest.mark.parametrize("target", ["amp", "pi"])
def test_a_host_without_a_driver_needs_no_request(target: str, cli: Cli) -> None:
    def fetch(_: Etag | NoEtag) -> Never:
        pytest.fail("no record has a row of this host")

    known = Newest(bundled(), Library(NoCache(), fetch, lambda: datetime(2027, 1, 3, tzinfo=UTC)))
    options = ("--host-version", f"{target}=1.0.0")
    result = cli.convert(LIVE / CASE / "input", target, *options, record=known)
    assert obj(result.json["hostRecord"], "hostRecord")["from"] == "BUNDLED"
