# SPDX-License-Identifier: Apache-2.0
"""Prepares the released OpenAPI document for the two generators.

Both clients are generated from the result, so it decides what is in them:
the operations a Partner Application may call, and nothing else.
"""

import argparse
import copy
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

# The JSON Schema name of each simple value.
TYPE_NAMES = {str: "string", bool: "boolean", int: "integer", float: "number", type(None): "null"}

PARTNER_SCHEME = "PartnerAuth"
ERROR_REF = "#/components/schemas/ErrorResponse"
METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

# Where a schema holds other schemas. Anything else in it (a default, an
# example) is data, and may hold a key called "enum" that means nothing here.
SCHEMA_KEYS = (
    *("items", "additionalProperties", "propertyNames", "contains"),
    *("unevaluatedItems", "unevaluatedProperties", "then", "else"),
)
SCHEMA_LISTS = ("anyOf", "oneOf", "allOf", "prefixItems")
SCHEMA_MAPS = ("properties", "patternProperties", "$defs", "dependentSchemas")
# Looser here means stricter outside: "not" any text refuses them all, and an
# "if" that is always true applies its "then" to every value.
CONDITIONS = ("not", "if")


class DocumentError(ValueError):
    """The document is not one the clients can be generated from."""


def prepare(document: dict[str, Any]) -> dict[str, Any]:
    """Return the partner part of the document, ready for both generators."""
    prepared = copy.deepcopy(document)
    default_security = prepared.pop("security", [])
    prepared["paths"] = _partner_paths(prepared, default_security)

    operations = [operation for _, _, operation in _operations(prepared["paths"])]
    if not operations:
        raise DocumentError(f"No operation names {PARTNER_SCHEME} in its security.")
    for operation in operations:
        _keep_success_answers(prepared, operation)
    _Loosener(prepared).loosen_answers(operations)
    _drop_unused_components(prepared)
    return prepared


def _partner_paths(document: dict[str, Any], default_security: Any) -> dict[str, Any]:
    kept: dict[str, Any] = {}
    seen: set[str] = set()
    for path, item in document.get("paths", {}).items():
        shared = {key: value for key, value in item.items() if key not in METHODS}
        partner: dict[str, Any] = {}
        for method in METHODS:
            if method not in item:
                continue
            operation = item[method]
            security = [
                requirement
                for requirement in operation.get("security", default_security)
                if PARTNER_SCHEME in requirement
            ]
            if not security:
                continue
            operation["security"] = security
            operation_id = operation.get("operationId")
            if not operation_id:
                raise DocumentError(f"{method.upper()} {path} has no operationId.")
            if operation_id in seen:
                raise DocumentError(f"Two partner operations are called {operation_id}.")
            seen.add(operation_id)
            partner[method] = operation
        if partner:
            kept[path] = shared | partner
    return kept


