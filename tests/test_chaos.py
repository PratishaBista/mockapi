from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from mockapi.chaos import Chaos, parse_latency
from mockapi.server import RequestRecord, create_app
from mockapi.spec import Spec
from mockapi.stateful import StatefulApi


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
    # A sleep may end up to one timer tick early (about 15.6 ms on Windows).
    assert records[0].duration_ms >= 30 - 16


def test_error_rate_must_be_a_share() -> None:
    with pytest.raises(ValueError, match="between 0 and 1"):
        Chaos(error_rate=1.5)


def test_failures_follow_the_rate_and_the_seed() -> None:
    runs = [Chaos(error_rate=0.25, seed=9) for _ in range(2)]
    outcomes = [[chaos.should_fail() for _ in range(1000)] for chaos in runs]
    assert outcomes[0] == outcomes[1]
    assert 200 < sum(outcomes[0]) < 300


def test_no_error_rate_leaves_the_delays_unchanged() -> None:
    plain, both = Chaos(latency_ms=(1, 100), seed=2), Chaos(latency_ms=(1, 100), seed=2)
    assert not both.should_fail()
    assert plain.delay_seconds() == both.delay_seconds()


def test_failure_status_prefers_declared_5xx() -> None:
    chaos = Chaos(error_rate=1.0)
    assert {chaos.failure_status({"200": {}, "503": {}, "502": {}}) for _ in range(30)} == {
        502,
        503,
    }
    assert chaos.failure_status({"200": {}}) == 500


def test_describe_errors() -> None:
    assert Chaos(latency_ms=(10, 10), error_rate=0.05).describe() == ["latency 10ms", "errors 5%"]


def test_injected_failure_uses_the_declared_default_response(spec: Spec) -> None:
    client = TestClient(create_app(spec, chaos=Chaos(error_rate=1.0)))
    response = client.get("/pets")
    assert response.status_code == 500
    assert response.headers["x-mock-chaos"] == "error"
    assert {"code", "message"} <= response.json().keys()  # The spec's Error schema.


def test_injected_failure_without_declared_error_is_problem_details(spec: Spec) -> None:
    client = TestClient(create_app(spec, chaos=Chaos(error_rate=1.0)))
    response = client.get("/pets/1")
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["detail"] == "Failure injected by --error-rate"


def test_injected_failure_changes_no_state(spec: Spec) -> None:
    api = StatefulApi(spec)
    failing = TestClient(create_app(spec, stateful=api, chaos=Chaos(error_rate=1.0)))
    assert failing.post("/pets", json={"name": "Rex", "species": "dog"}).status_code == 500
    assert api.store.list("/pets") == []


def test_prefer_code_overrides_error_injection(spec: Spec) -> None:
    client = TestClient(create_app(spec, chaos=Chaos(error_rate=1.0)))
    assert client.get("/pets/1", headers={"Prefer": "code=200"}).status_code == 200


def test_invalid_requests_are_rejected_before_injection(spec: Spec) -> None:
    client = TestClient(create_app(spec, chaos=Chaos(error_rate=1.0)))
    assert client.get("/pets/rex").status_code == 400
