"""
The contract, as validated types. Other teams depend on these shapes.

U-CS 37 — budget-forecast

    POST /forecast
      in : { "userId": "...", "month": 6, "year": 2026 }
      out: { "estimatedTotal": 0, "breakdown": {}, "confidence": 0.0, "riskFlag": null }

Downstream consumers: U-CS 38 (spend-advisor), U-CS 43 (dependant-costs),
U-CS 46 (ops-metrics).

Two deliberate decisions are recorded here so they are not re-litigated later:

1.  The request fields are REQUIRED. The skeleton shipped with
    `extra="allow"` and no fields, which meant `POST /forecast {}` returned a
    cheerful 200 and a forecast for nobody. A missing or misspelled `userId`
    must fail loudly at the boundary, not silently produce a number another
    team then displays to a user. Unknown EXTRA fields are still ignored, so a
    caller adding metadata we do not use cannot break us.

2.  `estimatedTotalLow` / `estimatedTotalHigh` are additive and optional.
    The frozen contract carries `confidence` as a single scalar, but a scalar
    cannot express a range, and "the confidence range is honest" is in the
    done-when. Optional additive fields do not break any existing consumer —
    they are invisible to anyone not looking for them — but they ARE a change
    to the published shape and must be reported to Benjamin for the Team
    Integration Map rather than assumed.
"""

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

# Risk flags are a closed set, not free text. A downstream team branching on
# this value needs to know what it can receive.
RiskFlag = Literal[
    "insufficient_history",  # too few months of data to forecast responsibly
    "volatile",              # the household's monthly spending is unsteady (FR-07 as
                             # amended); says nothing about the forecast's accuracy
    "overspend_risk",        # forecast materially exceeds the household's budget
]

# What the platform categorises spend into. Sourced from budget_categories;
# kept open at the type level because the sandbox may add to it.
CategoryName = str


class Request(BaseModel):
    """in : { "userId": "...", "month": 6, "year": 2026 }"""

    userId: str = Field(min_length=1, description="Household/user identifier")
    month: int = Field(ge=1, le=12, description="Calendar month being forecast, 1-12")
    year: int = Field(ge=2000, le=2100, description="Calendar year being forecast")

    # Extras ignored rather than rejected: forgiving to integrators, while the
    # required fields above still catch the realistic mistake (a typo in a key
    # name leaves the real key missing, which is a 422). The example is what
    # /docs "Try it out" pre-fills: a sandbox household and month that forecast.
    model_config = {
        "extra": "ignore",
        "json_schema_extra": {"examples": [{"userId": "h043", "month": 10, "year": 2026}]},
    }


class Response(BaseModel):
    """out: { "estimatedTotal": 0, "breakdown": {}, "confidence": 0.0, "riskFlag": null }"""

    estimatedTotal: float = Field(default=0.0, ge=0.0)
    breakdown: dict[CategoryName, float] = Field(default_factory=dict)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    riskFlag: Optional[RiskFlag] = None

    # Additive, optional — see note 2 in the module docstring.
    estimatedTotalLow: Optional[float] = Field(default=None, ge=0.0)
    estimatedTotalHigh: Optional[float] = Field(default=None, ge=0.0)

    # Present in the skeleton stub, kept. `isSynthetic` is a project rule:
    # every number this service emits while it is trained on generated data
    # says so on its face, so a figure cannot be quoted in a report or a demo
    # without the caveat travelling with it.
    isSynthetic: bool = True
    method: str = "baseline"

    model_config = {"extra": "allow"}


class BudgetResponse(BaseModel):
    """
    out of GET /budget?userId=... (FR-09):
      { "userId": "...", "allocated": { "<category>": 0.0 }, "isSynthetic": true }

    A new endpoint, so this is additive: POST /forecast is untouched.

    An UNKNOWN household gets HTTP 200 with `allocated` empty, not a 404 — the
    same choice POST /forecast makes, for the same reason. To the client the
    two cases mean the same thing: there is no declared budget to show beside
    the forecast (FR-13), just as the forecaster falls back to history alone
    when a budget is missing (FR-08). A 404 would add an error class the client
    is not specified to handle (IR-04 covers timeout, network failure, 422 and
    5xx). A missing or empty `userId` is still a 422, as for /forecast (FR-02).

    A category budgeted at 0 is present with 0.0: a declared zero is a
    declaration, and differs from a category the household never budgeted.
    """

    userId: str
    allocated: dict[CategoryName, float] = Field(default_factory=dict)
    isSynthetic: bool = True


