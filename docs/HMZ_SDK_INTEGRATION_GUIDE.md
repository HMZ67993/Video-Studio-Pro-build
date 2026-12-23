# HMZ SDK — cross-app integration guide

The hmz_licensing package already contains the first shared SDK layer and is currently vendored inside Video Studio Pro. Next, extract it unchanged behind a stable versioned API, then add server-owned catalog and normalized feature-entitlement helpers.

## Each app supplies
- Its own product identity, app name/version and data directory.
- Pinned server origin and public verification keys.
- Stable feature IDs and bilingual metadata for its own capabilities.
- Calls to the SDK at every protected operation.

It must not supply local Free/Pro policy, a list of other products, prices, purchase URLs or payment account data.

## Target integration API (illustrative, not yet published)
```python
from hmz_sdk import AppIdentity, HMZClient

client = HMZClient(AppIdentity(
    product_id=BUILD_PRODUCT_ID,
    app_version=APP_VERSION,
    data_dir=app_data_dir,
    api_origin=PINNED_LICENSE_ORIGIN,
    license_public_key=PINNED_LICENSE_PUBLIC_KEY,
    entitlement_public_key=PINNED_ENTITLEMENT_PUBLIC_KEY,
))

if not client.features.allowed("pdf.ocr"):
    show_upgrade_dialog("pdf.ocr")
    return
result = run_ocr()
client.features.consume("pdf.ocr")  # only after successful operation
```

This target API is not yet a published package. Until extraction, use the existing hmz_licensing APIs and app-specific adapters.

## How Free/Pro is decided
We do not infer policy from function names or scan UI automatically. For each app, inventory capabilities and identify exact enforcement points. Product owner chooses Free vs Pro; manifest describes the feature; server policy decides access.

Migration order: Video Studio Pro reference, then PDF Toolkit Pro, Image Toolkit Pro, OmniCalc Studio, ScreenCast Pro and Smart File Hub. Each gets a reviewed feature manifest and tests before mandatory server entitlements are enabled.