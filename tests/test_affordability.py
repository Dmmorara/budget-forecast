"""
POST /affordability: can this household afford this purchase this month?

The verdict boundaries are tested on app.affordability.assess directly, with a
hand-built forecast, so each one sits exactly on its edge. The endpoint tests
check the inputs the service gathers: the same forecast POST /forecast gives,
spending so far for a demo household mid-month, and the rejections.
"""

import secrets

import pytest
from fastapi.testclient import TestClient

from app.affordability import assess
from app.data import load_monthly
from app.main import app
from app.schemas import Response

client = TestClient(app)

# Likely 60,000, cautious 70,000: with 100,000 available, 40,000 is free in
# the likely reading and 30,000 in the cautious one.
FORECAST = Response(
    estimatedTotal=60000.0,
    estimatedTotalLow=50000.0,
    estimatedTotalHigh=70000.0,
    breakdown={"Rent": 30000.0, "Groceries": 12000.0, "Transport": 18000.0},
    confidence=0.7,
    riskFlag=None,
    method="model:test",
)


def check(amount, available=100000.0, forecast=FORECAST, **kwargs):
    return assess(forecast, user_id="u", year=2026, month=10,
                  available=available, amount=amount, **kwargs)


# ── the verdict, at each boundary ──


@pytest.mark.parametrize("amount, verdict", [
    (30000.0, "affordable"),       # exactly the cautious free amount
    (30000.01, "tight"),           # a cent over it
    (40000.0, "tight"),            # exactly the likely free amount
    (40000.01, "not_affordable"),  # a cent over that
])
def test_verdict_boundaries(amount, verdict):
    assert check(amount).verdict == verdict


def test_the_figures_behind_the_verdict():
    result = check(5000.0)
    assert result.committedLikely == 60000.0
    assert result.committedCautious == 70000.0
    assert result.freeLikely == 40000.0
    assert result.freeCautious == 30000.0
    assert result.spentSoFar == 0.0
    assert result.isSynthetic is True
    assert result.method == "model:test"


def test_spending_so_far_reduces_what_is_still_committed():
    result = check(5000.0, spent_so_far=10000.0)
    assert result.committedLikely == 50000.0
    assert result.committedCautious == 60000.0
    assert result.freeLikely == 50000.0
    assert result.freeCautious == 40000.0


def test_committed_is_never_negative():
    result = check(5000.0, spent_so_far=80000.0)
    assert result.committedLikely == 0.0
    assert result.committedCautious == 0.0
    assert result.freeCautious == 100000.0


def test_a_forecast_with_no_range_is_read_cautiously_at_its_point():
    no_range = FORECAST.model_copy(update={"estimatedTotalHigh": None, "estimatedTotalLow": None})
    result = check(40000.0, forecast=no_range)
    assert result.committedCautious == result.committedLikely == 60000.0
    assert result.verdict == "affordable"


def test_insufficient_history_is_unknown_and_says_why():
    thin = Response(riskFlag="insufficient_history", method="blend (no history for user)")
    result = check(1.0, forecast=thin)
    assert result.verdict == "unknown"
    assert "three months" in result.explanation
    assert result.committedLikely is None and result.freeLikely is None


def test_money_is_rounded_to_two_places():
    result = check(1234.5678, available=99999.999, spent_so_far=0.004)
    assert result.amount == 1234.57
    assert result.available == 100000.0
    assert result.freeLikely == round(99999.999 - (60000.0 - 0.004), 2)


def test_every_verdict_has_a_one_sentence_explanation():
    for amount in (1.0, 35000.0, 90000.0):
        explanation = check(amount).explanation
        assert explanation.endswith(".") and explanation.count(". ") == 0


# ── the category ──


def test_over_budget_by_counts_the_purchase_on_top_of_the_forecast():
    result = check(5000.0, category="Groceries", category_budget=15000.0)
    assert result.categoryForecast == 12000.0
    assert result.categoryBudget == 15000.0
    assert result.overBudgetBy == 2000.0


def test_within_budget_is_zero_over_and_the_explanation_says_nothing_of_it():
    result = check(2000.0, category="Groceries", category_budget=15000.0)
    assert result.overBudgetBy == 0.0
    assert result.categoryHasBudget is True
    assert result.explanation == check(2000.0).explanation


@pytest.mark.parametrize("amount, verdict", [
    (5000.0, "affordable"), (35000.0, "tight"), (90000.0, "not_affordable"),
])
def test_going_over_the_category_budget_is_in_the_explanation(amount, verdict):
    result = check(amount, category="Groceries", category_budget=15000.0)
    assert result.verdict == verdict
    over = f"KSh {12000.0 + amount - 15000.0:,.0f}"
    assert result.explanation.endswith(f", though Groceries would go {over} over its budget.")
    assert result.explanation.count(". ") == 0


