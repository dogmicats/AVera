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
import 'still_motion.dart';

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
    this.liveActive = true,
    this.onInvalid,
  });

  final List<ContrastPair> pairs;
  final ValueChanged<ContrastPair> onOpenDetail;
  final bool liveActive;
  final ValueChanged<ContrastPair>? onInvalid;

  @override
  State<ContrastFlipWall> createState() => _ContrastFlipWallState();
}

class _ContrastFlipWallState extends State<ContrastFlipWall> {
  final Set<String> _flippedKeys = <String>{};
  final Set<String> _invalidKeys = <String>{};
  final List<Timer> _waveTimers = <Timer>[];
  bool _allFlipped = false;

  static String _pairKey(ContrastPair pair) =>
      '${pair.id}|${pair.canonicalKey}|${pair.frontUrl}|${pair.backUrl}';

  static String _workKey(ContrastPair pair, int index) {
    if (pair.id > 0) return 'm:${pair.id}';
    if (pair.canonicalKey.trim().isNotEmpty) return 'k:${pair.canonicalKey.trim()}';
    if (pair.number.trim().isNotEmpty) return 'n:${pair.number.trim()}';
    return 'p:$index:${pair.backUrl}';
  }

  List<ContrastPair> _visiblePairs() {
    final out = <ContrastPair>[];
    for (final p in widget.pairs) {
      if (p.frontUrl.trim().isEmpty || p.backUrl.trim().isEmpty) continue;
      if (_invalidKeys.contains(_pairKey(p))) continue;
      out.add(p);
    }
    return out;
  }

  @override
  void didUpdateWidget(covariant ContrastFlipWall oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (identical(oldWidget.pairs, widget.pairs)) return;
    final oldKeys = oldWidget.pairs.map(_pairKey).toSet();
    final newKeys = widget.pairs.map(_pairKey).toSet();
    final hasOverlap = oldKeys.isNotEmpty && newKeys.isNotEmpty && oldKeys.any(newKeys.contains);
    if (!hasOverlap) {
      _cancelTimers();
      _flippedKeys.clear();
      _invalidKeys.clear();
      _allFlipped = false;
      return;
    }
    _flippedKeys.retainWhere(newKeys.contains);
    _invalidKeys.retainWhere(newKeys.contains);
    if (_flippedKeys.isEmpty) {
      _allFlipped = false;
    }
  }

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
    final visible = _visiblePairs();
    final target = !_allFlipped;
    setState(() => _allFlipped = target);
    for (int i = 0; i < visible.length; i++) {
      final key = _pairKey(visible[i]);
      // Staggered 48ms wave (within 40–60ms spec)
      final timer = Timer(Duration(milliseconds: i * 48), () {
        if (!mounted || _invalidKeys.contains(key)) return;
        setState(() {
          if (target) {
            _flippedKeys.add(key);
          } else {
            _flippedKeys.remove(key);
          }
        });
      });
      _waveTimers.add(timer);
    }
  }

  void _handleInvalid(ContrastPair pair) {
    final key = _pairKey(pair);
    if (!_invalidKeys.add(key)) return;
    _flippedKeys.remove(key);
    if (mounted) {
      setState(() {});
    }
    widget.onInvalid?.call(pair);
  }

  @override
  Widget build(BuildContext context) {
    final visible = _visiblePairs();
    if (visible.isEmpty) {
      return const AveraEmptyState(
        icon: Icons.flip_rounded,
        title: '暂无可配对的反差翻卡素材',
        subtitle: '当影片同时具备封面/写真与多张剧照时，系统会自动按相近宽高比配对生成盲盒。',
      );
    }

    final liveUrls = spacedStillMotion(
      visible
          .map((p) => pickStillLiveUrl(p.liveCoverWide, p.liveCover))
          .toList(growable: false),
      [for (int i = 0; i < visible.length; i++) _workKey(visible[i], i)],
    );

    final app = AveraAppScope.of(context);
    final cols = app.preferences.stillColumns.clamp(1, 3);
    final buckets = List<List<int>>.generate(cols, (_) => <int>[]);
    final heights = List<double>.filled(cols, 0);
    for (int i = 0; i < visible.length; i++) {
      final ar = visible[i].aspectRatio.clamp(0.45, 2.4);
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
                  '共 ${visible.length} 组反差盲盒 · 单击翻转，长按详情',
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
                      Builder(
                        builder: (_) {
                          final idx = buckets[c][j];
                          final pair = visible[idx];
                          final key = _pairKey(pair);
                          return ContrastFlipCard(
                            key: ValueKey<String>(key),
                            pair: pair,
                            flipped: _flippedKeys.contains(key),
                            liveUrl: liveUrls[idx],
                            liveActive: widget.liveActive,
                            onTap: () {
                              setState(() {
                                if (_flippedKeys.contains(key)) {
                                  _flippedKeys.remove(key);
                                } else {
                                  _flippedKeys.add(key);
                                }
                              });
                            },
                            onLongPress: () => widget.onOpenDetail(pair),
                            onInvalid: () => _handleInvalid(pair),
                          );
                        },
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
    this.liveUrl = '',
    this.liveActive = false,
    this.onInvalid,
  });

  final ContrastPair pair;
  final bool flipped;
  final VoidCallback onTap;
  final VoidCallback? onLongPress;
  final String liveUrl;
  final bool liveActive;
  final VoidCallback? onInvalid;

  @override
  State<ContrastFlipCard> createState() => _ContrastFlipCardState();
}

