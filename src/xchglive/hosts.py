"""What each live host needs for a session with a fake provider and without an account."""

from __future__ import annotations

import json
import subprocess
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from threading import Event, Timer
from typing import TYPE_CHECKING, overload

from xchg.hostrecord import LiveHost, Provider
from xchg.hosts import HOSTS
from xchg.jsonvalue import Rejected, array, dumps, load, obj, text
from xchg.paths import holders
from xchglive.driver import Failed, Stopped, TimedOut, end
from xchglive.provider import KEY, Writer, shell_of
from xchglive.runhost import UnrecordedHost

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from xchg.jsonvalue import JsonObject
    from xchglive.directory import Directory
    from xchglive.driver import Bench, Driver
    from xchglive.runhost import RunHost


def _from_marketplace(host: LiveHost, verb: str, tree: Directory) -> tuple[tuple[str, ...], ...]:
    """Add the tree as a marketplace, then install each of its plugins."""
    path = HOSTS[host].convention.layout.catalog
    catalog = obj(load((tree.path / path).read_bytes(), path), path)
    market = text(catalog.get("name"), f"{path}.name")
    plugins = [
        text(obj(entry, path).get("name"), f"{path}.plugins[].name")
        for entry in array(catalog.get("plugins"), f"{path}.plugins")
    ]
    return (
        ("plugin", "marketplace", "add", str(tree.path)),
        *(("plugin", verb, f"{plugin}@{market}") for plugin in plugins),
    )


@dataclass(frozen=True, slots=True)
class Claude:
    """`claude -p` against `ANTHROPIC_BASE_URL`. An installed plugin needs no more trust."""

    host: LiveHost = LiveHost.CLAUDE
    dialect: Provider = Provider.MESSAGES
    account_marks: tuple[str, ...] = ("Please run /login",)
    natives: tuple[str, ...] = ()
    """`.bin/claude` is the binary itself, since the install script put it there."""

    def environment(self, home: Path, provider: str) -> dict[str, str]:
        return {
            "CLAUDE_CONFIG_DIR": str(home / ".claude"),
            "ANTHROPIC_BASE_URL": provider,
            "ANTHROPIC_API_KEY": KEY,
            "DISABLE_AUTOUPDATER": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        }

    def configure(self, home: Path, provider: str) -> None:
        """The environment holds every setting."""

    def installs(self, tree: Directory) -> tuple[tuple[str, ...], ...]:
        return _from_marketplace(self.host, "install", tree)

    def trust(self, bench: Bench) -> None:
        """A session without a terminal runs the hooks of each installed plugin."""

    def session(self, prompt: str) -> tuple[str, ...]:
        return (
            "-p",
            prompt,
            "--allowedTools",
            f"{shell_of(self.dialect)},{Writer.CLAUDE}",
        )


