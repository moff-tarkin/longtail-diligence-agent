"""End-to-end tests for the due-diligence agent.

Runs the real CLI against LIVE data (CoinGecko API + Solana RPC) and asserts
the reports contain real numbers, not placeholders. No mocks: a failure here
means a real endpoint or the real scoring broke.

Usage:
    python3 tests/test_end_to_end.py
    python3 tests/test_end_to_end.py --quick   (skip the slow live runs)

Tokens used (verified live 2026-12-02):
  - BONK (DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263): large, liquid,
    authorities revoked -> expected PASS.
  - BERN / BonkEarn (CKfatsPMUf8SkiURsDXs7eK6GWb4Jsd6UDbs7twMCWxo):
    small (~$750k mcap), Token-2022 mint, authorities revoked -> CAUTION.
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BONK_MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"


def run_cli(*args):
    proc = subprocess.run(
        [sys.executable, "-m", "dd_agent", *args],
        cwd=ROOT, capture_output=True, text=True, timeout=180)
    return proc


def test_help():
    proc = run_cli("--help")
    assert proc.returncode == 0, proc.stderr
    assert "ticker" in proc.stdout.lower()
    print("ok --help")


def test_bonk_pass():
    proc = run_cli("BONK", "--json")
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "PASS", report
    assert report["score"] >= 70
    ev = report["evidence"]
    assert ev["price_usd"] and ev["price_usd"] > 0
    assert ev["market_cap_usd"] and ev["market_cap_usd"] > 100_000_000
    assert ev["mint_verified"] is True
    assert ev["mint_authority"] is None  # revoked
    assert ev["freeze_authority"] is None  # revoked
    assert report["token"]["mint_address"] == BONK_MINT
    assert any("CoinGecko" in label or "CoinGecko" in detail
               for label, detail in report["sources"])
    print(f"ok BONK -> {report['verdict']} {report['score']}/100, "
          f"mcap ${ev['market_cap_usd']:,.0f}")


def test_bern_caution():
    proc = run_cli("BERN", "--json")
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "CAUTION", report
    assert report["score"] < 70
    ev = report["evidence"]
    assert ev["market_cap_usd"] and ev["market_cap_usd"] < 1_000_000
    assert ev["mint_verified"] is True
    assert ev["mint_authority"] is None  # revoked (Token-2022 mint)
    print(f"ok BERN -> {report['verdict']} {report['score']}/100, "
          f"mcap ${ev['market_cap_usd']:,.0f}")


def test_mint_address_input():
    proc = run_cli(BONK_MINT, "--json")
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "PASS"
    assert report["token"]["mint_address"] == BONK_MINT
    print("ok mint-address input resolves to the same BONK report")


def test_save_markdown(tmp_path):
    out = tmp_path / "bonk-report.md"
    proc = run_cli("BONK", "--save", str(out))
    assert proc.returncode == 0, proc.stderr
    text = out.read_text()
    assert "# Token Due Diligence" in text
    assert "Verdict: PASS" in text
    assert "CoinGecko" in text
    print("ok --save writes a Markdown report")


def test_verdict_rules():
    """Unit checks on the scoring rules (no network)."""
    sys.path.insert(0, str(ROOT))
    from dd_agent.verdict import evaluate

    base = {
        "market_data": {"market_cap": {"usd": 200_000_000},
                        "total_volume": {"usd": 30_000_000}},
        "top10_share": 0.10,
        "mint_info": {"mint_authority": None, "freeze_authority": None},
        "changes": {"7d": 5.0, "30d": 10.0},
        "volatility_pct": 3.0,
        "drawdown_pct": 40.0,
        "pools": [{"attributes": {"reserve_in_usd": "5000000",
                                  "pool_created_at": "2024-01-01T00:00:00Z"}}],
    }
    pass_score, verdict, _, _ = evaluate(dict(base))
    assert verdict == "PASS" and pass_score >= 70, (verdict, pass_score)

    # Live mint authority caps the verdict at CAUTION even with a perfect
    # everything else.
    live_mint = dict(base, mint_info={"mint_authority": "SomeAuthority11111111111111111111111111",
                                      "freeze_authority": None})
    cap_score, verdict, _, _ = evaluate(live_mint)
    assert verdict == "CAUTION", (verdict, cap_score)

    # Terrible on every axis -> AVOID.
    terrible = {
        "market_data": {"market_cap": {"usd": 50_000},
                        "total_volume": {"usd": 100}},
        "top10_share": 0.85,
        "mint_info": {"mint_authority": "SomeAuthority11111111111111111111111111",
                      "freeze_authority": "SomeAuthority11111111111111111111111111"},
        "changes": {"7d": -60.0, "30d": -90.0},
        "volatility_pct": 25.0,
        "drawdown_pct": 99.0,
        "pools": [],
    }
    avoid_score, verdict, _, _ = evaluate(terrible)
    assert verdict == "AVOID" and avoid_score < 40, (verdict, avoid_score)
    print(f"ok verdict rules (clean PASS {pass_score}, live-mint capped "
          f"at CAUTION {cap_score}, terrible AVOID {avoid_score})")


def main():
    import tempfile
    quick = "--quick" in sys.argv
    test_help()
    test_verdict_rules()
    if quick:
        print("quick mode: skipped live runs")
        return 0
    test_bonk_pass()
    test_bern_caution()
    test_mint_address_input()
    with tempfile.TemporaryDirectory() as tmp:
        test_save_markdown(Path(tmp))
    print("\nALL END-TO-END TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
