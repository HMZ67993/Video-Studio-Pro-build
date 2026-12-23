# -*- coding: utf-8 -*-
from types import SimpleNamespace
from unittest.mock import patch

import hmz_licensing.payments as payments
import video_studio_license as license_adapter


def test_purchase_options_preserves_full_server_payment_section(monkeypatch):
    raw_payments = {
        "legacy": {"bank_name": "Example Bank", "whatsapp": "+201000000000"},
        "methods": [{"display_name": "InstaPay", "account_identifier": "example@bank", "currency": "EGP"}],
        "manual_purchase_options": [{"display_name": "Lifetime", "price_amount": "999", "currency": "EGP",
                                     "payment_methods": [{"display_name": "InstaPay"}]}],
        "gumroad_purchase_options": [],
    }
    config = SimpleNamespace(raw={"payments": raw_payments}, gumroad_options=[],
                             manual_options=raw_payments["manual_purchase_options"])
    monkeypatch.setattr(payments, "_payment_data_cache", {})
    monkeypatch.setattr(payments, "_p", lambda: SimpleNamespace(origin="https://license.example", product_code="VSP"))
    monkeypatch.setattr(payments, "_t", lambda: object())
    monkeypatch.setattr(payments.appconfig, "fetch", lambda *args, **kwargs: config)

    options = payments.purchase_options(include_manual=True, distribution="portable")

    assert len(options) == 1
    assert options[0].kind == "manual"
    assert payments.payment_data() == raw_payments


def test_qt_payment_adapter_returns_the_shape_used_by_manual_payment_dialog():
    raw_payments = {
        "legacy": {"bank_name": "Example Bank", "whatsapp": "+201000000000"},
        "methods": [{"display_name": "InstaPay", "account_identifier": "example@bank", "currency": "EGP"}],
        "manual_purchase_options": [{"display_name": "Lifetime", "price_amount": "999", "currency": "EGP"}],
    }
    with patch.object(license_adapter._lic, "payment_data", return_value=raw_payments), patch.object(
            license_adapter.app, "cached_payment_options", return_value=[SimpleNamespace(kind="manual")]):
        payload = license_adapter._payment_display_payload()

    assert payload["payment_info"] == raw_payments["legacy"]
    assert payload["payment_methods"] == raw_payments["methods"]
    assert payload["manual_purchase_options"] == raw_payments["manual_purchase_options"]


def test_store_edition_does_not_expose_manual_payment_details():
    raw_payments = {
        "legacy": {"bank_name": "Example Bank"},
        "methods": [{"display_name": "InstaPay"}],
        "manual_purchase_options": [{"display_name": "Lifetime"}],
    }
    with patch.object(license_adapter._lic, "payment_data", return_value=raw_payments), patch.object(
            license_adapter.app, "cached_payment_options", return_value=[]):
        payload = license_adapter._payment_display_payload()

    assert payload == {"payment_info": {}, "payment_methods": [], "manual_purchase_options": []}
