"""
Utility module demonstrating complex import patterns.
This is useful for testing how the analyzer handles various import styles.
"""

# Standard aliased imports
import os
import sys as system
import json as J

# Multi-name from imports
from os.path import join as j, exists as e, basename, dirname
from typing import Any, Dict, List, Optional, Tuple, Union
from collections import defaultdict, OrderedDict, Counter

# Aliased from imports
from datetime import datetime as dt, timedelta as td
from pathlib import Path as P
from functools import reduce as fold, partial as bind

# Relative imports (from within the package)
from . import helpers
from ..models import task as task_module
from ..models.types import TaskID, UserID, StatusLiteral

# Conditional import pattern
try:
    import orjson as _json_impl
    HAS_ORJSON = True
except ImportError:
    import json as _json_impl
    HAS_ORJSON = False

# Lazy import inside function (common pattern)


def get_redis_client():
    """Lazy import to avoid hard dependency on redis."""
    from redis import Redis  # noqa: import inside function
    return Redis()


# Re-export pattern
from src.utils.helpers import slugify, utc_now, paginate_response  # noqa: F401


# ─── Actual utility functions ───


def normalize_path(raw: str) -> P:
    """Normalize and resolve a filesystem path."""
    return P(raw).expanduser().resolve()


def safe_json_loads(data: str, fallback: Any = None) -> Any:
    """Parse JSON with fallback on error."""
    try:
        return _json_impl.loads(data)
    except (ValueError, TypeError):
        return fallback


def merge_dicts(*dicts: Dict[str, Any]) -> Dict[str, Any]:
    """Deep merge multiple dictionaries (last wins)."""
    result: Dict[str, Any] = {}
    for d in dicts:
        for key, value in d.items():
            if (
                key in result
                and isinstance(result[key], dict)
                and isinstance(value, dict)
            ):
                result[key] = merge_dicts(result[key], value)
            else:
                result[key] = value
    return result


def chunk_list(items: List[Any], size: int) -> List[List[Any]]:
    """Split a list into chunks of given size."""
    return [items[i : i + size] for i in range(0, len(items), size)]


def count_words(text: str) -> Counter:
    """Count word frequencies in text."""
    words = text.lower().split()
    return Counter(words)


# ─── Functions using aliased imports ───


def time_ago(timestamp: dt, now: Optional[dt] = None) -> str:
    """Human-readable time difference."""
    now = now or dt.utcnow()
    delta: td = now - timestamp

    if delta.days > 365:
        years = delta.days // 365
        return f"{years}y ago"
    elif delta.days > 30:
        months = delta.days // 30
        return f"{months}mo ago"
    elif delta.days > 0:
        return f"{delta.days}d ago"
    elif delta.seconds > 3600:
        hours = delta.seconds // 3600
        return f"{hours}h ago"
    elif delta.seconds > 60:
        minutes = delta.seconds // 60
        return f"{minutes}m ago"
    else:
        return "just now"


def build_filepath(*segments: str) -> str:
    """Join path segments using aliased os.path.join."""
    return j(*segments)
