# SPDX-License-Identifier: Apache-2.0
"""The preparation step, on small made-up documents."""

import copy
import json
from typing import Any

import pytest

from tools.prepare import DocumentError, prepare

ERROR: dict[str, Any] = {
    "description": "Refused",
    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}},
}


def answer(schema: dict[str, Any]) -> dict[str, Any]:
    return {"description": "OK", "content": {"application/json": {"schema": schema}}}


def operation(operation_id: str = "read_thing", **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "operationId": operation_id,
        "security": [{"PartnerAuth": ["ratings:read"]}],
        "responses": {"200": answer({"$ref": "#/components/schemas/Thing"}), "404": ERROR},
    }
    return base | extra


def document(
    paths: dict[str, Any] | None = None, schemas: dict[str, Any] | None = None, **extra: Any
) -> dict[str, Any]:
    return {
        "openapi": "3.1.0",
        "info": {"title": "Made up", "version": "1"},
        "paths": paths if paths is not None else {"/thing": {"get": operation()}},
        "components": {
            "schemas": {
                "Thing": {"type": "object", "properties": {"name": {"type": "string"}}},
                "ErrorResponse": {"type": "object"},
                **(schemas or {}),
            },
            "securitySchemes": {
                "PartnerAuth": {"type": "http", "scheme": "bearer"},
                "SessionAuth": {"type": "apiKey", "in": "cookie", "name": "session"},
            },
        },
        **extra,
    }


def thing(prepared: dict[str, Any]) -> Any:
    return prepared["components"]["schemas"]["Thing"]


def test_keeps_partner_operations_only() -> None:
    account = operation("account", security=[{"SessionAuth": []}])
    public = operation("public", security=[])
    no_security = operation("none")
    del no_security["security"]
    doc = document(
        {
            "/thing": {"get": operation(), "post": account},
            "/public": {"get": public},
            "/none": {"get": no_security},
        }
    )

    prepared = prepare(doc)

    assert list(prepared["paths"]) == ["/thing"]
    assert list(prepared["paths"]["/thing"]) == ["get"]


def test_keeps_only_the_partner_alternative() -> None:
    both = operation(security=[{"SessionAuth": []}, {"PartnerAuth": ["a"]}, {"PartnerAuth": ["b"]}])

    prepared = prepare(document({"/thing": {"get": both}}))

    assert prepared["paths"]["/thing"]["get"]["security"] == [
        {"PartnerAuth": ["a"]},
        {"PartnerAuth": ["b"]},
    ]
    assert list(prepared["components"]["securitySchemes"]) == ["PartnerAuth"]


def test_document_security_counts_when_an_operation_has_none() -> None:
    inherits = operation("inherits")
    del inherits["security"]
    public = operation("public", security=[])

    prepared = prepare(
        document(
            {"/a": {"get": inherits}, "/b": {"get": public}}, security=[{"PartnerAuth": ["x"]}]
        )
    )

    assert list(prepared["paths"]) == ["/a"]
    assert prepared["paths"]["/a"]["get"]["security"] == [{"PartnerAuth": ["x"]}]
    assert "security" not in prepared


def test_keeps_shared_path_parameters() -> None:
    parameters = [{"$ref": "#/components/parameters/Code"}]
    doc = document({"/thing/{code}": {"parameters": parameters, "get": operation()}})
    doc["components"]["parameters"] = {
        "Code": {"name": "code", "in": "path", "required": True, "schema": {"type": "string"}},
        "Unused": {"name": "x", "in": "query", "schema": {"type": "string"}},
    }

    prepared = prepare(doc)

    assert prepared["paths"]["/thing/{code}"]["parameters"] == parameters
    assert list(prepared["components"]["parameters"]) == ["Code"]


def test_drops_schemas_no_partner_operation_reaches() -> None:
    doc = document(
        schemas={
            "Thing": {"type": "object", "properties": {"part": {"$ref": "#/components/schemas/P"}}},
            "P": {"type": "array", "items": {"$ref": "#/components/schemas/Thing"}},
            "AccountOnly": {"type": "object"},
        }
    )

    assert set(prepare(doc)["components"]["schemas"]) == {"Thing", "P"}


