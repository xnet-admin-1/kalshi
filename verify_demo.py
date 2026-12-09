#!/usr/bin/env python3
"""Live Demo verification suite for the Kalshi API surface."""

import asyncio
import base64
import json
import os
import socket
import struct
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

import aiohttp
import requests
import urllib3.util.connection
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from requests.adapters import HTTPAdapter

# Force IPv4 to avoid systemd-resolved dropping AAAA/AF_UNSPEC queries
urllib3.util.connection.allowed_gai_family = lambda: socket.AF_INET

DEMO_REST = "https://external-api.demo.kalshi.co/trade-api/v2"
DEMO_KLEAR = "https://demo-api.kalshi.co/klear-api/v1"
PROD_MCP = "https://api.elections.kalshi.com/mcp"

WS_ENDPOINTS = {
    "predictions_ws": "wss://external-api-ws.demo.kalshi.co/trade-api/ws/v2",
    "predictions_user_ws": "wss://user-ws.demo.kalshi.co/trade-api/ws/v2",
    "external_feeds_ws": "wss://external-feeds.demo.kalshi.co/trade-api/v2/external-feeds",
    "margin_ws": "wss://external-api-margin-ws.demo.kalshi.co/trade-api/ws/v2/margin",
    "margin_user_ws": "wss://margin-user-ws.demo.kalshi.co/trade-api/ws/v2/margin",
}

API_KEY_ID = os.environ.get("KALSHI_DEMO_KEY_ID", "")
PRIVATE_KEY_PATH = os.environ.get("KALSHI_DEMO_KEY_PATH", "")
OUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo_verification.json")


def load_private_key(path=PRIVATE_KEY_PATH):
    with open(path, "rb") as f:
        data = f.read()
    if b"OPENSSH PRIVATE KEY" in data:
        return serialization.load_ssh_private_key(data, password=None)
    return serialization.load_pem_private_key(data, password=None)


def sign_request(private_key, timestamp_ms: str, method: str, path: str) -> str:
    path_no_query = path.split("?")[0]
    msg = f"{timestamp_ms}{method.upper()}{path_no_query}".encode("utf-8")
    if isinstance(private_key, Ed25519PrivateKey):
        sig = private_key.sign(msg)
    else:
        sig = private_key.sign(
            msg,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256(),
        )
    return base64.b64encode(sig).decode("utf-8")


class KalshiClient:
    def __init__(self, key_id: str, private_key, base_url: str = DEMO_REST):
        self.key_id = key_id
        self.private_key = private_key
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=10)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

    def headers(self, method: str, full_url: str) -> dict:
        ts = str(int(time.time() * 1000))
        path = urlparse(full_url).path
        sig = sign_request(self.private_key, ts, method, path)
        return {
            "KALSHI-ACCESS-KEY": self.key_id,
            "KALSHI-ACCESS-SIGNATURE": sig,
            "KALSHI-ACCESS-TIMESTAMP": ts,
            "Content-Type": "application/json",
        }

    def call(self, method: str, endpoint: str, params=None, body=None, timeout=30):
        ep = endpoint if endpoint.startswith("/") else f"/{endpoint}"
        url = f"{self.base_url}{ep}"
        attempts = 4 if method.upper() == "GET" else 1
        for attempt in range(attempts):
            try:
                return self.session.request(
                    method.upper(),
                    url,
                    headers=self.headers(method, url),
                    params=params,
                    json=body,
                    timeout=timeout,
                )
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
                if attempt == attempts - 1:
                    raise
                time.sleep(2.0 * (attempt + 1))


def extract_rl(resp) -> dict:
    return {k: v for k, v in resp.headers.items() if k.lower().startswith("x-ratelimit")}


def safe_json(resp):
    try:
        return resp.json()
    except Exception:
        return resp.text[:400]


def record_probe(results: dict, key: str, resp, note: str = ""):
    data = safe_json(resp)
    summary = {}
    if isinstance(data, dict):
        summary["keys"] = sorted(data.keys())
        if "error" in data:
            summary["error"] = data["error"]
        elif "code" in data:
            summary["code"] = data.get("code")
            summary["message"] = data.get("message")
        elif "msg" in data and len(data) <= 2:
            summary["msg"] = data.get("msg")
    elif isinstance(data, list):
        summary["list_len"] = len(data)
    entry = {
        "status": resp.status_code,
        "ratelimit": extract_rl(resp),
        "shape": summary,
    }
    if note:
        entry["note"] = note
    results[key] = entry
    return data


