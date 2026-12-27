"""Identity helpers for WiZ devices discovered with different MAC formats."""

import re


def hardware_mac(mac: str | None) -> str | None:
    """Only a complete hardware address can opt a lamp into a color profile."""
    value = mac_identity(mac)
    if value in ("000000000000", "ffffffffffff") or not re.fullmatch(r"[0-9a-f]{12}", value or ""):
        return None
    return value


def mac_identity(mac: str | None) -> str | None:
    """Compare valid MAC addresses independent of case and separators."""
    if not isinstance(mac, str) or not mac.strip():
        return None
    value = mac.strip().lower()
    compact = value.replace(":", "").replace("-", "").replace(".", "")
    if len(compact) == 12 and all(c in "0123456789abcdef" for c in compact):
        return compact
    return value
