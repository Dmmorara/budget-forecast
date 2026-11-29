// The Afford tab: the check is sent with exact amounts, each verdict is shown
// with its label and figures, "unknown" explains rather than errs, and an
// error offers a retry that repeats the same check.

import 'package:budget_forecast_client/data/affordability.dart';
import 'package:budget_forecast_client/data/api_exception.dart';
import 'package:budget_forecast_client/presentation/screens/afford_screen.dart';
import 'package:decimal/decimal.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support.dart';

Map<String, Object?> withVerdict(String verdict, String explanation) => {
  ...h015Tight,
  'verdict': verdict,
  'explanation': explanation,
};

final affordable = {
  ...withVerdict(
    'affordable',
    'Yes: even if this month\'s spending comes in at the top of its range, '
        'KSh 19,929 would be left after the purchase.',
  ),
  'available': 100000.0,
  'freeLikely': 33715.23,
  'freeCautious': 24929.37,
  'category': null,
  'categoryBudget': null,
  'categoryForecast': null,
  'overBudgetBy': null,
};

final notAffordable = withVerdict(
  'not_affordable',
  'Not this month: with KSh 66,285 likely still to go out, the purchase '
      'would leave the month KSh 1,285 short.',
);

const unknown = {
  'userId': 'nobody',
  'month': 10,
  'year': 2026,
  'verdict': 'unknown',
  'explanation':
      "Can't tell yet: there are fewer than three months of spending "
      'history before October 2026, or the household is not known, so '
      'there is no forecast to check the purchase against.',
  'available': 80000.0,
  'amount': 5000.0,
  'spentSoFar': 0.0,
  'committedLikely': null,
  'committedCautious': null,
  'freeLikely': null,
  'freeCautious': null,
  'category': null,
  'categoryBudget': null,
  'categoryForecast': null,
  'overBudgetBy': null,
  'riskFlag': 'insufficient_history',
  'method': 'blend:history0.8_budget0.2 (no history for user)',
  'isSynthetic': true,
};

Future<void> openAfford(WidgetTester tester, FakeForecastApi api) async {
  await pumpApp(tester, api: api);
  await showForecast(tester, 'h015');
  await tester.tap(find.text('Afford'));
  await tester.pumpAndSettle();
}

Future<void> check(
  WidgetTester tester, {
  String available = '80000',
  String amount = '5000',
  String? category,
}) async {
  await tester.enterText(find.byKey(const Key('afford-available')), available);
  await tester.enterText(find.byKey(const Key('afford-amount')), amount);
  if (category != null) {
    await tester.tap(find.byKey(const Key('afford-category')));
    await tester.pumpAndSettle();
    await tester.tap(find.text(category).last);
    await tester.pumpAndSettle();
  }
  await tester.tap(find.byKey(const Key('afford-check')));
  await tester.pumpAndSettle();
}

String verdictText(WidgetTester tester) =>
    tester.widget<Text>(find.byKey(const Key('afford-verdict'))).data!;

