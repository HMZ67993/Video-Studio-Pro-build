# HMZ Server-Owned Catalog and Universal Feature SDK Contract

Status: implementation contract for the next HMZ License Server release. Client migration is on feature/server-catalog-sdk-v1 and must not be merged into a production build until the Worker implements this contract.

## Public catalog
Endpoint: GET /api/v1/catalog
Return enabled and publicly published products dynamically from products joined to public app_configs and enabled purchase options. Never expose serials, buyer data, encrypted values, admin-only config, or private payment account identifiers.

Response schema:
```json
{"ok":true,"catalog":{"schema_version":1,"version":1,"updated_at":0,"products":[{"product_code":"VSP","name":"HMZ Video Studio Pro","name_ar":"HMZ Video Studio Pro","name_en":"HMZ Video Studio Pro","description":"Public description","description_ar":"Arabic description","description_en":"English description","homepage_url":"https://example.com/product","purchase_url":"https://example.com/checkout","display_price":"Published price","sort_order":10,"enabled":true}]}}
```

Rules: no hardcoded product-code arrays; sort by server sort_order; version must change whenever returned data changes (monotonic revision or deterministic content hash); empty catalog is valid; DB failure is 5xx, never empty success; use ETag/304 if practical.

## Payments
Keep GET /api/v1/apps/{product_code}/config.json as authoritative for the current app's payments, licensing, updates and support. Do not expose every product's manual payment account identifiers in the public catalog. Cache only complete successful responses and show source/timestamp when stale.

## SDK boundary
The existing hmz_licensing package is the starting SDK, not a parallel licensing system. Extract/version it behind a stable API. It owns pinned HTTPS, activation/revalidation/deactivation, signed license verification, device/offline policy, signed feature documents and replay protection, feature_access/consume, update verification, and safe payment/catalog cache.

Each app supplies only its own product identity, app version, data directory, pinned trust keys and a versioned manifest of its own feature IDs. No app supplies a local Free/Pro policy, product discovery list, prices, purchase URLs or payment details.

## Feature manifest and policy
Each feature declaration needs stable lowercase ID, bilingual name/description, category, kind (toggle/metered/hybrid), introduced app version and actual enforcement points. App submits the manifest; server records a pending registry version; owner reviews and approves it. Sync never grants Pro.

Server feature_policies is authoritative: Free may be enabled unlimited or quota-limited; Pro may be enabled/disabled and separately metered. Global emergency disable is separate. Preserve configured minimum Free-feature floor and required Free IDs on approval and every policy change. Unknown features fail closed. Overrides are signed and scoped to a license/device.

## Release tests
1. New catalog product appears in an installed client without app update.
2. Disabled/unpublished product disappears on refresh; offline cache is labelled stale.
3. Timeout/5xx never overwrites last known-good cache.
4. Invalid signature, wrong product/device, stale sequence and malformed entitlements fail closed.
5. Registry sync is pending until owner approval.
6. Approval preserves required Free floor.
7. Quota is consumed only after successful operation; Pro does not burn Free quota.
8. Unknown feature IDs fail closed.
9. Existing six app payment/config routes remain backward compatible.