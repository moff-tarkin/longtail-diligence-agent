"""Token due-diligence agent — CLI entry point.

Usage:
    python3 -m dd_agent BONK
    python3 -m dd_agent DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263
    python3 -m dd_agent BONK --json
    python3 -m dd_agent BONK --save report.md

Input is a ticker (e.g. BONK) or a Solana mint address. The agent resolves
the token via the CoinGecko API, pulls live market data from CoinGecko,
verifies the mint account and holder concentration directly on Solana RPC,
then prints a scored verdict with a source for every number.

Environment:
    COINGECKO_API_KEY       optional; unlocks CoinGecko onchain endpoints
                            (pool liquidity, pool age, and the holder-
                            concentration fallback when Solana RPC is
                            rate-limited). Without it those checks are
                            reported as unavailable, not guessed.
    COINGECKO_API_KEY_TYPE  "pro" or "demo" (default: auto-detect).

No other network calls are made: api.coingecko.com and the Solana public RPC
only.
"""

import argparse
import math
import os
import statistics
import sys

from .base58 import is_valid_pubkey
from .coingecko import CoinGeckoClient, CoinGeckoError, KeyRequiredError
from .report import build_report, render_json, render_markdown, render_text
from .solana import SolanaClient, is_mint_address
from .verdict import evaluate


def _volatility_pct(prices):
    """Standard deviation of daily returns (%), from market_chart prices."""
    if not prices or len(prices) < 3:
        return None
    returns = []
    for (t0, p0), (t1, p1) in zip(prices, prices[1:]):
        if p0 and p0 > 0:
            returns.append((p1 - p0) / p0 * 100)
    if len(returns) < 2:
        return None
    return statistics.stdev(returns)


def resolve_token(client, query):
    """Resolve a ticker or mint address to (coin_data, mint_address).

    Returns (coin_data dict or None, mint_address or None, how_resolved str).
    Raises CoinGeckoError when the token cannot be resolved at all."""
    if is_mint_address(query):
        mint = query
        try:
            coin = client.coin_by_solana_contract(mint)
            return coin, mint, f"mint address via /coins/solana/contract/{mint}"
        except CoinGeckoError:
            # Unknown to CoinGecko — RPC checks can still run on the mint.
            return None, mint, "mint address (not listed on CoinGecko)"
    # Ticker path: search, then check each exact-symbol match for a Solana
    # platform entry, preferring the highest market-cap rank.
    results = client.search(query).get("coins", [])
    query_up = query.upper()
    exact = [c for c in results if c.get("symbol", "").upper() == query_up]
    if not exact:
        raise CoinGeckoError(
            f"No token with ticker {query!r} found via CoinGecko search.")
    candidates = sorted(exact,
                        key=lambda c: c.get("market_cap_rank") or 10 ** 9)[:3]
    last_error = None
    for cand in candidates:
        try:
            coin = client.coin(cand["id"])
        except CoinGeckoError as e:
            last_error = e
            continue
        mint = (coin.get("platforms") or {}).get("solana")
        if mint:
            return coin, mint, (f"ticker {query_up} via /search + /coins/"
                                f"{cand['id']} (market cap rank "
                                f"{cand.get('market_cap_rank', 'n/a')})")
    raise CoinGeckoError(
        f"Ticker {query_up} found on CoinGecko but has no Solana contract "
        f"address listed. {last_error or ''}")