@dataclass(frozen=True, slots=True)
class Codex:
    """`codex exec` against a model provider of `config.toml`, after its app server trusts."""

    host: LiveHost = LiveHost.CODEX
    dialect: Provider = Provider.RESPONSES
    account_marks: tuple[str, ...] = ("Run `codex login`",)
    natives: tuple[str, ...] = ("@openai/codex-*/vendor/*/bin/codex",)
    """`.bin/codex` is a Node script, and it starts the binary of the platform."""

    def environment(self, home: Path, provider: str) -> dict[str, str]:
        del provider  # `config.toml` names it.
        return {"CODEX_HOME": str(home / ".codex"), "XCHG_LIVE_KEY": KEY}

    def configure(self, home: Path, provider: str) -> None:
        folder = home / ".codex"
        folder.mkdir()
        _ = (folder / "config.toml").write_text(f"""\
model = "gpt-5.5"
model_provider = "live"
check_for_update_on_startup = false

[analytics]
enabled = false

[model_providers.live]
name = "live"
base_url = "{provider}/v1"
env_key = "XCHG_LIVE_KEY"
wire_api = "responses"
supports_websockets = false
request_max_retries = 0
stream_max_retries = 0
""")

    def installs(self, tree: Directory) -> tuple[tuple[str, ...], ...]:
        return _from_marketplace(self.host, "add", tree)

    def trust(self, bench: Bench) -> None:
        """Codex runs no hook of a plugin, and says nothing, until the user trusts its hash.

        The app server is the interface that an editor uses for this. It lists each hook with
        its current hash, and it stores the hash that the client sends back.
        """
        with _app_server(bench) as server:
            hooks = server.hooks()
            state: JsonObject = {
                text(hook.get("key"), "hook key"): {"trusted_hash": hook.get("currentHash")}
                for hook in hooks
            }
            if not state:
                return
            edit: JsonObject = {"keyPath": "hooks.state", "value": state, "mergeStrategy": "upsert"}
            _ = server.call("config/batchWrite", {"edits": [edit]})
            untrusted = [h.get("key") for h in server.hooks() if h.get("trustStatus") != "trusted"]
        if untrusted:
            raise Stopped(Failed("codex trust", f"Codex still does not trust {untrusted}"))

    def session(self, prompt: str) -> tuple[str, ...]:
        # The scripted command is in the case. Without a sandbox it needs no right of the kernel
        # that a container may deny. The trust of a hook is another setting.
        return ("exec", "--skip-git-repo-check", "--sandbox", "danger-full-access", prompt)


@contextmanager
def _app_server(bench: Bench) -> Iterator[_AppServer]:
    """A server that is ready for calls. It ends with the block, also when it never gets ready."""
    server = _AppServer(bench)
    try:
        server.initialize()
        yield server
    finally:
        server.close()


