"""Choosing which declared response to send, and building its body."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any

from mockapi.fake import FakeGenerator, derive_seed
from mockapi.spec import Operation, Spec

NO_BODY_STATUSES = frozenset({204, 205, 304})
PROBLEM_JSON = "application/problem+json"
_MISSING: Any = object()


@dataclass(frozen=True)
class MockResponse:
    status: int
    body: Any
    media_type: str | None  # None means the response has no body.
    headers: Mapping[str, str] = field(default_factory=dict)


def problem_body(status: int, detail: str, errors: list[dict[str, str]] | None = None) -> Any:
    """An RFC 9457 problem details document."""
    body: dict[str, Any] = {
        "type": "about:blank",
        "title": HTTPStatus(status).phrase,
        "status": status,
        "detail": detail,
    }
    if errors:
        body["errors"] = errors
    return body


class UndeclaredStatusError(Exception):
    def __init__(self, status: int, declared: list[str]) -> None:
        self.status = status
        self.declared = declared
        listed = ", ".join(declared) or "none"
        super().__init__(
            f"this operation does not declare a {status} response (declared: {listed})"
        )


def choose_status(responses: Mapping[str, Any], preferred: int | None = None) -> str | None:
    """Pick the response key to use.

    With ``preferred``, use the exact code, then its ``nXX`` wildcard, then ``default``
    (which covers every undeclared code). Otherwise take the lowest 2xx, then ``2XX``,
    then ``default``, then the lowest code declared.
    """
    if preferred is not None:
        exact = str(preferred)
        for key in (exact, f"{exact[0]}XX", "default"):
            if key in responses:
                return key
        return None
    success = sorted(k for k in responses if k.isdigit() and k.startswith("2"))
    if success:
        return success[0]
    for key in ("2XX", "default"):
        if key in responses:
            return key
    numeric = sorted(k for k in responses if k.isdigit())
    return numeric[0] if numeric else None


def _status_code(key: str) -> int:
    if key.isdigit():
        return int(key)
    if len(key) == 3 and key[0].isdigit() and key[1:].upper() == "XX":
        return int(key[0]) * 100
    return 200  # `default`


def _choose_media_type(content: Mapping[str, Any]) -> str | None:
    if not content:
        return None
    if "application/json" in content:
        return "application/json"
    for media_type in content:
        if media_type.endswith("+json"):
            return media_type
    return next(iter(content))


def _example_from_media(spec: Spec, media: Mapping[str, Any], name: str | None) -> Any:
    if name is None and "example" in media:
        return deepcopy(media["example"])
    examples = media.get("examples")
    if isinstance(examples, dict) and examples:
        if name is not None and name not in examples:
            return _MISSING
        chosen = examples[name] if name is not None else next(iter(examples.values()))
        example = spec.resolve(chosen)
        if isinstance(example, dict) and "value" in example:
            return deepcopy(example["value"])
    return _MISSING


def build_response(
    spec: Spec,
    operation: Operation,
    *,
    seed: int,
    path: str,
    preferred_status: int | None = None,
    preferred_example: str | None = None,
) -> MockResponse:
    """Build the mock response for one request.

    Bodies come from a named or first example when the spec has one, otherwise
    they are generated from the schema. Generated data is seeded from the method,
    the concrete path and the status, so ``GET /pets/1`` always returns the same pet.
    """
    responses = operation.responses
    key = choose_status(responses, preferred_status)
    if key is None:
        if preferred_status is not None:
            raise UndeclaredStatusError(preferred_status, sorted(responses))
        return MockResponse(200, None, None)
    status = preferred_status if preferred_status is not None else _status_code(key)

    response = spec.resolve(responses[key])
    content = response.get("content") if isinstance(response, dict) else None
    media_type = _choose_media_type(content or {})
    if status in NO_BODY_STATUSES or media_type is None or content is None:
        return MockResponse(status, None, None)

    media = spec.resolve(content[media_type])
    media = media if isinstance(media, dict) else {}
    body = _example_from_media(spec, media, preferred_example)
    if body is _MISSING:
        schema = media.get("schema")
        if schema is None:
            return MockResponse(status, None, None)
        generator = FakeGenerator(spec.resolve, derive_seed(seed, operation.method, path, key))
        body = generator.generate(schema)
    return MockResponse(status, body, media_type)


def respond_with(
    spec: Spec,
    operation: Operation,
    body: Any,
    *,
    status: int | None = None,
    headers: Mapping[str, str] | None = None,
) -> MockResponse:
    """Answer with a given body, using the status and media type the spec declares.

    ``status`` picks a declared response (e.g. 201); otherwise the default choice
    applies. A status declared without content gets no body.
    """
    responses = operation.responses
    key = str(status) if status is not None and str(status) in responses else None
    key = key or choose_status(responses)
    extra = dict(headers or {})
    if key is None:
        return MockResponse(200, body, "application/json", extra)
    code = _status_code(key)
    response = spec.resolve(responses[key])
    content = response.get("content") if isinstance(response, dict) else None
    media_type = _choose_media_type(content or {})
    if code in NO_BODY_STATUSES or media_type is None:
        return MockResponse(code, None, None, extra)
    return MockResponse(code, body, media_type, extra)