def test_no_budget_means_no_over_budget_figure():
    result = check(2000.0, category="Groceries", category_budget=None)
    assert result.categoryForecast == 12000.0
    assert result.categoryBudget is None and result.overBudgetBy is None
    assert result.categoryHasBudget is False
    assert "budget" not in result.explanation


def test_a_budget_of_zero_is_no_budget_not_over_it():
    result = check(2000.0, category="Groceries", category_budget=0.0)
    assert result.categoryBudget == 0.0
    assert result.categoryHasBudget is False
    assert result.overBudgetBy is None
    assert "budget" not in result.explanation


def test_a_category_the_forecast_leaves_out_is_forecast_at_zero():
    result = check(2000.0, category="Medical", category_budget=1500.0)
    assert result.categoryForecast == 0.0
    assert result.overBudgetBy == 500.0


def test_no_category_means_no_category_figures():
    result = check(2000.0)
    assert result.category is None
    assert result.categoryForecast is None and result.overBudgetBy is None
    assert result.categoryHasBudget is None


# ── the endpoint ──


def a_sandbox_household() -> str:
    monthly, _ = load_monthly()
    return str(sorted(monthly["user_id"].unique())[0])


def body(user, **overrides):
    return {"userId": user, "month": 10, "year": 2026,
            "available": 100000, "amount": 5000, **overrides}


def test_a_sandbox_household_is_checked_against_its_forecast():
    user = a_sandbox_household()
    forecast = client.post("/forecast", json={"userId": user, "month": 10, "year": 2026}).json()
    res = client.post("/affordability", json=body(user))
    assert res.status_code == 200, res.text
    result = res.json()
    assert result["spentSoFar"] == 0.0
    assert result["committedLikely"] == round(forecast["estimatedTotal"], 2)
    assert result["committedCautious"] == round(forecast["estimatedTotalHigh"], 2)
    assert result["method"] == forecast["method"]
    assert result["isSynthetic"] is True


def test_an_unknown_household_is_unknown_not_an_error():
    res = client.post("/affordability", json=body("nobody-has-this-id"))
    assert res.status_code == 200
    assert res.json()["verdict"] == "unknown"
    assert res.json()["riskFlag"] == "insufficient_history"


def test_a_demo_household_mid_month_counts_what_it_has_spent():
    signup = client.post("/demo/signup", json={"name": f"Afford {secrets.token_hex(4)}", "pin": "1234"})
    user = signup.json()["userId"]
    client.post(f"/demo/households/{user}/budget",
                json={"allocated": {"Rent": 20000, "Groceries": 12000, "Pets": 3000}})
    household = client.post(f"/demo/households/{user}/simulate", json={"months": 3}).json()
    client.post(f"/demo/households/{user}/spend", json={"category": "Groceries", "amount": 4000})
    month, year = household["month"], household["year"]

    forecast = client.post("/forecast", json={"userId": user, "month": month, "year": year}).json()
    result = client.post("/affordability", json=body(user, month=month, year=year)).json()
    assert result["spentSoFar"] == 4000.0
    assert result["committedLikely"] == round(forecast["estimatedTotal"] - 4000, 2)

    # A month other than the one in progress has nothing spent in it yet.
    later = client.post("/affordability", json=body(user, month=month % 12 + 1,
                                                     year=year + (month == 12))).json()
    assert later["spentSoFar"] == 0.0

    # A category only this household uses is known for it.
    pets = client.post("/affordability", json=body(user, month=month, year=year, category="Pets"))
    assert pets.status_code == 200, pets.text
    assert pets.json()["categoryBudget"] == 3000.0
    assert pets.json()["categoryHasBudget"] is True

    # A known category the household set no budget for.
    medical = client.post("/affordability", json=body(user, month=month, year=year,
                                                      category="Medical")).json()
    assert medical["categoryHasBudget"] is False and medical["overBudgetBy"] is None


@pytest.mark.parametrize("overrides", [
    {"amount": 0}, {"amount": -5}, {"available": 0}, {"available": -1},
    {"month": 13}, {"category": ""},
])
def test_out_of_range_values_are_rejected(overrides):
    res = client.post("/affordability", json=body(a_sandbox_household(), **overrides))
    assert res.status_code == 422, overrides


@pytest.mark.parametrize("missing", ["userId", "month", "year", "available", "amount"])
def test_missing_fields_are_rejected(missing):
    payload = body(a_sandbox_household())
    del payload[missing]
    assert client.post("/affordability", json=payload).status_code == 422


def test_an_unknown_category_is_rejected_naming_the_field():
    res = client.post("/affordability", json=body(a_sandbox_household(), category="Spaceships"))
    assert res.status_code == 422
    assert res.json()["detail"][0]["loc"] == ["body", "category"]
