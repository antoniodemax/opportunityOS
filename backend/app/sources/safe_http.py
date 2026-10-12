"""SSRF-safe outbound HTTP for source adapters (P1-T15 acceptance 3, SECURITY.md section 9).

The ONLY way source code makes outbound HTTP. Controls, one per NFR-SEC-5 bullet:

1. https only, port 443 only, no userinfo, no IP literal in any form (dotted, decimal, octal,
   hex, short, IPv6), host must be an EXACT member of the register's `allowed_hosts`.
2. DNS is resolved here, on every hop; EVERY returned address must pass `is_allowed_address`
   (an `ipaddress.is_global` ALLOWLIST that additionally refuses IPv4-mapped, 6to4, Teredo,
   NAT64 and multicast). The request is then sent to the checked IP with the original Host
   header and TLS SNI/hostname verification, so a second DNS answer cannot rebind it.
3. Redirects are manual, at most `max_redirects` (3), and every hop is re-validated from
   step 1. Only GET exists; there is no method parameter.
4. Caps: connect/read timeouts, a total deadline across hops and body chunks, a raw body cap
   and a decoded (gzip) body cap. Other content encodings are refused.
5. `trust_env=False` (SEC-SSRF-12): proxy variables, netrc and SSL_CERT_FILE are ignored. No
   cookies are kept or sent, no ambient credentials, a fixed User-Agent without any personal
   contact string (B-06).

Non-2xx responses (400, 429, 5xx) are returned, not raised: the adapter decides what they
mean. Every refusal raises `SafeHttpError` with a stable `reason` code.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import time
import zlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from urllib.parse import SplitResult, urljoin, urlsplit

import httpx

USER_AGENT = "OpportunityOS-ingest/0.1 (job-source adapter; contact: none)"

Resolver = Callable[[str, int], Sequence[str]]

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_LDH_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST_RE = re.compile(rf"^{_LDH_LABEL}(?:\.{_LDH_LABEL})+$")
# A final label that is numeric (decimal/octal) or hex means the resolver library would treat
# the name as an IPv4 literal (inet_aton forms such as 2130706433, 0x7f.0.0.1, 127.1).
_NUMERIC_LABEL = re.compile(r"^(?:0x[0-9a-f]*|[0-9]+)$")
_FORBIDDEN_CHARS = re.compile(r"[\x00-\x20\x7f-\x9f\\]")

_BLOCKED_V6_NETS = (
    ipaddress.IPv6Network("2002::/16"),  # 6to4: embeds an arbitrary IPv4
    ipaddress.IPv6Network("2001::/32"),  # Teredo: embeds an obfuscated IPv4
    ipaddress.IPv6Network("64:ff9b::/96"),  # NAT64 well-known prefix
    ipaddress.IPv6Network("64:ff9b:1::/48"),  # NAT64 local-use prefix
    ipaddress.IPv6Network("::ffff:0:0/96"),  # IPv4-mapped
    ipaddress.IPv6Network("::/96"),  # deprecated IPv4-compatible
    ipaddress.IPv6Network("::ffff:0:0:0/96"),  # IPv4-translated (RFC 2765)
    ipaddress.IPv6Network("fec0::/10"),  # deprecated site-local
    ipaddress.IPv6Network("5f00::/16"),  # SRv6 SIDs (RFC 9602)
    ipaddress.IPv6Network("3fff::/20"),  # documentation (RFC 9637)
    ipaddress.IPv6Network("2001:20::/28"),  # ORCHIDv2
)


class SafeHttpError(Exception):
    """A request refused or aborted by a safety control. `reason` is a stable code."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class SafeHttpLimits:
    connect_timeout_s: float = 5.0
    read_timeout_s: float = 15.0
    total_timeout_s: float = 30.0
    max_body_bytes: int = 5_000_000
    max_decoded_bytes: int = 20_000_000
    max_redirects: int = 3


@dataclass(frozen=True, slots=True)
class SafeResponse:
    status_code: int
    headers: Mapping[str, str]  # lower-case names
    content: bytes
    url: str  # the logical URL (host name, not the pinned IP) of the final hop


