"""What `sudo` and `npm` are in the tests of `bin/drift run`, as a program of its own.

`plan.json` in the directory of the first argument says what each version does. The `sudo` starts no
sandbox: it takes the arguments of `src/sandbox.sh` and answers as the command in there would.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from xchg.hostrecord import Inconclusive, LiveHost, Observation, StopCode, Version  # noqa: E402
from xchg.jsonvalue import dumps  # noqa: E402
from xchglive.artifact import read_artifact  # noqa: E402
from xchglive.compare import against_expected  # noqa: E402
from xchglive.directory import Directory  # noqa: E402
from xchglive.hosts import driver_of  # noqa: E402
from xchglive.install import read_versions, select  # noqa: E402
from xchglive.livecase import load_cases  # noqa: E402
from xchglive.report import CaseRun, Conclusion, HostReport, Report, conclude, encode  # noqa: E402
from xchglive.version import Named  # noqa: E402

LIVE = ROOT / "conformance/live"
CODEX = LiveHost.CODEX


def npm(arguments: list[str], fails: list[str]) -> int:
    version = arguments[-1].rpartition("@")[2]
    if version in fails:
        return 1
    modules = Path(arguments[arguments.index("--prefix") + 1]) / "node_modules"
    files = {
        "@openai/codex/package.json": json.dumps({"version": version}),
        ".package-lock.json": json.dumps({"packages": {"node_modules/@openai/codex": {}}}),
        "@openai/codex-linux-x64/vendor/x/bin/codex": f"binary {version}",
        ".bin/codex": f"script {version}",
    }
    for name, text in files.items():
        path = modules / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(text)
    return 0


def conclusion(act: str, expected: Observation) -> Conclusion:
    if act == "hung":
        return Inconclusive(StopCode.TIMED_OUT)
    observed = Observation(expected.runs[1:]) if act == "differed" else expected
    return conclude(observed, against_expected(CODEX, expected, observed))


def report(act: str, folder: Path, version: Version) -> bytes:
    pins = read_versions(LIVE / "versions.json")
    release = select(pins, Named({CODEX: version}), folder)[CODEX]
    artifact = read_artifact(driver_of(CODEX), release)
    cases = [case for case in load_cases(Directory(LIVE)) if CODEX in case.expected]
    runs = tuple(CaseRun(each.name, conclusion(act, each.expected[CODEX])) for each in cases)
    shown = Version("9.9.9") if act == "other version" else version
    entry = HostReport(
        CODEX, shown, driver_of(CODEX).dialect, artifact, runs[1:] if act == "a case less" else runs
    )
    return dumps(encode(Report((entry,))))


def sudo(folder: Path, arguments: list[str], plan: dict[str, list[str]]) -> int:
    """`-n timeout --signal=KILL SECONDS sh SCRIPT CHECKOUT HOSTS PYTHON PATH USER MODE COMMAND...`"""
    hosts, mode, command = Path(arguments[7]), arguments[11], arguments[12:]
    print("what the command says about itself", file=sys.stderr)
    if "--host" not in command:
        return 1 if "no sandbox" in plan else 0
    version = command[command.index("--host") + 1].partition("=")[2]
    if mode == "prepare":
        print("the output of a prepare")
        return 1 if version in plan.get("prepare fails", []) else 0
    count = folder / f"runs-{version}"
    at = int(count.read_text()) if count.exists() else 0
    _ = count.write_text(str(at + 1))
    act = plan[version][at]
    if act == "slow":
        time.sleep(float(arguments[3]))
        return 137
    if act == "nothing":
        return 2
    data = report(act, hosts, Version(version))
    if act == "cut":
        data = data[:-20]
    if act == "flood":
        data += b" " * (1 << 22)
    _ = sys.stdout.buffer.write(data)
    return {"matched": 0, "killed": 137}.get(act, 1)


def main() -> int:
    folder, name, arguments = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
    plan: dict[str, list[str]] = json.loads((folder / "plan.json").read_text())
    with (folder / "calls").open("a") as calls:
        _ = calls.write(json.dumps([name, *arguments]) + "\n")
    if name == "npm":
        return npm(arguments, plan.get("download fails", []))
    return sudo(folder, arguments, plan)


if __name__ == "__main__":
    raise SystemExit(main())
