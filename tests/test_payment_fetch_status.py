# -*- coding: utf-8 -*-
from types import SimpleNamespace

import hmz_licensing.payments as payments
from hmz_licensing.http import TransportError


def test_payment_fetch_status_distinguishes_server_success_from_failure(monkeypatch):
    monkeypatch.setattr(payments, "_payment_data_cache", {})
    monkeypatch.setattr(payments, "_payment_fetch_ok", False)
    monkeypatch.setattr(payments, "_payment_fetched_at", 0.0)
    monkeypatch.setattr(payments, "_p", lambda: SimpleNamespace(
        origin="https://license.example", product_code="VSP"))
    monkeypatch.setattr(payments, "_t", lambda: object())

    config = SimpleNamespace(raw={"payments": {}}, gumroad_options=[], manual_options=[])
    monkeypatch.setattr(payments.appconfig, "fetch", lambda *args: config)

    assert payments.purchase_options(distribution="portable") == []
    result = payments.payment_fetch_status()
    assert result["ok"] is True
    assert result["updated_at"] > 0

    def offline(*args):
        raise TransportError("offline")

    monkeypatch.setattr(payments.appconfig, "fetch", offline)
    assert payments.purchase_options(distribution="portable") == []
    assert payments.payment_fetch_status()["ok"] is False
