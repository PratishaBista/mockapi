from __future__ import annotations

from typing import Any

import pytest

from mockapi.spec import Operation, Spec
from mockapi.validation import Issue, RequestData, RequestValidator, SchemaCompiler


def compiler(version: str = "3.0.3", schemas: dict[str, Any] | None = None) -> SchemaCompiler:
    return SchemaCompiler(Spec({"openapi": version, "components": {"schemas": schemas or {}}}))


def errors(schema: Any, instance: Any, **kwargs: Any) -> list[str]:
    validator = compiler(**kwargs).compile(schema)
    return [e.message for e in validator.iter_errors(instance)]


def find(spec: Spec, operation_id: str) -> Operation:
    return next(op for op in spec.operations if op.operation_id == operation_id)


# --- schema compilation ----------------------------------------------------------


def test_nullable_allows_null_in_openapi_30() -> None:
    assert errors({"type": "string", "nullable": True}, None) == []
    assert errors({"type": "string"}, None) == ["None is not of type 'string'"]


def test_nullable_enum_accepts_null() -> None:
    assert errors({"type": "string", "enum": ["a"], "nullable": True}, None) == []


def test_nullable_without_type_wraps_the_schema() -> None:
    schemas = {"Thing": {"type": "object"}}
    schema = {"allOf": [{"$ref": "#/components/schemas/Thing"}], "nullable": True}
    assert errors(schema, None, schemas=schemas) == []
    assert errors(schema, 3, schemas=schemas) != []


def test_openapi_31_uses_type_lists_instead_of_nullable() -> None:
    assert errors({"type": ["string", "null"]}, None, version="3.1.0") == []
    assert errors({"type": "string", "nullable": True}, None, version="3.1.0") != []


def test_exclusive_bounds_follow_each_version() -> None:
    assert errors({"type": "integer", "maximum": 5, "exclusiveMaximum": True}, 5) != []
    assert errors({"type": "integer", "exclusiveMaximum": 5}, 5, version="3.1.0") != []
    assert errors({"type": "integer", "exclusiveMaximum": 5}, 4, version="3.1.0") == []


def test_read_only_properties_are_not_required_in_requests() -> None:
    schema = {
        "type": "object",
        "required": ["id", "name"],
        "properties": {"id": {"type": "integer", "readOnly": True}, "name": {"type": "string"}},
    }
    assert errors(schema, {"name": "Rex"}) == []
    assert errors(schema, {}) == ["'name' is a required property"]


def test_recursive_schemas_compile_and_validate() -> None:
    ref = {"$ref": "#/components/schemas/Node"}
    children = {"type": "array", "items": ref}
    schemas = {"Node": {"type": "object", "properties": {"children": children}}}
    assert errors(ref, {"children": [{"children": []}]}, schemas=schemas) == []
    assert errors(ref, {"children": [{"children": 1}]}, schemas=schemas) == [
        "1 is not of type 'array'"
    ]


def test_formats_are_checked() -> None:
    assert errors({"type": "string", "format": "uuid"}, "not-a-uuid") != []
    assert errors({"type": "string", "format": "date"}, "2024-02-30") != []
    assert errors({"type": "string", "format": "date"}, "2024-02-29") == []


def test_examples_containing_ref_keys_are_left_alone() -> None:
    schema = {"type": "object", "example": {"$ref": "not a schema"}}
    assert errors(schema, {}) == []


# --- parameters --------------------------------------------------------------------


@pytest.fixture(scope="module")
def validator(spec: Spec) -> RequestValidator:
    return RequestValidator(spec)


def check(validator: RequestValidator, op: Operation, **request: Any) -> list[Issue]:
    return validator.check_parameters(op, RequestData(**request))


def test_valid_parameters_pass(validator: RequestValidator, spec: Spec) -> None:
    query = {"limit": ["10"], "species": ["cat", "dog"]}
    assert check(validator, find(spec, "listPets"), query=query) == []


