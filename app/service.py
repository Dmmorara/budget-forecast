"""
U-CS 37 — the logic behind POST /forecast.

`FORECASTER` below is the single swap point, and the contract in
app/schemas.py did not change when it moved. That is the point of keeping the
swap to one name: the inside can be replaced completely while every consumer
sees the same shape.

It has moved twice. First from the trailing median to the two-shape model,
which beat it across 12 synthetic populations. Then back off the model when the
sandbox extract arrived and the model turned out to be significantly worse on
real sandbox data — and on to the trailing mean, which beats both.

    on the SANDBOX extract, 500 households, last 3 months held out:
      baseline:trailing_median_6m   MAE 9413.5   catMAE 2102.4
      model:two_shape               MAE 9352.2   catMAE 2121.6   (worse, t +5.25)
      baseline:trailing_mean_all    MAE 9011.6   catMAE 1948.6   (t -2.25 / -9.62)
      best constant fitted on the test months (unreachable)
                                    MAE 7163.9   catMAE 1482.8

Roughly 79% of the remaining error is irreducible under any constant-mean
model, and the sandbox contains no temporal structure to do better with.

That the swap point survived two reversals without the contract changing is
the argument for having one.

Because the forecaster is a stateless function of history, the only thing this
module does is pick the history, call it, and shape the result into the
contract. There is no fitted state to go stale between requests.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from app.affordability import assess
from app.data import SANDBOX_IS_SYNTHETIC, load_budgets, load_monthly, load_transactions
from app.demo import DemoHousehold, DemoStore, is_demo
from app.forecaster import (
    MIN_MONTHS_FOR_FORECAST,
    SHIPPED_ARTEFACT,
    BudgetBlendForecaster,
    ExtraTreesForecaster,
    Forecast,
)
from app.insights import insights_for
from app.schemas import (
    AffordabilityRequest,
    AffordabilityResponse,
    BudgetResponse,
    DemoCategoriesResponse,
    DemoHouseholdResponse,
    InsightsResponse,
    Request,
    Response,
)

log = logging.getLogger("budget_forecast")
if not log.handlers:
    # Uvicorn configures only its own loggers, so without this an INFO line
    # from here would be dropped. Formatted like uvicorn's own lines.
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
    log.addHandler(_handler)
    log.setLevel(logging.INFO)
    log.propagate = False


class ServedForecaster:
    """
    What POST /forecast calls: the fitted model when it loaded, the blend
    otherwise, and the blend for every request the model must not answer.

    The service must never return a 500 because of a model file, so the blend
    answers whenever:

      - the model did not load at startup (missing artefact, corrupt manifest,
        SHA-256 mismatch, wrong feature list, missing calibration);
      - the household has fewer than MIN_MONTHS_FOR_FORECAST months of
        history, so the insufficient-history answer is exactly the blend's, as
        it was before the model, and the model is never touched;
      - the target month is inside the model's training period, which its
        leakage guard refuses (MODEL_ENSEMBLE.md);
      - the model raises for any other reason on a request.

    Both are stateless functions of the history they are handed, so choosing
    between them per request keeps no state either. `method` in the response
    names whichever answered.
    """

    def __init__(self, model: ExtraTreesForecaster | None,
                 blend: BudgetBlendForecaster, reason: str | None = None):
        self.model = model
        self.blend = blend
        self.fallback_reason = reason
        self.name = model.name if model is not None else blend.name

    def _model_may_answer(self, history: pd.DataFrame, user_id: str,
                          year: int, month: int) -> bool:
        if self.model is None:
            return False
        if year * 12 + month <= self.model.last_trained_key:
            return False
        own = history[history["user_id"] == user_id]
        months = (own["year"] * 12 + own["month"]).nunique()
        return months >= MIN_MONTHS_FOR_FORECAST

    def forecast(self, history: pd.DataFrame, user_id: str, year: int, month: int) -> Forecast:
        if self._model_may_answer(history, user_id, year, month):
            try:
                return self.model.forecast(history, user_id, year, month)
            except Exception:  # never a 500 because of the model
                log.exception("model forecast failed for %s %04d-%02d; the blend "
                              "answered", user_id, year, month)
        return self.blend.forecast(history, user_id, year, month)

    def set_household_budget(self, user_id: str, allocated: dict[str, float]) -> None:
        """A demo household's budget, declared after startup, for both forecasters."""
        self.blend.set_household_budget(user_id, allocated)
        if self.model is not None:
            self.model.set_household_budget(user_id, allocated)