class _ContrastFlipCardState extends State<ContrastFlipCard>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;
  late final Animation<double> _anim;
  bool _backPrecached = false;
  bool _backSettled = false;
  bool _reportedInvalid = false;

  @override
  void initState() {
    super.initState();
    _backSettled = widget.flipped;
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 460),
      value: widget.flipped ? 1.0 : 0.0,
    );
    _ctrl.addStatusListener(_onAnimStatus);
    _anim = CurvedAnimation(parent: _ctrl, curve: Curves.easeInOutCubic);
  }

  void _onAnimStatus(AnimationStatus status) {
    final settled = widget.flipped && status == AnimationStatus.completed;
    if (settled != _backSettled && mounted) {
      setState(() => _backSettled = settled);
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _predecodeBackImage();
  }

  @override
  void didUpdateWidget(covariant ContrastFlipCard oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.pair.frontUrl != widget.pair.frontUrl ||
        oldWidget.pair.backUrl != widget.pair.backUrl) {
      _reportedInvalid = false;
      _backPrecached = false;
      _predecodeBackImage();
    }
    if (oldWidget.flipped != widget.flipped) {
      if (widget.flipped) {
        _backSettled = _ctrl.isCompleted;
        _ctrl.forward();
      } else {
        _backSettled = false;
        _ctrl.reverse();
      }
    }
  }

  void _reportInvalid() {
    if (_reportedInvalid) return;
    _reportedInvalid = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      widget.onInvalid?.call();
    });
  }

  /// Silent background pre-decoding of back side -> 0ms flip with zero white flash!
  void _predecodeBackImage() {
    if (_backPrecached) return;
    final app = AveraAppScope.of(context);
    final rawBack = widget.pair.backUrl.trim();
    final backResolved = rawBack.isNotEmpty ? app.api.resolveUrl(rawBack) : '';
    if (backResolved.isEmpty) {
      _reportInvalid();
      return;
    }
    _backPrecached = true;
    unawaited(
      precacheImage(
        CachedNetworkImageProvider(backResolved),
        context,
        onError: (_, _) => _reportInvalid(),
      ).catchError((_) => _reportInvalid()),
    );
  }

  @override
  void dispose() {
    _ctrl.removeStatusListener(_onAnimStatus);
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final rawFront = widget.pair.frontUrl.trim();
    final rawBack = widget.pair.backUrl.trim();
    final frontUrl = rawFront.isNotEmpty ? app.api.resolveUrl(rawFront) : '';
    final backUrl = rawBack.isNotEmpty ? app.api.resolveUrl(rawBack) : '';
    final rawLive = widget.liveUrl.trim();
    final liveUrl = rawLive.isNotEmpty ? app.api.resolveUrl(rawLive) : '';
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
                            liveUrl: liveUrl,
                            badge: widget.pair.number,
                            accent: pal.accent,
                            isBack: true,
                          ),
                        )
                      : _buildFace(
                          url: frontUrl,
                          liveUrl: '',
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
    required String liveUrl,
    required String badge,
    required Color accent,
    required bool isBack,
  }) {
    return Stack(
      fit: StackFit.expand,
      children: [
        StillMotionImage(
          staticUrl: url,
          liveUrl: isBack ? liveUrl : '',
          liveActive: isBack && widget.liveActive && _backSettled,
          fit: BoxFit.cover,
          onStaticError: _reportInvalid,
        ),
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
