"""Command-line boundary: parse arguments, run one operation, and print one JSON outcome."""

from __future__ import annotations

import argparse
import json
import sys
from enum import Enum, StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from xchg import ir, lock
from xchg.bundles import Bundles, catalog
from xchg.hostcheck import (
    HostRefused,
    Need,
    NoQuestion,
    Question,
    hosts_json,
    listed,
    newest,
    question,
    verified,
)
from xchg.hosts import HOSTS
from xchg.hosts.base import CLAUDE
from xchg.jsonvalue import JsonObject, Rejected, dumps, load
from xchg.normal import check
from xchg.publish import fresh_target, publish

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from xchg.hostcheck import RecordSource
    from xchg.hosts.base import Projection


class Command(StrEnum):
    INGEST = "ingest"
    CHECK = "check"
    VERIFY = "verify"
    PROJECT = "project"
    CONVERT = "convert"
    HOSTS = "hosts"


def _parser() -> argparse.ArgumentParser:
    hosts = sorted(HOSTS)
    parser = argparse.ArgumentParser(
        prog="xchg", description="Ingest, normalize, and reproject plugin marketplaces."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    options = {
        "--from": ("origin", hosts, "Host to ingest"),
        "--to": ("target", hosts, "Host to project"),
        "--ir": (None, None, "IR JSON file"),
        "--source": (None, None, "Marketplace root that local paths are relative to"),
        "--out": (None, None, "New directory to create; it must not exist"),
    }
    for name, summary, flags in (
        (Command.INGEST, "Print the IR of a native marketplace.", ("--from", "--source")),
        (
            Command.CHECK,
            "Prove that a same-host projection leaves a marketplace unchanged.",
            ("--from", "--source"),
        ),
        (
            Command.VERIFY,
            "Check a projected marketplace against its xchg lock.",
            ("--from", "--source"),
        ),
        (
            Command.PROJECT,
            "Project an IR file into a new directory.",
            ("--to", "--ir", "--source", "--out"),
        ),
        (
            Command.CONVERT,
            "Ingest one host and project another.",
            ("--from", "--to", "--source", "--out"),
        ),
        (Command.HOSTS, "List the host versions that live runs tried, and the results.", ()),
    ):
        command = commands.add_parser(name, help=summary)
        for flag in flags:
            dest, choices, usage = options[flag]
            _ = command.add_argument(flag, required=True, dest=dest, choices=choices, help=usage)
        if name in {Command.PROJECT, Command.CONVERT}:
            _add_host_version(command)
        if name is Command.PROJECT:
            _add_bundles(command)
    return parser


def _add_bundles(command: argparse.ArgumentParser) -> None:
    _ = command.add_argument(
        "--bundles-url",
        help="Write only the Claude catalog, for bundles that are in this Git repository",
    )
    _ = command.add_argument("--bundles-ref", help="Branch or tag that holds the bundles")


class InTree(Enum):
    """The output holds the bundles beside the catalog."""

    IN_TREE = "IN_TREE"


def _bundles(url: str | None, ref: str | None, target: str) -> Bundles | InTree:
    if url is None and ref is None:
        return InTree.IN_TREE
    if url is None or ref is None:
        raise Rejected("MISSING_OPTION", "--bundles-url and --bundles-ref belong together")
    if target != CLAUDE.name:
        raise Rejected(
            "UNSUPPORTED_SOURCE", f"xchg writes no catalog of {target} for bundles in a repository"
        )
    return Bundles(url, ref)


def _add_host_version(command: argparse.ArgumentParser) -> None:
    _ = command.add_argument(
        "--host-version",
        action="append",
        default=[],
        metavar="HOST=X.Y.Z",
        help="Say what the record of live runs proves for this version of the target host. "
        "HOST=installed runs `HOST --version` to find it",
    )
    _ = command.add_argument(
        "--require-validated",
        action="store_const",
        const=Need.VALIDATED,
        default=Need.REPORT,
        dest="need",
        help="Reject unless the record validates the tree for --host-version",
    )


def _source(value: str) -> Path:
    path = Path(value)
    if path.is_symlink() or not path.is_dir():
        raise Rejected("UNSAFE_PATH", "The source must be a real directory")
    return path.resolve()


def _write(
    market: ir.Marketplace,
    source: Path,
    args: argparse.Namespace,
    asked: Question | NoQuestion,
    bundles: Bundles | InTree = InTree.IN_TREE,
) -> JsonObject:
    target = fresh_target(args.out, source)
    match bundles:
        case InTree():
            projection: Projection = HOSTS[args.target].project(market, source)
        case Bundles():
            projection = catalog(market, source, bundles)
    match asked:
        case NoQuestion():
            hosts: JsonObject = {}
        case Question():
            hosts = hosts_json(verified(asked, projection.files))
    publish(projection.files, target)
    return {
        "type": "PROJECTED",
        "from": market.origin,
        "to": args.target,
        "plugins": len(market.plugins),
        "files": len(projection.files),
        "out": str(target),
        "findings": [f.to_json() for f in projection.findings],
        **hosts,
    }


def _verify(origin: str, source: Path) -> JsonObject:
    host = HOSTS[origin]
    market = host.ingest(source)
    path = host.convention.layout.lock_path(market.name)
    if not lock.present(source, path):
        raise Rejected("MISSING_LOCK", f"{path} does not exist")
    return {
        "type": "VERIFIED",
        "host": origin,
        "marketplace": market.name,
        "plugins": sum(isinstance(p.source, ir.LocalSource) for p in market.plugins),
    }


def _read_ir(path: Path) -> ir.Marketplace:
    try:
        data = path.read_bytes()
    except OSError as error:
        raise Rejected("MISSING_FILE", "The IR file is unreadable") from error
    return ir.decode(load(data, "IR file", ir.MAX_IR_DEPTH))


def run(argv: Sequence[str], record: Callable[[], RecordSource]) -> bytes:
    """Run one command. Only a question about host versions calls `record`."""
    args = _parser().parse_args(argv)
    match Command(args.command):
        case Command.INGEST:
            outcome = ir.encode(HOSTS[args.origin].ingest(_source(args.source)))
        case Command.CHECK:
            outcome = check(HOSTS[args.origin], _source(args.source)).to_json()
        case Command.VERIFY:
            outcome = _verify(args.origin, _source(args.source))
        case Command.PROJECT:
            asked = question(args.host_version, args.need, args.target, record)
            bundles = _bundles(args.bundles_url, args.bundles_ref, args.target)
            source = _source(args.source)
            outcome = _write(_read_ir(Path(args.ir)), source, args, asked, bundles)
        case Command.CONVERT:
            asked = question(args.host_version, args.need, args.target, record)
            source = _source(args.source)
            outcome = _write(HOSTS[args.origin].ingest(source), source, args, asked)
        case Command.HOSTS:
            outcome = listed(record())
    return dumps(outcome)


def main(argv: Sequence[str] | None = None, record: Callable[[], RecordSource] = newest) -> int:
    try:
        output = run(sys.argv[1:] if argv is None else argv, record)
    except Rejected as rejection:
        outcome: JsonObject = {
            "type": "REJECTED",
            "code": rejection.code,
            "message": rejection.message,
        }
        if isinstance(rejection, HostRefused):
            outcome |= hosts_json(rejection.answer)
        print(json.dumps(outcome), file=sys.stderr)
        return 1
    except OSError as error:
        outcome = {"type": "REJECTED", "code": "IO_FAILED", "message": error.strerror or "I/O"}
        print(json.dumps(outcome), file=sys.stderr)
        return 1
    _ = sys.stdout.buffer.write(output)
    return 0
