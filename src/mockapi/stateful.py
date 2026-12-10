"""Stateful mode: create, read, list, replace, update and delete stored items."""

from __future__ import annotations

import random
import uuid
from collections.abc import Mapping
from typing import Any

from mockapi.fake import FakeGenerator, derive_seed
from mockapi.resources import Resource, find_resources, success_schema
from mockapi.responses import (
    PROBLEM_JSON,
    MockResponse,
    build_response,
    problem_body,
    respond_with,
)
from mockapi.spec import Operation, Spec
from mockapi.store import Store


def _normalise(path: str) -> str:
    return path.rstrip("/") or "/"


class StatefulApi:
    """Answers requests on inferred collections from a ``Store``.

    ``respond`` returns None for requests it does not handle (paths that are
    not collections, or methods with no stateful meaning), so the caller can
    fall back to a stateless mock response.
    """

    def __init__(self, spec: Spec, *, seed: int = 0) -> None:
        self._spec = spec
        self._seed = seed
        self.store = Store()
        self.resources = find_resources(spec)
        self._routes: dict[str, tuple[Resource, str]] = {}
        for resource in self.resources:
            self._routes[resource.collection_path] = (resource, "collection")
            self._routes[resource.item_path] = (resource, "item")

    def preload(self, count: int) -> dict[str, int]:
        """Create ``count`` generated items in each top-level collection."""
        loaded: dict[str, int] = {}
        for resource in self.resources:
            if "{" in resource.collection_path:
                continue  # Nested collections exist per parent; there is no single one.
            for _ in range(count):
                self._insert(resource, resource.collection_path, None)
            loaded[resource.collection_path] = count
        return loaded

    def respond(
        self,
        operation: Operation,
        path: str,
        params: Mapping[str, str],
        query: Mapping[str, list[str]],
        body: Any,
    ) -> MockResponse | None:
        route = self._routes.get(_normalise(operation.path))
        if route is None:
            return None
        resource, kind = route
        path = _normalise(path)
        method = operation.method

        if kind == "collection":
            if method == "POST":
                item_id, item = self._insert(resource, path, body)
                location = f"{path}/{item_id}"
                return respond_with(
                    self._spec,
                    operation,
                    self._present(resource, item),
                    status=201,
                    headers={"Location": location},
                )
            if method == "GET" and self._lists_items(operation):
                items = [self._present(resource, i) for i in self.store.list(path)]
                return respond_with(self._spec, operation, items[: _limit(query, len(items))])
            return None

        collection = path.rpartition("/")[0] or "/"
        item_id = self._key(resource, params.get(resource.id_param, ""))
        existing = self.store.get(collection, item_id)
        if method not in ("GET", "PUT", "PATCH", "DELETE"):
            return None
        if existing is None:
            return self._not_found(operation, path)
        if method == "GET":
            return respond_with(self._spec, operation, self._present(resource, existing))
        if method == "DELETE":
            self.store.delete(collection, item_id)
            return respond_with(self._spec, operation, self._present(resource, existing))

        if method == "PUT":
            updated = dict(body) if isinstance(body, dict) else {}
        else:  # PATCH, with JSON Merge Patch semantics: null removes a field.
            updated = dict(existing)
            for key, value in (body if isinstance(body, dict) else {}).items():
                if value is None:
                    updated.pop(key, None)
                else:
                    updated[key] = value
        for name in resource.read_only:  # The server owns these; clients can't change them.
            if name in existing:
                updated[name] = existing[name]
        if resource.id_field is not None:
            updated[resource.id_field] = existing.get(resource.id_field)
        self.store.put(collection, item_id, updated)
        return respond_with(self._spec, operation, self._present(resource, updated))

    def _insert(self, resource: Resource, collection: str, body: Any) -> tuple[Any, dict[str, Any]]:
        number = self.store.count_created(collection)
        new_id = self._new_id(resource, collection, number)
        seed = derive_seed(self._seed, "item", collection, str(number))
        generated = FakeGenerator(self._spec.resolve, seed).generate(resource.item_schema)
        item: dict[str, Any] = dict(generated) if isinstance(generated, dict) else {}
        if isinstance(body, dict):
            item.update(body)
            for name in resource.read_only:  # Server-owned fields ignore client values.
                if isinstance(generated, dict) and name in generated:
                    item[name] = generated[name]
        if resource.id_field is not None:
            item[resource.id_field] = new_id
        self.store.put(collection, str(new_id), item)
        return new_id, item

    def _new_id(self, resource: Resource, collection: str, number: int) -> Any:
        if resource.id_type == "uuid":
            rng = random.Random(derive_seed(self._seed, "id", collection, str(number)))
            return str(uuid.UUID(int=rng.getrandbits(128), version=4))
        next_id = self.store.next_integer_id(collection)
        return next_id if resource.id_type == "integer" else str(next_id)

    def _key(self, resource: Resource, raw: str) -> str:
        if resource.id_type == "integer" and raw.lstrip("+-").isdigit():
            return str(int(raw))  # /pets/007 is pet 7.
        return raw

    def _lists_items(self, operation: Operation) -> bool:
        schema = self._spec.resolve(success_schema(self._spec, operation))
        return isinstance(schema, dict) and schema.get("type") == "array"

    def _present(self, resource: Resource, item: dict[str, Any]) -> dict[str, Any]:
        """The item as clients see it: writeOnly fields are never returned."""
        return {k: v for k, v in item.items() if k not in resource.write_only}

    def _not_found(self, operation: Operation, path: str) -> MockResponse:
        if "404" in operation.responses or "4XX" in operation.responses:
            return build_response(
                self._spec, operation, seed=self._seed, path=path, preferred_status=404
            )
        return MockResponse(404, problem_body(404, f"No item at {path}"), PROBLEM_JSON)


def _limit(query: Mapping[str, list[str]], default: int) -> int:
    values = query.get("limit") or []
    return int(values[0]) if values and values[0].isdigit() else default
