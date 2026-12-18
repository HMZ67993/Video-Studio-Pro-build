# hmz_licensing — shared licensing package for the HMZ app suite

One package, vendored next to each app's code. Every app supplies one `AppProfile`; every other
decision (endpoints, device limit, offline grace, prices, catalogue) comes from the licence
server's own config document at runtime. Nothing is hard-coded per app except its policy.

Rules that the code enforces, not just documents:

* No app module calls the licence server directly. All network goes through this package, which is
  what makes "the Store copy never contacts the licence server" checkable with a grep.
* The Microsoft Store edition is the free edition, on every app. A packaged copy behaves exactly
  like a portable one: the same free allowance, and Pro only with a key bought outside the Store.
  The Store owns the listing and the updates, not the licence. (This line used to say the
  opposite, which gave the paid edition away to anyone who installed from the Store.)
* Fail closed everywhere. An unreadable document, a bad signature, a missing field or an unknown
  state code never unlocks a feature.

Requires `cryptography` and `requests` (see `requirements.txt`).

## 1. Wire it up once, at startup

```python
from pathlib import Path
from hmz_licensing import AppProfile, Entitlement, CAPPED, UNLIMITED, configure

configure(AppProfile(
    product_code="VSP",                  # the server's code for this app
    app_name="HMZ Video Studio Pro",
    app_version="1.1.0",
    data_dir=str(Path(appdata) / "licence"),
    api_base="https://hmz-license-server.hmz-bytes.workers.dev",
    license_public_key_b64="…",          # Ed25519, signs licence grants
    update_public_key_b64="…",           # Ed25519, signs update manifests
    buy_url_fallback="https://hmzbytes.gumroad.com",
    log_exception=my_logger,             # (exc, note) -> None
    entitlements={"export": Entitlement(CAPPED, 5), "edit": Entitlement(UNLIMITED)},
))
```

`configure()` is idempotent and must run before any other call. `log_exception` is where the app's
own crash logger goes; the package never raises into the UI for a network or storage problem.

### AppProfile fields

| field | meaning |
| --- | --- |
| `product_code` | non-empty alphanumeric, must match the server's code |
| `app_name`, `app_version` | used in the User-Agent and in messages |
| `data_dir` | where licence state lives (created if missing) |
| `api_base` | the HMZ origin; must be https, and every request is pinned to it |
| `license_public_key_b64` | Ed25519 public key for grants |
| `update_public_key_b64` | Ed25519 public key for update manifests |
| `buy_url_fallback` | used only when the config document cannot be read |
| `log_exception` | the app's crash logger |
| `user_agent` | optional, derived from name/version when empty |
| `device_id` | optional override for tests; leave empty in the app |
| `entitlements` | feature name -> `Entitlement`, the app's whole feature policy |

### Entitlement policy

`Entitlement(kind, cap=None)`:

* `UNLIMITED` — always available.
* `CAPPED` — a free allowance of `cap` uses; a Pro licence lifts it.
* `LOCKED` — Pro only.

Policy is data, not code: changing a cap is one edit per app, in the app's own module.

## 2. Licence calls

Local, safe on the UI thread (file read plus signature check, no network):

```python
status()            -> LicenseSnapshot   # state, expiry, grace, device counts, tampered flag
pro_entitlement()   -> bool              # True only with a valid key; the Store copy is not special
masked(serial)      -> "HMZX…1234"       # the only form the UI may show
```

Network (call from a worker thread, never from the UI thread):

```python
activate(serial)        -> LicenseSnapshot
reverify()              -> LicenseSnapshot   # also records revocations from the signed manifest
deactivate_this_device()-> LicenseSnapshot
start_background_refresh()                   # periodic reverify, at most once per interval
clear()                                      # forget the licence, keep device id and counters
```

`LicenseState` has 17 values: `unlicensed`, `licensed`, `offline_valid`, `lapsed`, `expired`,
`revoked`, `refunded`, `disputed`, `subscription_ended`, `invalid`, `wrong_product`,
`device_limit`, `device_not_registered`, `rate_limited`, `network_error`, `server_error`,
`maintenance`. Only `licensed` and `offline_valid` are Pro. Unknown server codes become
`server_error` and keep the raw code in `snapshot.last_error_code`.

A network failure never clears an existing licence: the app keeps working inside the signed
offline grace window, which the server sets (`offline_grace_days` in its config document).

## 3. Features and counters

```python
access = feature_access("export")
# FeatureAccess(feature, allowed, remaining, used, cap, reason)
# reason: "pro" | "free" | "cap_reached" | "locked" | "undeclared"

if access.allowed and access.reason == "free":
    consume_feature("export")   # only this call advances the counter
```

`consume_feature()` counts a use only when the reason is `free`. A Pro user therefore keeps their
free allowance if the licence later lapses, and a Pro user never burns it while Pro. Counters are
counts, not time windows: they only ever increase, live in the protected state file, and are
mirrored. Deleting the state files resets them — that is a known, accepted limit, not a claim of
tamper-proofing.

## 4. Local files and state

Everything lives under `data_dir`:

| file | contents |
| --- | --- |
| `license_state.bin` | AES-256-GCM sealed state (DPAPI-wrapped on Windows) |
| `install.salt` | random 32-byte per-installation salt, 0600, not a secret |
| `<parent>/<dir>_Guard/license_mirror.bin` | mirror copy; the newest readable copy wins |

