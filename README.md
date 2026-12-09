# Kalshi API Engineering Study & Canonical Spec Map

Comprehensive engineering reference, mirrored canonical specifications, machine-readable endpoint catalog, and live Demo verification suite covering all 7 surfaces of the Kalshi API.

## API Surface Coverage

| Surface | Spec / Protocol | Scale |
|---|---|---|
| **Predictions REST** | [`specs/openapi.yaml`](specs/openapi.yaml) (`v3.39.0`) | 125 paths, **147** ops, 273 schemas |
| **Perps / Margin REST** | [`specs/perps_openapi.yaml`](specs/perps_openapi.yaml) | 45 paths, **59** ops, 109 schemas |
| **Klear Clearing Member REST** | [`specs/perps_scm_openapi.yaml`](specs/perps_scm_openapi.yaml) | 24 paths, **28** ops, 55 schemas |
| **Predictions WebSocket** | [`specs/asyncapi.yaml`](specs/asyncapi.yaml) + [`specs/kalshi-predictions-sbe-v1.xml`](specs/kalshi-predictions-sbe-v1.xml) | **17** channels, 58 messages, **24** SBE templates |
| **Perps / Margin WebSocket** | [`specs/perps_asyncapi.yaml`](specs/perps_asyncapi.yaml) + [`specs/kalshi-margin-sbe-v1.xml`](specs/kalshi-margin-sbe-v1.xml) | **11** channels, 25 messages, **8** SBE templates |
| **FIX & Binary SBE FIX** | [`specs/kalshi-fix-sbe-v1.xml`](specs/kalshi-fix-sbe-v1.xml) | FIXT.1.1 / FIX50SP2 (Ports 8228–8233), **47** SBE templates |
| **Hosted MCP & CF Benchmarks** | Streamable HTTP / REST passthrough | **23** MCP tools + `/cfbenchmarks/*` passthrough |

**Total:** **234** REST operations, **28** WebSocket channels, **79** SBE binary templates, and **23** MCP tools.

## Repository Layout

| File | Purpose |
|---|---|
| [`KALSHI_API_STUDY.md`](KALSHI_API_STUDY.md) | 14-section engineering reference (auth, scopes, rate limits, orderbook/grid mechanics, V2 orders, sharding, fee rounding, lifecycle, Perps, WS/SBE, FIX, MCP, gotchas) |
| [`map_report.md`](map_report.md) | Concise summary of canonical specs vs. live Demo verification findings |
| [`endpoint-map.json`](endpoint-map.json) | Complete machine-readable catalog of all 234 REST ops, WS channels, SBE templates, FIX sessions, and MCP tools |
| [`specs/`](specs/) | Verbatim canonical OpenAPI, AsyncAPI, and SBE XML files from `https://docs.kalshi.com` |
| [`build_endpoint_map.py`](build_endpoint_map.py) | Deterministic generator that builds `endpoint-map.json` from `specs/` and `demo_verification.json` |
| [`verify_demo.py`](verify_demo.py) | Live Demo verification suite across Predictions REST, Perps REST, Klear SCM, CF Benchmarks, MCP, and all 5 WebSocket endpoints (JSON + SBE) |
| [`demo_verification.json`](demo_verification.json) | Sanitized live Demo verification results |

## Usage

Regenerate `endpoint-map.json` from local `specs/`:

```bash
python3 build_endpoint_map.py
```

Run the Demo verification suite against `https://external-api.demo.kalshi.co/trade-api/v2`:

```bash
export KALSHI_DEMO_KEY_ID="your-demo-api-key-uuid"
export KALSHI_DEMO_KEY_PATH="/path/to/your/ed25519_or_rsa_private_key"
python3 verify_demo.py
```
