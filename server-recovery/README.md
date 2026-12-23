# HMZ License Server — recovered Production Worker v48

This directory preserves the JavaScript module downloaded read-only from Cloudflare Workers for the Production deployment of `hmz-license-server`.

## Provenance

- Worker: `hmz-license-server`
- Production Worker version: `48`
- Cloudflare version ID: `2286cfc6-99fc-4495-ac1d-2ee153a7f05e`
- Version timestamp: `2026-12-14T11:31:48.601023Z`
- Retrieved from Cloudflare's Worker Script Content v2 API.
- File: `worker-v48.recovered.bundle.js` (385,414 characters)
- This is the deployed/bundled module, not the original authoring project. Original source structure, build config, tests, and source map were not recovered.

## Safety

- This is a recovery artifact. It is not configured for deployment.
- Do not run `wrangler deploy` from this folder or upload this bundle to Production without a separate reviewed reconstruction.
- Runtime secrets are not included in this file. It references Worker bindings such as D1, Gumroad, B2, signing keys, Cloudflare Access, rate limiter and queue.
- The production D1 binding observed in version metadata was `dc44335c-f3f2-47b9-85be-b906e5a1ef0b`. Treat it as production data; do not run migrations or writes during recovery.
- A separate `RESTORE_TEST_DB` binding was present in the version metadata. Never assume a preview is safe unless its binding IDs and feature-test guard have been checked.

## Confirmed API surface in the recovered module

- Health and public key: `GET /health`, `GET /api/v1/public-key`
- License operations: `POST /api/v1/licenses/activate`, `POST /api/v1/licenses/check`, `POST /api/v1/licenses/deactivate-device`
- Payment and purchase: `GET /api/v1/payment-info/{CODE}.json`, `GET /api/v1/purchase-catalog/{CODE}.json`, `POST /api/v1/payment-requests` and payment request status/proof/license endpoints
- App config and updates: `GET /api/v1/apps/{CODE}/config.json`, `GET /api/v1/updates/{CODE}.json`, `GET /api/v2/updates/{CODE}.json`, `POST /api/v2/releases/{CODE}/download-url`
- Feature entitlement: `POST /api/v1/features/entitlements`, `POST /api/v1/features/consume`
- Admin APIs and UI are also present in the bundle.

## Next reconstruction steps

1. Recover the exact D1 schema and migration history without modifying Production.
2. Recover the complete route contract and compare it with every shipped client.
3. Recreate a maintainable source tree, tests, and Wrangler configuration with explicit environment separation.
4. Add the server-owned all-products catalog endpoint and migrate clients only after contract tests pass.
5. Build and test an isolated preview using a dedicated test database and test-only credentials.
6. Review feature registry/manifests and enforcement points for each app; do not invent Free/Pro classifications.
7. Obtain explicit release approval before any Production deployment.

## Important distinction

The bundle includes feature registry, policy, signed entitlement and quota-consumption code. That does not prove every client application enforces those features yet. Client-side SDK integration and per-app feature manifests still require separate audits.
