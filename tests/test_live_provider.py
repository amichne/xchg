"""The fake model provider: what it reads, when it asks for a tool, and how it frames an answer."""

from __future__ import annotations

import urllib.error
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from xchg.hostrecord import Provider
from xchg.jsonvalue import JsonObject, Rejected, array, dumps, load, obj
from xchglive.livecase import FileWrite, ShellCall, TextAnswer
from xchglive.provider import (
    KEY,
    Answered,
    Called,
    CallShell,
    CallWriter,
    FakeProvider,
    NoResult,
    NotCalled,
    Progress,
    Request,
    Say,
    ToolResult,
    Writer,
    frame,
    parse_request,
    path_of,
    shell_of,
    turn,
    writers_of,
)

if TYPE_CHECKING:
    from xchg.jsonvalue import Json
    from xchglive.livecase import Session

SHELL = ShellCall("true")
WORK = Path("/work")
REQUESTS: dict[Provider, tuple[JsonObject, JsonObject]] = {
    Provider.RESPONSES: (
        {"model": "m", "tools": [{"type": "function", "name": "exec_command"}], "input": []},
        {"type": "function_call_output", "call_id": "call_0", "output": "ok"},
    ),
    Provider.CHAT_COMPLETIONS: (
        {
            "model": "m",
            "tools": [{"type": "function", "function": {"name": "bash"}}],
            "messages": [],
        },
        {"role": "tool", "tool_call_id": "call_0", "content": "ok"},
    ),
    Provider.MESSAGES: (
        {"model": "m", "tools": [{"name": "Bash"}], "messages": []},
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "call_0", "content": "ok"}],
        },
    ),
}


def first(dialect: Provider) -> bytes:
    return dumps(REQUESTS[dialect][0])


def second(dialect: Provider) -> bytes:
    body, result = REQUESTS[dialect]
    items = "input" if dialect is Provider.RESPONSES else "messages"
    return dumps({**body, items: [result]})


def events(stream: bytes) -> list[Json]:
    """Read server-sent events back. Each has at most an `event` line and one `data` line."""
    blocks = stream.decode().removesuffix("\n\n").split("\n\n")
    data = [block.rpartition("data: ")[2] for block in blocks]
    return [load(item.encode(), "event") for item in data if item != "[DONE]"]


@pytest.mark.parametrize("dialect", Provider)
def test_a_request_states_its_shell_tool_and_whether_it_has_a_result(dialect: Provider) -> None:
    assert parse_request(dialect, first(dialect)) == Request(
        "m", frozenset({shell_of(dialect)}), NoResult()
    )
    assert parse_request(dialect, second(dialect)) == Request(
        "m", frozenset({shell_of(dialect)}), ToolResult("ok")
    )


@pytest.mark.parametrize("dialect", Provider)
def test_a_request_without_a_model_rejects(dialect: Provider) -> None:
    with pytest.raises(Rejected):
        _ = parse_request(dialect, b"{}")


@pytest.mark.parametrize("dialect", Provider)
def test_a_tool_call_comes_once_and_only_when_the_host_offers_the_tool(dialect: Provider) -> None:
    shell = shell_of(dialect)
    for writer in writers_of(dialect):
        for session, tool, other, call in (
            (SHELL, shell, writer.value, CallShell("true")),
            (FileWrite(), writer.value, shell, CallWriter(writer, "/work/written.txt")),
        ):
            both = frozenset({tool, other})
            assert turn(dialect, session, WORK, Request("m", both, NoResult())) == call
            for request in (
                Request("m", both, ToolResult("")),
                Request("m", frozenset({other}), NoResult()),
            ):
                assert turn(dialect, session, WORK, request) == Say("done")
            assert turn(dialect, TextAnswer(), WORK, Request("m", both, NoResult())) == Say("done")


def test_each_tool_that_makes_a_file_has_one_provider() -> None:
    found = [writer for dialect in Provider for writer in writers_of(dialect)]
    assert sorted(found) == sorted(Writer)


