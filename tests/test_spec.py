from __future__ import annotations

from textwrap import dedent

import pytest

from mockapi.spec import Operation, Spec, SpecError, parse_spec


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
        ("PUT", "/pets/{petId}"),
        ("DELETE", "/pets/{petId}"),
        ("GET", "/categories"),
    }


def operation(spec: Spec, operation_id: str) -> Operation:
    return next(op for op in spec.operations if op.operation_id == operation_id)


def test_path_level_parameters_are_inherited(spec: Spec) -> None:
    get_pet = operation(spec, "getPet")
    assert [(p.location, p.name) for p in get_pet.parameters] == [
        ("path", "petId"),
        ("header", "X-Request-Id"),
    ]
    assert get_pet.parameters[0].required


def test_query_parameters_explode_by_default(spec: Spec) -> None:
    species = next(p for p in operation(spec, "listPets").parameters if p.name == "species")
    assert species.explode
    assert not species.required


def test_request_body_is_resolved(spec: Spec) -> None:
    body = operation(spec, "createPet").request_body
    assert body is not None
    assert body["required"] is True
    assert "application/json" in body["content"]
    assert operation(spec, "getPet").request_body is None


def parameters_of(spec_text: str) -> list[tuple[str, str, bool]]:
    op = parse_spec(spec_text).operations[0]
    return [(p.location, p.name, p.required) for p in op.parameters]


def test_operation_parameter_overrides_path_parameter() -> None:
    text = dedent(
        """\
        openapi: 3.0.3
        paths:
          /things:
            parameters:
              - {name: q, in: query}
              - {name: X-Trace, in: header}
            get:
              parameters:
                - {name: q, in: query, required: true}
                - {name: x-trace, in: header, required: true}
              responses: {}
        """
    )
    assert parameters_of(text) == [("query", "q", True), ("header", "x-trace", True)]


def test_reserved_header_parameters_are_ignored() -> None:
    text = dedent(
        """\
        openapi: 3.0.3
        paths:
          /things:
            get:
              parameters:
                - {name: Content-Type, in: header}
                - {name: Accept, in: header}
                - {name: Authorization, in: header}
              responses: {}
        """
    )
    assert parameters_of(text) == []


def test_path_parameters_are_always_required() -> None:
    text = dedent(
        """\
        openapi: 3.0.3
        paths:
          /things/{id}:
            get:
              parameters: [{name: id, in: path}]
              responses: {}
        """
    )
    assert parameters_of(text) == [("path", "id", True)]


@pytest.mark.parametrize(
    ("parameter", "message"),
    [
        ("{in: query}", "needs a 'name' and 'in'"),
        ("{name: q, in: body}", "unknown location 'body'"),
    ],
)
def test_invalid_parameters_are_rejected(parameter: str, message: str) -> None:
    text = f"openapi: 3.0.3\npaths:\n  /t:\n    get:\n      parameters: [{parameter}]\n"
    with pytest.raises(SpecError, match=message):
        parse_spec(text)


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
