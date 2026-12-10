"""Inferring REST collections, such as ``/pets`` and ``/pets/{petId}``, from a spec."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from mockapi.spec import Operation, Spec

_WHOLE_PARAM = re.compile(r"\{([^{}/]+)\}")


@dataclass(frozen=True)
class Resource:
    """A collection path and the item path beneath it."""

    collection_path: str  # /pets  (may itself contain parameters: /owners/{ownerId}/pets)
    item_path: str  # /pets/{petId}
    id_param: str  # petId
    id_field: str | None  # the item property holding the id, if there is one
    id_type: str  # integer, uuid or string
    item_schema: Any  # None when the spec describes no item body
    read_only: frozenset[str]
    write_only: frozenset[str]


def object_properties(spec: Spec, schema: Any) -> dict[str, Any]:
    """The resolved properties of an object schema, including those from ``allOf``."""
    schema = spec.resolve(schema)
    if not isinstance(schema, dict):
        return {}
    properties: dict[str, Any] = {}
    for part in schema.get("allOf") or []:
        properties.update(object_properties(spec, part))
    for name, sub in (schema.get("properties") or {}).items():
        properties[name] = spec.resolve(sub)
    return properties


def success_schema(spec: Spec, operation: Operation) -> Any:
    """The JSON schema of the operation's lowest declared 2xx response, if any."""
    for key in sorted(k for k in operation.responses if k.startswith("2")):
        response = spec.resolve(operation.responses[key])
        content = response.get("content") if isinstance(response, dict) else None
        if not isinstance(content, dict):
            continue
        for media_type, media in content.items():
            media = spec.resolve(media)
            if "json" in media_type and isinstance(media, dict) and "schema" in media:
                return media["schema"]
    return None


def _request_schema(spec: Spec, operation: Operation) -> Any:
    content = (operation.request_body or {}).get("content")
    if isinstance(content, dict):
        for media_type, media in content.items():
            media = spec.resolve(media)
            if "json" in media_type and isinstance(media, dict) and "schema" in media:
                return media["schema"]
    return None


def _item_schema(spec: Spec, collection: dict[str, Operation], item: dict[str, Operation]) -> Any:
    """Find the item's schema: from reading one, creating one, or replacing one."""
    candidates = [
        success_schema(spec, item["GET"]) if "GET" in item else None,
        success_schema(spec, collection["POST"]) if "POST" in collection else None,
        success_schema(spec, item["PUT"]) if "PUT" in item else None,
        _request_schema(spec, item["PUT"]) if "PUT" in item else None,
    ]
    for candidate in candidates:
        if candidate is not None:
            return candidate
    if "GET" in collection:
        listed = spec.resolve(success_schema(spec, collection["GET"]))
        if isinstance(listed, dict) and listed.get("type") == "array":
            return listed.get("items")
    return None


def _id_type(spec: Spec, schema: Any) -> str:
    schema = spec.resolve(schema)
    if not isinstance(schema, dict):
        return "string"
    if schema.get("type") == "integer":
        return "integer"
    if schema.get("format") == "uuid":
        return "uuid"
    return "string"


def find_resources(spec: Spec) -> list[Resource]:
    by_path: dict[str, dict[str, Operation]] = {}
    for op in spec.operations:
        by_path.setdefault(op.path.rstrip("/") or "/", {})[op.method] = op

    resources: list[Resource] = []
    for item_path, item_ops in by_path.items():
        parent, _, last = item_path.rpartition("/")
        param = _WHOLE_PARAM.fullmatch(last)
        if param is None or not parent or parent not in by_path:
            continue
        id_param = param.group(1)
        collection_ops = by_path[parent]
        item_schema = _item_schema(spec, collection_ops, item_ops)
        properties = object_properties(spec, item_schema)
        id_field = next((name for name in (id_param, "id") if name in properties), None)
        if id_field is not None:
            id_type = _id_type(spec, properties[id_field])
        else:
            id_type = _id_type(spec, _path_parameter_schema(item_ops.values(), id_param))
        resources.append(
            Resource(
                collection_path=parent,
                item_path=item_path,
                id_param=id_param,
                id_field=id_field,
                id_type=id_type,
                item_schema=item_schema,
                read_only=_flagged(properties, "readOnly"),
                write_only=_flagged(properties, "writeOnly"),
            )
        )
    return resources


def _flagged(properties: dict[str, Any], keyword: str) -> frozenset[str]:
    return frozenset(
        name for name, sub in properties.items() if isinstance(sub, dict) and sub.get(keyword)
    )


def _path_parameter_schema(operations: Iterable[Operation], name: str) -> Any:
    for op in operations:
        for param in op.parameters:
            if param.location == "path" and param.name == name:
                return param.schema
    return None
