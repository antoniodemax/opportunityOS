"""SSRF-safe client (P1-T15 acceptance 3, SECURITY.md section 9, SEC-SSRF-01..12).

All traffic goes to an `httpx.MockTransport`; DNS is a fake resolver. The socket guard in
conftest.py fails any test that touches the real network.
"""

from __future__ import annotations

import gzip
import socket
import threading
import time
from collections.abc import Callable, Iterator, Sequence

import httpx
import pytest
from app.sources.safe_http import (
    USER_AGENT,
    SafeHttpClient,
    SafeHttpError,
    SafeHttpLimits,
    is_allowed_address,
)

PUBLIC_IP = "93.184.215.14"
PUBLIC_IP6 = "2606:2800:21f:cb07:6820:80da:af6b:8b2c"
HOST = "jobicy.com"
URL = "https://jobicy.com/api/v2/remote-jobs"


class FakeResolver:
    """Returns scripted answers in order; the last answer repeats."""

    def __init__(self, *answers: Sequence[str]) -> None:
        self.answers = [list(a) for a in answers]
        self.calls: list[str] = []

    def __call__(self, host: str, port: int) -> list[str]:
        self.calls.append(host)
        index = min(len(self.calls) - 1, len(self.answers) - 1)
        return self.answers[index]


Handler = Callable[[httpx.Request], httpx.Response]


def resp(
    status: int, content: bytes = b"", headers: dict[str, str] | None = None
) -> httpx.Response:
    """An UNREAD streamed response, like a real transport returns (content= would pre-read)."""
    return httpx.Response(status, headers=headers or {}, stream=httpx.ByteStream(content))


def ok(_: httpx.Request) -> httpx.Response:
    return resp(200, b'{"ok": true}', {"content-type": "application/json"})


def make_client(
    handler: Handler = ok,
    *,
    resolver: FakeResolver | None = None,
    hosts: Sequence[str] = (HOST,),
    limits: SafeHttpLimits | None = None,
    monotonic: Callable[[], float] | None = None,
) -> tuple[SafeHttpClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    kwargs: dict[str, object] = {}
    if monotonic is not None:
        kwargs["monotonic"] = monotonic
    client = SafeHttpClient(
        hosts,
        resolver=resolver or FakeResolver([PUBLIC_IP]),
        transport=httpx.MockTransport(record),
        limits=limits or SafeHttpLimits(),
        **kwargs,  # type: ignore[arg-type]
    )
    return client, seen


def reason_of(exc: pytest.ExceptionInfo[SafeHttpError]) -> str:
    return exc.value.reason


# --- address allowlist ------------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.3.4",
        "192.168.1.1",
        "169.254.169.254",  # cloud metadata
        "100.64.0.1",  # CGNAT
        "0.0.0.0",  # noqa: S104 - test vector
        "255.255.255.255",
        "224.0.0.1",  # multicast
        "192.0.2.10",  # documentation
        "::1",
        "::",
        "fc00::1",
        "fd12:3456::1",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",  # IPv4-mapped
        "::ffff:8.8.8.8",  # mapped form refused even for a public v4
        "2002:7f00:0001::1",  # 6to4 wrapping 127.0.0.1
        "2002:0a00:0001::1",  # 6to4 wrapping 10.0.0.1
        "2002:0808:0808::1",  # 6to4 refused even for a public v4
        "2001:0000:4136:e378:8000:63bf:f5ff:fffe",  # Teredo (client 10.0.0.1 obfuscated)
        "64:ff9b::7f00:1",  # NAT64 wrapping 127.0.0.1
        "64:ff9b:1::a00:1",  # local-use NAT64
        "2001:db8::1",  # documentation
        "not-an-ip",
    ],
)
@pytest.mark.sec("SEC-SSRF-12")
def test_non_global_addresses_are_refused(address: str) -> None:
    assert is_allowed_address(address) is False


@pytest.mark.parametrize("address", [PUBLIC_IP, "8.8.8.8", PUBLIC_IP6])
def test_global_addresses_are_allowed(address: str) -> None:
    assert is_allowed_address(address) is True


