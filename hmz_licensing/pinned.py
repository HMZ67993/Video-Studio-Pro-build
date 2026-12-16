# -*- coding: utf-8 -*-
"""A download session that pins the address it validated.

The problem this closes: a policy check that resolves a hostname to decide "is this public?" and
then hands the same URL to an HTTP client, which resolves it *again*. A hostile DNS answer with a
short TTL can return a public address to the check and a private one to the connection, turning a
link-policy guard into a way to reach 127.0.0.1, the LAN, or a cloud metadata endpoint.

Here the resolution happens once. The checked IP is the IP that is connected to, TLS is verified
against the original hostname (not the IP), and every redirect hop goes through the same path.

The object deliberately looks like the small part of `requests.Session` that
`update_fetch.download_verified` uses, so it can be passed as its `session` argument and the
download code stays untouched.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional
from urllib.parse import urljoin, urlparse

MAX_REDIRECTS = 5
REDIRECT_CODES = (301, 302, 303, 307, 308)


class PinnedError(Exception):
    """The URL, the host policy or the connection was refused. `reason` is safe to log."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason + (f": {detail}" if detail else ""))
        self.reason = reason
        self.detail = detail


def _is_public(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_global
    except ValueError:
        return False


def resolve_pinned(host: str, port: int, *, allow_private: bool = False,
                   resolver=None) -> str:
    """Resolve `host` once and return the single address that will be connected to."""
    name = (host or "").strip().lower().rstrip(".")
    if not name:
        raise PinnedError("no_host")
    if not allow_private and (name == "localhost" or name.endswith(".localhost") or name.endswith(".local")):
        raise PinnedError("non_public_host", name)
    lookup = resolver or socket.getaddrinfo
    try:
        infos = lookup(name, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise PinnedError("dns_failure", type(exc).__name__) from None
    addresses: List[str] = []
    for info in infos:
        address = str(info[4][0])
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise PinnedError("dns_empty", name)
    if not allow_private:
        public = [a for a in addresses if _is_public(a)]
        if not public:
            raise PinnedError("non_public_host", addresses[0])
        return public[0]
    return addresses[0]


@dataclass
class PinnedResponse:
    """The small slice of a requests response that the download path reads."""

    url: str
    status_code: int
    headers: Dict[str, str]
    history: List["PinnedResponse"]
    connection: http.client.HTTPConnection
    raw: Optional[http.client.HTTPResponse] = None

    def iter_content(self, chunk_size: int = 256 * 1024):
        try:
            while True:
                piece = self.raw.read(chunk_size) if self.raw is not None else b""
                if not piece:
                    break
                yield piece
        finally:
            self.close()

    def close(self) -> None:
        try:
            if self.raw is not None:
                self.raw.close()
        except Exception:
            pass
        try:
            self.connection.close()
        except Exception:
            pass

    def __enter__(self) -> "PinnedResponse":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class PinnedSession:
    """A requests-shaped session that connects only to addresses it validated itself."""

    def __init__(self, *, allow_private: bool = False, context: Optional[ssl.SSLContext] = None,
                 resolver=None):
        self.allow_private = allow_private
        self.context = context or ssl.create_default_context()
        self.resolver = resolver

    def _open(self, url: str, timeout: float, headers: Dict[str, str]) -> PinnedResponse:
        parsed = urlparse(url)
        if parsed.scheme.lower() != "https":
            raise PinnedError("not_https", parsed.scheme)
        if parsed.username or parsed.password:
            raise PinnedError("credentials_in_url")
        host = parsed.hostname or ""
        port = parsed.port or 443
        address = resolve_pinned(host, port, allow_private=self.allow_private, resolver=self.resolver)
        connection = http.client.HTTPSConnection(address, port, timeout=timeout, context=self.context)
        # TLS must be verified against the name the user asked for, not the pinned address.
        connection._tls_hostname = host          # honoured by the wrapper below
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        send_headers = {"Host": host, "Accept-Encoding": "identity", **headers}
        try:
            connection.request("GET", path, headers=send_headers)
            raw = connection.getresponse()
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            connection.close()
            raise PinnedError("network", type(exc).__name__) from None
        header_map = {k.lower(): v for k, v in raw.getheaders()}
        return PinnedResponse(url=url, status_code=int(raw.status), headers=header_map,
                              history=[], connection=connection, raw=raw)

    def get(self, url: str, *, stream: bool = True, timeout: float = 30.0,
            headers: Optional[Dict[str, str]] = None, allow_redirects: bool = True,
            **_ignored) -> PinnedResponse:
        history: List[PinnedResponse] = []
        current = url
        for _hop in range(MAX_REDIRECTS + 1):
            response = self._open(current, timeout, dict(headers or {}))
            location = response.headers.get("location", "")
            if not allow_redirects or response.status_code not in REDIRECT_CODES or not location:
                response.history = history
                return response
            response.close()
            history.append(response)
            current = urljoin(current, location)
        raise PinnedError("too_many_redirects", str(MAX_REDIRECTS))


def _install_tls_hostname_patch() -> None:
    """Make HTTPSConnection verify against the hostname we chose, not the pinned IP.

    http.client wraps the socket with `server_hostname=self.host`; when `host` is an IP the
    certificate check fails for a real hostname. The patch swaps in the original name for that one
    connection, and leaves every other connection alone.
    """
    if getattr(http.client.HTTPSConnection, "_hmz_pinned", False):
        return
    original_connect = http.client.HTTPSConnection.connect

    def connect(self):  # type: ignore[no-untyped-def]
        hostname = getattr(self, "_tls_hostname", "")
        if not hostname:
            return original_connect(self)
        self.sock = self._create_connection((self.host, self.port), self.timeout,
                                            self.source_address)
        if self._tunnel_host:
            server_hostname = self._tunnel_host
        else:
            server_hostname = hostname
        self.sock = self._context.wrap_socket(self.sock, server_hostname=server_hostname)

    http.client.HTTPSConnection.connect = connect
    http.client.HTTPSConnection._hmz_pinned = True


_install_tls_hostname_patch()