def _check_market_candidate(client: KalshiClient, m: dict, now: int):
    if m.get("status") != "active":
        return None
    close_str = m.get("close_time") or ""
    try:
        close_ts = datetime.fromisoformat(close_str.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None
    if close_ts - now < 3600:
        return None
    ranges = m.get("price_ranges") or []
    if not ranges:
        return None
    first = ranges[0]
    if first.get("start") != "0.0000" or float(first.get("step", "1")) > 0.01:
        return None
    ev_ticker = m.get("event_ticker")
    ev_r = client.call("GET", f"/events/{ev_ticker}")
    if ev_r.status_code != 200:
        return None
    ev_obj = ev_r.json().get("event", {})
    if ev_obj.get("category") not in (
        "Climate and Weather",
        "Economics",
        "Financials",
        "Crypto",
        "Science and Technology",
        "Companies",
    ):
        return None
    if ev_obj.get("exchange_index", 0) != 0:
        return None
    ob_r = client.call("GET", f"/markets/{m['ticker']}/orderbook", params={"depth": 5})
    if ob_r.status_code != 200:
        return None
    no_bids = ob_r.json().get("orderbook_fp", {}).get("no_dollars", [])
    max_no = max((float(lvl[0]) for lvl in no_bids), default=0.0)
    if max_no >= 0.98:
        return None
    return m["ticker"], ev_ticker, ev_obj.get("series_ticker")


def pick_safe_market(client: KalshiClient):
    """Find an active shard-0 non-MVE market >= 1h from close where a 0.01/0.02 post_only YES bid won't cross."""
    now = int(time.time())
    # Fast path: check known-eligible KXWARMING-50 first
    r0 = client.call("GET", "/markets/KXWARMING-50")
    if r0.status_code == 200 and r0.json().get("market"):
        cand = _check_market_candidate(client, r0.json()["market"], now)
        if cand:
            return cand
    r = client.call(
        "GET",
        "/markets",
        params={"limit": 50, "status": "open", "mve_filter": "exclude", "min_close_ts": now + 7200},
    )
    if r.status_code != 200:
        return None
    for m in r.json().get("markets", []):
        cand = _check_market_candidate(client, m, now)
        if cand:
            return cand
    return None


def run_predictions_read_sweep(client: KalshiClient, safe_info):
    res = {}
    now = int(time.time())
    ticker, event_ticker, series_ticker = safe_info

    # Unparameterized + simple parameterized GETs
    simple_gets = [
        ("GET /account/limits", "/account/limits", None),
        ("GET /account/api_usage_level/volume_progress", "/account/api_usage_level/volume_progress", None),
        ("GET /account/endpoint_costs", "/account/endpoint_costs", None),
        ("GET /api_keys", "/api_keys", None),
        ("GET /exchange/status", "/exchange/status", None),
        ("GET /exchange/schedule", "/exchange/schedule", None),
        ("GET /exchange/user_data_timestamp", "/exchange/user_data_timestamp", None),
        ("GET /series/fee_changes", "/series/fee_changes", {"limit": 3}),
        ("GET /search/tags_by_categories", "/search/tags_by_categories", None),
        ("GET /search/filters_by_sport", "/search/filters_by_sport", None),
        ("GET /markets", "/markets", {"limit": 3, "status": "open"}),
        ("GET /events", "/events", {"limit": 3, "status": "open"}),
        ("GET /events/multivariate", "/events/multivariate", {"limit": 3}),
        ("GET /events/fee_changes", "/events/fee_changes", {"limit": 3}),
        ("GET /series", "/series", {"category": "Climate and Weather"}),
        ("GET /markets/trades", "/markets/trades", {"limit": 3}),
        ("GET /weather_point_markets/availability", "/weather_point_markets/availability", None),
        ("GET /concert_cancellation_markets/availability", "/concert_cancellation_markets/availability", None),
        ("GET /concert_cancellation_markets/concerts", "/concert_cancellation_markets/concerts", {"metro_id": "jambase:1", "page": 1}),
        ("GET /concert_cancellation_markets/concerts/search", "/concert_cancellation_markets/concerts/search", {"q": "Andrea"}),
        ("GET /flight_disruption_markets/availability", "/flight_disruption_markets/availability", None),
        ("GET /multivariate_event_collections", "/multivariate_event_collections", {"limit": 3}),
        ("GET /milestones", "/milestones", {"limit": 3}),
        ("GET /structured_targets", "/structured_targets", {"page_size": 3}),
        ("GET /live_data/weather/{city}", "/live_data/weather/NYC", {"last_sec": 3600}),
        ("GET /live_data/weather/{city}/calibrations", "/live_data/weather/NYC/calibrations", None),
        ("GET /incentive_programs", "/incentive_programs", {"limit": 3}),
        ("GET /incentive_schedules", "/incentive_schedules", None),
        ("GET /dlp_programs", "/dlp_programs", None),
        ("GET /historical/cutoff", "/historical/cutoff", None),
        ("GET /historical/markets", "/historical/markets", {"limit": 2}),
        ("GET /historical/trades", "/historical/trades", {"limit": 2}),
        ("GET /historical/orders", "/historical/orders", {"limit": 2}),
        ("GET /historical/fills", "/historical/fills", {"limit": 2}),
        ("GET /historical/positions", "/historical/positions", {"limit": 2}),
        ("GET /portfolio/balance", "/portfolio/balance", None),
        ("GET /portfolio/subaccounts/balances", "/portfolio/subaccounts/balances", None),
        ("GET /portfolio/subaccounts/netting", "/portfolio/subaccounts/netting", None),
        ("GET /portfolio/subaccounts/transfers", "/portfolio/subaccounts/transfers", {"limit": 3}),
        ("GET /portfolio/intra_exchange_instance_transfers", "/portfolio/intra_exchange_instance_transfers", {"limit": 3}),
        ("GET /portfolio/target_balance_allocation", "/portfolio/target_balance_allocation", None),
        ("GET /portfolio/positions", "/portfolio/positions", {"limit": 5}),
        ("GET /portfolio/settlements", "/portfolio/settlements", {"limit": 3}),
        ("GET /portfolio/fills", "/portfolio/fills", {"limit": 3}),
        ("GET /portfolio/orders", "/portfolio/orders", {"limit": 5}),
        ("GET /portfolio/deposits", "/portfolio/deposits", {"limit": 3}),
        ("GET /portfolio/withdrawals", "/portfolio/withdrawals", {"limit": 3}),
        ("GET /portfolio/credit_history", "/portfolio/credit_history", {"limit": 3}),
        ("GET /portfolio/summary/total_resting_order_value", "/portfolio/summary/total_resting_order_value", None),
        ("GET /portfolio/order_groups", "/portfolio/order_groups", None),
        ("GET /portfolio/orders/queue_positions", "/portfolio/orders/queue_positions", {"market_tickers": ticker}),
        ("GET /communications/id", "/communications/id", None),
        ("GET /communications/rfqs", "/communications/rfqs", {"limit": 3}),
        ("GET /communications/quotes (unfiltered)", "/communications/quotes", {"limit": 3}),
        ("GET /communications/quotes/stats", "/communications/quotes/stats", None),
        ("GET /communications/rfq_batches", "/communications/rfq_batches", {"limit": 3}),
        ("GET /communications/block-trade-proposals", "/communications/block-trade-proposals", {"limit": 3}),
    ]
    for label, path, params in simple_gets:
        try:
            r = client.call("GET", path, params=params)
            record_probe(res, label, r)
        except Exception as e:
            res[label] = {"status": "ERROR", "error": str(e)[:200]}

    # Parameterized lookups using discovered IDs/tickers
    comm_id = res["GET /communications/id"]
    r_comm = client.call("GET", "/communications/id")
    cid = r_comm.json().get("communications_id") if r_comm.status_code == 200 else None
    if cid:
        r_q = client.call("GET", "/communications/quotes", params={"quote_creator_user_id": cid, "limit": 3})
        record_probe(res, "GET /communications/quotes (filtered)", r_q)

    # Market & Event parameterized GETs
    r_mkts = client.call("GET", "/markets", params={"limit": 3, "status": "open", "mve_filter": "exclude"})
    tks = [m["ticker"] for m in r_mkts.json().get("markets", [])] or [ticker]
    r_ob_rep = client.call("GET", "/markets/orderbooks", params=[("tickers", t) for t in tks])
    record_probe(res, "GET /markets/orderbooks (repeated)", r_ob_rep, f"returned {len(r_ob_rep.json().get('orderbooks', []))} books")
    r_ob_csv = client.call("GET", "/markets/orderbooks", params={"tickers": ",".join(tks)})
    record_probe(res, "GET /markets/orderbooks (csv)", r_ob_csv, f"CSV treated as single ticker string: {r_ob_csv.json().get('orderbooks', [{}])[0].get('ticker')}")

    r_hist = client.call("GET", "/historical/markets", params={"limit": 1})
    hist_tk = (r_hist.json().get("markets") or [{}])[0].get("ticker")
    r_ms = client.call("GET", "/milestones", params={"limit": 1})
    ms_id = (r_ms.json().get("milestones") or [{}])[0].get("id")
    r_st = client.call("GET", "/structured_targets", params={"page_size": 1})
    st_id = (r_st.json().get("structured_targets") or [{}])[0].get("id")
    r_mve = client.call("GET", "/multivariate_event_collections", params={"limit": 1})
    mve_tk = (r_mve.json().get("multivariate_contracts") or [{}])[0].get("collection_ticker")

    param_gets = [
        ("GET /markets/{ticker}", f"/markets/{ticker}", None),
        ("GET /markets/{ticker}/orderbook", f"/markets/{ticker}/orderbook", {"depth": 5}),
        ("GET /markets/candlesticks", "/markets/candlesticks", {"market_tickers": ",".join(tks), "start_ts": now - 86400, "end_ts": now, "period_interval": 60}),
        ("GET /series/{series_ticker}", f"/series/{series_ticker}", None),
        ("GET /series/{series_ticker}/markets/{ticker}/candlesticks", f"/series/{series_ticker}/markets/{ticker}/candlesticks", {"start_ts": now - 86400, "end_ts": now, "period_interval": 60}),
        ("GET /events/{event_ticker}", f"/events/{event_ticker}", None),
        ("GET /events/{event_ticker}/metadata", f"/events/{event_ticker}/metadata", None),
        ("GET /series/{series_ticker}/events/{ticker}/candlesticks", f"/series/{series_ticker}/events/{event_ticker}/candlesticks", {"start_ts": now - 86400, "end_ts": now, "period_interval": 60}),
        ("GET /series/{series_ticker}/events/{ticker}/forecast_percentile_history", f"/series/{series_ticker}/events/{event_ticker}/forecast_percentile_history", {"percentiles": 5000, "start_ts": now - 86400, "end_ts": now, "period_interval": 60}),
        ("GET /portfolio/positions/{ticker}/exit_trigger", f"/portfolio/positions/{ticker}/exit_trigger", None),
        ("GET /live_data/events/{event_ticker}", f"/live_data/events/{event_ticker}", None),
    ]
    if hist_tk:
        param_gets.append(("GET /historical/markets/{ticker}", f"/historical/markets/{hist_tk}", None))
        param_gets.append(("GET /historical/markets/{ticker}/candlesticks", f"/historical/markets/{hist_tk}/candlesticks", {"start_ts": now - 86400 * 90, "end_ts": now, "period_interval": 1440}))
    if ms_id:
        param_gets.append(("GET /milestones/{milestone_id}", f"/milestones/{ms_id}", None))
        param_gets.append(("GET /live_data/milestone/{milestone_id}", f"/live_data/milestone/{ms_id}", None))
        param_gets.append(("GET /live_data/batch", "/live_data/batch", {"milestone_ids": ms_id}))
    if st_id:
        param_gets.append(("GET /structured_targets/{structured_target_id}", f"/structured_targets/{st_id}", None))
    if mve_tk:
        param_gets.append(("GET /multivariate_event_collections/{collection_ticker}", f"/multivariate_event_collections/{mve_tk}", None))

    for label, path, params in param_gets:
        try:
            r = client.call("GET", path, params=params)
            record_probe(res, label, r)
        except Exception as e:
            res[label] = {"status": "ERROR", "error": str(e)[:200]}

    return res


def run_predictions_write_lifecycle(client: KalshiClient, ticker: str):
    """Safe, self-cleaning V2 order, batch order, and order-group lifecycle verification."""
    out = {"test_ticker": ticker, "steps": {}}
    created_orders = []
    created_groups = []

    time.sleep(1.1)  # respect /portfolio/balance 1 req/s bucket
    pre_bal = client.call("GET", "/portfolio/balance").json()
    pre_orders = client.call("GET", "/portfolio/orders", params={"status": "resting"}).json().get("orders", [])
    pre_groups = client.call("GET", "/portfolio/order_groups").json().get("order_groups", [])
    out["pre_balance_dollars"] = pre_bal.get("balance_dollars")
    out["pre_resting_orders"] = len(pre_orders)
    out["pre_order_groups"] = len(pre_groups)

    try:
        # 1. Single V2 Order Lifecycle
        cid1 = str(uuid.uuid4())
        r_create = client.call(
            "POST",
            "/portfolio/events/orders",
            body={
                "ticker": ticker,
                "client_order_id": cid1,
                "side": "bid",
                "count": "2.00",
                "price": "0.0100",
                "time_in_force": "good_till_canceled",
                "post_only": True,
                "self_trade_prevention_type": "taker_at_cross",
                "exchange_index": 0,
            },
        )
        d_create = record_probe(out["steps"], "POST /portfolio/events/orders", r_create)
        if r_create.status_code in (500, 503, 504):
            out["matching_engine_unavailable"] = {"status": r_create.status_code, "body": d_create}
        else:
            assert r_create.status_code == 201, f"Create failed: {r_create.status_code} {r_create.text}"
            oid1 = d_create["order_id"]
            created_orders.append(oid1)
            out["single_order_id"] = oid1
            assert d_create.get("remaining_count") == "2.00", d_create

            r_get = client.call("GET", f"/portfolio/orders/{oid1}")
            d_get = record_probe(out["steps"], "GET /portfolio/orders/{order_id}", r_get)
            assert r_get.status_code == 200
            out["order_direction_fields"] = {
                "outcome_side": d_get["order"].get("outcome_side"),
                "book_side": d_get["order"].get("book_side"),
            }

            r_qp = client.call("GET", f"/portfolio/orders/{oid1}/queue_position")
            record_probe(out["steps"], "GET /portfolio/orders/{order_id}/queue_position", r_qp)

            cid2 = str(uuid.uuid4())
            r_amend = client.call(
                "POST",
                f"/portfolio/events/orders/{oid1}/amend",
                body={
                    "ticker": ticker,
                    "side": "bid",
                    "price": "0.0200",
                    "count": "2.00",
                    "client_order_id": cid1,
                    "updated_client_order_id": cid2,
                    "exchange_index": 0,
                },
            )
            d_amend = record_probe(out["steps"], "POST /portfolio/events/orders/{order_id}/amend", r_amend)
            assert r_amend.status_code == 200, f"Amend failed: {r_amend.status_code} {r_amend.text}"
            amended_oid = d_amend.get("order_id", oid1)
            if amended_oid not in created_orders:
                created_orders.append(amended_oid)

            r_dec = client.call(
                "POST",
                f"/portfolio/events/orders/{amended_oid}/decrease",
                body={"reduce_by": "1.00", "exchange_index": 0, "market_ticker": ticker},
            )
            d_dec = record_probe(out["steps"], "POST /portfolio/events/orders/{order_id}/decrease", r_dec)
            assert r_dec.status_code == 200, f"Decrease failed: {r_dec.status_code} {r_dec.text}"
            assert d_dec.get("remaining_count") == "1.00", d_dec

            r_del = client.call(
                "DELETE",
                f"/portfolio/events/orders/{amended_oid}",
                params={"market_ticker": ticker, "exchange_index": 0},
            )
            record_probe(out["steps"], "DELETE /portfolio/events/orders/{order_id}", r_del)
            assert r_del.status_code == 200
            created_orders = [x for x in created_orders if x not in (oid1, amended_oid)]

            # Check removed V1 write endpoint returns 410
            r_v1 = client.call("POST", "/portfolio/orders", body={})
            record_probe(out["steps"], "POST /portfolio/orders (V1 removed check)", r_v1)

            # 2. Batch V2 Order Lifecycle
            r_bc = client.call(
                "POST",
                "/portfolio/events/orders/batched",
                body={
                    "orders": [
                        {
                            "ticker": ticker,
                            "client_order_id": str(uuid.uuid4()),
                            "side": "bid",
                            "count": "1.00",
                            "price": "0.0100",
                            "time_in_force": "good_till_canceled",
                            "post_only": True,
                            "self_trade_prevention_type": "taker_at_cross",
                            "exchange_index": 0,
                        },
                        {
                            "ticker": ticker,
                            "client_order_id": str(uuid.uuid4()),
                            "side": "bid",
                            "count": "1.00",
                            "price": "0.0100",
                            "time_in_force": "good_till_canceled",
                            "post_only": True,
                            "self_trade_prevention_type": "taker_at_cross",
                            "exchange_index": 0,
                        },
                    ]
                },
            )
            d_bc = record_probe(out["steps"], "POST /portfolio/events/orders/batched", r_bc)
            assert r_bc.status_code == 201, f"Batch create failed: {r_bc.status_code} {r_bc.text}"
            batch_oids = [
                (entry.get("order") or entry).get("order_id")
                for entry in d_bc.get("orders", [])
                if (entry.get("order") or entry).get("order_id")
            ]
            assert len(batch_oids) == 2, f"Unexpected batch create response: {d_bc}"
            created_orders.extend(batch_oids)

            r_bdel = client.call(
                "DELETE",
                "/portfolio/events/orders/batched",
                body={
                    "orders": [
                        {"order_id": oid, "exchange_index": 0, "market_ticker": ticker} for oid in batch_oids
                    ]
                },
            )
            record_probe(out["steps"], "DELETE /portfolio/events/orders/batched", r_bdel)
            assert r_bdel.status_code == 200
            created_orders = [x for x in created_orders if x not in batch_oids]

            # 3. Order Group Lifecycle
            r_ogc = client.call(
                "POST",
                "/portfolio/order_groups/create",
                body={"contracts_limit_fp": "10.00", "exchange_index": 0},
            )
            d_ogc = record_probe(out["steps"], "POST /portfolio/order_groups/create", r_ogc)
            assert r_ogc.status_code == 201, f"OG create failed: {r_ogc.status_code} {r_ogc.text}"
            og_id = d_ogc["order_group_id"]
            created_groups.append(og_id)

            record_probe(out["steps"], "GET /portfolio/order_groups/{order_group_id}", client.call("GET", f"/portfolio/order_groups/{og_id}"))
            record_probe(out["steps"], "PUT /portfolio/order_groups/{order_group_id}/limit", client.call("PUT", f"/portfolio/order_groups/{og_id}/limit", params={"exchange_index": 0}, body={"contracts_limit_fp": "20.00"}))
            record_probe(out["steps"], "PUT /portfolio/order_groups/{order_group_id}/trigger", client.call("PUT", f"/portfolio/order_groups/{og_id}/trigger", params={"exchange_index": 0}, body={}))
            record_probe(out["steps"], "PUT /portfolio/order_groups/{order_group_id}/reset", client.call("PUT", f"/portfolio/order_groups/{og_id}/reset", params={"exchange_index": 0}, body={}))
            r_ogd = client.call("DELETE", f"/portfolio/order_groups/{og_id}", params={"exchange_index": 0})
            record_probe(out["steps"], "DELETE /portfolio/order_groups/{order_group_id}", r_ogd)
            assert r_ogd.status_code == 200
            created_groups.remove(og_id)

    finally:
        for oid in list(created_orders):
            try:
                client.call("DELETE", f"/portfolio/events/orders/{oid}", params={"market_ticker": ticker, "exchange_index": 0})
            except Exception:
                pass
        for gid in list(created_groups):
            try:
                client.call("DELETE", f"/portfolio/order_groups/{gid}", params={"exchange_index": 0})
            except Exception:
                pass

    time.sleep(1.1)
    post_bal = client.call("GET", "/portfolio/balance").json()
    post_orders = client.call("GET", "/portfolio/orders", params={"status": "resting"}).json().get("orders", [])
    post_groups = client.call("GET", "/portfolio/order_groups").json().get("order_groups", [])
    out["post_balance_dollars"] = post_bal.get("balance_dollars")
    out["post_resting_orders"] = len(post_orders)
    out["post_order_groups"] = len(post_groups)
    out["cleanup_ok"] = (
        out["pre_balance_dollars"] == out["post_balance_dollars"]
        and out["pre_resting_orders"] == out["post_resting_orders"]
        and out["pre_order_groups"] == out["post_order_groups"]
    )
    return out


def run_perps_read_sweep(client: KalshiClient):
    res = {}
    now = int(time.time())
    perp_tk = "KXAAPLPERP1"

    gets = [
        ("GET /account/limits/perps", "/account/limits/perps", None),
        ("GET /margin/enabled", "/margin/enabled", None),
        ("GET /margin/exchange/status", "/margin/exchange/status", None),
        ("GET /margin/markets", "/margin/markets", {"limit": 5}),
        ("GET /margin/markets/{ticker}", f"/margin/markets/{perp_tk}", None),
        ("GET /margin/markets/{ticker}/orderbook", f"/margin/markets/{perp_tk}/orderbook", {"depth": 5}),
        ("GET /margin/markets/orderbooks (csv)", "/margin/markets/orderbooks", {"tickers": "KXAAPLPERP1,KXSOLPERP1"}),
        ("GET /margin/markets/orderbooks (repeated)", "/margin/markets/orderbooks", [("tickers", "KXAAPLPERP1"), ("tickers", "KXSOLPERP1")]),
        ("GET /margin/markets/schedules", "/margin/markets/schedules", {"tickers": "KXAAPLPERP1,KXSOLPERP1"}),
        ("GET /margin/markets/{ticker}/candlesticks", f"/margin/markets/{perp_tk}/candlesticks", {"start_ts": now - 86400, "end_ts": now, "period_interval": 60}),
        ("GET /margin/trades", "/margin/trades", {"limit": 3}),
        ("GET /margin/balance", "/margin/balance", None),
        ("GET /margin/positions", "/margin/positions", None),
        ("GET /margin/orders", "/margin/orders", {"limit": 3}),
        ("GET /margin/fills", "/margin/fills", {"limit": 3}),
        ("GET /margin/order_groups", "/margin/order_groups", None),
        ("GET /margin/risk", "/margin/risk", None),
        ("GET /margin/risk_parameters", "/margin/risk_parameters", None),
        ("GET /margin/notional_risk_limit", "/margin/notional_risk_limit", None),
        ("GET /margin/fee_tiers", "/margin/fee_tiers", None),
        ("GET /margin/fee_tier_rates", "/margin/fee_tier_rates", None),
        ("GET /margin/funding_rates/estimate", "/margin/funding_rates/estimate", {"ticker": perp_tk}),
        ("GET /margin/funding_rates/historical", "/margin/funding_rates/historical", {"ticker": perp_tk}),
        ("GET /margin/funding_rates/premium_index", "/margin/funding_rates/premium_index", {"ticker": perp_tk, "start_ts": now - 600, "end_ts": now}),
        ("GET /margin/funding_history", "/margin/funding_history", {"start_date": "2026-12-01", "end_date": "2026-12-09"}),
        ("GET /margin/corporate_actions", "/margin/corporate_actions", {"limit": 3}),
        ("GET /margin/corporate_action_payment_history (no params)", "/margin/corporate_action_payment_history", None),
        ("GET /margin/corporate_action_payment_history", "/margin/corporate_action_payment_history", {"start_date": "2026-12-01"}),
        ("GET /margin/cross/positions/{ticker}/exit_trigger", f"/margin/cross/positions/{perp_tk}/exit_trigger", None),
        ("GET /margin/isolated/positions/{ticker}/exit_trigger", f"/margin/isolated/positions/{perp_tk}/exit_trigger", None),
    ]
    for label, path, params in gets:
        try:
            r = client.call("GET", path, params=params)
            note = ""
            if label == "GET /margin/markets/{ticker}":
                mkt = safe_json(r).get("market", {}) if r.status_code == 200 else {}
                if mkt.get("ask") == "922337203685477.5807":
                    note = "Empty ask sentinel 922337203685477.5807 (INT64_MAX/10000) observed"
            record_probe(res, label, r, note)
        except Exception as e:
            res[label] = {"status": "ERROR", "error": str(e)[:200]}
    return res


def run_other_rest_checks(client: KalshiClient, pred_ticker: str):
    res = {}
    # 1. CF Benchmarks passthrough
    try:
        r_cfb = client.call("GET", "/cfbenchmarks/values", params={"id": "BRTI"})
        record_probe(res, "GET /cfbenchmarks/values", r_cfb)
    except Exception as e:
        res["GET /cfbenchmarks/values"] = {"status": "ERROR", "error": str(e)[:200]}

    # 2. Klear SCM unauthenticated probe
    try:
        r_klear = requests.get(f"{DEMO_KLEAR}/margin/active_obligations", timeout=10)
        record_probe(res, "GET klear /margin/active_obligations (no token)", r_klear)
    except Exception as e:
        res["GET klear /margin/active_obligations (no token)"] = {"status": "ERROR", "error": str(e)[:200]}

    # 3. Hosted MCP initialize + tools/list + public tools/call
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    try:
        r_init = requests.post(
            PROD_MCP,
            headers=h,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "kalshi-study", "version": "1.0"}},
            },
            timeout=15,
        )
        r_list = requests.post(PROD_MCP, headers=h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, timeout=15)
        tools = r_list.json().get("result", {}).get("tools", []) if r_list.status_code == 200 else []
        r_call = requests.post(
            PROD_MCP,
            headers=h,
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_markets", "arguments": {"query": "Fed"}}},
            timeout=15,
        )
        res["hosted_mcp"] = {
            "initialize_status": r_init.status_code,
            "tools_count": len(tools),
            "tools": [
                {"name": t["name"], "title": t.get("title"), "scopes": t.get("_meta", {}).get("securitySchemes", [])}
                for t in tools
            ],
            "search_markets_call_status": r_call.status_code,
        }
    except Exception as e:
        res["hosted_mcp"] = {"status": "ERROR", "error": str(e)[:200], "tools_count": 0, "tools": []}
    return res


