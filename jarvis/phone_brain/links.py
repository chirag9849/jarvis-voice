"""Fetch one shared link safely: http / https, public addresses only (checked again after
every redirect), no cookies, limits on size and time.

The name is looked up once, every address it gives must be public, and the connection
goes to exactly that address, so a name can't point somewhere else a moment later.
"""
from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
import zlib
from dataclasses import dataclass
from urllib.parse import quote, urljoin, urlsplit

MAX_BYTES = 20_000_000
TOTAL_S = 25.0
STEP_S = 10.0
MAX_REDIRECTS = 5
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_LOCAL = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".home", ".corp", ".intranet")


class Blocked(Exception):
    """Never fetched: a private address, another scheme, too big. The text is for him."""


class NotOpened(Blocked):
    """`allow` said no: the page isn't opened, but the address itself is harmless to keep."""


class Unreachable(Exception):
    """The network or the site failed: worth another try later."""


@dataclass
class Page:
    url: str                    # the final address
    status: int
    ctype: str
    body: bytes


def is_public(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip.sixtofour or ip.teredo or ip in _NAT64:
            return False                        # an old address wrapped in a new one
    return ip.is_global and not ip.is_multicast


def check(url: str) -> tuple[str, str, int, str]:
    """(scheme, host, port, path) of an address that may be fetched, else Blocked."""
    if any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in url):
        raise Blocked("the address is badly formed")
    try:
        p = urlsplit(url)
        port = p.port
        host = (p.hostname or "").rstrip(".").lower()
        if ":" not in host:
            host = host.encode("idna").decode("ascii")
    except ValueError:                          # UnicodeError is one too
        raise Blocked("the address is badly formed") from None
    if p.scheme.lower() not in ("http", "https"):
        raise Blocked("only http and https links are allowed")
    if p.username is not None or p.password is not None:
        raise Blocked("the address has a sign-in in it")
    scheme = p.scheme.lower()
    if port not in (None, 80, 443):
        raise Blocked("the address uses an unusual port")
    try:
        ipaddress.ip_address(host)
        if not is_public(host):
            raise Blocked("that is a private or local address")
    except ValueError:
        # "intranet", "2130706433" and "0x7f.1" are names for this PC or his own network.
        if "." not in host or host.endswith(_LOCAL) or not host.rsplit(".", 1)[1][:1].isalpha():
            raise Blocked("that is a private or local address") from None
    path = quote(p.path or "/", safe="/%:@!$&'()*+,;=~-._")
    if p.query:
        path += "?" + quote(p.query, safe="/%:@!$&'()*+,;=~-._?")
    return scheme, host, port or (443 if scheme == "https" else 80), path


def _look_up(host: str, port: int) -> list[str]:
    return [i[4][0] for i in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)]


def connect(scheme: str, host: str, ip: str, port: int, timeout: float,
            cafile: str | None = None) -> http.client.HTTPConnection:
    """A connection to exactly `ip`, a checked address: `host` is not looked up again. The
    certificate, SNI and the Host header http.client writes are still `host`'s."""
    sock = socket.create_connection((ip, port), timeout=timeout)
    if scheme == "https":
        try:
            sock = ssl.create_default_context(cafile=cafile).wrap_socket(sock, server_hostname=host)
        except BaseException:
            sock.close()
            raise
    conn = http.client.HTTPConnection(host, port)
    conn.default_port = 443 if scheme == "https" else 80
    conn.sock = sock
    return conn


def _get(scheme: str, host: str, ip: str, port: int, path: str, deadline: float):
    """One GET to exactly `ip`. Returns (status, headers, body)."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise Unreachable("the site took too long")
    conn = connect(scheme, host, ip, port, min(STEP_S, left))
    sock = conn.sock                            # http.client lets go of it early
    try:
        shown = f"[{host}]" if ":" in host else host
        conn.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
        for k, v in (("Host", shown), ("User-Agent", "Mozilla/5.0"), ("Accept-Encoding", "identity"),
                     ("Accept", "text/html,application/pdf;q=0.9,*/*;q=0.5"), ("Connection", "close")):
            conn.putheader(k, v)
        conn.endheaders()
        r = conn.getresponse()
        parts, size = [], 0
        while chunk := r.read1(65536):
            size += len(chunk)
            if size > MAX_BYTES:
                raise Blocked("the page is over 20 MB")
            if time.monotonic() > deadline:
                raise Unreachable("the site took too long")
            parts.append(chunk)
        return r.status, {k.lower(): v for k, v in r.getheaders()}, b"".join(parts)
    finally:
        sock.close()


def _unpacked(body: bytes, how: str) -> bytes:
    """Some sites zip the page even when asked not to; a tiny zip can't grow past the limit."""
    how = how.strip().lower()
    if how in ("", "identity"):
        return body
    if how not in ("gzip", "x-gzip", "deflate"):
        raise Unreachable("the page came in a form I can't read")
    d = zlib.decompressobj(47)
    try:
        out = d.decompress(body, MAX_BYTES + 1)
    except zlib.error:
        raise Unreachable("the page came damaged") from None
    if len(out) > MAX_BYTES:
        raise Blocked("the page is over 20 MB")
    return out


def fetch(url: str, *, allow=lambda url: True, look_up=_look_up, get=_get) -> Page:
    """`allow(url)` may refuse more addresses (Second Brain's own list). It is asked again
    for every redirect. `look_up` and `get` are replaced in the tests."""
    deadline = time.monotonic() + TOTAL_S
    for _ in range(MAX_REDIRECTS + 1):
        scheme, host, port, path = check(url)
        if not allow(url):
            raise NotOpened("that page needs a sign-in or does something when opened, so I didn't open it")
        try:
            ips = look_up(host, port)
        except (OSError, UnicodeError):
            raise Unreachable("the site's name wasn't found") from None
        if not ips or not all(is_public(ip) for ip in ips):
            raise Blocked("that is a private or local address")
        try:
            status, headers, body = get(scheme, host, ips[0], port, path, deadline)
        except (OSError, http.client.HTTPException) as e:
            raise Unreachable(f"the site didn't answer ({type(e).__name__})") from None
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            url = urljoin(url, headers["location"].strip())
            continue
        return Page(url, status, headers.get("content-type", ""),
                    _unpacked(body, headers.get("content-encoding", "")))
    raise Blocked("the link jumps around too many times")
