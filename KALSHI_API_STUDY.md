# Complete Kalshi API Engineering Study

> **Scope & Provenance:** Synthesized from Kalshi's canonical specifications ([`specs/openapi.yaml`](specs/openapi.yaml) v3.39.0, [`specs/perps_openapi.yaml`](specs/perps_openapi.yaml), [`specs/perps_scm_openapi.yaml`](specs/perps_scm_openapi.yaml), [`specs/asyncapi.yaml`](specs/asyncapi.yaml) v3.0.0, [`specs/perps_asyncapi.yaml`](specs/perps_asyncapi.yaml) v3.0.0, and the three SBE XML schemas), official Mintlify documentation (`https://docs.kalshi.com/llms.txt`), and live Demo verification ([`demo_verification.json`](demo_verification.json)). Full machine-readable inventory: [`endpoint-map.json`](endpoint-map.json).

---

## 1. Architecture & All 7 API Surfaces

Kalshi operates two separate exchanges under one login — **Predictions** (CFTC-regulated binary/scalar event contracts, `event_contract`) and **Perps / Margin** (perpetual futures, `margined`) — plus clearing-member, FIX, external feed, and AI/MCP surfaces:

| # | Surface | Canonical Spec / Endpoint | Production | Demo | Scale |
|---|---|---|---|---|---|
| 1 | **Predictions REST** | [`specs/openapi.yaml`](specs/openapi.yaml) | `https://external-api.kalshi.com/trade-api/v2` (also `api.elections.kalshi.com/trade-api/v2`) | `https://external-api.demo.kalshi.co/trade-api/v2` (also `demo-api.kalshi.co/trade-api/v2`) | **125 paths, 147 ops, 273 schemas** |
| 2 | **Predictions WebSocket** | [`specs/asyncapi.yaml`](specs/asyncapi.yaml) + [`kalshi-predictions-sbe-v1.xml`](specs/kalshi-predictions-sbe-v1.xml) | `wss://external-api-ws.kalshi.com/trade-api/ws/v2` (`user-ws.kalshi.com` for `fill`/`user_orders`; `external-feeds.kalshi.com/trade-api/v2/external-feeds` for feeds) | `wss://external-api-ws.demo.kalshi.co/trade-api/ws/v2` (`user-ws.demo.kalshi.co`, `external-feeds.demo.kalshi.co`) | **17 channels, 58 messages, 24 SBE templates** |
| 3 | **Perps / Margin REST** | [`specs/perps_openapi.yaml`](specs/perps_openapi.yaml) | `https://external-api.kalshi.com/trade-api/v2` (under `/margin/*` & `/account/limits/perps`) | `https://external-api.demo.kalshi.co/trade-api/v2` | **45 paths, 59 ops, 109 schemas** |
| 4 | **Perps / Margin WebSocket** | [`specs/perps_asyncapi.yaml`](specs/perps_asyncapi.yaml) + [`kalshi-margin-sbe-v1.xml`](specs/kalshi-margin-sbe-v1.xml) | `wss://external-api-margin-ws.kalshi.com/trade-api/ws/v2/margin` (`margin-user-ws.kalshi.com` for `fill`/`user_orders`) | `wss://external-api-margin-ws.demo.kalshi.co/trade-api/ws/v2/margin` (`margin-user-ws.demo.kalshi.co`) | **11 channels, 25 messages, 8 SBE templates** |
| 5 | **Klear Clearing Member REST** | [`specs/perps_scm_openapi.yaml`](specs/perps_scm_openapi.yaml) | `https://api.klear.kalshi.com/klear-api/v1` | `https://demo-api.kalshi.co/klear-api/v1` | **24 paths, 28 ops, 55 schemas** |
| 6 | **FIX & Binary SBE FIX** | [`kalshi-fix-sbe-v1.xml`](specs/kalshi-fix-sbe-v1.xml) | Predictions: `mm.fix.elections.kalshi.com`, `marketdata.fix.elections.kalshi.com`; Margin: `margin-mm.fix.elections.kalshi.com`, `margin-marketdata.fix.elections.kalshi.com` | Predictions: `fix.demo.kalshi.co`, `marketdata.fix.demo.kalshi.co`; Margin: `margin-fix.demo.kalshi.co`, `margin-marketdata.fix.demo.kalshi.co` | **FIXT.1.1 / FIX50SP2, Ports 8228–8233, 47 SBE templates** |
| 7 | **Hosted MCP & CF Benchmarks** | Streamable HTTP / REST passthrough | `https://api.elections.kalshi.com/mcp` & `/trade-api/v2/cfbenchmarks/*` | `/trade-api/v2/cfbenchmarks/*` | **23 MCP tools** + CF Benchmarks passthrough |

- **Private Connectivity:** AWS PrivateLink is supported for REST and WebSocket (and VPC peering/PrivateLink for FIX).
- **Official SDKs:** `kalshi_python_sync`, `kalshi_python_async` (`kalshi-python` is deprecated), and `kalshi-typescript`. Kalshi explicitly warns that SDKs are published weekly (Tue–Wed) and may lag the live API; **treat `openapi.yaml` and `asyncapi.yaml` as the source of truth** (Ed25519 requires SDK >= 3.31.0).
- **Legacy `warp-ws` / `margin-warp-ws`:** Deprecated in favor of `user-ws.*` and `margin-user-ws.*`.

---

## 2. Authentication, Signing, Scopes & Key Lifecycle

