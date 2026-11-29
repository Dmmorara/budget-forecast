/// The single source of state for every screen (§4.4.3), and the state
/// machine of Figure 4.8:
///
///   Idle --select household--> Loading --200, riskFlag null--> Loaded
///                                      --200, riskFlag set---> Loaded, flagged
///                                      --422/timeout/network/5xx--> Error
///   Loaded, flagged --change month--> Loading
///   Loaded --change month / open comparison--> Loading
///   Error --retry--> Loading
///   Loaded --change household--> Idle
///
/// "Loaded, flagged" is [LoadState.loaded] with a non-null riskFlag, read from
/// the result rather than duplicated as a state. "Waking up" is not a state
/// either: it is [Loadable.waking], raised while still loading once
/// [wakingAfter] has passed (IR-04), because the request in flight is the
/// same one and nothing about it has changed except how long it has taken.
library;

import 'dart:async';

import 'package:decimal/decimal.dart';
import 'package:flutter/foundation.dart';

import '../data/affordability.dart';
import '../data/api_exception.dart';
import '../data/forecast_api.dart';
import '../data/insights.dart';
import '../data/models.dart';
import '../data/recent_households.dart';

enum LoadState { idle, loading, loaded, error }

/// One request's lifecycle: its state, its result or error, and whether it
/// has been slow enough to say the service is waking up.
class Loadable<T> {
  LoadState _state = LoadState.idle;
  T? _value;
  ApiException? _error;
  bool _waking = false;
  Timer? _timer;

  /// Incremented per request, so a slow earlier answer cannot overwrite a
  /// later one when the user steps months faster than the service replies.
  int _ticket = 0;

  LoadState get state => _state;
  T? get value => _value;
  ApiException? get error => _error;
  bool get waking => _waking;
  bool get isLoading => _state == LoadState.loading;

  void _reset() {
    _timer?.cancel();
    _ticket++;
    _state = LoadState.idle;
    _value = null;
    _error = null;
    _waking = false;
  }
}

class ForecastController extends ChangeNotifier {
  ForecastController({
    required ForecastApi api,
    required RecentHouseholds recent,
    YearMonth? dataLastMonth,
    this.wakingAfter = const Duration(seconds: 5),
  }) : _client = api,
       _recentStore = recent,
       _configuredLastMonth = dataLastMonth;

  final ForecastApi _client;
  final RecentHouseholds _recentStore;

  /// From --dart-define=DATA_LAST_MONTH; see AppConfig for the limitation.
  final YearMonth? _configuredLastMonth;

  /// A demo household's own last complete month, which replaces the
  /// configured one while it is selected: its data ends somewhere else.
  YearMonth? _householdLastMonth;

  YearMonth? get dataLastMonth => _householdLastMonth ?? _configuredLastMonth;

  /// IR-04: when to tell the user the service is waking up.
  final Duration wakingAfter;

  /// How many months the comparison shows before and after the selected one,
  /// as in wireframe 4.14e (Jul-Nov around October).
  static const comparisonBefore = 3;
  static const comparisonAfter = 1;

  /// A demo household's comparison: the month in progress and the next
  /// three. Months before it are its history, or before its history began,
  /// and none of them has a forecast to show.
  static const demoComparisonMonths = 4;

  String? _householdId;
  YearMonth? _month;
  List<String> _recent = const [];
  bool _disposed = false;

  final forecast = Loadable<ForecastResult>();
  final budget = Loadable<BudgetResult>();
  final comparison = Loadable<List<MonthForecast>>();
  final insights = Loadable<InsightsResult>();
  final affordability = Loadable<AffordabilityResult>();

  /// The last check asked for, so a retry repeats it exactly.
  ({Decimal available, Decimal amount, String? category})? _affordQuery;

  /// The month the current insights were loaded for.
  YearMonth? _insightsMonth;

  /// The first month of the current comparison, so it reloads only when the
  /// months it would show have actually changed.
  YearMonth? _comparisonStart;

  String? get householdId => _householdId;
  YearMonth? get month => _month;
  List<String> get recentHouseholds => _recent;

  /// The state of Figure 4.8, which is the state of the forecast request.
  LoadState get state => forecast.state;

