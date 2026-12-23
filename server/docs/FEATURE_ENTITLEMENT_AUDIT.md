# HMZ product feature and entitlement inventory — source audit

Audit date: 2026-12-23. This document records what the checked source files actually declare. It is not a final commercial policy approval.

## Cross-product facts
- All six products are enabled in the previously inspected Production D1 snapshot.
- The Production feature registry and policy tables are empty (0 rows each); the six app settings exist but have approved registry version 0.
- The current clients therefore still carry product-side entitlement declarations/logic. Do not enable server-side feature enforcement until the registry and policies have been populated and verified.
- The shared package supports three policy kinds: `unlimited`, `capped`, and `locked`. Unknown feature names fail closed in the shared package.
- Device cap and offline grace in the recovered Worker: 2 devices and 7 days.

## Product-by-product inventory

### PTP — PDF Toolkit Pro
Source: `ptp_licensing.py`.
- Declared feature keys: `operation` (capped; cap is supplied at startup as `trial_limit`) and `premium_tool` (locked).
- The code does not enumerate every premium tool by stable feature ID here; UI/tool-level mapping must be extracted from actual call sites before central registration.
- Store distribution is explicitly treated as Free by the shared entitlement implementation; Store does not bypass the policy.
- Do not invent a numeric cap from this adapter: `trial_limit` is passed in by the application.

### ITP — Image Toolkit Pro
Sources: `app/config.py`, `app/licence.py`.
- Free execution allowance: 10 batch operations (`batch`, capped).
- Pro-only tool IDs: `removebg`, `upscale`, `blurface`, `pipeline`.
- The UI/config and adapter identify the tools above; other image-editor tools must not be assumed Pro without inspecting their gate call sites.
- Store distribution is intended to follow the same Free/Pro policy as the normal build.

### OMNI — OmniCalc Studio
Sources: `docs/history/FREE_PRO_AND_PYTHONNET_FIX_AR.md`, `docs/history/OMNICALC_HUMAN_UI_GUIDE_FREE_PRO_FIX_AR.md`, `omnicalc_settings.py`, `omnicalc_license.py`.
- Product documentation explicitly describes Free: standard calculator, core symbolic mathematics, unit conversion/history, one Cartesian graph curve, and selected percentage/business/finance/basic math/geometry/date/everyday/amount-in-words calculators.
- Product documentation explicitly describes Pro: multiple graph curves and comparison; implicit/parametric/polar/inequality/3D graph modes; ODE, Fourier, numerical methods, linear algebra, advanced statistics, complex analysis, PDE; engineering labs (optimization, FFT, control, vector calculus, circuits, experimental data, FEM, validation, automation); research notebook and advanced project workflows; specialist statistics/calculus/engineering groups.
- The current `omnicalc_license.py` adapter configures the shared package without passing an `entitlements` map. The documented Free/Pro mapping is therefore implemented elsewhere in the app and is not yet represented as a stable shared-package feature registry in this adapter.
- A separate history report says the displayed Free/Pro guide was a proposed product split and explicitly says that report did not add actual gates; a later report says both UI and Python APIs enforce the main Pro workspaces/calculation endpoints. These documents describe different checkpoints. Resolve against the current source call sites before creating server policy rows.
- Store distribution is intended to be Free, same as portable.

### SCP — ScreenCast Pro
Source: `screencast_profile.py`.
- `record`: unlimited Free, with watermark and a five-minute cap applied by the app.
- `clean_capture`: locked (Pro).
- `camera_overlay`: locked (Pro).
- `teleprompter`: locked (Pro).
- `editor`: locked (Pro).
- `export_gif`: locked (Pro).
- `extra_formats`: capped (numeric cap must be recovered from the actual call sites/settings; not declared in this profile).
- Store distribution is intended to be Free, same as portable.

### SFH — Smart File Hub
Source: `sfh_profile.py`, `sfh_licensing_adapter.py`, `FEATURE_CATALOG.md`.
- Free, unlimited: `preview`, `undo`, `history`, `search`, `explorer`.
- Free capped: `execute`, 10 operations (`FREE_EXECUTIONS = 10)).
- Pro locked: `automation`, `watch`, `backup`, `vault`, `recovery`.
- The feature catalog describes many sub-capabilities under these groups; do not create separate server feature IDs until actual gate points are mapped.
- **Distribution inconsistency:** `hmz_licensing/entitlements.py` and `sfh_licensing_adapter.py` grant Pro to the Microsoft Store distribution, and the comments explicitly say Store is always Pro. This conflicts with the Free Store behavior documented/implemented in the other products. This must be deliberately resolved before centralizing policy; do not silently change it.

### VSP — HMZ Video Studio Pro
Source: `video_studio_entitlements.py` in `release/1.1.1-store-ready`.
- Free: full editor, unlimited 1080p export without watermark/counter, basic audio level/fades/speed, plain text with Segoe UI/Tahoma/Arial, basic sticker set.
- Pro gates: `export_4k`, `export_nvenc`, `ai_tools`, `audio_curve`, `speed_curve`, `ducking`, `eq`, `subtitles`, `templates`, `social_presets`, `custom_fonts`, `text_shadow`, `text_outline`, `sticker_library`, `sticker_own_image`.
- Existing projects with previously used Pro properties remain openable/previewable/exportable; gates apply when selecting/changing Pro features. Free export of a 4K project is reduced to 1080p with notice.
- The source says Store build is not privileged in the current VSP split (Pro comes from a license key).

## Central registry mapping status
| Product | Source inventory | Stable gate IDs | Server registry |
|---|---|---|---|
| PTP | Partial | 2 generic keys | Empty |
| ITP | Good initial map | 5 keys | Empty |
| OMNI | Product-level split, adapter gap | Not yet complete | Empty |
| SCP | Good initial map | 7 keys | Empty |
| SFH | Good initial map | 11 keys | Empty |
| VSP | Detailed gate list | 15 keys | Empty |

## Blocking decisions / implementation work
1. Resolve SFH Microsoft Store entitlement behavior.
2. Resolve OMNI's conflicting historical documentation and extract exact current gate call sites/IDs.
3. Recover PTP's `trial_limit` source and map premium tool IDs.
4. Recover SCP's `extra_formats` cap and exact feature consumption points.
5. Verify all gate call sites, including API/backend gates, not only UI visibility.
6. Define a versioned registry schema and canonical IDs, then stage registry/policy rows in a test database.
7. Keep current local enforcement as fallback until signed server entitlements are present and validated by every app.