def test_query_integer_is_coerced_and_range_checked(
    validator: RequestValidator, spec: Spec
) -> None:
    issues = check(validator, find(spec, "listPets"), query={"limit": ["500"]})
    assert issues == [Issue("query", "500 is greater than the maximum of 100", "limit")]


def test_text_that_is_not_a_number_is_reported(validator: RequestValidator, spec: Spec) -> None:
    issues = check(validator, find(spec, "listPets"), query={"limit": ["abc"]})
    assert issues == [Issue("query", "'abc' is not of type 'integer'", "limit")]


def test_exploded_array_items_are_validated(validator: RequestValidator, spec: Spec) -> None:
    issues = check(validator, find(spec, "listPets"), query={"species": ["cat", "lizard"]})
    assert len(issues) == 1
    assert issues[0].name == "species"
    assert issues[0].pointer == "/1"
    assert issues[0].message.startswith("'lizard' is not one of")


def test_path_parameter_type_is_checked(validator: RequestValidator, spec: Spec) -> None:
    issues = check(validator, find(spec, "getPet"), path_params={"petId": "rex"})
    assert issues == [Issue("path", "'rex' is not of type 'integer'", "petId")]


def test_header_names_are_case_insensitive(validator: RequestValidator, spec: Spec) -> None:
    get_pet = find(spec, "getPet")
    good = {"x-request-id": ["9b2f3c1e-8d4a-4f6b-9c7d-1a2b3c4d5e6f"]}
    assert check(validator, get_pet, path_params={"petId": "1"}, headers=good) == []
    issues = check(validator, get_pet, path_params={"petId": "1"}, headers={"x-request-id": ["x"]})
    assert [(i.location, i.name) for i in issues] == [("header", "X-Request-Id")]


def test_missing_required_parameters_are_reported() -> None:
    spec = Spec(
        {
            "openapi": "3.0.3",
            "paths": {
                "/things": {
                    "get": {
                        "parameters": [
                            {"name": "q", "in": "query", "required": True},
                            {"name": "session", "in": "cookie", "required": True},
                        ],
                        "responses": {},
                    }
                }
            },
        }
    )
    issues = RequestValidator(spec).check_parameters(spec.operations[0], RequestData())
    assert [i.as_dict() for i in issues] == [
        {"in": "query", "name": "q", "message": "required query parameter is missing"},
        {"in": "cookie", "name": "session", "message": "required cookie parameter is missing"},
    ]


@pytest.mark.parametrize(
    ("schema", "raw", "explode", "expected_errors"),
    [
        ({"type": "boolean"}, "true", True, 0),
        ({"type": "boolean"}, "yes", True, 1),
        ({"type": "number", "maximum": 1}, "0.5", True, 0),
        ({"type": "number"}, "nan", True, 1),
        ({"type": "array", "items": {"type": "integer"}}, "1,2,3", False, 0),
        ({"type": "array", "items": {"type": "integer"}}, "1,x", False, 1),
    ],
)
def test_parameter_decoding(
    schema: dict[str, Any], raw: str, explode: bool, expected_errors: int
) -> None:
    param = {"name": "v", "in": "query", "schema": schema, "explode": explode}
    spec = Spec({"openapi": "3.0.3", "paths": {"/t": {"get": {"parameters": [param]}}}})
    issues = RequestValidator(spec).check_parameters(
        spec.operations[0], RequestData(query={"v": [raw]})
    )
    assert len(issues) == expected_errors


def test_validate_wraps_issues_in_a_400(validator: RequestValidator, spec: Spec) -> None:
    failure = validator.validate(find(spec, "listPets"), RequestData(query={"limit": ["0"]}))
    assert failure is not None
    assert failure.status == 400
    assert validator.validate(find(spec, "listPets"), RequestData()) is None


# --- request bodies ------------------------------------------------------------------

JSON = "application/json"


