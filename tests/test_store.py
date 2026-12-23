# -*- coding: utf-8 -*-
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from hmz_licensing.http import TransportError as NetworkError


class ServerResponseError(NetworkError):
    """A server answer that is not a transport failure, with the server's own code."""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status
import video_studio_store as store
from video_studio_store import (
    SUPPORTED_PRODUCT_CODES,
    load_cached_products_catalog,
    load_products_catalog,
)


def _config(code="VSP", name="HMZ Video Studio Pro"):
    return {
        "ok": True,
        "application": {
            "product_code": code,
            "name": name,
            "description": "محرر فيديو احترافي.\n\nProfessional video editor.",
            "homepage_url": "https://hmz67993.github.io/HMZ-Bytes/#app/hmz-video-studio-pro",
            "enabled": True,
        },
        "payments": {
            "gumroad_purchase_options": [{
                "checkout_url": "https://hmzbytes.gumroad.com/l/Video-Studio-Pro",
                "price_amount": "14.99", "currency": "USD",
            }],
            "manual_purchase_options": [{"price_amount": "999", "currency": "EGP"}],
        },
    }


def test_preview_catalog_cache_is_separate_from_production(tmp_path):
    preview_origin = "https://hmz-license-server-preview.hmz-bytes.workers.dev"
    with patch("video_studio_store.server_api_base", return_value=preview_origin), patch(
            "video_studio_store.PREVIEW_API_BASE", preview_origin):
        path = store._get_cache_path(tmp_path)
    assert path == tmp_path / "preview" / "products_cache.json"


def test_server_catalog_uses_the_build_channel_api_origin():
    preview_origin = "https://hmz-license-server-preview.hmz-bytes.workers.dev"
    response = SimpleNamespace(status=200, body={"ok": True, "application": {}})
    with patch("video_studio_store.server_api_base", return_value=preview_origin), patch(
            "video_studio_store.HttpsTransport") as transport:
        transport.return_value.request.return_value = response
        result = store._server_json_request("/api/v1/apps/VSP/config.json")
    transport.assert_called_once_with(preview_origin, "HMZVideoStudioPro/store")
    transport.return_value.request.assert_called_once_with(
        "GET", preview_origin + "/api/v1/apps/VSP/config.json", None, 8.0)
    assert result == response.body


def test_catalog_is_built_only_from_hmz_server_product_configs():
    with tempfile.TemporaryDirectory() as td:
        def fake(path, payload=None, timeout=4.0):
            code = path.split("/apps/", 1)[1].split("/", 1)[0]
            if code == "VSP":
                return _config()
            raise ServerResponseError("UNKNOWN_PRODUCT", 404)

        with patch("video_studio_store._server_json_request", side_effect=fake) as request:
            items, live = load_products_catalog(force_refresh=True, custom_cache_dir=Path(td))

        assert live is True
        assert store.get_catalog_status()["source"] == "server"
        assert len(items) == 1
        assert items[0]["product_code"] == "VSP"
        assert items[0]["name_en"] == "HMZ Video Studio Pro"
        assert items[0]["desc_ar"] == "محرر فيديو احترافي."
        assert items[0]["desc_en"] == "Professional video editor."
        assert items[0]["url"] == "https://hmzbytes.gumroad.com/l/Video-Studio-Pro"
        assert items[0]["price"] == "14.99 USD"
        assert request.call_count == len(SUPPORTED_PRODUCT_CODES)


def test_old_github_or_gumroad_urls_are_never_requested():
    with tempfile.TemporaryDirectory() as td:
        def fake(path, payload=None, timeout=4.0):
            assert path.startswith("/api/v1/apps/")
            raise NetworkError("offline")

        with patch("video_studio_store._server_json_request", side_effect=fake) as request:
            items, live = load_products_catalog(
                products_url="https://raw.githubusercontent.com/example/products.json",
                gumroad_url="https://hmzbytes.gumroad.com/",
                force_refresh=True,
                custom_cache_dir=Path(td),
            )
        assert not live
        assert items == []
        assert store.get_catalog_status()["source"] == "unavailable"
        assert request.call_count == len(SUPPORTED_PRODUCT_CODES)


def test_catalog_uses_only_server_cache_when_server_is_unavailable():
    with tempfile.TemporaryDirectory() as td:
        def fake(path, payload=None, timeout=4.0):
            if path.endswith("/apps/VSP/config.json"):
                return _config()
            raise ServerResponseError("UNKNOWN_PRODUCT", 404)
        with patch("video_studio_store._server_json_request", side_effect=fake):
            first, live = load_products_catalog(force_refresh=True, custom_cache_dir=Path(td))
        assert live and first
        with patch("video_studio_store._server_json_request", side_effect=NetworkError("offline")):
            cached, cached_live = load_products_catalog(force_refresh=True, custom_cache_dir=Path(td))
        assert cached_live is False
        assert store.get_catalog_status()["source"] == "cache"
        assert store.get_catalog_status()["updated_at"] > 0
        assert cached == first
        loaded, loaded_live = load_cached_products_catalog(Path(td))
        assert loaded_live is False
        assert loaded == first


def test_a_server_confirmed_empty_catalog_is_cached_as_a_successful_response(tmp_path):
    def missing_product(path, payload=None, timeout=4.0):
        raise ServerResponseError("UNKNOWN_PRODUCT", 404)

    with patch("video_studio_store._server_json_request", side_effect=missing_product):
        items, live = load_products_catalog(force_refresh=True, custom_cache_dir=tmp_path)

    assert items == []
    assert live is True
    assert store.get_catalog_status()["source"] == "server"
    cached, _ = load_cached_products_catalog(tmp_path)
    assert cached == []
