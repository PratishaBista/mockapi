"""In-memory storage for stateful mode."""

from __future__ import annotations

from typing import Any


class Store:
    """Items grouped by concrete collection path, e.g. ``/owners/7/pets``.

    No locking is needed: the server runs on a single asyncio event loop and
    no method here awaits, so one request's read-modify-write can never
    interleave with another's.
    """

    def __init__(self) -> None:
        self._collections: dict[str, dict[str, Any]] = {}
        self._created: dict[str, int] = {}
        self._highest_id: dict[str, int] = {}

    def list(self, collection: str) -> list[Any]:
        return list(self._collections.get(collection, {}).values())

    def get(self, collection: str, item_id: str) -> Any | None:
        return self._collections.get(collection, {}).get(item_id)

    def put(self, collection: str, item_id: str, item: Any) -> None:
        self._collections.setdefault(collection, {})[item_id] = item

    def delete(self, collection: str, item_id: str) -> bool:
        return self._collections.get(collection, {}).pop(item_id, None) is not None

    def next_integer_id(self, collection: str) -> int:
        """One more than the largest integer id ever issued, so ids are never reused."""
        numeric = [int(key) for key in self._collections.get(collection, {}) if key.isdigit()]
        next_id = max([*numeric, self._highest_id.get(collection, 0)]) + 1
        self._highest_id[collection] = next_id
        return next_id

    def count_created(self, collection: str) -> int:
        """Record a creation and return how many items the collection has ever had."""
        self._created[collection] = self._created.get(collection, 0) + 1
        return self._created[collection]
