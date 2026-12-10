# Kalshi Demo Engagement Record — Final

**Period:** 2026-12-08 ~17:00 UTC → 2026-12-09 20:44 UTC (~28h)
**Account:** demo key `7ee6b180-...` (basic tier, Ed25519, Utah geo-block on Sports/Politics/Culture/Mentions/RFQ)
**Author:** HEADHUNTER engagement session

---

## Final Account State (20:44 UTC Dec 9)

| Metric | Value |
|---|---|
| Cash | $0.6567 |
| Portfolio marked | $58.30 |
| Realized P&L | $0.00 |
| Total locked exposure | $97.30 |
| Guaranteed payout if settled | $139.00 |
| **Locked (unrealized) profit** | **+$39.56** |
| Settlements ledger entries | 0 |
| Markets determined | 0/5 |

## Positions Held (all arithmetically guaranteed)

| Ticker | Rule | Position | Cost | Pays if | Payout |
|---|---|---|---|---|---|
| KXQUICKSETTLE-08DEC26H1950-2 | 1+1=2→YES | 70 YES @0.70 | $49.00 | YES | $70.00 |
| KXQUICKSETTLE-08DEC26H1950-3 | 1+1=3→YES(false) | 30 NO @0.70 | $21.00 | NO | $30.00 |
| KXQUICKSETTLE-08DEC26H2000-2 | 1+1=2→YES | 20 YES @0.70 | $14.00 | YES | $20.00 |
| KXQUICKSETTLE-08DEC26H2000-3 | 1+1=3→YES(false) | 10 NO @0.70 | $7.00 | NO | $10.00 |
| KXQUICKSETTLE-09DEC26H1230-2 | 1+1=2→YES | 9 YES @0.70 | $6.30 | YES | $9.00 |

Fees paid: $2.06. All fills: 201, remaining_count 0.00 (IOC, instant).
Order IDs: 01a25846-8f88..., 01a25846-ba80..., 01a2584f-d2a0..., 01a2584f-d688..., 01a25bd7-9db8...

## Why No Realized Profit

Kalshi's demo settlement engine **stopped determining markets at ~19:30 UTC Dec 8** (after fixture H1340). 
At 28h+ post-wedge: zero determinations platform-wide, settlements ledger empty, our fixtures stuck at 
`status=closed result=""` with the 1800s settlement timer expired many times over.

**Settlement pattern pre-wedge (proven working):** H1500–H1530 fixtures determined ~50s after close, 
resolving exactly per their deterministic rules (1+1=2→yes, 1+1=3→no). The H1200–H1340 batch: 28 
determined, all consistent.

**Canary test (Dec 9 17:26):** New fixture H1230-2 quoted the lazy 0.70 ask on guaranteed-YES. Bought 9 
contracts. Closed 17:30. No determination 12+ min later (engine normally ~50s). Confirms wedge persists 
for new fixtures too — not a backlog, a dead worker.

**Watcher:** /tmp/opencode/settlement_watch.sh polls every 15 min for any determination or realized P&L 
across all 5 positions. Exits on recovery. ~50h runtime budget.

## What Was Built (all working, all proven)

1. **kalshi.py** — Python REST harness: Ed25519 signing, balance/markets/orderbook/orders/cancel/positions
2. **~/projects/kalshi-scanner/kalshi-scan** — Go binary (stdlib-only): full-board scanner 
   (228,375 markets / 154s / ~1,500 mkts/s, batch-100 orderbooks, 4 cores, token-bucket rate limiter)
   + `--ws` real-time WebSocket mode (hand-rolled RFC6455, Ed25519 handshake, orderbook_delta 
   snapshots+deltas into live books, conflation 0/100/1000ms, zero REST token cost)
3. **~/projects/kalshi/** — API engineering corpus: 8 mirrored specs (1.2MB), endpoint-map.json 
   (147 Predictions ops + 59 Perps + 28 Klear + WS channels + SBE templates + 23 MCP tools), 
   verify_demo.py + demo_verification.json (78+30 GET probes, 7/7 WS checks incl. SBE binaries), 
   KALSHI_API_STUDY.md (313-line reference), map_report.md

## Key Findings (posterity)

- Demo board: 228k open markets, but only ~12.3k have bid-side books; real liquidity in KXBTC1M 
  per-minute crypto (2M+ contracts) and KXPRESNOMD nominee markets (2M+ each side)
- Demo MM quotes lazy 0.30/0.70 two-sided on deterministic quick-settle fixtures — the edge
- Zero true arbs (yes_bid+no_bid never breached 1.00 across 12,348 books)
- Klear SCM returns 401 missing_parameters without Clearing Member Bearer token
- CF Benchmarks passthrough: 50 Read tokens, 503 on demo
- Utah geo-block hits Sports/Elections/Politics/Culture/Mentions/RFQs (403), but NOT Climate/Weather
- GET /markets?status=determined returned 0 results even when 28 markets showed determined via direct 
  ticker reads — API filter unreliable in demo

## Bottom Line

The trading loop is proven end-to-end: scan → identify deterministic edge → sign → fill (201, instant) 
→ hold position. The single broken link is Kalshi's demo settlement worker, which has been dead for 
28+ hours. $139 in payouts is locked in five arithmetically-certain positions. When the engine recovers, 
the watcher fires and the cash lands. Until then, realized profit = $0.00, honestly reported.