# --- URL validation -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://jobicy.com/api/v2/remote-jobs", "scheme_not_https"),
        ("ftp://jobicy.com/x", "scheme_not_https"),
        ("file:///etc/passwd", "scheme_not_https"),
        ("https://evil.example/x", "host_not_allowed"),
        ("https://evil-jobicy.com/x", "host_not_allowed"),
        ("https://jobicy.com.evil.example/x", "host_not_allowed"),
        ("https://api.jobicy.com/x", "host_not_allowed"),  # no suffix match
        ("https://localhost/x", "host_not_allowed"),
        ("https://127.0.0.1/x", "ip_literal"),
        ("https://2130706433/x", "ip_literal"),  # decimal
        ("https://0x7f.0.0.1/x", "ip_literal"),  # hex
        ("https://0177.0.0.1/x", "ip_literal"),  # octal
        ("https://127.1/x", "ip_literal"),  # short form
        ("https://[::1]/x", "ip_literal"),
        ("https://[::ffff:127.0.0.1]/x", "ip_literal"),
        ("https://169.254.169.254/latest/meta-data/", "ip_literal"),
        ("https://jobicy.com@evil.example/x", "userinfo"),
        ("https://user:pw@jobicy.com/x", "userinfo"),
        ("https://jobicy.com:8443/x", "port_not_allowed"),
        ("https://job\ticy.com/x", "malformed_url"),
        ("", "malformed_url"),
    ],
)
@pytest.mark.sec("SEC-SSRF-01")
def test_url_is_refused_before_any_request(url: str, reason: str) -> None:
    resolver = FakeResolver([PUBLIC_IP])
    client, seen = make_client(resolver=resolver)
    with pytest.raises(SafeHttpError) as exc:
        client.get(url)
    assert reason_of(exc) == reason
    assert seen == []
    assert resolver.calls == []


def test_allowed_host_with_explicit_443_and_uppercase_is_accepted() -> None:
    client, seen = make_client()
    response = client.get("https://JOBICY.com:443/api/v2/remote-jobs")
    assert response.status_code == 200
    assert len(seen) == 1


@pytest.mark.parametrize(
    "bad", ["127.0.0.1", "*.jobicy.com", "", "jobicy.com/x", "http://jobicy.com"]
)
def test_allowlist_entries_must_be_plain_host_names(bad: str) -> None:
    with pytest.raises(ValueError, match="allowed host"):
        SafeHttpClient([bad], resolver=FakeResolver([PUBLIC_IP]))


def test_empty_allowlist_is_refused() -> None:
    with pytest.raises(ValueError, match="allowed host"):
        SafeHttpClient([], resolver=FakeResolver([PUBLIC_IP]))


# --- resolution and pinning ---------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        ["10.0.0.1"],
        ["127.0.0.1"],
        ["169.254.169.254"],
        [PUBLIC_IP, "10.0.0.1"],  # a mix containing any blocked address is refused
        ["::ffff:10.0.0.1"],
        ["2002:a00:1::1"],
        [],
    ],
)
@pytest.mark.sec("SEC-SSRF-05")
def test_host_resolving_to_blocked_address_is_refused(answer: list[str]) -> None:
    client, seen = make_client(resolver=FakeResolver(answer))
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) in {"address_not_allowed", "dns_failed"}
    assert seen == []


def test_connects_to_checked_ip_with_original_host_and_sni() -> None:
    client, seen = make_client()
    client.get(URL, params={"count": "200"})
    (request,) = seen
    assert request.url.host == PUBLIC_IP
    assert request.url.scheme == "https"
    assert request.headers["host"] == HOST
    assert request.extensions["sni_hostname"] == HOST
    assert request.url.params["count"] == "200"


def test_ipv6_address_is_bracketed_in_pinned_url() -> None:
    client, seen = make_client(resolver=FakeResolver([PUBLIC_IP6]))
    client.get(URL)
    assert seen[0].url.host == PUBLIC_IP6
    assert seen[0].headers["host"] == HOST


@pytest.mark.sec("SEC-SSRF-06")
def test_dns_rebinding_second_hop_resolving_private_is_refused() -> None:
    def redirect_once(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/start":
            return resp(302, headers={"location": "https://jobicy.com/next"})
        return resp(200)

    resolver = FakeResolver([PUBLIC_IP], ["127.0.0.1"])
    client, seen = make_client(redirect_once, resolver=resolver)
    with pytest.raises(SafeHttpError) as exc:
        client.get("https://jobicy.com/start")
    assert reason_of(exc) == "address_not_allowed"
    assert len(seen) == 1  # the private hop is never requested
    assert resolver.calls == [HOST, HOST]  # resolved again per hop, never cached


def test_dns_failure_is_reported() -> None:
    def broken(host: str, port: int) -> list[str]:
        raise OSError("nxdomain")

    client = SafeHttpClient([HOST], resolver=broken, transport=httpx.MockTransport(ok))
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) == "dns_failed"


