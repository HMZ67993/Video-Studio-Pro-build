# -*- coding: utf-8 -*-
"""One pinned-origin HTTPS client for the HMZ licence server.

Rules enforced here, once, for every app:
  * HTTPS only, and the URL is built from the profile's origin - never from data.
  * A redirect that leaves the origin is refused rather than followed.
  * Every request has a deadline; there are no retry loops in this module.
  * Responses are size-capped and must be a JSON object; anything else is an error.
  * Nothing in this module logs a URL, a key, a serial or a device id.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Optional

MAX_RESPONSE_BYTES = 1024 * 1024
DEFAULT_TIMEOUT = 8.0


class TransportError(Exception):
    """Could not reach the server, or the answer was not usable as a JSON object."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code          # "network" | "timeout" | "invalid_response" | "off_origin"
        self.detail = detail


@dataclass(frozen=True)
class Response:
    status: int
    body: Dict[str, Any]


class Transport:
    """The seam the tests replace. `request` returns a Response or raises TransportError."""

    def request(self, method: str, url: str, body: Optional[Dict[str, Any]], timeout: float) -> Response:
        raise NotImplementedError


class HttpsTransport(Transport):
    def __init__(self, origin: str, user_agent: str, max_redirects: int = 0):
        if not origin.lower().startswith("https://"):
            raise ValueError("origin must be https")
        self.origin = origin.rstrip("/")
        self.user_agent = user_agent
        self.max_redirects = max_redirects

    def request(self, method: str, url: str, body: Optional[Dict[str, Any]], timeout: float) -> Response:
        if not url.startswith(self.origin + "/"):
            raise TransportError("off_origin", "refusing a URL outside the pinned origin")
        data = None
        headers = {
            "Accept": "application/json",
            # Desktop clients are not subject to browser CORS, but a same-origin value keeps
            # edge security rules and Worker origin checks deterministic.
            "Origin": self.origin,
            "User-Agent": self.user_agent,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        }
        if body is not None:
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=max(1.0, float(timeout))) as response:
                final = response.geturl() if hasattr(response, "geturl") else url
                if not str(final).startswith(self.origin + "/"):
                    raise TransportError("off_origin", "server redirected off the pinned origin")
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                status = int(getattr(response, "status", 200))
        except urllib.error.HTTPError as exc:
            raw = exc.read(MAX_RESPONSE_BYTES + 1)
            status = int(exc.code)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TransportError("network", type(exc).__name__) from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise TransportError("invalid_response", "response too large")
        try:
            parsed = json.loads(raw.decode("utf-8-sig"), parse_constant=_reject_constant)
        except Exception as exc:
            raise TransportError("invalid_response", "not JSON") from exc
        if not isinstance(parsed, dict):
            raise TransportError("invalid_response", "not a JSON object")
        return Response(status, parsed)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"invalid JSON constant {name}")
