"""Tests for the extracted verified-download module. Run: python test_hmz_update_fetch.py"""
import base64
import functools
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hmz_licensing.update_fetch as H

PREFIX = b"HMZ-UPDATE-MANIFEST-V2\n"


def _keypair():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    private = Ed25519PrivateKey.generate()
    raw = private.public_key().public_bytes(serialization.Encoding.Raw,
                                            serialization.PublicFormat.Raw)
    return private, base64.b64encode(raw).decode()


def _sign(private, manifest: dict, prefix: bytes = PREFIX) -> str:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: F401
    message = prefix + H.canonical_json(manifest)
    return base64.b64encode(private.sign(message)).decode()


class CanonicalTests(unittest.TestCase):
    def test_keys_are_sorted_and_separators_compact(self):
        self.assertEqual(H.canonical_json({"b": 1, "a": [True, None, "x"]}),
                         b'{"a":[true,null,"x"],"b":1}')

    def test_a_float_is_refused(self):
        with self.assertRaises(ValueError):
            H.canonical_json({"price": 1.5})

    def test_a_non_string_key_is_refused(self):
        with self.assertRaises(ValueError):
            H.canonical_json({1: "x"})


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.private, self.public = _keypair()
        self.manifest = {"schema_version": 2, "product_code": "ITP", "version": "2.8.4",
                         "download_url": "https://example.com/ITP.zip", "sha256": "a" * 64,
                         "size_bytes": 10, "notes": {"ar": "ن", "en": "n"},
                         "mandatory": False}

    def payload(self, manifest=None):
        manifest = dict(manifest or self.manifest)
        return {**manifest, "signature_algorithm": "Ed25519",
                "signature": _sign(self.private, manifest)}

    def verify(self, payload, **kwargs):
        return H.verify_manifest(payload, self.public, prefix=PREFIX, product_code="ITP", **kwargs)

    def test_a_good_manifest_is_accepted(self):
        manifest = self.verify(self.payload())
        self.assertEqual(manifest["version"], "2.8.4")
        self.assertNotIn("signature", manifest)

    def test_a_tampered_field_is_rejected(self):
        payload = self.payload()
        payload["version"] = "9.9.9"
        with self.assertRaises(H.ManifestError) as caught:
            self.verify(payload)
        self.assertEqual(caught.exception.reason, "signature_invalid")

    def test_a_manifest_for_another_product_is_rejected(self):
        payload = self.payload({**self.manifest, "product_code": "OMNI"})
        with self.assertRaises(H.ManifestError) as caught:
            self.verify(payload)
        self.assertEqual(caught.exception.reason, "product_mismatch")

    def test_a_missing_signature_is_rejected(self):
        payload = self.payload()
        payload.pop("signature")
        with self.assertRaises(H.ManifestError) as caught:
            self.verify(payload)
        self.assertEqual(caught.exception.reason, "signature_missing")

    def test_a_wrong_algorithm_is_rejected(self):
        payload = self.payload()
        payload["signature_algorithm"] = "RSA"
        with self.assertRaises(H.ManifestError):
            self.verify(payload)

    def test_a_required_field_must_be_present(self):
        manifest = {k: v for k, v in self.manifest.items() if k != "sha256"}
        with self.assertRaises(H.ManifestError) as caught:
            self.verify(self.payload(manifest), required=("sha256",))
        self.assertEqual(caught.exception.reason, "field_missing")

    def test_a_float_in_the_manifest_makes_it_unverifiable(self):
        payload = self.payload()
        payload["size_bytes"] = 10.0            # a float the server would never sign
        with self.assertRaises(H.ManifestError) as caught:
            self.verify(payload)
        self.assertEqual(caught.exception.reason, "manifest_not_canonical")

    def test_an_unknown_extra_field_is_kept_and_still_verifies(self):
        manifest = {**self.manifest, "future_field": {"x": 1}}
        self.assertEqual(self.verify(self.payload(manifest))["future_field"], {"x": 1})

    def test_a_signature_from_another_key_is_rejected(self):
        other_private, _ = _keypair()
        payload = {**self.manifest, "signature_algorithm": "Ed25519",
                   "signature": _sign(other_private, self.manifest)}
        with self.assertRaises(H.ManifestError):
            self.verify(payload)

    def test_verify_ed25519_never_raises_on_junk(self):
        self.assertFalse(H.verify_ed25519(b"x", "not base64 !!", self.public))
        self.assertFalse(H.verify_ed25519(b"x", "", self.public))


