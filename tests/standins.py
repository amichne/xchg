"""What `sudo` and `npm` are in the tests of `bin/drift run`, as a program of its own.

`plan.json` in the directory of the first argument says what each version does. The `sudo` starts no
sandbox: it takes the arguments of `src/sandbox.sh` and answers as the command in there would.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from xchg.hostrecord import (  # noqa: E402
    Gap,
    Inconclusive,
    LiveHost,
    Observation,
    StopCode,
    Unidentified,
    Version,
)
from xchg.jsonvalue import dumps  # noqa: E402
from xchglive.artifact import read_artifact  # noqa: E402
from xchglive.compare import against_expected  # noqa: E402
from xchglive.directory import Directory  # noqa: E402
from xchglive.hosts import driver_of  # noqa: E402
from xchglive.install import read_versions, select  # noqa: E402
from xchglive.livecase import load_cases  # noqa: E402
from xchglive.report import (  # noqa: E402
    CaseRun,
    Conclusion,
    HostReport,
    Matched,
    Report,
    conclude,
    encode,
)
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
    if act == "other files":
        artifact = Unidentified(Gap.PACKAGE_MISSING)
    if act == "a false match":
        runs = (CaseRun(runs[0].case, Matched(Observation(()))), *runs[1:])
    entry = HostReport(
        CODEX, shown, driver_of(CODEX).dialect, artifact, runs[1:] if act == "a case less" else runs
    )
    return dumps(encode(Report((entry,))))


def prepare(hosts: Path, version: str, plan: dict[str, list[str]]) -> int:
    print("the output of a prepare")
    modules = next(hosts.rglob("node_modules"))
    for name in plan.get(f"plants {version}", []):
        path = modules / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text("x")
    return 1 if version in plan.get("prepare fails", []) else 0


def identify(hosts: Path, version: str, plan: dict[str, list[str]], command: list[str]) -> int:
    if version in plan.get("identify fails", []):
        return 1
    if version in plan.get("identify loses it", []):
        return without_report("the sandbox is gone", hosts.parents[2], 0, plan)
    live = [sys.executable, str(ROOT / "live.py"), "--hosts", str(hosts), *command[1:]]
    return subprocess.run(live, check=False).returncode


def without_report(act: str, folder: Path, seconds: float, plan: dict[str, list[str]]) -> int:
    if act == "slow":
        time.sleep(seconds)
        return 137
    if act == "the sandbox is gone":
        _ = (folder / "plan.json").write_text(json.dumps({**plan, "no sandbox": []}))
        return 1  # As the probe does.
    return 2


def run(act: str, hosts: Path, version: str) -> int:
    if act == "loud":
        for _ in range(20):
            _ = sys.stderr.write("y" * (1 << 20))
    data = report(act, hosts, Version(version))
    added = {"flood": 1 << 22, "large": 1 << 16}.get(act, 0)
    _ = sys.stdout.buffer.write(data[:-20] if act == "cut" else data + b" " * added)
    return {"matched": 0, "loud": 0, "killed": 137}.get(act, 1)


def sudo(folder: Path, arguments: list[str], plan: dict[str, list[str]]) -> int:
    """`-n timeout --signal=KILL SECONDS sh SCRIPT CHECKOUT HOSTS PYTHON PATH USER MODE COMMAND...`"""
    hosts, mode, command = Path(arguments[7]), arguments[11], arguments[12:]
    print("what the command says about itself", file=sys.stderr)
    if "--host" not in command:
        return 1 if "no sandbox" in plan else 0
    version = command[command.index("--host") + 1].partition("=")[2]
    if mode == "prepare":
        return prepare(hosts, version, plan)
    if "--identify" in command:
        return identify(hosts, version, plan, command)
    count = folder / f"runs-{version}"
    at = int(count.read_text()) if count.exists() else 0
    _ = count.write_text(str(at + 1))
    act = plan[version][at]
    if act in ("slow", "nothing", "the sandbox is gone"):
        return without_report(act, folder, float(arguments[3]), plan)
    return run(act, hosts, version)


def main() -> int:
    folder, name, arguments = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
    plan: dict[str, list[str]] = json.loads((folder / "plan.json").read_text())
    if arguments == ["--version"]:
        print("10.9.9" if "old npm" in plan else "11.21.3")
        return 0
    with (folder / "calls").open("a") as calls:
        _ = calls.write(json.dumps([name, *arguments]) + "\n")
    if name == "npm":
        return npm(arguments, plan.get("download fails", []))
    if arguments[1] == "rm":
        return subprocess.run(arguments[1:], check=False).returncode
    return sudo(folder, arguments, plan)


if __name__ == "__main__":
    raise SystemExit(main())
