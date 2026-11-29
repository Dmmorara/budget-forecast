"""
U-CS 37 — the arithmetic behind POST /affordability.

"Can this household afford this purchase this month?" The question is put to
the forecast for that month, not answered independently of it:

  committed   what the forecast says will still go out this month, after
              what has already been spent. Two readings: the likely one, from
              the point forecast, and the cautious one, from the top of the
              forecast's range.
  free        the money available less what is committed, in each reading.

  affordable      the purchase fits even in the cautious reading
  tight           it fits the likely reading but not the cautious one
  not_affordable  it does not fit even the likely reading
  unknown         there is no forecast (insufficient_history), so no answer

With a category, the purchase is also set against that category's budget:
`overBudgetBy` and a clause in the explanation when it would go over, and
`categoryHasBudget` false when the household set no budget for it (or 0).

The cautious reading is only as honest as the range under it: it is the
calibrated interval's upper end when the model answers, and the blend's
history percentiles otherwise (app/forecaster.py). A forecast with no range
at all is read cautiously at its point estimate, so the two readings agree
rather than inventing a margin.

A pure function of its inputs, so every boundary is testable without the
service. app/service.py gathers the inputs.
"""

from __future__ import annotations

from datetime import date

from app.schemas import AffordabilityResponse, Response


def _kes(amount: float) -> str:
    return f"KSh {amount:,.0f}"


def _month(year: int, month: int) -> str:
    return date(year, month, 1).strftime("%B %Y")


def assess(
    forecast: Response,
    *,
    user_id: str,
    year: int,
    month: int,
    available: float,
    amount: float,
    spent_so_far: float = 0.0,
    category: str | None = None,
    category_budget: float | None = None,
) -> AffordabilityResponse:
    common = dict(
        userId=user_id, month=month, year=year,
        available=round(available, 2), amount=round(amount, 2),
        spentSoFar=round(spent_so_far, 2),
        riskFlag=forecast.riskFlag, method=forecast.method,
        isSynthetic=True,
    )

    if forecast.riskFlag == "insufficient_history":
        return AffordabilityResponse(
            **common,
            verdict="unknown",
            explanation=(
                f"Can't tell yet: there are fewer than three months of spending "
                f"history before {_month(year, month)}, or the household is not "
                f"known, so there is no forecast to check the purchase against."
            ),
            category=category,
        )

    likely = forecast.estimatedTotal
    cautious = forecast.estimatedTotalHigh if forecast.estimatedTotalHigh is not None else likely
    committed_likely = max(likely - spent_so_far, 0.0)
    committed_cautious = max(cautious - spent_so_far, 0.0)
    free_likely = available - committed_likely
    free_cautious = available - committed_cautious

    if amount <= free_cautious:
        verdict = "affordable"
        explanation = (
            f"Yes: even if this month's spending comes in at the top of its range, "
            f"{_kes(free_cautious - amount)} would be left after the purchase."
        )
    elif amount <= free_likely:
        verdict = "tight"
        explanation = (
            f"Probably, but it is tight: it leaves {_kes(free_likely - amount)} if the "
            f"month goes as forecast, and the month would be "
            f"{_kes(amount - free_cautious)} short if spending reaches the top of its range."
        )
    else:
        verdict = "not_affordable"
        explanation = (
            f"Not this month: with {_kes(committed_likely)} likely still to go out, "
            f"the purchase would leave the month {_kes(amount - free_likely)} short."
        )

    category_fields = {}
    if category is not None:
        category_forecast = forecast.breakdown.get(category, 0.0)
        # A budget of 0 is no budget to be over: "over a budget of KSh 0" says
        # nothing the verdict has not.
        has_budget = category_budget is not None and category_budget > 0
        over_by = (
            round(max(category_forecast + amount - category_budget, 0.0), 2)
            if has_budget else None
        )
        category_fields = dict(
            category=category,
            categoryForecast=round(category_forecast, 2),
            categoryBudget=None if category_budget is None else round(category_budget, 2),
            categoryHasBudget=has_budget,
            overBudgetBy=over_by,
        )
        if over_by:
            explanation = (
                f"{explanation.removesuffix('.')}, though {category} would go "
                f"{_kes(over_by)} over its budget."
            )

    return AffordabilityResponse(
        **common,
        **category_fields,
        verdict=verdict,
        explanation=explanation,
        committedLikely=round(committed_likely, 2),
        committedCautious=round(committed_cautious, 2),
        freeLikely=round(free_likely, 2),
        freeCautious=round(free_cautious, 2),
    )