class UrlPolicyTests(unittest.TestCase):
    def test_only_https_with_a_host_and_no_credentials(self):
        self.assertTrue(H.safe_https_url("https://example.com/a.zip"))
        self.assertFalse(H.safe_https_url("http://example.com/a.zip"))
        self.assertFalse(H.safe_https_url("https://user:pass@example.com/a.zip"))
        self.assertFalse(H.safe_https_url("ftp://example.com/a.zip"))
        self.assertFalse(H.safe_https_url(""))

    def test_private_targets_are_not_public(self):
        for host in ("127.0.0.1", "10.0.0.5", "192.168.1.4", "localhost", "box.local", "169.254.1.1"):
            self.assertFalse(H.host_is_public(host), host)
        self.assertTrue(H.host_is_public("example.com"))
        self.assertTrue(H.host_is_public("127.0.0.1", allow_private=True))

    def test_a_redirect_off_https_is_caught(self):
        class Hop:
            def __init__(self, url):
                self.url = url

        class Response:
            def __init__(self, history, url):
                self.history, self.url = history, url

        self.assertTrue(H.chain_is_https(Response([Hop("https://a.example.com/x")],
                                                 "https://b.example.com/y")))
        self.assertFalse(H.chain_is_https(Response([Hop("http://a.example.com/x")],
                                                  "https://b.example.com/y")))
        self.assertFalse(H.chain_is_https(Response([Hop("https://a.example.com/x")],
                                                  "https://127.0.0.1/y")))


