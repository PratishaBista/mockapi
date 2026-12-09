"""Deterministic fake data generated from JSON Schemas.

The same schema and seed always produce the same value, on every machine and
Python version, so mock responses are stable across restarts and in snapshot tests.
"""

from __future__ import annotations

import base64
import hashlib
import math
import random
import uuid
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

Resolver = Callable[[Any], Any]

DEFAULT_MAX_DEPTH = 5
_HARD_DEPTH_LIMIT_EXTRA = 3
_EPOCH = datetime(2024, 1, 1, tzinfo=UTC)
WORDS = (
    "amber", "atlas", "birch", "breeze", "cedar", "cobalt", "comet", "coral",
    "delta", "ember", "fable", "fern", "harbor", "indigo", "juniper", "lumen",
    "maple", "meadow", "nova", "onyx", "orbit", "pebble", "quartz", "river",
    "saffron", "sierra", "spruce", "tidal", "velvet", "willow", "zephyr", "zinc",
)  # fmt: skip


def derive_seed(base: int, *parts: str) -> int:
    """Combine a base seed with request details into a stable 64-bit seed.

    Uses SHA-256 rather than ``hash()``, which is randomised per process.
    """
    digest = hashlib.sha256("\x1f".join((str(base), *parts)).encode()).digest()
    return int.from_bytes(digest[:8], "big")