@pytest.mark.parametrize("status", ["400", "4XX", "500", "default", "302"])
def test_removes_every_answer_that_is_not_a_success(status: str) -> None:
    kept = operation()
    kept["responses"][status] = ERROR

    prepared = prepare(document({"/thing": {"get": kept}}))

    assert list(prepared["paths"]["/thing"]["get"]["responses"]) == ["200"]


@pytest.mark.parametrize("status", ["400", "4XX", "default"])
def test_refuses_an_error_answer_with_another_shape(status: str) -> None:
    odd = operation()
    odd["responses"][status] = answer({"$ref": "#/components/schemas/Thing"})

    with pytest.raises(DocumentError, match=r"read_thing.*ErrorResponse"):
        prepare(document({"/thing": {"get": odd}}))


def test_checks_an_error_answer_behind_a_reference() -> None:
    odd = operation()
    odd["responses"]["404"] = {"$ref": "#/components/responses/Odd"}
    doc = document({"/thing": {"get": odd}})
    doc["components"]["responses"] = {"Odd": answer({"type": "string"})}

    with pytest.raises(DocumentError, match="ErrorResponse"):
        prepare(doc)


def test_accepts_an_error_answer_with_no_body() -> None:
    plain = operation()
    plain["responses"]["503"] = {"description": "Down"}

    prepare(document({"/thing": {"get": plain}}))


def test_refuses_a_missing_operation_id() -> None:
    nameless = operation()
    del nameless["operationId"]

    with pytest.raises(DocumentError, match=r"GET /thing.*operationId"):
        prepare(document({"/thing": {"get": nameless}}))


def test_refuses_a_repeated_operation_id() -> None:
    with pytest.raises(DocumentError, match="read_thing"):
        prepare(document({"/a": {"get": operation()}, "/b": {"get": operation()}}))


def test_refuses_a_document_with_no_partner_operation() -> None:
    with pytest.raises(DocumentError, match="PartnerAuth"):
        prepare(document({"/thing": {"get": operation(security=[{"SessionAuth": []}])}}))


def test_refuses_an_operation_with_no_success_answer() -> None:
    with pytest.raises(DocumentError, match="read_thing"):
        prepare(document({"/thing": {"get": operation(responses={"404": ERROR})}}))


def test_refuses_a_reference_that_leads_nowhere() -> None:
    doc = document(schemas={"Thing": {"$ref": "#/components/schemas/Gone"}})

    with pytest.raises(DocumentError, match="Gone"):
        prepare(doc)


@pytest.mark.parametrize(
    ("schema", "loosened"),
    [
        ({"const": True, "type": "boolean"}, {"type": "boolean"}),
        ({"const": True}, {"type": "boolean"}),
        ({"const": "v"}, {"type": "string"}),
        ({"enum": ["a", "b"], "type": "string", "title": "T"}, {"type": "string", "title": "T"}),
        ({"enum": [1, 2]}, {"type": "integer"}),
        ({"enum": [1.5, 2.5]}, {"type": "number"}),
        ({"enum": [1, 2.5]}, {"type": "number"}),
        ({"enum": ["a", None]}, {"type": ["null", "string"]}),
        ({"enum": ["a", 1, True]}, {"type": ["boolean", "integer", "string"]}),
        ({"enum": ["a", None], "type": ["string", "null"]}, {"type": ["string", "null"]}),
    ],
)
def test_an_inline_fixed_value_allows_its_whole_type(
    schema: dict[str, Any], loosened: dict[str, Any]
) -> None:
    doc = document(schemas={"Thing": {"type": "object", "properties": {"x": schema}}})

    assert thing(prepare(doc))["properties"]["x"] == loosened


