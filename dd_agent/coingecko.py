"""CoinGecko API client (public REST API, stdlib only).

Endpoints used (verified live against https://docs.coingecko.com on 2026-12-02):
  - GET /api/v3/ping
  - GET /api/v3/search?query=...
  - GET /api/v3/coins/{id}                      (market data, platforms)
  - GET /api/v3/coins/solana/contract/{address}  (coin data by Solana mint)
  - GET /api/v3/coins/{id}/market_chart?vs_currency=usd&days=N
  - GET /api/v3/coins/{id}/ohlc?vs_currency=usd&days=N
  - GET /api/v3/onchain/networks/solana/tokens/{address}        (KEY REQUIRED)
  - GET /api/v3/onchain/networks/solana/tokens/{address}/pools  (KEY REQUIRED)
  - GET /api/v3/onchain/networks/solana/tokens/{address}/top_holders?holders=10
                                                                (KEY REQUIRED;
                                                                 Analyst+)

Auth: no key is needed for the market-data endpoints above. The onchain
endpoints return HTTP 401 without a key ("Requests without API key are not
allowed for this endpoint"). When COINGECKO_API_KEY is set, the client sends
it as `x-cg-pro-api-key` first and falls back to `x-cg-demo-api-key` on a
401, remembering which header worked. The free Analyst key issued for the
Long Tail hackathon is a Pro-plan key.
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://api.coingecko.com/api/v3"
PRO_BASE_URL = "https://pro-api.coingecko.com/api/v3"
# Demo (free) tier allows ~30 calls/minute. Space calls out to stay under it.
_MIN_INTERVAL = 1.5


class CoinGeckoError(Exception):
    """Any failure talking to the CoinGecko API."""


class KeyRequiredError(CoinGeckoError):
    """Endpoint needs an API key (HTTP 401) and none was provided/worked."""


class CoinGeckoClient:
    def __init__(self, api_key=None, api_key_type=None):
        self.api_key = api_key or os.environ.get("COINGECKO_API_KEY") or None
        self.api_key_type = (api_key_type
                             or os.environ.get("COINGECKO_API_KEY_TYPE")
                             or "auto")
        self._working_header = None  # "pro" or "demo", once determined
        self._last_call = 0.0

    # -- low level -----------------------------------------------------
    def _throttle(self):
        wait = _MIN_INTERVAL - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def _headers(self, header_kind):
        if not self.api_key:
            return {"Accept": "application/json"}
        name = ("x-cg-pro-api-key" if header_kind == "pro"
                else "x-cg-demo-api-key")
        return {"Accept": "application/json", name: self.api_key}

    def _get(self, path, params=None, key_required=False):
        """GET one endpoint. Returns parsed JSON.

        Auth routing (per CoinGecko docs: Demo keys use api.coingecko.com
        with x-cg-demo-api-key; paid keys use pro-api.coingecko.com with
        x-cg-pro-api-key). With no key, public endpoints are called key-free.
        Retries on 429 (honouring Retry-After) and, when a key is set and
        type is auto, falls back from the pro host/header to the demo one
        after a 401.
        """
        if params:
            path = path + "?" + urllib.parse.urlencode(params)
        if not self.api_key:
            candidates = [(BASE_URL, None)]
        elif self.api_key_type == "pro":
            candidates = [(PRO_BASE_URL, "pro")]
        elif self.api_key_type == "demo":
            candidates = [(BASE_URL, "demo")]
        elif self._working_header:
            candidates = [(PRO_BASE_URL if self._working_header == "pro"
                           else BASE_URL, self._working_header)]
        else:
            candidates = [(PRO_BASE_URL, "pro"), (BASE_URL, "demo")]
        last_error = None
        for base_url, header_kind in candidates:
            url = base_url + path
            for attempt in range(3):
                self._throttle()
                req = urllib.request.Request(url, headers=self._headers(header_kind))
                try:
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        if header_kind:
                            self._working_header = header_kind
                        return json.load(resp)
                except urllib.error.HTTPError as e:
                    body = e.read().decode("utf-8", "replace")[:500]
                    if e.code == 429:
                        retry_after = e.headers.get("Retry-After")
                        delay = float(retry_after) if retry_after else 2 ** attempt * 5
                        last_error = CoinGeckoError(
                            f"rate limited (429) on {path}; waited {delay}s")
                        time.sleep(min(delay, 60))
                        continue
                    if e.code == 401:
                        if self.api_key and header_kind == "pro":
                            break  # try the demo host/header next
                        if key_required or "API key" in body:
                            raise KeyRequiredError(
                                f"{path} requires a CoinGecko API key "
                                f"(HTTP 401). Set COINGECKO_API_KEY.")
                        raise CoinGeckoError(f"HTTP 401 on {path}: {body}")
                    if e.code == 404:
                        raise CoinGeckoError(f"not found (404) on {path}")
                    raise CoinGeckoError(f"HTTP {e.code} on {path}: {body}")
                except urllib.error.URLError as e:
                    raise CoinGeckoError(f"network error on {path}: {e}")
        raise last_error or CoinGeckoError(f"failed {path}")

    # -- public endpoints (no key needed) -------------------------------
    def ping(self):
        return self._get("/ping")

    def search(self, query):
        return self._get("/search", {"query": query})

    def coin(self, coin_id):
        return self._get(f"/coins/{coin_id}", {
            "localization": "false",
            "tickers": "false",
            "market_data": "true",
            "community_data": "false",
            "developer_data": "false",
            "sparkline": "false",
        })

    def coin_by_solana_contract(self, mint_address):
        """Coin data for a Solana mint address (no key needed)."""
        return self._get(f"/coins/solana/contract/{mint_address}")

    def market_chart(self, coin_id, days):
        return self._get(f"/coins/{coin_id}/market_chart",
                         {"vs_currency": "usd", "days": days,
                          "interval": "daily"})

    def ohlc(self, coin_id, days):
        return self._get(f"/coins/{coin_id}/ohlc",
                         {"vs_currency": "usd", "days": days})

    # -- onchain endpoints (API key required) ---------------------------
    def onchain_token(self, mint_address):
        return self._get(
            f"/onchain/networks/solana/tokens/{mint_address}",
            key_required=True)

    def onchain_token_pools(self, mint_address):
        return self._get(
            f"/onchain/networks/solana/tokens/{mint_address}/pools",
            key_required=True)

    def onchain_token_holders(self, mint_address):
        """Top-10 holders via CoinGecko onchain (Analyst plan and above).

        Verified live 2026-12-04 with the hackathon Analyst key:
        GET /api/v3/onchain/networks/solana/tokens/{address}/top_holders
        ?holders=10 returns data.attributes.holders[] with rank, address,
        amount, percentage (share of supply, e.g. "10.3951") and value.
        The earlier /holders path returns 404 — it does not exist.
        """
        return self._get(
            f"/onchain/networks/solana/tokens/{mint_address}/top_holders",
            {"holders": "10"},
            key_required=True)