class _Server:
    """A local HTTP server for the streaming paths; loopback is allowed in the tests only."""

    def __init__(self, directory):
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fetch-test-"))
        self.served = self.tmp / "served"
        self.served.mkdir()
        self.payload = os.urandom(300 * 1024)
        (self.served / "app.zip").write_bytes(self.payload)
        self.server = _Server(self.served)
        self.url = self.server.base + "/app.zip"
        import hashlib
        self.sha = hashlib.sha256(self.payload).hexdigest()
        self.out = self.tmp / "out"

    def tearDown(self):
        self.server.close()

    def leftovers(self):
        """Anything left in the destination folder, including a .part file."""
        return sorted(self.out.iterdir()) if self.out.exists() else []

    def get(self, **kwargs):
        kwargs.setdefault("allow_insecure", True)
        return H.download_verified(self.url, kwargs.pop("sha256", self.sha),
                                   kwargs.pop("size_bytes", len(self.payload)), self.out,
                                   user_agent="test/1", **kwargs)

    def test_a_matching_file_is_kept(self):
        seen = []
        path = self.get(progress=lambda done, total: seen.append((done, total)))
        self.assertTrue(path.exists())
        self.assertEqual(path.read_bytes(), self.payload)
        self.assertEqual(self.leftovers(), [path for path in self.leftovers() if not path.name.endswith(".part")])
        self.assertTrue(seen and seen[-1][0] == len(self.payload))

    def test_a_hash_mismatch_leaves_nothing_behind(self):
        with self.assertRaises(H.DownloadError) as caught:
            self.get(sha256="b" * 64)
        self.assertEqual(caught.exception.reason, "sha256_mismatch")
        self.assertEqual(self.leftovers(), [])

    def test_a_size_mismatch_leaves_nothing_behind(self):
        with self.assertRaises(H.DownloadError) as caught:
            self.get(size_bytes=len(self.payload) + 5)
        self.assertEqual(caught.exception.reason, "size_mismatch")
        self.assertEqual(self.leftovers(), [])

    def test_cancelling_leaves_nothing_behind(self):
        with self.assertRaises(H.DownloadError) as caught:
            self.get(cancel=lambda: True)
        self.assertEqual(caught.exception.reason, "cancelled")
        self.assertEqual(self.leftovers(), [])

    def test_a_file_over_the_cap_is_refused_while_streaming(self):
        with self.assertRaises(H.DownloadError) as caught:
            self.get(max_bytes=64 * 1024)
        self.assertIn(caught.exception.reason, ("too_large", "size_out_of_range"))
        self.assertEqual(self.leftovers(), [])

    def test_a_missing_file_reports_the_status(self):
        self.url = self.server.base + "/nope.zip"
        with self.assertRaises(H.DownloadError) as caught:
            self.get()
        self.assertEqual(caught.exception.reason, "http_status")
        self.assertEqual(self.leftovers(), [])

    def test_plain_http_is_refused_before_any_request(self):
        with self.assertRaises(H.DownloadError) as caught:
            H.download_verified(self.url, self.sha, len(self.payload), self.out,
                                user_agent="test/1")      # a shipped client: no relaxation
        self.assertEqual(caught.exception.reason, "not_https")

    def test_a_loopback_target_is_refused_unless_explicitly_allowed(self):
        with self.assertRaises(H.DownloadError) as caught:
            H.download_verified(self.url, self.sha, len(self.payload), self.out,
                                user_agent="test/1")          # allow_private defaults to False
        self.assertIn(caught.exception.reason, ("not_https", "non_public_host"))

    def test_an_existing_file_is_never_overwritten(self):
        first = self.get()
        second = self.get()
        self.assertNotEqual(first, second)
        self.assertIn("(1)", second.name)
        self.assertTrue(first.exists() and second.exists())


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.private, self.public = _keypair()
        self.tmp = Path(tempfile.mkdtemp(prefix="fetch-cache-"))
        self.cache = H.ManifestCache(self.tmp / "manifest.json")
        self.manifest = {"schema_version": 2, "product_code": "ITP", "version": "2.8.4"}
        self.payload = {**self.manifest,
                        "signature_algorithm": "Ed25519",
                        "signature": _sign(self.private, self.manifest)}

    def verify(self, payload):
        return H.verify_manifest(payload, self.public, prefix=PREFIX, product_code="ITP")

    def test_a_saved_manifest_loads_back(self):
        self.cache.save(self.payload)
        self.assertEqual(self.cache.load(self.verify)["version"], "2.8.4")

    def test_a_tampered_cache_is_deleted_and_treated_as_absent(self):
        self.cache.save(self.payload)
        data = json.loads(self.cache.path.read_text())
        data["version"] = "9.9.9"
        self.cache.path.write_text(json.dumps(data))
        self.assertIsNone(self.cache.load(self.verify))
        self.assertFalse(self.cache.path.exists())

    def test_junk_is_deleted(self):
        self.cache.path.parent.mkdir(parents=True, exist_ok=True)
        self.cache.path.write_bytes(b"\x00" * 8)
        self.assertIsNone(self.cache.load(self.verify))
        self.assertFalse(self.cache.path.exists())

    def test_an_oversized_cache_is_deleted(self):
        self.cache.path.parent.mkdir(parents=True, exist_ok=True)
        self.cache.path.write_bytes(b"x" * (1024 * 1024 + 10))
        self.assertIsNone(self.cache.load(self.verify))
        self.assertFalse(self.cache.path.exists())


