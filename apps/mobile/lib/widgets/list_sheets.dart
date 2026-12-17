import 'package:flutter/material.dart';
import '../core/browse_options.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'glass_kit.dart';

/// Unified list toolbar (1:1 from amane-hap ListSheets.ets).
class ListToolbar extends StatelessWidget {
  const ListToolbar({
    super.key,
    required this.label,
    required this.sortLabel,
    this.filterCount = 0,
    this.showFilter = true,
    this.extra,
    required this.onSort,
    required this.onFilter,
  });

  final String label;
  final String sortLabel;
  final int filterCount;
  final bool showFilter;
  final Widget? extra;
  final VoidCallback onSort;
  final VoidCallback onFilter;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(
        AveraTokens.pagePad,
        4,
        AveraTokens.pagePad,
        8,
      ),
      child: Row(
        children: [
          Expanded(
            child: Text(
              label,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 11.5,
                color: AveraTokens.textFaint,
              ),
            ),
          ),
          if (extra != null) ...[
            extra!,
            const SizedBox(width: 8),
          ],
          GlassCapsule(
            label: sortLabel,
            icon: Icons.swap_vert_rounded,
            fontSize: 12,
            padH: 11,
            padV: 6,
            onTap: onSort,
          ),
          if (showFilter) ...[
            const SizedBox(width: 8),
            GlassCapsule(
              label: filterCount > 0 ? '筛选 $filterCount' : '筛选',
              icon: Icons.tune_rounded,
              active: filterCount > 0,
              fontSize: 12,
              padH: 11,
              padV: 6,
              onTap: onFilter,
            ),
          ],
        ],
      ),
    );
  }
}

/// Filter chip group inside FilterSheet (1:1 from amane-hap ChipGroup).
class ChipGroup extends StatelessWidget {
  const ChipGroup({
    super.key,
    required this.title,
    required this.options,
    required this.current,
    this.trailing = '',
    required this.onPick,
    this.onTrailing,
  });

  final String title;
  final List<ChipOption> options;
  final String current;
  final String trailing;
  final ValueChanged<String> onPick;
  final VoidCallback? onTrailing;

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Text(
              title,
              style: const TextStyle(
                fontSize: 11.5,
                color: AveraTokens.textFaint,
                fontWeight: FontWeight.w500,
              ),
            ),
            const Spacer(),
            if (trailing.isNotEmpty)
              GestureDetector(
                onTap: onTrailing,
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                  decoration: BoxDecoration(
                    color: pal.card,
                    borderRadius: BorderRadius.circular(9),
                    border: Border.all(color: AveraTokens.stroke, width: 0.5),
                  ),
                  child: Text(
                    trailing,
                    style: const TextStyle(fontSize: 10.5, color: AveraTokens.textDim),
                  ),
                ),
              ),
          ],
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: options.map((opt) {
            final active = current == opt.key;
            return GestureDetector(
              onTap: () => onPick(opt.key),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
                decoration: BoxDecoration(
                  color: active ? pal.accent.withValues(alpha: 0.20) : pal.card,
                  borderRadius: BorderRadius.circular(14),
                  border: Border.all(
                    color: active ? pal.ink.withValues(alpha: 0.52) : AveraTokens.stroke,
                    width: active ? 1 : 0.5,
                  ),
                ),
                child: Text(
                  opt.label,
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: active ? FontWeight.w600 : FontWeight.normal,
                    color: active ? pal.ink : AveraTokens.textDim,
                  ),
                ),
              ),
            );
          }).toList(),
        ),
      ],
    );
  }
}

