"""Command-line interface: ``mockapi serve`` and ``mockapi validate``."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from mockapi import __version__
from mockapi.chaos import Chaos, parse_latency
from mockapi.server import RequestRecord, create_app
from mockapi.spec import Spec, SpecError, load_spec
from mockapi.stateful import StatefulApi

app = typer.Typer(
    name="mockapi",
    help="Turn an OpenAPI spec into a working mock server.",
    no_args_is_help=True,
    add_completion=False,
)

SpecPath = Annotated[
    Path,
    typer.Argument(
        help="Path to an OpenAPI 3.x spec (YAML or JSON).",
        exists=True,
        dir_okay=False,
        readable=True,
    ),
]

_METHOD_COLOURS = {
    "GET": typer.colors.BLUE,
    "POST": typer.colors.GREEN,
    "PUT": typer.colors.YELLOW,
    "PATCH": typer.colors.YELLOW,
    "DELETE": typer.colors.RED,
}


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"mockapi {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Turn an OpenAPI spec into a working mock server."""
    # Never crash on a console that can't print a symbol such as a check mark.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")


def _fail(message: str) -> None:
    typer.secho(f"✗ {message}", fg=typer.colors.RED, err=True)


def _load_checked(path: Path) -> Spec:
    try:
        spec = load_spec(path)
    except SpecError as exc:
        _fail(str(exc))
        raise typer.Exit(1) from exc
    problems = spec.broken_refs()
    for problem in problems:
        _fail(problem)
    if problems:
        raise typer.Exit(1)
    return spec


def _print_routes(spec: Spec) -> None:
    width = max((len(op.path) for op in spec.operations), default=0)
    for op in spec.operations:
        method = typer.style(op.method.ljust(7), fg=_METHOD_COLOURS.get(op.method), bold=True)
        suffix = typer.style(f"  {op.operation_id}", dim=True) if op.operation_id else ""
        path = op.path.ljust(width) if suffix else op.path
        typer.echo(f"  {method} {path}{suffix}")


def _log_request(record: RequestRecord) -> None:
    if record.status >= 500:
        colour = typer.colors.RED
    elif record.status >= 400:
        colour = typer.colors.YELLOW
    elif record.status >= 300:
        colour = typer.colors.CYAN
    else:
        colour = typer.colors.GREEN
    status = typer.style(str(record.status), fg=colour, bold=True)
    operation = typer.style(f"  {record.operation}", dim=True) if record.operation else ""
    typer.echo(f"{record.method:<7} {record.path}  {status}  {record.duration_ms:.1f}ms{operation}")


@app.command()
def serve(
    spec_path: SpecPath,
    host: Annotated[str, typer.Option(help="Interface to bind to.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", "-p", min=1, max=65535)] = 8080,
    seed: Annotated[
        int, typer.Option(help="Seed for generated data. Same seed, same responses.")
    ] = 0,
    no_validate: Annotated[
        bool,
        typer.Option("--no-validate", help="Accept requests that don't match the spec."),
    ] = False,
    stateful: Annotated[
        bool,
        typer.Option("--stateful", help="Remember items that clients create, update and delete."),
    ] = False,
    preload: Annotated[
        int,
        typer.Option(min=0, help="With --stateful, start each collection with N generated items."),
    ] = 0,
    latency: Annotated[
        str | None,
        typer.Option(help="Delay each response, e.g. 100ms, 50-200ms or 1-2s."),
    ] = None,
    error_rate: Annotated[
        float,
        typer.Option(min=0.0, max=1.0, help="Fail this share of requests with a 5xx, e.g. 0.05."),
    ] = 0.0,
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="Don't log requests.")] = False,
) -> None:
    """Start a mock server for a spec."""
    if preload and not stateful:
        raise typer.BadParameter("--preload needs --stateful", param_hint="--preload")
    try:
        latency_ms = parse_latency(latency) if latency else (0.0, 0.0)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--latency") from exc
    chaos = Chaos(latency_ms=latency_ms, error_rate=error_rate, seed=seed)
    spec = _load_checked(spec_path)
    typer.secho(
        f"✓ Loaded {len(spec.operations)} operations from {spec_path.name}",
        fg=typer.colors.GREEN,
    )
    _print_routes(spec)

    settings = [f"seed {seed}", f"validation {'off' if no_validate else 'on'}"]
    api = None
    if stateful:
        api = StatefulApi(spec, seed=seed)
        loaded = api.preload(preload)
        settings.append("stateful")
        _print_collections(api, loaded)
    settings.extend(chaos.describe())

    typer.secho(
        f"\nListening on http://{host}:{port}  ({', '.join(settings)}, Ctrl+C to stop)",
        bold=True,
    )
    application = create_app(
        spec,
        seed=seed,
        validate=not no_validate,
        stateful=api,
        chaos=chaos,
        logger=None if quiet else _log_request,
    )
    uvicorn.run(application, host=host, port=port, log_level="warning", access_log=False)


def _print_collections(api: StatefulApi, loaded: dict[str, int]) -> None:
    if not api.resources:
        typer.secho("\n! No collections found: every response is generated.", fg="yellow")
        return
    typer.echo("\nCollections:")
    for resource in api.resources:
        id_info = f"{resource.id_field or resource.id_param}: {resource.id_type}"
        count = loaded.get(resource.collection_path)
        items = f", {count} items preloaded" if count else ""
        typer.echo(f"  {resource.collection_path}  ({id_info}{items})")


@app.command()
def validate(spec_path: SpecPath) -> None:
    """Check that a spec loads and every $ref resolves."""
    spec = _load_checked(spec_path)
    title = f"{spec.title} {spec.version}".strip()
    typer.secho(
        f"✓ {title}: {len(spec.operations)} operations, all references resolve",
        fg=typer.colors.GREEN,
    )
    _print_routes(spec)
