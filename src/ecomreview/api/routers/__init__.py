"""Modular API router registration helpers for EcomReview AI channels."""

from __future__ import annotations

import hashlib
import hmac


def sign_hmac_sha256(secret_plain: str, payload_bytes: bytes) -> str:
    """Compute hex-encoded HMAC-SHA256 webhook signature header."""
    digest = hmac.new(secret_plain.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


# CreBy: MenBoyBMN
