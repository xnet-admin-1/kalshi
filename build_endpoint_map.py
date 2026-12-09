#!/usr/bin/env python3
"""Build complete endpoint-map.json from canonical specs + demo_verification.json."""

import json
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import yaml

ROOT = os.path.dirname(os.path.abspath(__file__))
SPECS_DIR = os.path.join(ROOT, "specs")
VERIFY_PATH = os.path.join(ROOT, "demo_verification.json")
OUT_PATH = os.path.join(ROOT, "endpoint-map.json")

# Verified live from GET /account/endpoint_costs on 2026-12-09
NON_DEFAULT_COSTS = {
    "POST /account/api_usage_level/upgrade": 30,
    "GET /cfbenchmarks": 50,
    "GET /cfbenchmarks/*endpoint": 50,
    "POST /communications/quotes": 2,
    "DELETE /communications/quotes/{quote_id}": 2,
    "GET /communications/quotes/{quote_id}": 2,
    "POST /communications/rfq_batches": 30,
    "DELETE /communications/rfq_batches/{rfq_batch_id}/quotes/{batch_quote_id}": 2,
    "PUT /communications/rfq_batches/{rfq_batch_id}/quotes/{batch_quote_id}/confirm": 1,
    "DELETE /communications/rfqs/{rfq_id}/quotes/{quote_id}": 1,
    "GET /communications/rfqs/{rfq_id}/quotes/{quote_id}": 2,
    "PUT /communications/rfqs/{rfq_id}/quotes/{quote_id}/confirm": 1,
    "GET /margin/balance": 5,
    "GET /margin/fcm/im_cap": 200,
    "DELETE /margin/orders/{order_id}": 1,
    "POST /margin/orders/{order_id}/decrease": 1,
    "DELETE /portfolio/events/orders": 2,
    "DELETE /portfolio/events/orders/{order_id}": 2,
    "DELETE /portfolio/events/orders/batched": 2,
    "GET /portfolio/orders/{order_id}": 2,
}