class _AppServer:
    """`codex app-server`: one JSON message per line on standard input and output."""

    def __init__(self, bench: Bench) -> None:
        self._work = bench.work
        self._calls = 0
        self._process = subprocess.Popen(
            [str(bench.binary), "app-server"],
            cwd=bench.work,
            env=bench.environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self._seconds = bench.seconds
        self._expired = Event()
        self._limit = Timer(bench.seconds, self._expire)
        self._limit.start()

    def _expire(self) -> None:
        self._expired.set()
        end(self._process)

    def initialize(self) -> None:
        client: JsonObject = {"name": "xchg-live", "title": "xchg live", "version": "0"}
        _ = self.call(
            "initialize", {"clientInfo": client, "capabilities": {"experimentalApi": True}}
        )
        self._send({"method": "initialized"})

    def close(self) -> None:
        self._limit.cancel()
        end(self._process)
        _ = self._process.communicate()

    def hooks(self) -> list[JsonObject]:
        found = self.call("hooks/list", {"cwds": [str(self._work)]})
        return [
            obj(hook, "hook")
            for entry in array(found.get("data"), "hooks/list")
            for hook in array(obj(entry, "hooks/list entry").get("hooks"), "hooks/list hooks")
        ]

    def call(self, method: str, params: JsonObject) -> JsonObject:
        """Send a request, and skip every notification before its answer."""
        self._calls += 1
        self._send({"id": self._calls, "method": method, "params": params})
        for line in self._process.stdout or ():
            message = obj(load(line, method), method)
            if message.get("id") == self._calls and "method" not in message:
                if "error" in message:
                    raise Stopped(Failed(f"codex app-server {method}", str(message["error"])))
                return obj(message.get("result"), method)
        command = f"codex app-server {method}"
        if self._expired.is_set():
            raise Stopped(TimedOut(command, self._seconds))
        raise Stopped(Failed(command, "the server ended without an answer"))

    def _send(self, message: JsonObject) -> None:
        """A server that the limit killed is a closed pipe here, and `call` reports it."""
        if self._process.stdin is not None:
            with suppress(BrokenPipeError):
                _ = self._process.stdin.write(json.dumps(message).encode() + b"\n")
                self._process.stdin.flush()


@dataclass(frozen=True, slots=True)
class Copilot:
    """`copilot -p` against a custom provider. An installed plugin needs no more trust."""

    host: LiveHost = LiveHost.COPILOT
    dialect: Provider = Provider.CHAT_COMPLETIONS
    account_marks: tuple[str, ...] = ("To authenticate, you can use",)
    natives: tuple[str, ...] = ("@github/copilot-*/copilot",)
    """`.bin/copilot` is a Node script, and it starts the binary of the platform."""

    def environment(self, home: Path, provider: str) -> dict[str, str]:
        return {
            "COPILOT_HOME": str(home / ".copilot"),
            "COPILOT_CACHE_HOME": str(home / "cache"),
            "COPILOT_OFFLINE": "true",
            "COPILOT_AUTO_UPDATE": "false",
            "COPILOT_PROVIDER_BASE_URL": f"{provider}/v1",
            "COPILOT_PROVIDER_API_KEY": KEY,
            "COPILOT_MODEL": "fake-model",
        }

    def configure(self, home: Path, provider: str) -> None:
        """The environment holds every setting."""

    def installs(self, tree: Directory) -> tuple[tuple[str, ...], ...]:
        return _from_marketplace(self.host, "install", tree)

    def trust(self, bench: Bench) -> None:
        """A session without a terminal runs the hooks of each installed plugin."""

    def session(self, prompt: str) -> tuple[str, ...]:
        return ("-p", prompt, "--allow-all-tools", "--no-ask-user")


@dataclass(frozen=True, slots=True)
class Pi:
    """`pi -p` against a provider of `models.json`. An installed package needs no more trust."""

    host: UnrecordedHost = UnrecordedHost.PI
    dialect: Provider = Provider.CHAT_COMPLETIONS
    account_marks: tuple[str, ...] = ("Use /login to log into a provider",)
    natives: tuple[str, ...] = ()
    """`.bin/pi` is a Node script with the whole host."""

    def environment(self, home: Path, provider: str) -> dict[str, str]:
        del provider  # `models.json` names it.
        return {
            "PI_CODING_AGENT_DIR": str(home / ".pi/agent"),
            "PI_SUBAGENTS_TEMP_ROOT": str(home / "subagents"),
            "PI_OFFLINE": "1",
            "NO_COLOR": "1",
        }

    def configure(self, home: Path, provider: str) -> None:
        folder = home / ".pi/agent"
        folder.mkdir(parents=True)
        live: JsonObject = {
            "baseUrl": f"{provider}/v1",
            "api": "openai-completions",
            "apiKey": KEY,
            "models": [{"id": "fake-model"}],
        }
        _ = (folder / "models.json").write_bytes(dumps({"providers": {"live": live}}))

    def installs(self, tree: Directory) -> tuple[tuple[str, ...], ...]:
        """Install the one package that holds every plugin. Pi has no marketplace."""
        found = holders(tree.path, ".pi", "marketplace.json")
        if len(found) != 1:
            raise Rejected("INVALID_SHAPE", f"{tree.path}/.pi holds {len(found)} marketplaces")
        return (("install", str(tree.path / ".pi" / found[0])),)

    def trust(self, bench: Bench) -> None:
        """A session runs the extensions of each installed package."""

    def session(self, prompt: str) -> tuple[str, ...]:
        # `-na` ignores the files of the project, so Pi asks for no trust in the directory.
        model = ("--provider", "live", "--model", "live/fake-model")
        # Only the text mode exits with 1 when the last answer of the model fails.
        return ("--offline", "-na", *model, "-p", prompt)


@overload
def driver_of(host: LiveHost) -> Driver[LiveHost]: ...
@overload
def driver_of(host: RunHost) -> Driver[RunHost]: ...
def driver_of(host: RunHost) -> Driver[RunHost]:
    match host:
        case LiveHost.CLAUDE:
            return Claude()
        case LiveHost.CODEX:
            return Codex()
        case LiveHost.COPILOT:
            return Copilot()
        case UnrecordedHost.PI:
            return Pi()
