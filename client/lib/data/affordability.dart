/// POST /affordability: can this household afford this purchase this month?
///
/// Money is Decimal throughout (IR-06), parsed with the same helpers as the
/// forecast. The committed and free figures are null for an "unknown"
/// verdict, when there is no forecast to check against.
library;

import 'package:decimal/decimal.dart';

import 'api_exception.dart';
import 'models.dart';

/// The closed set the service answers with. Anything else is an error.
enum Verdict {
  affordable('affordable'),
  tight('tight'),
  notAffordable('not_affordable'),
  unknown('unknown');

  const Verdict(this.wire);
  final String wire;

  static Verdict fromJson(Object? value) {
    for (final v in values) {
      if (v.wire == value) return v;
    }
    throw ApiException.invalidResponse('unexpected verdict "$value"');
  }
}

class AffordabilityResult {
  const AffordabilityResult({
    required this.verdict,
    required this.explanation,
    required this.available,
    required this.amount,
    required this.spentSoFar,
    required this.committedLikely,
    required this.committedCautious,
    required this.freeLikely,
    required this.freeCautious,
    required this.category,
    required this.categoryBudget,
    required this.categoryForecast,
    required this.categoryHasBudget,
    required this.overBudgetBy,
    required this.isSynthetic,
  });

  final Verdict verdict;
  final String explanation;
  final Decimal available;
  final Decimal amount;
  final Decimal spentSoFar;
  final Decimal? committedLikely;
  final Decimal? committedCautious;

  /// Before the purchase. [freeAfterLikely] and [freeAfterCautious] take it off.
  final Decimal? freeLikely;
  final Decimal? freeCautious;
  final String? category;
  final Decimal? categoryBudget;
  final Decimal? categoryForecast;

  /// With a category: false when the household set no budget (or 0) for it.
  final bool? categoryHasBudget;
  final Decimal? overBudgetBy;
  final bool isSynthetic;

  Decimal? get freeAfterLikely =>
      freeLikely == null ? null : freeLikely! - amount;
  Decimal? get freeAfterCautious =>
      freeCautious == null ? null : freeCautious! - amount;

  bool get isOverBudget => overBudgetBy != null && overBudgetBy! > Decimal.zero;

  bool get hasNoBudget => category != null && categoryHasBudget == false;

  factory AffordabilityResult.fromJson(Object? json) {
    if (json is! Map<String, Object?>) {
      throw ApiException.invalidResponse('response is not a JSON object');
    }
    Decimal? money(String key) => optionalMoneyFromJson(json[key], key);
    return AffordabilityResult(
      verdict: Verdict.fromJson(json['verdict']),
      explanation: json['explanation']?.toString() ?? '',
      available: moneyFromJson(json['available'], 'available'),
      amount: moneyFromJson(json['amount'], 'amount'),
      spentSoFar: moneyFromJson(json['spentSoFar'], 'spentSoFar'),
      committedLikely: money('committedLikely'),
      committedCautious: money('committedCautious'),
      freeLikely: money('freeLikely'),
      freeCautious: money('freeCautious'),
      category: json['category']?.toString(),
      categoryBudget: money('categoryBudget'),
      categoryForecast: money('categoryForecast'),
      categoryHasBudget: switch (json['categoryHasBudget']) {
        final bool b => b,
        _ => null,
      },
      overBudgetBy: money('overBudgetBy'),
      isSynthetic: json['isSynthetic'] != false,
    );
  }
}
