"""Helpers for media types such as ``application/json; charset=utf-8``."""

from __future__ import annotations

from collections.abc import Iterable


def base_media_type(value: str | None) -> str | None:
    """The media type without parameters, lower-cased; None if there is none."""
    if not value:
        return None
    base = value.split(";", 1)[0].strip().lower()
    return base or None


def is_json(media_type: str) -> bool:
    base = base_media_type(media_type) or ""
    return base == "application/json" or base.endswith("+json")


def match_media_type(media_type: str, declared: Iterable[str]) -> str | None:
    """Find the declared key covering ``media_type``: exact, then ``type/*``, then ``*/*``."""
    by_base = {base_media_type(key): key for key in declared}
    major = media_type.split("/", 1)[0]
    for candidate in (media_type, f"{major}/*", "*/*"):
        if candidate in by_base:
            return by_base[candidate]
    return None
