"""Minimal token check helper representing a security-sensitive module (Tier 3)."""

from __future__ import annotations

import hmac


def verify_api_key(provided: str, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))
