#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HMZ Video Studio Pro — developer integrity-manifest utility.

Licenses, Gumroad verification, payment details, app catalog and updates are now
managed by the HMZ License Server. This local utility must not issue licenses or
create local Update.json payment/update documents. Its only remaining purpose is
to sign an optional local integrity manifest for a packaged build.
"""

import argparse
import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

TOOLS_DIR = Path(os.path.abspath(__file__)).parent
PROJECT_ROOT = TOOLS_DIR.parent
sys.path.insert(0, str(PROJECT_ROOT))

# This dev tool no longer imports licence code: local issuance is gone. The few names it still
# needs for the integrity manifest are defined here so the tool cannot pull a retired format back
# into the app by importing it.
PRODUCT_CODE = "VSP"
SERIAL_FORMAT_VERSION = 1


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def canonical_json(obj: object) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")

KEYS_DIR = TOOLS_DIR / "keys"
OUTPUT_DIR = TOOLS_DIR / "output"
STATE_FILE = TOOLS_DIR / "state.json"
LICENSE_PY = PROJECT_ROOT / "video_studio_license.py"
INTEGRITY_PY = PROJECT_ROOT / "video_studio_integrity.py"

PURPOSES = ("manifest",)
# Only the local build-integrity manifest has a client-side verification key.
PUBLIC_KEY_TARGETS = {"manifest": (INTEGRITY_PY, "MANIFEST_PUBLIC_KEY_B64")}


def die(msg: str, code: int = 1) -> None:
    print(f"[ERROR] {msg}", file=sys.stderr)
    sys.exit(code)


# ---------------------------------------------------------------------------
def default_state() -> Dict[str, Any]:
    return {"version": "1.0.0"}


def load_state() -> Dict[str, Any]:
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            return {**default_state(), **st}
        except Exception:
            die(f"state file is corrupted: {STATE_FILE}")
    return default_state()


def save_state(state: Dict[str, Any]) -> None:
    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def load_private(purpose: str) -> Ed25519PrivateKey:
    path = KEYS_DIR / f"{purpose}.key"
    if not path.exists():
        die(f"private key '{purpose}' not found. Run: keygen")
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(path.read_text(encoding="utf-8").strip()))


def sign(purpose: str, domain: str, message: bytes) -> str:
    return _b64u_encode(load_private(purpose).sign(f"{PRODUCT_CODE}-{domain}|".encode("utf-8") + message))


def patch_constant(path: Path, name: str, value: str) -> None:
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(rf'^{name}\s*=\s*"[^"]*"', f'{name} = "{value}"', text, flags=re.MULTILINE)
    if n != 1:
        die(f"could not patch {name} in {path.name}")
    path.write_text(new, encoding="utf-8")


def sync_public_keys() -> List[str]:
    """Safely sync app verification keys from the existing keypairs.

    This does NOT generate, replace, or delete keys. It first proves that every
    existing private key matches its corresponding .pub file, then patches only
    the embedded public-key constants. Signing is refused if any pair is absent
    or inconsistent, so a stale application constant cannot silently create
    licenses or update documents that the app itself cannot verify.
    """
    public_values: Dict[str, str] = {}
    for purpose in PURPOSES:
        private_path = KEYS_DIR / f"{purpose}.key"
        public_path = KEYS_DIR / f"{purpose}.pub"
        if not private_path.is_file() or not public_path.is_file():
            die(f"missing {purpose} keypair files; no keys were changed")
        try:
            private_raw = base64.b64decode(private_path.read_text(encoding="utf-8").strip(), validate=True)
            public_raw = base64.b64decode(public_path.read_text(encoding="utf-8").strip(), validate=True)
            if len(private_raw) != 32 or len(public_raw) != 32:
                raise ValueError("Ed25519 keys must be 32 bytes")
            private = Ed25519PrivateKey.from_private_bytes(private_raw)
            derived_public = private.public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw
            )
            if derived_public != public_raw:
                die(f"{purpose} private/public key mismatch; no keys were changed")
            public_values[purpose] = base64.b64encode(public_raw).decode("ascii")
        except SystemExit:
            raise
        except Exception as exc:
            die(f"cannot validate {purpose} keypair ({type(exc).__name__}); no keys were changed")

    pending: List[tuple[Path, str, str]] = []
    for purpose, value in public_values.items():
        target, constant_name = PUBLIC_KEY_TARGETS[purpose]
        try:
            source = target.read_text(encoding="utf-8")
        except OSError as exc:
            die(f"cannot read {target.name} ({type(exc).__name__}); no files were changed")
        match = re.search(rf'^{constant_name}\s*=\s*"([^"]*)"', source, flags=re.MULTILINE)
        if not match:
            die(f"could not find {constant_name} in {target.name}; no files were changed")
        if match.group(1) != value:
            pending.append((target, constant_name, value))

    changed: List[str] = []
    for target, constant_name, value in pending:
        patch_constant(target, constant_name, value)
        changed.append(f"{target.name}:{constant_name}")
    return changed


# ---------------------------------------------------------------------------
def cmd_keygen(force: bool = False) -> None:
    if KEYS_DIR.exists() and any(KEYS_DIR.glob("*.key")):
        if not force:
            die("manifest key already exists; it will not be replaced")
        backup = KEYS_DIR.parent / f"keys_backup_{int(time.time())}"
        shutil.copytree(KEYS_DIR, backup)
        print(f"[INFO] old integrity key backed up to {backup}")
    KEYS_DIR.mkdir(parents=True, exist_ok=True)
    private = Ed25519PrivateKey.generate()
    raw_private = private.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    raw_public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    (KEYS_DIR / "manifest.key").write_text(base64.b64encode(raw_private).decode("ascii"), encoding="utf-8")
    public_b64 = base64.b64encode(raw_public).decode("ascii")
    (KEYS_DIR / "manifest.pub").write_text(public_b64, encoding="utf-8")
    target, const = PUBLIC_KEY_TARGETS["manifest"]
    patch_constant(target, const, public_b64)
    print("[OK] local integrity-manifest keypair created. No licensing keys were created.")


def _server_managed_only(action: str) -> None:
    die(f"{action} is disabled in the desktop repository. Use the HMZ License Server admin panel; local keys are not accepted by the application.")


def to_ts(date_str: str, end_of_day: bool = False) -> int:
    try:
        d = datetime.date.fromisoformat(date_str)
    except ValueError:
        die(f"bad date '{date_str}', expected YYYY-MM-DD")
    dt = datetime.datetime.combine(d, datetime.time(23, 59, 59) if end_of_day else datetime.time(0, 0, 0), tzinfo=datetime.timezone.utc)
    return int(dt.timestamp())


def cmd_issue(machine: str, customer: str, cid: str = "", days: int = 0, expires: str = "", nbf: str = "", print_serial: bool = True) -> str:
    raise SystemExit(
        "Local licence operations are disabled: manual serials are issued and revoked, and "
        "payment/update documents are published, from the HMZ License Server admin panel only. "
        "This tool can still build the integrity manifest for a packaged build (see `manifest`)."
    )
    _server_managed_only("Local license issuance")
    now = int(time.time())
    payload: Dict[str, Any] = {
        "v": SERIAL_FORMAT_VERSION,
        "p": PRODUCT_CODE,
        "m": (machine or "*").strip(),
        "iat": now,
        "nbf": to_ts(nbf) if nbf else now,
        "e": None,
        "cid": (cid or customer or "customer")[:100],
        "name": (customer or "Customer")[:100],
        "jti": uuid.uuid4().hex[:16],
    }
    if expires:
        payload["e"] = to_ts(expires, end_of_day=True)
    elif days > 0:
        payload["e"] = payload["nbf"] + days * 86400
    if payload["e"] is not None and payload["e"] <= payload["nbf"]:
        die("expiry must be after the start date")
    body = canonical_json(payload)
    serial = f"{PRODUCT_CODE}{SERIAL_FORMAT_VERSION}-{_b64u_encode(body)}.{sign('serial', 'LIC1', body)}"
    state = load_state()
    state["issued"].append({"jti": payload["jti"], "customer": payload["name"], "machine": payload["m"], "nbf": payload["nbf"], "exp": payload["e"], "serial": serial})
    save_state(state)
    if print_serial:
        print(serial)
    return serial


def jti_from_serial(serial: str) -> str:
    try:
        payload_b64 = serial.split("-", 1)[1].split(".")[0]
        pad = "=" * ((4 - len(payload_b64) % 4) % 4)
        return str(json.loads(base64.urlsafe_b64decode(payload_b64 + pad))["jti"])
    except Exception:
        die("cannot read jti from that serial")
        return ""


def cmd_revoke(jti: str = "", serial: str = "") -> Path:
    raise SystemExit(
        "Local licence operations are disabled: manual serials are issued and revoked, and "
        "payment/update documents are published, from the HMZ License Server admin panel only. "
        "This tool can still build the integrity manifest for a packaged build (see `manifest`)."
    )
    _server_managed_only("Local license revocation")
    j = jti.strip() or jti_from_serial(serial.strip())
    state = load_state()
    if j and j not in state["revoked"]:
        state["revoked"].append(j)
    save_state(state)
    out = cmd_build()
    print(f"[OK] revoked {j}. Upload {out} to the public updates repository.")
    return out


def cmd_sign_payment(**kw: str) -> Path:
    raise SystemExit(
        "Local licence operations are disabled: manual serials are issued and revoked, and "
        "payment/update documents are published, from the HMZ License Server admin panel only. "
        "This tool can still build the integrity manifest for a packaged build (see `manifest`)."
    )
    _server_managed_only("Local payment-data signing")
    state = load_state()
    for k in ("price", "bank_name", "bank_account", "instapay", "wallet", "whatsapp"):
        if kw.get(k):
            state["payment"][k] = kw[k]
    save_state(state)
    return cmd_build()


def cmd_release(version: str, url: str, sha256: str = "", notes: str = "") -> Path:
    raise SystemExit(
        "Local licence operations are disabled: manual serials are issued and revoked, and "
        "payment/update documents are published, from the HMZ License Server admin panel only. "
        "This tool can still build the integrity manifest for a packaged build (see `manifest`)."
    )
    _server_managed_only("Local update publishing")
    if not url.lower().startswith("https://"):
        die("release url must be https://")
    if sha256 and (len(sha256) != 64 or any(c not in "0123456789abcdefABCDEF" for c in sha256)):
        die("sha256 must be 64 hex characters")
    state = load_state()
    state.update(version=version, download_url=url, sha256=sha256.lower(), notes=notes or state.get("notes", ""))
    save_state(state)
    return cmd_build()


def cmd_build() -> Path:
    _server_managed_only("Building local Update.json")
    # The existing .pub files are authoritative only after each pair is
    # cryptographically checked against its .key. Never run keygen here.
    changed = sync_public_keys()
    for item in changed:
        print(f"[SYNC] {item} updated from its validated existing .pub file")
    state = load_state()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    release = {"version": state["version"], "url": state["download_url"], "sha256": state.get("sha256", ""), "notes": state.get("notes", "")}
    doc = {
        **release,
        "update_sig": sign("update", "UPDATE1", canonical_json(release)),
        "revoked": state["revoked"],
        "revoked_sig": sign("revoke", "REVOKED1", canonical_json(state["revoked"])),
        "payment": state["payment"],
        "payment_sig": sign("payment", "PAYMENT1", canonical_json(state["payment"])),
    }
    out = OUTPUT_DIR / "update.json"
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] wrote {out}")
    return out


def cmd_manifest(directory: str, version: str = "") -> Path:
    sync_public_keys()
    base = Path(directory).resolve()
    if not base.is_dir():
        die(f"not a directory: {base}")
    files: Dict[str, Dict[str, Any]] = {}
    for p in sorted(base.rglob("*")):
        if p.is_file() and p.name != "integrity.json" and p.suffix.lower() not in (".log", ".tmp"):
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            files[p.relative_to(base).as_posix()] = {"sha256": h.hexdigest(), "size": p.stat().st_size}
    if not files:
        die("no files found to hash")
    ver = version or load_state()["version"]
    signed = {"version": ver, "files": files}
    manifest = {**signed, "sig": sign("manifest", "MANIFEST1", canonical_json(signed))}
    out = base / "integrity.json"
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] wrote {out} ({len(files)} files). Do not modify or re-sign any listed file afterwards.")
    return out


def cmd_products_template() -> Path:
    raise SystemExit(
        "Local licence operations are disabled: manual serials are issued and revoked, and "
        "payment/update documents are published, from the HMZ License Server admin panel only. "
        "This tool can still build the integrity manifest for a packaged build (see `manifest`)."
    )
    _server_managed_only("Creating a local product catalog")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    sample = {"products": [{"id": "example", "name_ar": "اسم التطبيق", "name_en": "App name", "desc_ar": "وصف", "desc_en": "Description",
                            "version": "1.0.0", "price": "$10", "url": "https://hmzbytes.gumroad.com/l/example"}]}
    out = OUTPUT_DIR / "products.json"
    out.write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] wrote {out} (public file - host it in the public updates repository)")
    return out


def cmd_list() -> None:
    _server_managed_only("Listing locally issued licenses")
    for it in load_state().get("issued", []):
        exp = datetime.datetime.fromtimestamp(it["exp"], datetime.timezone.utc).date().isoformat() if it.get("exp") else "perpetual"
        print(f"{it['jti']}  {it['customer']:<24} machine={it['machine']:<20} expires={exp}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen")
    k.add_argument("--force", action="store_true")
    i = sub.add_parser("issue")
    i.add_argument("--machine", default="*")
    i.add_argument("--customer", default="Customer")
    i.add_argument("--cid", default="")
    i.add_argument("--days", type=int, default=0)
    i.add_argument("--expires", default="")
    i.add_argument("--nbf", default="")
    r = sub.add_parser("revoke")
    r.add_argument("--jti", default="")
    r.add_argument("--serial", default="")
    p = sub.add_parser("sign-payment")
    for f in ("price", "bank-name", "bank-account", "instapay", "wallet", "whatsapp"):
        p.add_argument(f"--{f}", default="")
    rel = sub.add_parser("release")
    rel.add_argument("--version", required=True)
    rel.add_argument("--url", required=True)
    rel.add_argument("--sha256", default="")
    rel.add_argument("--notes", default="")
    m = sub.add_parser("manifest")
    m.add_argument("--dir", required=True)
    m.add_argument("--version", default="")
    sub.add_parser("build")
    sub.add_parser("sync-public-keys")
    sub.add_parser("products-template")
    sub.add_parser("list")
    a = ap.parse_args()
    if a.cmd == "keygen":
        cmd_keygen(a.force)
    elif a.cmd == "issue":
        if not a.machine:
            die("--machine is required (use * for any device)")
        cmd_issue(a.machine, a.customer, a.cid, a.days, a.expires, a.nbf)
    elif a.cmd == "revoke":
        if not (a.jti or a.serial):
            die("give --jti or --serial")
        cmd_revoke(a.jti, a.serial)
    elif a.cmd == "sign-payment":
        cmd_sign_payment(price=a.price, bank_name=a.bank_name, bank_account=a.bank_account, instapay=a.instapay, wallet=a.wallet, whatsapp=a.whatsapp)
    elif a.cmd == "release":
        cmd_release(a.version, a.url, a.sha256, a.notes)
    elif a.cmd == "manifest":
        cmd_manifest(a.dir, a.version)
    elif a.cmd == "build":
        cmd_build()
    elif a.cmd == "sync-public-keys":
        changed = sync_public_keys()
        if changed:
            for item in changed:
                print(f"[SYNC] {item}")
        else:
            print("[OK] all application public keys already match the existing validated keypairs")
    elif a.cmd == "products-template":
        cmd_products_template()
    elif a.cmd == "list":
        cmd_list()
    return 0


if __name__ == "__main__":
    sys.exit(main())
