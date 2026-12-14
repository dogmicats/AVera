import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'glass_kit.dart';

/// Unified Stills Waterfall Wall (1:1 translation of amane-hap StillsWall.ets).
///
/// Rules (DESIGN_UI_RULES.md §2.5):
/// - Strictly lays out by server-provided `aspectRatio` (clamped 0.42..2.8), NEVER fixed height.
/// - Independently persists `stillColumns` (1–4) decoupled from poster `gridColumns` (2–4).
/// - Two-finger pinch zoom adjusts `stillColumns`.
class StillsWall extends StatelessWidget {
  const StillsWall({
    super.key,
    required this.urls,
    this.ratios = const [],
    this.showLike = false,
    this.liked = const [],
    this.mined = const [],
    this.onPick,
    this.onLike,
  });

  final List<String> urls;
  final List<double> ratios;
  final bool showLike;
  final List<bool> liked;
  final List<bool> mined;
  final ValueChanged<int>? onPick;
  final ValueChanged<int>? onLike;

  static const double _colGap = 8.0;
  static const double _fallbackRatio = 1.5;
  static const double _minRatio = 0.42;
  static const double _maxRatio = 2.8;

  double _ratioAt(int i) {
    final r = (i < ratios.length && ratios[i] > 0) ? ratios[i] : _fallbackRatio;
    return r.clamp(_minRatio, _maxRatio);
  }

  @override
  Widget build(BuildContext context) {
    if (urls.isEmpty) return const SizedBox.shrink();
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final cols = app.preferences.stillColumns.clamp(1, 4);

    // Greedy shortest-column allocation (identical to StillsWall.ets)
    final buckets = List<List<int>>.generate(cols, (_) => <int>[]);
    final heights = List<double>.filled(cols, 0.0);
    for (int i = 0; i < urls.length; i++) {
      final h = 1.0 / _ratioAt(i);
      int pick = 0;
      for (int c = 1; c < cols; c++) {
        if (heights[c] < heights[pick] - 0.0001) pick = c;
      }
      buckets[pick].add(i);
      heights[pick] += h;
    }

    return GestureDetector(
      onScaleEnd: (d) {
        if (d.pointerCount >= 2) {
          app.zoomStillColumns(d.scaleVelocity > 0 ? 1.25 : 0.75);
        }
      },
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (int c = 0; c < cols; c++) ...[
            if (c > 0) const SizedBox(width: _colGap),
            Expanded(
              child: Column(
                children: [
                  for (int j = 0; j < buckets[c].length; j++) ...[
                    if (j > 0) const SizedBox(height: _colGap),
                    _buildTile(context, app, pal, buckets[c][j]),
                  ],
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildTile(
    BuildContext context,
    AveraAppState app,
    AveraPalette pal,
    int i,
  ) {
    final isLiked = i < liked.length && liked[i];
    final isMined = i < mined.length && mined[i];
    return Stack(
      children: [
        GestureDetector(
          onTap: () => onPick?.call(i),
          child: ClipRRect(
            borderRadius: BorderRadius.circular(10),
            child: AspectRatio(
              aspectRatio: _ratioAt(i),
              child: AveraCachedImage(
                url: app.api.resolveUrl(urls[i]),
                fit: BoxFit.cover,
              ),
            ),
          ),
        ),
        if (isMined)
          Positioned(
            left: 6,
            bottom: 6,
            child: IgnorePointer(
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                decoration: BoxDecoration(
                  color: const Color(0xA6000000),
                  borderRadius: BorderRadius.circular(6),
                ),
                child: const Text(
                  '◎ 我截的',
                  style: TextStyle(fontSize: 9, color: AveraTokens.gold),
                ),
              ),
            ),
          ),
        if (showLike)
          Positioned(
            top: 6,
            right: 6,
            child: GestureDetector(
              onTap: () => onLike?.call(i),
              child: Container(
                width: 28,
                height: 28,
                decoration: BoxDecoration(
                  color: const Color(0x66000000),
                  shape: BoxShape.circle,
                  border: Border.all(color: AveraTokens.strokeHi, width: 0.5),
                ),
                alignment: Alignment.center,
                child: Icon(
                  isLiked ? Icons.favorite_rounded : Icons.favorite_border_rounded,
                  size: 14,
                  color: isLiked ? const Color(0xFFFF6B93) : AveraTokens.textPrimary,
                ),
              ),
            ),
          ),
      ],
    );
  }
}
