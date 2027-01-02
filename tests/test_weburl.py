"""What is a URL for Copilot. `new URL` of Node 22 gave the same answer for each text here."""

from __future__ import annotations

import pytest

from xchg.weburl import Verdict, check

URLS = [
    "http://a.example/mcp",
    "HTTP://a.example",
    "http:/a/x",
    "http:a",
    " http://a/x",
    "http://a/x y",
    "http://a..b/x",
    "http://é.example/x",
    "http://xn--mnchen-3ya.example/x",
    "http://münchen.example/x",
    "http://例え.example/x",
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
    assert check(text) is Verdict.URL


@pytest.mark.parametrize("text", OTHERS)
def test_another_text_is_no_url(text: str) -> None:
    assert check(text) is Verdict.NO_URL


@pytest.mark.parametrize(
    "host",
    [
        "xn--",
        "xn--a",
        "xn--a-",
        "É.example",
        "\uff45.example",
        "א.example",
        "☃",
        "a\u115fb",
    ],
)
def test_an_international_name_without_a_rule_has_no_answer(host: str) -> None:
    """`new URL` takes some of these and refuses others."""
    assert check(f"http://{host}/mcp") is Verdict.UNCHECKED
