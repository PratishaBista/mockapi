from __future__ import annotations

from textwrap import dedent

from mockapi.resources import find_resources, object_properties
from mockapi.spec import Spec, parse_spec


def test_finds_the_pet_collection(spec: Spec) -> None:
    [pets] = find_resources(spec)
    assert (pets.collection_path, pets.item_path, pets.id_param) == (
        "/pets",
        "/pets/{petId}",
        "petId",
    )
    assert (pets.id_field, pets.id_type) == ("id", "integer")
    assert pets.read_only == {"id"}
    assert pets.write_only == {"microchipCode"}


def test_object_properties_include_all_of_parts(spec: Spec) -> None:
    properties = object_properties(spec, {"$ref": "#/components/schemas/Pet"})
    assert {"id", "name", "species", "born", "microchipCode", "ownerEmail", "tags"} == set(
        properties
    )


def resources_of(text: str) -> list[tuple[str, str, str | None, str]]:
    return [
        (r.collection_path, r.item_path, r.id_field, r.id_type)
        for r in find_resources(parse_spec(dedent(text)))
    ]


def test_uuid_ids_and_nested_collections() -> None:
    text = """\
        openapi: 3.0.3
        paths:
          /owners/{ownerId}/pets:
            post:
              responses:
                "201":
                  description: created
                  content:
                    application/json:
                      schema:
                        type: object
                        properties:
                          petId: {type: string, format: uuid}
          /owners/{ownerId}/pets/{petId}:
            get:
              responses: {"200": {description: ok}}
        """
    assert resources_of(text) == [
        ("/owners/{ownerId}/pets", "/owners/{ownerId}/pets/{petId}", "petId", "uuid")
    ]


def test_id_type_falls_back_to_the_path_parameter() -> None:
    text = """\
        openapi: 3.0.3
        paths:
          /files:
            get: {responses: {}}
          /files/{name}:
            delete:
              parameters: [{name: name, in: path, schema: {type: string}}]
              responses: {}
        """
    assert resources_of(text) == [("/files", "/files/{name}", None, "string")]


def test_paths_without_an_item_path_are_not_collections() -> None:
    text = """\
        openapi: 3.0.3
        paths:
          /health: {get: {responses: {}}}
          /reports/{year}/summary: {get: {responses: {}}}
        """
    assert resources_of(text) == []
