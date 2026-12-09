"""Matching request paths against OpenAPI path templates such as ``/pets/{petId}``."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from mockapi.spec import Operation

_PARAM = re.compile(r"\{([^{}/]+)\}")


@dataclass(frozen=True)
class Route:
    template: str
    pattern: re.Pattern[str]
    param_names: tuple[str, ...]
    operations: dict[str, Operation]

    @property
    def allowed_methods(self) -> list[str]:
        return sorted(self.operations)


@dataclass(frozen=True)
class Match:
    """A path that matched a route. ``operation`` is None if the method is not allowed."""

    route: Route
    operation: Operation | None
    params: dict[str, str]


def _normalise(path: str) -> str:
    return path.rstrip("/") or "/"


def compile_template(template: str) -> tuple[re.Pattern[str], tuple[str, ...]]:
    """Compile a path template into a regex. A parameter never spans a ``/``."""
    template = _normalise(template)
    names: list[str] = []
    parts: list[str] = []
    pos = 0
    for m in _PARAM.finditer(template):
        parts.append(re.escape(template[pos : m.start()]))
        # Groups are numbered because parameter names need not be valid identifiers.
        parts.append(f"(?P<p{len(names)}>[^/]+)")
        names.append(m.group(1))
        pos = m.end()
    parts.append(re.escape(template[pos:]))
    return re.compile("".join(parts)), tuple(names)


def _specificity(template: str) -> tuple[int, ...]:
    """Sort key: segment by segment, a literal segment ranks before a templated one.

    OpenAPI requires ``/pets/mine`` to win over ``/pets/{petId}``.
    """
    return tuple(1 if _PARAM.search(seg) else 0 for seg in _normalise(template).split("/"))


class Router:
    def __init__(self, operations: Iterable[Operation]) -> None:
        grouped: dict[str, dict[str, Operation]] = {}
        for op in operations:
            grouped.setdefault(_normalise(op.path), {})[op.method] = op
        routes = []
        for template, ops in grouped.items():
            pattern, names = compile_template(template)
            routes.append(Route(template, pattern, names, ops))
        routes.sort(key=lambda r: (_specificity(r.template), r.template))
        self.routes: tuple[Route, ...] = tuple(routes)

    def match(self, method: str, path: str) -> Match | None:
        """Find the most specific route that matches the path and supports the method.

        Returns None when no route matches the path at all, and a Match without an
        operation when routes match the path but none of them supports the method.
        """
        path = _normalise(path)
        method = method.upper()
        method_not_allowed: Match | None = None
        for route in self.routes:
            m = route.pattern.fullmatch(path)
            if m is None:
                continue
            params = {name: m.group(f"p{i}") for i, name in enumerate(route.param_names)}
            op = route.operations.get(method)
            if op is None and method == "HEAD":
                op = route.operations.get("GET")
            if op is not None:
                return Match(route, op, params)
            if method_not_allowed is None:
                method_not_allowed = Match(route, None, params)
        return method_not_allowed