  Future<void> loadRecent() async {
    _recent = await _recentStore.load();
    _notify();
  }

  /// Idle -> Loading. Clears everything belonging to the previous household.
  /// [lastMonth] is a demo household's last complete month.
  Future<void> selectHousehold(
    String id,
    YearMonth month, {
    YearMonth? lastMonth,
  }) async {
    final userId = id.trim();
    _householdId = userId;
    final load = reload(month, lastMonth: lastMonth);
    _recent = await _recentStore.add(userId);
    _notify();
    await load;
  }

  /// The same household, after its data changed underneath the screens (a
  /// demo household was given a budget or another month): everything loaded
  /// so far is stale, so it is dropped and the forecast is fetched again.
  Future<void> reload(YearMonth month, {YearMonth? lastMonth}) {
    _month = month;
    _householdLastMonth = lastMonth;
    budget._reset();
    comparison._reset();
    _comparisonStart = null;
    insights._reset();
    _insightsMonth = null;
    _resetAffordability();
    return loadForecast();
  }

  /// Loaded -> Idle ("change household").
  void changeHousehold() {
    _householdId = null;
    _month = null;
    _householdLastMonth = null;
    forecast._reset();
    budget._reset();
    comparison._reset();
    _comparisonStart = null;
    insights._reset();
    _insightsMonth = null;
    _resetAffordability();
    _notify();
  }

  /// Steps the selected month without returning to the household screen.
  Future<void> changeMonth(int delta) {
    _month = _month!.plus(delta);
    // A check belongs to its month.
    _resetAffordability();
    return loadForecast();
  }

  Future<void> loadForecast() => _run(
    forecast,
    () => _client.getForecast(_householdId!, _month!.month, _month!.year),
  );

  /// The budget belongs to the household, not the month: loaded once per
  /// household unless [force]d by a retry.
  Future<void> loadBudget({bool force = false}) async {
    if (!force && budget.state != LoadState.idle) return;
    await _run(budget, () => _client.getBudget(_householdId!));
  }

  /// Point and range for consecutive months around the selected one (FR-14).
  Future<void> loadComparison({bool force = false}) async {
    final months = comparisonMonths();
    if (!force &&
        _comparisonStart == months.first &&
        comparison.state != LoadState.idle) {
      return;
    }
    _comparisonStart = months.first;
    final userId = _householdId!;
    await _run(comparison, () async {
      final results = await Future.wait([
        for (final m in months) _client.getForecast(userId, m.month, m.year),
      ]);
      return [
        for (var i = 0; i < months.length; i++)
          MonthForecast(
            month: months[i],
            result: results[i],
            afterDataEnd: isAfterDataEnd(months[i]),
          ),
      ];
    });
  }

  /// The months the comparison shows: around the selected month for a
  /// sandbox household; for a demo household, [demoComparisonMonths] from the
  /// month in progress, whichever month is selected.
  List<YearMonth> comparisonMonths() {
    if (_householdLastMonth case final last?) {
      final inProgress = last.plus(1);
      return [
        for (var i = 0; i < demoComparisonMonths; i++) inProgress.plus(i),
      ];
    }
    return [
      for (var i = -comparisonBefore; i <= comparisonAfter; i++)
        _month!.plus(i),
    ];
  }

  /// Usual spend, spending calendar and discretionary trend for the months
  /// before the selected one. Reloads only when the month has changed.
  Future<void> loadInsights({bool force = false}) async {
    if (!force &&
        _insightsMonth == _month &&
        insights.state != LoadState.idle) {
      return;
    }
    _insightsMonth = _month;
    final month = _month!;
    await _run(
      insights,
      () => _client.getInsights(_householdId!, month.month, month.year),
    );
  }

  /// Can the household afford [amount] in the selected month, with
  /// [available] to spend? Answered by POST /affordability.
  Future<void> checkAffordability({
    required Decimal available,
    required Decimal amount,
    String? category,
  }) {
    _affordQuery = (available: available, amount: amount, category: category);
    return retryAffordability();
  }

