from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from mockapi import __version__
from mockapi.cli import app

runner = CliRunner()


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
