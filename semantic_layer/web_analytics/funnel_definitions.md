# PulseTrack Wearables — Web Funnel & Attribution Definitions

This document provides shared funnel semantics loaded by the Metric Patrol Context Compiler so agents never mix incompatible conversion windows or uncleaned bot traffic.

## Canonical Checkout Funnel

1. **`landing_page_view`** — Deduplicated at `session_id` level after bot filtering.
2. **`product_viewed`** — Hardware PDP view (`band_core`, `band_pro_monthly`, `band_pro_annual`).
3. **`membership_plan_selected`** — Explicit selection of PulseTrack+ coaching/telemetry plan.
4. **`add_to_cart`** — Cart creation event; used to isolate PDP merchandising drops from checkout friction.
5. **`checkout_started`** — Payment step entry; monitors payment-gateway or shipping-fee drop-offs.
6. **`purchase_completed`** — Server-side confirmed transaction reconciled against `marts.mart_orders_cohorts`.

## Attribution Policy (`7d-click`)

- **Standard Window:** **7-day click-through (`7d_click`)** last non-direct paid click.
- **View-Through Exclusion:** 1-day view-through conversions reported inside ad managers are **excluded** from canonical Blended ROAS and CAC calculations to prevent double counting across Meta and Google.
- **Session Stitching:** `gclid`, `fbclid`, and `ttclid` override generic `utm_source` tags when present; sessions expire after 30 minutes of inactivity.

## Mandatory Bot & QA Filtering

Every funnel query must exclude:
- Known search/social crawlers and headless browser user agents.
- Datacenter ASN bursts (e.g., automated scraper traffic spiking `landing_page_view` without dwell time).
- Internal PulseTrack QA IP ranges and test orders (`is_test_order = 0`).
- Zero-interaction bounces with dwell time `< 400ms`.
