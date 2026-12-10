from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from mockapi.server import RequestRecord, create_app, parse_prefer
from mockapi.spec import Spec
from mockapi.stateful import StatefulApi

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
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "detail": "No operation matches GET /owners",
    }


def test_unknown_method_is_405_with_allow_header(client: TestClient) -> None:
    response = client.put("/pets")
    assert response.status_code == 405
    assert response.headers["allow"] == "GET, POST"


def test_invalid_body_is_rejected_with_problem_details(client: TestClient) -> None:
    response = client.post("/pets", json={"name": "Rex", "species": "lizard"})
    assert response.status_code == 400
    assert response.headers["content-type"] == "application/problem+json"
    problem = response.json()
    assert problem["title"] == "Bad Request"
    assert problem["detail"] == "The request does not match the spec for createPet"
    assert [(e["in"], e["pointer"]) for e in problem["errors"]] == [("body", "/species")]


def test_invalid_query_parameter_is_rejected(client: TestClient) -> None:
    response = client.get("/pets", params={"limit": "abc"})
    assert response.status_code == 400
    assert response.json()["errors"] == [
        {"in": "query", "name": "limit", "message": "'abc' is not of type 'integer'"}
    ]


def test_repeated_query_keys_form_an_array(client: TestClient) -> None:
    assert client.get("/pets?species=cat&species=dog").status_code == 200
    assert client.get("/pets?species=cat&species=lizard").status_code == 400


def test_invalid_path_parameter_is_rejected(client: TestClient) -> None:
    assert client.get("/pets/rex").status_code == 400


def test_invalid_header_is_rejected(client: TestClient) -> None:
    response = client.get("/pets/1", headers={"X-Request-Id": "not-a-uuid"})
    assert response.status_code == 400
    assert response.json()["errors"][0]["name"] == "X-Request-Id"


def test_wrong_content_type_is_415(client: TestClient) -> None:
    response = client.post("/pets", content=b"name=Rex", headers={"Content-Type": "text/plain"})
    assert response.status_code == 415
    assert response.json()["title"] == "Unsupported Media Type"


def test_validation_can_be_turned_off(spec: Spec) -> None:
    lenient = TestClient(create_app(spec, validate=False))
    assert lenient.post("/pets", json={"species": "lizard"}).status_code == 201
    assert lenient.get("/pets/rex").status_code == 200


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


@pytest.fixture
def stateful_client(spec: Spec) -> TestClient:
    return TestClient(create_app(spec, stateful=StatefulApi(spec)))


def test_stateful_round_trip(stateful_client: TestClient) -> None:
    created = stateful_client.post("/pets", json={"name": "Rex", "species": "dog"})
    assert created.status_code == 201
    assert created.headers["location"] == "/pets/1"
    assert created.headers["x-mock-operation"] == "createPet"

    stateful_client.put("/pets/1", json={"name": "Max", "species": "cat"})
    assert stateful_client.get("/pets/1").json() == {"id": 1, "name": "Max", "species": "cat"}
    assert [p["name"] for p in stateful_client.get("/pets").json()] == ["Max"]

    assert stateful_client.delete("/pets/1").status_code == 204
    assert stateful_client.get("/pets/1").status_code == 404
    assert stateful_client.get("/pets").json() == []


def test_stateful_mode_still_validates(stateful_client: TestClient) -> None:
    assert stateful_client.post("/pets", json={"name": "Rex"}).status_code == 400
    assert stateful_client.get("/pets").json() == []


def test_prefer_header_bypasses_the_store(stateful_client: TestClient) -> None:
    stateful_client.post("/pets", json={"name": "Rex", "species": "dog"})
    assert stateful_client.get("/pets/1", headers={"Prefer": "code=404"}).status_code == 404
    assert stateful_client.get("/pets/1").status_code == 200


def test_stateless_paths_still_work_in_stateful_mode(stateful_client: TestClient) -> None:
    assert [p["name"] for p in stateful_client.get("/pets/mine").json()] == ["Biscuit", "Miso"]


def test_stateful_without_validation_tolerates_bad_json(spec: Spec) -> None:
    client = TestClient(create_app(spec, validate=False, stateful=StatefulApi(spec)))
    created = client.post("/pets", content=b"{oops", headers={"Content-Type": "application/json"})
    assert created.status_code == 201
    assert created.json()["id"] == 1
