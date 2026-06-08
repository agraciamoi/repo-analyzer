"""
Shared helper utilities.
"""

import re
import hashlib
from datetime import datetime, timezone
from typing import Any, Dict, Optional


def slugify(text: str) -> str:
    """Convert text to URL-friendly slug."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_-]+", "-", text)
    return text.strip("-")


def utc_now() -> datetime:
    """Return current UTC datetime (timezone-aware)."""
    return datetime.now(timezone.utc)


def generate_etag(data: Dict[str, Any]) -> str:
    """Generate ETag from dictionary data."""
    raw = str(sorted(data.items())).encode()
    return hashlib.md5(raw).hexdigest()


def paginate_response(
    items: list,
    total: int,
    skip: int,
    limit: int,
) -> Dict[str, Any]:
    """Wrap a list response with pagination metadata."""
    return {
        "items": items,
        "total": total,
        "skip": skip,
        "limit": limit,
        "has_more": (skip + limit) < total,
    }


def mask_email(email: str) -> str:
    """Mask email for logging: j***@example.com"""
    local, domain = email.split("@")
    masked = local[0] + "***" if len(local) > 1 else "***"
    return f"{masked}@{domain}"


# DEPRECATED: Use `utc_now()` instead
def get_timestamp() -> str:
    """Return ISO timestamp string."""
    return datetime.utcnow().isoformat() + "Z"
