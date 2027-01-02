"""One request for a public document: its bytes, or why there are none.

It goes to one host, over HTTPS, and follows no redirect. It sends no credential and says nothing of
who asks. It reads no proxy from the environment, because the URL of a proxy can hold a password.

One deadline covers everything from the lookup of the name to the last byte, because each wait on the
socket gets its time from `_Deadline`. Only the lookup runs on a thread, because it takes no
timeout. A thread for the whole request would be simpler, but after the deadline it would still hold
the connection.

This module reads the bytes of the answer itself, and calls no parser of the library on them. `HTTPResponse`
of one Python build refuses a length or a chunk size that the one of another build accepts. And `email`,
which `http.client` gives the header lines to, can end the head before the line with the length.

An answer has to state where its document ends. The end of the connection does not count as one, because
Python does not tell a cut connection from a closed one, also over TLS. A length can come more than once
if each one is the same.
"""

from __future__ import annotations

import re
import socket
import ssl
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from io import BufferedReader, RawIOBase
from queue import Empty, SimpleQueue
from threading import Thread
from time import monotonic
from typing import TYPE_CHECKING, override

from xchg.jsonvalue import Rejected

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from _typeshed import WriteableBuffer

_OK = 200
_PART = 65536

_LONGEST_LINE = 65536
"""The most bytes of a line of the answer, with its CR LF."""
_MOST_HEADERS = 100
"""The most header lines of one head, and the most trailers."""
_MOST_INTERIM = 100
_STATUS_LINE = re.compile(rb"HTTP/1\.1 ([0-9]{3})(?: [^\r\n\0]*)?")
_HEADER = re.compile(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]+):([^\r\n\0]*)")
"""The name is a token of RFC 9110. So a line that goes on with the value of the last one is no header."""
_CHUNK_LINE = re.compile(rb"([0-9a-fA-F]{1,16})[ \t]*(?:;[^\r\n\0]*)?")
"""The size, and an extension that does not count."""
_LENGTH = re.compile(rb"[0-9]{1,19}")
_TARGET = re.compile(r"/[!-~]*")
_VALUE = re.compile(r"[!-~]+(?: [!-~]+)*")
_ETAG = re.compile(r'(?:W/)?"[!#-~]{0,256}"')


@dataclass(frozen=True, slots=True)
class Etag:
    """What a server calls one state of a document. It is foreign text that goes into a later request."""

    text: str

    def __post_init__(self) -> None:
        if not _ETAG.fullmatch(self.text):
            raise Rejected("INVALID_ETAG", f"{self.text!r} is not an entity tag")


@dataclass(frozen=True, slots=True)
class NoEtag:
    """The server named no state, or nobody has the document."""


@dataclass(frozen=True, slots=True)
class Limits:
    size: int
    """The most bytes of a document."""
    wait: float
    """The most seconds for one wait on the network: a lookup, a connection, or a part of the answer."""
    total: float
    """The most seconds from the lookup of the name to the last byte."""


@dataclass(frozen=True, slots=True)
class Request:
    target: str
    """The path, with each character quoted that a URL does not take."""
    accept: str
    agent: str
    """The name of the program. It says nothing of who asks."""
    known: Etag | NoEtag = NoEtag()
    """The state that the caller has. The server answers 304 if the document is still in it."""

    def __post_init__(self) -> None:
        """A character that ends a line would add a header or a second request."""
        texts = ((_TARGET, self.target), (_VALUE, self.accept), (_VALUE, self.agent))
        for form, value in texts:
            if not form.fullmatch(value):
                raise Rejected("INVALID_REQUEST", f"{value!r} cannot be a part of a request")


@dataclass(frozen=True, slots=True)
class NoTls:
    """Plain HTTP, for a test server on this machine."""


@dataclass(frozen=True, slots=True)
class Server:
    host: str
    port: int
    tls: ssl.SSLContext | NoTls


