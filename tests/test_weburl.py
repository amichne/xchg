"""What is a URL for Copilot. `new URL` of Node 22 gave the same answer for each text here."""

from __future__ import annotations

import pytest

from xchg.weburl import is_url

URLS = [
    "http://a.example/mcp",
    "HTTP://a.example",
    "http:/a/x",
    "http:a",
    " http://a/x",
    "http://a/x y",
    "http://a..b/x",
    "http://é.example/x",
    "http://u:p@127.0.0.1:9/x",
    "http://a:65535",
    "http://a:/x",
    "http://[::1]:9/x",
    "http://0x7f.1/x",
    "http://127.1",
    "http://%41/x",
    "http://${HOST}:8080/x",
    "http://$HOST/x",
    "http://a/${NAME}:-x",
    "ftp://a.example/x",
    "foo:bar",
    "foo:",
    "foo://a%20b",
    "http://a:" + "0" * 5000 + "80/x",
    "file:a b",
    "file:///a b",
    "file://a.example/x",
    "file://C:/x",
    "file://c|/x",
    "file:/x",
    "file:",
]
OTHERS = [
    "",
    "nope",
    "a.example/mcp",
    "${BASE}/mcp",
    "$BASE/mcp",
    "http://",
    "http:///",
    "http://u@/x",
    "http://:80/x",
    "http://a b/x",
    "http://a%20b/x",
    "http://%80/x",
    "http://a<b/x",
    "http://a|b/x",
    "http://a:65536",
    "http://a:${PORT}/x",
    "http://${HOST:-localhost}:8080/x",
    "http://1.2.3.999/x",
    "http://1.2.3.4.5/x",
    "http://256.1.1.1/x",
    "http://08/x",
    "http://[::1/x",
    "http://[::g]/x",
    "http://[::1%eth0]/x",
    "foo://a b",
    "é:x",
    "http://a:" + "9" * 5000,
    "http://[::1]a/x",
    "file://a b",
    "file://a:1/x",
    "file://u@a/x",
    "file://${HOST:-a}/x",
]


@pytest.mark.parametrize("text", URLS)
def test_a_url_of_the_web_is_one(text: str) -> None:
    assert is_url(text)


@pytest.mark.parametrize("text", OTHERS)
def test_another_text_is_no_url(text: str) -> None:
    assert not is_url(text)