def collect(client, solana, query):
    """Gather all evidence for one token. Returns (report_dict)."""
    sources = []
    coin, mint, how = resolve_token(client, query)
    sources.append(("Token resolution",
                    f"CoinGecko API ({how})"))
    name = symbol = coin_id = None
    market_data = None
    if coin:
        name = coin.get("name")
        symbol = coin.get("symbol", "").upper()
        coin_id = coin.get("id")
        market_data = coin.get("market_data") or {}
    md = market_data or {}
    price = (md.get("current_price") or {}).get("usd")
    ath = (md.get("ath") or {}).get("usd")
    drawdown = None
    if price and ath and ath > 0:
        drawdown = (ath - price) / ath * 100
    changes = {
        "24h": md.get("price_change_percentage_24h"),
        "7d": md.get("price_change_percentage_7d"),
        "30d": md.get("price_change_percentage_30d"),
    } if md else None

    # Price history -> volatility (CoinGecko market chart, no key needed).
    volatility = None
    if coin_id:
        try:
            chart = client.market_chart(coin_id, 7)
            volatility = _volatility_pct(chart.get("prices", []))
            sources.append(("Price history (7d)",
                            f"GET /api/v3/coins/{coin_id}/market_chart"
                            f"?vs_currency=usd&days=7"))
        except CoinGeckoError as e:
            sources.append(("Price history (7d)", f"unavailable: {e}"))

    # Solana RPC: mint account (authorities) + holder concentration.
    mint_info = None
    top10_share = None
    slot = None
    if mint:
        mint_info = solana.get_mint_info(mint)
        if mint_info:
            slot = mint_info.get("slot")
            sources.append(("Mint account",
                            f"Solana RPC getAccountInfo {mint} "
                            f"(slot {slot}); owner "
                            f"{mint_info.get('owner')}"))
        top10_share, _accounts, _slot = solana.top_holder_share(mint)
        holder_source = None
        if top10_share is not None:
            holder_source = (f"Solana RPC getTokenLargestAccounts + "
                             f"getTokenSupply {mint}")
        else:
            # Fallback: CoinGecko onchain top holders (API key required).
            # Sums the percentage field of the top-10 holders.
            try:
                resp = client.onchain_token_holders(mint)
                holders = ((resp.get("data") or {}).get("attributes") or {}
                           ).get("holders") or []
                pcts = [float(h.get("percentage")) for h in holders
                        if h.get("percentage") is not None]
                if len(pcts) >= 10:
                    top10_share = sum(pcts[:10]) / 100.0
                    holder_source = (
                        "CoinGecko API GET /api/v3/onchain/networks/solana/"
                        f"tokens/{mint}/top_holders (Analyst key; "
                        f"top 10 own {top10_share * 100:.1f}%)")
            except (CoinGeckoError, ValueError, TypeError):
                pass
        if top10_share is not None:
            sources.append(("Holder concentration", holder_source))
        else:
            sources.append(("Holder concentration",
                            "unavailable — Solana public RPC rate-limited "
                            "getTokenLargestAccounts after retries; CoinGecko "
                            "top_holders also unavailable (needs an API key)"))

    # CoinGecko onchain pools + total reserve — needs an API key.
    pools = None
    total_reserve_usd = None
    if mint:
        try:
            token_resp = client.onchain_token(mint)
            attrs = (token_resp.get("data") or {}).get("attributes") or {}
            total_reserve_usd = attrs.get("total_reserve_in_usd")
            if total_reserve_usd is not None:
                total_reserve_usd = float(total_reserve_usd)
            pools_resp = client.onchain_token_pools(mint)
            pools = pools_resp.get("data", [])
            sources.append(("Pool liquidity",
                            f"GET /api/v3/onchain/networks/solana/tokens/"
                            f"{mint} and .../pools"))
        except KeyRequiredError:
            sources.append(("Pool liquidity",
                            "unavailable — CoinGecko onchain endpoints "
                            "require an API key (COINGECKO_API_KEY)"))
        except CoinGeckoError as e:
            sources.append(("Pool liquidity", f"unavailable: {e}"))

    evidence = {
        "price_usd": price,
        "market_cap_usd": (md.get("market_cap") or {}).get("usd"),
        "fdv_usd": (md.get("fully_diluted_valuation") or {}).get("usd"),
        "volume_24h_usd": (md.get("total_volume") or {}).get("usd"),
        "change_24h": changes.get("24h") if changes else None,
        "change_7d": changes.get("7d") if changes else None,
        "change_30d": changes.get("30d") if changes else None,
        "ath_usd": ath,
        "drawdown_pct": drawdown,
        "circulating_supply": md.get("circulating_supply"),
        "mint_authority": mint_info.get("mint_authority") if mint_info else None,
        "freeze_authority": mint_info.get("freeze_authority") if mint_info else None,
        "mint_verified": mint_info is not None,
        "mint_program": mint_info.get("program") if mint_info else None,
        "top10_share": top10_share,
        "volatility_pct": volatility,
        "solana_slot": slot,
    }
    identity = {
        "name": name or "unknown",
        "symbol": symbol or query.upper(),
        "coingecko_id": coin_id,
        "coingecko_url": (f"https://www.coingecko.com/en/coins/{coin_id}"
                          if coin_id else None),
        "mint_address": mint,
        "resolved_via": how,
    }
    data = {
        "market_data": market_data,
        "top10_share": top10_share,
        "mint_info": mint_info,
        "changes": {"7d": changes.get("7d"), "30d": changes.get("30d")}
                   if changes else None,
        "volatility_pct": volatility,
        "drawdown_pct": drawdown,
        "pools": pools,
        "total_reserve_usd": total_reserve_usd,
    }
    score, verdict, findings, reasons = evaluate(data)
    return build_report(identity, evidence, score, verdict, findings,
                        reasons, sources)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="dd_agent",
        description="Token due-diligence agent for Solana tokens "
                    "(CoinGecko API + Solana RPC).")
    parser.add_argument("token", help="ticker (e.g. BONK) or Solana mint address")
    parser.add_argument("--json", action="store_true",
                        help="print machine-readable JSON instead of text")
    parser.add_argument("--save", metavar="FILE",
                        help="also write a Markdown report to FILE")
    parser.add_argument("--api-key", default=None,
                        help="CoinGecko API key (or set COINGECKO_API_KEY)")
    parser.add_argument("--api-key-type", default=None, choices=["pro", "demo"],
                        help="key type: pro or demo (default: auto-detect)")
    args = parser.parse_args(argv)

    api_key = args.api_key or os.environ.get("COINGECKO_API_KEY")
    client = CoinGeckoClient(api_key=api_key, api_key_type=args.api_key_type)
    solana = SolanaClient()
    try:
        report = collect(client, solana, args.token)
    except CoinGeckoError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(render_json(report))
    else:
        print(render_text(report))
    if args.save:
        with open(args.save, "w", encoding="utf-8") as f:
            f.write(render_markdown(report))
            f.write("\n")
        print(f"\nMarkdown report saved to {args.save}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