  /// Repeats the last check, after an error.
  Future<void> retryAffordability() {
    final q = _affordQuery!;
    final month = _month!;
    return _run(
      affordability,
      () => _client.checkAffordability(
        _householdId!,
        month.month,
        month.year,
        available: q.available,
        amount: q.amount,
        category: q.category,
      ),
    );
  }

  void _resetAffordability() {
    affordability._reset();
    _affordQuery = null;
  }

  /// What changed: the forecast against usual spend, per category, largest
  /// change first. A category in only one of the two counts as 0 in the
  /// other. Empty until both the forecast and the insights are loaded.
  List<CategoryChange> changesFromUsual() {
    final result = forecast.value;
    final usual = insights.value?.usual;
    if (result == null || usual == null) return const [];
    final categories = {...result.breakdown.keys, ...usual.breakdown.keys};
    final changes = [
      for (final c in categories)
        CategoryChange(
          category: c,
          forecast: result.breakdown[c] ?? Decimal.zero,
          usual: usual.breakdown[c] ?? Decimal.zero,
        ),
    ]..sort((a, b) => b.change.abs().compareTo(a.change.abs()));
    return changes;
  }

  /// Drawn dashed in the month comparison.
  ///
  /// The month straight after the data ends is the genuine forecast — the one
  /// the service exists to make — so it is drawn solid. Every month after
  /// that is forecast from exactly the same history and adds no information
  /// (§4.4.9), so those are dashed. Wireframe 4.14e shows the same: data to
  /// September, October solid, November dashed.
  ///
  /// False for every month when DATA_LAST_MONTH was not supplied.
  bool isAfterDataEnd(YearMonth month) {
    final last = dataLastMonth;
    return last != null && month.isAfter(last.plus(1));
  }

  /// FR-13, computed here because the service does not flag overspending and
  /// is not to be changed to: every category whose forecast exceeds the
  /// declared budget by more than [isOverBudget] allows. Categories with no
  /// declared budget, or a budget of 0, cannot exceed one.
  List<String> categoriesOverBudget() {
    final result = forecast.value;
    final allocated = budget.value?.allocated;
    if (result == null || allocated == null) return const [];
    return [
      for (final entry in result.breakdownLargestFirst)
        if (isOverBudget(entry.value, allocated[entry.key])) entry.key,
    ];
  }

  /// Over by more than 2% AND more than KSh 100: a household simulated from
  /// its own budget lands a few shillings either side of it, and "over by
  /// KSh 39" is noise, not a warning. A budget of 0 is no budget.
  static bool isOverBudget(Decimal forecast, Decimal? budget) =>
      budget != null &&
      budget > Decimal.zero &&
      forecast > budget * _overShare &&
      forecast - budget > _overMargin;

  static final _overShare = Decimal.parse('1.02');
  static final _overMargin = Decimal.fromInt(100);

  Future<void> _run<T>(Loadable<T> slot, Future<T> Function() fetch) async {
    slot._timer?.cancel();
    final ticket = ++slot._ticket;
    slot
      .._state = LoadState.loading
      .._error = null
      .._waking = false;
    slot._timer = Timer(wakingAfter, () {
      if (slot._ticket == ticket && slot.isLoading) {
        slot._waking = true;
        _notify();
      }
    });
    _notify();

    try {
      final value = await fetch();
      if (slot._ticket != ticket) return;
      slot
        .._value = value
        .._state = LoadState.loaded;
    } on ApiException catch (error) {
      if (slot._ticket != ticket) return;
      slot
        .._error = error
        .._state = LoadState.error;
    } catch (error) {
      if (slot._ticket != ticket) return;
      slot
        .._error = ApiException.invalidResponse('$error')
        .._state = LoadState.error;
    } finally {
      if (slot._ticket == ticket) {
        slot._timer?.cancel();
        slot._waking = false;
      }
    }
    _notify();
  }

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    for (final slot in [
      forecast,
      budget,
      comparison,
      insights,
      affordability,
    ]) {
      slot._timer?.cancel();
    }
    super.dispose();
  }
}

/// One category's forecast set against its usual spend.
class CategoryChange {
  const CategoryChange({
    required this.category,
    required this.forecast,
    required this.usual,
  });

  final String category;
  final Decimal forecast;
  final Decimal usual;

  Decimal get change => forecast - usual;
}
