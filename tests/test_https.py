"""The request for a document, as the npm registry gets it. Each connection goes to a server on this machine.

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

from xchg.https import (
    BrokenOff,
    Etag,
    Fetched,
    HttpStatus,
    Insecure,
    Limits,
    NoEtag,
    NoTls,
    Phase,
    Request,
    Server,
    TimedOut,
    TooLarge,
    Unreachable,
    get,
)
from xchg.jsonvalue import Rejected
from xchglive.registry import LIMITS, asked, npm_registry

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

ASKED = asked("@openai/codex")
LOCAL = "127.0.0.1"
ROOMY = Limits(size=8, wait=5, total=5)
OK = b"HTTP/1.1 200 OK\r\n"
SIZED = OK + b"Content-Length: 2\r\n"
WHOLE = SIZED + b"\r\n{}"
ENDED = "the connection ended before the answer"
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
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"{}")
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


def serving_with(certificate: Path) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate)
    return context


@pytest.mark.parametrize(
    ("answer", "cause"),
    [
        (OK + b'Content-Length: 8\r\n\r\n{"na', "4 bytes are missing"),
        (CHUNKED + b'8\r\n{"na', "4 bytes are missing"),
        (CHUNKED + b"2\r\n{}\r\n", ENDED),
        (OK + b'\r\n{"na', "it has neither a Content-Length nor chunks"),
    ],
)
def test_a_cut_tls_connection_gives_no_document(
    answer: bytes, cause: str, certificate: Path
) -> None:
    """The server closes TCP and sends no `close_notify`. Python does not tell that from an end."""
    trusting = ssl.create_default_context(cafile=str(certificate))
    with serving(answer, tls=serving_with(certificate)) as peer:
        found = get(Server(LOCAL, peer.port, trusting), ASKED, ROOMY)
    assert found == BrokenOff(cause)


def test_only_a_certificate_that_is_trusted_for_the_name_gets_the_request(
    certificate: Path,
) -> None:
    """The same server answers once its certificate is trusted, so that alone was the cause."""
    context = serving_with(certificate)
    production = npm_registry().tls
    trusting = ssl.create_default_context(cafile=str(certificate))
    answer = OK + b"Content-Length: 2\r\n\r\n{}"
    with serving(answer, tls=context) as peer:
        found = get(Server(LOCAL, peer.port, production), ASKED, ROOMY)
    assert isinstance(found, Insecure)
    assert "self-signed certificate" in found.cause
    assert peer.request == b""
    with serving(answer, tls=context) as peer:
        found = get(Server("localhost", peer.port, trusting), ASKED, ROOMY)
    assert isinstance(found, Insecure)
    assert "localhost" in found.cause
    assert peer.request == b""
    with serving(answer, tls=context) as peer:
        assert get(Server(LOCAL, peer.port, trusting), ASKED, ROOMY) == Fetched(b"{}")


@pytest.mark.parametrize("status", [302, 404, 503])
def test_another_status_is_a_failure_and_no_redirect_is_followed(status: int) -> None:
    head = f"HTTP/1.1 {status} X\r\nLocation: http://127.0.0.1:9/\r\nContent-Length: 0\r\n\r\n"
    with serving(head.encode()) as peer:
        assert get(at(peer), ASKED, ROOMY) == HttpStatus(status)


@pytest.mark.parametrize(
    "answer",
    [
        OK + b"Content-Length: 9\r\n\r\n123456789",
        CHUNKED + b"9\r\n123456789\r\n0\r\n\r\n",
    ],
)
def test_a_document_over_the_cap_is_too_large(answer: bytes) -> None:
    with serving(answer) as peer:
        assert get(at(peer), ASKED, ROOMY) == TooLarge(8)


@pytest.mark.parametrize(
    "answer",
    [
        OK + b"Content-Length: 8\r\n\r\n12345678",
        b"HTTP/1.1 100 Continue\r\n\r\n" + CHUNKED + b"8\r\n12345678\r\n0\r\na: b\r\n\r\n",
    ],
)
def test_a_document_of_the_size_of_the_cap_is_whole(answer: bytes) -> None:
    with serving(answer) as peer:
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"12345678")


@pytest.mark.parametrize(
    ("answer", "cause"),
    [
        (b"", ENDED),
        (b"HTTP/1.1 200 OK", ENDED),
        (OK, ENDED),
        (OK + b"X: a", ENDED),
        (OK + b"Content-Length: 2\r\n", ENDED),
        (b"HTTP/1.1 100 Continue\r\n\r\n", ENDED),
        (OK + b"Content-Length: 5\r\n\r\n123", "2 bytes are missing"),
        (CHUNKED, ENDED),
        (CHUNKED + b"5\r\n123", "2 bytes are missing"),
        (CHUNKED + b"2\r\n{}", "a chunk does not end where its size says"),
        (CHUNKED + b"2\r\n{}\r\n", ENDED),
        (CHUNKED + b"2\r\n{}\r\n0\r\n", ENDED),
        (CHUNKED + b"2\r\n{}\r\n0\r\na: b\r\n", ENDED),
    ],
)
def test_an_answer_that_stops_early_is_no_document(answer: bytes, cause: str) -> None:
    with serving(answer) as peer:
        assert get(at(peer), ASKED, ROOMY) == BrokenOff(cause)


@pytest.mark.parametrize(
    "answer",
    [
        OK + b"Content-Length: 9\r\n\r\n",
        CHUNKED + b"9\r\n",
        CHUNKED + b"f" * 16 + b"\r\n",
        CHUNKED + b"5\r\n12345\r\n4\r\n",
    ],
)
def test_a_size_over_the_cap_is_refused_before_its_bytes_come(answer: bytes) -> None:
    """The server sends nothing more, so a client that reads on runs out of time."""
    with serving(answer, silent=True) as peer:
        assert get(at(peer), ASKED, ROOMY) == TooLarge(8)


@pytest.mark.parametrize(
    ("parts", "phase"),
    [((), Phase.HEAD), ((OK + b"Content-Length: 5\r\n\r\n1",), Phase.BODY)],
)
def test_one_wait_has_its_own_limit(parts: tuple[bytes, ...], phase: Phase) -> None:
    limits = Limits(size=8, wait=1.2, total=60)
    with serving(*parts, silent=True) as peer:
        assert get(at(peer), ASKED, limits) == TimedOut(limits, phase)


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
        assert get(at(peer), ASKED, limits) == TimedOut(limits, phase)
        assert time.monotonic() - started < 8
        assert peer.sent >= 3


@pytest.mark.parametrize("drip", [(), repeat(b"x")], ids=["silent", "drip"])
def test_the_total_ends_a_handshake(drip: Iterable[bytes]) -> None:
    """The drip is a record of 16 KiB that never gets whole."""
    with serving(b"\x16\x03\x03\x40\x00", endless=drip, silent=True) as peer:
        server = Server(LOCAL, peer.port, npm_registry().tls)
        limits = Limits(size=8, wait=60, total=1.2)
        assert get(server, ASKED, limits) == TimedOut(limits, Phase.TLS)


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
    found = get(npm_registry(), ASKED, limits)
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
    found = get(npm_registry(), ASKED, limits, clock=lambda: now)
    assert found == TimedOut(limits, Phase.CONNECTION)
    assert given == [50, 10]


def test_an_address_of_an_unknown_family_leaves_the_next_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with serving(OK + b"Content-Length: 2\r\n\r\n{}") as peer:
        resolve_to(monkeypatch, (9999, 9), (socket.AF_INET, peer.port))
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"{}")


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
        found = get(at(peer), ASKED, ROOMY)
    assert found == BrokenOff("Content-Length is not one number of at most 19 digits")


@pytest.mark.parametrize("values", [[b"2"], [b"2", b"2"], [b"2, 2"], [b"0" * 18 + b"2"]])
def test_one_length_ends_the_document(values: list[bytes]) -> None:
    with serving(OK + with_lengths(*values) + b"\r\n{}more") as peer:
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"{}")


@pytest.mark.parametrize("document", [b"{}", b'{"na', b""])
def test_an_answer_that_states_no_end_is_broken(document: bytes) -> None:
    """The end of the connection tells nothing: it is the same after a cut and after a whole one."""
    with serving(OK + b"X: a\r\n\r\n" + document) as peer:
        found = get(at(peer), ASKED, ROOMY)
    assert found == BrokenOff("it has neither a Content-Length nor chunks")


def test_a_document_of_no_bytes_is_whole() -> None:
    with serving(OK + b"Content-Length: 0\r\n\r\n") as peer:
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"")


@pytest.mark.parametrize("values", [[b"9" * 4301], [b"2", b"3"]])
def test_a_length_that_does_not_count_is_not_judged(values: list[bytes]) -> None:
    """Chunks state their own sizes, and another status has no document."""
    lengths = with_lengths(*values)
    chunks = b"Transfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n"
    with serving(OK + lengths + chunks) as peer:
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"{}")
    with serving(b"HTTP/1.1 404 X\r\n" + lengths + b"\r\n") as peer:
        assert get(at(peer), ASKED, ROOMY) == HttpStatus(404)


@pytest.mark.parametrize("size", [b"0x2", b"+2", b"-2", b" 2", b"0_2", b"", b"z", b"0" * 16 + b"2"])
def test_a_chunk_without_a_plain_size_is_a_broken_answer(size: bytes) -> None:
    with serving(CHUNKED + size + b"\r\n{}\r\n0\r\n\r\n") as peer:
        found = get(at(peer), ASKED, ROOMY)
    assert found == BrokenOff("a chunk has no size of at most 16 hex digits")


def test_a_chunk_longer_than_its_size_is_a_broken_answer() -> None:
    with serving(CHUNKED + b"2\r\n{}more\r\n0\r\n\r\n") as peer:
        assert get(at(peer), ASKED, ROOMY) == BrokenOff("a chunk does not end where its size says")


@pytest.mark.parametrize("line", [b"2;name=value", b"2 ; name", b"2  ", b"02"])
def test_what_follows_the_size_of_a_chunk_does_not_count(line: bytes) -> None:
    with serving(CHUNKED + line + b"\r\n{}\r\n0;last\r\n\r\n") as peer:
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"{}")


CAPPED = {
    "interim": (b"", b"HTTP/1.1 100 Continue\r\n\r\n", WHOLE, "interim answers"),
    "headers": (OK, b"Content-Length: 2\r\n", b"\r\n{}", "header lines"),
    "trailers": (CHUNKED + b"2\r\n{}\r\n0\r\n", b"a: b\r\n", b"\r\n", "header lines"),
}


@pytest.mark.parametrize(("before", "each", "after", "what"), CAPPED.values(), ids=CAPPED)
def test_one_hundred_is_the_most_of_what_an_answer_repeats(
    before: bytes, each: bytes, after: bytes, what: str
) -> None:
    with serving(before + each * 100 + after) as peer:
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"{}")
    with serving(before + each * 101 + after) as peer:
        assert get(at(peer), ASKED, ROOMY) == BrokenOff(f"it has over 100 {what}")


@pytest.mark.parametrize("before", [SIZED, CHUNKED + b"2\r\n{}\r\n0\r\n"], ids=["head", "trailers"])
def test_a_line_has_at_most_64_kib(before: bytes) -> None:
    after = b"\r\n\r\n" if before != SIZED else b"\r\n\r\n{}"
    with serving(before + b"X: " + b"x" * (65536 - 5) + after) as peer:
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"{}")
    with serving(before + b"X: " + b"x" * (65536 - 4) + after) as peer:
        assert get(at(peer), ASKED, ROOMY) == BrokenOff("a line is over 65536 bytes")


NO_HEADERS = {
    "no colon": b"no colon",
    "no name": b": a",
    "space before the colon": b"X : a",
    "name outside ASCII": b"X\xe9: a",
    "CR in the value": b"X: a\r",
    "NUL in the value": b"X: a\0",
    "folded value": b"X: a\r\n b",
    "folded length": b"Content-Length:\r\n 2",
    "nested messages": b"Content-Type:message/rfc822\r\r" * 1000,
}


@pytest.mark.parametrize("line", NO_HEADERS.values(), ids=NO_HEADERS)
def test_a_line_that_is_no_header_breaks_the_answer(line: bytes) -> None:
    """In the head it could hide the length that follows it. Nothing of it counts in a trailer."""
    head = OK + line + b"\r\nContent-Length: 9\r\n\r\n{}"
    trailers = CHUNKED + b"2\r\n{}\r\n0\r\n" + line + b"\r\n\r\n"
    interim = b"HTTP/1.1 100 Continue\r\n" + line + b"\r\n\r\n" + WHOLE
    for answer in (head, trailers, interim):
        with serving(answer) as peer:
            assert get(at(peer), ASKED, ROOMY) == BrokenOff("a line is no header")


@pytest.mark.parametrize(
    "answer",
    [
        b"HTTP/1.1 200 OK\nContent-Length: 2\r\n\r\n{}",
        SIZED + b"X: a\n\r\n{}",
        SIZED + b"\n{}",
        CHUNKED + b"2\n{}\r\n0\r\n\r\n",
        CHUNKED + b"2\r\n{}\r\n0\r\n\n",
    ],
)
def test_a_line_without_a_cr_breaks_the_answer(answer: bytes) -> None:
    with serving(answer) as peer:
        assert get(at(peer), ASKED, ROOMY) == BrokenOff("a line does not end with CR LF")


NPM_HEAD = b"""\
Date: Fri, 01 Jan 2027 00:00:00 GMT
Content-Type: application/json
Connection: close
CF-Ray: 9b0c1d2e3f405162-IAD
CF-Cache-Status: HIT
Access-Control-Allow-Origin: *
Age: 12
Cache-Control: public, max-age=300
ETag: W/"0123456789abcdef0123456789abcdef"
last-modified: Thu, 31 Dec 2026 23:00:00 GMT
Vary: accept-encoding, accept
X-Empty:
Set-Cookie: _cfuvid=a.b-1-0.0.1.1-604800000; path=/; domain=.npmjs.org; HttpOnly; Secure
Server: cloudflare
""".replace(b"\n", b"\r\n")
"""Made up in the form of an answer of a registry behind a proxy. No request gave it."""


@pytest.mark.parametrize(
    "rest",
    [
        b"Content-Length: 2\r\n\r\n{}",
        b"content-length:2 \t\r\n\r\n{}",
        b"Transfer-Encoding: chunked\r\n\r\n1\r\n{\r\n1\r\n}\r\n0\r\n\r\n",
        b"TRANSFER-ENCODING:\tChunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n",
    ],
)
def test_the_head_of_a_usual_answer_is_read(rest: bytes) -> None:
    with serving(OK + NPM_HEAD + rest) as peer:
        assert get(at(peer), ASKED, ROOMY) == Fetched(
            b"{}", Etag('W/"0123456789abcdef0123456789abcdef"')
        )


@pytest.mark.parametrize(
    "line",
    [
        b"HTTP/1.1 0200 OK",
        b"HTTP/1.1 +200 OK",
        b"HTTP/1.1  200 OK",
        b"HTTP/1.1 200OK",
        b"HTTP/1.0 200 OK",
        b"HTTP/2 200",
        b"HTTP/2.0 200 OK",
        b"HTTP/11.1 200 OK",
        b"http/1.1 200 OK",
        b"",
    ],
)
def test_another_first_line_is_a_broken_answer(line: bytes) -> None:
    """HTTP/1.0 is refused too: it knows no chunks, and the registry has no reason to speak it."""
    with serving(line + b"\r\nContent-Length: 2\r\n\r\n{}") as peer:
        found = get(at(peer), ASKED, ROOMY)
    assert found == BrokenOff("it does not start with a status line of HTTP/1.1")


@pytest.mark.parametrize("line", [b"HTTP/1.1 200", b"HTTP/1.1 200 ", b"HTTP/1.1 200 \xe9 x"])
def test_the_reason_after_the_status_does_not_count(line: bytes) -> None:
    with serving(line + b"\r\nContent-Length: 2\r\n\r\n{}") as peer:
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"{}")


def test_an_early_hint_is_an_interim_answer() -> None:
    with serving(b"HTTP/1.1 103 Early Hints\r\nLink: </a>\r\n\r\n" + WHOLE) as peer:
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"{}")


def test_a_change_of_protocol_is_a_final_answer() -> None:
    """The request asks for none, and what follows such an answer is no HTTP/1.1."""
    with serving(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: x\r\n\r\n" + WHOLE) as peer:
        assert get(at(peer), ASKED, ROOMY) == HttpStatus(101)


REPEATED = [
    b"gzip\r\nTransfer-Encoding: chunked",
    b"chunked\r\nTransfer-Encoding: gzip",
    b"chunked\r\nTransfer-Encoding: chunked",
    b"chunked, chunked",
]


@pytest.mark.parametrize(
    "coding",
    [b"gzip, chunked", b"identity", b"", b"chunked\xa0", b"chunked\x0b", b"\x85chunked", *REPEATED],
)
def test_another_coding_than_chunked_breaks_the_answer(coding: bytes) -> None:
    lines = b"Transfer-Encoding: " + coding + b"\r\nContent-Length: 2\r\n\r\n{}"
    with serving(OK + lines) as peer:
        found = get(at(peer), ASKED, ROOMY)
    assert found == BrokenOff("it has another Transfer-Encoding than chunked")


def test_a_server_without_tls_is_insecure() -> None:
    with serving(b"HTTP/1.1 400 Bad Request\r\n\r\n") as peer:
        server = Server(LOCAL, peer.port, npm_registry().tls)
        assert isinstance(get(server, ASKED, ROOMY), Insecure)


def test_a_closed_port_is_unreachable() -> None:
    with socket.create_server((LOCAL, 0)) as listener:
        port: int = listener.getsockname()[1]
    assert isinstance(get(Server(LOCAL, port, NoTls()), ASKED, ROOMY), Unreachable)


def test_a_name_that_does_not_resolve_is_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> Never:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    assert get(npm_registry(), ASKED, ROOMY) == Unreachable("Name or service not known")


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


def test_a_known_state_goes_into_the_request_and_304_is_its_answer() -> None:
    with serving(b"HTTP/1.1 304 Not Modified\r\n\r\n") as peer:
        request = Request("/a", "application/json", "xchg", Etag('"one"'))
        assert get(at(peer), request, ROOMY) == HttpStatus(304)
    assert peer.request.decode().split("\r\n")[5:7] == ['If-None-Match: "one"', "Connection: close"]


@pytest.mark.parametrize(
    "lines", [b"ETag: one\r\n", b'ETag: "\xe9"\r\n', b'ETag: "a"\r\nETag: "a"\r\n', b""]
)
def test_a_tag_that_is_not_plain_counts_as_none(lines: bytes) -> None:
    with serving(SIZED + lines + b"\r\n{}") as peer:
        assert get(at(peer), ASKED, ROOMY) == Fetched(b"{}", NoEtag())


@pytest.mark.parametrize("text", ["a\r\nX: y", "a\nb", "\u00e9", "", " a"])
def test_no_part_of_a_request_can_add_a_line(text: str) -> None:
    for parts in (
        (f"/{text}", "a", "a") if text else ("", "a", "a"),
        ("/", text, "a"),
        ("/", "a", text),
    ):
        with pytest.raises(Rejected, match="cannot be a part of a request"):
            _ = Request(*parts)
    with pytest.raises(Rejected, match="is not an entity tag"):
        _ = Etag(text)
