"""What each live host needs for a session with a fake provider and without an account."""

from __future__ import annotations

import json
import subprocess
from contextlib import suppress
from dataclasses import dataclass
from threading import Timer
from typing import TYPE_CHECKING, Self

from xchg.jsonvalue import array, load, obj, text
from xchglive.driver import Failed, Stopped, end
from xchglive.observation import LiveHost
from xchglive.provider import KEY, Dialect

if TYPE_CHECKING:
    from pathlib import Path

    from xchg.jsonvalue import JsonObject
    from xchglive.driver import Bench, Driver


@dataclass(frozen=True, slots=True)
class Claude:
    """`claude -p` against `ANTHROPIC_BASE_URL`. An installed plugin needs no more trust."""

    host: LiveHost = LiveHost.CLAUDE
    dialect: Dialect = Dialect.MESSAGES
    install_verb: str = "install"
    account_marks: tuple[str, ...] = ("Please run /login",)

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

    def trust(self, bench: Bench) -> None:
        """A session without a terminal runs the hooks of each installed plugin."""

    def session(self, prompt: str) -> tuple[str, ...]:
        return ("-p", prompt, "--allowedTools", Dialect.MESSAGES.shell)


@dataclass(frozen=True, slots=True)
class Codex:
    """`codex exec` against a model provider of `config.toml`, after its app server trusts."""

    host: LiveHost = LiveHost.CODEX
    dialect: Dialect = Dialect.RESPONSES
    install_verb: str = "add"
    account_marks: tuple[str, ...] = ("Run `codex login`",)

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

    def trust(self, bench: Bench) -> None:
        """Codex runs no hook of a plugin, and says nothing, until the user trusts its hash.

        The app server is the interface that an editor uses for this. It lists each hook with
        its current hash, and it stores the hash that the client sends back.
        """
        with _AppServer(bench) as server:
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
        if self._process.stdin is None or self._process.stdout is None:
            raise Stopped(Failed("codex app-server", "it has no standard input or output"))
        self._input, self._output = self._process.stdin, self._process.stdout
        self._limit = Timer(bench.seconds, end, (self._process,))

    def __enter__(self) -> Self:
        self._limit.start()
        client: JsonObject = {"name": "xchg-live", "title": "xchg live", "version": "0"}
        _ = self.call(
            "initialize", {"clientInfo": client, "capabilities": {"experimentalApi": True}}
        )
        self._send({"method": "initialized"})
        return self

    def __exit__(self, *_: object) -> None:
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
        for line in self._output:
            message = obj(load(line, method), method)
            if message.get("id") == self._calls and "method" not in message:
                if "error" in message:
                    raise Stopped(Failed(f"codex app-server {method}", str(message["error"])))
                return obj(message.get("result"), method)
        raise Stopped(Failed(f"codex app-server {method}", "the server ended without an answer"))

    def _send(self, message: JsonObject) -> None:
        """A server that the limit killed is a closed pipe here, and `call` reports it."""
        with suppress(BrokenPipeError):
            _ = self._input.write(json.dumps(message).encode() + b"\n")
            self._input.flush()


@dataclass(frozen=True, slots=True)
class Copilot:
    """`copilot -p` against a custom provider. An installed plugin needs no more trust."""

    host: LiveHost = LiveHost.COPILOT
    dialect: Dialect = Dialect.CHAT_COMPLETIONS
    install_verb: str = "install"
    account_marks: tuple[str, ...] = ("To authenticate, you can use",)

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

    def trust(self, bench: Bench) -> None:
        """A session without a terminal runs the hooks of each installed plugin."""

    def session(self, prompt: str) -> tuple[str, ...]:
        return ("-p", prompt, "--allow-all-tools", "--no-ask-user")


def driver_of(host: LiveHost) -> Driver:
    match host:
        case LiveHost.CLAUDE:
            return Claude()
        case LiveHost.CODEX:
            return Codex()
        case LiveHost.COPILOT:
            return Copilot()