class Phase(StrEnum):
    """What the request waited for. The value is a part of the message."""

    LOOKUP = "the lookup of the name"
    CONNECTION = "the connection"
    TLS = "the TLS handshake"
    HEAD = "the head of the answer"
    """Also the request itself, and each interim answer, such as `100 Continue`."""
    BODY = "the document"
    """Also the trailers after it."""


@dataclass(frozen=True, slots=True)
class Fetched:
    data: bytes
    etag: Etag | NoEtag = NoEtag()


@dataclass(frozen=True, slots=True)
class Unreachable:
    """The name does not resolve, or nothing takes the connection."""

    cause: str

    @override
    def __str__(self) -> str:
        return f"no connection: {self.cause}"


@dataclass(frozen=True, slots=True)
class Insecure:
    """TLS failed, as for a certificate that nothing vouches for."""

    cause: str

    @override
    def __str__(self) -> str:
        return f"no trusted TLS connection: {self.cause}"


@dataclass(frozen=True, slots=True)
class HttpStatus:
    """The server answered, with another status than 200. A redirect is one of these."""

    status: int

    @override
    def __str__(self) -> str:
        return f"HTTP status {self.status}"


@dataclass(frozen=True, slots=True)
class TooLarge:
    size: int

    @override
    def __str__(self) -> str:
        return f"the document is over {self.size} bytes"


@dataclass(frozen=True, slots=True)
class TimedOut:
    limits: Limits
    phase: Phase

    @override
    def __str__(self) -> str:
        return (
            f"out of time in {self.phase}: {self.limits.wait} s for each wait, "
            f"{self.limits.total} s in all"
        )


@dataclass(frozen=True, slots=True)
class BrokenOff:
    """The answer stopped before its end, or it is not HTTP."""

    cause: str

    @override
    def __str__(self) -> str:
        return f"the answer broke off: {self.cause}"


type Failure = Unreachable | Insecure | HttpStatus | TooLarge | TimedOut | BrokenOff


def public(host: str) -> Server:
    """A server on the internet. The default context checks the certificate and the name in it."""
    return Server(host, 443, ssl.create_default_context())


def get(
    server: Server, request: Request, limits: Limits, clock: Callable[[], float] = monotonic
) -> Fetched | Failure:
    """Ask for the document on a new connection, and close it."""
    deadline = _Deadline(limits, clock, clock() + limits.total)
    try:
        with _connected(server, deadline) as peer:
            return _ask(peer, server, request, deadline)
    except _Stopped as stop:
        return stop.failure


class _Stopped(Exception):  # noqa: N818 - it carries a result and is no error of its own.
    def __init__(self, failure: Failure) -> None:
        super().__init__(str(failure))
        self.failure = failure


@dataclass(frozen=True, slots=True)
class _Deadline:
    limits: Limits
    clock: Callable[[], float]
    end: float

    def left(self) -> float:
        """The seconds that the next wait can take."""
        left = self.end - self.clock()
        if left <= 0:
            raise TimeoutError
        return min(self.limits.wait, left)

    @contextmanager
    def step(self, phase: Phase, broken: type[Unreachable | BrokenOff]) -> Iterator[None]:
        """Turn each error of a step into its failure. `broken` is the one for any other cause."""
        try:
            yield
        except TimeoutError as error:
            raise _Stopped(TimedOut(self.limits, phase)) from error
        except ssl.SSLError as error:
            raise _Stopped(Insecure(_cause(error))) from error
        except OSError as error:
            raise _Stopped(broken(_cause(error))) from error


def _cause(error: OSError) -> str:
    return error.strerror or type(error).__name__


