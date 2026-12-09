from __future__ import annotations

from textwrap import dedent

import pytest

from mockapi.spec import Spec, SpecError, parse_spec


def minimal(extra: str = "") -> str:
    return dedent(
        """\
        openapi: 3.0.3
        info: {title: Mini, version: "1"}
        paths:
          /things:
            get:
              responses:
                "200":
                  description: ok
                  content:
                    application/json:
                      schema: {$ref: "#/components/schemas/Thing"}
        """
    ) + dedent(extra)


def test_collects_every_operation(spec: Spec) -> None:
    found = {(op.method, op.path) for op in spec.operations}
    assert found == {
        ("GET", "/pets"),
        ("POST", "/pets"),
        ("GET", "/pets/mine"),
        ("GET", "/pets/{petId}"),
        ("DELETE", "/pets/{petId}"),
        ("GET", "/categories"),
    }


def test_reads_title_and_version(spec: Spec) -> None:
    assert (spec.title, spec.version) == ("Pet Store", "1.0.0")


def test_unquoted_status_codes_become_strings(spec: Spec) -> None:
    list_pets = next(op for op in spec.operations if op.operation_id == "listPets")
    assert set(list_pets.responses) == {"200", "default"}


def test_unquoted_yaml_dates_stay_strings(spec: Spec) -> None:
    example = spec.lookup("#/components/examples/TwoPets")
    assert example["value"][0]["born"] == "2021-04-12"


def test_resolve_follows_refs(spec: Spec) -> None:
    error = spec.resolve({"$ref": "#/components/schemas/Error"})
    assert error["required"] == ["code", "message"]


def test_resolve_leaves_plain_nodes_alone(spec: Spec) -> None:
    node = {"type": "string"}
    assert spec.resolve(node) is node


def test_lookup_decodes_json_pointer_escapes() -> None:
    spec = Spec({"openapi": "3.0.3", "x": {"a/b": {"c~d": 1}}})
    assert spec.lookup("#/x/a~1b/c~0d") == 1


def test_external_refs_are_rejected(spec: Spec) -> None:
    with pytest.raises(SpecError, match="only local"):
        spec.lookup("other.yaml#/components/schemas/Pet")


def test_circular_ref_chain_is_detected() -> None:
    spec = parse_spec(
        minimal(
            """\
            components:
              schemas:
                Thing: {$ref: "#/components/schemas/Other"}
                Other: {$ref: "#/components/schemas/Thing"}
            """
        )
    )
    with pytest.raises(SpecError, match="circular"):
        spec.resolve({"$ref": "#/components/schemas/Thing"})


def test_broken_refs_are_reported() -> None:
    spec = parse_spec(minimal())
    assert spec.broken_refs() == ["unresolvable $ref: #/components/schemas/Thing"]


def test_valid_spec_has_no_broken_refs(spec: Spec) -> None:
    assert spec.broken_refs() == []


def test_json_specs_are_supported() -> None:
    spec = parse_spec('{"openapi": "3.1.0", "paths": {}}', json_format=True)
    assert spec.operations == []


def test_swagger_2_is_rejected_with_a_hint() -> None:
    with pytest.raises(SpecError, match=r"Swagger 2\.0"):
        parse_spec("swagger: '2.0'\npaths: {}\n")


def test_missing_openapi_version_is_rejected() -> None:
    with pytest.raises(SpecError, match=r"openapi: 3\.x"):
        parse_spec("paths: {}\n")


def test_non_mapping_document_is_rejected() -> None:
    with pytest.raises(SpecError, match="does not contain"):
        parse_spec("- just\n- a list\n")


def test_invalid_yaml_is_reported() -> None:
    with pytest.raises(SpecError, match="not valid YAML"):
        parse_spec("openapi: [unclosed\n")


def test_paths_must_start_with_slash() -> None:
    with pytest.raises(SpecError, match="must start with '/'"):
        parse_spec("openapi: 3.0.3\npaths:\n  things: {}\n")