def test_the_responses_stream_ends_with_the_completed_response() -> None:
    last = obj(events(frame(Provider.RESPONSES, "m", CallShell("true")))[-1], "event")
    assert last["type"] == "response.completed"
    item = obj(array(obj(last["response"], "response")["output"], "output")[0], "item")
    assert (item["name"], item["arguments"]) == ("exec_command", '{"cmd": "true"}')


def test_the_chat_stream_ends_with_the_reason_and_the_done_mark() -> None:
    stream = frame(Provider.CHAT_COMPLETIONS, "m", CallShell("true"))
    assert stream.endswith(b"data: [DONE]\n\n")
    choices = [obj(array(obj(e, "e")["choices"], "c")[0], "c") for e in events(stream)]
    assert [choice["finish_reason"] for choice in choices] == [None, "tool_calls"]
    call = obj(array(obj(choices[0]["delta"], "delta")["tool_calls"], "calls")[0], "call")
    assert obj(call["function"], "f")["name"] == "bash"


def test_the_messages_stream_opens_and_closes_one_block() -> None:
    found = [obj(e, "event") for e in events(frame(Provider.MESSAGES, "m", CallShell("true")))]
    assert [event["type"] for event in found] == [
        "message_start",
        "content_block_start",
        "content_block_delta",
        "content_block_stop",
        "message_delta",
        "message_stop",
    ]
    assert obj(found[1]["content_block"], "block")["name"] == "Bash"
    assert obj(found[2]["delta"], "delta")["partial_json"] == '{"command": "true"}'
    assert obj(found[4]["delta"], "delta")["stop_reason"] == "tool_use"


def test_each_stream_makes_the_file_with_the_tool_of_its_host() -> None:
    """Codex takes the patch as plain text, and the others take JSON."""
    path = "/work/written.txt"
    stream = frame(Provider.RESPONSES, "m", CallWriter(Writer.CODEX, path))
    last = obj(events(stream)[-1], "event")
    item = obj(array(obj(last["response"], "response")["output"], "output")[0], "item")
    assert (item["type"], item["name"]) == ("custom_tool_call", "apply_patch")
    assert item["input"] == f"*** Begin Patch\n*** Add File: {path}\n+done\n*** End Patch\n"
    for tool, field in ((Writer.COPILOT, "file_text"), (Writer.PI, "content")):
        stream = frame(Provider.CHAT_COMPLETIONS, "m", CallWriter(tool, path))
        chunk = obj(events(stream)[0], "chunk")
        delta = obj(obj(array(chunk["choices"], "choices")[0], "choice")["delta"], "delta")
        function = obj(obj(array(delta["tool_calls"], "calls")[0], "call")["function"], "function")
        assert function == {
            "name": tool.value,
            "arguments": f'{{"path": "{path}", "{field}": "done"}}',
        }
    stream = frame(Provider.MESSAGES, "m", CallWriter(Writer.CLAUDE, path))
    found = [obj(event, "event") for event in events(stream)]
    assert obj(found[1]["content_block"], "block")["name"] == "Write"
    assert obj(found[2]["delta"], "delta")["partial_json"] == (
        f'{{"file_path": "{path}", "content": "done"}}'
    )


def test_the_result_of_a_plain_text_tool_of_codex_is_a_result() -> None:
    result: JsonObject = {"type": "custom_tool_call_output", "call_id": "call_0", "output": "ok"}
    body: JsonObject = {"model": "m", "tools": [], "input": [result]}
    assert parse_request(Provider.RESPONSES, dumps(body)).result == ToolResult("ok")


@pytest.mark.parametrize("dialect", Provider)
def test_a_text_answer_holds_the_text(dialect: Provider) -> None:
    assert b'"done"' in frame(dialect, "m", Say("done"))


def post(provider: FakeProvider, body: bytes, key: str = KEY) -> int:
    return send(
        provider, "POST", path_of(provider.dialect), {"Authorization": f"Bearer {key}"}, body
    )