def load_yaml(name: str) -> dict:
    with open(os.path.join(SPECS_DIR, name), "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def resolve_ref(spec: dict, ref: str) -> dict:
    parts = ref.lstrip("#/").split("/")
    cur = spec
    for p in parts:
        cur = cur.get(p, {})
    return cur if isinstance(cur, dict) else {}


def parse_openapi(filename: str, demo_probes: dict, default_cost: int = 10) -> dict:
    spec = load_yaml(filename)
    schemas = spec.get("components", {}).get("schemas", {})
    ops = {}
    for path, item in sorted(spec.get("paths", {}).items()):
        path_params = item.get("parameters", [])
        for method, op in sorted(item.items()):
            if method.lower() not in ("get", "post", "put", "delete", "patch", "head", "options"):
                continue
            op_key = f"{method.upper()} {path}"
            params = []
            for p in path_params + op.get("parameters", []):
                pdef = resolve_ref(spec, p["$ref"]) if "$ref" in p else p
                params.append(
                    {
                        "name": pdef.get("name"),
                        "in": pdef.get("in"),
                        "required": bool(pdef.get("required", False)),
                        **({"style": pdef["style"]} if "style" in pdef else {}),
                        **({"explode": pdef["explode"]} if "explode" in pdef else {}),
                    }
                )

            rb_info = None
            rb = op.get("requestBody")
            if rb:
                sc = rb.get("content", {}).get("application/json", {}).get("schema", {})
                if "$ref" in sc:
                    sname = sc["$ref"].split("/")[-1]
                    sdef = schemas.get(sname, {})
                    req = set(sdef.get("required", []))
                    props = list(sdef.get("properties", {}).keys())
                    rb_info = {
                        "schema": sname,
                        "required": [k for k in props if k in req],
                        "optional": [k for k in props if k not in req],
                    }
                elif "properties" in sc:
                    req = set(sc.get("required", []))
                    props = list(sc.get("properties", {}).keys())
                    rb_info = {
                        "schema": None,
                        "required": [k for k in props if k in req],
                        "optional": [k for k in props if k not in req],
                    }

            sec = op.get("security")
            if sec == []:
                auth_mode = "public"
            elif sec is None:
                auth_mode = "default"
            else:
                names = []
                for s in sec:
                    names.extend(s.keys())
                auth_mode = "+".join(sorted(set(names))) if names else "auth"

            probe_match = demo_probes.get(op_key)
            ops[op_key] = {
                "operationId": op.get("operationId"),
                "summary": op.get("summary"),
                "tags": op.get("tags", []),
                "deprecated": bool(op.get("deprecated", False)),
                "auth": auth_mode,
                "parameters": params,
                "requestBody": rb_info,
                "responses": sorted(str(c) for c in op.get("responses", {}).keys()),
                "token_cost": NON_DEFAULT_COSTS.get(op_key, default_cost),
                "demo_probe": probe_match,
            }

    return {
        "title": spec.get("info", {}).get("title"),
        "version": spec.get("info", {}).get("version"),
        "servers": spec.get("servers", []),
        "path_count": len(spec.get("paths", {})),
        "op_count": len(ops),
        "schema_count": len(schemas),
        "ops": ops,
    }


def parse_asyncapi(filename: str) -> dict:
    spec = load_yaml(filename)
    channels = {}
    for cname, cdef in spec.get("channels", {}).items():
        channels[cname] = {
            "title": cdef.get("title"),
            "messages": sorted(cdef.get("messages", {}).keys()),
            "description": (cdef.get("description") or "").splitlines()[0] if cdef.get("description") else "",
        }
    return {
        "title": spec.get("info", {}).get("title"),
        "version": spec.get("info", {}).get("version"),
        "servers": spec.get("servers", {}),
        "channel_count": len(channels),
        "message_count": len(spec.get("components", {}).get("messages", {})),
        "schema_count": len(spec.get("components", {}).get("schemas", {})),
        "channels": channels,
        "operations": sorted(spec.get("operations", {}).keys()),
    }


def parse_sbe_xml(filename: str) -> dict:
    tree = ET.parse(os.path.join(SPECS_DIR, filename))
    root = tree.getroot()
    ns = {"sbe": root.tag.split("}")[0].strip("{")} if "}" in root.tag else {}
    msgs = root.findall(".//sbe:message", ns) if ns else root.findall(".//message")
    templates = []
    for m in msgs:
        templates.append(
            {
                "templateId": int(m.attrib["id"]),
                "name": m.attrib["name"],
                "blockLength": int(m.attrib["blockLength"]) if m.attrib.get("blockLength") else None,
            }
        )
    return {
        "id": int(root.attrib["id"]) if root.attrib.get("id") else None,
        "version": int(root.attrib["version"]) if root.attrib.get("version") else None,
        "byteOrder": root.attrib.get("byteOrder"),
        "template_count": len(templates),
        "templates": templates,
    }


def main():
    # Capture legacy 118-op keys if current endpoint-map.json is still in the old format
    old_ops = {}
    if os.path.exists(OUT_PATH):
        with open(OUT_PATH, "r", encoding="utf-8") as f:
            old_data = json.load(f)
        if "specs" in old_data:
            for sname, sdata in old_data["specs"].items():
                for ok in sdata.get("ops", {}):
                    old_ops[ok] = sname
        elif "diff_vs_apis_io_118" in old_data:
            old_ops = None  # already migrated

    with open(VERIFY_PATH, "r", encoding="utf-8") as f:
        verify = json.load(f)

    demo_probes = {}
    for bucket in ("predictions_rest_reads", "perps_rest_reads"):
        for k, v in verify.get(bucket, {}).items():
            base_k = k.split(" (")[0]
            if base_k not in demo_probes:
                demo_probes[base_k] = {"status": v.get("status"), "note": v.get("note")}
    for k, v in verify.get("predictions_write_lifecycle", {}).get("steps", {}).items():
        base_k = k.split(" (")[0]
        demo_probes[base_k] = {"status": v.get("status")}

    pred_rest = parse_openapi("openapi.yaml", demo_probes)
    perps_rest = parse_openapi("perps_openapi.yaml", demo_probes)
    klear_scm = parse_openapi("perps_scm_openapi.yaml", demo_probes, default_cost=0)

    pred_ws = parse_asyncapi("asyncapi.yaml")
    perps_ws = parse_asyncapi("perps_asyncapi.yaml")

    sbe_schemas = {
        "predictions_ws": parse_sbe_xml("kalshi-predictions-sbe-v1.xml"),
        "margin_ws": parse_sbe_xml("kalshi-margin-sbe-v1.xml"),
        "fix": parse_sbe_xml("kalshi-fix-sbe-v1.xml"),
    }

    mcp_info = verify.get("other_surfaces", {}).get("hosted_mcp", {})

    if old_ops is not None:
        in_canonical_only = sorted(set(pred_rest["ops"]) - set(old_ops))
        in_old_only = sorted(set(old_ops) - set(pred_rest["ops"]))
        diff_section = {
            "apis_io_count": len(old_ops),
            "canonical_predictions_count": pred_rest["op_count"],
            "missing_from_apis_io_count": len(in_canonical_only),
            "missing_from_apis_io": [
                {
                    "op": k,
                    "summary": pred_rest["ops"][k]["summary"],
                    "tags": pred_rest["ops"][k]["tags"],
                }
                for k in in_canonical_only
            ],
            "in_apis_io_only": in_old_only,
        }
    else:
        diff_section = old_data.get("diff_vs_apis_io_118", {})

    output = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources": {
            "docs_index": "https://docs.kalshi.com/llms.txt",
            "predictions_openapi": "https://docs.kalshi.com/openapi.yaml",
            "perps_openapi": "https://docs.kalshi.com/perps_openapi.yaml",
            "klear_scm_openapi": "https://docs.kalshi.com/perps_scm_openapi.yaml",
            "predictions_asyncapi": "https://docs.kalshi.com/asyncapi.yaml",
            "perps_asyncapi": "https://docs.kalshi.com/perps_asyncapi.yaml",
            "predictions_sbe_xml": "https://docs.kalshi.com/websockets/kalshi-predictions-sbe-v1.xml",
            "margin_sbe_xml": "https://docs.kalshi.com/margin-ws/kalshi-margin-sbe-v1.xml",
            "fix_sbe_xml": "https://docs.kalshi.com/fix/kalshi-fix-sbe-v1.xml",
            "mcp_server": "https://api.elections.kalshi.com/mcp",
        },
        "summary": {
            "predictions_rest": pred_rest["op_count"],
            "perps_rest": perps_rest["op_count"],
            "klear_scm_rest": klear_scm["op_count"],
            "total_rest_ops": pred_rest["op_count"] + perps_rest["op_count"] + klear_scm["op_count"],
            "predictions_ws_channels": pred_ws["channel_count"],
            "predictions_ws_messages": pred_ws["message_count"],
            "perps_ws_channels": perps_ws["channel_count"],
            "perps_ws_messages": perps_ws["message_count"],
            "predictions_sbe_templates": sbe_schemas["predictions_ws"]["template_count"],
            "margin_sbe_templates": sbe_schemas["margin_ws"]["template_count"],
            "fix_sbe_templates": sbe_schemas["fix"]["template_count"],
            "mcp_tools": mcp_info.get("tools_count", 0),
        },
        "rest": {
            "predictions": pred_rest,
            "perps": perps_rest,
            "klear_scm": klear_scm,
        },
        "websockets": {
            "predictions": pred_ws,
            "perps": perps_ws,
            "additional_hosts": {
                "predictions_user_ws": {
                    "prod": "wss://user-ws.kalshi.com/trade-api/ws/v2",
                    "demo": "wss://user-ws.demo.kalshi.co/trade-api/ws/v2",
                    "channels": ["fill", "user_orders"],
                },
                "margin_user_ws": {
                    "prod": "wss://margin-user-ws.kalshi.com/trade-api/ws/v2/margin",
                    "demo": "wss://margin-user-ws.demo.kalshi.co/trade-api/ws/v2/margin",
                    "channels": ["fill", "user_orders"],
                },
                "external_feeds_ws": {
                    "prod": "wss://external-feeds.kalshi.com/trade-api/v2/external-feeds",
                    "demo": "wss://external-feeds.demo.kalshi.co/trade-api/v2/external-feeds",
                    "channels": ["ebattle_scores", "cfbenchmarks_value", "cfbenchmarks_value_5hz", "pyth_value"],
                },
            },
        },
        "sbe_schemas": sbe_schemas,
        "fix": {
            "protocol": "FIXT.1.1 / FIX50SP2",
            "predictions": {
                "prod_order_host": "mm.fix.elections.kalshi.com",
                "prod_md_host": "marketdata.fix.elections.kalshi.com",
                "demo_order_host": "fix.demo.kalshi.co",
                "demo_md_host": "marketdata.fix.demo.kalshi.co",
                "sessions": {
                    "8228": "KalshiNR (Order entry, no retransmission)",
                    "8229": "KalshiDC (Drop copy, gated)",
                    "8230": "KalshiRT (Order entry with retransmission, gated)",
                    "8231": "KalshiPT (Post-trade settlement reports, gated)",
                    "8232": "KalshiRFQ (Market maker RFQ session)",
                    "8233": "KalshiMD (Market data, MD host only)",
                },
            },
            "margin": {
                "prod_order_host": "margin-mm.fix.elections.kalshi.com",
                "prod_md_host": "margin-marketdata.fix.elections.kalshi.com",
                "demo_order_host": "margin-fix.demo.kalshi.co",
                "demo_md_host": "margin-marketdata.fix.demo.kalshi.co",
                "sessions": {
                    "8228": "KalshiNR (Order entry, no retransmission)",
                    "8229": "KalshiDC (Drop copy, gated)",
                    "8230": "KalshiRT (Order entry with retransmission, gated)",
                    "8233": "KalshiMD (Market data, MD host only)",
                },
            },
        },
        "cfbenchmarks_passthrough": {
            "path_prefix": "/trade-api/v2/cfbenchmarks/{endpoint}",
            "upstream": "https://www.cfbenchmarks.com/api/v1/{endpoint}",
            "read_bucket_cost": 50,
            "ignored_params": ["includeVerification"],
            "demo_probe": verify.get("other_surfaces", {}).get("GET /cfbenchmarks/values"),
        },
        "mcp": {
            "url": "https://api.elections.kalshi.com/mcp",
            "transport": "Streamable HTTP",
            "tools_count": mcp_info.get("tools_count", 0),
            "tools": mcp_info.get("tools", []),
        },
        "diff_vs_apis_io_118": diff_section,
    }

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)
    print("Generated", OUT_PATH)
    print("Summary:", json.dumps(output["summary"], indent=2))


if __name__ == "__main__":
    main()