class SecondPassTests(unittest.TestCase):
    """Cases the adversarial pass found: wrong types, a broken destination, a slow trickle."""

    def setUp(self):
        self.private, self.public = _keypair()
        self.tmp = Path(tempfile.mkdtemp(prefix="fetch-2nd-"))

    def test_the_declared_size_must_be_a_real_integer(self):
        for bad in (10.0, True, "10"):
            with self.assertRaises(H.DownloadError) as caught:
                H.download_verified("https://example.com/a.zip", "a" * 64, bad, self.tmp,
                                    user_agent="t/1")
            self.assertEqual(caught.exception.reason, "size_not_integer", repr(bad))

    def test_a_destination_that_is_a_file_is_reported_not_crashed(self):
        blocker = self.tmp / "not-a-dir"
        blocker.write_text("x")
        with self.assertRaises(H.DownloadError) as caught:
            H.download_verified("https://example.com/a.zip", "a" * 64, 10, blocker,
                                user_agent="t/1")
        self.assertIn(caught.exception.reason, ("dest_not_usable", "dest_not_directory"))

    def test_a_string_prefix_verifies_like_bytes(self):
        manifest = {"schema_version": 2, "product_code": "ITP"}
        payload = {**manifest, "signature_algorithm": "Ed25519",
                   "signature": _sign(self.private, manifest)}
        self.assertEqual(H.verify_manifest(payload, self.public, prefix=PREFIX.decode()),
                         H.verify_manifest(payload, self.public, prefix=PREFIX))

    def test_the_canonical_form_is_pinned_by_an_independent_vector(self):
        # Written out by hand from the rule "sorted keys, compact separators, integers only",
        # not produced by canonical_json, so the encoder is checked rather than compared to itself.
        manifest = {"schema_version": 2, "product_code": "ITP", "version": "2.8.4",
                    "size_bytes": 1234, "mandatory": True, "notes": {"ar": "ملاحظات", "en": "notes"}}
        expected = ('{"mandatory":true,"notes":{"ar":"ملاحظات","en":"notes"},"product_code":"ITP",'
                    '"schema_version":2,"size_bytes":1234,"version":"2.8.4"}').encode("utf-8")
        self.assertEqual(H.canonical_json(manifest), expected)
        # and a signature over exactly those bytes must verify
        signature = base64.b64encode(self.private.sign(PREFIX + expected)).decode()
        payload = {**manifest, "signature_algorithm": "Ed25519", "signature": signature}
        self.assertEqual(H.verify_manifest(payload, self.public, prefix=PREFIX)["version"], "2.8.4")

    def test_a_cache_verifier_that_raises_something_else_is_still_handled(self):
        cache = H.ManifestCache(self.tmp / "m.json")
        cache.save({"anything": 1})
        def angry(_payload):
            raise ValueError("boom")
        self.assertIsNone(cache.load(angry))
        self.assertFalse(cache.path.exists())

    def test_an_empty_file_downloads_when_its_hash_is_right(self):
        import functools, hashlib, http.server
        served = self.tmp / "served"
        served.mkdir()
        (served / "empty.bin").write_bytes(b"")
        server = _Server(served)
        try:
            url = server.base + "/empty.bin"
            path = H.download_verified(url, hashlib.sha256(b"").hexdigest(), 0, self.tmp / "out",
                                       user_agent="t/1", allow_insecure=True)
            self.assertEqual(path.read_bytes(), b"")
        finally:
            server.close()


class SlowTrickleTests(unittest.TestCase):
    """A server that dribbles bytes must not hold the client forever."""

    def test_a_deadline_stops_a_slow_download(self):
        class Trickle:
            status_code = 200
            url = "https://example.com/a.zip"
            history = []
            headers = {"Content-Length": "1000"}
            def iter_content(self, chunk):
                import time as _t
                for _ in range(50):
                    _t.sleep(0.05)
                    yield b"x" * 10
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                return False

        class Session:
            def get(self, *args, **kwargs):
                return Trickle()

        import hashlib
        out = Path(tempfile.mkdtemp(prefix="fetch-slow-"))
        with self.assertRaises(H.DownloadError) as caught:
            H.download_verified("https://example.com/a.zip",
                                hashlib.sha256(b"x" * 500).hexdigest(), 500, out,
                                user_agent="t/1", session=Session(), deadline_seconds=0.2,
                                allow_insecure=True)
        self.assertEqual(caught.exception.reason, "deadline_exceeded")
        self.assertEqual(list(out.iterdir()), [])


class DeadlinePolicyTests(unittest.TestCase):
    """The deadline is scaled to the artefact, and 0 turns it off."""

    def test_the_default_deadline_grows_with_the_artefact(self):
        small, big, huge = H._default_deadline(3 * 1024 * 1024), H._default_deadline(100 * 1024 * 1024), H._default_deadline(0)
        self.assertGreaterEqual(huge, 60.0)
        self.assertGreater(big, small)
        self.assertGreater(small, huge)
        self.assertGreater(big / 60.0, 60)     # a 100 MB artefact is not given a minute-scale bound

    def test_zero_disables_the_bound(self):
        import hashlib
        class Short:
            status_code = 200
            url = "https://example.com/a.zip"
            history = []
            headers = {"Content-Length": "50"}
            def iter_content(self, chunk):
                import time as _t
                for _ in range(5):
                    _t.sleep(0.05)
                    yield b"y" * 10
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                return False
        class Session:
            def get(self, *args, **kwargs):
                return Short()
        out = Path(tempfile.mkdtemp(prefix="fetch-nolimit-"))
        path = H.download_verified("https://example.com/a.zip",
                                   hashlib.sha256(b"y" * 50).hexdigest(), 50, out,
                                   user_agent="t/1", session=Session(), deadline_seconds=0,
                                   allow_insecure=True)
        self.assertEqual(path.read_bytes(), b"y" * 50)


if __name__ == "__main__":
    unittest.main(verbosity=2)
