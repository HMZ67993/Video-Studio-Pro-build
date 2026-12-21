from pathlib import Path
import base64
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import issue_serial


def test_local_tool_no_longer_contains_payment_or_update_sources():
    assert "payment" not in issue_serial.default_state()
    assert issue_serial.PURPOSES == ("manifest",)


def test_update_target_comes_from_the_server_config_not_a_local_constant():
    """The app must not carry its own update URL: the package resolves it from the server's
    config.json, defaulting to /api/v2/updates/<CODE>.json on the configured API base."""
    from hmz_licensing import appconfig
    from hmz_licensing.profile import DEFAULT_API_BASE as SERVER_BASE_URL

    resolved = appconfig.parse({"ok": True}, expected_product="VSP", origin=SERVER_BASE_URL)
    assert resolved.update_endpoint_v2 == SERVER_BASE_URL + "/api/v2/updates/VSP.json"
    assert not hasattr(issue_serial, "DEFAULT_UPDATE_URL")


def test_payment_diagnostic_uses_the_build_channel_server_origin():
    source = (Path(__file__).resolve().parents[1] / "tools" / "diagnose_payment.py").read_text(encoding="utf-8")
    assert "server_api_base" in source
    assert "DEFAULT_API_BASE" not in source
    assert "SERVER_BASE_URL" not in source


def test_local_manual_license_issuance_is_disabled():
    import pytest
    with pytest.raises(SystemExit):
        issue_serial.cmd_issue("*", "Test")


def test_sync_public_keys_uses_existing_pairs_without_regenerating(tmp_path, monkeypatch):
    keys_dir = tmp_path / "keys"
    keys_dir.mkdir()
    targets = {}
    expected = {}
    for purpose in issue_serial.PURPOSES:
        private = Ed25519PrivateKey.generate()
        private_raw = private.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        public_raw = private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        (keys_dir / f"{purpose}.key").write_text(base64.b64encode(private_raw).decode("ascii"), encoding="utf-8")
        pub_b64 = base64.b64encode(public_raw).decode("ascii")
        (keys_dir / f"{purpose}.pub").write_text(pub_b64, encoding="utf-8")
        target = tmp_path / f"{purpose}_target.py"
        constant = f"{purpose.upper()}_PUBLIC_KEY_B64"
        target.write_text(f'{constant} = "stale-value"\n', encoding="utf-8")
        targets[purpose] = (target, constant)
        expected[purpose] = pub_b64

    monkeypatch.setattr(issue_serial, "KEYS_DIR", keys_dir)
    monkeypatch.setattr(issue_serial, "PUBLIC_KEY_TARGETS", targets)

    changed = issue_serial.sync_public_keys()

    assert len(changed) == len(issue_serial.PURPOSES)
    for purpose, (target, constant) in targets.items():
        assert f'{constant} = "{expected[purpose]}"' in target.read_text(encoding="utf-8")


def test_sync_public_keys_refuses_mismatched_pair_without_patching(tmp_path, monkeypatch):
    keys_dir = tmp_path / "keys"
    keys_dir.mkdir()
    targets = {}
    for purpose in issue_serial.PURPOSES:
        private = Ed25519PrivateKey.generate()
        private_raw = private.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        public_raw = private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        (keys_dir / f"{purpose}.key").write_text(base64.b64encode(private_raw).decode("ascii"), encoding="utf-8")
        (keys_dir / f"{purpose}.pub").write_text(base64.b64encode(public_raw).decode("ascii"), encoding="utf-8")
        target = tmp_path / f"{purpose}_target.py"
        constant = f"{purpose.upper()}_PUBLIC_KEY_B64"
        target.write_text(f'{constant} = "keep-this-value"\n', encoding="utf-8")
        targets[purpose] = (target, constant)

    # Break the first pair's public half; the tool must fail closed.
    first = issue_serial.PURPOSES[0]
    (keys_dir / f"{first}.pub").write_text(base64.b64encode(b"X" * 32).decode("ascii"), encoding="utf-8")
    monkeypatch.setattr(issue_serial, "KEYS_DIR", keys_dir)
    monkeypatch.setattr(issue_serial, "PUBLIC_KEY_TARGETS", targets)

    import pytest
    with pytest.raises(SystemExit):
        issue_serial.sync_public_keys()
    assert all('"keep-this-value"' in path.read_text(encoding="utf-8") for path, _ in targets.values())
