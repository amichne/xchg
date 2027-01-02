"""A scripted model provider on this machine. It speaks the protocol of each host.

It keeps no conversation. Whether the host already has the result of the tool call is in the
request, so the same request always gets the same answer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum, StrEnum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from typing import TYPE_CHECKING, Self, override

from xchg.hostrecord import Provider
from xchg.jsonvalue import Rejected, array, load, obj, text
from xchglive.livecase import WRITTEN_FILE, FileWrite, ShellCall, TextAnswer

if TYPE_CHECKING:
    from email.message import Message
    from pathlib import Path
    from types import TracebackType

    from xchg.jsonvalue import Json, JsonObject
    from xchglive.livecase import Session

KEY = "sk-xchg-live-made-up"
"""The only key that a host gets. A request with another one means that a real one leaked in."""
MODEL_TEXT = "done"
_CALL = "call_0"


def path_of(provider: Provider) -> str:
    match provider:
        case Provider.RESPONSES:
            return "/v1/responses"
        case Provider.CHAT_COMPLETIONS:
            return "/v1/chat/completions"
        case Provider.MESSAGES:
            return "/v1/messages"


def shell_of(provider: Provider) -> str:
    """The name of the shell tool of the host that speaks to this provider."""
    match provider:
        case Provider.RESPONSES:
            return "exec_command"
        case Provider.CHAT_COMPLETIONS:
            return "bash"
        case Provider.MESSAGES:
            return "Bash"


class Writer(StrEnum):
    """The tool of each host that makes a file."""

    CLAUDE = "Write"
    CODEX = "apply_patch"
    COPILOT = "create"
    PI = "write"


def writers_of(provider: Provider) -> tuple[Writer, ...]:
    """The tools of the hosts that speak to this provider. A host offers only its own."""
    match provider:
        case Provider.RESPONSES:
            return (Writer.CODEX,)
        case Provider.CHAT_COMPLETIONS:
            return (Writer.COPILOT, Writer.PI)
        case Provider.MESSAGES:
            return (Writer.CLAUDE,)


def _write(call: CallWriter) -> str:
    """What the model sends to the tool: a patch as plain text, or an object as JSON."""
    match call.tool:
        case Writer.CLAUDE:
            return json.dumps({"file_path": call.path, "content": MODEL_TEXT})
        case Writer.CODEX:
            return f"*** Begin Patch\n*** Add File: {call.path}\n+{MODEL_TEXT}\n*** End Patch\n"
        case Writer.COPILOT:
            return json.dumps({"path": call.path, "file_text": MODEL_TEXT})
        case Writer.PI:
            return json.dumps({"path": call.path, "content": MODEL_TEXT})


def _shell_arguments(provider: Provider, command: str) -> JsonObject:
    match provider:
        case Provider.RESPONSES:
            return {"cmd": command}
        case Provider.CHAT_COMPLETIONS:
            return {"command": command, "description": "Run the scripted command"}
        case Provider.MESSAGES:
            return {"command": command}


@dataclass(frozen=True, slots=True)
class NoResult:
    """The request has no result of an earlier tool call."""


@dataclass(frozen=True, slots=True)
class ToolResult:
    """The host sends what it says about an earlier tool call, also when the tool did not run."""

    said: str


@dataclass(frozen=True, slots=True)
class Request:
    model: str
    offers: frozenset[str]
    """The names of the tools that the model may call."""
    result: NoResult | ToolResult


@dataclass(frozen=True, slots=True)
class Say:
    text: str


@dataclass(frozen=True, slots=True)
class CallShell:
    command: str


@dataclass(frozen=True, slots=True)
class CallWriter:
    tool: Writer
    path: str


type Turn = Say | CallShell | CallWriter


_OUTPUTS = ("function_call_output", "custom_tool_call_output")
"""Codex sends the second one for a tool that takes plain text, as `apply_patch`."""


def parse_request(dialect: Provider, data: bytes) -> Request:
    raw = obj(load(data, "model request"), "model request")
    tools = [obj(tool, "tools[]") for tool in array(raw.get("tools", []), "tools")]
    match dialect:
        case Provider.RESPONSES:
            offered = [tool.get("name") for tool in tools]
            items = [obj(item, "input[]") for item in array(raw.get("input"), "input")]
            results = [i.get("output") for i in items if i.get("type") in _OUTPUTS]
        case Provider.CHAT_COMPLETIONS:
            offered = [obj(tool.get("function", {}), "function").get("name") for tool in tools]
            results = [m.get("content") for m in _messages(raw) if m.get("role") == "tool"]
        case Provider.MESSAGES:
            offered = [tool.get("name") for tool in tools]
            results = [
                block.get("content")
                for message in _messages(raw)
                for block in _blocks(message.get("content"))
                if isinstance(block, dict) and block.get("type") == "tool_result"
            ]
    result = ToolResult(_said(results[0])) if results else NoResult()
    offers = frozenset(name for name in offered if isinstance(name, str))
    return Request(text(raw.get("model"), "model"), offers, result)


def _said(content: Json) -> str:
    """The text of a result: a string, or blocks. Another shape stays as it is, for a reader."""
    if isinstance(content, str):
        return content
    texts = [block.get("text") for block in _blocks(content) if isinstance(block, dict)]
    if texts and all(isinstance(each, str) for each in texts):
        return "".join(str(each) for each in texts)
    return json.dumps(content)


def _messages(raw: JsonObject) -> list[JsonObject]:
    return [obj(item, "messages[]") for item in array(raw.get("messages"), "messages")]


def _blocks(content: Json) -> list[Json]:
    """Anthropic allows a plain string in place of a list of blocks."""
    return content if isinstance(content, list) else []


def turn(dialect: Provider, session: Session, work: Path, request: Request) -> Turn:
    """Ask for the tool until its result is there. A side request without tools gets the text."""
    waits = request.result == NoResult()
    writer = next((tool for tool in writers_of(dialect) if tool in request.offers), None)
    match session:
        case ShellCall(command) if waits and shell_of(dialect) in request.offers:
            return CallShell(command)
        case FileWrite() if waits and writer is not None:
            return CallWriter(writer, str(work / WRITTEN_FILE))
        case ShellCall() | FileWrite() | TextAnswer():
            return Say(MODEL_TEXT)


def frame(dialect: Provider, model: str, answer: Turn) -> bytes:
    """One complete answer as a stream of server-sent events."""
    match dialect:
        case Provider.RESPONSES:
            return _typed(_responses(answer))
        case Provider.CHAT_COMPLETIONS:
            chunks = _chat(model, answer)
            return b"".join(f"data: {json.dumps(c)}\n\n".encode() for c in chunks) + (
                b"data: [DONE]\n\n"
            )
        case Provider.MESSAGES:
            return _typed(_anthropic(model, answer))


def _typed(events: list[JsonObject]) -> bytes:
    return b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events)


def _arguments(dialect: Provider, command: str) -> str:
    return json.dumps(_shell_arguments(dialect, command))


def _responses(answer: Turn) -> list[JsonObject]:
    item: JsonObject
    match answer:
        case Say(said):
            content: JsonObject = {"type": "output_text", "text": said, "annotations": []}
            item = {
                "type": "message",
                "id": "msg_0",
                "role": "assistant",
                "status": "completed",
                "content": [content],
            }
        case CallShell(command):
            item = {
                "type": "function_call",
                "id": "fc_0",
                "call_id": _CALL,
                "name": shell_of(Provider.RESPONSES),
                "arguments": _arguments(Provider.RESPONSES, command),
                "status": "completed",
            }
        case CallWriter(tool):
            item = {
                "type": "custom_tool_call",
                "id": "ctc_0",
                "call_id": _CALL,
                "name": tool,
                "input": _write(answer),
                "status": "completed",
            }
    opened: JsonObject = {
        "id": "resp_0",
        "object": "response",
        "status": "in_progress",
        "output": [],
    }
    usage: JsonObject = {
        "input_tokens": 1,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens": 1,
        "output_tokens_details": {"reasoning_tokens": 0},
        "total_tokens": 2,
    }
    completed: JsonObject = {**opened, "status": "completed", "output": [item], "usage": usage}
    return [
        {"type": "response.created", "response": opened},
        {"type": "response.output_item.added", "output_index": 0, "item": item},
        {"type": "response.output_item.done", "output_index": 0, "item": item},
        {"type": "response.completed", "response": completed},
    ]


def _chat_call(name: str, arguments: str) -> JsonObject:
    function: JsonObject = {"name": name, "arguments": arguments}
    call: JsonObject = {"index": 0, "id": _CALL, "type": "function", "function": function}
    return {"role": "assistant", "content": None, "tool_calls": [call]}


def _chat(model: str, answer: Turn) -> list[JsonObject]:
    delta: JsonObject
    match answer:
        case Say(said):
            delta = {"role": "assistant", "content": said}
            reason = "stop"
        case CallShell(command):
            dialect = Provider.CHAT_COMPLETIONS
            delta = _chat_call(shell_of(dialect), _arguments(dialect, command))
            reason = "tool_calls"
        case CallWriter(tool):
            delta = _chat_call(tool, _write(answer))
            reason = "tool_calls"
    head: JsonObject = {
        "id": "chatcmpl-0",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": model,
    }
    usage: JsonObject = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
    return [
        {**head, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
        {**head, "choices": [{"index": 0, "delta": {}, "finish_reason": reason}], "usage": usage},
    ]


def _anthropic(model: str, answer: Turn) -> list[JsonObject]:
    block: JsonObject
    delta: JsonObject
    match answer:
        case Say(said):
            block = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": said}
            reason = "end_turn"
        case CallShell(command):
            dialect = Provider.MESSAGES
            block = {"type": "tool_use", "id": "toolu_0", "name": shell_of(dialect), "input": {}}
            delta = {
                "type": "input_json_delta",
                "partial_json": _arguments(dialect, command),
            }
            reason = "tool_use"
        case CallWriter(tool):
            block = {"type": "tool_use", "id": "toolu_0", "name": tool, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": _write(answer)}
            reason = "tool_use"
    message: JsonObject = {
        "id": "msg_0",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    return [
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": block},
        {"type": "content_block_delta", "index": 0, "delta": delta},
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": reason, "stop_sequence": None},
            "usage": {"output_tokens": 1},
        },
        {"type": "message_stop"},
    ]


class Progress(Enum):
    """How far a host went through the script."""

    NOT_ASKED = "the host sent no request that the fake provider can read"
    STARTED = "the host never sent the result of the scripted tool call"
    FINISHED = "finished"
    FOREIGN_KEY = "the host sent a request with another key than the made-up one, or with none"


@dataclass(frozen=True, slots=True)
class NotCalled:
    """No answer of the fake model held the tool call."""

    @override
    def __str__(self) -> str:
        return "the model did not call the tool"


@dataclass(frozen=True, slots=True)
class Called:
    """The host got the tool call, and it never sent a result."""

    @override
    def __str__(self) -> str:
        return "the host sent the model no result"


@dataclass(frozen=True, slots=True)
class Answered:
    """The host sent this as the first result of the tool call."""

    said: str

    @override
    def __str__(self) -> str:
        return f"the host told the model {self.said!r}"


type Call = NotCalled | Called | Answered
"""What became of the scripted tool call, as the provider sees it."""


@dataclass(frozen=True, slots=True)
class Reply:
    status: int
    kind: str
    body: bytes


def _error(status: int, message: str) -> Reply:
    body = json.dumps({"error": {"message": message}}).encode()
    return Reply(status, "application/json", body)


NO_PAGE = _error(404, "no such page")
NOT_THE_KEY = _error(401, "not the made-up key")
_CREDENTIALS = ("Authorization", "Proxy-Authorization", "x-api-key", "api-key", "Cookie")
"""The headers that can carry a credential. Together they must hold the made-up key, and only it."""


def _only_the_key(headers: Message) -> bool:
    found = {
        value.removeprefix("Bearer ")
        for name in _CREDENTIALS
        for value in headers.get_all(name, [])
    }
    return found == {KEY}


class FakeProvider:
    """The server of one session, as a context manager."""

    def __init__(self, dialect: Provider, session: Session, work: Path) -> None:
        self.dialect = dialect
        self.session = session
        self.work = work
        self._lock = Lock()
        self._progress = Progress.NOT_ASKED
        self._call: Call = NotCalled()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(self))
        self._thread = Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05})

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}"

    def progress(self) -> Progress:
        with self._lock:
            return self._progress

    def call(self) -> Call:
        with self._lock:
            return self._call

    def _follow(self, request: Request, answer: Turn) -> None:
        with self._lock:
            match self._call, answer, request.result:
                case NotCalled(), CallShell() | CallWriter(), _:
                    self._call = Called()
                case Called(), _, ToolResult(said):
                    self._call = Answered(said)
                case (NotCalled(), Say(), _) | (Called(), _, NoResult()) | (Answered(), _, _):
                    pass

    def reach(self, progress: Progress) -> None:
        """Nothing follows a foreign key, and no later side request undoes a finished script."""
        with self._lock:
            if self._progress not in (Progress.FOREIGN_KEY, progress) and (
                self._progress is not Progress.FINISHED or progress is Progress.FOREIGN_KEY
            ):
                self._progress = progress

    def reply(self, path: str, data: bytes) -> Reply:
        """Answer a POST that carries the made-up key. `_handler` lets no other one through."""
        if path.partition("?")[0] != path_of(self.dialect):
            return NO_PAGE
        try:
            request = parse_request(self.dialect, data)
        except Rejected as error:
            return _error(400, error.message)
        match self.session:
            case ShellCall() | FileWrite() if request.result == NoResult():
                self.reach(Progress.STARTED)
            case ShellCall() | FileWrite() | TextAnswer():
                self.reach(Progress.FINISHED)
        answer = turn(self.dialect, self.session, self.work, request)
        self._follow(request, answer)
        body = frame(self.dialect, request.model, answer)
        return Reply(200, "text/event-stream", body)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()


def _handler(provider: FakeProvider) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        @override
        def log_message(self, format: str, *args: object) -> None:
            """Print nothing: the outcome of the run states what matters."""

        @override
        def parse_request(self) -> bool:
            """Check the key of each request here, before its method or its path chooses a page."""
            if not super().parse_request():
                return False
            self._data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if _only_the_key(self.headers):
                return True
            provider.reach(Progress.FOREIGN_KEY)
            self._send(NOT_THE_KEY)
            return False

        def do_GET(self) -> None:
            self._send(NO_PAGE)

        def do_HEAD(self) -> None:
            self._send(Reply(NO_PAGE.status, NO_PAGE.kind, b""))

        def do_POST(self) -> None:
            self._send(provider.reply(self.path, self._data))

        def _send(self, reply: Reply) -> None:
            self.send_response(reply.status)
            self.send_header("Content-Type", reply.kind)
            self.send_header("Content-Length", str(len(reply.body)))
            self.end_headers()
            _ = self.wfile.write(reply.body)

    return Handler