@contextmanager
def _connected(server: Server, deadline: _Deadline) -> Iterator[socket.socket]:
    with deadline.step(Phase.LOOKUP, Unreachable):
        addresses = _addresses(server, deadline)
    with deadline.step(Phase.CONNECTION, Unreachable):
        plain = _open(addresses, deadline)
    with plain:
        match server.tls:
            case NoTls():
                yield plain
            case ssl.SSLContext() as context:
                with deadline.step(Phase.TLS, Unreachable):
                    # Python holds the whole handshake to this one timeout.
                    plain.settimeout(deadline.left())
                    secure = context.wrap_socket(plain, server_hostname=server.host)
                with secure:
                    yield secure


type _SocketAddress = tuple[str, int] | tuple[str, int, int, int] | tuple[int, bytes]
type _Address = tuple[socket.AddressFamily, _SocketAddress]


def _addresses(server: Server, deadline: _Deadline) -> list[_Address]:
    """Look the name up on a thread. One that is late fills a queue that nobody reads any more."""
    found: SimpleQueue[list[_Address] | OSError] = SimpleQueue()

    def look_up() -> None:
        try:
            listed = socket.getaddrinfo(server.host, server.port, type=socket.SOCK_STREAM)
            found.put([(family, address) for family, _, _, _, address in listed])
        except OSError as error:
            found.put(error)

    Thread(target=look_up, daemon=True).start()
    try:
        answer = found.get(timeout=deadline.left())
    except Empty:
        raise TimeoutError from None
    if isinstance(answer, OSError):
        raise answer
    return answer


def _open(addresses: list[_Address], deadline: _Deadline) -> socket.socket:
    """Connect to the first address that answers."""
    last = OSError("the name has no address")
    for family, address in addresses:
        try:
            return _open_one(family, address, deadline)
        except OSError as error:
            last = error
    raise last


def _open_one(
    family: socket.AddressFamily, address: _SocketAddress, deadline: _Deadline
) -> socket.socket:
    peer = socket.socket(family, socket.SOCK_STREAM)
    try:
        peer.settimeout(deadline.left())
        peer.connect(address)
    except OSError:
        peer.close()
        raise
    return peer


class _Timed(RawIOBase):
    """The bytes of a connection. Each read has the time that the deadline leaves."""

    def __init__(self, peer: socket.socket, deadline: _Deadline) -> None:
        super().__init__()
        self._peer = peer
        self._deadline = deadline

    @override
    def readable(self) -> bool:
        return True

    @override
    def readinto(self, buffer: WriteableBuffer, /) -> int:
        self._peer.settimeout(self._deadline.left())
        return self._peer.recv_into(buffer)


type _Answer = BufferedReader[_Timed]


def _ask(
    peer: socket.socket, server: Server, request: Request, deadline: _Deadline
) -> Fetched | Failure:
    lines = (
        f"GET {request.target} HTTP/1.1",
        f"Host: {server.host}",
        f"Accept: {request.accept}",
        "Accept-Encoding: identity",
        f"User-Agent: {request.agent}",
        *((f"If-None-Match: {request.known.text}",) if isinstance(request.known, Etag) else ()),
        "Connection: close",
    )
    with BufferedReader(_Timed(peer, deadline), _PART) as answer:
        with deadline.step(Phase.HEAD, BrokenOff):
            peer.settimeout(deadline.left())
            peer.sendall("".join(f"{line}\r\n" for line in (*lines, "")).encode("ascii"))
            status, headers = _head(answer)
        if status != _OK:
            return HttpStatus(status)
        with deadline.step(Phase.BODY, BrokenOff):
            data = _body(answer, _framing(headers), deadline.limits.size)
        return Fetched(data, _etag(headers))


def _line(answer: _Answer) -> bytes:
    """The next line without its CR LF. Nothing else ends a line."""
    line = answer.readline(_LONGEST_LINE)
    if line.endswith(b"\r\n"):
        return line[:-2]
    if line.endswith(b"\n"):
        raise _broken("a line does not end with CR LF")
    if len(line) == _LONGEST_LINE:
        raise _broken(f"a line is over {_LONGEST_LINE} bytes")
    raise _broken("the connection ended before the answer")


