import base64
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from hmz_entitlements import (
    EntitlementError, EntitlementTransportError, HMZEntitlementsClient,
    JsonFileSnapshotStore, _canonical,
)


class MemoryStore:
    def __init__(self):
        self.value = None

    def load(self):
        return self.value

    def save(self, value):
        self.value = dict(value)

    def clear(self):
        self.value = None


class SDKTests(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        raw = self.private.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        self.public_b64 = base64.b64encode(raw).decode("ascii")
        self.now = int(time.time())

    def payload(self, device_id="device-123456", license_key=None, sequence=None):
        value = {
            "schema_version": 1,
            "product_code": "VSP",
            "plan_code": "pro" if license_key else "free",
            "license_id": "license-id" if license_key else None,
            "license_fingerprint": hashlib.sha256(license_key.upper().encode()).hexdigest() if license_key else None,
            "device_fingerprint": hashlib.sha256(device_id.encode("ascii")).hexdigest(),
            "policy_version": 2,
            "registry_version": 1,
            "issued_at": self.now,
            "expires_at": self.now + (7 * 86400 if license_key else 86400),
            "features": {
                "core_access": {
                    "feature_id": "core_access", "enabled": True, "limit_count": None,
                    "period": "none", "scope": "device", "offline_allowed": True,
                },
                "online_only": {
                    "feature_id": "online_only", "enabled": True, "limit_count": None,
                    "period": "none", "scope": "device", "offline_allowed": False,
                },
            },
        }
        if sequence is not None:
            value["sequence"] = sequence
        return value

    def signed(self, payload):
        message = ("HMZ-FEATURE-ENTITLEMENTS-V1\n" + _canonical(payload)).encode("utf-8")
        signature = base64.b64encode(self.private.sign(message)).decode("ascii")
        return json.dumps({
            "ok": True, "algorithm": "Ed25519", "entitlements": payload, "signature": signature,
        }).encode("utf-8")

    def client(self, transport, store=None, device_id="device-123456",
               license_key=None, expected_license_id=None):
        return HMZEntitlementsClient(
            "https://license.example", "VSP", device_id, "1.1.1",
            public_key_b64=self.public_b64,
            license_key=license_key,
            license_type="gumroad" if license_key else None,
            expected_license_id=expected_license_id,
            cache_store=store,
            transport=transport,
        )

    def test_canonical_json_sorts_keys_preserves_unicode_and_rejects_float(self):
        self.assertEqual(
            _canonical({"z": 1, "a": {"b": "مرحبا", "a": True}}),
            '{"a":{"a":true,"b":"مرحبا"},"z":1}',
        )
        with self.assertRaises(ValueError):
            _canonical({"amount": 1.0})

    def test_online_refresh_verifies_and_persists_signed_snapshot(self):
        store, payload = MemoryStore(), self.payload()
        client = self.client(lambda *_: (200, self.signed(payload)), store)
        snapshot = client.refresh()
        self.assertFalse(snapshot.is_cached)
        self.assertTrue(client.allows("core_access"))
        self.assertIsNotNone(store.value)

    def test_offline_cache_only_allows_features_marked_offline(self):
        store, payload = MemoryStore(), self.payload()
        self.client(lambda *_: (200, self.signed(payload)), store).refresh()
        offline = self.client(lambda *_: (_ for _ in ()).throw(OSError()), store)
        self.assertTrue(offline.refresh().is_cached)
        self.assertTrue(offline.allows("core_access"))
        self.assertFalse(offline.allows("online_only"))

    def test_in_memory_snapshot_can_be_explicitly_marked_offline(self):
        client = self.client(lambda *_: (200, self.signed(self.payload())))
        client.refresh()
        self.assertTrue(client.allows("online_only"))
        self.assertFalse(client.allows("online_only", offline=True))

    def test_cache_is_bound_to_device(self):
        store, payload = MemoryStore(), self.payload()
        self.client(lambda *_: (200, self.signed(payload)), store).refresh()
        other = self.client(lambda *_: (_ for _ in ()).throw(OSError()), store, device_id="other-device-123")
        with self.assertRaises(EntitlementTransportError):
            other.refresh()

    def test_pro_cache_is_bound_to_license_fingerprint(self):
        store, key = MemoryStore(), "HMZ-VSP-TEST-KEY"
        payload = self.payload(license_key=key)
        self.client(lambda *_: (200, self.signed(payload)), store, license_key=key).refresh()
        other = self.client(lambda *_: (_ for _ in ()).throw(OSError()), store, license_key="OTHER-LICENSE")
        with self.assertRaises(EntitlementTransportError):
            other.refresh()

    def test_legacy_pro_response_requires_independently_verified_license_id(self):
        store, key = MemoryStore(), "HMZ-VSP-TEST-KEY"
        payload = self.payload(license_key=key)
        payload.pop("license_fingerprint")
        client = self.client(
            lambda *_: (200, self.signed(payload)), store,
            license_key=key, expected_license_id="license-id",
        )
        self.assertTrue(client.refresh().allows("core_access"))

    def test_tampered_cache_signature_is_rejected(self):
        store, payload = MemoryStore(), self.payload()
        self.client(lambda *_: (200, self.signed(payload)), store).refresh()
        store.value["entitlements"]["features"]["core_access"]["enabled"] = False
        offline = self.client(lambda *_: (_ for _ in ()).throw(OSError()), store)
        with self.assertRaises(EntitlementTransportError):
            offline.refresh()

    def test_explicit_server_denial_does_not_fall_back_to_cache(self):
        store, payload = MemoryStore(), self.payload()
        self.client(lambda *_: (200, self.signed(payload)), store).refresh()
        denied = self.client(lambda *_: (403, b'{"ok":false,"code":"LICENSE_REVOKED"}'), store)
        with self.assertRaises(EntitlementError):
            denied.refresh()

    def test_temporary_server_error_can_use_valid_cache(self):
        store, payload = MemoryStore(), self.payload()
        self.client(lambda *_: (200, self.signed(payload)), store).refresh()
        unavailable = self.client(lambda *_: (503, b'{"ok":false,"code":"TEMPORARY"}'), store)
        self.assertTrue(unavailable.refresh().is_cached)

    def test_sequence_rollback_is_rejected(self):
        store = MemoryStore()
        self.client(lambda *_: (200, self.signed(self.payload(sequence=5))), store).refresh()
        older = self.client(lambda *_: (200, self.signed(self.payload(sequence=4))), store)
        with self.assertRaises(EntitlementError):
            older.refresh()

    def test_oversized_response_is_rejected(self):
        client = self.client(lambda *_: (200, b"{" + b" " * (300 * 1024) + b"}"))
        with self.assertRaises(EntitlementTransportError):
            client.refresh()

    def test_json_file_cache_roundtrip_and_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            store = JsonFileSnapshotStore(Path(directory) / "entitlements.json")
            store.save({"entitlements": {"product_code": "VSP"}, "signature": "sig"})
            self.assertEqual(store.load()["signature"], "sig")
            store.clear()
            self.assertIsNone(store.load())

    def test_metered_consume_requires_online_server(self):
        store, payload = MemoryStore(), self.payload()
        self.client(lambda *_: (200, self.signed(payload)), store).refresh()
        offline = self.client(lambda *_: (_ for _ in ()).throw(OSError()), store)
        offline.refresh()
        with self.assertRaises(EntitlementTransportError):
            offline.consume("core_access")

    def test_https_and_pinned_key_are_required_for_persistent_cache(self):
        with self.assertRaises(EntitlementError):
            HMZEntitlementsClient("http://license.example", "VSP", "device-123456", "1.1.1")
        with self.assertRaises(EntitlementError):
            HMZEntitlementsClient(
                "https://license.example", "VSP", "device-123456", "1.1.1",
                cache_store=MemoryStore(),
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
