"""The one answer to whether a text is a URL by the rules of the web.

Copilot checks the URL of an MCP server with them, and reads no server of the file when one fails.
The rules are those of https://url.spec.whatwg.org, and the standard library has other ones.
"""

from __future__ import annotations

import re
import unicodedata
from enum import Enum
from ipaddress import AddressValueError, IPv6Address
from typing import TYPE_CHECKING, Final
from urllib.parse import unquote_to_bytes

if TYPE_CHECKING:
    from collections.abc import Callable


class Verdict(Enum):
    """Whether `new URL(text)` of JavaScript gives a URL."""

    URL = "URL"
    NO_URL = "NO_URL"
    UNCHECKED = "UNCHECKED"
    """The text has an international domain name for which this module has no rule."""


_SCHEME: Final = re.compile(r"([a-z][a-z0-9+.-]*):(.*)", re.ASCII | re.IGNORECASE | re.DOTALL)
_WITH_HOST: Final = frozenset({"http", "https", "ws", "wss", "ftp"})
_EDGES: Final = "".join(map(chr, range(0x21)))
_NOT_IN_A_HOST: Final = re.compile(r"[\x00\t\n\r #/:<>?@\[\\\]^|]")
_NOT_IN_A_DOMAIN: Final = re.compile(r"[\x00-\x20\x7f#%/:<>?@\[\\\]^|]")
_NUMBER: Final = re.compile(r"[0-9]+|0x[0-9a-f]*", re.ASCII)
_DRIVE: Final = re.compile(r"[a-z][:|]", re.ASCII | re.IGNORECASE)
_RIGHT_TO_LEFT: Final = frozenset({"R", "AL", "AN"})
_IGNORED: Final = frozenset("\u115f\u1160")
"""Letters that have no shape. The rules refuse them."""
_LAST_PORT: Final = 2**16 - 1
_BYTE: Final = 2**8
_BYTES: Final = 4


def check(text: str) -> Verdict:
    found = _SCHEME.fullmatch(re.sub(r"[\t\n\r]", "", text.strip(_EDGES)))
    if found is None:
        return Verdict.NO_URL
    scheme, rest = found[1].lower(), found[2]
    if scheme in _WITH_HOST:
        authority = re.split(r"[/\\?#]", rest.lstrip("/\\"), maxsplit=1)[0]
        return _authority(authority, _domain)
    if scheme == "file":
        slashes = re.fullmatch(r"[/\\]{2}([^/\\?#]*).*", rest, re.DOTALL)
        host = "" if slashes is None else slashes[1]
        return Verdict.URL if not host or _DRIVE.fullmatch(host) else _name(host, _domain)
    authority = re.split(r"[/?#]", rest[2:], maxsplit=1)[0] if rest.startswith("//") else ""
    return _authority(authority, _opaque) if authority else Verdict.URL


def _authority(text: str, name: Callable[[str], Verdict]) -> Verdict:
    """The verdict on a host, with or without a user and a port."""
    place = text.rpartition("@")[2]
    found = re.fullmatch(r"(\[[^\]]*\]|[^:\[]*[^:]*)(?::([0-9]*))?", place, re.ASCII | re.DOTALL)
    if found is None or not found[1]:
        return Verdict.NO_URL
    port = (found[2] or "").lstrip("0")
    if len(port) > len(str(_LAST_PORT)) or int(port or 0) > _LAST_PORT:
        return Verdict.NO_URL
    return _name(found[1], name)


def _name(host: str, name: Callable[[str], Verdict]) -> Verdict:
    return Verdict.URL if _is_ipv6(host) else name(host)


def _is_ipv6(host: str) -> bool:
    if not (host.startswith("[") and host.endswith("]")) or "%" in host:
        return False
    try:
        _ = IPv6Address(host[1:-1])
    except AddressValueError:
        return False
    return True


def _opaque(host: str) -> Verdict:
    return Verdict.URL if _NOT_IN_A_HOST.search(host) is None else Verdict.NO_URL


def _domain(host: str) -> Verdict:
    try:
        name = unquote_to_bytes(host).lower().decode()  # only the letters A to Z
    except UnicodeError:
        return Verdict.NO_URL
    if not name or _NOT_IN_A_DOMAIN.search(name):
        return Verdict.NO_URL
    labels = name.removesuffix(".").split(".")
    if not all(map(_is_known, labels)):
        return Verdict.UNCHECKED
    if _NUMBER.fullmatch(labels[-1]) and not _is_ipv4(labels):
        return Verdict.NO_URL
    return Verdict.URL


def _is_known(label: str) -> bool:
    """Whether the label is plain, or only has letters that each version of the rules takes."""
    if not label.startswith("xn--"):
        return label.isascii() or _is_plain(label)
    try:
        name = label[4:].encode("ascii").decode("punycode")
        again = name.encode("punycode").decode("ascii")
    except UnicodeError:
        return False
    return not name.isascii() and again == label[4:] and _is_plain(name)


def _is_plain(name: str) -> bool:
    """Whether these are letters and digits of one direction in the form that the rules write."""
    return (
        unicodedata.normalize("NFKC", name) == name == name.casefold()
        and not name.startswith("-")
        and not name.endswith("-")
        and name[2:4] != "--"
        and all(each == "-" or each.isalnum() for each in name)
        and _IGNORED.isdisjoint(name)
        and _RIGHT_TO_LEFT.isdisjoint(map(unicodedata.bidirectional, name))
    )


def _is_ipv4(parts: list[str]) -> bool:
    """Whether these are the numbers of an address. The last one fills the places that are left."""
    if len(parts) > _BYTES or not all(map(_NUMBER.fullmatch, parts)):
        return False
    try:
        *first, last = map(_number, parts)
    except ValueError:
        return False
    return all(number < _BYTE for number in first) and last < _BYTE ** (_BYTES + 1 - len(parts))


def _number(text: str) -> int:
    if text.startswith("0x"):
        return int(text[2:] or "0", 16)
    return int(text, 8 if len(text) > 1 and text.startswith("0") else 10)