/// Unified SortSheet modal (1:1 from amane-hap SortSheet: explicit ↑/↓ toggle capsule).
Future<void> showAveraSortSheet(
  BuildContext context, {
  required List<SortOption> options,
  required String current,
  required String order,
  String noOrderKey = 'random',
  required void Function(String key, String order) onChanged,
}) {
  return showModalBottomSheet<void>(
    context: context,
    backgroundColor: Colors.transparent,
    isScrollControlled: true,
    builder: (ctx) {
      var cur = current;
      var ord = order;
      return StatefulBuilder(
        builder: (ctx, setModalState) {
          final pal = AveraThemeScope.paletteOf(ctx);
          return Container(
            decoration: BoxDecoration(
              color: pal.bgRaised,
              borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
              border: const Border(top: BorderSide(color: AveraTokens.strokeHi, width: 0.75)),
            ),
            child: SafeArea(
              top: false,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Padding(
                    padding: const EdgeInsets.fromLTRB(20, 16, 20, 8),
                    child: Row(
                      children: [
                        const Text(
                          '排序方式',
                          style: TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w600,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                        const Spacer(),
                        GestureDetector(
                          onTap: () => Navigator.of(ctx).pop(),
                          child: const Text(
                            '关闭',
                            style: TextStyle(fontSize: 13, color: AveraTokens.textFaint),
                          ),
                        ),
                      ],
                    ),
                  ),
                  Flexible(
                    child: ListView(
                      shrinkWrap: true,
                      children: options.map((opt) {
                        final selected = cur == opt.key;
                        return InkWell(
                          onTap: () {
                            cur = opt.key;
                            ord = opt.defaultOrder;
                            onChanged(cur, ord);
                            Navigator.of(ctx).pop();
                          },
                          child: Container(
                            height: 46,
                            padding: const EdgeInsets.symmetric(horizontal: 20),
                            child: Row(
                              children: [
                                Expanded(
                                  child: Text(
                                    opt.label,
                                    style: TextStyle(
                                      fontSize: 14,
                                      fontWeight: selected ? FontWeight.w600 : FontWeight.normal,
                                      color: selected ? pal.ink : AveraTokens.textPrimary,
                                    ),
                                  ),
                                ),
                                if (selected && opt.key != noOrderKey)
                                  GestureDetector(
                                    onTap: () {
                                      setModalState(() {
                                        ord = ord == 'asc' ? 'desc' : 'asc';
                                      });
                                      onChanged(cur, ord);
                                    },
                                    child: Container(
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 10,
                                        vertical: 4,
                                      ),
                                      decoration: BoxDecoration(
                                        color: pal.cardHi,
                                        borderRadius: BorderRadius.circular(8),
                                        border: Border.all(color: AveraTokens.stroke),
                                      ),
                                      child: Text(
                                        ord == 'asc' ? '↑ 正序' : '↓ 倒序',
                                        style: const TextStyle(
                                          fontSize: 11.5,
                                          color: AveraTokens.textPrimary,
                                        ),
                                      ),
                                    ),
                                  ),
                              ],
                            ),
                          ),
                        );
                      }).toList(),
                    ),
                  ),
                  const SizedBox(height: 12),
                ],
              ),
            ),
          );
        },
      );
    },
  );
}

/// Unified FilterSheet bottom drawer shell (1:1 from amane-hap BottomSheet).
Future<void> showAveraFilterSheet(
  BuildContext context, {
  String title = '筛选条件',
  String confirmLabel = '完成',
  required VoidCallback onReset,
  bool Function()? onConfirm,
  required WidgetBuilder contentBuilder,
}) {
  return showModalBottomSheet<void>(
    context: context,
    backgroundColor: Colors.transparent,
    isScrollControlled: true,
    builder: (ctx) {
      final pal = AveraThemeScope.paletteOf(ctx);
      final maxH = MediaQuery.sizeOf(ctx).height * 0.82;
      final bottomInset = MediaQuery.viewInsetsOf(ctx).bottom;
      return Padding(
        padding: EdgeInsets.only(bottom: bottomInset),
        child: Container(
        constraints: BoxConstraints(maxHeight: maxH),
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
          border: const Border(top: BorderSide(color: AveraTokens.strokeHi, width: 0.75)),
        ),
        child: SafeArea(
          top: false,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 16, 20, 10),
                child: Row(
                  children: [
                    Text(
                      title,
                      style: const TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w600,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                    const Spacer(),
                    GestureDetector(
                      onTap: onReset,
                      child: const Text(
                        '重置',
                        style: TextStyle(fontSize: 13, color: AveraTokens.textDim),
                      ),
                    ),
                  ],
                ),
              ),
              Flexible(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 6),
                  child: contentBuilder(ctx),
                ),
              ),
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 10, 20, 16),
                child: SizedBox(
                  width: double.infinity,
                  child: GlassPrimaryButton(
                    label: confirmLabel,
                    height: 42,
                    onTap: () {
                      if (onConfirm != null && !onConfirm()) return;
                      Navigator.of(ctx).pop();
                    },
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
      );
    },
  );
}
