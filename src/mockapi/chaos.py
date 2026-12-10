"""Chaos options: slow responses down, to test how clients cope."""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

from mockapi.fake import derive_seed

_LATENCY = re.compile(r"\s*(\d+(?:\.\d+)?)\s*(?:-\s*(\d+(?:\.\d+)?))?\s*(ms|s)?\s*")


def parse_latency(text: str) -> tuple[float, float]:
    """Parse ``100ms``, ``50-200ms`` or ``1-2s`` into a range of milliseconds."""
    match = _LATENCY.fullmatch(text)
    if match is None:
        raise ValueError(f"invalid latency {text!r}; use e.g. 100ms, 50-200ms or 1-2s")
    scale = 1000.0 if match.group(3) == "s" else 1.0
    low = float(match.group(1)) * scale
    high = float(match.group(2)) * scale if match.group(2) else low
    if high < low:
        raise ValueError(f"invalid latency {text!r}; the range must go from low to high")
    return low, high


@dataclass
class Chaos:
    """Seeded misbehaviour. The same seed gives the same sequence of delays."""

    latency_ms: tuple[float, float] = (0.0, 0.0)
    seed: int = 0
    _rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(derive_seed(self.seed, "chaos"))

    def delay_seconds(self) -> float:
        low, high = self.latency_ms
        if high <= 0:
            return 0.0
        return self._rng.uniform(low, high) / 1000

    def describe(self) -> list[str]:
        low, high = self.latency_ms
        if high <= 0:
            return []
        span = f"{low:g}ms" if low == high else f"{low:g}-{high:g}ms"
        return [f"latency {span}"]
