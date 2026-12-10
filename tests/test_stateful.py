from __future__ import annotations

from textwrap import dedent
from typing import Any

import pytest

from mockapi.responses import MockResponse
from mockapi.spec import Spec, parse_spec
from mockapi.stateful import StatefulApi

REX = {"name": "Rex", "species": "dog", "microchipCode": "secret"}


class Client:
    """Drives a StatefulApi the way the server does."""

    def __init__(self, spec: Spec, *, seed: int = 0) -> None:
        self.spec = spec
        self.api = StatefulApi(spec, seed=seed)
        self.ops = {(op.method, op.path): op for op in spec.operations}

    def call(
        self,
        method: str,
        template: str,
        path: str,
        body: Any = None,
        query: dict[str, list[str]] | None = None,
        **params: str,
    ) -> MockResponse | None:
        op = self.ops[(method, template)]
        return self.api.respond(op, path, params, query or {}, body)

    def create(self, body: Any = REX) -> MockResponse:
        response = self.call("POST", "/pets", "/pets", body)
        assert response is not None
        return response


@pytest.fixture
def client(spec: Spec) -> Client:
    return Client(spec)


def test_create_assigns_ids_and_location(client: Client) -> None:
    first, second = client.create(), client.create()
    assert (first.status, first.body["id"], first.headers["Location"]) == (201, 1, "/pets/1")
    assert second.body["id"] == 2
    assert first.body["name"] == "Rex"


def test_client_cannot_choose_read_only_id(client: Client) -> None:
    assert client.create({**REX, "id": 999}).body["id"] == 1


def test_write_only_fields_are_stored_but_never_returned(client: Client) -> None:
    client.create()
    assert "microchipCode" not in client.create().body
    stored = client.api.store.get("/pets", "1")
    assert stored is not None
    assert stored["microchipCode"] == "secret"


def test_read_after_create(client: Client) -> None:
    client.create()
    response = client.call("GET", "/pets/{petId}", "/pets/1", petId="1")
    assert response is not None
    assert (response.status, response.body["name"]) == (200, "Rex")


def test_leading_zeros_address_the_same_item(client: Client) -> None:
    client.create()
    response = client.call("GET", "/pets/{petId}", "/pets/001", petId="001")
    assert response is not None
    assert response.status == 200


def test_missing_item_uses_the_declared_404(client: Client) -> None:
    response = client.call("GET", "/pets/{petId}", "/pets/9", petId="9")
    assert response is not None
    assert (response.status, response.body) == (404, {"code": 404, "message": "Pet not found"})


def test_missing_item_without_declared_404_gets_problem_details(client: Client) -> None:
    response = client.call("DELETE", "/pets/{petId}", "/pets/9", petId="9")
    assert response is not None
    assert response.status == 404
    assert response.media_type == "application/problem+json"
    assert response.body["detail"] == "No item at /pets/9"


def test_list_returns_stored_items_and_honours_limit(client: Client) -> None:
    for name in ("a", "b", "c"):
        client.create({**REX, "name": name})
    listed = client.call("GET", "/pets", "/pets")
    limited = client.call("GET", "/pets", "/pets", query={"limit": ["2"]})
    assert listed is not None
    assert limited is not None
    assert [p["name"] for p in listed.body] == ["a", "b", "c"]
    assert [p["name"] for p in limited.body] == ["a", "b"]


def test_empty_collection_lists_nothing(client: Client) -> None:
    response = client.call("GET", "/pets", "/pets")
    assert response is not None
    assert (response.status, response.body) == (200, [])


def test_put_replaces_but_keeps_server_fields(client: Client) -> None:
    client.create()
    replaced = client.call(
        "PUT", "/pets/{petId}", "/pets/1", {"id": 50, "name": "Max", "species": "cat"}, petId="1"
    )
    assert replaced is not None
    assert replaced.body == {"id": 1, "name": "Max", "species": "cat"}


def test_put_to_a_missing_item_is_404(client: Client) -> None:
    response = client.call("PUT", "/pets/{petId}", "/pets/5", REX, petId="5")
    assert response is not None
    assert response.status == 404


def test_delete_removes_the_item(client: Client) -> None:
    client.create()
    deleted = client.call("DELETE", "/pets/{petId}", "/pets/1", petId="1")
    again = client.call("GET", "/pets/{petId}", "/pets/1", petId="1")
    assert deleted is not None
    assert again is not None
    assert (deleted.status, deleted.body) == (204, None)
    assert again.status == 404


def test_ids_are_not_reused_after_delete(client: Client) -> None:
    client.create()
    client.call("DELETE", "/pets/{petId}", "/pets/1", petId="1")
    assert client.create().body["id"] == 2


def test_operations_without_stateful_meaning_fall_back(client: Client) -> None:
    assert client.call("GET", "/pets/mine", "/pets/mine") is None
    assert client.call("GET", "/categories", "/categories") is None


def test_preload_is_deterministic(spec: Spec) -> None:
    first, second = Client(spec, seed=4), Client(spec, seed=4)
    assert first.api.preload(3) == {"/pets": 3}
    second.api.preload(3)
    assert first.api.store.list("/pets") == second.api.store.list("/pets")
    assert [p["id"] for p in first.api.store.list("/pets")] == [1, 2, 3]
    assert first.create().body["id"] == 4


PATCHABLE = dedent(
    """\
    openapi: 3.0.3
    paths:
      /owners/{ownerId}/notes:
        post:
          responses:
            "201":
              description: created
              content:
                application/json:
                  schema: {$ref: "#/components/schemas/Note"}
      /owners/{ownerId}/notes/{noteId}:
        get:
          responses:
            "200":
              description: ok
              content:
                application/json:
                  schema: {$ref: "#/components/schemas/Note"}
        patch:
          responses:
            "200":
              description: ok
              content:
                application/json:
                  schema: {$ref: "#/components/schemas/Note"}
    components:
      schemas:
        Note:
          type: object
          properties:
            noteId: {type: string, format: uuid, readOnly: true}
            text: {type: string}
            pinned: {type: boolean}
    """
)


@pytest.fixture
def notes() -> Client:
    return Client(parse_spec(PATCHABLE))


def create_note(notes: Client, owner: str, body: dict[str, Any]) -> MockResponse:
    response = notes.call(
        "POST", "/owners/{ownerId}/notes", f"/owners/{owner}/notes", body, ownerId=owner
    )
    assert response is not None
    return response


def test_uuid_ids_in_nested_collections(notes: Client) -> None:
    created = create_note(notes, "1", {"text": "hi"})
    note_id = created.body["noteId"]
    assert len(note_id) == 36
    assert created.headers["Location"] == f"/owners/1/notes/{note_id}"
    assert notes.api.store.list("/owners/2/notes") == []


def test_patch_merges_and_null_removes(notes: Client) -> None:
    note_id = create_note(notes, "1", {"text": "hi", "pinned": True}).body["noteId"]
    patched = notes.call(
        "PATCH",
        "/owners/{ownerId}/notes/{noteId}",
        f"/owners/1/notes/{note_id}",
        {"text": "bye", "pinned": None, "noteId": "x"},
        ownerId="1",
        noteId=note_id,
    )
    assert patched is not None
    assert patched.body == {"noteId": note_id, "text": "bye"}


def test_preload_skips_nested_collections(notes: Client) -> None:
    assert notes.api.preload(2) == {}
