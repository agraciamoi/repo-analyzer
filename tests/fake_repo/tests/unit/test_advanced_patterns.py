"""
Tests demonstrating complex pytest patterns:
parametrize, fixtures, marks, conftest-level fixtures.
"""

import pytest
from datetime import datetime, timedelta

from src.utils.helpers import slugify, mask_email, paginate_response
from src.utils.imports_showcase import time_ago, chunk_list, merge_dicts, safe_json_loads


# ─── Parametrized tests ───


@pytest.mark.parametrize(
    "input_text, expected",
    [
        ("Hello World", "hello-world"),
        ("My Task (v2)!", "my-task-v2"),
        ("  spaces  ", "spaces"),
        ("UPPER CASE", "upper-case"),
        ("already-slug", "already-slug"),
        ("123 numbers", "123-numbers"),
        ("a/b/c", "abc"),
        ("", ""),
    ],
    ids=[
        "basic", "special_chars", "whitespace", "uppercase",
        "already_slug", "numbers", "slashes", "empty",
    ],
)
def test_slugify_parametrized(input_text: str, expected: str):
    assert slugify(input_text) == expected


@pytest.mark.parametrize(
    "items, size, expected_chunks",
    [
        ([1, 2, 3, 4, 5], 2, [[1, 2], [3, 4], [5]]),
        ([1, 2, 3], 3, [[1, 2, 3]]),
        ([1, 2, 3], 5, [[1, 2, 3]]),
        ([], 3, []),
        ([1], 1, [[1]]),
    ],
)
def test_chunk_list(items, size, expected_chunks):
    assert chunk_list(items, size) == expected_chunks


# ─── Fixtures with scope ───


@pytest.fixture(scope="module")
def sample_timestamps():
    """Reusable timestamp pairs for time_ago tests."""
    now = datetime(2024, 6, 15, 12, 0, 0)
    return {
        "just_now": (now - timedelta(seconds=5), now),
        "minutes_ago": (now - timedelta(minutes=30), now),
        "hours_ago": (now - timedelta(hours=3), now),
        "days_ago": (now - timedelta(days=5), now),
        "months_ago": (now - timedelta(days=90), now),
        "years_ago": (now - timedelta(days=400), now),
    }


class TestTimeAgo:
    def test_just_now(self, sample_timestamps):
        ts, now = sample_timestamps["just_now"]
        assert time_ago(ts, now) == "just now"

    def test_minutes(self, sample_timestamps):
        ts, now = sample_timestamps["minutes_ago"]
        assert "m ago" in time_ago(ts, now)

    def test_hours(self, sample_timestamps):
        ts, now = sample_timestamps["hours_ago"]
        assert "h ago" in time_ago(ts, now)

    def test_days(self, sample_timestamps):
        ts, now = sample_timestamps["days_ago"]
        assert "d ago" in time_ago(ts, now)

    def test_months(self, sample_timestamps):
        ts, now = sample_timestamps["months_ago"]
        assert "mo ago" in time_ago(ts, now)

    def test_years(self, sample_timestamps):
        ts, now = sample_timestamps["years_ago"]
        assert "y ago" in time_ago(ts, now)


# ─── Merge dicts ───


class TestMergeDicts:
    def test_simple_merge(self):
        assert merge_dicts({"a": 1}, {"b": 2}) == {"a": 1, "b": 2}

    def test_override(self):
        assert merge_dicts({"a": 1}, {"a": 2}) == {"a": 2}

    def test_deep_merge(self):
        result = merge_dicts(
            {"db": {"host": "localhost", "port": 5432}},
            {"db": {"port": 3306, "name": "test"}},
        )
        assert result == {"db": {"host": "localhost", "port": 3306, "name": "test"}}

    def test_empty(self):
        assert merge_dicts() == {}

    def test_three_dicts(self):
        result = merge_dicts({"a": 1}, {"b": 2}, {"c": 3})
        assert result == {"a": 1, "b": 2, "c": 3}


# ─── JSON parsing ───


@pytest.mark.parametrize(
    "raw, fallback, expected",
    [
        ('{"a": 1}', None, {"a": 1}),
        ("invalid", "default", "default"),
        ("null", None, None),
        ("[1,2,3]", None, [1, 2, 3]),
        ("", {}, {}),
    ],
)
def test_safe_json_loads(raw, fallback, expected):
    assert safe_json_loads(raw, fallback) == expected


# ─── Marked tests ───


@pytest.mark.slow
def test_large_pagination():
    """Simulate paginating a large dataset."""
    items = list(range(10_000))
    result = paginate_response(items[:50], total=10_000, skip=0, limit=50)
    assert result["has_more"] is True
    assert result["total"] == 10_000


@pytest.mark.slow
@pytest.mark.integration
def test_end_to_end_slug_pipeline():
    """Full pipeline: create slug, verify uniqueness, generate URL."""
    titles = [
        "My First Task",
        "My First Task",
        "Another Task!",
        "  Edge   Case  ",
    ]
    slugs = [slugify(t) for t in titles]
    assert slugs[0] == slugs[1]  # Same input → same slug
    assert len(set(slugs)) == 3  # 3 unique slugs from 4 inputs
