# Production read-only audit — 2026-12-23

## Scope and safety

This audit used read-only Cloudflare Worker metadata/content retrieval and D1 SELECT statements only. No Production Worker deployment, secret read, D1 mutation, payment action, license action, or object-storage write was performed.

## Worker recovery

- Worker: `hmz-license-server`
- Active Production deployment previously identified as Worker Version 48
- Version ID: `2286cfc6-99fc-4495-ac1d-2ee153a7f05e`
- Production version created: `2026-12-14T11:31:48.601023Z`
- Worker Content v2 returned one module, `worker.js`, 385,414 characters.
- Preserved at `server-recovery/worker-v48.recovered.bundle.js`.
- The recovered file is a deployment bundle, not the original source tree. It contains bundled output and a sourceMappingURL comment, but Cloudflare's content response did not include the source map.
- Runtime secret values were not retrieved.

## Production bindings observed in Version 48 metadata

The version metadata lists:
- D1 `DB`: `dc44335c-f3f2-47b9-85be-b906e5a1ef0b` (Production database)
- D1 `RESTORE_TEST_DB`: `a9828ebb-5e06-4ea6-868e-6cdd7f982eb1` (separate restore-test database)
- Backblaze B2 bindings for payment proofs and releases
- Gumroad bindings
- Ed25519/signing and encryption secret bindings
- Cloudflare Access and a rate limiter
- Notification queue

Only binding names/types and non-secret metadata were inspected. No secret value was read.

## D1 schema

Production `sqlite_master` was queried read-only. The database contains the operational tables for products, app configs, licenses, devices, manual payment options/methods/requests/proofs, Gumroad products and webhook events, update manifests/history, admin users/audit/notifications, backups, and feature registry/policies/usage.

The D1 database reported a size of 622,592 bytes at the time of the query. No rows were written.

## Important current feature-management finding

Read-only counts from Production D1:

| Item | Count |
|---|---:|
| Enabled products | 6 |
| Feature registry definitions | 0 |
| Feature registry submissions | 0 |
| Feature policies | 0 |
| App feature settings | 6 |
| Update manifests | 2 |
| Enabled manual payment methods | 18 |
| Enabled manual purchase options | 6 |

All six products are enabled: ITP, OMNI, PTP, SCP, SFH, VSP.

All six `app_feature_settings` rows currently have:
- `approved_registry_version = 0`
- `global_enabled = 1`
- `minimum_free_feature_count = 1`
- `policy_version = 1`

**Consequence:** the Worker bundle contains feature registry, policy resolution, signed entitlement and quota-consumption code, but Production currently has no feature definitions or feature policies at all. It is not yet ready to control real Free/Pro features. Do not enable client enforcement against an empty registry; the existing code can return a policy-incomplete error for Free entitlements.

## Public route inventory confirmed in the bundle

- `GET /`, `GET /health`, `GET /api/v1/public-key`
- `POST /api/v1/licenses/activate`
- `POST /api/v1/licenses/check`
- `POST /api/v1/licenses/deactivate-device`
- `GET /api/v1/apps/{CODE}/config.json`
- `GET /api/v1/payment-info/{CODE}.json`
- `GET /api/v1/purchase-catalog/{CODE}.json`
- `GET /api/v1/updates/{CODE}.json`
- `GET /api/v2/updates/{CODE}.json`
- `POST /api/v2/releases/{CODE}/download-url`
- `POST /api/v1/payment-requests`
- Payment request status, proof upload and license retrieval routes
- Gumroad webhook route
- `POST /api/v1/features/entitlements`
- `POST /api/v1/features/consume`
- Admin API and admin UI routes

No `GET /api/v1/catalog` all-products catalog route was found in the recovered router. Current public purchase catalog and app config endpoints are product-code-specific. The server-owned catalog requirement therefore remains an implementation task, not an existing capability.

## Required next work

1. Reconstruct readable source modules and tests from the recovered bundle; source map and original authoring files remain unavailable.
2. Recreate a Wrangler project with explicit production and isolated test configurations.
3. Capture and version the exact D1 schema/migration history, then create a separate test DB snapshot.
4. Add a catalog endpoint backed by `products` and relevant public app metadata; avoid exposing admin-only fields, Gumroad secrets, private payment details, or license data.
5. Define a stable contract and compatibility tests for each existing client before changing it.
6. Inventory actual features in each application repository and propose manifests. No Free/Pro classifications should be applied without product-owner approval.
7. Seed and approve feature registry/policies in the test DB only, then test signed entitlements and quotas.
8. Test all legacy routes, Gumroad webhook idempotency, manual payments, device limits, offline grace, release signing/download, backup/restore and admin permissions in isolation.
9. Deploy Production only after a separate reviewed build, successful tests, verified bindings and backup/rollback plan.

## Status

Recovery artifact preserved in GitHub branch `recovery/hmz-license-worker-v48`. Production remains unchanged.
