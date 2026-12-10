#!/usr/bin/env python3
"""Resumable production Kalshi API collector.

Pulls real market data with real close times and settled outcomes from the
production REST API using Ed25519 request signing. No orders, no writes to
Kalshi -- GET only.

Outputs (under --out):
  historical_markets.ndjson  full raw historical market records (labels live here)
  live_markets.ndjson        full raw open market records (real close times)
  settled_markets.ndjson     full raw recently-settled records
  labels.ndjson              compact labeled rows: ticker, result, close_time, prices
  state.json                 per-mode cursors + counts for resume

Usage:
  python3 collect_prod.py --mode historical --pages 20
  python3 collect_prod.py --mode live --pages 10
  python3 collect_prod.py --mode settled --pages 10
  python3 collect_prod.py --mode all --pages 20
"""
import argparse
import base64
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import urllib3.util.connection
from cryptography.hazmat.primitives.serialization import load_pem_private_key, load_ssh_private_key

urllib3.util.connection.allowed_gai_family = lambda: socket.AF_INET

BASE = "https://api.elections.kalshi.com/trade-api/v2"
KEY_ID = os.environ.get("KALSHI_PROD_KEY_ID", "")
KEY_PATH = os.environ.get("KALSHI_KEY_PATH", os.path.expanduser("~/.ssh/id_ed25519"))

DEFAULT_OUT = "/tmp/opencode/kalshi_prod"


def load_key(path):
    data = Path(path).read_bytes()
    if b"OPENSSH PRIVATE KEY" in data:
        return load_ssh_private_key(data, password=None)
    return load_pem_private_key(data, password=None)


class Client:
    def __init__(self, key_id, priv, delay=0.2, timeout=30):
        if not key_id:
            raise SystemExit("set KALSHI_PROD_KEY_ID to the production access-key ID")
        self.key_id = key_id
        self.priv = priv
        self.delay = delay
        self.timeout = timeout
        self.calls = 0
        self._last = 0.0

    def get(self, path):
        # polite spacing between all calls, regardless of endpoint
        gap = time.monotonic() - self._last
        if gap < self.delay:
            time.sleep(self.delay - gap)
        self._last = time.monotonic()

        ts = str(int(time.time() * 1000))
        url = BASE + path
        sig_path = urllib.parse.urlparse(url).path
        sig = base64.b64encode(self.priv.sign((ts + "GET" + sig_path).encode())).decode()
        req = urllib.request.Request(url, headers={
            "KALSHI-ACCESS-KEY": self.key_id,
            "KALSHI-ACCESS-SIGNATURE": sig,
            "KALSHI-ACCESS-TIMESTAMP": ts,
            "Content-Type": "application/json",
        })
        for attempt in range(5):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    self.calls += 1
                    return json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                body = e.read().decode()[:300]
                if e.code in (429, 500, 502, 503, 504) and attempt < 4:
                    time.sleep(2 ** attempt)
                    continue
                raise SystemExit(f"HTTP {e.code} on {path}: {body}")
            except Exception as e:
                if attempt < 4:
                    time.sleep(2 ** attempt)
                    continue
                raise SystemExit(f"request failed on {path}: {e}")


MODES = {
    "historical": "/historical/markets?mve_filter=exclude&limit=100",
    "settled": "/markets?status=settled&limit=100",
    "live": "/markets?status=open&limit=100",
}


def compact_label(m):
    """Flatten one market into a compact labeled row for model training."""
    return {
        "ticker": m.get("ticker"),
        "event_ticker": m.get("event_ticker"),
        "result": m.get("result"),
        "status": m.get("status"),
        "is_provisional": bool(m.get("is_provisional")),
        "close_time": m.get("close_time"),
        "open_time": m.get("open_time"),
        "created_time": m.get("created_time"),
        "last_price_dollars": m.get("last_price_dollars"),
        "yes_ask_dollars": m.get("yes_ask_dollars"),
        "yes_bid_dollars": m.get("yes_bid_dollars"),
        "no_ask_dollars": m.get("no_ask_dollars"),
        "no_bid_dollars": m.get("no_bid_dollars"),
        "volume": m.get("volume"),
        "volume_24h": m.get("volume_24h"),
        "liquidity": m.get("liquidity"),
        "market_type": m.get("market_type"),
        "collected_at": datetime.now(timezone.utc).isoformat(),
    }


def run_mode(client, mode, pages, out):
    state_path = out / "state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    st = state.get(mode, {"cursor": "", "count": 0, "pages": 0, "done": False})
    if st.get("done"):
        print(f"[{mode}] already complete ({st['count']} records); use --reset to redo")
        return

    raw_path = out / f"{mode}_markets.ndjson"
    labels_path = out / "labels.ndjson"
    n_new = 0
    with raw_path.open("a") as raw, labels_path.open("a") as lab:
        for p in range(pages):
            cursor = st.get("cursor", "")
            path = MODES[mode] + (("&cursor=" + urllib.parse.quote(cursor, safe="")) if cursor else "")
            d = client.get(path)
            markets = d.get("markets", [])
            for m in markets:
                raw.write(json.dumps(m, separators=(",", ":")) + "\n")
                row = compact_label(m)
                if row["result"] in ("yes", "no"):
                    lab.write(json.dumps(row, separators=(",", ":")) + "\n")
                n_new += 1
            raw.flush(); lab.flush()
            st["count"] += len(markets)
            st["pages"] += 1
            st["cursor"] = d.get("cursor", "")
            print(f"[{mode}] page {st['pages']}: +{len(markets)} (total {st['count']})", flush=True)
            if not st["cursor"]:
                st["done"] = True
                print(f"[{mode}] exhausted", flush=True)
                break
    state[mode] = st
    state_path.write_text(json.dumps(state, indent=2))
    print(f"[{mode}] wrote {n_new} records; cursor state saved", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=list(MODES) + ["all"], default="historical")
    ap.add_argument("--pages", type=int, default=20)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--delay", type=float, default=0.2)
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.reset:
        state = out / "state.json"
        if state.exists():
            state.unlink()
    client = Client(KEY_ID, load_key(KEY_PATH), delay=a.delay)
    modes = list(MODES) if a.mode == "all" else [a.mode]
    for m in modes:
        run_mode(client, m, a.pages, out)
    print(f"done. {client.calls} signed GETs.", flush=True)


if __name__ == "__main__":
    main()