void main() {
  testWidgets('the tab sits after Budget and keeps the synthetic notice', (
    tester,
  ) async {
    await openAfford(tester, FakeForecastApi());
    final labels = tester
        .widgetList<NavigationDestination>(find.byType(NavigationDestination))
        .map((d) => d.label)
        .toList();
    expect(labels.indexOf('Afford'), labels.indexOf('Budget') + 1);
    expect(find.text('All figures are synthetic'), findsOneWidget);
    expect(find.text('Can I afford it?'), findsWidgets);
  });

  testWidgets('the money asked for is the balance now', (tester) async {
    await openAfford(tester, FakeForecastApi());
    expect(find.text('Money you have left now'), findsOneWidget);
    expect(find.text('your balance right now'), findsOneWidget);
  });

  testWidgets('amounts are grouped as typed and sent exactly', (tester) async {
    final api = FakeForecastApi();
    await openAfford(tester, api);
    await check(
      tester,
      available: '80000',
      amount: '5000',
      category: 'Groceries',
    );

    expect(find.text('80,000'), findsOneWidget);
    expect(api.affordabilityCalls, ['h015 2026-10 80000 5000 Groceries']);
  });

  testWidgets('tight: the label, the figures and the over-budget warning', (
    tester,
  ) async {
    await openAfford(tester, FakeForecastApi());
    await check(tester, category: 'Groceries');

    expect(verdictText(tester), 'Tight');
    expect(find.byIcon(Icons.warning_amber_rounded), findsOneWidget);
    expect(textContaining('Probably, but it is tight'), findsOneWidget);
    expect(find.text('KSh 80,000'), findsOneWidget);
    expect(find.text('KSh 66,285'), findsOneWidget); // committed, likely
    expect(find.text('KSh 75,071'), findsOneWidget); // committed, cautious
    expect(find.text('KSh 8,715'), findsOneWidget); // left, likely
    expect(find.text('KSh -71'), findsOneWidget); // left, cautious
    expect(find.byKey(const Key('afford-over-budget')), findsOneWidget);
    expect(find.byKey(const Key('afford-no-budget')), findsNothing);
    expect(
      textContaining(
        'Groceries would be KSh 5,728 over its budget of KSh 12,900',
      ),
      findsOneWidget,
    );
  });

  testWidgets('affordable, with no category and so no warning', (tester) async {
    await openAfford(
      tester,
      FakeForecastApi(affordability: (_, _, _, _, _, _) => affordable),
    );
    await check(tester, available: '100000');

    expect(verdictText(tester), 'Affordable');
    expect(find.byIcon(Icons.check_circle_rounded), findsOneWidget);
    expect(find.byKey(const Key('afford-over-budget')), findsNothing);
    expect(find.byKey(const Key('afford-no-budget')), findsNothing);
  });

  testWidgets('a category with no budget says so, and is not over it', (
    tester,
  ) async {
    await openAfford(
      tester,
      FakeForecastApi(
        affordability: (_, _, _, _, _, _) => {
          ...affordable,
          'category': 'Groceries',
          'categoryBudget': null,
          'categoryForecast': 0.0,
          'categoryHasBudget': false,
        },
      ),
    );
    await check(tester, category: 'Groceries');

    expect(find.byKey(const Key('afford-no-budget')), findsOneWidget);
    expect(textContaining('No budget is set for Groceries'), findsOneWidget);
    expect(find.byKey(const Key('afford-over-budget')), findsNothing);
  });

  testWidgets('not affordable', (tester) async {
    await openAfford(
      tester,
      FakeForecastApi(affordability: (_, _, _, _, _, _) => notAffordable),
    );
    await check(tester);

    expect(verdictText(tester), 'Not affordable');
    expect(find.byIcon(Icons.cancel_rounded), findsOneWidget);
    expect(textContaining('Not this month'), findsOneWidget);
  });

  testWidgets('unknown explains, and shows nothing as committed', (
    tester,
  ) async {
    await openAfford(
      tester,
      FakeForecastApi(affordability: (_, _, _, _, _, _) => unknown),
    );
    await check(tester);

    expect(verdictText(tester), "Can't tell yet");
    expect(find.byIcon(Icons.hourglass_empty_rounded), findsOneWidget);
    expect(textContaining('fewer than three months'), findsOneWidget);
    expect(find.text('Still committed, likely'), findsNothing);
    expect(find.text('Left after the purchase, likely'), findsNothing);
  });

  testWidgets('an error offers a retry that repeats the same check', (
    tester,
  ) async {
    var fail = true;
    final api = FakeForecastApi(
      affordability: (_, _, _, _, _, _) {
        if (fail) throw network;
        return h015Tight;
      },
    );
    await openAfford(tester, api);
    await check(tester, category: 'Groceries');

    expect(find.text('Cannot reach the service'), findsOneWidget);
    fail = false;
    await tester.tap(find.text('Retry'));
    await tester.pumpAndSettle();

    expect(verdictText(tester), 'Tight');
    expect(api.affordabilityCalls, hasLength(2));
    expect(api.affordabilityCalls.toSet(), hasLength(1));
  });

  testWidgets('empty or zero amounts are caught before any request', (
    tester,
  ) async {
    final api = FakeForecastApi();
    await openAfford(tester, api);
    await check(tester, available: '', amount: '0');

    expect(find.text('Enter an amount above zero'), findsOneWidget);
    expect(find.text('Enter a price above zero'), findsOneWidget);
    expect(api.affordabilityCalls, isEmpty);
  });

  testWidgets('changing month clears the check', (tester) async {
    final controller = await pumpApp(tester);
    await showForecast(tester, 'h015');
    await tester.tap(find.text('Afford'));
    await tester.pumpAndSettle();
    await check(tester);
    expect(find.byKey(const Key('afford-verdict')), findsOneWidget);

    await controller.changeMonth(1);
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('afford-verdict')), findsNothing);
  });

  group('parsing', () {
    test('money is exact and a free figure takes the purchase off', () {
      final r = AffordabilityResult.fromJson(h015Tight);
      expect(r.verdict, Verdict.tight);
      expect(r.freeLikely, Decimal.parse('13715.23'));
      expect(r.freeAfterLikely, Decimal.parse('8715.23'));
      expect(r.freeAfterCautious, Decimal.parse('-70.63'));
      expect(r.isOverBudget, isTrue);
    });

    test('an unexpected verdict is an error, never a label', () {
      expect(
        () => AffordabilityResult.fromJson({...h015Tight, 'verdict': 'maybe'}),
        throwsA(isA<ApiException>()),
      );
    });

    test('shillings parse with or without separators', () {
      expect(parseShillings('80,000'), Decimal.fromInt(80000));
      expect(parseShillings('5000'), Decimal.fromInt(5000));
      expect(parseShillings(''), isNull);
      expect(parseShillings('12.5'), isNull);
    });
  });
}
