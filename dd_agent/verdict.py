"""Rule-based due-diligence scoring. All thresholds are documented here and
in the README — nothing is hidden, and every check cites its data source.

Score: 0-100 across six checks.
  Verdict: PASS >= 70, CAUTION 40-69, AVOID < 40.
  Hard rule: a live mint authority caps the verdict at CAUTION, because the
  supply can be inflated at will no matter how good everything else looks.

Checks (max points):
  1. Market size & trading activity ....... 20   (CoinGecko market data)
  2. Holder concentration (top 10) ........ 20   (Solana RPC largest accounts)
  3. Mint authority ....................... 20   (Solana RPC mint account)
  4. Freeze authority ..................... 10   (Solana RPC mint account)
  5. Price trend & volatility ............. 20   (CoinGecko market chart)
  6. Pool liquidity (onchain) ............. 10   (CoinGecko onchain, key only)

A check that cannot be verified live scores NEUTRAL (half its points) and is
listed as "unavailable" in the report — never a guessed number.
"""

PASS_MIN = 70
CAUTION_MIN = 40


def _band(value, bands):
    """bands: list of (threshold, points) in descending threshold order.
    Returns the points for the first threshold the value meets."""
    for threshold, points in bands:
        if value >= threshold:
            return points
    return 0


def score_market(market_data):
    """market_data: CoinGecko market_data dict (or None)."""
    if not market_data:
        return 10, "unknown", "Market data unavailable from CoinGecko."
    mcap = market_data.get("market_cap", {}).get("usd") or 0
    vol = market_data.get("total_volume", {}).get("usd") or 0
    size_pts = _band(mcap, [(100_000_000, 10), (10_000_000, 7),
                            (1_000_000, 4), (0, 1)])
    ratio = (vol / mcap) if mcap > 0 else 0
    vol_pts = _band(ratio, [(0.10, 10), (0.05, 7), (0.01, 4), (0, 1)])
    pts = size_pts + vol_pts
    detail = (f"market cap ${mcap:,.0f}; 24h volume ${vol:,.0f} "
              f"({ratio * 100:.1f}% of market cap)")
    status = "good" if pts >= 15 else ("warn" if pts >= 8 else "bad")
    return pts, status, detail


def score_holders(top10_share):
    """top10_share: float 0-1, or None when the RPC could not provide it."""
    if top10_share is None:
        return 10, "unknown", ("Top-10 holder share unavailable — Solana "
                               "public RPC rate-limited "
                               "getTokenLargestAccounts.")
    pts = _band(1.0 - top10_share,
                [(0.80, 20), (0.65, 14), (0.50, 7), (0, 0)])
    detail = f"top 10 holders own {top10_share * 100:.1f}% of supply"
    status = "good" if pts >= 14 else ("warn" if pts >= 7 else "bad")
    return pts, status, detail


def score_mint_authority(mint_authority, verified=True):
    """mint_authority: base58 address (live) or None (revoked).
    verified=False means the mint account could not be read at all."""
    if not verified:
        return 10, "unknown", ("Mint authority could not be verified — "
                               "Solana RPC did not return the mint account.")
    if mint_authority is None:
        return 20, "good", "Mint authority revoked — supply cannot be inflated."
    return 0, "bad", (f"Mint authority LIVE ({mint_authority}) — new tokens "
                      "can be minted at will.")


def score_freeze_authority(freeze_authority, verified=True):
    if not verified:
        return 5, "unknown", ("Freeze authority could not be verified — "
                              "Solana RPC did not return the mint account.")
    if freeze_authority is None:
        return 10, "good", "Freeze authority revoked — holders cannot be frozen."
    return 3, "warn", (f"Freeze authority LIVE ({freeze_authority}) — accounts "
                       "can be frozen by the authority.")


