from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from mockapi.chaos import Chaos, parse_latency
from mockapi.server import RequestRecord, create_app
from mockapi.spec import Spec


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("100ms", (100.0, 100.0)),
        ("100", (100.0, 100.0)),
        ("50-200ms", (50.0, 200.0)),
        (" 50 - 200 ms ", (50.0, 200.0)),
        ("1-2s", (1000.0, 2000.0)),
        ("0.5s", (500.0, 500.0)),
    ],
)
def test_parse_latency(text: str, expected: tuple[float, float]) -> None:
    assert parse_latency(text) == expected


@pytest.mark.parametrize("text", ["", "fast", "200-50ms", "-5ms", "10m"])
def test_parse_latency_rejects_nonsense(text: str) -> None:
    with pytest.raises(ValueError, match="invalid latency"):
        parse_latency(text)


def test_delays_stay_in_range_and_repeat_with_the_seed() -> None:
    first, second = Chaos(latency_ms=(50, 200), seed=1), Chaos(latency_ms=(50, 200), seed=1)
    delays = [first.delay_seconds() for _ in range(100)]
    assert delays == [second.delay_seconds() for _ in range(100)]
    assert all(0.05 <= d <= 0.2 for d in delays)
    assert len(set(delays)) > 1


def test_no_latency_means_no_delay() -> None:
    assert Chaos().delay_seconds() == 0.0
    assert Chaos().describe() == []


def test_describe() -> None:
    assert Chaos(latency_ms=(50, 200)).describe() == ["latency 50-200ms"]
    assert Chaos(latency_ms=(100, 100)).describe() == ["latency 100ms"]


def test_server_delays_responses(spec: Spec) -> None:
    records: list[RequestRecord] = []
    app = create_app(spec, chaos=Chaos(latency_ms=(30, 30)), logger=records.append)
    TestClient(app).get("/pets/1")
    assert records[0].duration_ms >= 30