def _operations(paths: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    for path, item in paths.items():
        for method in METHODS:
            if method in item:
                yield path, method, item[method]


def _keep_success_answers(document: dict[str, Any], operation: dict[str, Any]) -> None:
    """Remove every other answer: the hand-written layer raises for them all.

    It reads one error shape, so a document with another one must not pass.
    """
    name = operation["operationId"]
    kept: dict[str, Any] = {}
    for status, answer in operation.get("responses", {}).items():
        if str(status).startswith("2"):
            kept[status] = answer
            continue
        for media_type, media in _resolve(document, answer).get("content", {}).items():
            if "json" in media_type and media.get("schema", {}).get("$ref") != ERROR_REF:
                raise DocumentError(f"{name} answers {status} with no ErrorResponse.")
    if not kept:
        raise DocumentError(f"{name} documents no success answer.")
    operation["responses"] = kept


def _resolve(document: dict[str, Any], value: dict[str, Any]) -> dict[str, Any]:
    """Follow references until something else comes."""
    seen: set[str] = set()
    while "$ref" in value:
        ref = value["$ref"]
        if ref in seen:
            raise DocumentError(f"{ref} refers to itself.")
        seen.add(ref)
        value = _target(document, ref)
    return value


def _target(document: dict[str, Any], ref: str) -> dict[str, Any]:
    if not ref.startswith("#/"):
        raise DocumentError(f"{ref} is not in this document.")
    parts = ref[2:].split("/")
    # Whole components are kept or dropped, and loosened once for every use.
    if len(parts) != 3 or parts[0] != "components":
        raise DocumentError(f"{ref} does not name a whole component.")
    found: Any = document
    for part in parts:
        key = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(found, dict) or key not in found:
            raise DocumentError(f"{ref} is not in the document.")
        found = found[key]
    if not isinstance(found, dict):
        raise DocumentError(f"{ref} is not an object.")
    return found


class _Loosener:
    """Lets every fixed value in an answer be any value of its own type.

    OPEN may add a value to a response enum at any time, and an installed
    client must not fail on one. A schema that requests use too is loosened
    with the rest: a request the server refuses is an error the platform can
    read, but a client that fails on a good answer is worse. A schema only
    requests use keeps its exact values.
    """

    def __init__(self, document: dict[str, Any]) -> None:
        self._document = document
        self._visited: set[str] = set()

    def loosen_answers(self, operations: list[dict[str, Any]]) -> None:
        for operation in operations:
            for answer in operation["responses"].values():
                self._loosen_answer(_resolve(self._document, answer))

    def _loosen_answer(self, answer: dict[str, Any]) -> None:
        for media in answer.get("content", {}).values():
            self._loosen_member(media, "schema")
        for header in answer.get("headers", {}).values():
            self._loosen_member(_resolve(self._document, header), "schema")

    def _loosen_member(self, holder: Any, key: Any) -> None:
        # A boolean is a schema too, and has nothing to loosen.
        if isinstance(holder, list) or key in holder:
            schema = holder[key]
            if isinstance(schema, dict):
                holder[key] = self._loosened(schema)

    def _loosened(self, schema: dict[str, Any]) -> dict[str, Any]:
        if "$ref" in schema:
            return self._loosened_reference(schema)
        if _is_fixed(schema):
            rest = {key: value for key, value in schema.items() if key not in ("enum", "const")}
            return _type_of(schema) | rest
        for key in CONDITIONS:
            if any(_references(schema.get(key))):
                # The component may be loosened for another place.
                raise DocumentError(f'A reference inside "{key}" cannot be kept exact.')
        for key in SCHEMA_KEYS:
            self._loosen_member(schema, key)
        for key in SCHEMA_LISTS:
            for index in range(len(schema.get(key, []))):
                self._loosen_member(schema[key], index)
        for key in SCHEMA_MAPS:
            for name in schema.get(key, {}):
                self._loosen_member(schema[key], name)
        return schema

    def _loosened_reference(self, schema: dict[str, Any]) -> dict[str, Any]:
        ref = schema["$ref"]
        target = _resolve(self._document, schema)
        if _is_fixed(target):
            # The named enum stays, so its known values keep their names.
            rest = {key: value for key, value in schema.items() if key != "$ref"}
            return {"anyOf": [{"$ref": ref}, _type_of(target)], **rest}
        if ref not in self._visited:
            self._visited.add(ref)
            self._loosened(_target(self._document, ref))
        return schema


def _is_fixed(schema: dict[str, Any]) -> bool:
    return "enum" in schema or "const" in schema


def _type_of(schema: dict[str, Any]) -> dict[str, Any]:
    if "type" in schema:
        return {"type": schema["type"]}
    values = schema["enum"] if "enum" in schema else [schema["const"]]
    unknown = [value for value in values if type(value) not in TYPE_NAMES]
    if unknown or not values:
        raise DocumentError("A fixed value is a list or an object, which has no simple type.")
    names = {TYPE_NAMES[type(value)] for value in values}
    if "number" in names:
        names.discard("integer")
    ordered = sorted(names)
    return {"type": ordered[0] if len(ordered) == 1 else ordered}


def _references(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        if isinstance(value.get("$ref"), str):
            yield value["$ref"]
        for inner in value.values():
            yield from _references(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _references(inner)


def _drop_unused_components(document: dict[str, Any]) -> None:
    reached: set[str] = set()
    waiting = list(_references(document["paths"]))
    while waiting:
        ref = waiting.pop()
        if ref not in reached:
            reached.add(ref)
            waiting.extend(_references(_target(document, ref)))
    schemes = {
        scheme
        for _, _, operation in _operations(document["paths"])
        for requirement in operation["security"]
        for scheme in requirement
    }
    kept: dict[str, Any] = {}
    for section, members in document.get("components", {}).items():
        used = {
            name: value
            for name, value in members.items()
            if f"#/components/{section}/{name}" in reached
            or (section == "securitySchemes" and name in schemes)
        }
        if used:
            kept[section] = used
    document["components"] = kept


def operation_ids(document: dict[str, Any]) -> list[str]:
    """The operation IDs of a prepared document, sorted."""
    return sorted(op["operationId"] for _, _, op in _operations(document["paths"]))


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path, help="the released openapi.json")
    parser.add_argument("output", type=Path, help="where to write the prepared document")
    options = parser.parse_args(arguments)
    try:
        prepared = prepare(json.loads(options.document.read_text(encoding="utf-8")))
    except DocumentError as error:
        print(f"prepare: {error}", file=sys.stderr)
        return 1
    options.output.write_text(
        json.dumps(prepared, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Kept {len(operation_ids(prepared))} partner operations.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