class FakeGenerator:
    def __init__(self, resolve: Resolver, seed: int, *, max_depth: int = DEFAULT_MAX_DEPTH) -> None:
        self._resolve = resolve
        self._rng = random.Random(seed)
        self._max_depth = max_depth

    def generate(self, schema: Any) -> Any:
        return self._value(schema, 0)

    def _value(self, schema: Any, depth: int) -> Any:
        if depth > self._max_depth + _HARD_DEPTH_LIMIT_EXTRA:
            return None  # A recursive schema with required self-references.
        schema = self._resolve(schema)
        if not isinstance(schema, dict):
            return None
        if "allOf" in schema:
            schema = self._merge_all_of(schema)

        if "const" in schema:
            return deepcopy(schema["const"])
        if "example" in schema:
            return deepcopy(schema["example"])
        examples = schema.get("examples")
        if isinstance(examples, list) and examples:
            return deepcopy(self._rng.choice(examples))
        enum = schema.get("enum")
        if isinstance(enum, list) and enum:
            return deepcopy(self._rng.choice(enum))
        if "default" in schema:
            return deepcopy(schema["default"])
        for key in ("oneOf", "anyOf"):
            options = schema.get(key)
            if isinstance(options, list) and options:
                return self._value(self._rng.choice(options), depth + 1)

        kind = _schema_type(schema)
        if kind == "object":
            return self._object(schema, depth)
        if kind == "array":
            return self._array(schema, depth)
        if kind == "integer":
            return self._integer(schema)
        if kind == "number":
            return self._number(schema)
        if kind == "boolean":
            return self._rng.random() < 0.5
        if kind == "null":
            return None
        return self._string(schema)

    def _merge_all_of(self, schema: dict[str, Any]) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        properties: dict[str, Any] = {}
        required: list[str] = []
        for raw_part in [*schema["allOf"], {k: v for k, v in schema.items() if k != "allOf"}]:
            part = self._resolve(raw_part)
            if not isinstance(part, dict):
                continue
            if "allOf" in part:
                part = self._merge_all_of(part)
            properties.update(part.get("properties") or {})
            required.extend(r for r in part.get("required") or [] if r not in required)
            for key, value in part.items():
                if key not in ("properties", "required"):
                    merged[key] = value
        if properties:
            merged["properties"] = properties
            merged.setdefault("type", "object")
        if required:
            merged["required"] = required
        return merged

    def _object(self, schema: dict[str, Any], depth: int) -> dict[str, Any]:
        properties = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        shallow = depth >= self._max_depth
        result: dict[str, Any] = {}
        for name, raw_sub in properties.items():
            if shallow and name not in required:
                continue
            sub = self._resolve(raw_sub)
            if isinstance(sub, dict) and sub.get("writeOnly"):
                continue  # writeOnly fields never appear in responses.
            result[name] = self._value(sub, depth + 1)
        extra = schema.get("additionalProperties")
        if not properties and isinstance(extra, dict) and not shallow:
            for _ in range(self._rng.randint(1, 3)):
                result[self._rng.choice(WORDS)] = self._value(extra, depth + 1)
        return result

    def _array(self, schema: dict[str, Any], depth: int) -> list[Any]:
        min_items = int(schema.get("minItems", 0))
        max_items = schema.get("maxItems")
        if depth >= self._max_depth:
            count = min_items
        else:
            upper = int(max_items) if max_items is not None else max(min_items, 3)
            lower = min(max(min_items, 1), upper)
            count = self._rng.randint(lower, max(lower, upper))
        items = schema.get("items", {})
        return [self._value(items, depth + 1) for _ in range(count)]

    def _integer(self, schema: dict[str, Any]) -> int:
        lo_f, hi_f = _bounds(schema, step=1)
        lo, hi = math.ceil(lo_f), math.floor(hi_f)
        hi = max(lo, hi)
        multiple = schema.get("multipleOf")
        if isinstance(multiple, int) and multiple > 0:
            first, last = -(-lo // multiple), hi // multiple
            if first <= last:
                return self._rng.randint(first, last) * multiple
        return self._rng.randint(lo, hi)

    def _number(self, schema: dict[str, Any]) -> float:
        lo, hi = _bounds(schema, step=0.01)
        return min(max(round(self._rng.uniform(lo, hi), 2), lo), hi)

    def _string(self, schema: dict[str, Any]) -> str:
        formatted = self._formatted_string(schema.get("format"))
        if formatted is not None:
            return formatted
        text = " ".join(self._rng.choice(WORDS) for _ in range(self._rng.randint(1, 3)))
        return self._fit_length(text, schema)

    def _formatted_string(self, fmt: Any) -> str | None:
        rng = self._rng
        if fmt == "date-time":
            moment = _EPOCH + timedelta(seconds=rng.randrange(365 * 24 * 3600))
            return moment.isoformat().replace("+00:00", "Z")
        if fmt == "date":
            return (_EPOCH + timedelta(days=rng.randrange(365))).date().isoformat()
        if fmt == "time":
            seconds = rng.randrange(24 * 3600)
            return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"
        if fmt == "email":
            return f"{rng.choice(WORDS)}.{rng.choice(WORDS)}@example.com"
        if fmt == "uuid":
            return str(uuid.UUID(int=rng.getrandbits(128), version=4))
        if fmt in ("uri", "url"):
            return f"https://example.com/{rng.choice(WORDS)}/{rng.randint(1, 999)}"
        if fmt == "hostname":
            return f"{rng.choice(WORDS)}.example.com"
        if fmt == "ipv4":
            return f"192.0.2.{rng.randint(1, 254)}"  # RFC 5737 documentation range.
        if fmt == "ipv6":
            return f"2001:db8::{rng.randrange(0x10000):x}"  # RFC 3849 documentation range.
        if fmt == "byte":
            return base64.b64encode(rng.randbytes(12)).decode()
        return None

    def _fit_length(self, text: str, schema: dict[str, Any]) -> str:
        min_len = int(schema.get("minLength", 0))
        max_len = schema.get("maxLength")
        while len(text) < min_len:
            text += " " + self._rng.choice(WORDS)
        if max_len is not None and len(text) > int(max_len):
            text = text[: int(max_len)]
            if len(text.rstrip()) >= min_len:
                text = text.rstrip()
        return text


def _schema_type(schema: dict[str, Any]) -> str:
    kind = schema.get("type")
    if isinstance(kind, list):  # OpenAPI 3.1: type: [string, "null"]
        non_null = [k for k in kind if k != "null"]
        kind = non_null[0] if non_null else "null"
    if isinstance(kind, str):
        return kind
    if "properties" in schema or "additionalProperties" in schema:
        return "object"
    if "items" in schema:
        return "array"
    return "string"


def _bounds(schema: dict[str, Any], *, step: float) -> tuple[float, float]:
    """Numeric bounds, honouring OpenAPI 3.0 (boolean) and 3.1 (numeric) exclusivity."""
    lo: float | None = schema.get("minimum")
    hi: float | None = schema.get("maximum")
    ex_lo, ex_hi = schema.get("exclusiveMinimum"), schema.get("exclusiveMaximum")
    if isinstance(ex_lo, bool):
        if ex_lo and lo is not None:
            lo += step
    elif isinstance(ex_lo, int | float):
        lo = ex_lo + step if lo is None else max(lo, ex_lo + step)
    if isinstance(ex_hi, bool):
        if ex_hi and hi is not None:
            hi -= step
    elif isinstance(ex_hi, int | float):
        hi = ex_hi - step if hi is None else min(hi, ex_hi - step)

    if lo is None and hi is None:
        return 1, 1000
    if lo is None:
        assert hi is not None
        return hi - 1000, hi
    if hi is None:
        return lo, lo + 1000
    return lo, max(lo, hi)