# --- redirects ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("location", "reason"),
    [
        ("https://169.254.169.254/latest/meta-data/", "ip_literal"),
        ("https://127.0.0.1/", "ip_literal"),
        ("https://localhost/", "host_not_allowed"),
        ("https://evil.example/", "host_not_allowed"),
        ("http://jobicy.com/downgrade", "scheme_not_https"),
        ("https://jobicy.com@evil.example/", "userinfo"),
    ],
)
@pytest.mark.sec("SEC-SSRF-07")
def test_redirect_targets_are_rechecked(location: str, reason: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return resp(301, headers={"location": location})

    client, seen = make_client(handler)
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) == reason
    assert len(seen) == 1


def test_relative_redirect_on_allowed_host_is_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/a":
            return resp(307, headers={"location": "/b?x=1"})
        return resp(200, b"done")

    client, seen = make_client(handler)
    response = client.get("https://jobicy.com/a")
    assert response.content == b"done"
    assert response.url == "https://jobicy.com/b?x=1"
    assert [r.method for r in seen] == ["GET", "GET"]
    assert seen[1].headers["host"] == HOST


@pytest.mark.sec("SEC-SSRF-07")
def test_redirect_loop_stops_at_three_hops() -> None:
    def loop(request: httpx.Request) -> httpx.Response:
        return resp(302, headers={"location": "https://jobicy.com/loop"})

    client, seen = make_client(loop)
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) == "too_many_redirects"
    assert len(seen) == 4  # original + 3 followed redirects


def test_redirect_without_location_is_refused() -> None:
    client, _ = make_client(lambda r: resp(302))
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) == "bad_redirect"


# --- size and time caps -------------------------------------------------------------------


@pytest.mark.sec("SEC-SSRF-08")
def test_oversized_body_is_refused() -> None:
    client, _ = make_client(
        lambda r: resp(200, b"x" * 2_000),
        limits=SafeHttpLimits(max_body_bytes=1_000),
    )
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) == "body_too_large"


@pytest.mark.sec("SEC-SSRF-08")
def test_gzip_bomb_is_refused_on_decompressed_size() -> None:
    bomb = gzip.compress(b"\0" * 5_000_000)
    assert len(bomb) < 10_000
    client, _ = make_client(
        lambda r: resp(200, bomb, headers={"content-encoding": "gzip"}),
        limits=SafeHttpLimits(max_body_bytes=10_000, max_decoded_bytes=100_000),
    )
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) == "body_too_large"


def test_small_gzip_body_is_decoded() -> None:
    client, _ = make_client(
        lambda r: resp(200, gzip.compress(b'{"a": 1}'), {"content-encoding": "gzip"})
    )
    assert client.get(URL).content == b'{"a": 1}'


def test_unsupported_content_encoding_is_refused() -> None:
    client, _ = make_client(lambda r: resp(200, b"zz", headers={"content-encoding": "br"}))
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) == "unsupported_encoding"


class SlowStream(httpx.SyncByteStream):
    """Each chunk arrives within the read timeout, but the total exceeds the deadline."""

    def __init__(self, clock: list[float]) -> None:
        self.clock = clock

    def __iter__(self) -> Iterator[bytes]:
        for _ in range(100):
            self.clock[0] += 1.0
            yield b"."


@pytest.mark.sec("SEC-SSRF-09")
def test_slow_body_hits_total_deadline() -> None:
    clock = [0.0]
    client, _ = make_client(
        lambda r: httpx.Response(200, stream=SlowStream(clock)),
        limits=SafeHttpLimits(total_timeout_s=10.0),
        monotonic=lambda: clock[0],
    )
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) == "timeout"


def test_transport_timeout_maps_to_timeout_reason() -> None:
    def hang(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    client, _ = make_client(hang)
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) == "timeout"


def test_transport_error_maps_to_transport_reason() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client, _ = make_client(refuse)
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) == "transport_error"


