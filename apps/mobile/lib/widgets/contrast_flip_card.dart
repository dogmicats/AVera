import 'dart:async';
import 'dart:math' as math;
import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'edge_light.dart';
import 'glass_kit.dart';

/// Hard Bone #3: Contrast 3D Flip Card Blindbox Wall (反差 3D 翻卡盲盒).
///
/// Engineering invariants (DESIGN_CLIENTS_PARITY §5 & DESIGN_UI_RULES §4.2):
/// 1. Locks every card slot strictly to server-probed `pair.aspectRatio` -> ZERO layout reflow.
/// 2. Silently pre-decodes back image via `precacheImage` as soon as card mounts -> ZERO white flash on flip.
/// 3. Full-wall flip uses staggered 48ms wave Y-axis 3D rotation (`Matrix4` perspective 0.0014),
///    swapping front/back seamlessly at `pi / 2`.
class ContrastFlipWall extends StatefulWidget {
  const ContrastFlipWall({
    super.key,
    required this.pairs,
    required this.onOpenDetail,
  });

  final List<ContrastPair> pairs;
  final ValueChanged<ContrastPair> onOpenDetail;

  @override
  State<ContrastFlipWall> createState() => _ContrastFlipWallState();
}

class _ContrastFlipWallState extends State<ContrastFlipWall> {
  final Set<int> _flipped = <int>{};
  final List<Timer> _waveTimers = <Timer>[];
  bool _allFlipped = false;

  @override
  void dispose() {
    _cancelTimers();
    super.dispose();
  }

  void _cancelTimers() {
    for (final t in _waveTimers) {
      t.cancel();
    }
    _waveTimers.clear();
  }

  void _triggerWaveFlip() {
    _cancelTimers();
    final target = !_allFlipped;
    setState(() => _allFlipped = target);
    for (int i = 0; i < widget.pairs.length; i++) {
      // Staggered 48ms wave (within 40–60ms spec)
      final timer = Timer(Duration(milliseconds: i * 48), () {
        if (!mounted) return;
        setState(() {
          if (target) {
            _flipped.add(i);
          } else {
            _flipped.remove(i);
          }
        });
      });
      _waveTimers.add(timer);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (widget.pairs.isEmpty) {
      return const AveraEmptyState(
        icon: Icons.flip_rounded,
        title: '暂无可配对的反差翻卡素材',
        subtitle: '当影片同时具备封面/写真与多张剧照时，系统会自动按相近宽高比配对生成盲盒。',
      );
    }

    final app = AveraAppScope.of(context);
    final cols = app.preferences.stillColumns.clamp(1, 3);
    final buckets = List<List<int>>.generate(cols, (_) => <int>[]);
    final heights = List<double>.filled(cols, 0);
    for (int i = 0; i < widget.pairs.length; i++) {
      final ar = widget.pairs[i].aspectRatio.clamp(0.45, 2.4);
      int pick = 0;
      for (int c = 1; c < cols; c++) {
        if (heights[c] < heights[pick] - 0.001) pick = c;
      }
      buckets[pick].add(i);
      heights[pick] += 1.0 / ar;
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.only(bottom: 10),
          child: Row(
            children: [
              Expanded(
                child: Text(
                  '共 ${widget.pairs.length} 组反差盲盒 · 单击翻转，长按详情',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                ),
              ),
              const SizedBox(width: 8),
              GlassCapsule(
                label: _allFlipped ? '波浪翻回正面' : '整墙波浪翻转',
                icon: Icons.auto_awesome_rounded,
                active: _allFlipped,
                fontSize: 11.5,
                padH: 10,
                padV: 5,
                onTap: _triggerWaveFlip,
              ),
            ],
          ),
        ),
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            for (int c = 0; c < cols; c++) ...[
              if (c > 0) const SizedBox(width: 8),
              Expanded(
                child: Column(
                  children: [
                    for (int j = 0; j < buckets[c].length; j++) ...[
                      if (j > 0) const SizedBox(height: 8),
                      ContrastFlipCard(
                        pair: widget.pairs[buckets[c][j]],
                        flipped: _flipped.contains(buckets[c][j]),
                        onTap: () {
                          final idx = buckets[c][j];
                          setState(() {
                            if (_flipped.contains(idx)) {
                              _flipped.remove(idx);
                            } else {
                              _flipped.add(idx);
                            }
                          });
                        },
                        onLongPress: () => widget.onOpenDetail(widget.pairs[buckets[c][j]]),
                      ),
                    ],
                  ],
                ),
              ),
            ],
          ],
        ),
      ],
    );
  }
}

