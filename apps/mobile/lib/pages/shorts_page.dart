import 'dart:async';
import 'dart:ui';
import 'package:flutter/material.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';
import '../core/app_state.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../core/playback_bridge.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/glass_kit.dart';
import 'detail_page.dart';

/// Hard Bone #2: Shorts「刷一刷」 (1:1 from amane-hap ShortsView.ets + DESIGN_AI_EXPERIENCE.md).
///
/// Engineering invariants:
/// 1. **0ms Seamless Preload Dual-Slot Ring Buffer**: maintains 2 native `libmpv` players
///    (Active slot + Standby preload slot). While clip `i` plays, slot `(active ^ 1)`
///    pre-opens clip `i+1` muted & paused at `startMs`, so vertical swipe swaps textures instantaneously.
/// 2. **ZERO heat/temperature UI labels in foreground** (strictly backend implicit warming).
/// 3. **Native inline subtitles** rendered cleanly in lower letterbox area (`clip.cues`),
///    automatically suppressed whenever `clip.hardsub == true` to prevent double-text ghosting!
/// 4. Default muted with speaker toggle pill; optional blurred cover backdrop vs pure obsidian.
class ShortsPage extends StatefulWidget {
  const ShortsPage({super.key, this.active = true, this.onClose});
  final bool active;
  final VoidCallback? onClose;

  @override
  State<ShortsPage> createState() => _ShortsPageState();
}

class _ShortsPageState extends State<ShortsPage> {
  final PageController _pageCtrl = PageController();
  late final List<Player> _players;
  late final List<VideoController> _controllers;
  final List<int> _slotClipIndex = [-1, -1];
  int _activeSlot = 0;

  List<ShortClip> _clips = const [];
  int _currentIndex = 0;
  bool _loading = true;
  bool _muted = true;
  String _error = '';

  int _clipElapsedMs = 0;
  Timer? _tickTimer;
  bool _advancing = false;
  bool _heartBurst = false;

  @override
  void initState() {
    super.initState();
    _players = [
      Player(configuration: const PlayerConfiguration(bufferSize: 16 * 1024 * 1024)),
      Player(configuration: const PlayerConfiguration(bufferSize: 16 * 1024 * 1024)),
    ];
    _controllers = [VideoController(_players[0]), VideoController(_players[1])];
    WidgetsBinding.instance.addPostFrameCallback((_) => _boot());
  }

