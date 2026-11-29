/// Afford: can this household afford a purchase in the selected month?
///
/// The check is POST /affordability, which reads the same forecast as the
/// Forecast tab: what is still committed this month in the likely and the
/// cautious (top of range) readings, and what is left after the purchase.
library;

import 'package:decimal/decimal.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import '../../data/affordability.dart';
import '../../state/demo_controller.dart';
import '../../state/forecast_controller.dart';
import '../format.dart';
import '../theme.dart';
import '../widgets/common.dart';

class AffordScreen extends StatefulWidget {
  const AffordScreen({super.key});

  @override
  State<AffordScreen> createState() => _AffordScreenState();
}

class _AffordScreenState extends State<AffordScreen> {
  final _formKey = GlobalKey<FormState>();
  final _available = TextEditingController();
  final _amount = TextEditingController();
  String? _category;

  @override
  void initState() {
    super.initState();
    // The category list is the household's budget and forecast categories.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) context.read<ForecastController>().loadBudget();
    });
  }

  @override
  void dispose() {
    _available.dispose();
    _amount.dispose();
    super.dispose();
  }

  void _check() {
    if (!_formKey.currentState!.validate()) return;
    context.read<ForecastController>().checkAffordability(
      available: parseShillings(_available.text)!,
      amount: parseShillings(_amount.text)!,
      category: _category,
    );
  }

  /// What the service will count as spent so far: a demo household's spends
  /// in its month in progress, and nothing for any other household or month.
  static Decimal _spentSoFar(
    BuildContext context,
    ForecastController controller,
  ) {
    final demo = context.watch<DemoController?>()?.household;
    if (demo == null ||
        demo.userId != controller.householdId ||
        demo.month != controller.month) {
      return Decimal.zero;
    }
    return sum(demo.spentThisMonth.values);
  }

  static String? _positive(String? text, String what) {
    final value = parseShillings(text ?? '');
    return value == null || value <= Decimal.zero
        ? 'Enter $what above zero'
        : null;
  }

  @override
  Widget build(BuildContext context) {
    final controller = context.watch<ForecastController>();
    final categories = {
      ...?controller.budget.value?.allocated.keys,
      ...?controller.forecast.value?.breakdown.keys,
    }.toList()..sort();
    final category = categories.contains(_category) ? _category : null;
    final spent = _spentSoFar(context, controller);

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
      children: [
        ContextLine(
          '${householdName(context, controller.householdId)}  |  '
          '${monthLabel(controller.month!)}',
        ),
        const SyntheticNotice(),
        const SizedBox(height: 16),
        SectionCard(
          title: 'Can I afford it?',
          child: Form(
            key: _formKey,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                TextFormField(
                  key: const Key('afford-available'),
                  controller: _available,
                  keyboardType: TextInputType.number,
                  inputFormatters: const [ThousandsFormatter()],
                  // The balance now: the check takes what is still to go
                  // out this month, after what has already been spent.
                  decoration: InputDecoration(
                    labelText: 'Money you have left now',
                    prefixText: 'KSh ',
                    helperText: spent > Decimal.zero
                        ? 'after the ${kes(spent)} already spent this month'
                        : 'your balance right now',
                  ),
                  validator: (v) => _positive(v, 'an amount'),
                ),
                const SizedBox(height: 12),
                TextFormField(
                  key: const Key('afford-amount'),
                  controller: _amount,
                  keyboardType: TextInputType.number,
                  inputFormatters: const [ThousandsFormatter()],
                  decoration: const InputDecoration(
                    labelText: 'Purchase amount',
                    prefixText: 'KSh ',
                  ),
                  validator: (v) => _positive(v, 'a price'),
                  onFieldSubmitted: (_) => _check(),
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String?>(
                  key: const Key('afford-category'),
                  initialValue: category,
                  isExpanded: true,
                  decoration: const InputDecoration(
                    labelText: 'Category (optional)',
                  ),
                  items: [
                    const DropdownMenuItem<String?>(
                      value: null,
                      child: Text('No category'),
                    ),
                    for (final c in categories)
                      DropdownMenuItem<String?>(value: c, child: Text(c)),
                  ],
                  onChanged: (c) => setState(() => _category = c),
                ),
                const SizedBox(height: 18),
                FilledButton(
                  key: const Key('afford-check'),
                  onPressed: controller.affordability.isLoading ? null : _check,
                  style: FilledButton.styleFrom(
                    minimumSize: const Size.fromHeight(52),
                  ),
                  child: const Text('Check'),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 16),
        switch (controller.affordability.state) {
          LoadState.idle => const SizedBox.shrink(),
          LoadState.loading => LoadingView(
            waking: controller.affordability.waking,
            what: 'the check',
          ),
          LoadState.error => ErrorView(
            error: controller.affordability.error!,
            onRetry: controller.retryAffordability,
          ),
          LoadState.loaded => AffordabilityCard(
            result: controller.affordability.value!,
          ),
        },
      ],
    );
  }
}

/// The verdict, large, then the figures behind it.
class AffordabilityCard extends StatelessWidget {
  const AffordabilityCard({super.key, required this.result});

  final AffordabilityResult result;

  static String label(Verdict v) => switch (v) {
    Verdict.affordable => 'Affordable',
    Verdict.tight => 'Tight',
    Verdict.notAffordable => 'Not affordable',
    Verdict.unknown => "Can't tell yet",
  };

  static IconData icon(Verdict v) => switch (v) {
    Verdict.affordable => Icons.check_circle_rounded,
    Verdict.tight => Icons.warning_amber_rounded,
    Verdict.notAffordable => Icons.cancel_rounded,
    Verdict.unknown => Icons.hourglass_empty_rounded,
  };

  /// (background, foreground). The label and icon carry the verdict, so it
  /// never rests on colour alone.
  static (Color, Color) colours(Verdict v) => switch (v) {
    Verdict.affordable => (Palette.mint, Palette.forest),
    Verdict.tight => (Palette.cautionBg, Palette.cautionInk),
    Verdict.notAffordable => (Palette.overBg, Palette.over),
    Verdict.unknown => (Palette.cream, Palette.muted),
  };

  @override
  Widget build(BuildContext context) {
    final textTheme = Theme.of(context).textTheme;
    final r = result;
    final (background, foreground) = colours(r.verdict);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        NoticeBanner(
          icon: icon(r.verdict),
          background: background,
          foreground: foreground,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                label(r.verdict),
                key: const Key('afford-verdict'),
                style: textTheme.headlineSmall?.copyWith(
                  color: foreground,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 6),
              Text(r.explanation, style: const TextStyle(color: Palette.ink)),
            ],
          ),
        ),
        const SizedBox(height: 16),
        SectionCard(
          title: 'How it adds up',
          child: Column(
            children: [
              _Row('Available', kes(r.available)),
              _Row('Purchase', kes(r.amount)),
              _Row('Spent so far this month', kes(r.spentSoFar)),
              if (r.committedLikely case final likely?)
                _Row('Still committed, likely', kes(likely)),
              if (r.committedCautious case final cautious?)
                _Row('Still committed, cautious', kes(cautious)),
              if (r.freeAfterLikely case final free?)
                _Row(
                  'Left after the purchase, likely',
                  kes(free),
                  strong: true,
                ),
              if (r.freeAfterCautious case final free?)
                _Row(
                  'Left after the purchase, cautious',
                  kes(free),
                  strong: true,
                ),
            ],
          ),
        ),
        if (r.hasNoBudget) ...[
          const SizedBox(height: 16),
          NoticeBanner(
            key: const Key('afford-no-budget'),
            icon: Icons.info_outline_rounded,
            background: Palette.cream,
            foreground: Palette.muted,
            child: Text(
              'No budget is set for ${r.category}.',
              style: const TextStyle(color: Palette.ink),
            ),
          ),
        ],
        if (r.isOverBudget) ...[
          const SizedBox(height: 16),
          NoticeBanner(
            key: const Key('afford-over-budget'),
            icon: Icons.account_balance_wallet_outlined,
            background: Palette.overBg,
            foreground: Palette.over,
            child: Text(
              '${r.category} would be ${kes(r.overBudgetBy!)} over its '
              'budget of ${kes(r.categoryBudget!)}: '
              '${kes(r.categoryForecast!)} forecast plus this purchase.',
              style: const TextStyle(color: Palette.ink),
            ),
          ),
        ],
      ],
    );
  }
}

