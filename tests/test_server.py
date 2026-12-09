from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from mockapi.server import RequestRecord, create_app, parse_prefer
from mockapi.spec import Spec

from .conftest import assert_snapshot


@pytest.fixture
def client(spec: Spec) -> TestClient:
    return TestClient(create_app(spec, seed=0))


def test_generates_an_array_from_the_schema(client: TestClient) -> None:
    response = client.get("/pets")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    pets = response.json()
    assert 1 <= len(pets) <= 5
    for pet in pets:
        assert {"id", "name", "species"} <= pet.keys()


def test_uses_the_first_named_example(client: TestClient) -> None:
    assert [p["name"] for p in client.get("/pets/mine").json()] == ["Biscuit", "Miso"]


def test_prefer_header_selects_an_example(client: TestClient) -> None:
    assert client.get("/pets/mine", headers={"Prefer": "example=none"}).json() == []


def test_prefer_header_selects_a_status(client: TestClient) -> None:
    response = client.get("/pets/7", headers={"Prefer": "code=404"})
    assert response.status_code == 404
    assert response.json() == {"code": 404, "message": "Pet not found"}


def test_prefer_header_falls_back_to_default_response(client: TestClient) -> None:
    response = client.get("/pets", headers={"Prefer": "code=503"})
    assert response.status_code == 503
    assert {"code", "message"} <= response.json().keys()


def test_undeclared_status_lists_what_is_declared(client: TestClient) -> None:
    response = client.get("/pets/7", headers={"Prefer": "code=418"})
    assert response.status_code == 400
    assert "declared: 200, 404" in response.json()["detail"]


def test_post_returns_201(client: TestClient) -> None:
    response = client.post("/pets", json={"name": "Rex", "species": "dog"})
    assert response.status_code == 201
    assert "id" in response.json()


def test_no_content_has_no_body(client: TestClient) -> None:
    response = client.delete("/pets/7")
    assert response.status_code == 204
    assert response.content == b""


def test_unknown_path_is_404(client: TestClient) -> None:
    response = client.get("/owners")
    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


def test_unknown_method_is_405_with_allow_header(client: TestClient) -> None:
    response = client.put("/pets")
    assert response.status_code == 405
    assert response.headers["allow"] == "GET, POST"


def test_operation_header_names_the_operation(client: TestClient) -> None:
    assert client.get("/pets/7").headers["x-mock-operation"] == "getPet"


def test_responses_are_deterministic_across_restarts(spec: Spec) -> None:
    first = TestClient(create_app(spec, seed=0)).get("/pets/42").json()
    second = TestClient(create_app(spec, seed=0)).get("/pets/42").json()
    assert first == second


def test_seed_changes_generated_data(spec: Spec) -> None:
    a = TestClient(create_app(spec, seed=0)).get("/pets").json()
    b = TestClient(create_app(spec, seed=1)).get("/pets").json()
    assert a != b


def test_generated_pet_matches_snapshot(client: TestClient) -> None:
    assert_snapshot("get_pet_42_seed_0", client.get("/pets/42").json())


def test_category_tree_matches_snapshot(client: TestClient) -> None:
    assert_snapshot("get_categories_seed_0", client.get("/categories").json())


def test_logger_receives_each_request(spec: Spec) -> None:
    records: list[RequestRecord] = []
    client = TestClient(create_app(spec, logger=records.append))
    client.get("/pets/1")
    client.get("/nowhere")
    assert [(r.method, r.path, r.status, r.operation) for r in records] == [
        ("GET", "/pets/1", 200, "getPet"),
        ("GET", "/nowhere", 404, None),
    ]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, (None, None)),
        ("code=404", (404, None)),
        ('code=200, example="none"', (200, "none")),
        ("respond-async; example=twoPets", (None, "twoPets")),
        ("code=abc", (None, None)),
    ],
)
def test_parse_prefer(header: str | None, expected: tuple[int | None, str | None]) -> None:
    assert parse_prefer(header) == expected