State keys: `schema`, `product_code`, `device_id`, `last_seen`, `counters`, `serial`, `revoked`,
`last_result`, `last_error_code`, `rejected_state`, `rejected_at`, `backoff_until`, `tampered`.
The serial is never written in clear on any platform.

The device id is a random value minted on first use and stored with the state. It carries no
hardware fingerprint, and it must never be regenerated: the server binds a grant to
`sha256(device_id)`, so a new id makes the same installation look like a new device.

## 5. The update feed: two response shapes

Both shapes were measured against the live server. Do not simplify this.

1. Nothing published:

```json
{"ok": true, "update_available": false, "reason": "NO_PUBLISHED_UPDATE", "channel": "stable"}
```

2. A release exists — the signed manifest itself, with **no** `update_available` field:

```json
{"schema_version": 2, "product_code": "OMNI", "version": "3.0.0", "download_url": "…",
 "sha256": "…", "size_bytes": 123, "signature_algorithm": "Ed25519", "signature": "…", "...": "…"}
```

The rule: only an explicit `update_available: false` means "nothing to do". A missing field means
"this is the manifest", and it must go through signature verification with the prefix
`HMZ-UPDATE-MANIFEST-V2\n` (newline included). An earlier version required
`update_available is True` and silently reported "up to date" for every real release; the mocked
tests had baked in the same wrong assumption. Keep both shapes in the tests.

```python
check_updates(channel="stable") -> UpdateCheck   # state: up_to_date | available | store_managed | error
download_update(manifest, on_progress=None, cancel=None, target_dir=None,
                download_url_resolver=None) -> str
                                                 # https only, streaming, SHA-256, size check,
                                                 # no overwrite; returns the verified path.
                                                 # on_progress(downloaded_bytes, total_bytes|None)
                                                 # reports raw counters, never a percentage;
                                                 # update_percent() converts when a UI wants one.
install_update(path)                             # raises UpdateInstallUnsupported, see below
```

The manifest's `download_url` may not be a direct artefact: some products publish a landing page
there and hand out a short-lived signed URL on request. `download_update(..., download_url_resolver=fn)`
takes a callable that receives the verified manifest and returns the URL to stream from. The
resolver chooses only the URL; the hash and size checks are still the manifest's, and it runs before
anything is written, so a resolver that raises leaves no partial file.

A response that is not a file is refused as `not_a_file`, with what came back in the message,
after the status and redirect checks and before a single byte is written: any `text/*`,
`application/json`, `application/xhtml*` or `application/*xml` content type, and a `Content-Length`
that contradicts the signed size. A missing or generic content type is accepted, because the hash
is the real proof. This exists because a published `download_url` served a landing page in
production and the app reported a checksum mismatch, which reads as a corrupt download.

The last manifest is not cached: an app that is offline shows no update information rather than a
stale "update available" that the user cannot act on. That is a decision, not an omission.

`install()` is deliberately not implemented: the v2 feed carries a single artefact, so a portable
and a setup copy would receive the same file. Choosing per distribution needs a server-side answer
that does not exist yet, and guessing would ship a self-replacing updater that corrupts installs.
A packaged Store copy reports `store_managed` and never checks the feed.

### Two config fields that bit us

`maintenance` arrives as an object on the live server: `{"enabled": false, "message": {"ar": "", "en": ""}}`.
A non-empty dict is truthy, so treating it as a bool reported MAINTENANCE on a healthy server and
`activate()` returned before making any request. The package reads `enabled` from the object, still
accepts a plain bool, and a missing field means no maintenance.

Anything the config document publishes is read from there, not hardcoded in the app:
`check_interval_hours(default)` returns `client.check_interval_hours` (one product checks daily,
another hourly, and a client constant silently overrides the server), `licensing.device_limit`,
`licensing.offline_grace_days`, and every endpoint. If an app keeps its own number for one of these,
that number is the bug.

## 6. Payments

```python
purchase_options() -> list[PurchaseOption]
```

Read from the server's config document (`gumroad_purchase_options`, `manual_purchase_options`).
Nothing is cached and no price is recomputed: the label, price and currency are shown as published,
and the checkout URL is opened as given. Manual options carry the payment methods and whether proof
of payment is required.

## 7. Tests

```bash
python -m pytest -q tests      # 104 passed
```

`test_hmz_licensing.py` covers the contract with a fake transport. `test_hmz_licensing_adversarial.py`
tries to break it: wrong input, corrupted files, bad clocks, replayed documents.
`test_update_fetch_vendored.py` is the transport-level suite that already ships in Image Toolkit
Pro. `test_pinned.py` proves the pinned session connects to the address it checked, verifies TLS
against the hostname, and checks every redirect hop.

## 8. Deliberate omissions

Each of these is a decision, not an unfinished edge:

* No public serial-classification function. Classifying a serial is request routing, never validity.
* No storage-reading `is_licensed()`. `pro_entitlement()` takes the snapshot.
* No setters. State changes only through `activate`, `reverify`, `deactivate_this_device`, `clear`.
* No migration path from any older local licensing format. No app in the suite has sold a licence,
  so the package starts clean.
* `install()` unimplemented, and the Store update check is not implemented (no verified WinRT route).
* Payment details are not cached.
