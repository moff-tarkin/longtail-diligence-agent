"""Report rendering: human-readable text, Markdown, and JSON.

Every number in the report carries its source. Sources are collected during
data gathering as (label, detail) pairs, e.g. the exact CoinGecko endpoint
or the Solana RPC method plus slot.
"""

import json
from datetime import datetime, timezone

_STATUS_MARK = {"good": "[+]", "warn": "[!]", "bad": "[-]", "unknown": "[?]"}


def fmt_usd(value):
    if value is None:
        return "n/a"
    if abs(value) >= 1_000_000_000:
        return f"${value / 1e9:.2f}B"
    if abs(value) >= 1_000_000:
        return f"${value / 1e6:.2f}M"
    if abs(value) >= 1_000:
        return f"${value / 1e3:.1f}K"
    if abs(value) >= 0.01:
        return f"${value:,.2f}"
    # Sub-cent prices (most memecoins): show full precision, not $0.00.
    return "$" + f"{value:.10f}".rstrip("0").rstrip(".")


def fmt_pct(value):
    if value is None:
        return "n/a"
    return f"{value:+.1f}%"


def fmt_authority(authority, verified):
    """Tri-state: verified+revoked, verified+live, or unverified (never
    shown as revoked when it was not actually checked)."""
    if not verified:
        return "unknown (mint account not verified)"
    if authority:
        return f"LIVE — {authority}"
    return "revoked"


def build_report(identity, evidence, score, verdict, findings, reasons, sources):
    """Assemble the full report dict. `identity` holds name/symbol/coin id/
    mint/address; `evidence` holds the raw fetched numbers."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return {
        "generated_at": now,
        "token": identity,
        "evidence": evidence,
        "score": score,
        "verdict": verdict,
        "findings": findings,
        "reasons": reasons,
        "sources": sources,
    }


def render_text(report):
    t = report["token"]
    lines = []
    lines.append("=" * 64)
    lines.append(f"TOKEN DUE DILIGENCE — {t.get('name', '?')} ({t.get('symbol', '?')})")
    lines.append("=" * 64)
    lines.append(f"CoinGecko: {t.get('coingecko_url', 'n/a')}")
    lines.append(f"Solana mint: {t.get('mint_address', 'n/a')}")
    lines.append(f"Generated: {report['generated_at']}")
    lines.append("")
    ev = report["evidence"]
    lines.append("--- Key numbers ---")
    lines.append(f"Price:              {fmt_usd(ev.get('price_usd'))} USD")
    lines.append(f"Market cap:         {fmt_usd(ev.get('market_cap_usd'))}")
    lines.append(f"Fully diluted val:  {fmt_usd(ev.get('fdv_usd'))}")
    lines.append(f"24h volume:         {fmt_usd(ev.get('volume_24h_usd'))}")
    lines.append(f"24h change:         {fmt_pct(ev.get('change_24h'))}")
    lines.append(f"7d change:          {fmt_pct(ev.get('change_7d'))}")
    lines.append(f"30d change:         {fmt_pct(ev.get('change_30d'))}")
    lines.append(f"All-time high:      {fmt_usd(ev.get('ath_usd'))} "
                 f"({fmt_pct(-ev['drawdown_pct']) if ev.get('drawdown_pct') is not None else 'n/a'} from ATH)")
    lines.append(f"Circulating supply: "
                 f"{ev.get('circulating_supply') if ev.get('circulating_supply') is not None else 'n/a'}")
    lines.append(f"Mint authority:     "
                 f"{fmt_authority(ev.get('mint_authority'), ev.get('mint_verified'))}")
    lines.append(f"Freeze authority:   "
                 f"{fmt_authority(ev.get('freeze_authority'), ev.get('mint_verified'))}")
    lines.append(f"Top-10 holder share: "
                 f"{ev['top10_share'] * 100:.1f}%" if ev.get('top10_share') is not None
                 else "Top-10 holder share: unavailable (see findings)")
    lines.append("")
    lines.append(f"--- Verdict: {report['verdict']}  ({report['score']}/100) ---")
    for f in report["findings"]:
        mark = _STATUS_MARK.get(f["status"], "[?]")
        lines.append(f"{mark} {f['check']}: {f['points']}/{f['max']} — {f['detail']}")
    lines.append("")
    lines.append("Reasons:")
    for r in report["reasons"]:
        lines.append(f"  - {r}")
    lines.append("")
    lines.append("Sources (every number above traces to one of these):")
    for label, detail in report["sources"]:
        lines.append(f"  - {label}: {detail}")
    lines.append("")
    lines.append("Disclaimer: automated due diligence, not investment advice. "
                 "Verify before acting.")
    return "\n".join(lines)


def render_markdown(report):
    t = report["token"]
    lines = []
    lines.append(f"# Token Due Diligence — {t.get('name', '?')} ({t.get('symbol', '?')})")
    lines.append("")
    lines.append(f"**Verdict: {report['verdict']} ({report['score']}/100)**")
    lines.append("")
    lines.append(f"- CoinGecko: {t.get('coingecko_url', 'n/a')}")
    lines.append(f"- Solana mint: `{t.get('mint_address', 'n/a')}`")
    lines.append(f"- Generated: {report['generated_at']}")
    lines.append("")
    ev = report["evidence"]
    lines.append("## Key numbers")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    rows = [
        ("Price (USD)", fmt_usd(ev.get("price_usd"))),
        ("Market cap", fmt_usd(ev.get("market_cap_usd"))),
        ("Fully diluted valuation", fmt_usd(ev.get("fdv_usd"))),
        ("24h volume", fmt_usd(ev.get("volume_24h_usd"))),
        ("24h change", fmt_pct(ev.get("change_24h"))),
        ("7d change", fmt_pct(ev.get("change_7d"))),
        ("30d change", fmt_pct(ev.get("change_30d"))),
        ("All-time high", fmt_usd(ev.get("ath_usd"))),
        ("Drawdown from ATH",
         f"{ev['drawdown_pct']:.1f}%" if ev.get("drawdown_pct") is not None else "n/a"),
        ("Circulating supply",
         f"{ev['circulating_supply']:,.0f}" if ev.get("circulating_supply") is not None else "n/a"),
        ("Mint authority",
         fmt_authority(ev.get("mint_authority"), ev.get("mint_verified"))),
        ("Freeze authority",
         fmt_authority(ev.get("freeze_authority"), ev.get("mint_verified"))),
        ("Top-10 holder share",
         f"{ev['top10_share'] * 100:.1f}%" if ev.get("top10_share") is not None else "unavailable"),
    ]
    for k, v in rows:
        lines.append(f"| {k} | {v} |")
    lines.append("")
    lines.append("## Score breakdown")
    lines.append("")
    lines.append("| Check | Score | Detail |")
    lines.append("|---|---|---|")
    for f in report["findings"]:
        lines.append(f"| {f['check']} | {f['points']}/{f['max']} | {f['detail']} |")
    lines.append("")
    lines.append("## Reasons")
    lines.append("")
    for r in report["reasons"]:
        lines.append(f"- {r}")
    lines.append("")
    lines.append("## Sources")
    lines.append("")
    for label, detail in report["sources"]:
        lines.append(f"- **{label}**: {detail}")
    lines.append("")
    lines.append("*Automated due diligence, not investment advice. "
                 "Data: CoinGecko API. Onchain verification: Solana RPC.*")
    return "\n".join(lines)


def render_json(report):
    return json.dumps(report, indent=2, default=str)