def send(
    provider: FakeProvider,
    method: str,
    path: str,
    headers: dict[str, str],
    body: bytes | None = None,
) -> int:
    request = urllib.request.Request(  # noqa: S310 - the address is the fake on this machine.
        provider.origin + path, data=body, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as reply:  # noqa: S310 - as above.
            return reply.status
    except urllib.error.HTTPError as error:
        error.close()
        return error.code


@pytest.mark.parametrize("session", [SHELL, FileWrite()], ids=["shell", "file"])
@pytest.mark.parametrize("dialect", Provider)
def test_a_script_is_finished_when_the_host_sends_the_result_of_the_tool(
    dialect: Provider, session: Session
) -> None:
    with FakeProvider(dialect, session, WORK) as provider:
        assert post(provider, first(dialect)) == 200
        assert provider.progress() is Progress.STARTED
        assert post(provider, second(dialect)) == 200
        assert provider.progress() is Progress.FINISHED


@pytest.mark.parametrize("dialect", Provider)
def test_the_fake_knows_whether_it_called_the_tool_and_what_came_back(dialect: Provider) -> None:
    with FakeProvider(dialect, SHELL, WORK) as provider:
        without_tools = {k: v for k, v in REQUESTS[dialect][0].items() if k != "tools"}
        assert post(provider, dumps(without_tools)) == 200
        assert provider.progress() is Progress.STARTED
        assert provider.call() == NotCalled()
        assert post(provider, first(dialect)) == 200
        assert provider.call() == Called()
        assert post(provider, second(dialect)) == 200
        assert provider.call() == Answered("ok")
        assert post(provider, first(dialect)) == 200
        assert provider.call() == Answered("ok")


@pytest.mark.parametrize(
    ("value", "said"),
    [
        ([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}], "ab"),
        ([{"type": "image"}], '[{"type": "image"}]'),
        ("", ""),
    ],
)
def test_a_result_in_blocks_is_their_text_and_another_shape_stays_visible(
    value: Json, said: str
) -> None:
    body, _ = REQUESTS[Provider.MESSAGES]
    block: JsonObject = {"type": "tool_result", "content": value}
    data = dumps({**body, "messages": [{"role": "user", "content": [block]}]})
    assert parse_request(Provider.MESSAGES, data).result == ToolResult(said)


def test_a_script_of_one_text_is_finished_after_one_answer() -> None:
    with FakeProvider(Provider.MESSAGES, TextAnswer(), WORK) as provider:
        assert provider.progress() is Progress.NOT_ASKED
        assert post(provider, first(Provider.MESSAGES)) == 200
        assert provider.progress() is Progress.FINISHED


def test_a_key_that_the_driver_did_not_make_up_ends_the_script() -> None:
    with FakeProvider(Provider.MESSAGES, TextAnswer(), WORK) as provider:
        assert post(provider, first(Provider.MESSAGES), key="another") == 401
        assert post(provider, first(Provider.MESSAGES)) == 200
        assert provider.progress() is Progress.FOREIGN_KEY


def test_a_request_that_the_fake_cannot_read_gets_an_error() -> None:
    with FakeProvider(Provider.MESSAGES, TextAnswer(), WORK) as provider:
        assert post(provider, b"not json") == 400
        assert provider.progress() is Progress.NOT_ASKED


METHODS = ("GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS", "ANYTHING")


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer another"},
        {"Authorization": "Basic another"},
        {"x-api-key": "another"},
        {"x-api-key": KEY, "Authorization": "Bearer another"},
        {"Cookie": "session=another", "x-api-key": KEY},
        {},
    ],
    ids=["bearer", "basic", "x-api-key", "both", "cookie", "no key"],
)
@pytest.mark.parametrize("dialect", Provider)
def test_every_method_on_every_path_needs_the_made_up_key(
    dialect: Provider, headers: dict[str, str], method: str
) -> None:
    with FakeProvider(dialect, TextAnswer(), WORK) as provider:
        assert post(provider, first(dialect)) == 200
        assert send(provider, method, "/v1/some/other/page", headers) == 401
        assert provider.progress() is Progress.FOREIGN_KEY


def test_the_made_up_key_on_another_page_leaves_the_script_alone() -> None:
    with FakeProvider(Provider.MESSAGES, TextAnswer(), WORK) as provider:
        assert send(provider, "GET", "/v1/models", {"x-api-key": KEY}) == 404
        assert send(provider, "POST", "/v1/messages/count_tokens", {"x-api-key": KEY}, b"{}") == 404
        assert provider.progress() is Progress.NOT_ASKED