def is_allowed_address(address: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Allowlist: only globally routable unicast addresses that do not embed another IPv4."""
    try:
        ip = ipaddress.ip_address(address) if isinstance(address, str) else address
    except ValueError:
        return False
    if ip.is_multicast or not ip.is_global:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.scope_id is not None:
            return False
        if any(ip in net for net in _BLOCKED_V6_NETS):
            return False
    return True


def system_resolver(host: str, port: int) -> list[str]:
    """Resolve with the OS resolver; scope ids are dropped (and such addresses fail the check)."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    out: list[str] = []
    for info in infos:
        address = str(info[4][0]).split("%", 1)[0]
        if address not in out:
            out.append(address)
    return out


def _normalize_host(raw: str) -> str:
    """Lower-case IDNA A-label form, or raise ValueError."""
    host = raw.strip().rstrip(".").lower()
    if not host:
        raise ValueError("empty host")
    return host.encode("idna").decode("ascii")


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return bool(_NUMERIC_LABEL.match(host.rsplit(".", 1)[-1]))
    return True


@dataclass(frozen=True, slots=True)
class _Target:
    host: str
    url: str  # logical URL with host name
    parts: SplitResult


class SafeHttpClient:
    """GET-only client bound to an exact host allowlist. Use as a context manager or close()."""

    def __init__(
        self,
        allowed_hosts: Iterable[str],
        *,
        resolver: Resolver = system_resolver,
        transport: httpx.BaseTransport | None = None,
        limits: SafeHttpLimits | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        hosts: set[str] = set()
        for entry in allowed_hosts:
            try:
                host = _normalize_host(entry)
            except (ValueError, UnicodeError) as exc:
                raise ValueError(f"invalid allowed host {entry!r}") from exc
            if not _HOST_RE.match(host) or _is_ip_literal(host):
                raise ValueError(f"invalid allowed host {entry!r}")
            hosts.add(host)
        if not hosts:
            raise ValueError("at least one allowed host is required")
        self._allowed = frozenset(hosts)
        self._resolver = resolver
        self._limits = limits or SafeHttpLimits()
        self._monotonic = monotonic
        self._timeout = httpx.Timeout(
            connect=self._limits.connect_timeout_s,
            read=self._limits.read_timeout_s,
            write=self._limits.read_timeout_s,
            pool=self._limits.connect_timeout_s,
        )
        # DNS runs in a worker thread so a hanging resolver cannot outlive the deadline (L4).
        self._dns = ThreadPoolExecutor(max_workers=2, thread_name_prefix="safe-http-dns")
        self._client = httpx.Client(
            transport=transport or httpx.HTTPTransport(verify=True, trust_env=False, retries=0),
            trust_env=False,
            follow_redirects=False,
            timeout=self._timeout,
        )

    @property
    def allowed_hosts(self) -> frozenset[str]:
        return self._allowed

    def close(self) -> None:
        self._client.close()
        self._dns.shutdown(wait=False, cancel_futures=True)

    def __enter__(self) -> SafeHttpClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- validation ---------------------------------------------------------------------

    def _validate(self, url: str) -> _Target:
        if not url or len(url) > 4096 or _FORBIDDEN_CHARS.search(url):
            raise SafeHttpError("malformed_url")
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError as exc:
            raise SafeHttpError("malformed_url") from exc
        if parts.scheme.lower() != "https":
            raise SafeHttpError("scheme_not_https")
        if "@" in parts.netloc or parts.username is not None or parts.password is not None:
            raise SafeHttpError("userinfo")
        if port not in (None, 443):
            raise SafeHttpError("port_not_allowed")
        raw_host = parts.hostname or ""
        if not raw_host:
            raise SafeHttpError("malformed_url")
        if _is_ip_literal(raw_host):
            raise SafeHttpError("ip_literal")
        try:
            host = _normalize_host(raw_host)
        except (ValueError, UnicodeError) as exc:
            raise SafeHttpError("malformed_url") from exc
        if host not in self._allowed:
            raise SafeHttpError("host_not_allowed", host)
        path = parts.path or "/"
        logical = f"https://{host}{path}" + (f"?{parts.query}" if parts.query else "")
        return _Target(host=host, url=logical, parts=parts)

    def _resolve_checked(self, host: str, deadline: float) -> str:
        remaining = deadline - self._monotonic()
        if remaining <= 0:
            raise SafeHttpError("timeout", "total deadline exceeded")
        future = self._dns.submit(self._resolver, host, 443)
        try:
            addresses = list(future.result(timeout=remaining))
        except FutureTimeout as exc:
            future.cancel()
            raise SafeHttpError("timeout", "dns") from exc
        except OSError as exc:
            raise SafeHttpError("dns_failed", host) from exc
        self._check_deadline(deadline)
        if not addresses:
            raise SafeHttpError("dns_failed", host)
        # Refuse the whole answer if ANY address is blocked (no "pick the good one").
        for address in addresses:
            if not is_allowed_address(address):
                raise SafeHttpError("address_not_allowed", host)
        return addresses[0]

    # --- request ------------------------------------------------------------------------

    def get(self, url: str, params: Mapping[str, str] | None = None) -> SafeResponse:
        deadline = self._monotonic() + self._limits.total_timeout_s
        target = self._validate(url)
        if params:
            merged = httpx.URL(target.url).copy_merge_params(dict(params))
            target = self._validate(str(merged))
        redirects = 0
        while True:
            self._check_deadline(deadline)
            ip = self._resolve_checked(target.host, deadline)
            status, headers, body = self._send_once(target, ip, deadline)
            if status not in _REDIRECT_STATUSES:
                return SafeResponse(status, headers, body, target.url)
            location = headers.get("location")
            if not location:
                raise SafeHttpError("bad_redirect")
            if redirects >= self._limits.max_redirects:
                raise SafeHttpError("too_many_redirects")
            redirects += 1
            target = self._validate(urljoin(target.url, location.strip()))

    def _check_deadline(self, deadline: float) -> None:
        if self._monotonic() > deadline:
            raise SafeHttpError("timeout", "total deadline exceeded")

    def _send_once(
        self, target: _Target, ip: str, deadline: float
    ) -> tuple[int, dict[str, str], bytes]:
        pinned = httpx.URL(target.url).copy_with(host=ip)
        request = httpx.Request(
            "GET",
            pinned,
            headers={
                "Host": target.host,
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
            },
            extensions={"sni_hostname": target.host, "timeout": self._timeout.as_dict()},
        )
        try:
            response = self._client.send(request, stream=True)
        except httpx.TimeoutException as exc:
            raise SafeHttpError("timeout") from exc
        except httpx.HTTPError as exc:
            raise SafeHttpError("transport_error", type(exc).__name__) from exc
        try:
            headers = {k.lower(): v for k, v in response.headers.items()}
            body = self._read_body(response, headers, deadline)
            return response.status_code, headers, body
        finally:
            response.close()
            self._client.cookies.clear()

    def _read_body(
        self, response: httpx.Response, headers: Mapping[str, str], deadline: float
    ) -> bytes:
        encoding = headers.get("content-encoding", "identity").strip().lower()
        if encoding not in ("identity", "gzip", ""):
            raise SafeHttpError("unsupported_encoding", encoding)
        declared = headers.get("content-length", "")
        if declared.isdigit() and int(declared) > self._limits.max_body_bytes:
            raise SafeHttpError("body_too_large")
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
        cap = self._limits.max_decoded_bytes
        raw_total = 0
        out = bytearray()
        try:
            for chunk in response.iter_raw():
                self._check_deadline(deadline)
                raw_total += len(chunk)
                if raw_total > self._limits.max_body_bytes:
                    raise SafeHttpError("body_too_large")
                if decoder is None:
                    out += chunk
                    continue
                data = chunk
                while data:
                    out += decoder.decompress(data, cap - len(out) + 1)
                    if len(out) > cap:
                        raise SafeHttpError("body_too_large", "decoded")
                    data = decoder.unconsumed_tail
            if decoder is not None:
                out += decoder.flush(cap - len(out) + 1)
                if len(out) > cap:
                    raise SafeHttpError("body_too_large", "decoded")
        except httpx.TimeoutException as exc:
            raise SafeHttpError("timeout") from exc
        except zlib.error as exc:
            raise SafeHttpError("bad_encoding") from exc
        except httpx.HTTPError as exc:
            raise SafeHttpError("transport_error", type(exc).__name__) from exc
        return bytes(out)