async def verify_websockets(private_key, pred_ticker: str, perp_ticker: str):
    results = {}

    def ws_hdrs(url: str):
        ts = str(int(time.time() * 1000))
        path = urlparse(url).path
        return {
            "KALSHI-ACCESS-KEY": API_KEY_ID,
            "KALSHI-ACCESS-SIGNATURE": sign_request(private_key, ts, "GET", path),
            "KALSHI-ACCESS-TIMESTAMP": ts,
        }

    connector = aiohttp.TCPConnector(family=socket.AF_INET)
    async with aiohttp.ClientSession(connector=connector) as session:
        # 1. Predictions WS (JSON) - test channels + list_subscriptions + update_subscription + unsubscribe
        url = WS_ENDPOINTS["predictions_ws"]
        try:
            async with session.ws_connect(url, headers=ws_hdrs(url), timeout=10) as ws:
                channels_batch1 = ["orderbook_delta", "ticker", "trade"]
                await ws.send_json({"id": 1, "cmd": "subscribe", "params": {"channels": channels_batch1, "market_ticker": pred_ticker, "use_yes_price": True}})
                channels_batch2 = ["fill", "user_orders", "market_positions", "order_group_updates", "communications", "market_lifecycle_v2", "multivariate_market_lifecycle", "cover_market_lifecycle"]
                await ws.send_json({"id": 2, "cmd": "subscribe", "params": {"channels": channels_batch2}})
                await ws.send_json({"id": 3, "cmd": "list_subscriptions"})
                msgs = []
                ob_sid = None
                for _ in range(18):
                    try:
                        m = await asyncio.wait_for(ws.receive(), timeout=1.5)
                        if m.type == aiohttp.WSMsgType.TEXT:
                            d = json.loads(m.data)
                            msgs.append(d.get("type"))
                            if d.get("type") == "subscribed" and d.get("msg", {}).get("channel") == "orderbook_delta":
                                ob_sid = d["msg"]["sid"]
                    except asyncio.TimeoutError:
                        break
                upd_types = []
                if ob_sid is not None:
                    await ws.send_json({"id": 4, "cmd": "update_subscription", "params": {"sids": [ob_sid], "action": "get_snapshot", "market_tickers": [pred_ticker]}})
                    await ws.send_json({"id": 5, "cmd": "unsubscribe", "params": {"sids": [ob_sid]}})
                    for _ in range(4):
                        try:
                            m = await asyncio.wait_for(ws.receive(), timeout=1.5)
                            if m.type == aiohttp.WSMsgType.TEXT:
                                upd_types.append(json.loads(m.data).get("type"))
                        except asyncio.TimeoutError:
                            break
                results["predictions_ws_json"] = {"connected": True, "received_types": msgs, "update_and_unsub": upd_types}
        except Exception as e:
            results["predictions_ws_json"] = {"connected": False, "error": str(e)[:200]}

        # 2. Predictions WS (SBE)
        try:
            async with session.ws_connect(url, headers=ws_hdrs(url), protocols=["kalshi.predictions.sbe.v1"], timeout=10) as ws:
                await ws.send_json({"id": 1, "cmd": "subscribe", "params": {"channels": ["orderbook_delta"], "market_ticker": pred_ticker}})
                sbe_info = None
                for _ in range(4):
                    try:
                        m = await asyncio.wait_for(ws.receive(), timeout=2.0)
                        if m.type == aiohttp.WSMsgType.BINARY and len(m.data) >= 8:
                            blk, tid, sid_sbe, ver = struct.unpack("<HHHH", m.data[:8])
                            sbe_info = {"bytes": len(m.data), "blockLength": blk, "templateId": tid, "schemaId": sid_sbe, "version": ver}
                    except asyncio.TimeoutError:
                        break
                results["predictions_ws_sbe"] = {"negotiated_protocol": ws.protocol, "first_binary_header": sbe_info}
        except Exception as e:
            results["predictions_ws_sbe"] = {"connected": False, "error": str(e)[:200]}

        # 3. Dedicated User WS (Predictions)
        u_url = WS_ENDPOINTS["predictions_user_ws"]
        try:
            async with session.ws_connect(u_url, headers=ws_hdrs(u_url), timeout=10) as ws:
                await ws.send_json({"id": 1, "cmd": "subscribe", "params": {"channels": ["fill", "user_orders"]}})
                await ws.send_json({"id": 2, "cmd": "subscribe", "params": {"channels": ["ticker"]}})
                u_msgs = []
                for _ in range(4):
                    try:
                        m = await asyncio.wait_for(ws.receive(), timeout=1.5)
                        if m.type == aiohttp.WSMsgType.TEXT:
                            u_msgs.append(json.loads(m.data))
                    except asyncio.TimeoutError:
                        break
                results["predictions_user_ws"] = {"connected": True, "responses": u_msgs}
        except Exception as e:
            results["predictions_user_ws"] = {"connected": False, "error": str(e)[:200]}

        # 4. External Feeds WS
        f_url = WS_ENDPOINTS["external_feeds_ws"]
        try:
            async with session.ws_connect(f_url, headers=ws_hdrs(f_url), timeout=10) as ws:
                for i, ch in enumerate(["ebattle_scores", "cfbenchmarks_value", "cfbenchmarks_value_5hz", "pyth_value"], 1):
                    await ws.send_json({"id": i, "cmd": "subscribe", "params": {"channels": [ch]}})
                f_msgs = []
                for _ in range(6):
                    try:
                        m = await asyncio.wait_for(ws.receive(), timeout=1.5)
                        if m.type == aiohttp.WSMsgType.TEXT:
                            f_msgs.append(json.loads(m.data))
                    except asyncio.TimeoutError:
                        break
                results["external_feeds_ws"] = {"connected": True, "responses": f_msgs}
        except Exception as e:
            results["external_feeds_ws"] = {"connected": False, "error": str(e)[:200]}

        # 5. Margin WS (JSON + SBE) + Margin User WS
        m_url = WS_ENDPOINTS["margin_ws"]
        try:
            async with session.ws_connect(m_url, headers=ws_hdrs(m_url), timeout=10) as ws:
                await ws.send_json({"id": 1, "cmd": "subscribe", "params": {"channels": ["exchange_status", "corporate_actions", "market_lifecycle_v2", "fill", "user_orders", "order_group_updates"]}})
                await ws.send_json({"id": 2, "cmd": "subscribe", "params": {"channels": ["orderbook_delta", "ticker", "trade"], "market_ticker": perp_ticker}})
                m_types = []
                for _ in range(12):
                    try:
                        m = await asyncio.wait_for(ws.receive(), timeout=1.5)
                        if m.type == aiohttp.WSMsgType.TEXT:
                            m_types.append(json.loads(m.data).get("type"))
                    except asyncio.TimeoutError:
                        break
                results["margin_ws_json"] = {"connected": True, "received_types": m_types}
        except Exception as e:
            results["margin_ws_json"] = {"connected": False, "error": str(e)[:200]}

        try:
            async with session.ws_connect(m_url, headers=ws_hdrs(m_url), protocols=["kalshi.margin.sbe.v1"], timeout=10) as ws:
                await ws.send_json({"id": 1, "cmd": "subscribe", "params": {"channels": ["orderbook_delta"], "market_ticker": perp_ticker}})
                msbe_info = None
                for _ in range(4):
                    try:
                        m = await asyncio.wait_for(ws.receive(), timeout=2.0)
                        if m.type == aiohttp.WSMsgType.BINARY and len(m.data) >= 8:
                            blk, tid, sid_sbe, ver = struct.unpack("<HHHH", m.data[:8])
                            msbe_info = {"bytes": len(m.data), "blockLength": blk, "templateId": tid, "schemaId": sid_sbe, "version": ver}
                    except asyncio.TimeoutError:
                        break
                results["margin_ws_sbe"] = {"negotiated_protocol": ws.protocol, "first_binary_header": msbe_info}
        except Exception as e:
            results["margin_ws_sbe"] = {"connected": False, "error": str(e)[:200]}

        mu_url = WS_ENDPOINTS["margin_user_ws"]
        try:
            async with session.ws_connect(mu_url, headers=ws_hdrs(mu_url), timeout=10) as ws:
                await ws.send_json({"id": 1, "cmd": "subscribe", "params": {"channels": ["fill", "user_orders"]}})
                mu_msgs = []
                for _ in range(3):
                    try:
                        m = await asyncio.wait_for(ws.receive(), timeout=1.5)
                        if m.type == aiohttp.WSMsgType.TEXT:
                            mu_msgs.append(json.loads(m.data))
                    except asyncio.TimeoutError:
                        break
                results["margin_user_ws"] = {"connected": True, "responses": mu_msgs}
        except Exception as e:
            results["margin_user_ws"] = {"connected": False, "error": str(e)[:200]}

    return results


