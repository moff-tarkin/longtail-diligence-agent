"""Solana public JSON-RPC client (stdlib only) + SPL Token Mint decoding.

RPC: https://api.mainnet-beta.solana.com (no key). Methods used:
  - getSlot
  - getAccountInfo (mint account, base64) -> mint/freeze authority, supply
  - getTokenSupply
  - getTokenLargestAccounts -> top-holder concentration

The public endpoint rate-limits some methods (notably
getTokenLargestAccounts, HTTP 429). Every call retries with exponential
backoff; if a method stays rate-limited, the caller gets None instead of a
fabricated value and the report says the check is unavailable.

SPL Token Mint account layout (82 bytes, TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA):
  bytes  0- 3  mint_authority option flag (u32, 0 = none / revoked)
  bytes  4-35  mint_authority pubkey (present only if flag == 1)
  bytes 36-43  supply (u64 little-endian, raw units)
  byte  44     decimals (u8)
  byte  45     is_initialized (u8)
  bytes 46-49  freeze_authority option flag (u32)
  bytes 50-81  freeze_authority pubkey (present only if flag == 1)
"""

import base64
import json
import time
import urllib.error
import urllib.request

from .base58 import b58decode, b58encode

RPC_URL = "https://api.mainnet-beta.solana.com"
TOKEN_PROGRAM_ID = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM_ID = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"

# Retry schedule (seconds) for rate-limited RPC calls. Kept short: the
# public endpoint rate-limits getTokenLargestAccounts persistently from
# shared IPs, so long backoffs only waste demo time — the caller reports
# the check as unavailable instead of guessing.
_RETRY_DELAYS = (1, 3)


class SolanaError(Exception):
    """Any failure talking to the Solana RPC."""


class RateLimitedError(SolanaError):
    """RPC kept returning 429 after all retries."""


class SolanaClient:
    def __init__(self, rpc_url=RPC_URL):
        self.rpc_url = rpc_url
        self._request_id = 0

    # -- low level -----------------------------------------------------
    def call(self, method, params=None):
        """One JSON-RPC call with retries on HTTP 429. Returns result or None
        for a JSON-RPC error object (the caller decides how to handle it)."""
        self._request_id += 1
        body = json.dumps({
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": method,
            "params": params or [],
        }).encode()
        last_error = None
        for attempt, delay in enumerate((0,) + _RETRY_DELAYS):
            if attempt:
                time.sleep(delay)
            req = urllib.request.Request(
                self.rpc_url, data=body,
                headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    payload = json.load(resp)
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    last_error = RateLimitedError(
                        f"{method} rate-limited (429) after retries")
                    continue
                raise SolanaError(f"HTTP {e.code} on {method}: "
                                  f"{e.read().decode('utf-8', 'replace')[:300]}")
            except urllib.error.URLError as e:
                raise SolanaError(f"network error on {method}: {e}")
            if "error" in payload:
                return (None, None), payload["error"]
            result = payload.get("result")
            slot = result.get("context", {}).get("slot") if isinstance(result, dict) else None
            return (result, slot), None
        raise last_error

    # -- high level ----------------------------------------------------
    def get_slot(self):
        (result, _), err = self.call("getSlot")
        if err:
            raise SolanaError(f"getSlot failed: {err}")
        return result

    def get_mint_info(self, mint_address):
        """Decode an SPL Token Mint account.

        Returns dict with mint_authority (base58 or None = revoked),
        freeze_authority (base58 or None), supply (raw int), decimals,
        owner, slot. Returns None if the account is not a token mint
        (wrong owner, too short, or missing account). Both the original
        Token program and Token-2022 are accepted; Token-2022 mints carry
        extensions after byte 82, so the first 82 bytes are decoded."""
        (result, slot), err = self.call(
            "getAccountInfo", [mint_address, {"encoding": "base64"}])
        if err or result is None:
            return None
        value = result.get("value")
        if not value or value.get("owner") not in (
                TOKEN_PROGRAM_ID, TOKEN_2022_PROGRAM_ID):
            return None
        data = value.get("data")
        if not data:
            return None
        raw = base64.b64decode(data[0])
        if len(raw) < 82:
            return None
        mint_flag = int.from_bytes(raw[0:4], "little")
        freeze_flag = int.from_bytes(raw[46:50], "little")
        return {
            "mint_authority": b58encode(raw[4:36]) if mint_flag else None,
            "freeze_authority": b58encode(raw[50:82]) if freeze_flag else None,
            "supply_raw": int.from_bytes(raw[36:44], "little"),
            "decimals": raw[44],
            "is_initialized": bool(raw[45]),
            "owner": value.get("owner"),
            "program": ("Token-2022" if value.get("owner") == TOKEN_2022_PROGRAM_ID
                        else "Token"),
            "lamports": value.get("lamports"),
            "slot": slot,
        }

    def get_token_supply(self, mint_address):
        (result, slot), err = self.call("getTokenSupply", [mint_address])
        if err or result is None:
            return None
        value = result.get("value", {})
        return {
            "amount": value.get("amount"),
            "decimals": value.get("decimals"),
            "ui_amount": value.get("uiAmount"),
            "slot": slot,
        }

    def get_largest_accounts(self, mint_address):
        """Top token holders. Returns (accounts, slot) or (None, None) when
        the RPC keeps rate-limiting the call — never a guessed value."""
        try:
            (result, slot), err = self.call("getTokenLargestAccounts",
                                            [mint_address])
        except RateLimitedError:
            return None, None
        if err or result is None:
            return None, None
        return result.get("value", []), slot

    def top_holder_share(self, mint_address, top_n=10):
        """Share of total supply held by the top N holders (0.0-1.0).

        Returns (share, accounts, slot) or (None, None, None) when the data
        could not be fetched. `accounts` is the raw largest-accounts list."""
        accounts, slot = self.get_largest_accounts(mint_address)
        if accounts is None:
            return None, None, None
        supply = self.get_token_supply(mint_address)
        if not supply or not supply.get("ui_amount"):
            return None, accounts, slot
        total = float(supply["ui_amount"])
        if total <= 0:
            return None, accounts, slot
        top = sum(float(a.get("uiAmount", 0) or 0) for a in accounts[:top_n])
        return top / total, accounts, slot


def is_mint_address(s):
    """True if `s` looks like a Solana mint address (base58, 32 bytes)."""
    try:
        return len(b58decode(s)) == 32
    except ValueError:
        return False