# ── GET /insights ──
#
# A separate, additive endpoint for the client's Insights screen: what the
# forecast differs from, when in the month money goes out, and how a fixed set
# of categories trends. POST /forecast is untouched.
#
# Aggregates only. No individual transaction leaves the service, and every
# figure is computed from months STRICTLY BEFORE the requested one, the same
# rule the forecaster follows (FR-05), so an insight can never quote spending
# the forecast was not allowed to see.

YearMonthText = str  # "2026-09"


class UsualSpend(BaseModel):
    """
    A typical month's spend per category: the median over the three most
    recent months with spending before the target, a category absent from a
    month counting as 0. `total` is the sum of the medians.
    """

    months: list[YearMonthText] = Field(description="The months averaged, oldest first")
    total: float = Field(ge=0.0)
    breakdown: dict[CategoryName, float] = Field(default_factory=dict)


class MonthPart(BaseModel):
    """
    A stretch of days within a month and the share of spending that falls in it.

    `evenShare` is what the share would be if spending were spread evenly over
    the calendar days (a stretch of 10 days in a 31-day month is 32%).
    `standsOut` is true only when the share beats it by more than twice the
    month-to-month standard error: a single busy month is not a pattern.
    """

    firstDay: int = Field(ge=1, le=31)
    lastDay: int = Field(ge=1, le=31)
    share: float = Field(ge=0.0, le=1.0)
    evenShare: float = Field(ge=0.0, le=1.0)
    standsOut: bool = False
    averageAmount: float = Field(ge=0.0, description="Average per month, KES")


class WeekdayShare(BaseModel):
    """As MonthPart, for a day of the week."""

    weekday: int = Field(ge=1, le=7, description="ISO weekday: 1 = Monday")
    share: float = Field(ge=0.0, le=1.0)
    evenShare: float = Field(ge=0.0, le=1.0)
    standsOut: bool = False
    averageAmount: float = Field(ge=0.0, description="Average per month, KES")


class SpendingCalendar(BaseModel):
    months: list[YearMonthText]
    monthParts: list[MonthPart]
    weekdays: list[WeekdayShare]


class DiscretionaryMonth(BaseModel):
    month: YearMonthText
    total: float = Field(ge=0.0)
    amount: float = Field(ge=0.0)
    share: float = Field(ge=0.0, le=1.0)
    byCategory: dict[CategoryName, float] = Field(default_factory=dict)


class DiscretionaryTrend(BaseModel):
    categories: list[CategoryName]
    months: list[DiscretionaryMonth]


class HistoryMonth(BaseModel):
    """
    One past month's total spend and its largest category: the history the
    volatile flag is computed from, so a client can show which month drives it.
    """

    month: YearMonthText
    total: float = Field(ge=0.0, description="KES")
    largestCategory: Optional[CategoryName] = None
    largestAmount: float = Field(ge=0.0, default=0.0, description="KES")


class InsightsResponse(BaseModel):
    """
    out of GET /insights?userId=...&month=...&year=...:

      { "userId": "h015", "month": 10, "year": 2026, "historyMonths": 18,
        "usual": {...} | null, "calendar": {...} | null,
        "discretionary": {...} | null, "history": [...] | null,
        "isSynthetic": true }

    Fewer than three months of history before the target, or an unknown
    household, is a 200 with the three sections null: the same threshold and
    the same choice as POST /forecast's insufficient_history (FR-06), so the
    client explains rather than errors.
    """

    userId: str
    month: int = Field(ge=1, le=12)
    year: int = Field(ge=2000, le=2100)
    historyMonths: int = Field(ge=0, description="Months with recorded spending before the target")
    usual: Optional[UsualSpend] = None
    calendar: Optional[SpendingCalendar] = None
    discretionary: Optional[DiscretionaryTrend] = None
    history: Optional[list[HistoryMonth]] = Field(
        default=None,
        description="Every month before the target, oldest first (additive)",
    )
    isSynthetic: bool = True


# ── demo households (app/demo.py) ──
#
# For presentations only: a presenter signs a household up, declares a budget
# and builds its history a month at a time. Additive endpoints under /demo;
# POST /forecast, GET /budget and GET /insights answer for a demo household
# exactly as for a sandbox one. Nothing here is real, and every response says so.