def score_trend(changes, volatility_pct, drawdown_pct):
    """changes: dict with 7d/30d % changes (or None); volatility_pct: std of
    daily returns over 7d; drawdown_pct: % below all-time high (0-100)."""
    if changes is None:
        return 10, "unknown", "Price history unavailable from CoinGecko."
    chg7 = changes.get("7d")
    chg30 = changes.get("30d")
    pts = 0
    notes = []
    if chg7 is not None and chg30 is not None:
        if chg30 >= -20 and chg7 >= -10:
            pts += 10
            notes.append(f"30d {chg30:+.1f}%, 7d {chg7:+.1f}% — trend stable")
        elif chg30 >= -50 and chg7 >= -25:
            pts += 5
            notes.append(f"30d {chg30:+.1f}%, 7d {chg7:+.1f}% — trend weak")
        else:
            notes.append(f"30d {chg30:+.1f}%, 7d {chg7:+.1f}% — trend down")
    if drawdown_pct is not None:
        if drawdown_pct <= 70:
            pts += 5
            notes.append(f"{drawdown_pct:.0f}% below all-time high")
        elif drawdown_pct <= 90:
            pts += 2
            notes.append(f"{drawdown_pct:.0f}% below all-time high")
        else:
            notes.append(f"{drawdown_pct:.0f}% below all-time high")
    if volatility_pct is not None:
        if volatility_pct < 5:
            pts += 5
            notes.append(f"7d daily volatility {volatility_pct:.1f}%")
        elif volatility_pct < 10:
            pts += 3
            notes.append(f"7d daily volatility {volatility_pct:.1f}%")
        else:
            pts += 1
            notes.append(f"7d daily volatility {volatility_pct:.1f}% — high")
    status = "good" if pts >= 15 else ("warn" if pts >= 8 else "bad")
    return pts, status, "; ".join(notes)


def score_pools(pools, total_reserve_usd=None):
    """pools: list of onchain pool dicts from CoinGecko, or None when the
    onchain endpoints are unavailable (no API key). total_reserve_usd comes
    from the token endpoint (total reserve across all pools) when available;
    otherwise the pool reserves are summed."""
    if pools is None:
        return 5, "unknown", ("Pool liquidity unavailable — CoinGecko onchain "
                              "endpoints require an API key "
                              "(COINGECKO_API_KEY).")
    if not pools:
        return 0, "bad", "No Solana pools found for this token."
    total_liq = total_reserve_usd
    if total_liq is None:
        total_liq = 0.0
        for pool in pools:
            try:
                total_liq += float(pool.get("attributes", {}).get("reserve_in_usd") or 0)
            except (TypeError, ValueError):
                pass
    oldest_days = None
    for pool in pools:
        created = pool.get("attributes", {}).get("pool_created_at")
        if created:
            from datetime import datetime, timezone
            try:
                dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
                age = (datetime.now(timezone.utc) - dt).days
                oldest_days = age if oldest_days is None else max(oldest_days, age)
            except ValueError:
                pass
    pts = _band(total_liq, [(1_000_000, 10), (100_000, 6), (10_000, 3), (0, 0)])
    detail = f"total pool liquidity ${total_liq:,.0f} across {len(pools)} pool(s)"
    if oldest_days is not None:
        detail += f"; oldest pool {oldest_days}d old"
    status = "good" if pts >= 6 else ("warn" if pts >= 3 else "bad")
    return pts, status, detail


CHECKS = (
    ("Market size & trading activity", "market", 20),
    ("Holder concentration (top 10)", "holders", 20),
    ("Mint authority", "mint_authority", 20),
    ("Freeze authority", "freeze_authority", 10),
    ("Price trend & volatility", "trend", 20),
    ("Pool liquidity (onchain)", "pools", 10),
)


def evaluate(data):
    """data: dict of already-fetched evidence (see __main__.collect).
    Returns (total_score, verdict, findings, reasons)."""
    scorers = {
        "market": lambda: score_market(data.get("market_data")),
        "holders": lambda: score_holders(data.get("top10_share")),
        "mint_authority": lambda: score_mint_authority(
            (data.get("mint_info") or {}).get("mint_authority"),
            verified=data.get("mint_info") is not None),
        "freeze_authority": lambda: score_freeze_authority(
            (data.get("mint_info") or {}).get("freeze_authority"),
            verified=data.get("mint_info") is not None),
        "trend": lambda: score_trend(data.get("changes"),
                                      data.get("volatility_pct"),
                                      data.get("drawdown_pct")),
        "pools": lambda: score_pools(data.get("pools"),
                                     data.get("total_reserve_usd")),
    }
    findings = []
    total = 0
    mint_live = bool(data.get("mint_info") and
                     data.get("mint_info", {}).get("mint_authority"))
    for name, key, max_pts in CHECKS:
        pts, status, detail = scorers[key]()
        total += pts
        findings.append({"check": name, "points": pts, "max": max_pts,
                         "status": status, "detail": detail})
    if total >= PASS_MIN:
        verdict = "PASS"
    elif total >= CAUTION_MIN:
        verdict = "CAUTION"
    else:
        verdict = "AVOID"
    if verdict == "PASS" and mint_live:
        verdict = "CAUTION"  # hard rule: live mint authority caps at CAUTION
    reasons = [f["detail"] for f in findings if f["status"] in ("bad", "warn")]
    if not reasons:
        reasons = ["No material red flags in the checks above."]
    return total, verdict, findings, reasons
