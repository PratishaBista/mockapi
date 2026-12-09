from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from mockapi.spec import Spec, load_spec

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOTS = Path(__file__).resolve().parent / "snapshots"


@pytest.fixture(scope="session")
def petstore_path() -> Path:
    return ROOT / "testdata" / "petstore.yaml"


@pytest.fixture(scope="session")
def spec(petstore_path: Path) -> Spec:
    return load_spec(petstore_path)


def assert_snapshot(name: str, value: Any) -> None:
    """Compare ``value`` with ``tests/snapshots/<name>.json``.

    Run with ``UPDATE_SNAPSHOTS=1`` to (re)write snapshots after an intended change.
    """
    path = SNAPSHOTS / f"{name}.json"
    rendered = json.dumps(value, indent=2, ensure_ascii=False) + "\n"
    if os.environ.get("UPDATE_SNAPSHOTS"):
        path.parent.mkdir(exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
        return
    assert path.exists(), f"missing snapshot {path.name}; run with UPDATE_SNAPSHOTS=1"
    assert path.read_text(encoding="utf-8") == rendered
