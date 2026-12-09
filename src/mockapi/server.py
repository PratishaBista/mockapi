"""The ASGI application that serves mock responses for a spec."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from mockapi.responses import MockResponse, UndeclaredStatusError, build_response
from mockapi.routing import Router
from mockapi.spec import HTTP_METHODS, Spec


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


def _is_json(media_type: str) -> bool:
    return media_type == "application/json" or media_type.endswith("+json")


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, default=str).encode()


def _error(status: int, error: str, detail: str, headers: dict[str, str] | None = None) -> Response:
    body = _json_bytes({"error": error, "detail": detail})
    return Response(body, status_code=status, media_type="application/json", headers=headers)


def _render(mock: MockResponse, label: str) -> Response:
    headers = {"X-Mock-Operation": label}
    if mock.media_type is None:
        return Response(status_code=mock.status, headers=headers)
    if not _is_json(mock.media_type) and isinstance(mock.body, str):
        content = mock.body.encode()
    else:
        content = _json_bytes(mock.body)
    return Response(content, status_code=mock.status, media_type=mock.media_type, headers=headers)


def create_app(spec: Spec, *, seed: int = 0, logger: RequestLogger | None = None) -> Starlette:
    router = Router(spec.operations)

    def dispatch(request: Request) -> tuple[Response, str | None]:
        path = request.url.path
        match = router.match(request.method, path)
        if match is None:
            return _error(404, "not_found", f"No operation matches {request.method} {path}"), None
        if match.operation is None:
            allow = ", ".join(match.route.allowed_methods)
            detail = f"{request.method} is not defined for {match.route.template}"
            return _error(405, "method_not_allowed", detail, {"Allow": allow}), None

        label = match.operation.label
        code, example = parse_prefer(request.headers.get("prefer"))
        try:
            mock = build_response(
                spec,
                match.operation,
                seed=seed,
                path=path,
                preferred_status=code,
                preferred_example=example,
            )
        except UndeclaredStatusError as exc:
            return _error(400, "undeclared_status", str(exc)), label
        return _render(mock, label), label

    async def handle(request: Request) -> Response:
        started = time.perf_counter()
        response, label = dispatch(request)
        if logger is not None:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger(
                RequestRecord(
                    request.method, request.url.path, response.status_code, label, elapsed_ms
                )
            )
        return response

    methods = [m.upper() for m in HTTP_METHODS]
    return Starlette(routes=[Route("/{path:path}", handle, methods=methods)])
