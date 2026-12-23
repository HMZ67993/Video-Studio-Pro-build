# -*- coding: utf-8 -*-
"""HMZ universal licensing — public surface.

    from hmz_licensing import configure, AppProfile, Entitlement, status, activate, reverify, ...

One package, vendored next to each app's code. Each app supplies one `AppProfile`; every other
decision (endpoints, limits, grace, prices) comes from the server's config document.

No app module may call the licence server directly. That is what makes "the Store copy never
contacts the licence server" checkable with a grep.

Deliberate omissions, each one a rule:
  * no public serial-type function - classifying a serial is request routing, never validity;
  * no storage-reading `is_licensed()` - `pro_entitlement()` takes the snapshot;
  * no setters - state changes only through activate / reverify / deactivate_this_device.

Device identity: a random identifier minted on first use and stored with the licence state. The
server binds a grant to sha256(device_id), so the id is what makes a device a device; it carries no
hardware fingerprint. Regenerating it would make the same installation look like a new device and, with
a two-device limit, lock the user out of their own licence. Never regenerate it.

No migration: no app in the suite has shipped a licence to a customer, so the package starts
clean and carries no compatibility path for a retired format.

Caps are counts, not time windows. A counter only ever increases and lives in the protected state
file, so changing the clock cannot refill it. A windowed cap would need a monotonic high-water
timestamp; none is implemented, on purpose.
"""

from .appconfig import AppConfig, ConfigError
from .distribution import Distribution, detect as detect_distribution, is_store, store_update_page
from .entitlements import FeatureAccess, access as feature_access, consume as consume_feature
from .http import HttpsTransport, Response, Transport, TransportError
from .license import (
    LicenseSnapshot,
    LicenseState,
    activate,
    clear,
    configure,
    deactivate_this_device,
    new_device_id,
    device_id,
    masked,
    stored_serial_masked,
    record_revocations,
    revoked_ids,
    effective_now,
    pro_entitlement,
    reverify,
    start_background_refresh,
    status,
)
from .payments import PaymentMethod, PurchaseOption, payment_data, payment_fetch_status, purchase_options, support_url
from .pinned import PinnedError, PinnedSession
from .profile import CAPPED, LOCKED, UNLIMITED, AppProfile, Entitlement
from .updates import (UpdateCheck, UpdateInstallUnsupported, UpdateState,
                      check as check_updates, check_interval_hours,
                      download as download_update,
                      install as install_update, percent as update_percent)

__all__ = [
    "AppProfile", "Entitlement", "UNLIMITED", "CAPPED", "LOCKED",
    "configure", "status", "activate", "reverify", "deactivate_this_device",
    "start_background_refresh", "pro_entitlement", "masked", "stored_serial_masked",
    "support_url", "clear",
    "record_revocations", "revoked_ids", "effective_now",
    "LicenseState", "LicenseSnapshot", "device_id", "new_device_id",
    "feature_access", "consume_feature", "FeatureAccess",
    "detect_distribution", "Distribution", "is_store", "store_update_page",
    "check_updates", "check_interval_hours", "download_update", "install_update", "update_percent",
    "UpdateState", "UpdateCheck", "UpdateInstallUnsupported",
    "purchase_options", "payment_data", "payment_fetch_status", "PurchaseOption", "PaymentMethod",
    "AppConfig", "ConfigError", "Transport", "HttpsTransport", "Response", "TransportError",
    "PinnedSession", "PinnedError",
]
