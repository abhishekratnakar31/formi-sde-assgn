"""PII protection utilities: keyed HMAC-SHA256 for matching and phone masking."""
from __future__ import annotations

import hashlib
import hmac


def hash_phone(canonical_phone: str, secret: bytes) -> str:
    """Compute a deterministic keyed HMAC-SHA256 hex digest for a canonical +91XXXXXXXXXX phone."""
    return hmac.new(secret, canonical_phone.encode("utf-8"), hashlib.sha256).hexdigest()


def mask_phone(canonical_phone: str) -> str:
    """Mask a canonical +91XXXXXXXXXX phone as +91******XXXX."""
    return f"+91******{canonical_phone[-4:]}"

