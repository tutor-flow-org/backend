"""Проверки общего HTTP-контракта и ссылок OpenAPI."""

import json

import pytest

from tutorflow.main import create_app
from tutorflow.shared.presentation.problems import PROBLEM_RESPONSES, Problem, problem_response


def test_problem_schema_is_registered_once():
    app = create_app()
    schema = app.openapi()
    definitions = schema["components"]["schemas"]
    expected = Problem.model_json_schema(ref_template="#/components/schemas/{model}")
    nested = expected.pop("$defs")

    assert definitions["Problem"] == expected
    assert all(definitions[name] == value for name, value in nested.items())

    for path in schema["paths"].values():
        for operation in path.values():
            if not isinstance(operation, dict):
                continue

            for response in operation.get("responses", {}).values():
                media = response.get("content", {}).get("application/problem+json")

                if media is not None:
                    assert media["schema"] == {"$ref": "#/components/schemas/Problem"}

    assert app.openapi() == schema


def test_all_openapi_references_resolve():
    schema = create_app().openapi()


    def walk(value):
        if isinstance(value, dict):
            if "$ref" in value:
                reference = value["$ref"]

                assert reference.startswith("#/")

                target = schema

                for part in reference[2:].split("/"):
                    target = target[part.replace("~1", "/").replace("~0", "~")]

                assert target is not None

            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)


    walk(schema)


@pytest.mark.parametrize(
    ("status", "code", "title"),
    [
        (413, "request_too_large", "Request Entity Too Large"),
        (422, "validation_error", "Unprocessable Entity"),
    ],
)
def test_published_problem_titles_are_runtime_independent(status: int, code: str, title: str):
    response = problem_response("test-request", status, code)

    assert json.loads(bytes(response.body))["title"] == title
    assert PROBLEM_RESPONSES[status]["description"] == title