class _Row extends StatelessWidget {
  const _Row(this.label, this.value, {this.strong = false});

  final String label;
  final String value;
  final bool strong;

  @override
  Widget build(BuildContext context) {
    final style = strong
        ? Theme.of(context).textTheme.titleSmall
        : Theme.of(context).textTheme.bodyMedium;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Row(
        children: [
          Expanded(
            child: Text(
              label,
              style: style?.copyWith(color: strong ? null : Palette.muted),
            ),
          ),
          Text(value, style: style),
        ],
      ),
    );
  }
}

/// "80,000" -> 80000. Null for anything but digits and separators.
Decimal? parseShillings(String text) {
  final digits = text.replaceAll(',', '').trim();
  if (!RegExp(r'^\d{1,10}$').hasMatch(digits)) return null;
  return Decimal.parse(digits);
}

/// Whole shillings, grouped as they are typed: "80000" shows as "80,000".
class ThousandsFormatter extends TextInputFormatter {
  const ThousandsFormatter();

  @override
  TextEditingValue formatEditUpdate(
    TextEditingValue oldValue,
    TextEditingValue newValue,
  ) {
    final digits = newValue.text.replaceAll(RegExp(r'\D'), '');
    if (digits.isEmpty) return const TextEditingValue();
    final trimmed = digits.length > 10 ? digits.substring(0, 10) : digits;
    final grouped = StringBuffer();
    for (var i = 0; i < trimmed.length; i++) {
      if (i > 0 && (trimmed.length - i) % 3 == 0) grouped.write(',');
      grouped.write(trimmed[i]);
    }
    final text = grouped.toString();
    return TextEditingValue(
      text: text,
      selection: TextSelection.collapsed(offset: text.length),
    );
  }
}
