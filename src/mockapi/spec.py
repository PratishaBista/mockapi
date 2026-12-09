"""Loading OpenAPI 3.x documents and resolving their local ``$ref`` pointers."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


class SpecError(Exception):
    """Raised when a spec cannot be loaded or used."""


class _SpecLoader(yaml.SafeLoader):
    """A SafeLoader that keeps timestamps as plain strings.

    PyYAML turns an unquoted ``2024-01-01`` into a ``datetime.date``, which would
    make spec examples impossible to serialise as JSON.
    """


_SpecLoader.yaml_implicit_resolvers = {
    first_char: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first_char, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


@dataclass(frozen=True)
class Operation:
    """One HTTP method on one path template, e.g. ``GET /pets/{petId}``."""

    method: str
    path: str
    operation_id: str | None
    summary: str | None
    responses: dict[str, Any]

    @property
    def label(self) -> str:
        return self.operation_id or f"{self.method} {self.path}"


class Spec:
    """A parsed OpenAPI document plus the operations it declares."""

    def __init__(self, document: dict[str, Any]) -> None:
        self.document = document
        info = document.get("info")
        info = info if isinstance(info, dict) else {}
        self.title = str(info.get("title", "Untitled API"))
        self.version = str(info.get("version", ""))
        self.operations = self._collect_operations()

    def lookup(self, ref: str) -> Any:
        """Return the node a local JSON Pointer reference (``#/a/b``) points to."""
        if not ref.startswith("#/"):
            raise SpecError(f"only local $refs are supported (got {ref!r})")
        node: Any = self.document
        for raw in ref[2:].split("/"):
            part = raw.replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict) and part in node:
                node = node[part]
            elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
                node = node[int(part)]
            else:
                raise SpecError(f"unresolvable $ref: {ref}")
        return node

    def resolve(self, node: Any) -> Any:
        """Follow ``$ref`` chains until reaching a node that is not a reference."""
        seen: set[str] = set()
        while isinstance(node, dict) and isinstance(node.get("$ref"), str):
            ref = node["$ref"]
            if ref in seen:
                raise SpecError(f"circular $ref chain through {ref}")
            seen.add(ref)
            node = self.lookup(ref)
        return node

    def broken_refs(self) -> list[str]:
        """Describe every ``$ref`` in the document that does not resolve."""
        problems: list[str] = []
        for ref in sorted(set(_iter_refs(self.document))):
            try:
                self.resolve({"$ref": ref})
            except SpecError as exc:
                problems.append(str(exc))
        return problems

    def _collect_operations(self) -> list[Operation]:
        paths = self.document.get("paths") or {}
        if not isinstance(paths, dict):
            raise SpecError("'paths' must be a mapping")
        operations: list[Operation] = []
        for template, raw_item in paths.items():
            if not isinstance(template, str) or not template.startswith("/"):
                raise SpecError(f"path {template!r} must start with '/'")
            item = self.resolve(raw_item)
            if not isinstance(item, dict):
                raise SpecError(f"path item for {template} must be a mapping")
            for method in HTTP_METHODS:
                op = item.get(method)
                if op is None:
                    continue
                if not isinstance(op, dict):
                    raise SpecError(f"{method.upper()} {template} must be a mapping")
                responses = op.get("responses") or {}
                if not isinstance(responses, dict):
                    raise SpecError(f"responses of {method.upper()} {template} must be a mapping")
                operations.append(
                    Operation(
                        method=method.upper(),
                        path=template,
                        operation_id=op.get("operationId"),
                        summary=op.get("summary"),
                        # YAML reads an unquoted `200:` as an int key; normalise to str.
                        responses={str(code): value for code, value in responses.items()},
                    )
                )
        return operations


def _iter_refs(node: Any) -> Iterator[str]:
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            ref = current.get("$ref")
            if isinstance(ref, str):
                yield ref
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)


def parse_spec(text: str, *, json_format: bool = False, source: str = "<string>") -> Spec:
    """Parse an OpenAPI document from YAML (default) or JSON text."""
    try:
        document = json.loads(text) if json_format else yaml.load(text, Loader=_SpecLoader)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        kind = "JSON" if json_format else "YAML"
        raise SpecError(f"{source} is not valid {kind}: {exc}") from exc
    if not isinstance(document, dict):
        raise SpecError(f"{source} does not contain an OpenAPI document")
    if not str(document.get("openapi", "")).startswith("3."):
        if "swagger" in document:
            raise SpecError("Swagger 2.0 specs are not supported; convert to OpenAPI 3.x first")
        raise SpecError(f"{source} is missing an 'openapi: 3.x' version field")
    return Spec(document)


def load_spec(path: Path) -> Spec:
    """Load an OpenAPI document from a ``.yaml``, ``.yml`` or ``.json`` file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SpecError(f"cannot read {path}: {exc.strerror or exc}") from exc
    return parse_spec(text, json_format=path.suffix.lower() == ".json", source=path.name)
