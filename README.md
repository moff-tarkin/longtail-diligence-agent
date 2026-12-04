# Long Tail Diligence Agent

A token due-diligence agent for Solana. Give it a ticker or a Solana mint
address and it gathers live market data, verifies the token onchain, and
returns a scored verdict — **PASS / CAUTION / AVOID** — with a source for
every number.

Built in December 2026 for the [CoinGecko API × Superteam "Long Tail"
hackathon](https://superteam.fun/earn/hackathon/long-tail) (AI Agents track).
Original code, written for this hackathon — not a re-skin of any starter or
Builder Kit recipe.

## What it does

```
$ python3 -m dd_agent BONK

TOKEN DUE DILIGENCE — Bonk (BONK)
Price:              $0.00000219 USD
Market cap:         $192.70M
24h volume:         $27.18M
Mint authority:     revoked
Freeze authority:   revoked
--- Verdict: PASS  (75/100) ---
[+] Market size & trading activity: 20/20 — market cap $192,697,634; ...
[+] Mint authority: 20/20 — Mint authority revoked — supply cannot be inflated.
...
```

Two real runs (2026-12-02, live data):

| Token | Verdict | Score | Why |
|---|---|---|---|
| BONK | PASS | 75/100 | $192.7M mcap, $27.2M 24h volume, mint + freeze revoked |
| BERN (BonkEarn) | CAUTION | 57/100 | $756k mcap, $1.2k 24h volume (0.2% of mcap), 98% below ATH |

## Screenshots

Real terminal output from live runs on 2026-12-04 (no key set, so the two
key-gated checks show as unavailable rather than guessed):

![BONK run — PASS 75/100](assets/screenshot-bonk.png)

![BERN run — CAUTION 57/100](assets/screenshot-bern.png)

## Install

None. Python 3.10+ standard library only — no pip packages.

```bash
git clone <repo-url>
cd longtail-diligence-agent
python3 -m dd_agent --help
```

## Usage

```bash
# By ticker
python3 -m dd_agent BONK

# By Solana mint address (same result, skips the ticker search)
python3 -m dd_agent DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263

# Machine-readable output
python3 -m dd_agent BONK --json

# Also write a Markdown report
python3 -m dd_agent BONK --save report.md

# With a CoinGecko API key (unlocks the onchain pool checks)
COINGECKO_API_KEY=<your-key> python3 -m dd_agent BONK
```

A run takes about 10 seconds. If a check cannot be verified live, the
report says so instead of inventing a number.

## How the verdict is scored

Score 0–100 across six checks. **PASS ≥ 70, CAUTION 40–69, AVOID < 40.**
A check that cannot be verified scores neutral (half its points) and is
listed as unavailable.

| Check | Max | What counts |
|---|---|---|
| Market size & trading activity | 20 | Market cap ($100M+ = full marks) and 24h volume as % of market cap (10%+ = full marks) |
| Holder concentration (top 10) | 20 | Top-10 holders' share of supply: ≤20% = 20 pts, ≤35% = 14, ≤50% = 7, >50% = 0 |
| Mint authority | 20 | Revoked = 20. Live = 0 — new tokens can be minted at will |
| Freeze authority | 10 | Revoked = 10. Live = 3 — accounts can be frozen |
| Price trend & volatility | 20 | 30d/7d changes, drawdown from all-time high, 7d daily-return volatility |
| Pool liquidity (onchain) | 10 | Total pool liquidity: $1M+ = 10, $100k+ = 6, $10k+ = 3 |

**Hard rule:** a live mint authority caps the verdict at CAUTION, however
good everything else looks — the supply can be inflated at will.

All thresholds live in `dd_agent/verdict.py` with comments, so a judge can
read exactly how any score was produced.

## How CoinGecko API is used

Every market number comes from the CoinGecko API (api.coingecko.com).
Endpoints, verified live against
[docs.coingecko.com](https://docs.coingecko.com/reference/introduction)
on 2026-12-02:

| Endpoint | Feeds |
|---|---|
| `GET /api/v3/search?query=...` | Ticker → CoinGecko coin id |
| `GET /api/v3/coins/{id}` | Price, market cap, FDV, 24h volume, 24h/7d/30d changes, ATH, supply, Solana mint address |
| `GET /api/v3/coins/solana/contract/{address}` | Coin data when the input is a mint address |
| `GET /api/v3/coins/{id}/market_chart?vs_currency=usd&days=7` | 7-day daily prices → realised volatility |
| `GET /api/v3/onchain/networks/solana/tokens/{address}` | Total pool reserve (`total_reserve_in_usd`) — **API key required** |
| `GET /api/v3/onchain/networks/solana/tokens/{address}/pools` | Per-pool liquidity (`reserve_in_usd`) and pool age (`pool_created_at`) — **API key required** |
| `GET /api/v3/onchain/networks/solana/tokens/{address}/top_holders?holders=10` | Top-10 holder shares (`percentage`) — **API key required, Analyst plan and above**; used as the fallback when Solana RPC rate-limits `getTokenLargestAccounts`. The `/holders` path does not exist (404) — `top_holders` is the real endpoint. |

No key is needed for the first four endpoints. The three onchain endpoints
return HTTP 401 without a key — the agent reports the pool-liquidity check
as unavailable in that case and scores it neutral, rather than guessing.

With a key, set `COINGECKO_API_KEY` (see `.env.example`). Demo keys use
`api.coingecko.com` with the `x-cg-demo-api-key` header; paid keys
(including the hackathon Analyst key) use `pro-api.coingecko.com` with
`x-cg-pro-api-key`. Set `COINGECKO_API_KEY_TYPE=pro|demo` to force one, or
leave it unset to auto-detect.

Verified live with the hackathon Analyst key on 2026-12-04: BONK's
`top_holders` returns a 40.6% top-10 share (7/20 on the holders check) and
`total_reserve_in_usd` is $1,394,637 (10/10 on pool liquidity), lifting BONK
from 75/100 to **77/100 — still PASS**. Without a key the same run scores
75/100 with both checks neutral.

## Solana integration

Onchain verification runs directly against the Solana public JSON-RPC
(`https://api.mainnet-beta.solana.com`, no key), independent of CoinGecko:

- **`getAccountInfo`** on the mint — decodes the SPL Token Mint account
  (82-byte layout, both the original Token program and Token-2022) to read
  the mint authority, freeze authority, supply and decimals. Revoked
  authorities are the strongest single safety signal in the report.
- **`getTokenSupply`** — cross-checks the onchain supply against
  CoinGecko's circulating supply.
- **`getTokenLargestAccounts`** — top-holder concentration (top-10 share).

Known limitation: the public RPC rate-limits `getTokenLargestAccounts`
heavily from shared IPs — during testing it returned HTTP 429 on every
attempt even with backoff. When that happens the agent falls back to
CoinGecko's `top_holders` endpoint (API key required; implemented
2026-12-04, verified live with the Analyst key — BONK top-10 share 40.6%).
Only if both sources fail does it report holder concentration as unavailable
(neutral score) instead of inventing a number.

## Project layout

```
dd_agent/
  __main__.py    CLI: resolve token, gather evidence, print report
  coingecko.py   CoinGecko API client (key routing, 429 handling)
  solana.py      Solana RPC client + SPL Mint decoding
  base58.py      Minimal base58 encode/decode (stdlib has none)
  verdict.py     Rule-based scoring (all thresholds documented)
  report.py      Text / Markdown / JSON rendering with sources
tests/
  test_end_to_end.py   Live tests: BONK (PASS), BERN (CAUTION),
                       mint-address input, --save, verdict rules
```

## Tests

```bash
python3 tests/test_end_to_end.py          # live runs (~45s)
python3 tests/test_end_to_end.py --quick  # rules + --help only, no network
```

## Attribution

Market data: [CoinGecko API](https://www.coingecko.com/en/api) — prices,
market caps, volumes, charts and onchain data are attributed to CoinGecko
wherever shown, and every report lists the exact endpoint each number came
from. Onchain verification: Solana public RPC.

*Automated due diligence, not investment advice.*
