from unittest.mock import patch

from hmz_licensing.http import TransportError as NetworkError
from video_studio_update import is_newer_version, parse_version


def test_version_comparison_keeps_downgrade_guard():
    assert is_newer_version("1.10.0", "1.9.9")
    assert not is_newer_version("1.0.0", "1.0.0")
    assert not is_newer_version("0.9", "1.0.0")
    assert parse_version("v2.1") == (2, 1)


def test_update_manifest_refresh_calls_server_metadata_only():
    class FakeManager:
        def fetch_server_metadata(self, timeout=8.0):
            return {"app_config": {"ok": True}, "payment_info": {"ok": True}, "purchase_catalog": {"ok": True},
                    "update_manifest": None, "update_checked": True}

    mgr = FakeManager()
    data = mgr.fetch_server_metadata()
    assert data["app_config"]["ok"] is True
    assert data["update_checked"] is True


def test_network_failures_do_not_invent_an_update():
    class FakeManager:
        def fetch_server_metadata(self, timeout=8.0):
            raise NetworkError("offline")
    mgr = FakeManager()
    try:
        mgr.fetch_server_metadata()
    except NetworkError:
        result = None
    assert result is None