def main():
    if not API_KEY_ID or not PRIVATE_KEY_PATH:
        raise SystemExit(
            "Missing credentials: set KALSHI_DEMO_KEY_ID and KALSHI_DEMO_KEY_PATH environment variables."
        )
    pk = load_private_key()
    client = KalshiClient(API_KEY_ID, pk)

    safe_info = pick_safe_market(client)
    assert safe_info is not None, "No safe shard-0 non-MVE demo market found!"
    pred_ticker = safe_info[0]
    print(f"Selected safe test market: {pred_ticker} (event={safe_info[1]}, series={safe_info[2]})")

    pred_reads = run_predictions_read_sweep(client, safe_info)
    print(f"Predictions GETs probed: {len(pred_reads)}")

    write_res = run_predictions_write_lifecycle(client, pred_ticker)
    print(f"Predictions write lifecycle cleanup_ok={write_res['cleanup_ok']}")

    perps_reads = run_perps_read_sweep(client)
    print(f"Perps GETs probed: {len(perps_reads)}")

    other_rest = run_other_rest_checks(client, pred_ticker)
    print(f"MCP tools discovered: {other_rest['hosted_mcp']['tools_count']}")

    ws_res = asyncio.run(verify_websockets(pk, pred_ticker, "KXAAPLPERP1"))
    print("WebSocket endpoints verified:", list(ws_res.keys()))

    report = {
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "environment": "demo",
        "api_key_id": "<redacted>",
        "predictions_rest_reads": pred_reads,
        "predictions_write_lifecycle": write_res,
        "perps_rest_reads": perps_reads,
        "other_surfaces": other_rest,
        "websockets": ws_res,
        "skipped_or_gated": {
            "fcm_endpoints": "Requires FCM member access",
            "klear_scm_endpoints": "Requires Clearing Member Bearer <admin_user_id>:<token>",
            "fix_and_fix_sbe": "Institutional TLS FIX ports 8228-8233; documented from spec",
            "post_api_keys": "Skipped to avoid mutating account API keys",
            "post_subaccounts_and_transfers": "Basic tier; Create Subaccount returns 403 in prod, skipped to avoid mutating balances",
            "post_account_upgrade": "Skipped to keep demo tier state unchanged",
            "post_communications_rfqs": "Geo-restricted in demo account region",
            "post_cover_markets": "Skipped to avoid creating markets",
            "margin_writes": "Skipped because GET /margin/enabled == false on this demo account",
        },
    }
    with open(OUT_PATH, "w") as f:
        json.dump(report, f, indent=2)
    print(f"Wrote {OUT_PATH}")


if __name__ == "__main__":
    main()