def body_issues(
    validator: RequestValidator, op: Operation, body: bytes, content_type: str | None = JSON
) -> tuple[int, list[dict[str, str]]] | None:
    failure = validator.validate(op, RequestData(content_type=content_type, body=body))
    if failure is None:
        return None
    return failure.status, [issue.as_dict() for issue in failure.issues]


def test_valid_body_passes(validator: RequestValidator, spec: Spec) -> None:
    body = b'{"name": "Rex", "species": "dog"}'
    assert body_issues(validator, find(spec, "createPet"), body) is None


def test_content_type_parameters_are_ignored(validator: RequestValidator, spec: Spec) -> None:
    body = b'{"name": "Rex", "species": "dog"}'
    content_type = "Application/JSON; charset=utf-8"
    assert body_issues(validator, find(spec, "createPet"), body, content_type) is None


def test_schema_errors_point_at_the_field(validator: RequestValidator, spec: Spec) -> None:
    body = b'{"name": "R", "species": "lizard"}'
    status, issues = body_issues(validator, find(spec, "createPet"), body) or (0, [])
    assert status == 400
    assert [(i["pointer"], i["message"].split(" ")[0]) for i in issues] == [
        ("/name", "'R'"),
        ("/species", "'lizard'"),
    ]


def test_missing_property_points_at_the_root(validator: RequestValidator, spec: Spec) -> None:
    result = body_issues(validator, find(spec, "createPet"), b'{"name": "Rex"}')
    assert result == (
        400,
        [{"in": "body", "pointer": "", "message": "'species' is a required property"}],
    )


def test_read_only_id_is_not_required_on_replace(validator: RequestValidator, spec: Spec) -> None:
    replace = find(spec, "replacePet")
    body = b'{"name": "Rex", "species": "dog"}'
    failure = validator.validate(
        replace, RequestData(path_params={"petId": "1"}, content_type=JSON, body=body)
    )
    assert failure is None


def test_required_body_must_be_present(validator: RequestValidator, spec: Spec) -> None:
    result = body_issues(validator, find(spec, "createPet"), b"")
    assert result == (400, [{"in": "body", "message": "request body is required"}])


def test_invalid_json_is_reported(validator: RequestValidator, spec: Spec) -> None:
    status, issues = body_issues(validator, find(spec, "createPet"), b"{oops") or (0, [])
    assert status == 400
    assert issues[0]["message"].startswith("body is not valid JSON")


def test_invalid_utf8_is_reported(validator: RequestValidator, spec: Spec) -> None:
    status, issues = body_issues(validator, find(spec, "createPet"), b"\xff\xfe\xfa") or (0, [])
    assert status == 400
    assert issues[0]["message"].startswith("body is not valid JSON")


@pytest.mark.parametrize(
    ("content_type", "message"),
    [
        ("text/plain", "unsupported Content-Type 'text/plain'; expected one of: application/json"),
        (None, "missing Content-Type header; expected one of: application/json"),
    ],
)
def test_unsupported_media_type_is_415(
    validator: RequestValidator, spec: Spec, content_type: str | None, message: str
) -> None:
    result = body_issues(validator, find(spec, "createPet"), b"hello", content_type)
    assert result == (415, [{"in": "body", "message": message}])


def test_415_takes_priority_over_parameter_errors(validator: RequestValidator, spec: Spec) -> None:
    request = RequestData(path_params={"petId": "x"}, content_type="text/plain", body=b"x")
    failure = validator.validate(find(spec, "replacePet"), request)
    assert failure is not None
    assert failure.status == 415


def test_parameter_and_body_issues_are_combined(validator: RequestValidator, spec: Spec) -> None:
    request = RequestData(path_params={"petId": "x"}, content_type=JSON, body=b"{}")
    failure = validator.validate(find(spec, "replacePet"), request)
    assert failure is not None
    assert [issue.location for issue in failure.issues] == ["path", "body", "body"]


def test_undescribed_bodies_are_not_checked(validator: RequestValidator, spec: Spec) -> None:
    request = RequestData(content_type="text/plain", body=b"anything")
    assert validator.check_body(find(spec, "getPet"), request) is None
