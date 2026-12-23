# Recovery status and technical audit

## Recovery provenance
- Recovered deployed Worker: `hmz-license-server`, version v48.
- Version ID: `2286cfc6-99fc-4495-ac1d-2ee153a7f05e`.
- Deployment timestamp: `2026-12-14T11:31:48.601023Z`.
- Retrieved from Cloudflare Worker content v2 on 2026-12-23.
- Bundle size: 385,414 characters at retrieval.
- This is a deployed bundle, not the original source repository.

## Confirmed route inventory
- `GET /`, `GET /health`, `GET /api/v1/public-key`
- `POST /api/v1/licenses/activate`
- `POST /api/v1/licenses/check`
- `POST /api/v1/licenses/deactivate-device`
- `GET /api/v1/catalog` (added in this reconstruction branch; dynamically lists enabled products using D1 and each product's public config)
- `GET /api/v1/apps/{CODE}/config.json`
- `GET /api/v1/payment-info/{CODE}.json`
- `GET /api/v1/purchase-catalog/{CODE}.json`
- `GET /api/v1/updates/{CODE}.json`
- `GET /api/v2/updates/{CODE}.json`
- `POST /api/v2/releases/{CODE}/download-url`
- `POST /api/v1/payment-requests` and related status/proof/license routes
- Gumroad webhook
- `POST /api/v1/features/entitlements`
- `POST /api/v1/features/consume`
- Admin API/UI routes

## Confirmed missing capability
There was no `GET /api/v1/catalog` route in the recovered v48 router. This reconstruction branch now adds it: it queries enabled product codes from D1, composes each public per-product config, and returns a compact catalog with HTTPS purchase/homepage URLs and ETag caching. This change is only in the GitHub recovery branch; Production has not been changed. The endpoint still needs isolated-environment integration tests and load/rate-limit validation before deployment.

## Production D1 audit (read-only snapshot)
Database: production D1 (ID intentionally not repeated in this source project).
- enabled products: 6
- app_feature_settings: 6
- feature_registry: 0
- feature_registry_versions: 0
- feature_policies: 0
- update_manifests: 2
- enabled manual methods: 18
- enabled manual options: 6

Enabled products: PTP, ITP, OMNI, SCP, SFH, VSP.

All six app settings currently have registry version 0 and global enabled 1. No feature definitions or policy rows exist. Therefore, central feature enforcement must not be switched on against this empty registry.

## Existing limits confirmed in bundle
- Maximum devices per license: 2.
- Maximum offline grace: 7 days.

## Binding and secret safety
The deployed Worker uses D1, B2 storage, Gumroad integration, signing/encryption material, Cloudflare Access, rate limiting, and notification queue capabilities. This repository deliberately contains no secret values. Exact binding names and non-secret configuration must be copied from the Worker settings, then secrets set separately through Wrangler/Cloudflare.

## Work still required
1. Recover/author readable modules from the bundle (the bundle is currently preserved byte-for-byte).
2. Recover database schema and migration history; the deployed D1 database alone is not a substitute for migrations.
3. Add automated tests for license activation/check/deactivation, payment lifecycle, Gumroad webhook idempotency, app config, catalog, updates, feature entitlements/consumption, admin auth, B2 object lifecycle, and error handling.
4. Implement and test a public all-products catalog endpoint, including disabled-product filtering and stable schema/versioning.
5. Extract actual feature inventories from each application source, then approve Free/Pro policies before populating registry/policy tables.
6. Test against isolated D1 and non-production credentials.
7. Deploy only after parity and rollback checks pass.

## Explicitly not done
No production Worker deployment, no production D1 writes/migrations, no secret retrieval, no change to production licensing or payment behavior.
