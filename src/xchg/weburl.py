"""The one answer to whether a text is a URL by the rules of the web.

Copilot checks the URL of an MCP server with them, and reads no server of the file when one fails.
The rules are those of https://url.spec.whatwg.org, and the standard library has other ones.
"""

from __future__ import annotations

import re
from ipaddress import AddressValueError, IPv6Address
from typing import TYPE_CHECKING, Final
from urllib.parse import unquote_to_bytes

if TYPE_CHECKING:
    from collections.abc import Callable

_SCHEME: Final = re.compile(r"([a-z][a-z0-9+.-]*):(.*)", re.ASCII | re.IGNORECASE | re.DOTALL)
_WITH_HOST: Final = frozenset({"http", "https", "ws", "wss", "ftp"})
_EDGES: Final = "".join(map(chr, range(0x21)))
_NOT_IN_A_HOST: Final = re.compile(r"[\x00\t\n\r #/:<>?@\[\\\]^|]")
_NOT_IN_A_DOMAIN: Final = re.compile(r"[\x00-\x20\x7f#%/:<>?@\[\\\]^|]")
_NUMBER: Final = re.compile(r"[0-9]+|0x[0-9a-f]*", re.ASCII)
_DRIVE: Final = re.compile(r"[a-z][:|]", re.ASCII | re.IGNORECASE)
_LAST_PORT: Final = 2**16 - 1
_BYTE: Final = 2**8
_BYTES: Final = 4


def is_url(text: str) -> bool:
    """Whether `new URL(text)` of JavaScript gives a URL.

    Not checked: the letters of an international domain name, also one that starts with `xn--`.
    """
    found = _SCHEME.fullmatch(re.sub(r"[\t\n\r]", "", text.strip(_EDGES)))
    if found is None:
        return False
    scheme, rest = found[1].lower(), found[2]
    if scheme in _WITH_HOST:
        authority = re.split(r"[/\\?#]", rest.lstrip("/\\"), maxsplit=1)[0]
        return _is_authority(authority, _is_domain)
    if scheme == "file":
        slashes = re.fullmatch(r"[/\\]{2}([^/\\?#]*).*", rest, re.DOTALL)
        host = "" if slashes is None else slashes[1]
        return not host or _DRIVE.fullmatch(host) is not None or _is_name(host, _is_domain)
    if not rest.startswith("//"):
        return True
    authority = re.split(r"[/?#]", rest[2:], maxsplit=1)[0]
    return not authority or _is_authority(authority, _is_opaque)


def _is_authority(text: str, is_name: Callable[[str], bool]) -> bool:
    """Whether the text is a host, with or without a user and a port."""
    place = text.rpartition("@")[2]
    found = re.fullmatch(r"(\[[^\]]*\]|[^:\[]*[^:]*)(?::([0-9]*))?", place, re.ASCII | re.DOTALL)
    if found is None or not found[1]:
        return False
    port = (found[2] or "").lstrip("0")
    in_range = len(port) <= len(str(_LAST_PORT)) and int(port or 0) <= _LAST_PORT
    return in_range and _is_name(found[1], is_name)


def _is_name(host: str, is_name: Callable[[str], bool]) -> bool:
    return _is_ipv6(host) or is_name(host)


def _is_ipv6(host: str) -> bool:
    if not (host.startswith("[") and host.endswith("]")) or "%" in host:
        return False
    try:
        _ = IPv6Address(host[1:-1])
    except AddressValueError:
        return False
    return True


def _is_opaque(host: str) -> bool:
    return _NOT_IN_A_HOST.search(host) is None


def _is_domain(host: str) -> bool:
    try:
        name = unquote_to_bytes(host).decode().lower()
    except UnicodeError:
        return False
    if not name or _NOT_IN_A_DOMAIN.search(name):
        return False
    labels = name.removesuffix(".").split(".")
    return _NUMBER.fullmatch(labels[-1]) is None or _is_ipv4(labels)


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