# --- headers, cookies, proxies, method ----------------------------------------------------


@pytest.mark.sec("SEC-SSRF-11")
def test_fixed_user_agent_and_no_cookies_are_sent() -> None:
    def set_cookie(request: httpx.Request) -> httpx.Response:
        return resp(200, headers={"set-cookie": "session=abc; Path=/"})

    client, seen = make_client(set_cookie)
    client.get(URL)
    client.get(URL)
    assert all(r.headers["user-agent"] == USER_AGENT for r in seen)
    assert "cookie" not in seen[1].headers
    assert "authorization" not in seen[0].headers
    assert "@" not in USER_AGENT  # no owner email (B-06)


@pytest.mark.sec("SEC-SSRF-12")
def test_proxy_environment_variables_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://10.0.0.99:3128")
    monkeypatch.setenv("NO_PROXY", "")
    client, seen = make_client()
    client.get(URL)
    # The mock transport (the direct path) saw the request: no proxy mount intercepted it.
    assert len(seen) == 1
    assert seen[0].url.host == PUBLIC_IP


def test_only_get_is_exposed() -> None:
    client, _ = make_client()
    for verb in ("post", "put", "patch", "delete", "request", "send", "stream"):
        assert not hasattr(client, verb)


def test_non_2xx_is_returned_not_raised() -> None:
    client, _ = make_client(lambda r: resp(429, headers={"retry-after": "120"}))
    response = client.get(URL)
    assert response.status_code == 429
    assert response.headers["retry-after"] == "120"


def test_default_resolver_uses_getaddrinfo(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.sources import safe_http

    def fake_getaddrinfo(host: str, port: int, *args: object, **kwargs: object) -> list[object]:
        assert host == HOST
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fe80::1%eth0", port, 0, 2)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    assert safe_http.system_resolver(HOST, 443) == [PUBLIC_IP, "fe80::1"]


# --- review M3: further non-global IPv6 ranges --------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "::ffff:0:7f00:1",  # IPv4-translated (::ffff:0:0:0/96) wrapping 127.0.0.1
        "::ffff:0:808:808",  # IPv4-translated refused even for a public v4
        "fec0::1",  # deprecated site-local
        "fec0:1234::abcd",
        "5f00::1",  # SRv6 SIDs
        "3fff::1",  # documentation (RFC 9637)
        "3fff:fff:ffff::1",
        "2001:20::1",  # ORCHIDv2
        "2001:2f:ffff::1",
    ],
)
@pytest.mark.sec("SEC-SSRF-12")
def test_more_non_global_ipv6_ranges_are_refused(address: str) -> None:
    assert is_allowed_address(address) is False


def test_neighbours_of_blocked_ipv6_ranges_stay_allowed() -> None:
    assert is_allowed_address("2001:4860:4860::8888") is True  # outside 2001::/23
    assert is_allowed_address("2a00:1450:4001::1") is True


# --- review L4: DNS resolution is under the deadline --------------------------------------


@pytest.mark.sec("SEC-SSRF-09")
def test_slow_resolver_hits_total_deadline_fake_clock() -> None:
    clock = [0.0]

    def slow(host: str, port: int) -> list[str]:
        clock[0] += 60.0
        return [PUBLIC_IP]

    client, seen = make_client(
        resolver=FakeResolver([PUBLIC_IP]),
        limits=SafeHttpLimits(total_timeout_s=10.0),
        monotonic=lambda: clock[0],
    )
    client._resolver = slow
    with pytest.raises(SafeHttpError) as exc:
        client.get(URL)
    assert reason_of(exc) == "timeout"
    assert seen == []


@pytest.mark.sec("SEC-SSRF-09")
def test_hanging_resolver_is_abandoned_at_the_deadline() -> None:
    release = threading.Event()

    def hang(host: str, port: int) -> list[str]:
        release.wait(5.0)
        return [PUBLIC_IP]

    client = SafeHttpClient(
        [HOST],
        resolver=hang,
        transport=httpx.MockTransport(ok),
        limits=SafeHttpLimits(total_timeout_s=0.2),
    )
    started = time.monotonic()
    try:
        with pytest.raises(SafeHttpError) as exc:
            client.get(URL)
    finally:
        release.set()
        client.close()
    assert reason_of(exc) == "timeout"
    assert time.monotonic() - started < 2.0
