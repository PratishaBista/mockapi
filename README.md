# mockapi

A command-line mock server for OpenAPI 3.x specs. Point it at a spec and get a working API,
so you can build against it before the real backend exists.

## Features

- Returns the spec's examples, or generates data that matches the schema
- Validates requests and returns clear errors
- Optional stateful mode, so created items can be read, updated and deleted
- Simulates slow and failing responses
- Same seed, same data

## Installation

Requires Python 3.11+.

```bash
uv tool install git+https://github.com/PratishaBista/mockapi
```

## Usage

```bash
mockapi serve openapi.yaml
mockapi validate openapi.yaml
```

| Option | Description | Default |
|---|---|---|
| `--port`, `-p` | Port to listen on | `8080` |
| `--host` | Interface to bind to | `127.0.0.1` |
| `--seed` | Seed for generated data | `0` |
| `--stateful` | Remember created, updated and deleted items | off |
| `--preload N` | Start with N items per collection (needs `--stateful`) | `0` |
| `--latency` | Delay responses, e.g. `100ms` or `50-200ms` | none |
| `--error-rate` | Share of requests that fail with a 5xx, from 0 to 1 | `0` |
| `--no-validate` | Accept requests that don't match the spec | off |
| `--quiet`, `-q` | Don't log requests | off |

To pick a specific response, send a `Prefer` header:

```bash
curl -H "Prefer: code=404" http://127.0.0.1:8080/pets/1
```

## Example

Using the sample spec in this repository:

```bash
uv run mockapi serve testdata/petstore.yaml --stateful
```

```bash
curl -X POST http://127.0.0.1:8080/pets \
  -H "Content-Type: application/json" \
  -d '{"name": "Rex", "species": "dog"}'

curl http://127.0.0.1:8080/pets/1
```

## Development

```bash
uv sync
uv run pytest
uv run ruff check .
uv run mypy
```
