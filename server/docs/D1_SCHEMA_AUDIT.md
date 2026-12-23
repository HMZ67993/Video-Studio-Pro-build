# D1 schema and migration audit

Audit date: 2026-12-23. All reads below were performed against Production D1 using SELECT/sqlite_master only.

## Production schema snapshot
- 39 application tables.
- 39 explicit indexes.
- 12 triggers.
- 20 rows in `d1_migrations`.
- Schema includes products/app_configs, licensing/devices, Gumroad/manual payments, updates/releases, admin/audit/notifications, and feature registry/policies/usage.

## Migration ledger recorded by Production

| ID | Migration | Applied |
|---:|---|---|
| 1 | 0001_v1_schema.sql | 2026-11-15 18:52:28 |
| 2 | 0002_dynamic_catalog.sql | 2026-11-16 08:25:50 |
| 3 | 0003_purchase_and_manual_payments.sql | 2026-11-19 12:10:38 |
| 4 | 0004_encrypted_manual_license_keys.sql | 2026-11-20 05:54:17 |
| 5 | 0005_license_customer_details.sql | 2026-11-20 18:42:52 |
| 6 | 0006_global_payment_methods.sql | 2026-11-21 04:35:07 |
| 7 | 0007_app_config_api.sql | 2026-11-21 05:16:30 |
| 8 | 0008_platform_completion.sql | 2026-11-21 06:12:00 |
| 9 | 0009_operational_indexes.sql | 2026-11-21 09:19:55 |
| 10 | 0010_dashboard_notifications_and_customer_phone.sql | 2026-11-21 12:56:15 |
| 11 | 0011_feature_entitlements.sql | 2026-12-20 14:11:17 |
| 12 | 0012_feature_policy_guards.sql | 2026-12-20 15:48:06 |
| 13 | 0013_feature_free_minimum_enforcement.sql | timestamp recorded as 1797781959 |
| 14 | 0014_fix_free_plan_case_enforcement.sql | timestamp recorded as 1797782063 |
| 15 | 0015_feature_policy_period_alignment.sql | timestamp recorded as 1797782546 |
| 16 | 0016_allow_unapproved_registry_reset.sql | timestamp recorded as 1797782566 |
| 17 | 0017_free_minimum_guard_approval_lifecycle.sql | timestamp recorded as 1797782578 |
| 18 | 0018_free_minimum_guard_noop_updates.sql | timestamp recorded as 1797782623 |
| 19 | 0019_include_required_free_features_in_floor.sql | timestamp recorded as 1797782648 |
| 20 | 0020_guard_required_free_feature_removal.sql | timestamp recorded as 1797787665 |

The migration names and applied ledger are recovered. The original SQL files for those migrations were not found in the available application repositories, so the original migration source history is not yet reconstructed. Do not fabricate historical migration files from names alone.

## Test D1
The configured test database was queried read-only and contains only the platform's `_cf_KV` and SQLite sequence tables. It does not yet contain the application schema. It is therefore isolated but not ready to run the Worker until a reviewed schema snapshot/migration set is installed.

## Important implications
- Migration 0002's name confirms that dynamic product-catalog work was part of the original server migration history, but the recovered v48 HTTP router did not expose `GET /api/v1/catalog`.
- The reconstruction branch adds that route in `server/src/index.js`, dynamically reading enabled product codes from D1 and composing the public per-product config documents.
- The test database still needs a schema and seed fixture before endpoint integration tests can be meaningful.
- No production writes were performed. No customer or license rows were exported into GitHub.