@dataclass(frozen=True, slots=True)
class _Header:
    name: bytes
    """In lower case."""
    value: bytes
    """Without the spaces and tabs around it."""


type _Headers = tuple[_Header, ...]


def _headers(answer: _Answer) -> _Headers:
    """Read header lines up to the blank line, which has to be there. Trailers have this form too."""
    found: list[_Header] = []
    while line := _line(answer):
        if len(found) == _MOST_HEADERS:
            raise _broken(f"it has over {_MOST_HEADERS} header lines")
        header = _HEADER.fullmatch(line)
        if header is None:
            raise _broken("a line is no header")
        found.append(_Header(header[1].lower(), header[2].strip(b" \t")))
    return tuple(found)


def _head(answer: _Answer) -> tuple[int, _Headers]:
    """The status and the headers of the final answer, after each interim one, such as `100`.

    `101` is a final one: what follows it is another protocol, which the request did not ask for.
    """
    for _ in range(_MOST_INTERIM + 1):
        line = _STATUS_LINE.fullmatch(_line(answer))
        if line is None:
            raise _broken("it does not start with a status line of HTTP/1.1")
        headers = _headers(answer)
        if line[1] == b"101" or not line[1].startswith(b"1"):
            return int(line[1]), headers
    raise _broken(f"it has over {_MOST_INTERIM} interim answers")


@dataclass(frozen=True, slots=True)
class _Length:
    """The document has this many bytes."""

    count: int


@dataclass(frozen=True, slots=True)
class _Chunks:
    """Each part of the document states its own size."""


type _Framing = _Length | _Chunks


def _framing(headers: _Headers) -> _Framing:
    """How the document ends. With chunks, a length does not count."""
    codings = [header.value.lower() for header in headers if header.name == b"transfer-encoding"]
    if codings:
        if codings != [b"chunked"]:
            raise _broken("it has another Transfer-Encoding than chunked")
        return _Chunks()
    stated = [header.value for header in headers if header.name == b"content-length"]
    if not stated:
        raise _broken("it has neither a Content-Length nor chunks")
    lengths = {length.strip(b" \t") for value in stated for length in value.split(b",")}
    length = lengths.pop()
    if lengths or not _LENGTH.fullmatch(length):
        raise _broken("Content-Length is not one number of at most 19 digits")
    return _Length(int(length))


def _etag(headers: _Headers) -> Etag | NoEtag:
    """A tag that is not plain, or that comes twice, only costs the next request its short answer."""
    stated = [header.value for header in headers if header.name == b"etag"]
    if len(stated) != 1:
        return NoEtag()
    try:
        return Etag(stated[0].decode("latin-1"))
    except Rejected:
        return NoEtag()


def _body(answer: _Answer, framing: _Framing, size: int) -> bytes:
    data = bytearray()
    match framing:
        case _Length(count):
            _take(answer, count, data, size)
        case _Chunks():
            while count := _chunk_size(answer):
                _take(answer, count, data, size)
                if answer.read(2) != b"\r\n":
                    raise _broken("a chunk does not end where its size says")
            # Nobody reads the trailers.
            _ = _headers(answer)
    return bytes(data)


def _take(answer: _Answer, count: int, data: bytearray, size: int) -> None:
    """Add exactly `count` bytes. More than the cap has room for are refused before they come."""
    if len(data) + count > size:
        raise _Stopped(TooLarge(size))
    while count:
        part = answer.read1(min(count, _PART))
        if not part:
            raise _broken(f"{count} bytes are missing")
        count -= len(part)
        data += part


def _chunk_size(answer: _Answer) -> int:
    line = _CHUNK_LINE.fullmatch(_line(answer))
    if line is None:
        raise _broken("a chunk has no size of at most 16 hex digits")
    return int(line[1], 16)


def _broken(cause: str) -> _Stopped:
    return _Stopped(BrokenOff(cause))
