# TikTok Shop + Libri integration

This document tracks the productive shop workflows and which configuration values are still needed.

## Productive scheduler and status

GitHub Actions is the productive scheduler. Determine current operational status
from the workflow definitions and real GitHub Actions run logs, never solely from
README text, saved state files, or paused Codex tasks. The old local Codex tasks
at 08:30, 09:00, and 18:00 are paused legacy tasks. OpenClaw/OpenRouter is a
separate AI layer and does not currently schedule productive TikTok transactions.

Keep these flows distinct:

- Inventory reconciliation: `.github/workflows/tiktok-inventory-update.yml`
- Orders and tracking: `.github/workflows/tiktok-order-automation.yml`
- Catalog rotation: `.github/workflows/tiktok-weekly-catalog-rotation.yml`

Inventory runs use a dry-run preflight before applying changes and stop on
unexpected scope or incomplete stock data. Scheduled catalog rotation is live,
but limited to three balanced create/retire pairs per run. A new listing must be
confirmed by a TikTok follow-up read before the paired old SKU is set to zero;
the zero inventory update is also read back. Libri product-page sessions are
renewed proactively and retried after login redirects. Workflow failures create
a GitHub issue that links to the private run audit without including customer
data or credentials.

Do not claim that a flow works until a real run of the corresponding workflow
has completed successfully.

## Order and tracking workflow

Workflow: `.github/workflows/tiktok-order-automation.yml`. It is read only
(shadow) by default; scheduled runs can never write. Data flow, duplicate
protection, limits, kill switch, alarm handling and the go-live checklist are in
[hybrid-automation.md](hybrid-automation.md).

## Required secrets

Required for base order flow:

- `LIBRI_CUSTOMER_NUMBER`
- `LIBRI_USERNAME`
- `LIBRI_PASSWORD`
- `TIKTOK_APP_KEY`
- `TIKTOK_APP_SECRET`
- `TIKTOK_ACCESS_TOKEN` or `TIKTOK_REFRESH_TOKEN`

Recommended for stable operation:

- `TIKTOK_SHOP_CIPHER`
- `TIKTOK_WAREHOUSE_ID`
- `TIKTOK_MANUFACTURER_ID` — required for live EU catalog creation and must be associated with the seller account
- `TIKTOK_SHIPPING_PROVIDER_NAME` — default in workflow: `DHL`
- `TIKTOK_SHIPPING_PROVIDER_ID` — optional, but more reliable if TikTok requires the carrier ID
- `TIKTOK_SHIP_PACKAGE_PATH_TEMPLATE` — default in workflow: `/fulfillment/{version}/packages/{package_id}/ship`
- `LIBRI_DELIVERY_NOTE_URLS` — exact comma- or newline-separated Mein.Libri URLs where German Lieferscheine/Belege appear after login
- `LIBRI_DELIVERY_NOTE_GRACE_HOURS` — optional grace period before a submitted Libri order with no matching Lieferschein becomes a workflow failure; default: `36`
- `TIKTOK_AFFILIATE_AUDIT_PATHS` — optional comma- or newline-separated affiliate/sample probe endpoints if the app has Affiliate API scopes

## What is still not fully automatic

Everything that writes to Mein.Libri or TikTok fulfilment needs a manual,
confirmed live dispatch. Affiliate/sample approval stays manual.

## Scripts

- `scripts/order_pipeline.py`: the order workflow (read, check, order, tracking, report, alarm).
- `scripts/order_safety.py`: kill switch, live gate, transport write guard, masking.
- `scripts/libri_customer_submit.py`: Libri checkout steps; refuses to run without the live variables.
- `scripts/sync_libri_tracking_to_tiktok.py`: strict delivery-note matching used by the pipeline.
- `scripts/tiktok_order_automation.py`: TikTok API client and local package preparation.
- `scripts/libri_lieferschein_sync.py`: manual read-only delivery-note monitoring.
- `scripts/tiktok_shop_integration_audit.py`: manual read-only integration audit.
