from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Any

import pytest

from mockapi.fake import FakeGenerator, derive_seed
from mockapi.spec import Spec

SEEDS = range(200)


def gen(schema: Any, seed: int = 0, spec: Spec | None = None) -> Any:
    resolver = spec.resolve if spec is not None else Spec({"openapi": "3.0.3"}).resolve
    return FakeGenerator(resolver, seed).generate(schema)


def depth_of(value: Any) -> int:
    if isinstance(value, dict):
        return 1 + max((depth_of(v) for v in value.values()), default=0)
    if isinstance(value, list):
        return 1 + max((depth_of(v) for v in value), default=0)
    return 0


def test_same_seed_gives_same_data(spec: Spec) -> None:
    pet = {"$ref": "#/components/schemas/Pet"}
    assert gen(pet, 7, spec) == gen(pet, 7, spec)


def test_different_seeds_give_different_data(spec: Spec) -> None:
    pet = {"$ref": "#/components/schemas/Pet"}
    assert len({json.dumps(gen(pet, seed, spec)) for seed in range(10)}) > 1


def test_derive_seed_is_stable_and_sensitive() -> None:
    assert derive_seed(0, "GET", "/pets") == derive_seed(0, "GET", "/pets")
    assert derive_seed(0, "GET", "/pets") != derive_seed(1, "GET", "/pets")
    assert derive_seed(0, "GET", "/pets/1") != derive_seed(0, "GET", "/pets/2")


@pytest.mark.parametrize(
    ("schema", "lo", "hi"),
    [
        ({"type": "integer", "minimum": 10, "maximum": 20}, 10, 20),
        ({"type": "integer", "minimum": 0, "maximum": 2, "exclusiveMinimum": True,
          "exclusiveMaximum": True}, 1, 1),  # OpenAPI 3.0 style
        ({"type": "integer", "exclusiveMinimum": 0, "exclusiveMaximum": 2}, 1, 1),  # 3.1 style
        ({"type": "integer", "maximum": -5}, -1005, -5),
        ({"type": "number", "minimum": 0.5, "maximum": 0.75}, 0.5, 0.75),
    ],
)  # fmt: skip
def test_numbers_respect_bounds(schema: dict[str, Any], lo: float, hi: float) -> None:
    for seed in SEEDS:
        assert lo <= gen(schema, seed) <= hi


def test_integers_respect_multiple_of() -> None:
    schema = {"type": "integer", "minimum": 1, "maximum": 100, "multipleOf": 7}
    for seed in SEEDS:
        assert gen(schema, seed) % 7 == 0


def test_strings_respect_length() -> None:
    schema = {"type": "string", "minLength": 5, "maxLength": 8}
    for seed in SEEDS:
        assert 5 <= len(gen(schema, seed)) <= 8


def test_arrays_respect_item_counts() -> None:
    schema = {"type": "array", "minItems": 2, "maxItems": 4, "items": {"type": "boolean"}}
    for seed in SEEDS:
        assert 2 <= len(gen(schema, seed)) <= 4


def test_enum_const_example_and_default() -> None:
    assert gen({"type": "string", "enum": ["a", "b"]}) in ("a", "b")
    assert gen({"const": 42}) == 42
    assert gen({"type": "string", "example": "hi"}) == "hi"
    assert gen({"type": "integer", "default": 3}) == 3


def test_string_formats() -> None:
    assert uuid.UUID(gen({"type": "string", "format": "uuid"})).version == 4
    assert datetime.fromisoformat(
        gen({"type": "string", "format": "date-time"}).replace("Z", "+00:00")
    )
    assert date.fromisoformat(gen({"type": "string", "format": "date"}))
    assert gen({"type": "string", "format": "email"}).endswith("@example.com")
    assert gen({"type": "string", "format": "ipv4"}).startswith("192.0.2.")


def test_all_of_merges_properties_and_required(spec: Spec) -> None:
    pet = gen({"$ref": "#/components/schemas/Pet"}, 3, spec)
    assert {"id", "name", "species"} <= pet.keys()
    assert 1 <= pet["id"] <= 9999
    assert pet["species"] in ("cat", "dog", "rabbit", "parrot")


def test_write_only_properties_are_never_returned(spec: Spec) -> None:
    for seed in range(20):
        assert "microchipCode" not in gen({"$ref": "#/components/schemas/Pet"}, seed, spec)


def test_recursive_schemas_terminate(spec: Spec) -> None:
    for seed in range(20):
        tree = gen({"$ref": "#/components/schemas/Category"}, seed, spec)
        assert depth_of(tree) <= 12


def test_required_self_reference_terminates() -> None:
    spec = Spec(
        {
            "openapi": "3.0.3",
            "components": {
                "schemas": {
                    "Node": {
                        "type": "object",
                        "required": ["next"],
                        "properties": {"next": {"$ref": "#/components/schemas/Node"}},
                    }
                }
            },
        }
    )
    assert depth_of(gen({"$ref": "#/components/schemas/Node"}, spec=spec)) < 20


def test_one_of_picks_one_option() -> None:
    schema = {"oneOf": [{"type": "integer"}, {"type": "boolean"}]}
    assert {type(gen(schema, seed)) for seed in range(50)} == {int, bool}


def test_nullable_type_list_generates_non_null() -> None:
    assert isinstance(gen({"type": ["string", "null"]}), str)


def test_additional_properties_maps() -> None:
    value = gen({"type": "object", "additionalProperties": {"type": "integer"}})
    assert value
    assert all(isinstance(v, int) for v in value.values())
