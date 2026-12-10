"""The ASGI application that serves mock responses for a spec."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from mockapi.chaos import Chaos
from mockapi.media import is_json
from mockapi.responses import (
    PROBLEM_JSON,
    MockResponse,
    UndeclaredStatusError,
    build_response,
    problem_body,
)
from mockapi.routing import Router
from mockapi.spec import HTTP_METHODS, Operation, Spec
from mockapi.stateful import StatefulApi
from mockapi.validation import Issue, RequestData, RequestValidator

_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


@dataclass(frozen=True)
class RequestRecord:
    method: str
    path: str
    status: int
    operation: str | None
    duration_ms: float


RequestLogger = Callable[[RequestRecord], None]


def parse_prefer(header: str | None) -> tuple[int | None, str | None]:
    """Read ``code`` and ``example`` from a ``Prefer`` header, e.g. ``code=404``."""
    code: int | None = None
    example: str | None = None
    for part in re.split(r"[;,]", header or ""):
        key, _, value = part.partition("=")
        key, value = key.strip().lower(), value.strip().strip('"')
        if key == "code" and value.isdigit():
            code = int(value)
        elif key == "example" and value:
            example = value
    return code, example


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, default=str).encode()


def problem(
    status: int,
    detail: str,
    *,
    issues: tuple[Issue, ...] = (),
    headers: Mapping[str, str] | None = None,
) -> Response:
    """An RFC 9457 problem details response; ``errors`` lists validation issues."""
    body = problem_body(status, detail, [issue.as_dict() for issue in issues])
    return Response(_json_bytes(body), status_code=status, media_type=PROBLEM_JSON, headers=headers)


def _render(mock: MockResponse, label: str) -> Response:
    headers = {**mock.headers, "X-Mock-Operation": label}
    if mock.media_type is None:
        return Response(status_code=mock.status, headers=headers)
    if not is_json(mock.media_type) and isinstance(mock.body, str):
        content = mock.body.encode()
    else:
        content = _json_bytes(mock.body)
    return Response(content, status_code=mock.status, media_type=mock.media_type, headers=headers)


async def _request_data(request: Request, path_params: dict[str, str]) -> RequestData:
    query: dict[str, list[str]] = {}
    for key, value in request.query_params.multi_items():
        query.setdefault(key, []).append(value)
    headers: dict[str, list[str]] = {}
    # items() keeps repeated headers; Starlette lower-cases the names.
    for key, value in request.headers.items():
        headers.setdefault(key, []).append(value)
    return RequestData(
        path_params=path_params,
        query=query,
        headers=headers,
        cookies=dict(request.cookies),
        content_type=request.headers.get("content-type"),
        body=await request.body(),
    )


def _json_body(data: RequestData) -> Any:
    """The parsed JSON body, or None when there is none or it isn't JSON."""
    if not data.body:
        return None
    try:
        return json.loads(data.body)
    except ValueError:
        return None


def create_app(
    spec: Spec,
    *,
    seed: int = 0,
    validate: bool = True,
    stateful: StatefulApi | None = None,
    chaos: Chaos | None = None,
    logger: RequestLogger | None = None,
) -> Starlette:
    """Build the mock server.

    Pass a ``StatefulApi`` to remember what clients create, update and delete;
    without one, every response is generated from the spec alone. Pass a
    ``Chaos`` to delay responses and inject failures.
    """
    router = Router(spec.operations)
    validator = RequestValidator(spec) if validate else None

    async def dispatch(request: Request) -> tuple[Response, str | None]:
        path = request.url.path
        match = router.match(request.method, path)
        if match is None:
            return problem(404, f"No operation matches {request.method} {path}"), None
        if match.operation is None:
            allow = ", ".join(match.route.allowed_methods)
            detail = f"{request.method} is not defined for {match.route.template}"
            return problem(405, detail, headers={"Allow": allow}), None

        operation = match.operation
        label = operation.label
        data = await _request_data(request, match.params)
        if validator is not None:
            failure = validator.validate(operation, data)
            if failure is not None:
                detail = f"The request does not match the spec for {label}"
                return problem(failure.status, detail, issues=failure.issues), label

        code, example = parse_prefer(request.headers.get("prefer"))
        # Injected before the store is touched: a failed request changes nothing.
        if chaos is not None and code is None and chaos.should_fail():
            status = chaos.failure_status(operation.responses)
            return _injected_failure(operation, status, path), label
        # A Prefer header asks for a specific declared response, so it bypasses the store.
        if stateful is not None and code is None and example is None:
            body = _json_body(data) if operation.method in _BODY_METHODS else None
            stored = stateful.respond(operation, path, match.params, data.query, body)
            if stored is not None:
                return _render(stored, label), label
        try:
            mock = build_response(
                spec,
                operation,
                seed=seed,
                path=path,
                preferred_status=code,
                preferred_example=example,
            )
        except UndeclaredStatusError as exc:
            return problem(400, str(exc)), label
        return _render(mock, label), label

    def _injected_failure(operation: Operation, status: int, path: str) -> Response:
        try:
            mock = build_response(spec, operation, seed=seed, path=path, preferred_status=status)
            response = _render(mock, operation.label)
        except UndeclaredStatusError:
            response = problem(status, "Failure injected by --error-rate")
        response.headers["X-Mock-Chaos"] = "error"
        return response

    async def handle(request: Request) -> Response:
        started = time.perf_counter()
        response, label = await dispatch(request)
        if chaos is not None:
            delay = chaos.delay_seconds()
            if delay > 0:
                await asyncio.sleep(delay)  # Yields, so other requests are served meanwhile.
        if logger is not None:
            elapsed_ms = (time.perf_counter() - started) * 1000
            path = request.url.path
            logger(RequestRecord(request.method, path, response.status_code, label, elapsed_ms))
        return response

    methods = [m.upper() for m in HTTP_METHODS]
    return Starlette(routes=[Route("/{path:path}", handle, methods=methods)])
