from __future__ import annotations

from mockapi.store import Store


def test_put_get_list_delete() -> None:
    store = Store()
    store.put("/pets", "1", {"name": "Rex"})
    store.put("/pets", "2", {"name": "Miso"})
    assert store.get("/pets", "1") == {"name": "Rex"}
    assert store.list("/pets") == [{"name": "Rex"}, {"name": "Miso"}]
    assert store.delete("/pets", "1")
    assert not store.delete("/pets", "1")
    assert store.get("/pets", "1") is None


def test_collections_are_separate() -> None:
    store = Store()
    store.put("/owners/1/pets", "1", "a")
    assert store.list("/owners/2/pets") == []


def test_integer_ids_count_up_and_are_never_reused() -> None:
    store = Store()
    assert store.next_integer_id("/pets") == 1
    store.put("/pets", "1", {})
    assert store.next_integer_id("/pets") == 2
    store.put("/pets", "2", {})
    store.delete("/pets", "2")
    assert store.next_integer_id("/pets") == 3


def test_integer_ids_skip_past_existing_keys() -> None:
    store = Store()
    store.put("/pets", "41", {})
    assert store.next_integer_id("/pets") == 42


def test_count_created() -> None:
    store = Store()
    assert [store.count_created("/pets") for _ in range(3)] == [1, 2, 3]
    assert store.count_created("/owners") == 1