@pytest.mark.parametrize("type_name", ["string", "integer"])
def test_a_named_enum_keeps_its_name_and_allows_its_whole_type(type_name: str) -> None:
    values: list[Any] = ["a", "b"] if type_name == "string" else [1, 2]
    kind = {"type": type_name, "enum": values}
    ref = {"$ref": "#/components/schemas/Kind"}
    doc = document(
        schemas={
            "Kind": kind,
            "Thing": {"type": "object", "properties": {"kind": {**ref, "description": "Which"}}},
        }
    )

    prepared = prepare(doc)

    assert thing(prepared)["properties"]["kind"] == {
        "anyOf": [ref, {"type": type_name}],
        "description": "Which",
    }
    assert prepared["components"]["schemas"]["Kind"] == kind


@pytest.mark.parametrize(
    "place",
    [
        lambda s: {"type": "array", "items": s},
        lambda s: {"type": "object", "additionalProperties": s},
        lambda s: {"type": "object", "propertyNames": s},
        lambda s: {"anyOf": [s, {"type": "null"}]},
        lambda s: {"oneOf": [s, {"type": "null"}]},
        lambda s: {"allOf": [s]},
        lambda s: {"type": "array", "prefixItems": [s]},
        lambda s: {"type": "object", "properties": {"deep": {"type": "array", "items": s}}},
    ],
)
def test_loosens_wherever_a_schema_can_sit(place: Any) -> None:
    doc = document(schemas={"Thing": place({"type": "string", "enum": ["a"]})})

    assert thing(prepare(doc)) == place({"type": "string"})


def test_loosens_inline_schemas_and_headers_of_an_answer() -> None:
    inline = operation()
    inline["responses"] = {
        "200": {
            **answer({"type": "array", "items": {"enum": ["a"]}}),
            "headers": {"X-Kind": {"schema": {"enum": ["b"]}}},
        }
    }

    prepared = prepare(document({"/thing": {"get": inline}}))

    response = prepared["paths"]["/thing"]["get"]["responses"]["200"]
    assert response["content"]["application/json"]["schema"]["items"] == {"type": "string"}
    assert response["headers"]["X-Kind"]["schema"] == {"type": "string"}


def test_a_property_called_enum_or_const_is_not_a_fixed_value() -> None:
    properties = {"enum": {"type": "string"}, "const": {"type": "integer"}}
    doc = document(schemas={"Thing": {"type": "object", "properties": properties}})

    assert thing(prepare(doc))["properties"] == properties


def test_example_values_are_left_alone() -> None:
    schema = {"type": "object", "examples": [{"enum": ["a"]}], "default": {"const": 1}}

    assert thing(prepare(document(schemas={"Thing": schema}))) == schema


def test_a_request_keeps_its_fixed_values() -> None:
    posts = operation()
    posts["requestBody"] = {
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ThingIn"}}}
    }
    thing_in = {"type": "object", "properties": {"k": {"$ref": "#/components/schemas/Kind"}}}
    kind = {"type": "string", "enum": ["a"]}

    prepared = prepare(
        document({"/thing": {"post": posts}}, schemas={"ThingIn": thing_in, "Kind": kind})
    )

    assert prepared["components"]["schemas"]["ThingIn"] == thing_in


def test_a_schema_both_sent_and_returned_is_loosened() -> None:
    posts = operation()
    posts["requestBody"] = {
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Thing"}}}
    }
    doc = document(
        {"/thing": {"post": posts}},
        schemas={"Thing": {"type": "object", "properties": {"k": {"enum": ["a"]}}}},
    )

    assert thing(prepare(doc))["properties"]["k"] == {"type": "string"}


def test_a_reference_cycle_ends() -> None:
    doc = document(
        schemas={
            "Thing": {
                "type": "object",
                "properties": {
                    "next": {"$ref": "#/components/schemas/Thing"},
                    "kind": {"enum": ["a"]},
                },
            }
        }
    )

    assert thing(prepare(doc))["properties"]["kind"] == {"type": "string"}


def test_leaves_its_input_alone_and_repeats_itself() -> None:
    doc = document(schemas={"Thing": {"type": "object", "properties": {"k": {"enum": ["a"]}}}})
    before = copy.deepcopy(doc)

    first, second = prepare(doc), prepare(doc)

    assert doc == before
    assert json.dumps(first) == json.dumps(second)
