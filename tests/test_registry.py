"""The one request to the npm registry. Each connection here goes to a server on this machine.

Where a real connection has to run out of time, a stall of this machine for a second changes no result.
"""

from __future__ import annotations

import os
import shutil
import socket
import ssl
import subprocess
import time
from contextlib import contextmanager
from itertools import chain, repeat
from threading import Event, Thread
from typing import TYPE_CHECKING, Never

import pytest

from xchglive.registry import (
    LIMITS,
    BrokenOff,
    Fetched,
    HttpStatus,
    Insecure,
    Limits,
    NoTls,
    Phase,
    Server,
    TimedOut,
    TooLarge,
    Unreachable,
    get,
    npm_registry,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

PACKAGE = "@openai/codex"
LOCAL = "127.0.0.1"
ROOMY = Limits(size=8, wait=5, total=5)
OK = b"HTTP/1.1 200 OK\r\n"
CHUNKED = OK + b"Transfer-Encoding: chunked\r\n\r\n"
STEP = 0.1
"""The seconds between two parts of an answer."""


class Peer:
    """Answers one connection with `parts`, then sees the client close it."""

    def __init__(
        self, parts: Iterable[bytes], tls: ssl.SSLContext | NoTls, *, silent: bool
    ) -> None:
        self._parts = parts
        self._tls = tls
        self._silent = silent
        self._listener = socket.create_server((LOCAL, 0))
        self.port: int = self._listener.getsockname()[1]
        self.request = b""
        self.sent = 0
        self.left = Event()
        """The client closed the connection."""
        self._thread = Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        peer, _ = self._listener.accept()
        peer.settimeout(10)
        with peer:
            try:
                if isinstance(self._tls, ssl.SSLContext):
                    with self._tls.wrap_socket(peer, server_side=True) as secure:
                        self._answer(secure)
                else:
                    self._answer(peer)
            except TimeoutError:
                return
            except OSError:
                self.left.set()

    def _answer(self, peer: socket.socket) -> None:
        self.request = peer.recv(65536)
        for at, part in enumerate(self._parts):
            time.sleep(STEP if at else 0)
            peer.sendall(part)
            self.sent += 1
        if not self._silent:
            peer.shutdown(socket.SHUT_WR)
        while peer.recv(65536):
            pass
        self.left.set()

    def close(self) -> None:
        self._thread.join(10)
        self._listener.close()


@contextmanager
def serving(
    *parts: bytes,
    endless: Iterable[bytes] = (),
    silent: bool = False,
    tls: ssl.SSLContext | NoTls | None = None,
) -> Iterator[Peer]:
    """Each test also shows that the client closes its connection, whatever came of it."""
    peer = Peer(chain(parts, endless), tls or NoTls(), silent=silent)
    try:
        yield peer
        assert peer.left.wait(10)
    finally:
        peer.close()


def at(peer: Peer) -> Server:
    return Server(LOCAL, peer.port, NoTls())


def test_a_request_holds_no_credential_and_no_contact(monkeypatch: pytest.MonkeyPatch) -> None:
    """These are all of its lines."""
    monkeypatch.setenv("NPM_TOKEN", "secret")
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@127.0.0.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://user:secret@127.0.0.1:9")
    with serving(OK + b"Content-Length: 2\r\n\r\n{}") as peer:
        assert get(at(peer), PACKAGE, ROOMY) == Fetched(b"{}")
    assert peer.request.decode().split("\r\n") == [
        "GET /@openai/codex HTTP/1.1",
        "Host: 127.0.0.1",
        "Accept: application/json",
        "Accept-Encoding: identity",
        "User-Agent: xchg-drift",
        "Connection: close",
        "",
        "",
    ]


def test_the_registry_is_asked_over_tls_that_checks_the_certificate() -> None:
    server = npm_registry()
    assert (server.host, server.port) == ("registry.npmjs.org", 443)
    assert isinstance(server.tls, ssl.SSLContext)
    assert server.tls.verify_mode is ssl.CERT_REQUIRED
    assert server.tls.check_hostname is True


@pytest.fixture
def certificate(tmp_path: Path) -> Path:
    """A new key with a certificate for `127.0.0.1` that it signs itself, in one file."""
    openssl = shutil.which("openssl")
    if openssl is None:
        assert "CI" not in os.environ, "CI must run this test"
        pytest.skip("openssl is not on PATH, so nothing makes the certificate")
    key, signed, both = (tmp_path / name for name in ("key.pem", "signed.pem", "both.pem"))
    subject = ["-subj", "/CN=test", "-addext", f"subjectAltName=IP:{LOCAL}"]
    new = ["req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
    _ = subprocess.run(
        [openssl, *new, *subject, "-days", "2", "-keyout", str(key), "-out", str(signed)],
        check=True,
        capture_output=True,
    )
    _ = both.write_bytes(key.read_bytes() + signed.read_bytes())
    return both


def test_only_a_certificate_that_is_trusted_for_the_name_gets_the_request(
    certificate: Path,
) -> None:
    """The same server answers once its certificate is trusted, so that alone was the cause."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate)
    production = npm_registry().tls
    trusting = ssl.create_default_context(cafile=str(certificate))
    answer = OK + b"Content-Length: 2\r\n\r\n{}"
    with serving(answer, tls=context) as peer:
        found = get(Server(LOCAL, peer.port, production), PACKAGE, ROOMY)
    assert isinstance(found, Insecure)
    assert "self-signed certificate" in found.cause
    assert peer.request == b""
    with serving(answer, tls=context) as peer:
        found = get(Server("localhost", peer.port, trusting), PACKAGE, ROOMY)
    assert isinstance(found, Insecure)
    assert "localhost" in found.cause
    assert peer.request == b""
    with serving(answer, tls=context) as peer:
        assert get(Server(LOCAL, peer.port, trusting), PACKAGE, ROOMY) == Fetched(b"{}")


@pytest.mark.parametrize("status", [302, 404, 503])
def test_another_status_is_a_failure_and_no_redirect_is_followed(status: int) -> None:
    head = f"HTTP/1.1 {status} X\r\nLocation: http://127.0.0.1:9/\r\nContent-Length: 0\r\n\r\n"
    with serving(head.encode()) as peer:
        assert get(at(peer), PACKAGE, ROOMY) == HttpStatus(status)


@pytest.mark.parametrize(
    "answer",
    [
        OK + b"Content-Length: 9\r\n\r\n123456789",
        OK + b"\r\n123456789",
        CHUNKED + b"9\r\n123456789\r\n0\r\n\r\n",
    ],
)
def test_a_document_over_the_cap_is_too_large(answer: bytes) -> None:
    with serving(answer) as peer:
        assert get(at(peer), PACKAGE, ROOMY) == TooLarge(8)


@pytest.mark.parametrize(
    "answer",
    [
        OK + b"Content-Length: 8\r\n\r\n12345678",
        b"HTTP/1.1 100 Continue\r\n\r\n" + CHUNKED + b"8\r\n12345678\r\n0\r\na: b\r\n\r\n",
    ],
)
def test_a_document_of_the_size_of_the_cap_is_whole(answer: bytes) -> None:
    with serving(answer) as peer:
        assert get(at(peer), PACKAGE, ROOMY) == Fetched(b"12345678")


@pytest.mark.parametrize(
    "answer",
    [OK + b"Content-Length: 5\r\n\r\n123", CHUNKED + b"5\r\n123", b"no status line\r\n\r\n"],
)
def test_an_answer_that_stops_early_is_no_document(answer: bytes) -> None:
    with serving(answer) as peer:
        assert isinstance(get(at(peer), PACKAGE, ROOMY), BrokenOff)


@pytest.mark.parametrize(
    ("parts", "phase"),
    [((), Phase.HEAD), ((OK + b"Content-Length: 5\r\n\r\n1",), Phase.BODY)],
)
def test_one_wait_has_its_own_limit(parts: tuple[bytes, ...], phase: Phase) -> None:
    limits = Limits(size=8, wait=1.2, total=60)
    with serving(*parts, silent=True) as peer:
        assert get(at(peer), PACKAGE, limits) == TimedOut(limits, phase)


@pytest.mark.parametrize(
    ("first", "drip", "phase"),
    [
        (OK + b"X: ", b"x", Phase.HEAD),
        (b"HTTP/1.1 100 Continue\r\n\r\n", b"HTTP/1.1 100 Continue\r\n\r\n", Phase.HEAD),
        (OK + b"Content-Length: 500\r\n\r\n1", b"2", Phase.BODY),
        (CHUNKED + b"1;", b"x", Phase.BODY),
        (CHUNKED + b"1\r\n{\r\n0\r\n", b"a: b\r\n", Phase.BODY),
    ],
    ids=["header", "continue", "body", "chunk-line", "trailer"],
)
def test_the_total_ends_an_answer_that_does_not_stop(
    first: bytes, drip: bytes, phase: Phase
) -> None:
    """One wait could take longer than the whole answer does, so only the total ends it in time."""
    limits = Limits(size=1000, wait=60, total=1.5)
    started = time.monotonic()
    with serving(first, endless=repeat(drip, 100)) as peer:
        assert get(at(peer), PACKAGE, limits) == TimedOut(limits, phase)
        assert time.monotonic() - started < 8
        assert peer.sent >= 3


@pytest.mark.parametrize("drip", [(), repeat(b"x")], ids=["silent", "drip"])
def test_the_total_ends_a_handshake(drip: Iterable[bytes]) -> None:
    """The drip is a record of 16 KiB that never gets whole."""
    with serving(b"\x16\x03\x03\x40\x00", endless=drip, silent=True) as peer:
        server = Server(LOCAL, peer.port, npm_registry().tls)
        limits = Limits(size=8, wait=60, total=1.2)
        assert get(server, PACKAGE, limits) == TimedOut(limits, Phase.TLS)


def test_the_total_ends_a_lookup_and_a_late_answer_opens_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answer, answered = Event(), Event()

    def late(*_: object, **__: object) -> list[object]:
        assert answer.wait(5)
        answered.set()
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (LOCAL, 9))]

    def refuse(*_: object) -> Never:
        raise AssertionError("a connection was opened after the end")

    monkeypatch.setattr(socket, "getaddrinfo", late)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    limits = Limits(size=8, wait=60, total=0.2)
    found = get(npm_registry(), PACKAGE, limits)
    answer.set()
    assert answered.wait(5)
    assert found == TimedOut(limits, Phase.LOOKUP)


def resolve_to(monkeypatch: pytest.MonkeyPatch, *addresses: tuple[int, int]) -> None:
    """Let each name have these addresses on this machine, each with a family and a port."""

    def found(*_: object, **__: object) -> list[object]:
        return [(family, socket.SOCK_STREAM, 6, "", (LOCAL, port)) for family, port in addresses]

    monkeypatch.setattr(socket, "getaddrinfo", found)


def test_each_address_gets_only_the_time_that_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    """The clock stands still, and each connection that fails moves it by the time that it got."""
    now = 1000.0
    given: list[float | None] = []

    def silent(peer: socket.socket, address: object) -> Never:
        nonlocal now
        del address
        given.append(peer.gettimeout())
        now += peer.gettimeout() or 0
        raise TimeoutError

    resolve_to(monkeypatch, *[(socket.AF_INET, 9)] * 3)
    monkeypatch.setattr(socket.socket, "connect", silent)
    limits = Limits(size=8, wait=50, total=60)
    found = get(npm_registry(), PACKAGE, limits, clock=lambda: now)
    assert found == TimedOut(limits, Phase.CONNECTION)
    assert given == [50, 10]


def test_an_address_of_an_unknown_family_leaves_the_next_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with serving(OK + b"Content-Length: 2\r\n\r\n{}") as peer:
        resolve_to(monkeypatch, (9999, 9), (socket.AF_INET, peer.port))
        assert get(at(peer), PACKAGE, ROOMY) == Fetched(b"{}")


LENGTHS = {
    "over the digits of int": [b"9" * 4301],
    "20 digits": [b"1" * 20],
    "negative": [b"-1"],
    "sign": [b"+2"],
    "letter": [b"1x"],
    "underscore": [b"0_2"],
    "empty": [b""],
    "two headers": [b"2", b"3"],
    "two values": [b"2, 3"],
    "two spellings": [b"2", b"02"],
}


def with_lengths(*values: bytes) -> bytes:
    return b"".join(b"Content-Length: " + value + b"\r\n" for value in values)


@pytest.mark.parametrize("values", LENGTHS.values(), ids=LENGTHS)
def test_a_length_that_is_not_one_number_is_a_broken_answer(values: list[bytes]) -> None:
    """Builds of Python disagree about each of these, so xchg reads the header itself."""
    with serving(OK + with_lengths(*values) + b"\r\n{}") as peer:
        found = get(at(peer), PACKAGE, ROOMY)
    assert found == BrokenOff("Content-Length is not one number of at most 19 digits")


@pytest.mark.parametrize("values", [[b"2"], [b"2", b"2"], [b"2, 2"], [b"0" * 18 + b"2"]])
def test_one_length_ends_the_document(values: list[bytes]) -> None:
    with serving(OK + with_lengths(*values) + b"\r\n{}more") as peer:
        assert get(at(peer), PACKAGE, ROOMY) == Fetched(b"{}")


def test_without_a_length_the_end_of_the_connection_ends_the_document() -> None:
    with serving(OK + b"\r\n{}") as peer:
        assert get(at(peer), PACKAGE, ROOMY) == Fetched(b"{}")


@pytest.mark.parametrize("values", [[b"9" * 4301], [b"2", b"3"]])
def test_a_length_that_does_not_count_is_not_judged(values: list[bytes]) -> None:
    """Chunks state their own sizes, and another status has no document."""
    lengths = with_lengths(*values)
    chunks = b"Transfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n"
    with serving(OK + lengths + chunks) as peer:
        assert get(at(peer), PACKAGE, ROOMY) == Fetched(b"{}")
    with serving(b"HTTP/1.1 404 X\r\n" + lengths + b"\r\n") as peer:
        assert get(at(peer), PACKAGE, ROOMY) == HttpStatus(404)


@pytest.mark.parametrize("size", [b"0x2", b"+2", b"-2", b" 2", b"0_2", b"", b"z", b"0" * 16 + b"2"])
def test_a_chunk_without_a_plain_size_is_a_broken_answer(size: bytes) -> None:
    with serving(CHUNKED + size + b"\r\n{}\r\n0\r\n\r\n") as peer:
        found = get(at(peer), PACKAGE, ROOMY)
    assert found == BrokenOff("a chunk has no size of at most 16 hex digits")


def test_a_chunk_longer_than_its_size_is_a_broken_answer() -> None:
    with serving(CHUNKED + b"2\r\n{}more\r\n0\r\n\r\n") as peer:
        assert get(at(peer), PACKAGE, ROOMY) == BrokenOff(
            "a chunk does not end where its size says"
        )


@pytest.mark.parametrize(("count", "whole"), [(50, True), (150, False)])
def test_interim_answers_headers_and_trailers_have_a_limit(count: int, whole: bool) -> None:  # noqa: FBT001
    interim, lines = b"HTTP/1.1 100 Continue\r\n\r\n" * count, b"a: b\r\n" * count
    answers = (
        interim + OK + b"\r\n{}",
        OK + lines + b"\r\n{}",
        CHUNKED + b"2\r\n{}\r\n0\r\n" + lines + b"\r\n",
    )
    for answer in answers:
        with serving(answer) as peer:
            found = get(at(peer), PACKAGE, ROOMY)
        assert found == Fetched(b"{}") if whole else isinstance(found, BrokenOff)


@pytest.mark.parametrize("line", [b"HTTP/1.1 0200 OK", b"HTTP/1.1 +200 OK", b"HTTP/2 200", b""])
def test_another_first_line_is_a_broken_answer(line: bytes) -> None:
    with serving(line + b"\r\n\r\n{}") as peer:
        found = get(at(peer), PACKAGE, ROOMY)
    assert found == BrokenOff("it does not start with a status line of HTTP/1")


@pytest.mark.parametrize("line", [b"Transfer-Encoding: gzip, chunked", b"no colon"])
def test_a_head_that_does_not_say_how_to_read_the_document_is_broken(line: bytes) -> None:
    with serving(OK + line + b"\r\nContent-Length: 2\r\n\r\n{}") as peer:
        assert isinstance(get(at(peer), PACKAGE, ROOMY), BrokenOff)


def test_a_server_without_tls_is_insecure() -> None:
    with serving(b"HTTP/1.1 400 Bad Request\r\n\r\n") as peer:
        server = Server(LOCAL, peer.port, npm_registry().tls)
        assert isinstance(get(server, PACKAGE, ROOMY), Insecure)


def test_a_closed_port_is_unreachable() -> None:
    with socket.create_server((LOCAL, 0)) as listener:
        port: int = listener.getsockname()[1]
    assert isinstance(get(Server(LOCAL, port, NoTls()), PACKAGE, ROOMY), Unreachable)


def test_a_name_that_does_not_resolve_is_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> Never:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    assert get(npm_registry(), PACKAGE, ROOMY) == Unreachable("Name or service not known")


def test_each_failure_says_its_cause_in_one_line() -> None:
    failures = {
        Unreachable("x"): "no connection: x",
        Insecure("x"): "no trusted TLS connection: x",
        HttpStatus(302): "HTTP status 302",
        TooLarge(8): "the document is over 8 bytes",
        BrokenOff("x"): "the answer broke off: x",
        TimedOut(
            LIMITS, Phase.BODY
        ): "out of time in the document: 30 s for each wait, 120 s in all",
    }
    assert {failure: str(failure) for failure in failures} == failures
