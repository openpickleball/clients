# SPDX-License-Identifier: Apache-2.0
"""The places in a schema where loosening an answer takes more care."""

from typing import Any

import pytest

from tools.prepare import DocumentError, prepare

KIND = {"enum": ["a", "b"]}
TEXT = {"type": "string"}


def document(thing: dict[str, Any], **schemas: Any) -> dict[str, Any]:
    content = {"application/json": {"schema": {"$ref": "#/components/schemas/Thing"}}}
    read = {
        "operationId": "read_thing",
        "security": [{"PartnerAuth": []}],
        "responses": {"200": {"description": "OK", "content": content}},
    }
    return {
        "openapi": "3.1.0",
        "paths": {"/thing": {"get": read}},
        "components": {
            "schemas": {"Thing": thing, **schemas},
            "securitySchemes": {"PartnerAuth": {"type": "http", "scheme": "bearer"}},
        },
    }


def prepared_thing(thing: dict[str, Any], **schemas: Any) -> Any:
    return prepare(document(thing, **schemas))["components"]["schemas"]["Thing"]


@pytest.mark.parametrize(
    "ref",
    [
        "#/components/schemas/Other/properties/kind",
        "#/components/schemas/Thing/properties/name",
        "#/components/schemas/Other/$defs/Inner",
        "#/paths/~1thing/get",
        "#/components/schemas",
    ],
)
def test_refuses_a_reference_into_the_middle_of_something(ref: str) -> None:
    other = {"type": "object", "properties": {"kind": KIND}, "$defs": {"Inner": KIND}}
    thing = {"type": "object", "properties": {"name": TEXT, "kind": {"$ref": ref}}}

    with pytest.raises(DocumentError, match="component"):
        prepare(document(thing, Other=other))


@pytest.mark.parametrize("key", ["not", "if"])
def test_keeps_a_condition_exact(key: str) -> None:
    """Without its values, "not" refuses every text, and "if" is always true."""
    condition = {"properties": {"kind": {"const": "a"}}, "not": KIND}

    assert prepared_thing({"type": "object", key: condition})[key] == condition


@pytest.mark.parametrize("key", ["not", "if"])
def test_refuses_a_reference_inside_a_condition(key: str) -> None:
    """The component may be loosened for another place, and then the condition is too."""
    thing = {"type": "object", key: {"properties": {"kind": {"$ref": "#/components/schemas/Kind"}}}}

    with pytest.raises(DocumentError, match=key):
        prepare(document(thing, Kind=KIND))


@pytest.mark.parametrize(
    "key", ["then", "else", "unevaluatedItems", "unevaluatedProperties", "items"]
)
def test_loosens_what_an_answer_may_hold(key: str) -> None:
    thing = prepared_thing({"type": "object", key: {"properties": {"kind": KIND}}})

    assert thing[key] == {"properties": {"kind": TEXT}}