def select_forecaster(
    artefact: Path = SHIPPED_ARTEFACT, budgets: pd.DataFrame | None = None
) -> ServedForecaster:
    """
    Load the model once, falling back to the blend if anything about the
    model files is wrong. Logs which forecaster is active, once, at INFO.
    """
    budgets = load_budgets() if budgets is None else budgets
    # 80% the household's own spending history, 20% the budget it declared:
    # SANDBOX_RESULTS.md has the evidence. It answers alone when the model
    # cannot, and always for households with too little history.
    blend = BudgetBlendForecaster(budgets, weight=0.8)
    try:
        model = ExtraTreesForecaster(artefact, budgets=budgets)
    except Exception as exc:  # any model-file failure means the blend
        reason = f"{type(exc).__name__}: {exc}"
        log.warning("model not loaded (%s); serving the fallback %s", reason, blend.name)
        served = ServedForecaster(None, blend, reason)
    else:
        served = ServedForecaster(model, blend)
    log.info("forecaster active: %s", served.name)
    return served


# The single swap point. Chosen once, at startup.
FORECASTER = select_forecaster()


def _first_demo_month() -> tuple[int, int]:
    """The month after the sandbox data ends, which is after the model's training period too."""
    monthly, _ = load_monthly()
    following = int((monthly["year"] * 12 + monthly["month"] - 1).max()) + 1
    return following // 12, following % 12 + 1


# Demo households (app/demo.py). In memory, for presentations only.
DEMO = DemoStore(_first_demo_month())


def _monthly_for(user_id: str):
    """
    The history a request is answered from. A demo household's history is
    its own and nobody else's, and the forecasters only ever read the
    requested household's rows, so it is served alone rather than appended to
    the sandbox frame.
    """
    if is_demo(user_id):
        return DEMO.monthly(user_id), True
    return load_monthly()


def _history_before(monthly, year: int, month: int):
    """
    Only months strictly before the one being forecast.

    The service must honour the same rule the evaluation harness enforces. If
    the API were allowed to see the target month when the staging extract
    happens to contain it, every number it returned in testing would be
    partially a lookup, and the measured accuracy would not survive contact
    with a real future month.
    """
    target = year * 12 + month
    keys = monthly["year"] * 12 + monthly["month"]
    return monthly[keys < target]


def handle(body: Request, forecaster: ServedForecaster | None = None) -> Response:
    forecaster = forecaster or FORECASTER
    monthly, is_synthetic = _monthly_for(body.userId)

    known_users = set(monthly["user_id"].unique())
    if body.userId not in known_users:
        # An unknown household is not an error — it is a new signup. Saying so
        # with a flag is more useful to U-CS 38 than a 404, which would force
        # every consumer to special-case it.
        return Response(
            estimatedTotal=0.0,
            breakdown={},
            confidence=0.0,
            riskFlag="insufficient_history",
            isSynthetic=is_synthetic,
            # The blend's name, as before the model: this answer involves no
            # forecaster, and it must not change with which one is active.
            method=f"{forecaster.blend.name} (no history for user)",
        )

    history = _history_before(monthly, body.year, body.month)
    fc: Forecast = forecaster.forecast(history, body.userId, body.year, body.month)

    return Response(
        estimatedTotal=round(fc.total, 2),
        breakdown={k: round(v, 2) for k, v in fc.breakdown.items()},
        confidence=fc.confidence,
        riskFlag=fc.risk_flag,
        estimatedTotalLow=fc.low,
        estimatedTotalHigh=fc.high,
        isSynthetic=is_synthetic,
        method=fc.method,
    )