  @override
  void didUpdateWidget(covariant ShortsPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.active != widget.active) {
      if (widget.active) {
        if (_clips.isNotEmpty) _players[_activeSlot].play();
      } else {
        for (final p in _players) {
          p.pause();
        }
      }
    }
  }

  Future<void> _boot() async {
    final app = AveraAppScope.of(context);
    for (final p in _players) {
      await FrozenMpvConfig.applyTo(p);
      await p.setVolume(0);
    }

    // Use prefetched feed immediately if available (0ms entry!)
    if (app.prefetchedShorts.isNotEmpty) {
      _clips = List<ShortClip>.from(app.prefetchedShorts);
      setState(() => _loading = false);
      if (widget.active) await _activateIndex(0);
    } else {
      await _loadFeed();
    }

    _tickTimer = Timer.periodic(const Duration(milliseconds: 200), (_) {
      _onTick();
    });
  }

  Future<void> _loadFeed({bool append = false}) async {
    final app = AveraAppScope.of(context);
    if (!append) setState(() => _loading = true);
    try {
      final fetched = await app.api.getShortsFeed(limit: 12);
      if (!mounted) return;
      setState(() {
        _clips = append ? [..._clips, ...fetched] : fetched;
        _loading = false;
        _error = fetched.isEmpty && _clips.isEmpty ? '当前本地媒体库暂无可刷片段' : '';
      });
      if (!append && _clips.isNotEmpty && widget.active) {
        await _activateIndex(0);
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = '加载片段流失败：$e';
      });
    }
  }

  Future<void> _activateIndex(int index) async {
    if (index < 0 || index >= _clips.length) return;
    final app = AveraAppScope.of(context);
    _advancing = false;
    _clipElapsedMs = 0;

    // Check if standby slot already preloaded this exact clip -> 0ms swap!
    final standby = _activeSlot ^ 1;
    if (_slotClipIndex[standby] == index) {
      await _players[_activeSlot].pause();
      setState(() {
        _activeSlot = standby;
        _currentIndex = index;
      });
      await _players[_activeSlot].setVolume(_muted ? 0 : 100);
      await _players[_activeSlot].play();
    } else {
      await _players[standby].pause();
      setState(() => _currentIndex = index);
      await _openIntoSlot(_activeSlot, index, autoPlay: widget.active);
    }

    // Immediately preload next clip (index + 1) into standby slot!
    if (index + 1 < _clips.length) {
      unawaited(_openIntoSlot(_activeSlot ^ 1, index + 1, autoPlay: false));
    }
    if (_clips.length - index <= 3) {
      unawaited(_loadFeed(append: true));
    }

    // Implicit view telemetry (never exposed as heat UI)
    unawaited(
      app.api.sendShortsFeedback(_clips[index].canonicalKey, 'view').catchError((_) {}),
    );
  }

  Future<void> _openIntoSlot(int slot, int clipIndex, {required bool autoPlay}) async {
    final app = AveraAppScope.of(context);
    final clip = _clips[clipIndex];
    final url = app.api.resolveUrl(
      clip.playDirect.isNotEmpty ? clip.playDirect : clip.playRemux,
    );
    if (url.isEmpty) return;
    _slotClipIndex[slot] = clipIndex;
    final headers = <String, String>{
      if (app.api.token.isNotEmpty) 'Authorization': 'Bearer ${app.api.token}',
    };
    await _players[slot].setVolume(autoPlay && !_muted ? 100 : 0);
    await _players[slot].open(
      Media(
        url,
        httpHeaders: headers,
        start: Duration(milliseconds: clip.startMs),
      ),
      play: autoPlay,
    );
  }

  void _onTick() {
    if (!mounted || !widget.active || _clips.isEmpty || _currentIndex >= _clips.length) return;
    final clip = _clips[_currentIndex];
    final p = _players[_activeSlot];
    if (!p.state.playing || p.state.buffering) return;

    final relMs = p.state.position.inMilliseconds - clip.startMs;
    final nextElapsed = relMs >= 0 ? relMs : (_clipElapsedMs + 200);
    setState(() => _clipElapsedMs = nextElapsed.clamp(0, clip.durationMs));

    // Auto-advance cleanly at clip window end
    if (nextElapsed >= clip.durationMs && !_advancing) {
      _advancing = true;
      if (_currentIndex + 1 < _clips.length) {
        _pageCtrl.nextPage(
          duration: const Duration(milliseconds: 300),
          curve: Curves.easeOutCubic,
        );
      } else {
        p.seek(Duration(milliseconds: clip.startMs));
        _clipElapsedMs = 0;
        _advancing = false;
      }
    }
  }

  String _activeCueText(ShortClip clip) {
    // CRITICAL INVARIANT: hardsub == true suppresses inline cues to prevent double-text ghosting!
    if (clip.hardsub || clip.cues.isEmpty) return '';
    for (final c in clip.cues) {
      if (_clipElapsedMs >= c.startMs && _clipElapsedMs <= c.endMs) {
        return c.text;
      }
    }
    return '';
  }

  @override
  void dispose() {
    _tickTimer?.cancel();
    _pageCtrl.dispose();
    for (final p in _players) {
      p.stop();
      p.dispose();
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);

    if (_loading) {
      return Scaffold(
        backgroundColor: AveraTokens.bgRoot,
        body: Center(child: CircularProgressIndicator(color: pal.accent)),
      );
    }

    if (_clips.isEmpty) {
      return Scaffold(
        backgroundColor: AveraTokens.bgRoot,
        body: AveraEmptyState(
          icon: Icons.bolt_rounded,
          title: _error.isNotEmpty ? _error : '还没有可刷的本地片段',
          subtitle: '刷一刷仅挑选本地在线片源，避免网盘回源卡顿。',
          actionLabel: '重新加载',
          onAction: () => _loadFeed(),
        ),
      );
    }

    return Scaffold(
      backgroundColor: Colors.black,
      body: Stack(
        children: [
          PageView.builder(
            controller: _pageCtrl,
            scrollDirection: Axis.vertical,
            itemCount: _clips.length,
            onPageChanged: (i) => _activateIndex(i),
            itemBuilder: (ctx, i) => _buildClipPage(ctx, app, pal, _clips[i], i),
          ),
          // Top-left `⋯` Scope capsule (1:1 ShortsView.ets:1395-1410, ZERO top "刷一刷" title banner!)
          Positioned(
            top: MediaQuery.paddingOf(context).top + 12,
            left: 16,
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (widget.onClose != null) ...[
                  GlassBack(scrim: true, onTap: widget.onClose),
                  const SizedBox(width: 8),
                ],
                GlassCapsule(
                  label: '⋯',
                  fontSize: 18,
                  padH: 14,
                  padV: 5,
                  radius: 18,
                  tint: const Color(0x2E000000),
                  onTap: () => _openShortsScopeSheet(app),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  void _openShortsScopeSheet(AveraAppState app) {
    final pal = AveraThemeScope.paletteOf(context);
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      builder: (ctx) => Container(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
          border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              '刷一刷外观与刷新',
              style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
            ),
            const SizedBox(height: 12),
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              activeThumbColor: pal.accent,
              title: const Text('海报微模糊底图', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
              subtitle: const Text('关闭则使用纯黑影院背景', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
              value: app.shortsPosterBg,
              onChanged: (v) {
                app.setShortsPosterBg(v);
                Navigator.of(ctx).pop();
              },
            ),
            const SizedBox(height: 6),
            GlassCapsule(
              label: '换一批片段',
              active: true,
              onTap: () {
                Navigator.of(ctx).pop();
                _loadFeed();
              },
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildClipPage(
    BuildContext context,
    AveraAppState app,
    AveraPalette pal,
    ShortClip clip,
    int index,
  ) {
    final isCurrent = index == _currentIndex;
    final slot = isCurrent ? _activeSlot : (_slotClipIndex[_activeSlot ^ 1] == index ? (_activeSlot ^ 1) : -1);
    final liked = app.shortsLikes.contains(clip.canonicalKey);
    final cueText = isCurrent ? _activeCueText(clip) : '';
    final coverUrl = app.api.resolveUrl(clip.cover.isNotEmpty ? clip.cover : clip.poster);
    final progress = clip.durationMs > 0 ? (_clipElapsedMs / clip.durationMs).clamp(0.0, 1.0) : 0.0;

    return GestureDetector(
      onDoubleTap: () {
        if (!liked) app.toggleShortsLike(clip.canonicalKey);
        setState(() => _heartBurst = true);
        Timer(const Duration(milliseconds: 650), () {
          if (mounted) setState(() => _heartBurst = false);
        });
      },
      onTap: () {
        if (isCurrent) _players[_activeSlot].playOrPause();
      },
      child: Stack(
        fit: StackFit.expand,
        children: [
          // 1. Optional blurred poster ambient backdrop (or pure black)
          if (app.shortsPosterBg && coverUrl.isNotEmpty)
            Positioned.fill(
              child: ImageFiltered(
                imageFilter: ImageFilter.blur(sigmaX: 28, sigmaY: 28),
                child: Opacity(
                  opacity: 0.34,
                  child: AveraCachedImage(url: coverUrl, fit: BoxFit.cover),
                ),
              ),
            )
          else
            const ColoredBox(color: Colors.black),

          // 2. Centered 16:9 libmpv video surface (zero crop!)
          Center(
            child: AspectRatio(
              aspectRatio: 16 / 9,
              child: slot >= 0
                  ? Video(
                      controller: _controllers[slot],
                      controls: NoVideoControls,
                      fit: BoxFit.contain,
                    )
                  : AveraCachedImage(url: coverUrl, fit: BoxFit.cover),
            ),
          ),

          // 3. Native inline subtitle placed cleanly in lower letterbox (hidden when hardsub == true)
          if (cueText.isNotEmpty)
            Positioned(
              left: 20,
              right: 76,
              bottom: 196,
              child: Center(
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                  decoration: BoxDecoration(
                    color: const Color(0x990B0B0F),
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Text(
                    cueText,
                    textAlign: TextAlign.center,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 14,
                      height: 1.35,
                      color: Colors.white,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                ),
              ),
            ),

          // 4. Double-tap heart burst animation
          if (_heartBurst && isCurrent)
            Center(
              child: Icon(
                Icons.favorite_rounded,
                size: 84,
                color: pal.accent.withValues(alpha: 0.9),
              ),
            ),

          // 5. Right action rail (1:1 ShortsView.ets:1309-1387):
          // 50x50 white-bordered avatar / 46x46 rosy-glow heart / 42x42 mute / full film
          Positioned(
            right: 12,
            bottom: 112,
            child: Column(
              children: [
                if (clip.actor.isNotEmpty) ...[
                  Container(
                    width: 50,
                    height: 50,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: const Color(0x40FFFFFF),
                      border: Border.all(color: const Color(0xE6FFFFFF), width: 1.5),
                      boxShadow: const [
                        BoxShadow(color: Color(0x80000000), blurRadius: 12, offset: Offset(0, 3)),
                      ],
                    ),
                    clipBehavior: Clip.antiAlias,
                    child: clip.actorImg.isNotEmpty
                        ? AveraCachedImage(url: app.api.resolveUrl(clip.actorImg))
                        : Center(
                            child: Text(
                              clip.actor.substring(0, 1),
                              style: const TextStyle(
                                fontSize: 20,
                                fontWeight: FontWeight.w500,
                                color: Colors.white,
                              ),
                            ),
                          ),
                  ),
                  const SizedBox(height: 16),
                ],
                // 46x46 rosy-glow frosted like orb (ShortsView.ets:1343-1364)
                GestureDetector(
                  onTap: () {
                    app.toggleShortsLike(clip.canonicalKey);
                    unawaited(
                      app.api
                          .sendShortsFeedback(clip.canonicalKey, liked ? 'unlike' : 'like')
                          .catchError((_) {}),
                    );
                  },
                  child: Container(
                    width: 46,
                    height: 46,
                    alignment: Alignment.center,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: liked ? const Color(0x33FF5E8A) : const Color(0x2E000000),
                      border: Border.all(
                        color: liked ? const Color(0x80FF6B94) : const Color(0x3DFFFFFF),
                        width: 0.75,
                      ),
                      boxShadow: [
                        BoxShadow(
                          color: liked ? const Color(0x66FF4D7D) : const Color(0x66000000),
                          blurRadius: 14,
                          offset: const Offset(0, 3),
                        ),
                      ],
                    ),
                    child: AnimatedScale(
                      scale: liked ? 1.15 : 1.0,
                      duration: const Duration(milliseconds: 220),
                      curve: Curves.easeOutBack,
                      child: Icon(
                        liked ? Icons.favorite_rounded : Icons.favorite_border_rounded,
                        size: 26,
                        color: liked ? const Color(0xFFFF5E8A) : Colors.white,
                      ),
                    ),
                  ),
                ),
                const SizedBox(height: 14),
                // 42x42 frosted mute orb (ShortsView.ets:1368-1387)
                GlassIconButton(
                  icon: _muted ? Icons.volume_off_rounded : Icons.volume_up_rounded,
                  active: !_muted,
                  size: 42,
                  iconSize: 20,
                  radius: 21,
                  scrim: true,
                  onTap: () {
                    setState(() => _muted = !_muted);
                    _players[_activeSlot].setVolume(_muted ? 0 : 100);
                  },
                ),
                const SizedBox(height: 14),
                GlassIconButton(
                  icon: Icons.play_circle_outline_rounded,
                  size: 42,
                  iconSize: 21,
                  radius: 21,
                  scrim: true,
                  onTap: () {
                    _players[_activeSlot].pause();
                    Navigator.of(context).push(
                      MaterialPageRoute(
                        builder: (_) => DetailPage(
                          canonicalKey: clip.canonicalKey,
                          initialStartSec: clip.startSec,
                          autoPlayOnEnter: true,
                        ),
                      ),
                    );
                  },
                ),
              ],
            ),
          ),

          // 6. Bottom metadata & gold clip progress bar (1:1 ShortsView.ets:1164-1215, ZERO heat/temperature badge!)
          Positioned(
            left: 16,
            right: 74,
            bottom: 92,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  children: [
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2.5),
                      decoration: BoxDecoration(
                        color: pal.accent.withValues(alpha: 0.28),
                        borderRadius: BorderRadius.circular(6),
                      ),
                      child: Text(
                        clip.number.isNotEmpty ? clip.number : clip.canonicalKey,
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                          color: pal.ink,
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                Text(
                  clip.title.isNotEmpty ? clip.title : clip.number,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.bold,
                    color: AveraTokens.textPrimary,
                    shadows: kPillTextShadows,
                  ),
                ),
                if (clip.chapterTitle.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(
                    clip.chapterTitle,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                  ),
                ],
                const SizedBox(height: 10),
                Row(
                  children: [
                    Text(
                      '${clock((isCurrent ? _clipElapsedMs : 0) / 1000.0)} / ${clock(clip.durationMs / 1000.0)}',
                      style: const TextStyle(
                        fontSize: 11,
                        color: Color(0xE6FFFFFF),
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                    const Spacer(),
                    Text(
                      '原片 ${clock(clip.startSec)}',
                      style: const TextStyle(
                        fontSize: 10,
                        color: Color(0x8CFFFFFF),
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 5),
                ClipRRect(
                  borderRadius: BorderRadius.circular(2),
                  child: LinearProgressIndicator(
                    value: isCurrent ? progress : 0,
                    minHeight: 3,
                    color: AveraTokens.gold,
                    backgroundColor: const Color(0x4DFFFFFF),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
