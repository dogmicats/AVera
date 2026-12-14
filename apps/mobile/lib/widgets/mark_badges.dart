import 'package:flutter/material.dart';
import '../core/formatters.dart';
import '../theme/avera_theme.dart';

/// Single shared MarkBadges component (DESIGN_UI_RULES.md §2.2).
///
/// Consumes ONLY server-computed `item.marks` — client NEVER derives marks locally.
class MarkBadges extends StatelessWidget {
  const MarkBadges({
    super.key,
    required this.marks,
    this.max = 3,
    this.badgeSize = 9,
    this.onDark = true,
  });

  final List<String> marks;
  final int max;
  final double badgeSize;
  final bool onDark;

  @override
  Widget build(BuildContext context) {
    if (marks.isEmpty) return const SizedBox.shrink();
    final pal = AveraThemeScope.paletteOf(context);
    final shown = marks.length > max ? marks.sublist(0, max) : marks;
    final compact = badgeSize <= 8.5;

    return Wrap(
      spacing: 3,
      runSpacing: 3,
      children: shown.map((label) {
        return Container(
          padding: EdgeInsets.symmetric(
            horizontal: compact ? 4 : 6,
            vertical: compact ? 1.5 : 2.5,
          ),
          decoration: BoxDecoration(
            color: onDark ? const Color(0xCC000000) : pal.cardHi,
            borderRadius: BorderRadius.circular(4),
            border: compact
                ? null
                : Border.all(
                    color: onDark
                        ? const Color(0x26000000)
                        : const Color(0x26FFFFFF),
                    width: 0.5,
                  ),
          ),
          child: Text(
            label,
            style: TextStyle(
              fontSize: badgeSize,
              fontWeight: FontWeight.w600,
              color: markColor(label),
              height: 1.1,
            ),
          ),
        );
      }).toList(),
    );
  }
}
