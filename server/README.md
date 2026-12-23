# HMZ License Server — recovered project

This directory is a reconstruction workspace from the deployed Cloudflare Worker v48 bundle recovered on 2026-12-23.

## What is included
- `src/index.js`: recovered Worker bundle, with one additive `/api/v1/catalog` endpoint implementation.
- `wrangler.toml.example`: non-secret configuration template.
- `package.json`: local validation scripts.
- `docs/RECOVERY_STATUS.md`: recovery limits, route inventory, deployment cautions.

## Important
The recovered bundle is retained as the executable baseline; `/api/v1/catalog` is an additive change in this reconstruction branch. This is **not** the original source tree. The deployed bundle references a source map (`worker.js.map`) that was not returned by Cloudflare's content endpoint. Original modules, tests, build scripts, and historical migrations were not recovered. The recovered bundle is useful as an executable baseline, but should not be represented as maintainable original source.

Do not deploy this template as-is. Reconstruct all required bindings and secrets from the Worker settings in Cloudflare, validate against a separate test D1 database and test credentials, and run the full endpoint test suite first. Never put secret values in Git.

## Local checks
```sh
npm install
npm run check
```

`wrangler.toml.example` is intentionally not named `wrangler.toml`, and contains no live credentials or production binding values.
