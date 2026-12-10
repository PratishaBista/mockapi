from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient
from typer.testing import CliRunner

from mockapi import __version__
from mockapi.cli import app

runner = CliRunner()


def plain(output: str) -> str:
    """Usage errors as plain text.

    Typer draws usage errors with Rich, and on CI (GITHUB_ACTIONS is set) it
    forces colour codes and a box, which can wrap a message across lines.
    """
    text = re.sub(r"\x1b\[[0-9;]*m", "", output)
    text = re.sub(r"[\u2500-\u257f]", " ", text)  # Box-drawing characters.
    return " ".join(text.split())


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"mockapi {__version__}"


def test_validate_accepts_a_good_spec(petstore_path: Path) -> None:
    result = runner.invoke(app, ["validate", str(petstore_path)])
    assert result.exit_code == 0, result.output
    assert "Pet Store 1.0.0: 7 operations" in result.output
    assert "/pets/{petId}" in result.output


def test_validate_reports_broken_refs(tmp_path: Path) -> None:
    spec = tmp_path / "broken.yaml"
    spec.write_text(
        "openapi: 3.0.3\n"
        "paths:\n"
        "  /x:\n"
        "    get:\n"
        "      responses:\n"
        "        '200': {$ref: '#/components/responses/Missing'}\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["validate", str(spec)])
    assert result.exit_code == 1
    assert "unresolvable $ref: #/components/responses/Missing" in result.output


def test_validate_rejects_swagger_2(tmp_path: Path) -> None:
    spec = tmp_path / "old.yaml"
    spec.write_text("swagger: '2.0'\npaths: {}\n", encoding="utf-8")
    result = runner.invoke(app, ["validate", str(spec)])
    assert result.exit_code == 1
    assert "Swagger 2.0" in result.output


def test_missing_file_is_a_usage_error(tmp_path: Path) -> None:
    result = runner.invoke(app, ["validate", str(tmp_path / "nope.yaml")])
    assert result.exit_code == 2


class FakeUvicorn:
    """Stands in for uvicorn.run, keeping the app instead of serving it."""

    def __init__(self) -> None:
        self.app: Any = None
        self.options: dict[str, Any] = {}

    def __call__(self, app: Any, **options: Any) -> None:
        self.app = app
        self.options = options


@pytest.fixture
def fake_uvicorn(monkeypatch: pytest.MonkeyPatch) -> FakeUvicorn:
    fake = FakeUvicorn()
    monkeypatch.setattr("mockapi.cli.uvicorn.run", fake)
    return fake


def test_serve_validates_by_default(petstore_path: Path, fake_uvicorn: FakeUvicorn) -> None:
    result = runner.invoke(app, ["serve", str(petstore_path), "--port", "9000"])
    assert result.exit_code == 0, result.output
    assert "http://127.0.0.1:9000  (seed 0, validation on" in result.output
    assert fake_uvicorn.options["port"] == 9000
    client = TestClient(fake_uvicorn.app)
    assert client.post("/pets", json={"species": "lizard"}).status_code == 400


def test_serve_without_validation(petstore_path: Path, fake_uvicorn: FakeUvicorn) -> None:
    result = runner.invoke(app, ["serve", str(petstore_path), "--no-validate", "--seed", "3"])
    assert result.exit_code == 0, result.output
    assert "(seed 3, validation off" in result.output
    client = TestClient(fake_uvicorn.app)
    assert client.post("/pets", json={"species": "lizard"}).status_code == 201


def test_serve_refuses_a_broken_spec(tmp_path: Path, fake_uvicorn: FakeUvicorn) -> None:
    spec = tmp_path / "old.yaml"
    spec.write_text("swagger: '2.0'\n", encoding="utf-8")
    result = runner.invoke(app, ["serve", str(spec)])
    assert result.exit_code == 1
    assert fake_uvicorn.app is None


def test_serve_stateful_with_preload(petstore_path: Path, fake_uvicorn: FakeUvicorn) -> None:
    result = runner.invoke(app, ["serve", str(petstore_path), "--stateful", "--preload", "3"])
    assert result.exit_code == 0, result.output
    assert "/pets  (id: integer, 3 items preloaded)" in result.output
    assert "validation on, stateful" in result.output
    client = TestClient(fake_uvicorn.app)
    assert [p["id"] for p in client.get("/pets").json()] == [1, 2, 3]
    assert client.post("/pets", json={"name": "Rex", "species": "dog"}).json()["id"] == 4


def test_preload_requires_stateful(petstore_path: Path, fake_uvicorn: FakeUvicorn) -> None:
    result = runner.invoke(app, ["serve", str(petstore_path), "--preload", "3"])
    assert result.exit_code == 2
    assert "--preload needs --stateful" in plain(result.output)
    assert fake_uvicorn.app is None


def test_serve_with_latency(petstore_path: Path, fake_uvicorn: FakeUvicorn) -> None:
    result = runner.invoke(app, ["serve", str(petstore_path), "--latency", "50-200ms"])
    assert result.exit_code == 0, result.output
    assert "validation on, latency 50-200ms" in result.output


def test_serve_rejects_bad_latency(petstore_path: Path, fake_uvicorn: FakeUvicorn) -> None:
    result = runner.invoke(app, ["serve", str(petstore_path), "--latency", "fast"])
    assert result.exit_code == 2
    assert "invalid latency 'fast'" in plain(result.output)


def test_serve_with_error_rate(petstore_path: Path, fake_uvicorn: FakeUvicorn) -> None:
    result = runner.invoke(app, ["serve", str(petstore_path), "--error-rate", "1"])
    assert result.exit_code == 0, result.output
    assert "errors 100%" in result.output
    assert TestClient(fake_uvicorn.app).get("/pets").status_code == 500


def test_serve_rejects_error_rate_above_one(petstore_path: Path, fake_uvicorn: FakeUvicorn) -> None:
    result = runner.invoke(app, ["serve", str(petstore_path), "--error-rate", "2"])
    assert result.exit_code == 2
