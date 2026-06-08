"""
Unit tests for utility helpers.
"""

import pytest
from src.utils.helpers import slugify, mask_email, paginate_response, generate_etag


class TestSlugify:
    def test_basic_string(self):
        assert slugify("Hello World") == "hello-world"

    def test_special_characters(self):
        assert slugify("My Task (v2)!") == "my-task-v2"

    def test_multiple_spaces(self):
        assert slugify("  too   many   spaces  ") == "too-many-spaces"

    def test_unicode(self):
        assert slugify("café latte") == "caf-latte"

    def test_empty_string(self):
        assert slugify("") == ""


class TestMaskEmail:
    def test_normal_email(self):
        assert mask_email("john@example.com") == "j***@example.com"

    def test_single_char_local(self):
        assert mask_email("a@test.io") == "***@test.io"


class TestPaginateResponse:
    def test_has_more_true(self):
        result = paginate_response(items=[1, 2], total=10, skip=0, limit=2)
        assert result["has_more"] is True
        assert result["total"] == 10

    def test_has_more_false(self):
        result = paginate_response(items=[1], total=3, skip=2, limit=5)
        assert result["has_more"] is False


class TestGenerateEtag:
    def test_deterministic(self):
        data = {"a": 1, "b": 2}
        assert generate_etag(data) == generate_etag(data)

    def test_different_data(self):
        assert generate_etag({"a": 1}) != generate_etag({"a": 2})