def budget_for(user_id: str) -> BudgetResponse:
    """
    The household's declared budget per category, for GET /budget (FR-09).

    The same table the forecaster blends in, so the client shows the budget
    the forecast was actually built from. An unknown household gets an empty
    mapping rather than an error — see BudgetResponse in app/schemas.py.

    Budgets only ever come from the sandbox file, so the flag is the sandbox's.
    """
    if is_demo(user_id):
        household = DEMO.find(user_id)
        allocated = household.budget if household else {}
        return BudgetResponse(
            userId=user_id,
            allocated={c: round(v, 2) for c, v in allocated.items()},
            isSynthetic=True,
        )

    budgets = load_budgets()
    rows = budgets[budgets["user_id"] == user_id]
    return BudgetResponse(
        userId=user_id,
        allocated={row.category: round(float(row.allocated), 2) for row in rows.itertuples()},
        isSynthetic=SANDBOX_IS_SYNTHETIC,
    )


def insights(user_id: str, month: int, year: int) -> InsightsResponse:
    """GET /insights: see app/insights.py for what each section means."""
    if is_demo(user_id):
        records, is_synthetic = DEMO.transactions(user_id), True
    else:
        records, is_synthetic = load_transactions()
    return insights_for(records, user_id, year, month, is_synthetic=is_synthetic)


# ── demo households (app/demo.py) ──


def demo_response(household: DemoHousehold) -> DemoHouseholdResponse:
    return DemoHouseholdResponse(
        userId=household.user_id,
        name=household.name,
        month=household.month,
        year=household.year,
        historyMonths=household.history_months,
        budget={c: round(v, 2) for c, v in household.budget.items()},
        spentThisMonth=household.spent_this_month(),
    )


def demo_set_budget(user_id: str, allocated: dict[str, float]) -> DemoHousehold:
    """The store and both forecasters, together, so a forecast never uses a stale budget."""
    household = DEMO.set_budget(user_id, allocated)
    FORECASTER.set_household_budget(user_id, household.budget)
    return household


def demo_categories() -> DemoCategoriesResponse:
    """
    The categories a demo budget can use, and a typical budget for each: the
    median the sandbox households declared, among those that declared one.
    """
    monthly, _ = load_monthly()
    budgets = load_budgets()
    declared = budgets[budgets["allocated"] > 0]
    typical = declared.groupby("category")["allocated"].median().round(-2)
    categories = sorted(set(monthly["category"]) | set(budgets["category"]))
    return DemoCategoriesResponse(
        categories=categories,
        typical={c: float(v) for c, v in typical.items()},
    )


# ── POST /affordability (app/affordability.py) ──


class UnknownCategory(ValueError):
    """A category neither the sandbox nor the household has ever used."""


def known_categories(user_id: str) -> set[str]:
    """Every sandbox category, plus any the household itself budgets or has spent on."""
    monthly, _ = load_monthly()
    budgets = load_budgets()
    known = set(monthly["category"]) | set(budgets["category"])
    known |= set(budget_for(user_id).allocated)
    if is_demo(user_id):
        known |= set(DEMO.monthly(user_id)["category"])
    return known


def _spent_so_far(user_id: str, year: int, month: int) -> float:
    """
    What a demo household has already spent in its month in progress. A
    sandbox household's months are all complete or all in the future, and a
    demo household's other months are not in progress, so 0 for both.
    """
    if not is_demo(user_id):
        return 0.0
    household = DEMO.find(user_id)
    if household is None or (household.year, household.month) != (year, month):
        return 0.0
    return float(sum(household.spent_this_month().values()))


def affordability(body: AffordabilityRequest) -> AffordabilityResponse:
    if body.category is not None and body.category not in known_categories(body.userId):
        raise UnknownCategory(body.category)

    # The very forecast POST /forecast returns for this household and month.
    forecast = handle(Request(userId=body.userId, month=body.month, year=body.year))
    category_budget = None
    if body.category is not None:
        category_budget = budget_for(body.userId).allocated.get(body.category)

    return assess(
        forecast,
        user_id=body.userId, year=body.year, month=body.month,
        available=body.available, amount=body.amount,
        spent_so_far=_spent_so_far(body.userId, body.year, body.month),
        category=body.category, category_budget=category_budget,
    )