class ContrastFlipCard extends StatefulWidget {
  const ContrastFlipCard({
    super.key,
    required this.pair,
    required this.flipped,
    required this.onTap,
    this.onLongPress,
  });

  final ContrastPair pair;
  final bool flipped;
  final VoidCallback onTap;
  final VoidCallback? onLongPress;

  @override
  State<ContrastFlipCard> createState() => _ContrastFlipCardState();
}

class _ContrastFlipCardState extends State<ContrastFlipCard>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;
  late final Animation<double> _anim;
  bool _backPrecached = false;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 460),
      value: widget.flipped ? 1.0 : 0.0,
    );
    _anim = CurvedAnimation(parent: _ctrl, curve: Curves.easeInOutCubic);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _predecodeBackImage();
  }

  @override
  void didUpdateWidget(covariant ContrastFlipCard oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.pair.backUrl != widget.pair.backUrl) {
      _backPrecached = false;
      _predecodeBackImage();
    }
    if (oldWidget.flipped != widget.flipped) {
      if (widget.flipped) {
        _ctrl.forward();
      } else {
        _ctrl.reverse();
      }
    }
  }

  /// Silent background pre-decoding of back side -> 0ms flip with zero white flash!
  void _predecodeBackImage() {
    if (_backPrecached) return;
    final app = AveraAppScope.of(context);
    final backResolved = app.api.resolveUrl(widget.pair.backUrl);
    if (backResolved.isEmpty) return;
    _backPrecached = true;
    unawaited(
      precacheImage(CachedNetworkImageProvider(backResolved), context)
          .catchError((_) {}),
    );
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final frontUrl = app.api.resolveUrl(widget.pair.frontUrl);
    final backUrl = app.api.resolveUrl(widget.pair.backUrl);
    final lockedAr = widget.pair.aspectRatio.clamp(0.45, 2.4);

    return GestureDetector(
      onTap: widget.onTap,
      onLongPress: widget.onLongPress,
      child: AspectRatio(
        aspectRatio: lockedAr,
        child: AnimatedBuilder(
          animation: _anim,
          builder: (_, _) {
            final angle = _anim.value * math.pi;
            final showBack = angle > math.pi / 2;
            final transform = Matrix4.identity()
              ..setEntry(3, 2, 0.0014)
              ..rotateY(angle);

            return Transform(
              alignment: Alignment.center,
              transform: transform,
              child: ClipRRect(
                borderRadius: BorderRadius.circular(12),
                child: EdgeLight(
                  radius: 12,
                  level: 0.65,
                  bloomW: 2.5,
                  tint: showBack ? pal.accent2 : Colors.white,
                  child: showBack
                      ? Transform(
                          alignment: Alignment.center,
                          transform: Matrix4.identity()..rotateY(math.pi),
                          child: _buildFace(
                            url: backUrl,
                            badge: widget.pair.number,
                            accent: pal.accent,
                            isBack: true,
                          ),
                        )
                      : _buildFace(
                          url: frontUrl,
                          badge: widget.pair.actor.isNotEmpty
                              ? widget.pair.actor
                              : widget.pair.number,
                          accent: pal.accent,
                          isBack: false,
                        ),
                ),
              ),
            );
          },
        ),
      ),
    );
  }

  Widget _buildFace({
    required String url,
    required String badge,
    required Color accent,
    required bool isBack,
  }) {
    return Stack(
      fit: StackFit.expand,
      children: [
        AveraCachedImage(url: url, fit: BoxFit.cover),
        Positioned(
          left: 0,
          right: 0,
          bottom: 0,
          child: Container(
            padding: const EdgeInsets.fromLTRB(8, 18, 8, 6),
            decoration: const BoxDecoration(
              gradient: LinearGradient(
                begin: Alignment.topCenter,
                end: Alignment.bottomCenter,
                colors: [Colors.transparent, Color(0xCC0B0B0F)],
              ),
            ),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    badge,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                ),
                Icon(
                  isBack ? Icons.open_in_new_rounded : Icons.flip_rounded,
                  size: 12,
                  color: isBack ? accent : AveraTokens.textDim,
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}
