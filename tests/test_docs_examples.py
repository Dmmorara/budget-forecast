"""
/docs "Try it out" pre-fills each request from the OpenAPI examples. Without
them it sent month 0 and year 0, a 422. Each example must be a request the
service answers.
"""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
SPEC = app.openapi()


def body_example(path: str) -> dict:
    ref = SPEC["paths"][path]["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    return SPEC["components"]["schemas"][ref.split("/")[-1]]["examples"][0]


def test_forecast_example():
    example = body_example("/forecast")
    assert example == {"userId": "h043", "month": 10, "year": 2026}
    assert client.post("/forecast", json=example).status_code == 200


def test_affordability_example():
    example = body_example("/affordability")
    assert example == {"userId": "h043", "month": 10, "year": 2026,
                       "available": 110000, "amount": 15000, "category": "Groceries"}
    assert client.post("/affordability", json=example).status_code == 200


def test_budget_example():
    (param,) = SPEC["paths"]["/budget"]["get"]["parameters"]
    assert param["name"] == "userId"
    value = param["examples"]["h043"]["value"]
    assert value == "h043"
    assert client.get("/budget", params={"userId": value}).status_code == 200