### 2.1 API Key Request Signing (REST & WebSocket Handshake)
Credentials are environment-isolated (demo keys only work on demo; prod keys only work on prod). Every authenticated request requires three headers:
- `KALSHI-ACCESS-KEY`: API Key ID (UUID)
- `KALSHI-ACCESS-TIMESTAMP`: Unix epoch **milliseconds** as a string (must be within **±30 seconds** of Kalshi's clock, or `401 header_timestamp_expired`)
- `KALSHI-ACCESS-SIGNATURE`: Base64-encoded signature of `f"{timestamp}{METHOD.upper()}{path_without_query}"`

**Critical signing rules:**
1. **Strip query parameters** before signing (`/trade-api/v2/portfolio/orders`, never `?limit=5`).
2. **Include the full path prefix** from `/trade-api/v2` (or `/trade-api/ws/v2`, `/trade-api/ws/v2/margin`, `/trade-api/v2/external-feeds`).
3. **Algorithms:**
   - **Ed25519 (recommended):** Sign raw UTF-8 pre-sign bytes directly (RFC 8032); 64-byte signatures.
   - **RSA (2048-bit):** RSA-PSS with SHA-256, MGF1(SHA-256), salt length = `DIGEST_LENGTH` (32 bytes).
   - Note: `-----BEGIN PRIVATE KEY-----` (PKCS#8) does not distinguish RSA vs Ed25519 — inspect the parsed key type.

### 2.2 Key Lifecycle & Limits
- Up to **200** directly managed keys per account in production (`409 MAXIMUM_NUMBER_OF_API_KEYS_REACHED` if exceeded). Partner-issued keys are counted separately.
- `POST /api_keys` registers a client-generated public key; `POST /api_keys/generate` generates a key pair server-side (`key_type` defaults to `rsa` if omitted; pass `ed25519` explicitly).
- Keys can be **restricted to a single subaccount** (`0`–`63`) at creation (`subaccount` field).

### 2.3 API Key Scopes
Keys created without `scopes` receive `["read", "write"]`. Data-only accounts are always read-only regardless of requested scopes.
- **Parent-child hierarchy:**
  - `write` grants `write::trade`, `write::transfer`, `write::fcm_risk`, `write::block_trade_accept`.
  - `read` grants `read::portfolio_balance`, `read::block_trade_accept`.
  - `write::trade` also grants `write::block_trade_accept`.
  - Requesting `write` without `read` returns `400 write_scope_requires_read_scope`. Child scopes can be requested standalone.
- **Selected scope mappings:**
  - `read`: All authenticated `GET`s except `/portfolio/balance` (`read::portfolio_balance`) and `/communications/block-trade-proposals` (`read::block_trade_accept`).
  - `write::trade`: Order create/amend/decrease/cancel (`/portfolio/events/orders*`, `/margin/orders*`), order groups, exit triggers, RFQs/quotes/batches, combo & cover market creation, block trade propose/cancel, FCM position transfers.
  - `write::block_trade_accept`: Block trade accept/reject.
  - `write::transfer`: Intra-exchange transfers, subaccount transfers, target balance allocation.
  - `write::fcm_risk`: FCM subtrader creation and risk/category/cap controls.
  - `write`: API key create/delete, subaccount creation, netting updates, `POST /account/api_usage_level/upgrade`.
- Missing scope returns `403` with `code` naming the required scope (e.g., `insufficient_scope:_write::trade_required`).

### 2.4 Auth Errors, OAuth & Klear Bearer
- Header format errors return `401` with `signature_is_missing_from_headers`, `timestamp_is_missing_from_headers`, `header_timestamp_is_invalid`, or `header_timestamp_expired`.
- Credential rejections return `401 authentication_error` with `details` in `{INVALID_PARAMETER, NOT_FOUND, INCORRECT_API_KEY_SIGNATURE, PERMISSION_DENIED}`. Note: `500`/`503` with `authentication_error` indicates a transient server check failure (retry with backoff).
- **OAuth Compliance Partner (`kalshiOauthAccessToken`):** Bearer token with `read::compliance_partner` accepted on `/portfolio/fills`, `/historical/fills`, `/portfolio/positions`, `/portfolio/settlements`, `/margin/fills`, `/margin/orders`, `/margin/positions`, `/margin/balance`, `/margin/risk`.
- **Klear Clearing Member API (`/klear-api/v1`):** `Authorization: Bearer <admin_user_id>:<access_token>` generated at `https://klearing.kalshi.com`.

---

## 3. Rate Limits, Token Buckets, Costs & Tiers

### 3.1 Token-Bucket Model & Bursting
Every authenticated request consumes tokens (default **10 tokens**). Buckets refill continuously; there are no fixed-minute resets.
- **3-second burst capacity** (`capacity = 3 × rate`): Basic & Advanced Predictions Read buckets, and Write buckets **above** Basic tier (both Predictions and Perps).
- **1-second capacity (no idle banking)**: Predictions Read above Advanced, Perps Read (all tiers), Basic Write (Predictions & Perps).

| Tier | Predictions Read/s | Predictions Write/s | Perps Read/s | Perps Write/s | Max Concurrent WS |
|---|---|---|---|---|---|
| **Basic** | 200 (cap 600) | 100 (cap 100) | 400 (cap 400) | 200 (cap 200) | 200 |
| **Advanced** | 300 (cap 900) | 300 (cap 900) | 600 (cap 600) | 600 (cap 1,800) | 200 |
| **Expert** | 600 | 600 (cap 1,800) | 600 | 1,200 (cap 3,600) | 200 |
| **Premier** | 1,200 | 1,200 (cap 3,600) | 1,000 | 3,000 (cap 9,000) | 500 |
| **Paragon** | 2,400 | 2,400 (cap 7,200) | 2,000 | 6,000 (cap 18,000) | 750 |
| **Prime** | 4,800 | 4,800 (cap 14,400) | 4,000 | 12,000 (cap 36,000) | 1,000 |
| **Prestige** | 12,000 | 9,600 (cap 28,800) | 6,000 | 24,000 (cap 72,000) | 1,000 |

- **Earning tiers:** Basic on signup; Advanced via `POST /account/api_usage_level/upgrade` (requires >=1 of latest 100 Predictions orders via API, costs 30 Write tokens); Expert–Prestige earned daily from 30-day trailing volume share (`your_30d_vol / (prev_month_exchange_vol × 2)`), granted for 30 days with hysteresis (e.g., Expert earn 0.075% / keep 0.05%; Prestige earn 1.00% / keep 0.80%).

### 3.2 Special Buckets & Per-Shard Write Budgets
- **Predictions per-shard Write buckets:** Single order writes with `exchange_index >= 1` bill that shard's Write bucket (`0` bills unscoped Write; `-1` or omitted auto-routed bills **every** shard's Write bucket). Batch creates/cancels always bill the unscoped Write bucket. RFQ/quote writes bill **shard 1**.
- **REST & FIX share** the same Read/Write buckets.
- **Dedicated isolated buckets:**
  - `GET /portfolio/balance`: Basic/Advanced **1 req/s** (`X-Ratelimit-Limit: 10`), higher tiers **5 req/s**, 1s capacity (no burst).
  - `POST /portfolio/intra_exchange_instance_transfer`: **600 tokens/min** (60 transfers/min) across all tiers.
  - `GET /communications/quotes/stats`: Observed live on demo with `X-Ratelimit-Limit: 10` (1 req/s).
- **Batch billing:** No token discount — 25 batch creates cost `25 × 10 = 250` tokens; 25 batch cancels cost `25 × 2 = 50` tokens; whole batch must fit at once.

### 3.3 Authoritative Non-Default Endpoint Costs (`GET /account/endpoint_costs`)
Verified live on Demo:
- **1 token:** `DELETE /margin/orders/{order_id}`, `POST /margin/orders/{order_id}/decrease`, `DELETE /communications/rfqs/{rfq_id}/quotes/{quote_id}`, `PUT /communications/rfqs/{rfq_id}/quotes/{quote_id}/confirm`, `PUT /communications/rfq_batches/{rfq_batch_id}/quotes/{batch_quote_id}/confirm`
- **2 tokens:** `GET /portfolio/orders/{order_id}`, `DELETE /portfolio/events/orders`, `DELETE /portfolio/events/orders/{order_id}`, `DELETE /portfolio/events/orders/batched`, `POST /communications/quotes`, `GET/DELETE /communications/quotes/{quote_id}`, `GET /communications/rfqs/{rfq_id}/quotes/{quote_id}`, `DELETE /communications/rfq_batches/{rfq_batch_id}/quotes/{batch_quote_id}`
- **5 tokens:** `GET /margin/balance`
- **30 tokens:** `POST /account/api_usage_level/upgrade`, `POST /communications/rfq_batches`
- **50 tokens:** `GET /cfbenchmarks`, `GET /cfbenchmarks/*endpoint` (and observed live on `GET /events` and `GET /markets/trades`!)
- **200 tokens:** `GET /margin/fcm/im_cap`

**Headers & 429:** Responses carry `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset` (seconds to full), `X-RateLimit-Cost`. `429 too_many_requests` has **no `Retry-After`** header — back off exponentially.

---

## 4. Market Data, Orderbook Mechanics & Fixed-Point Representation

### 4.1 Binary Orderbook Mechanics
- **Bids-only book:** `GET /markets/{ticker}/orderbook` returns `orderbook_fp: {yes_dollars: [[price, count], ...], no_dollars: [[price, count], ...]}`. Asks are not returned separately because in a `$1.00` binary contract, a YES bid at `$p` is economically equivalent to a NO ask at `$(1 - p)`.
- **Ascending sort:** Best (highest) bid is the **last** element of each array.
- **Unknown-ticker `200` trap:** `GET /markets/{ticker}/orderbook` and `GET /markets/orderbooks` return `200` with empty arrays for non-existent/archived tickers rather than `404`. Verify existence via `GET /markets/{ticker}`.
- **CRITICAL `tickers` parameter mismatch between Predictions and Perps:**
  - `GET /markets/orderbooks` (Predictions) has `style: form, explode: true` -> **MUST use repeated query params** (`?tickers=A&tickers=B`). Sending CSV (`?tickers=A,B`) is treated as a single literal ticker `"A,B"` and returns one empty book!
  - `GET /margin/markets/orderbooks` (Perps) has `style: form, explode: false` -> **MUST use CSV** (`?tickers=A,B`). Sending repeated params returns `400`.

### 4.2 Fixed-Point Fields & Price Grids
- **Prices (`*_dollars`):** 4-decimal-place dollar strings (e.g., `"0.4200"`).
- **Contract counts (`*_fp`):** 2-decimal-place strings (e.g., `"13.00"`). Fractional trading requires `fractional_trading_enabled == true` on the market.
- **Margin monetary amounts:** Up to **6 decimal places** in Perps REST (keeping field names) and `_fp` counterparts in Klear SCM.
- **Empty-ask sentinel in Perps:** `GET /margin/markets` returns `"ask": "922337203685477.5807"` (`INT64_MAX / 10000`) when `ask_size_fp == "0.00"`. Always check `ask_size_fp != "0.00"`!
- **Dynamic Price Grids (`price_ranges`):** Never hardcode `$0.01` ticks or switch on `price_level_structure` names. Read `market.price_ranges` (`[{start, end, step}]`) and snap prices to the matching band's `step`. Known structures include `linear_cent` (`$0.01`), `deci_cent` (`$0.001`), `tapered_deci_cent` (`$0.001` below `$0.10` / above `$0.90`, `$0.01` center), `center_*_edge_*_cent` (`whole`=`$0.01`, `half`=`$0.005`, `quint`=`$0.002`, `deci`=`$0.001`, `centi`=`$0.0001`).

---

## 5. V2 Orders, Direction, Exit Triggers, Order Groups & Errors

### 5.1 V2 Order Endpoints & Direction
- Legacy write endpoints under `/portfolio/orders` are removed and return `410 deprecated_v1_order_endpoint`. All Predictions order writes use `/portfolio/events/orders*`.
- **Single-book direction (`side`):** `"bid"` = buy YES (legacy `buy yes` / `sell no`); `"ask"` = sell YES / buy NO (legacy `buy no` / `sell yes`). Price is **always the YES price** (`$0.0001`–`$0.9999` on grid).
- **Response direction fields:** Read `outcome_side` (`yes` | `no`) and `book_side` (`bid` | `ask`, where `bid ≡ yes`, `ask ≡ no`). On public trades, read `taker_outcome_side` and `taker_book_side`. Legacy `action`, `side`, `is_yes`, `purchased_side`, `taker_side` are deprecated.
- **Top-level V2 write responses:** `POST /portfolio/events/orders`, `.../amend`, and `.../decrease` return `order_id`, `client_order_id`, `remaining_count`, `fill_count`, `ts_ms` directly at the **top level** (not wrapped in `{"order": ...}`).
- **`time_in_force`:** `good_till_canceled` (optionally with `expiration_time` in **seconds**), `immediate_or_cancel`, `fill_or_kill`. `GTT` is rejected. `post_only: true` is only valid with `good_till_canceled`. `reduce_only: true` is only valid with `immediate_or_cancel` (Predictions).
- **`self_trade_prevention_type`:** Required on V2 create (`taker_at_cross` or `maker`).
- **TP/SL Exit Triggers:** `POST /portfolio/events/orders/with_exit_trigger` and `GET/PUT/DELETE /portfolio/positions/{ticker}/exit_trigger` support stop-loss / take-profit brackets on Predictions positions.

### 5.2 Order Groups
- Automatic cancellation when matched contracts exceed `contracts_limit_fp` over a rolling **15-second** window in Predictions (vs **3-second** window in Perps).
- States: `Active` -> `Triggered` (cancels all resting orders in the group, rejects new ones with `400 exceeded_order_group_contracts_limit` until `PUT .../reset`).
- Scoped to `(subaccount, exchange_index)`. Note: `GET /portfolio/order_groups` and `GET /margin/order_groups` return `{}` (omitting the `order_groups` key) when no groups exist.

### 5.3 Order Errors & `400` Body Shapes
- **Three `400` body shapes** (and Dec 17, 2026 OpenAPI spec alignment):
  1. Standard envelope: `{"error": {"code": "...", "message": "...", "details": "..."}}`
  2. Top-level error object (malformed JSON/type): `{"code": "bad_request", "message": "...", "details": "..."}`
  3. Top-level `msg` only (path/query validation, observed live on `/margin/markets/orderbooks` repeated `tickers` and `/margin/corporate_action_payment_history`): `{"msg": "..."}`
- **Key HTTP codes:**
  - `201` can still mean 0 resting contracts (`immediate_or_cancel` unfilled, `taker_at_cross` self-trade cancel, `reduce_only` capped to 0) — always inspect `fill_count` and `remaining_count`.
  - `400`: `invalid_order`, `invalid_parameters`, `invalid_price`, `invalid_order_size`, `insufficient_balance`, `too_many_open_orders`, `exceeded_order_group_contracts_limit`, `invalid_amend_quantity_for_order`, `AMEND_ORDER_NO_OP`, `EXPIRED_TIMESTAMP`, `too_many_orders_in_batch`.
  - `403`: `permission_denied`, `subaccount_is_restricted_by_API_key`, or geo-restriction sentence with underscores (observed live on `KXELONMARS-99`: `Trading_is_not_currently_allowed_in_<State>_on_markets_in_Sports,_Elections,_Politics,_Culture,_and_Mentions.`).
  - `404`: `not_found`, `market_not_found`, `order_group_not_found`, `insufficient_shard_balance`.
  - `409`: `order_already_exists`, `fill_or_kill_insufficient_resting_volume`, `market_inactive`, `trading_is_paused`, `exchange_is_paused`, `DECREASE_POSITION_ONLY`, `TRADING_BLOCKED`.
  - `408` / `5xx`: Outcome unknown! Reconcile via `GET /portfolio/orders` (using `client_order_id`) before retrying.

---

## 6. Balances, Exchange Sharding, Subaccounts & Fee Rounding

- **Exchange Sharding:** Predictions splits markets across matching engine shards (`exchange_index`, e.g., shard `0` Default, shard `1` Combos/Demo shard 1, etc. — 5 shards `0`–`4` observed on Demo `/exchange/status`). API orders are **not** auto-funded across shards; fund the target shard first or set `POST /portfolio/target_balance_allocation` (auto-rebalances every 10s when drift >= **$100**).
- **Subaccounts:** Primary (`0`) and numbered (`1`–`63`), separate for Predictions and Perps. `POST /portfolio/subaccounts` requires Advanced tier in production (not enforced in demo).
- **CRITICAL 100x Unit Trap on Transfers:**
  - `POST /portfolio/intra_exchange_instance_transfer` (between shards or Predictions <-> Perps) takes `amount` in **centicents** (`$0.0001` = 1).
  - `POST /portfolio/subaccounts/transfer` and `POST /portfolio/margin/subaccounts/transfer` take `amount_cents` in **cents** (`$0.01` = 1).
- **Fee Rounding & Fee Accumulator:**
  - Direct members align balances to **`$0.0001`** (`0.01c`); non-direct members align to **`$0.01`** (`1c`).
  - Trade fees have 6-decimal (`$0.000001`) granularity. Each fill computes `trade_fee = ceil_6dp(model_fee)`, `aligned_change = floor_precision(revenue - trade_fee)`, `rounding_fee = (revenue - trade_fee) - aligned_change`. Overpayment accumulates per order across all fills (taker and maker) and rebates in increments of target precision (net fee >= `$0.00`).

---

## 7. Market Lifecycle, Settlement, Maintenance & Historical Tiering

- **8 Market Statuses:** `initialized` -> `active` -> `inactive` (paused) -> `closed` -> `determined` -> `disputed` -> `amended` -> `finalized`.
  - Filter mapping on `GET /markets?status=`: `unopened` (`initialized`), `open` (`active`), `paused` (`inactive`), `closed` (past `close_time` not `finalized`), `settled` (`finalized`).
  - **Implicit (no WS event):** `initialized -> active` (`open_time`), `active/inactive -> closed` (`close_time`).
  - **Explicit (WS event):** `deactivated`, `activated` (**cancels all resting orders on reactivation**), `close_date_updated`, `determined`, `settled`.
  - Once `close_time` passes, all order operations including cancels are rejected.
- **Settlement:** Binary YES/NO pays `$1.00`; scalar pays settlement value to YES and `$1 - value` to NO. Events with `collateral_return_type` (`MECNET` or `DIRECNET`) round settlement fees across the event's markets per subaccount. **Settlement Bounds** (`settlement_bounds_type: floor`, `settlement_floor_dollars`) release guaranteed minimum YES payouts early (launch TBA).
- **Maintenance Windows:** Scheduled every **Thursday 3:00–5:00 AM ET** (trading pause: cancels/decreases allowed; places/amends return `409 trading_is_paused`). Exchange pause (`409 exchange_is_paused`) rejects all order ops including cancels. Only trust `GET /exchange/status` flags on HTTP `200` (a `500`/`503`/`504` can return `{"exchange_active": false, "trading_active": false}` without meaning the exchange is paused — observed live on Demo!).
- **Historical Data Partitioning:** `GET /historical/cutoff` returns 4 independent timestamps: `market_settled_ts`, `trades_created_ts`, `orders_updated_ts`, `market_positions_last_updated_ts`. Settled positions move to `GET /historical/positions` only after their **entire event** completes handoff; until then, query `GET /portfolio/positions?settlement_status=settled`.

---

## 8. Communications (RFQ / Block Trades), Multivariate & Cover Markets

- **RFQs & Quotes (`/communications/*`):** Two-step lock (`Create RFQ` -> `Create Quote` (`yes_bid`+`no_bid`) -> `Accept Quote` -> `Confirm Quote`). `GET /communications/id` returns your **hashed** `communications_id` (not raw UUID; passing it as `quote_creator_user_id` to `GET /communications/quotes` returns `403 You_cannot_request_the_quotes_of_another_user.`).
  - `obscure_creator_id: true` (always on for `KXRFQ` cover markets) masks `creator_id` / `rfq_creator_id` with SHA-256 empty-string hash `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` until execution.
  - **RFQ Batches:** `POST/GET/DELETE /communications/rfq_batches*` support multi-leg/batch RFQs and best-quote aggregation.
  - **Block Trades:** Minimum 25,000 contracts (50,000 on some markets); `GET/POST/DELETE /communications/block-trade-proposals*` + `accept`/`reject`.
  - **Deprecated flat quote routes:** `GET/DELETE/PUT /communications/quotes/{quote_id}*` are deprecated in favor of `/communications/rfqs/{rfq_id}/quotes/{quote_id}*`.
- **Multivariate Combos:** `GET/POST /multivariate_event_collections*` + `GET /events/multivariate`.
- **On-Demand Cover Markets:**
  - **Weather Point:** `GET /weather_point_markets/availability`, `POST /weather_point_markets` (CONUS/AK/HI/PR/etc. lat/lon + threshold).
  - **Concert Cancellation:** `GET /concert_cancellation_markets/availability`, `.../concerts`, `.../concerts/search`, `POST /concert_cancellation_markets` (JamBase events).
  - **Flight Disruption:** `GET /flight_disruption_markets/availability`, `.../flights`, `POST /flight_disruption_markets` (US flights, 30m delay steps).
- **Live Data, Milestones, Structured Targets & Incentives:**
  - `GET /live_data/milestone/{id}`, `.../batch`, `.../game_stats`, `GET /live_data/events/{event_ticker}`, `GET /live_data/weather/{city}` & `.../calibrations`.
  - `GET /incentive_programs`, `GET /incentive_schedules`, `GET /dlp_programs`.

---

## 9. Complete Predictions REST Endpoint Summary (147 Ops)

All 147 operations from [`specs/openapi.yaml`](specs/openapi.yaml) are indexed with full parameters, request bodies, token costs, and live Demo probe results in [`endpoint-map.json`](endpoint-map.json):

| Tag | Ops | Key Endpoints |
|---|---|---|
| `account` | 4 | `GET /account/limits`, `GET /account/endpoint_costs`, `GET /account/api_usage_level/volume_progress`, `POST /account/api_usage_level/upgrade` |
| `api-keys` | 4 | `GET/POST /api_keys`, `POST /api_keys/generate`, `DELETE /api_keys/{api_key}` |
| `exchange` | 4 | `GET /exchange/status`, `GET /exchange/schedule`, `GET /exchange/user_data_timestamp`, `GET /series/fee_changes` |
| `search` | 2 | `GET /search/tags_by_categories`, `GET /search/filters_by_sport` |
| `market` | 9 | `GET /markets`, `GET /markets/{ticker}`, `GET /markets/{ticker}/orderbook`, `GET /markets/orderbooks`, `GET /markets/candlesticks`, `GET /markets/trades`, `GET /series`, `GET /series/{series_ticker}`, `GET /series/{series_ticker}/markets/{ticker}/candlesticks` |
| `markets` (Cover) | 9 | Weather Point (`availability`, `POST`), Concert Cancellation (`availability`, `concerts`, `concerts/search`, `POST`), Flight Disruption (`availability`, `flights`, `POST`) |
| `events` | 7 | `GET /events`, `GET /events/multivariate`, `GET /events/fee_changes`, `GET /events/{event_ticker}`, `GET /events/{event_ticker}/metadata`, `GET /series/{series_ticker}/events/{ticker}/candlesticks`, `.../forecast_percentile_history` |
| `orders` | 12 | `GET /portfolio/orders*` (list, single, queue_positions, queue_position), `POST/DELETE /portfolio/events/orders` (single, batched, `with_exit_trigger`, `amend`, `decrease`) |
| `order-groups` | 7 | `GET /portfolio/order_groups*`, `POST .../create`, `DELETE .../{id}`, `PUT .../{id}/{limit,reset,trigger}` |
| `portfolio` | 22 | `balance`, `positions`, `settlements`, `fills`, `deposits`, `withdrawals`, `credit_history`, `summary/total_resting_order_value`, `positions/{ticker}/exit_trigger` (`GET/PUT/DELETE`), `subaccounts*` (create, transfer, balances, transfers, netting `GET/PUT`), `intra_exchange_instance_transfer*`, `target_balance_allocation` (`GET/POST`) |
| `communications` | 31 | `id`, `rfqs*` (list/create/get/delete + nested `quotes/{quote_id}` get/delete/accept/confirm), `rfq_batches*` (list/create/get/delete/accept/best_quotes/quotes), `quotes` (`GET/POST/stats` + 4 deprecated flat routes), `block-trade-proposals*` (list/propose/cancel/accept/reject) |
| `multivariate` | 3 | `GET /multivariate_event_collections`, `GET/POST /multivariate_event_collections/{collection_ticker}` |
| `milestone` | 2 | `GET /milestones`, `GET /milestones/{milestone_id}` |
| `structured-targets` | 2 | `GET /structured_targets`, `GET /structured_targets/{structured_target_id}` |
| `live-data` | 7 | `GET /live_data/milestone/{id}`, `GET /live_data/{type}/milestone/{id}`, `GET /live_data/batch`, `.../game_stats`, `GET /live_data/events/{event_ticker}`, `GET /live_data/weather/{city}`, `.../calibrations` |
| `incentive-programs` | 3 | `GET /incentive_programs`, `GET /incentive_schedules`, `GET /dlp_programs` |
| `historical` | 8 | `cutoff`, `markets`, `markets/{ticker}`, `markets/{ticker}/candlesticks`, `trades`, `fills`, `orders`, `positions` |
| `fcm` | 11 | `fills`, `orders`, `positions`, `POST /fcm/positions/transfers`, `subtraders` (`GET/POST`), `event_contract_daily_cap` (`GET/PUT/DELETE`), `blocked_categories` (`GET/PUT`) |

---

## 10. Perps / Margin REST (59 Ops) & Klear SCM REST (28 Ops)

### 10.1 Perps / Margin Mechanics (`specs/perps_openapi.yaml`)
- **Contract sizing:** Perps prices are per **contract**, tracking `underlying_price × underlying_multiplier × contract_size` (e.g., `KXAAPLPERP1` on Demo has `contract_size = "0.020000"`, `tick_size = "0.0001"`).
- **Price Banding:** Orders must satisfy all active bands:
  - **Book band:** Bid <= `max(2 × best_ask, best_ask + 1000 ticks)`; Ask >= `min(0.5 × best_bid, best_bid - 1000 ticks)` (or underlying reference price if opposite side empty).
  - **Fair-value band (US equities):** 5% around reference/midpoint anchor (8% around 30s book MA, or 25% first 10 min; 2.4× wider for IOC/FOK).
  - **Overnight settlement band (US equities 8 PM–4 AM ET):** Within 20% of 4 PM ET settlement price.
- **Funding:** Scheduled per asset class in US Eastern Time (crypto every 8h at 12 AM, 8 AM, 4 PM ET). Endpoints: `/margin/funding_rates/{estimate,historical,premium_index}` and `/margin/funding_history`.
- **Corporate Actions:** Stock splits, cash adjustments, ticker changes (`/margin/corporate_actions`, `/margin/corporate_action_payment_history`).
- **Exit Triggers:** Separate **isolated** (`/margin/isolated/positions/{ticker}/exit_trigger`) and **cross** (`/margin/cross/positions/{ticker}/exit_trigger*`, supporting multiple brackets + trailing stops via `trail_amount`/`trail_bps` and `anchor_order_id`) endpoints.
- **Unavailable on Margin:** Batch order create/cancel, queue positions, events/series/milestones/MVE, RFQs, historical endpoints, exchange schedule.
- **FCM Margin Controls:** 10 endpoints under `/margin/fcm/*` (`im_cap`, `notional_risk_limit`, `subtraders`, `subtraders/risk_controls`, `positions/transfers`).

### 10.2 Klear Clearing Member API (`specs/perps_scm_openapi.yaml`, 28 Ops)
- Base URL: `/klear-api/v1` with `Bearer <admin_user_id>:<access_token>`.
- **Capabilities:** Active obligations & obligation history (`/margin/active_obligations`, `/margin/obligation_history`, plus per-obligation `settlement_details`, `funding_payments`, `corporate_action_payments`, `maintenance_margin_details`), maintenance margin estimation (`POST /margin/estimate_maintenance_margin`), guaranty fund & settlement buffer balance + MFA-gated wire withdrawals (`POST /margin/settlement_balance_withdrawal`), CFTC large-trader positions, FCM margin API key minting (`/fcm/margin/api_keys*`), and netted subtrader groups (`/fcm/margin/subtrader_groups*`).

---

## 11. Real-Time WebSockets & Binary SBE

### 11.1 Channels & Commands
- **Predictions (`asyncapi.yaml`, 17 channels):**
  - *Public market data:* `orderbook_delta` (max 500k markets/conn; supports `use_yes_price: true` for unified YES-leg pricing, `update_interval_ms: 0 | 100 | 1000` conflation, `clock` field), `ticker`, `trade`, `market_lifecycle_v2`, `multivariate_market_lifecycle`, `cover_market_lifecycle`.
  - *Private (auth required):* `fill`, `user_orders`, `market_positions`, `order_group_updates`, `communications` (RFQs, quotes, batch RFQs/quotes, best quotes).
  - *External feeds (`external-feeds.*` host):* `ebattle_scores`, `cfbenchmarks_value`, `cfbenchmarks_value_5hz`, `pyth_value`.
  - *Dedicated low-latency user hosts (`user-ws.*`, `margin-user-ws.*`):* Serve **only** `fill` and `user_orders` (other channels return error code `8`).
- **Margin (`perps_asyncapi.yaml`, 11 channels):** `orderbook_delta`, `ticker`, `trade`, `fill`, `user_orders`, `order_group_updates`, `market_lifecycle_v2`, plus margin-only `corporate_actions` and `exchange_status`. **All margin WS timestamps use Unix epoch ms with `_ms` suffix** (no RFC3339 strings).
- **Commands:** `subscribe`, `unsubscribe`, `list_subscriptions`, `update_subscription` (`add_markets`, `delete_markets`, `get_snapshot`).

### 11.2 Keep-Alive, Disconnects & Error Codes
- Server sends WebSocket Ping (`0x9`, body `heartbeat`) after **10 seconds** without sending any data message.
- **Slow-reader disconnect:** If a message sits unsent for **15 seconds**, server closes with code `1008` (`WebSocket server delivery exceeded 15 seconds`).
- **Error codes (1–29):** Notable codes include `8` (Unknown channel), `9` (Auth/entitlement required), `10` (Channel error — terminal on running sub), `25` (Subscription buffer overflow — terminal), `26` (>500k markets), `27` (Too many `orderbook_delta` subscribes), `29` (`update_interval_ms` must be `0`, `100`, or `1000`). Terminal errors `10` and `25` end only that `sid` (emitting `error` then `unsubscribed`), not the whole connection.

### 11.3 Binary SBE WebSockets
- Negotiate via `Sec-WebSocket-Protocol`: `kalshi.predictions.sbe.v1` (Schema ID `1`, 24 templates) or `kalshi.margin.sbe.v1` (Schema ID `2`, 8 templates).
- Commands/acks/errors stay JSON text (`0x1`); market data & private updates arrive as SBE binary (`0x2`) starting with an 8-byte little-endian SBE header `<HHHH` (`blockLength`, `templateId`, `schemaId`, `version`). Verified live on Demo: Predictions `OrderbookSnapshot` (`templateId=1, schemaId=1, blockLength=57`) and Margin `MarginOrderbookSnapshot` (`templateId=1, schemaId=2, blockLength=32`).

---

## 12. FIX & Binary SBE FIX

- **Protocol:** `FIXT.1.1` / `FIX50SP2` over TLS >= 1.2; `SenderCompID` = API Key UUID. **1 connection per API key**; do **not** share keys between Predictions and Margin FIX gateways.
- **Sessions (Ports):** `8228` `KalshiNR` (non-retransmission order entry), `8229` `KalshiDC` (drop copy, gated), `8230` `KalshiRT` (retransmission order entry, gated), `8231` `KalshiPT` (Predictions post-trade settlement reports, gated), `8232` `KalshiRFQ` (Predictions maker RFQ), `8233` `KalshiMD` (market data host only).
- **Critical Logon (`35=A`) rules:**
  - **Do NOT send `SenderSubID<50>` on Logon** (rejected with Logout — send operator ID per order message).
  - Send `ResetSeqNumFlag<141>=Y` on non-retransmission (`KalshiNR`, `KalshiMD`) sessions; `HeartbeatInt<108>` >= 3.
  - Key custom tags: `CancelOrdersOnDisconnect<8013>`, `UseDollars<21005>` (always on in Margin), `CancelOrderOnPause<21006>`, `SkipPendingExecReports<21011>`, `PreferBetterQuote<21022>`, `ObscureCreatorId<21034>`.
- **Binary SBE FIX:** Dedicated TLS ports per product/session; uses `0xeb50` 6-byte framing header (`uint32be totalLen`, `uint16be 0xeb50`) + SBE Schema ID `3`, Version `1` ([`specs/kalshi-fix-sbe-v1.xml`](specs/kalshi-fix-sbe-v1.xml), 47 templates covering session `1–11`, MD `100–106`, orders `200–217`, maker RFQ `300–318`).

---

## 13. Hosted MCP Server & CF Benchmarks Passthrough

- **Hosted MCP (`https://api.elections.kalshi.com/mcp`, Streamable HTTP):** Verified live with **23 tools**:
  - *Public (`noauth`, 10):* `search_markets`, `get_event_odds`, `get_market`, `get_market_orderbook`, `get_market_links`, `search_perps_markets`, `get_perps_market`, `get_perps_market_orderbook`, `get_perps_market_links`, `submit_feedback`. (Count confirmed against `endpoint-map.json`.)
  - *Portfolio (`oauth2 read::mcp_portfolio`, 10):* `get_balance`, `get_positions`, `get_orders`, `get_fills`, `get_settlements`, `get_perps_balance`, `get_perps_positions`, `get_perps_orders`, `get_perps_fills`, `get_perps_risk`.
  - *Alerts (`oauth2`):* `get_price_alerts` (`read::mcp_alerts`, 1), `create_price_alert` + `delete_price_alert` (`write::mcp_alerts`, 2). Total: 10 + 10 + 1 + 2 = **23 tools**.
- **CF Benchmarks REST Passthrough:** `GET /trade-api/v2/cfbenchmarks/*` forwards to `https://www.cfbenchmarks.com/api/v1/*` wrapped in `data`, strips `includeVerification`, costs **50 Read tokens** per call (returned `503 service_unavailable` on Demo during verification).

---

## 14. Live Demo Verification Summary & High-Impact Gotchas

- **Verification Artifacts:** [`verify_demo.py`](verify_demo.py) and [`demo_verification.json`](demo_verification.json) (captured `2026-12-09T02:13:50Z`) ran 78 Predictions REST GET probes (**71 × 2xx**, 7 expected non-2xx: geo-gated, missing-params, and a transient `503` on `/exchange/status`), 30 Perps REST GET probes (**21 × 2xx**, 9 expected non-2xx: `margin/enabled=false` 403s and param-validation 400s), CF Benchmarks (`503`), Klear SCM (`401 missing_parameters`), Hosted MCP (`200`, 23 tools, `search_markets` call `200`), and **all 7 WebSocket checks succeeded** — 5 connected JSON hosts plus 2 binary SBE handshakes (`kalshi.predictions.sbe.v1` / `kalshi.margin.sbe.v1`).
- **Demo Account State:** Tier `basic`, `balance_dollars = "7.0890"` on shard 0 (unchanged after verification, `cleanup_ok: true`, `0` resting orders, `0` order groups), `margin/enabled = false`, RFQ/politics/sports/world markets geo-restricted in the demo account region (`403`). The recorded write-lifecycle test on `KXWARMING-50` (`POST /portfolio/events/orders`) returned **`503 service_unavailable`** from the matching engine; no successful `201` write appears in this verification artifact. (Successful V2 `201` writes were exercised separately earlier in the engagement on other markets and are documented in the engineering log, not in this file.)

### Top 10 Engineering Gotchas
1. **`tickers` encoding flips:** `GET /markets/orderbooks` requires repeated `?tickers=A&tickers=B` (`explode: true`); `GET /margin/markets/orderbooks` requires CSV `?tickers=A,B` (`explode: false`).
2. **Transfer units differ 100x:** `intra_exchange_instance_transfer` uses **centicents**; `subaccounts/transfer` uses **cents**.
3. **Empty orderbook / unknown ticker returns `200 []`:** Validate ticker existence with `GET /markets/{ticker}`.
4. **Perps empty ask sentinel:** `"ask": "922337203685477.5807"` means empty ask (`ask_size_fp == "0.00"`).
5. **V2 order responses are flat:** `order_id` and `remaining_count` are at the top level of `CreateOrderV2Response`, not under `order`.
6. **Three `400` shapes:** Check `error.code`, then top-level `code`, then top-level `msg`.
7. **Zero-burst 1 req/s buckets:** `GET /portfolio/balance` and `GET /communications/quotes/stats` have `X-Ratelimit-Limit: 10` (1 req/s, no burst).
8. **Empty order groups omit key:** `GET /portfolio/order_groups` and `GET /margin/order_groups` return `{}` when empty.
9. **`/communications/id` vs `quote_creator_user_id`:** `/communications/id` returns a **hashed** ID; do not pass it as `quote_creator_user_id` to `GET /communications/quotes`.
10. **Exchange status `503`:** A `503` on `/exchange/status` can carry `{"exchange_active": false, "trading_active": false}` — only trust those flags on HTTP `200`.
