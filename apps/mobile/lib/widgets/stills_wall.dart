import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../theme/avera_tokens.dart';
import 'still_motion.dart';

/// Unified Stills Waterfall Wall (1:1 translation of amane-hap StillsWall.ets).
///
/// Rules (DESIGN_UI_RULES.md §2.5):
/// - Strictly lays out by server-provided `aspectRatio` (clamped 0.42..2.8), NEVER fixed height.
/// - Independently persists `stillColumns` (1–4) decoupled from poster `gridColumns` (2–4).
/// - Two-finger pinch zoom adjusts `stillColumns`.
class StillsWall extends StatefulWidget {
  const StillsWall({
    super.key,
    required this.urls,
    this.ratios = const [],
    this.liveUrls = const [],
    this.liveActive = false,
    this.showLike = false,
    this.liked = const [],
    this.mined = const [],
    this.onPick,
    this.onLike,
    this.onImageError,
  });

  final List<String> urls;
  final List<double> ratios;
  final List<String> liveUrls;
  final bool liveActive;
  final bool showLike;
  final List<bool> liked;
  final List<bool> mined;
  final ValueChanged<int>? onPick;
  final ValueChanged<int>? onLike;
  final void Function(int index, String url)? onImageError;

  @override
  State<StillsWall> createState() => _StillsWallState();
}

class _StillsWallState extends State<StillsWall> {
  static const double _colGap = 8.0;
  static const double _fallbackRatio = 1.5;
  static const double _minRatio = 0.42;
  static const double _maxRatio = 2.8;

  final Set<String> _failedUrls = <String>{};

  @override
  void didUpdateWidget(covariant StillsWall oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (_failedUrls.isNotEmpty) {
      final current = widget.urls.map((u) => u.trim()).toSet();
      _failedUrls.retainWhere(current.contains);
    }
  }

  double _ratioAt(int i) {
    final raw = (i < widget.ratios.length && widget.ratios[i].isFinite && widget.ratios[i] > 0)
        ? widget.ratios[i]
        : _fallbackRatio;
    return raw.clamp(_minRatio, _maxRatio);
  }

  String _liveUrlAt(int i) =>
      (i >= 0 && i < widget.liveUrls.length) ? widget.liveUrls[i].trim() : '';

  void _handleTileError(int index, String rawUrl) {
    final trimmed = rawUrl.trim();
    if (trimmed.isEmpty) return;
    if (_failedUrls.add(trimmed) && mounted) {
      setState(() {});
    }
    final callback = widget.onImageError;
    if (callback == null) return;
    if (index >= 0 && index < widget.urls.length && widget.urls[index].trim() == trimmed) {
      callback(index, rawUrl);
      return;
    }
    final moved = widget.urls.indexWhere((u) => u.trim() == trimmed);
    if (moved >= 0) {
      callback(moved, widget.urls[moved]);
    }
  }

  @override
  Widget build(BuildContext context) {
    final validIndices = <int>[];
    for (int i = 0; i < widget.urls.length; i++) {
      final u = widget.urls[i].trim();
      if (u.isEmpty || _failedUrls.contains(u)) continue;
      validIndices.add(i);
    }
    if (validIndices.isEmpty) return const SizedBox.shrink();

    final app = AveraAppScope.of(context);
    final cols = app.preferences.stillColumns.clamp(1, 4);

    // Greedy shortest-column allocation (identical to StillsWall.ets)
    final buckets = List<List<int>>.generate(cols, (_) => <int>[]);
    final heights = List<double>.filled(cols, 0.0);
    for (final i in validIndices) {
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
                    _buildTile(app, c, buckets[c][j]),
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
    AveraAppState app,
    int colIndex,
    int i,
  ) {
    final rawUrl = widget.urls[i];
    final trimmedUrl = rawUrl.trim();
    final rawLive = _liveUrlAt(i);
    final resolvedStatic = app.api.resolveUrl(trimmedUrl);
    final resolvedLive = rawLive.isNotEmpty ? app.api.resolveUrl(rawLive) : '';
    final isLiked = i < widget.liked.length && widget.liked[i];
    final isMined = i < widget.mined.length && widget.mined[i];

    return Stack(
      key: ValueKey<String>('still-c$colIndex-$i-$trimmedUrl'),
      children: [
        GestureDetector(
          onTap: () => widget.onPick?.call(i),
          child: ClipRRect(
            borderRadius: BorderRadius.circular(10),
            child: AspectRatio(
              aspectRatio: _ratioAt(i),
              child: StillMotionImage(
                staticUrl: resolvedStatic,
                liveUrl: resolvedLive,
                liveActive: widget.liveActive,
                fit: BoxFit.cover,
                onStaticError: () => _handleTileError(i, rawUrl),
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
        if (widget.showLike)
          Positioned(
            top: 6,
            right: 6,
            child: GestureDetector(
              onTap: () => widget.onLike?.call(i),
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