class DemoLogin(BaseModel):
    """in of POST /demo/signup and POST /demo/login. A name and a PIN, not authentication."""

    name: str = Field(min_length=1, max_length=40)
    pin: str = Field(pattern=r"^\d{4,8}$", description="4 to 8 digits")


class DemoBudget(BaseModel):
    allocated: dict[CategoryName, float] = Field(max_length=40)

    @field_validator("allocated")
    @classmethod
    def _sensible(cls, allocated: dict[str, float]) -> dict[str, float]:
        for category, amount in allocated.items():
            if not category.strip() or len(category) > 40:
                raise ValueError(f"category name {category!r} must be 1-40 characters")
            if not 0 <= amount <= 10_000_000:
                raise ValueError(f"{category}: amount must be between 0 and 10,000,000")
        return allocated


class DemoSpend(BaseModel):
    """One transaction in the month in progress."""

    category: CategoryName = Field(min_length=1, max_length=40)
    amount: float = Field(gt=0.0, le=10_000_000)
    day: Optional[int] = Field(default=None, ge=1, le=31, description="Day of the month; 15 if absent")


class DemoSimulate(BaseModel):
    months: int = Field(default=1, ge=1, le=12)


class DemoHouseholdResponse(BaseModel):
    """
    A demo household. `month`/`year` is the month in progress: the one to
    forecast, and the one a typed-in spend lands in. `historyMonths` is how
    many months have been completed before it.
    """

    userId: str
    name: str
    month: int = Field(ge=1, le=12)
    year: int
    historyMonths: int = Field(ge=0)
    budget: dict[CategoryName, float] = Field(default_factory=dict)
    spentThisMonth: dict[CategoryName, float] = Field(default_factory=dict)
    isSynthetic: bool = True


class DemoCategoriesResponse(BaseModel):
    """The categories a demo budget can use, and a typical sandbox budget for each."""

    categories: list[CategoryName]
    typical: dict[CategoryName, float] = Field(default_factory=dict)


# ── POST /affordability ──
#
# "Can this household afford this purchase this month?", answered from the
# same forecast POST /forecast returns for the month, its range, the declared
# budget and, for a demo household, what it has spent so far. Additive: no
# other endpoint changes. The arithmetic is in app/affordability.py.

Verdict = Literal[
    "affordable",      # fits even if the month comes in at the top of its range
    "tight",           # fits the likely month, not the cautious one
    "not_affordable",  # does not fit even the likely month
    "unknown",         # no forecast to check against (insufficient_history)
]


class AffordabilityRequest(BaseModel):
    """in : { "userId": "h015", "month": 10, "year": 2026, "available": 80000, "amount": 5000, "category": "Groceries" }"""

    userId: str = Field(min_length=1, description="Household/user identifier")
    month: int = Field(ge=1, le=12, description="The month the purchase falls in, 1-12")
    year: int = Field(ge=2000, le=2100)
    available: float = Field(gt=0.0, le=1_000_000_000, description="KES the household has for the month")
    amount: float = Field(gt=0.0, le=1_000_000_000, description="KES the purchase costs")
    category: Optional[CategoryName] = Field(
        default=None, min_length=1, max_length=40,
        description="The purchase's category; validated against the known categories",
    )

    model_config = {
        "extra": "ignore",
        "json_schema_extra": {"examples": [{
            "userId": "h043", "month": 10, "year": 2026,
            "available": 110000, "amount": 15000, "category": "Groceries",
        }]},
    }


class AffordabilityResponse(BaseModel):
    """
    The committed and free figures are null when the verdict is "unknown":
    with no forecast there is nothing to say is committed. The category
    figures are present only when a category was given, and `overBudgetBy`
    only when the household declared a budget above 0 for it;
    `categoryHasBudget` says which.
    """

    userId: str
    month: int = Field(ge=1, le=12)
    year: int
    verdict: Verdict
    explanation: str
    available: float
    amount: float
    spentSoFar: float = Field(ge=0.0)
    committedLikely: Optional[float] = Field(default=None, ge=0.0)
    committedCautious: Optional[float] = Field(default=None, ge=0.0)
    freeLikely: Optional[float] = None
    freeCautious: Optional[float] = None
    category: Optional[CategoryName] = None
    categoryBudget: Optional[float] = None
    categoryForecast: Optional[float] = None
    categoryHasBudget: Optional[bool] = None
    overBudgetBy: Optional[float] = Field(default=None, ge=0.0)
    riskFlag: Optional[RiskFlag] = None
    method: str
    isSynthetic: bool = True
