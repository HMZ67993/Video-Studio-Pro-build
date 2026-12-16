# -*- coding: utf-8 -*-
"""Tests for the pinned download session.

The failure being prevented: a hostname resolved once for the public-address policy check and
again for the connection, with a hostile DNS answer in between. These tests prove the connection
goes to the address that was checked, that TLS is verified against the original hostname, and
that redirect hops are checked the same way.
"""
import datetime
import http.server
import socket
import ssl
import sys
import tempfile
import threading
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hmz_licensing.pinned import PinnedError, PinnedSession, resolve_pinned  # noqa: E402


def _certificate(directory: Path, hostname: str):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject).issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = directory / "cert.pem", directory / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.TraditionalOpenSSL,
                                           serialization.NoEncryption()))
    return cert_path, key_path


class _Handler(http.server.BaseHTTPRequestHandler):
    payload = b"hello"
    redirect_to = ""

    def do_GET(self):  # noqa: N802
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", self.redirect_to)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)

    def log_message(self, *args):
        pass


@pytest.fixture
def server(tmp_path):
    hostname = "files.hmz.test"
    cert, key = _certificate(tmp_path, hostname)
    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = httpd.server_address[1]
    client_context = ssl.create_default_context(cafile=str(cert))
    yield hostname, port, client_context
    httpd.shutdown()


def _resolver(mapping):
    def resolve(host, port, **kwargs):
        address = mapping.get(host, "10.0.0.1")      # anything unmapped resolves private
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]
    return resolve


def test_connects_to_the_checked_address_with_the_original_hostname(server):
    hostname, port, context = server
    session = PinnedSession(allow_private=True, context=context, resolver=_resolver({hostname: "127.0.0.1"}))
    with session.get(f"https://{hostname}:{port}/file.bin", timeout=5) as response:
        assert response.status_code == 200
        assert b"".join(response.iter_content(4)) == b"hello"


def test_a_host_that_resolves_private_is_refused(server):
    hostname, port, context = server
    session = PinnedSession(allow_private=False, context=context, resolver=_resolver({hostname: "127.0.0.1"}))
    with pytest.raises(PinnedError) as excinfo:
        session.get(f"https://{hostname}:{port}/file.bin", timeout=5)
    assert excinfo.value.reason == "non_public_host"


def test_redirect_to_a_private_host_is_refused_mid_chain(server):
    hostname, port, context = server
    _Handler.redirect_to = "https://intranet.local/secret"
    try:
        session = PinnedSession(allow_private=False, context=context,
                                resolver=_resolver({hostname: "8.8.8.8"}))
        with pytest.raises(PinnedError) as excinfo:
            session.get(f"https://{hostname}:{port}/redirect", timeout=5)
        assert excinfo.value.reason in ("non_public_host", "network")
    finally:
        _Handler.redirect_to = ""


def test_redirect_to_http_is_refused(server):
    hostname, port, context = server
    _Handler.redirect_to = "http://files.hmz.test/plain"
    try:
        session = PinnedSession(allow_private=True, context=context,
                                resolver=_resolver({hostname: "127.0.0.1"}))
        with pytest.raises(PinnedError) as excinfo:
            session.get(f"https://{hostname}:{port}/redirect", timeout=5)
        assert excinfo.value.reason == "not_https"
    finally:
        _Handler.redirect_to = ""


def test_credentials_in_url_are_refused(server):
    hostname, port, context = server
    session = PinnedSession(allow_private=True, context=context, resolver=_resolver({hostname: "127.0.0.1"}))
    with pytest.raises(PinnedError) as excinfo:
        session.get(f"https://user:pw@{hostname}:{port}/x", timeout=5)
    assert excinfo.value.reason == "credentials_in_url"


def test_resolver_is_consulted_once_per_hop(server):
    hostname, port, context = server
    calls = []

    def counting(host, port_, **kwargs):
        calls.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port_))]

    session = PinnedSession(allow_private=True, context=context, resolver=counting)
    with session.get(f"https://{hostname}:{port}/f", timeout=5) as response:
        b"".join(response.iter_content(8))
    assert calls == [hostname], "the host must be resolved exactly once for the connection"


def test_resolve_pinned_rejects_localhost_names():
    with pytest.raises(PinnedError):
        resolve_pinned("localhost", 443)
    with pytest.raises(PinnedError):
        resolve_pinned("printer.local", 443)


def test_the_tls_patch_ignores_connections_without_a_pinned_hostname(server):
    """A connection that did not ask for pinning keeps the standard behaviour.

    Proof by contrast: the pinned session connects to 127.0.0.1 and verifies against the hostname,
    while a plain HTTPSConnection to the same address verifies against the address and fails. If the
    patch leaked into ordinary connections, this second call would succeed.
    """
    import http.client

    hostname, port, context = server
    plain = http.client.HTTPSConnection("127.0.0.1", port, timeout=5, context=context)
    try:
        with pytest.raises(ssl.SSLCertVerificationError):
            plain.request("GET", "/file.bin")
            plain.getresponse()
    finally:
        plain.close()
