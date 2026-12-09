from __future__ import annotations

from mockapi.routing import Router
from mockapi.spec import Operation


def op(method: str, path: str) -> Operation:
    return Operation(method, path, None, None, {})


def test_extracts_path_parameters() -> None:
    match = Router([op("GET", "/owners/{ownerId}/pets/{petId}")]).match("GET", "/owners/a/pets/7")
    assert match is not None
    assert match.params == {"ownerId": "a", "petId": "7"}


def test_literal_segment_beats_template_regardless_of_order() -> None:
    router = Router([op("GET", "/pets/{petId}"), op("GET", "/pets/mine")])
    mine = router.match("GET", "/pets/mine")
    seven = router.match("GET", "/pets/7")
    assert mine is not None
    assert mine.operation is not None
    assert seven is not None
    assert seven.operation is not None
    assert mine.operation.path == "/pets/mine"
    assert seven.operation.path == "/pets/{petId}"


def test_parameter_does_not_span_segments() -> None:
    assert Router([op("GET", "/pets/{petId}")]).match("GET", "/pets/1/2") is None


def test_trailing_slash_is_ignored() -> None:
    router = Router([op("GET", "/pets")])
    assert router.match("GET", "/pets/") is not None


def test_root_path() -> None:
    router = Router([op("GET", "/")])
    assert router.match("GET", "/") is not None


def test_regex_characters_in_templates_are_literal() -> None:
    router = Router([op("GET", "/v1.0/items")])
    assert router.match("GET", "/v1.0/items") is not None
    assert router.match("GET", "/v1x0/items") is None


def test_unknown_method_reports_allowed_methods() -> None:
    router = Router([op("GET", "/pets"), op("POST", "/pets")])
    match = router.match("DELETE", "/pets")
    assert match is not None
    assert match.operation is None
    assert match.route.allowed_methods == ["GET", "POST"]


def test_less_specific_route_used_when_specific_one_lacks_method() -> None:
    router = Router([op("GET", "/pets/mine"), op("DELETE", "/pets/{petId}")])
    match = router.match("DELETE", "/pets/mine")
    assert match is not None
    assert match.operation is not None
    assert match.operation.path == "/pets/{petId}"


def test_head_falls_back_to_get() -> None:
    match = Router([op("GET", "/pets")]).match("HEAD", "/pets")
    assert match is not None
    assert match.operation is not None
    assert match.operation.method == "GET"


def test_method_is_case_insensitive() -> None:
    assert Router([op("GET", "/pets")]).match("get", "/pets") is not None


def test_no_match_returns_none() -> None:
    assert Router([op("GET", "/pets")]).match("GET", "/owners") is None
