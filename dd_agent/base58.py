"""Minimal Base58 encode/decode (Bitcoin alphabet), stdlib only.

Solana addresses are base58-encoded 32-byte public keys. Python's standard
library has no base58, so this module implements it directly.
"""

_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_INDEX = {c: i for i, c in enumerate(_ALPHABET)}


def b58decode(s: str) -> bytes:
    """Decode a base58 string to bytes. Raises ValueError on bad characters."""
    n = 0
    for c in s:
        if c not in _INDEX:
            raise ValueError(f"invalid base58 character: {c!r}")
        n = n * 58 + _INDEX[c]
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = 0
    for c in s:
        if c == "1":
            pad += 1
        else:
            break
    return b"\x00" * pad + raw


def b58encode(b: bytes) -> str:
    """Encode bytes as a base58 string."""
    n = int.from_bytes(b, "big")
    out = ""
    while n > 0:
        n, r = divmod(n, 58)
        out = _ALPHABET[r] + out
    pad = 0
    for byte in b:
        if byte == 0:
            pad += 1
        else:
            break
    return "1" * pad + out


def is_valid_pubkey(s: str) -> bool:
    """True if `s` decodes to exactly 32 bytes (a Solana public key)."""
    try:
        return len(b58decode(s)) == 32
    except ValueError:
        return False
