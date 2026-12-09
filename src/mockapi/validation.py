"""Validating requests against the operation they matched.

This module is independent of the web framework: the server converts each
request into a ``RequestData`` and gets back the problems found, if any.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft4Validator, Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError
from jsonschema.protocols import Validator

from mockapi.media import base_media_type, is_json, match_media_type
from mockapi.spec import Operation, Parameter, Spec

# Keywords whose value is a single schema, a list of schemas, or a map of schemas.
_SCHEMA_KEYWORDS = (
    "items", "additionalItems", "additionalProperties", "not", "contains",
    "propertyNames", "if", "then", "else", "unevaluatedItems", "unevaluatedProperties",
)  # fmt: skip
_SCHEMA_LIST_KEYWORDS = ("allOf", "anyOf", "oneOf", "prefixItems")
_SCHEMA_MAP_KEYWORDS = ("properties", "patternProperties", "dependentSchemas")
_INTEGER = re.compile(r"[+-]?\d+")


@dataclass(frozen=True)
class Issue:
    """One reason a request was rejected."""

    location: str  # path, query, header, cookie or body
    message: str
    name: str | None = None  # the parameter, for parameter issues
    pointer: str | None = None  # JSON Pointer to the offending value

    def as_dict(self) -> dict[str, str]:
        fields = (("in", self.location), ("name", self.name), ("pointer", self.pointer))
        result = {key: value for key, value in fields if value is not None}
        result["message"] = self.message
        return result


@dataclass(frozen=True)
class ValidationFailure:
    status: int
    issues: tuple[Issue, ...]


@dataclass(frozen=True)
class RequestData:
    """The parts of an HTTP request that validation looks at."""

    path_params: Mapping[str, str] = field(default_factory=dict)
    query: Mapping[str, list[str]] = field(default_factory=dict)
    headers: Mapping[str, list[str]] = field(default_factory=dict)  # lower-case names
    cookies: Mapping[str, str] = field(default_factory=dict)
    content_type: str | None = None
    body: bytes = b""


@dataclass
class _Definitions:
    """Referenced schemas collected while compiling one schema."""

    schemas: dict[str, Any] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)  # $ref -> definition name


class SchemaCompiler:
    """Turns OpenAPI schema objects into JSON Schema validators."""

    def __init__(self, spec: Spec) -> None:
        self._spec = spec
        self._is_31 = str(spec.document.get("openapi", "")).startswith("3.1")
        self._validator_cls: Any = Draft202012Validator if self._is_31 else Draft4Validator
        self._defs_keyword = "$defs" if self._is_31 else "definitions"
        # Checks every format jsonschema knows (date, uuid, email, ...), not only
        # those defined by draft 4, because OpenAPI 3.0 adds formats of its own.
        self._format_checker = FormatChecker()

    def compile(self, schema: Any, *, request: bool = True) -> Validator:
        """Compile a schema. With ``request``, readOnly properties are not required."""
        defs = _Definitions()
        root = self._convert(schema, defs, request)
        if defs.schemas:
            # Wrapped in allOf: in draft 4, keywords next to a top-level $ref are ignored.
            root = {"allOf": [root], self._defs_keyword: defs.schemas}
        validator: Validator = self._validator_cls(root, format_checker=self._format_checker)
        return validator

    def _convert(self, node: Any, defs: _Definitions, request: bool) -> Any:
        if not isinstance(node, dict):
            return node  # e.g. a boolean schema in OpenAPI 3.1
        ref = node.get("$ref")
        if isinstance(ref, str):
            return {"$ref": f"#/{self._defs_keyword}/{self._define(ref, defs, request)}"}

        out = dict(node)
        for key in _SCHEMA_KEYWORDS:
            if key in out:
                if isinstance(out[key], list):  # draft 4 tuple-style `items`
                    out[key] = [self._convert(sub, defs, request) for sub in out[key]]
                else:
                    out[key] = self._convert(out[key], defs, request)
        for key in _SCHEMA_LIST_KEYWORDS:
            if isinstance(out.get(key), list):
                out[key] = [self._convert(sub, defs, request) for sub in out[key]]
        for key in _SCHEMA_MAP_KEYWORDS:
            if isinstance(out.get(key), dict):
                out[key] = {k: self._convert(sub, defs, request) for k, sub in out[key].items()}

        if request and isinstance(out.get("required"), list):
            read_only = self._read_only_properties(node)
            required = [name for name in out["required"] if name not in read_only]
            if required:
                out["required"] = required
            else:
                del out["required"]
        if not self._is_31 and out.pop("nullable", False) is True:
            out = _allow_null(out)
        return out

    def _define(self, ref: str, defs: _Definitions, request: bool) -> str:
        name = defs.names.get(ref)
        if name is None:
            base = re.sub(r"[^A-Za-z0-9_.-]", "_", ref.removeprefix("#/"))
            name = base
            while name in defs.schemas:
                name += "_"
            defs.names[ref] = name
            defs.schemas[name] = {}  # Placeholder, so a recursive schema stops here.
            defs.schemas[name] = self._convert(self._spec.lookup(ref), defs, request)
        return name

    def _read_only_properties(self, schema: dict[str, Any]) -> set[str]:
        properties = schema.get("properties")
        if not isinstance(properties, dict):
            return set()
        return {
            name
            for name, sub in properties.items()
            if isinstance(resolved := self._spec.resolve(sub), dict) and resolved.get("readOnly")
        }


def _allow_null(schema: dict[str, Any]) -> dict[str, Any]:
    """Apply OpenAPI 3.0 ``nullable: true``, which JSON Schema has no keyword for."""
    kind = schema.get("type")
    if isinstance(kind, str):
        schema["type"] = [kind, "null"]
        if isinstance(schema.get("enum"), list) and None not in schema["enum"]:
            schema["enum"] = [*schema["enum"], None]
        return schema
    return {"anyOf": [{"type": "null"}, schema]}


def _pointer(error: ValidationError) -> str:
    return "".join(
        "/" + str(part).replace("~", "~0").replace("/", "~1") for part in error.absolute_path
    )


def _sorted_errors(validator: Validator, instance: Any) -> list[ValidationError]:
    errors: Iterable[ValidationError] = validator.iter_errors(instance)
    return sorted(errors, key=lambda e: ([str(p) for p in e.absolute_path], e.message))


class RequestValidator:
    """Checks requests against an operation's parameters and request body.

    Every schema is compiled once, up front, so a broken schema shows up at
    startup and no request pays the compilation cost.
    """

    def __init__(self, spec: Spec) -> None:
        self._spec = spec
        self._compiler = SchemaCompiler(spec)
        self._validators: dict[int, Validator] = {}
        for operation in spec.operations:
            for schema in self._schemas_of(operation):
                self._validator(schema)

    def validate(self, operation: Operation, request: RequestData) -> ValidationFailure | None:
        """Return why the request is invalid, or None if it is valid.

        An unsupported media type (415) is reported on its own; otherwise all
        parameter and body problems are collected into a single 400.
        """
        body_failure = self.check_body(operation, request)
        if body_failure is not None and body_failure.status == 415:
            return body_failure
        issues = [*self.check_parameters(operation, request)]
        if body_failure is not None:
            issues.extend(body_failure.issues)
        return ValidationFailure(400, tuple(issues)) if issues else None

    def check_body(self, operation: Operation, request: RequestData) -> ValidationFailure | None:
        body_spec = operation.request_body
        content = body_spec.get("content") if body_spec is not None else None
        if body_spec is None or not isinstance(content, dict) or not content:
            return None  # Bodies the spec does not describe are not checked.
        if not request.body:
            if body_spec.get("required"):
                return _failure(400, Issue("body", "request body is required"))
            return None

        expected = ", ".join(content)
        media_type = base_media_type(request.content_type)
        if media_type is None:
            message = f"missing Content-Type header; expected one of: {expected}"
            return _failure(415, Issue("body", message))
        key = match_media_type(media_type, content)
        if key is None:
            message = f"unsupported Content-Type '{media_type}'; expected one of: {expected}"
            return _failure(415, Issue("body", message))
        if not is_json(media_type):
            return None  # Only JSON bodies are checked against their schema.

        try:
            document = json.loads(request.body)
        except ValueError as exc:  # Includes UnicodeDecodeError.
            return _failure(400, Issue("body", f"body is not valid JSON: {exc}"))
        media = self._spec.resolve(content[key])
        schema = media.get("schema") if isinstance(media, dict) else None
        if schema is None:
            return None
        issues = tuple(
            Issue("body", error.message, pointer=_pointer(error))
            for error in _sorted_errors(self._validator(schema), document)
        )
        return ValidationFailure(400, issues) if issues else None

    def check_parameters(self, operation: Operation, request: RequestData) -> list[Issue]:
        issues: list[Issue] = []
        for param in operation.parameters:
            values = _raw_values(param, request)
            if not values:
                if param.required:
                    message = f"required {param.location} parameter is missing"
                    issues.append(Issue(param.location, message, name=param.name))
                continue
            if param.schema is None:
                continue
            value = self._decode(param, values)
            for error in _sorted_errors(self._validator(param.schema), value):
                pointer = _pointer(error) or None
                issues.append(Issue(param.location, error.message, param.name, pointer))
        return issues

    def _schemas_of(self, operation: Operation) -> list[Any]:
        schemas = [p.schema for p in operation.parameters if p.schema is not None]
        content = (operation.request_body or {}).get("content")
        if isinstance(content, dict):
            for media in content.values():
                resolved = self._spec.resolve(media)
                if isinstance(resolved, dict) and resolved.get("schema") is not None:
                    schemas.append(resolved["schema"])
        return schemas

    def _validator(self, schema: Any) -> Validator:
        # Schemas are nodes of the loaded document, which lives as long as the
        # validator, so their identity is a stable cache key.
        key = id(schema)
        if key not in self._validators:
            self._validators[key] = self._compiler.compile(schema)
        return self._validators[key]

    def _decode(self, param: Parameter, values: list[str]) -> Any:
        """Turn raw text into the declared type, so the schema can judge it.

        Text that does not fit the type is passed through unchanged, which makes
        the schema report a clear message such as "'abc' is not of type 'integer'".
        """
        schema = self._spec.resolve(param.schema)
        if _primary_type(schema) != "array":
            return _coerce(values[0], schema, self._spec)
        if param.location == "query" and param.explode:
            items = values  # ?tag=a&tag=b
        else:
            items = [item.strip() for value in values for item in value.split(",")]  # a,b
        item_schema = schema.get("items", {}) if isinstance(schema, dict) else {}
        return [_coerce(item, item_schema, self._spec) for item in items]


def _failure(status: int, issue: Issue) -> ValidationFailure:
    return ValidationFailure(status, (issue,))


def _raw_values(param: Parameter, request: RequestData) -> list[str]:
    if param.location == "path":
        value = request.path_params.get(param.name)
        return [] if value is None else [value]
    if param.location == "query":
        return list(request.query.get(param.name, []))
    if param.location == "header":
        return list(request.headers.get(param.name.lower(), []))
    cookie = request.cookies.get(param.name)
    return [] if cookie is None else [cookie]


def _primary_type(schema: Any) -> str | None:
    if not isinstance(schema, dict):
        return None
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), None)
    return kind if isinstance(kind, str) else None


def _coerce(raw: str, schema: Any, spec: Spec) -> Any:
    kind = _primary_type(spec.resolve(schema))
    if kind == "integer" and _INTEGER.fullmatch(raw):
        return int(raw)
    if kind == "number":
        if _INTEGER.fullmatch(raw):
            return int(raw)
        try:
            number = float(raw)
        except ValueError:
            return raw
        return number if math.isfinite(number) else raw
    if kind == "boolean" and raw in ("true", "false"):
        return raw == "true"
    return raw
