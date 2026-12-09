from __future__ import annotations

import pytest

from mockapi.media import base_media_type, is_json, match_media_type


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("application/json", "application/json"),
        ("Application/JSON; charset=utf-8", "application/json"),
        ("", None),
        (None, None),
        ("; charset=utf-8", None),
    ],
)
def test_base_media_type(header: str | None, expected: str | None) -> None:
    assert base_media_type(header) == expected


@pytest.mark.parametrize(
    ("media_type", "expected"),
    [
        ("application/json", True),
        ("application/problem+json", True),
        ("application/json; charset=utf-8", True),
        ("text/plain", False),
        ("application/jsonl", False),
    ],
)
def test_is_json(media_type: str, expected: bool) -> None:
    assert is_json(media_type) is expected


@pytest.mark.parametrize(
    ("media_type", "declared", "expected"),
    [
        ("application/json", ["application/json"], "application/json"),
        (
            "application/json",
            ["application/json; charset=utf-8"],
            "application/json; charset=utf-8",
        ),
        ("image/png", ["image/*", "*/*"], "image/*"),
        ("text/csv", ["image/*", "*/*"], "*/*"),
        ("text/csv", ["application/json"], None),
    ],
)
def test_match_media_type(media_type: str, declared: list[str], expected: str | None) -> None:
    assert match_media_type(media_type, declared) == expected
