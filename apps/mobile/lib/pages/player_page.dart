import 'dart:async';
import 'dart:ui';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';
import 'package:wakelock_plus/wakelock_plus.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/experience_focus.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../core/playback_bridge.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/glass_kit.dart';

/// Hard Bone #1: Native `media_kit(libmpv)` Fullscreen Player (1:1 from amane-hap PlayerPage/PlayerChrome).
///
/// Key guarantees:
/// - Zero-transcode hardware-accelerated `libmpv` playback for MKV HEVC 10bit + ASS styled subtitles
/// - Applies frozen `libmpv` parameters (`FrozenMpvConfig.applyTo`)
/// - Color-coded chapter progress bar (`plot` vs `action`) + Chapter Drawer
/// - 「只看剧情」 (Plot-Only mode) auto-skips non-plot segments with 1.5s rewind undo capsule
/// - Live subtitle style & sync timing panel (`sub-font-size`, `sub-border-size`, `sub-pos`, `sub-delay`)
/// - Playback continuity iron rules (DESIGN_CLIENTS_PARITY §4.4):
///   * Explicit In-App Float button (NEVER auto-floats on back)
///   * System PiP & Background Audio default OFF, mutually exclusive (PiP priority)
///   * Immediate pause/stop on screen lock (Android ACTION_SCREEN_OFF / iOS protectedDataWillBecomeUnavailable)
class AveraPlayerPage extends StatefulWidget {
  const AveraPlayerPage({
    super.key,
    required this.canonicalKey,
    required this.number,
    required this.title,
    required this.streamUrl,
    this.fileKey = '',
    this.fileName = '',
    this.startPositionSec = 0,
    this.chapters = const [],
    this.itemId,
    this.reusedPlayer,
    this.reusedController,
  });

  final String canonicalKey;
  final String number;
  final String title;
  final String streamUrl;
  final String fileKey;
  final String fileName;
  final double startPositionSec;
  final List<PlotChapter> chapters;
  final int? itemId;
  final Player? reusedPlayer;
  final VideoController? reusedController;

  @override
  State<AveraPlayerPage> createState() => _AveraPlayerPageState();
}

class _AveraPlayerPageState extends State<AveraPlayerPage>
    with WidgetsBindingObserver {
  late final Player _player;
  late final VideoController _videoController;
  bool _handedOffToFloat = false;
  AveraAppState? _boundApp;
  AveraApiClient? _boundApi;
  String _boundSessionKey = '';
  String _boundDisplayName = '';
  bool _hasPlaybackStarted = false;
  Future<void>? _inFlightSave;
  String _inFlightSaveKey = '';
  final Object _focusToken = Object();
  bool _focusRegistered = false;

  // Live playback state
  Duration _position = Duration.zero;
  Duration _duration = Duration.zero;
  bool _playing = false;
  bool _buffering = false;
  double _speed = 1.0;
  BoxFit _videoFit = BoxFit.contain;
  bool _showControls = true;
  bool _locked = false;
  String _errorText = '';

  // Seek scrub & gesture HUD
  double? _scrubSec;
  String _hudText = '';
  Timer? _hideControlsTimer;
  Timer? _saveProgressTimer;
  Timer? _screenWatchTimer;

  // Plot-only skip mode + 1.5s undo rewind capsule
  bool _plotOnly = false;
  int? _undoTargetMs;
  Timer? _undoCapsuleTimer;
  DateTime _lastSkipAt = DateTime.fromMillisecondsSinceEpoch(0);

  // External subtitles discovered from server
  List<Map<String, dynamic>> _serverSubs = const [];
  final List<StreamSubscription<dynamic>> _subs = [];
  StreamSubscription<void>? _screenOffSub;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _enterLandscapeFullscreen();

    if (widget.reusedPlayer != null && widget.reusedController != null) {
      _player = widget.reusedPlayer!;
      _videoController = widget.reusedController!;
      _position = _player.state.position;
      _duration = _player.state.duration;
      _playing = _player.state.playing;
      if (_position > Duration.zero || _duration > Duration.zero || _playing) {
        _hasPlaybackStarted = true;
      }
    } else {
      _player = Player(
        configuration: const PlayerConfiguration(
          bufferSize: 64 * 1024 * 1024,
        ),
      );
      _videoController = VideoController(_player);
    }

    _subs.add(_player.stream.position.listen((d) {
      if (d > Duration.zero) _hasPlaybackStarted = true;
      if (!mounted) return;
      setState(() => _position = d);
      _checkPlotOnlySkip(d.inMilliseconds);
    }));
    _subs.add(_player.stream.duration.listen((d) {
      if (d > Duration.zero) _hasPlaybackStarted = true;
      if (mounted) setState(() => _duration = d);
    }));
    _subs.add(_player.stream.playing.listen((p) {
      if (p) _hasPlaybackStarted = true;
      if (!mounted) return;
      setState(() => _playing = p);
      WakelockPlus.toggle(enable: p);
      _syncPlaybackFocus();
    }));
    _subs.add(_player.stream.completed.listen((done) {
      if (done) {
        _hasPlaybackStarted = true;
        unawaited(_saveProgress(true, completedOverride: true));
      }
    }));
    _subs.add(_player.stream.buffering.listen((b) {
      if (mounted) setState(() => _buffering = b);
    }));
    _subs.add(_player.stream.error.listen((err) {
      if (mounted && err.isNotEmpty) setState(() => _errorText = err);
    }));

    _screenOffSub = PlaybackPlatformBridge.instance.onScreenOff.listen((_) {
      _stopImmediatelyForScreenLock();
    });

    WidgetsBinding.instance.addPostFrameCallback((_) {
      _bootPlayback();
    });
    _saveProgressTimer = Timer.periodic(
      const Duration(seconds: 10),
      (_) => _saveProgress(false),
    );
    _armHideControls();
  }

  void _bindSession(AveraAppState app) {
    if (_boundApp != null) return;
    _boundApp = app;
    _boundApi = app.api;
    _boundSessionKey = app.api.sessionKey;
    _boundDisplayName = app.displayName;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    if (_boundApp == null) {
      _bindSession(app);
    }
    _syncPlaybackFocus();
  }

  void _syncPlaybackFocus() {
    final app = _boundApp;
    final api = _boundApi;
    if (app == null || api == null) return;
    ExperienceFocusCoordinator.instance.syncSession(
      api: app.api,
      loggedIn: app.isLoggedIn,
    );
    final validSession = app.isLoggedIn &&
        identical(app.api, api) &&
        api.sessionKey == _boundSessionKey;
    if (validSession && _playing) {
      final id =
          (widget.itemId != null && widget.itemId! > 0) ? widget.itemId : null;
      ExperienceFocusCoordinator.instance.setPlayerFocus(
        token: _focusToken,
        activeId: id,
        sessionKey: api.sessionKey,
      );
      _focusRegistered = true;
    } else if (_focusRegistered) {
      ExperienceFocusCoordinator.instance.clearPlayerFocus(_focusToken);
      _focusRegistered = false;
    }
  }

  bool _canWriteHistory() {
    final app = _boundApp;
    final api = _boundApi;
    if (app == null || api == null) return false;
    if (!app.isLoggedIn) return false;
    if (!identical(app.api, api)) return false;
    if (api.sessionKey != _boundSessionKey) return false;
    if (_boundDisplayName.isNotEmpty &&
        app.displayName.isNotEmpty &&
        app.displayName != _boundDisplayName) {
      return false;
    }
    if (widget.canonicalKey.trim().isEmpty) return false;
    return true;
  }

  Future<void> _bootPlayback() async {
    final app = AveraAppScope.of(context);
    _bindSession(app);
    // Stop any previous float player before opening new media
    if (widget.reusedPlayer == null && app.floatPlayer.isActive) {
      app.floatPlayer.closeAndDispose();
    }
    await FrozenMpvConfig.applyTo(_player);
    await _applySubStyle(app.subStyle);

    // Pre-arm system PiP ONLY if user explicitly enabled it in settings (default OFF)
    if (app.playerPipAuto) {
      await PlaybackPlatformBridge.instance.setAutoPip(true);
    }

    if (widget.reusedPlayer == null) {
      await app.api.preferLanForPlay();
      final url = app.api.resolveUrl(widget.streamUrl);
      final headers = <String, String>{
        if (app.api.token.isNotEmpty) 'Authorization': 'Bearer ${app.api.token}',
      };
      final start = widget.startPositionSec > 3
          ? Duration(milliseconds: (widget.startPositionSec * 1000).round())
          : Duration.zero;
      await _player.open(
        Media(url, httpHeaders: headers, start: start),
        play: true,
      );
    }
    _loadServerSubtitles();
  }

  Future<void> _loadServerSubtitles() async {
    final app = AveraAppScope.of(context);
    try {
      final res = await app.api.getSubtitlesForItem(widget.canonicalKey);
      final list = (res['items'] as List?) ?? const [];
      if (mounted) {
        setState(() {
          _serverSubs = list.whereType<Map<String, dynamic>>().toList();
        });
      }
    } catch (_) {}
  }

  Future<void> _applySubStyle(SubStyleConfig cfg) async {
    final platform = _player.platform;
    if (platform is NativePlayer) {
      Future<void> sp(String k, String v) async {
        try {
          await platform.setProperty(k, v);
        } catch (_) {}
      }

      await sp('sub-font-size', '${cfg.libassFontSize}');
      await sp('sub-pos', '${cfg.pos}');
      await sp('sub-margin-y', '10');
      await sp('sub-border-size', '${cfg.outline}');
      await sp('sub-shadow-offset', cfg.outline > 0 ? '2' : '0');
      await sp(
        'sub-border-style',
        cfg.bgMode == 0 ? 'outline-and-shadow' : 'background-box',
      );
      await sp(
        'sub-back-color',
        cfg.bgMode == 0
            ? '#00000000'
            : (cfg.bgMode == 2 ? '#E6000000' : '#8C000000'),
      );
      await sp('sub-delay', cfg.delaySec.toStringAsFixed(2));
    }
  }

  /// 「只看剧情」 auto-skip logic with 1.5s rewind undo capsule!
  void _checkPlotOnlySkip(int posMs) {
    if (!_plotOnly || !_playing || widget.chapters.isEmpty) return;
    if (DateTime.now().difference(_lastSkipAt).inMilliseconds < 1200) return;

    for (int i = 0; i < widget.chapters.length; i++) {
      final ch = widget.chapters[i];
      if (!ch.isPlot && posMs >= ch.startMs && posMs < ch.endMs - 800) {
        // Find next plot chapter after this non-plot segment
        PlotChapter? nextPlot;
        for (int j = i + 1; j < widget.chapters.length; j++) {
          if (widget.chapters[j].isPlot) {
            nextPlot = widget.chapters[j];
            break;
          }
        }
        final targetMs = nextPlot?.startMs ?? ch.endMs;
        if (targetMs > posMs + 1000) {
          _lastSkipAt = DateTime.now();
          final prevMs = posMs;
          _player.seek(Duration(milliseconds: targetMs));
          _showUndoRewindCapsule(prevMs);
        }
        break;
      }
    }
  }

  void _showUndoRewindCapsule(int previousMs) {
    _undoCapsuleTimer?.cancel();
    setState(() => _undoTargetMs = previousMs);
    // 1.5s rewind undo window (kept interactive for 3.2s so user can tap comfortably)
    _undoCapsuleTimer = Timer(const Duration(milliseconds: 3200), () {
      if (mounted) setState(() => _undoTargetMs = null);
    });
  }

  void _stopImmediatelyForScreenLock() {
    unawaited(_saveProgress(true));
    if (_playing) {
      _player.pause();
    }
    if (_focusRegistered) {
      ExperienceFocusCoordinator.instance.clearPlayerFocus(_focusToken);
      _focusRegistered = false;
    }
    _screenWatchTimer?.cancel();
    _screenWatchTimer = null;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (!mounted) return;
    final app = _boundApp ?? AveraAppScope.of(context);
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      unawaited(_saveProgress(true));
    }
    if (state == AppLifecycleState.paused || state == AppLifecycleState.hidden) {
      // Check screen-lock immediately & poll every 600ms while backgrounded
      PlaybackPlatformBridge.instance.isScreenOff().then((off) {
        if (off) {
          _stopImmediatelyForScreenLock();
          return;
        }
        // Mutual exclusion & default-off policy:
        // If neither PiP nor bgPlay is enabled, pause immediately on background!
        if (!app.playerPipAuto && !app.playerBgPlay && _playing) {
          _player.pause();
        } else if (_playing) {
          _screenWatchTimer?.cancel();
          _screenWatchTimer = Timer.periodic(
            const Duration(milliseconds: 600),
            (_) async {
              if (await PlaybackPlatformBridge.instance.isScreenOff()) {
                _stopImmediatelyForScreenLock();
              }
            },
          );
        }
      });
    } else if (state == AppLifecycleState.resumed) {
      _screenWatchTimer?.cancel();
      _screenWatchTimer = null;
    }
  }

  void _enterLandscapeFullscreen() {
    SystemChrome.setEnabledSystemUIMode(SystemUiMode.immersiveSticky);
    SystemChrome.setPreferredOrientations(const [
      DeviceOrientation.landscapeLeft,
      DeviceOrientation.landscapeRight,
    ]);
  }

  void _restorePortrait() {
    SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    SystemChrome.setPreferredOrientations(const [
      DeviceOrientation.portraitUp,
    ]);
  }

  Future<void> _saveProgress(bool force, {bool completedOverride = false}) async {
    if (!force && !mounted) return;
    if (!_canWriteHistory()) return;
    if (!_hasPlaybackStarted) return;
    final rawPosMs = _position.inMilliseconds;
    final rawDurMs = _duration.inMilliseconds;
    final durSec = rawDurMs / 1000.0;
    final posSec =
        completedOverride && rawDurMs > 0 ? durSec : (rawPosMs / 1000.0);
    if (!posSec.isFinite || !durSec.isFinite || posSec <= 0 || durSec <= 0) {
      return;
    }
    if (!force && posSec < 3) return;
    final finished =
        completedOverride || (durSec > 30 && (posSec / durSec) >= 0.95);
    final saveKey = '${posSec.round()}|${durSec.round()}|$finished';
    if (_inFlightSave != null && _inFlightSaveKey == saveKey) return;
    final api = _boundApi;
    if (api == null) return;
    _inFlightSaveKey = saveKey;
    final future = () async {
      try {
        await api.upsertHistory(
          canonicalKey: widget.canonicalKey,
          position: posSec,
          duration: durSec,
          finished: finished,
          fileKey: widget.fileKey,
        );
      } catch (_) {}
    }();
    _inFlightSave = future;
    try {
      await future;
    } finally {
      if (identical(_inFlightSave, future)) {
        _inFlightSave = null;
        _inFlightSaveKey = '';
      }
    }
  }

  void _armHideControls() {
    _hideControlsTimer?.cancel();
    _hideControlsTimer = Timer(const Duration(seconds: 4), () {
      if (mounted && _playing && _scrubSec == null) {
        setState(() => _showControls = false);
      }
    });
  }

  void _toggleControls() {
    setState(() => _showControls = !_showControls);
    if (_showControls) _armHideControls();
  }

  void _handoffToInAppFloat() {
    final app = AveraAppScope.of(context);
    _handedOffToFloat = true;
    if (_focusRegistered) {
      ExperienceFocusCoordinator.instance.clearPlayerFocus(_focusToken);
      _focusRegistered = false;
    }
    app.floatPlayer.attach(
      player: _player,
      videoController: _videoController,
      canonicalKey: widget.canonicalKey,
      number: widget.number,
      title: widget.title,
      streamUrl: widget.streamUrl,
    );
    _restorePortrait();
    Navigator.of(context).pop();
  }

  Future<void> _snapCurrentFrame() async {
    final app = AveraAppScope.of(context);
    final ms = _position.inMilliseconds;
    try {
      await app.api.snapHighlight(widget.canonicalKey, ms, fileKey: widget.fileKey);
      _flashHud('已截取 ${clock(ms / 1000)} 高光帧');
    } catch (_) {
      _flashHud('截帧失败（可能为离线资源）');
    }
  }

  void _flashHud(String text) {
    setState(() => _hudText = text);
    Timer(const Duration(milliseconds: 1600), () {
      if (mounted && _hudText == text) setState(() => _hudText = '');
    });
  }

  @override
  void dispose() {
    if (_focusRegistered) {
      ExperienceFocusCoordinator.instance.clearPlayerFocus(_focusToken);
      _focusRegistered = false;
    }
    WidgetsBinding.instance.removeObserver(this);
    _hideControlsTimer?.cancel();
    _saveProgressTimer?.cancel();
    _screenWatchTimer?.cancel();
    _undoCapsuleTimer?.cancel();
    _screenOffSub?.cancel();
    for (final s in _subs) {
      s.cancel();
    }
    WakelockPlus.disable();
    PlaybackPlatformBridge.instance.setAutoPip(false);
    if (!_handedOffToFloat) {
      unawaited(_saveProgress(true));
      _player.stop();
      _player.dispose();
    }
    _restorePortrait();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final totalSec = _duration.inMilliseconds / 1000.0;
    final curSec = _scrubSec ?? (_position.inMilliseconds / 1000.0);

    return Scaffold(
      backgroundColor: Colors.black,
      body: Stack(
        fit: StackFit.expand,
        children: [
          // 1. Native libmpv GPU Texture surface
          Center(
            child: Video(
              controller: _videoController,
              controls: NoVideoControls,
              fit: _videoFit,
            ),
          ),

          // 2. Gesture detector (tap chrome, double-tap play/pause, horizontal seek)
          Positioned.fill(
            child: GestureDetector(
              behavior: HitTestBehavior.translucent,
              onTap: _toggleControls,
              onDoubleTap: _locked ? null : () => _player.playOrPause(),
              onHorizontalDragStart: _locked
                  ? null
                  : (_) {
                      setState(() => _scrubSec = _position.inMilliseconds / 1000.0);
                    },
              onHorizontalDragUpdate: _locked
                  ? null
                  : (d) {
                      if (totalSec <= 0) return;
                      final deltaSec = d.delta.dx * 0.45;
                      final next = ((_scrubSec ?? curSec) + deltaSec).clamp(0.0, totalSec);
                      setState(() {
                        _scrubSec = next;
                        _hudText = '${clock(next)} / ${clock(totalSec)}';
                      });
                    },
              onHorizontalDragEnd: _locked
                  ? null
                  : (_) {
                      final target = _scrubSec;
                      setState(() {
                        _scrubSec = null;
                        _hudText = '';
                      });
                      if (target != null) {
                        _player.seek(Duration(milliseconds: (target * 1000).round()));
                      }
                    },
            ),
          ),

          // 3. Buffering indicator
          if (_buffering)
            Center(
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
                decoration: BoxDecoration(
                  color: const Color(0xB30B0B0F),
                  borderRadius: BorderRadius.circular(14),
                  border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2, color: pal.accent),
                    ),
                    const SizedBox(width: 10),
                    const Text(
                      '缓冲中…',
                      style: TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                    ),
                  ],
                ),
              ),
            ),

          // 4. Error banner
          if (_errorText.isNotEmpty)
            Center(
              child: Container(
                margin: const EdgeInsets.all(24),
                padding: const EdgeInsets.all(16),
                decoration: BoxDecoration(
                  color: const Color(0xE6161215),
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: AveraTokens.danger),
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    const Text(
                      '播放遇到问题',
                      style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      _errorText,
                      textAlign: TextAlign.center,
                      style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                    ),
                    const SizedBox(height: 12),
                    GlassPrimaryButton(
                      label: '返回',
                      height: 36,
                      onTap: () => Navigator.of(context).pop(),
                    ),
                  ],
                ),
              ),
            ),

          // 5. Center HUD toast
          if (_hudText.isNotEmpty)
            Center(
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
                decoration: BoxDecoration(
                  color: const Color(0xCC0B0B0F),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: AveraTokens.strokeHi),
                ),
                child: Text(
                  _hudText,
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
              ),
            ),

          // 6. Plot-only 1.5s rewind undo capsule
          if (_undoTargetMs != null)
            Positioned(
              left: 0,
              right: 0,
              bottom: 92,
              child: Center(
                child: GlassCapsule(
                  label: '已跳至下一剧情段 · 点击回看 1.5s',
                  icon: Icons.replay_rounded,
                  active: true,
                  onTap: () {
                    final ms = (_undoTargetMs! - 1500).clamp(0, _duration.inMilliseconds);
                    setState(() {
                      _plotOnly = false;
                      _undoTargetMs = null;
                    });
                    _player.seek(Duration(milliseconds: ms));
                    _flashHud('已回退并暂停只看剧情');
                  },
                ),
              ),
            ),

          // 7. Frosted Glass Player Chrome (1:1 PlayerChrome.ets: top pill + center 3 orbs + left lock + bottom bar)
          if (_showControls) ...[
            if (!_locked) _buildTopBar(app, pal),
            if (!_locked) _buildCenterBar(pal),
            _buildLeftLockButton(),
            if (!_locked) _buildBottomBar(pal, curSec, totalSec),
          ],
        ],
      ),
    );
  }

  Widget _buildCenterBar(AveraPalette pal) {
    final theme = AveraThemeScope.of(context);
    return Center(
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          _buildSeekOrb(Icons.replay_10_rounded, '10s', () {
            final target = (_position - const Duration(seconds: 10));
            _player.seek(target.isNegative ? Duration.zero : target);
          }),
          const SizedBox(width: 34),
          GestureDetector(
            onTap: () => _player.playOrPause(),
            child: Container(
              width: 70,
              height: 70,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                gradient: theme.ctaGradient(),
                border: Border.all(color: const Color(0x59FFFFFF), width: 1),
                boxShadow: [
                  BoxShadow(
                    color: pal.accent.withValues(alpha: 0.48),
                    blurRadius: 22,
                    offset: const Offset(0, 4),
                  ),
                ],
              ),
              child: Icon(
                _playing ? Icons.pause_rounded : Icons.play_arrow_rounded,
                size: 36,
                color: pal.onAccent,
              ),
            ),
          ),
          const SizedBox(width: 34),
          _buildSeekOrb(Icons.forward_10_rounded, '10s', () {
            final target = _position + const Duration(seconds: 10);
            _player.seek(target > _duration ? _duration : target);
          }),
        ],
      ),
    );
  }

  Widget _buildSeekOrb(IconData icon, String label, VoidCallback onTap) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        GestureDetector(
          onTap: onTap,
          child: ClipOval(
            child: BackdropFilter(
              filter: ImageFilter.blur(sigmaX: 20, sigmaY: 20),
              child: Container(
                width: 56,
                height: 56,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: const Color(0x7A100D11),
                  shape: BoxShape.circle,
                  border: Border.all(color: const Color(0x38FFFFFF), width: 0.75),
                ),
                child: Icon(icon, size: 30, color: Colors.white),
              ),
            ),
          ),
        ),
        const SizedBox(height: 5),
        Text(
          label,
          style: const TextStyle(
            fontSize: 10,
            color: Color(0xE6FFFFFF),
            fontFeatures: [FontFeature.tabularFigures()],
          ),
        ),
      ],
    );
  }

  Widget _buildTopBar(AveraAppState app, AveraPalette pal) {
    return Positioned(
      top: 10,
      left: 16,
      right: 16,
      child: Container(
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(19),
          boxShadow: const [
            BoxShadow(color: Color(0x73000000), blurRadius: 18, offset: Offset(0, 5)),
          ],
        ),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(19),
          child: BackdropFilter(
            filter: ImageFilter.blur(sigmaX: 28, sigmaY: 28),
            child: Container(
              height: 40,
              padding: const EdgeInsets.symmetric(horizontal: 10),
              decoration: BoxDecoration(
                color: const Color(0x85100D11),
                borderRadius: BorderRadius.circular(19),
                border: Border.all(color: const Color(0x33FFFFFF), width: 0.75),
              ),
            child: Row(
              children: [
                IconButton(
                  icon: const Icon(Icons.arrow_back_ios_new_rounded, size: 17, color: Colors.white),
                  onPressed: () => Navigator.of(context).pop(),
                ),
                Text(
                  widget.number.isNotEmpty ? widget.number : widget.canonicalKey,
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.bold,
                    color: Colors.white,
                  ),
                ),
                const SizedBox(width: 8),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                  decoration: BoxDecoration(
                    color: (app.api.onWan ? AveraTokens.gold : const Color(0xFF4ADE80))
                        .withValues(alpha: 0.2),
                    borderRadius: BorderRadius.circular(6),
                  ),
                  child: Text(
                    app.api.onWan ? '公网' : '局域网',
                    style: TextStyle(
                      fontSize: 9.5,
                      color: app.api.onWan ? AveraTokens.gold : const Color(0xFF6EE7B7),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    widget.title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 11.5, color: Color(0xB3FFFFFF)),
                  ),
                ),
                if (widget.chapters.isNotEmpty) ...[
                  GlassCapsule(
                    label: _plotOnly ? '只看剧情: 开' : '只看剧情',
                    active: _plotOnly,
                    fontSize: 11,
                    padH: 9,
                    padV: 4,
                    onTap: () {
                      setState(() => _plotOnly = !_plotOnly);
                      _flashHud(_plotOnly ? '已开启「只看剧情」自动跳段' : '已关闭只看剧情');
                    },
                  ),
                  const SizedBox(width: 6),
                ],
                IconButton(
                  tooltip: '高光截帧',
                  icon: const Icon(Icons.camera_alt_outlined, size: 18, color: Colors.white),
                  onPressed: _snapCurrentFrame,
                ),
                IconButton(
                  tooltip: '应用内小窗浮播',
                  icon: const Icon(Icons.picture_in_picture_alt_rounded, size: 18, color: Colors.white),
                  onPressed: _handoffToInAppFloat,
                ),
                IconButton(
                  tooltip: '系统画中画',
                  icon: const Icon(Icons.branding_watermark_outlined, size: 18, color: Colors.white),
                  onPressed: () => PlaybackPlatformBridge.instance.enterPip(),
                ),
              ],
            ),
          ),
        ),
      ),
      ),
    );
  }

  Widget _buildLeftLockButton() {
    return Positioned(
      left: 16,
      top: 0,
      bottom: 0,
      child: Center(
        child: GlassIconButton(
          icon: _locked ? Icons.lock_rounded : Icons.lock_open_rounded,
          active: _locked,
          scrim: true,
          onTap: () => setState(() => _locked = !_locked),
        ),
      ),
    );
  }

  Widget _buildBottomBar(AveraPalette pal, double curSec, double totalSec) {
    final ratio = totalSec > 0 ? (curSec / totalSec).clamp(0.0, 1.0) : 0.0;
    return Positioned(
      left: 16,
      right: 16,
      bottom: 14,
      child: ClipRRect(
        borderRadius: BorderRadius.circular(18),
        child: BackdropFilter(
          filter: ImageFilter.blur(sigmaX: 28, sigmaY: 28),
          child: Container(
            padding: const EdgeInsets.fromLTRB(14, 10, 14, 10),
            decoration: BoxDecoration(
              color: const Color(0x1F000000),
              borderRadius: BorderRadius.circular(18),
              border: Border.all(color: const Color(0x38FFFFFF), width: 0.6),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                // Color-coded chapter progress track + interactive scrub
                LayoutBuilder(
                  builder: (ctx, box) {
                    return GestureDetector(
                      behavior: HitTestBehavior.opaque,
                      onHorizontalDragUpdate: (d) {
                        if (totalSec <= 0) return;
                        final f = (d.localPosition.dx / box.maxWidth).clamp(0.0, 1.0);
                        setState(() => _scrubSec = f * totalSec);
                      },
                      onHorizontalDragEnd: (_) {
                        final t = _scrubSec;
                        setState(() => _scrubSec = null);
                        if (t != null) {
                          _player.seek(Duration(milliseconds: (t * 1000).round()));
                        }
                      },
                      onTapDown: (d) {
                        if (totalSec <= 0) return;
                        final f = (d.localPosition.dx / box.maxWidth).clamp(0.0, 1.0);
                        _player.seek(Duration(milliseconds: (f * totalSec * 1000).round()));
                      },
                      child: SizedBox(
                        height: 22,
                        width: double.infinity,
                        child: CustomPaint(
                          painter: _ChapterTrackPainter(
                            progress: ratio,
                            durationMs: _duration.inMilliseconds,
                            chapters: widget.chapters,
                            accent: pal.accent,
                            plotColor: AveraTokens.gold,
                          ),
                        ),
                      ),
                    );
                  },
                ),
                const SizedBox(height: 6),
                Row(
                  children: [
                    IconButton(
                      icon: Icon(
                        _playing ? Icons.pause_rounded : Icons.play_arrow_rounded,
                        color: Colors.white,
                        size: 26,
                      ),
                      padding: EdgeInsets.zero,
                      constraints: const BoxConstraints(minWidth: 34, minHeight: 34),
                      onPressed: () => _player.playOrPause(),
                    ),
                    const SizedBox(width: 8),
                    Text(
                      '${clock(curSec)} / ${clock(totalSec)}',
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: Colors.white,
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                    const Spacer(),
                    if (widget.chapters.isNotEmpty) ...[
                      GlassCapsule(
                        label: '章节 (${widget.chapters.length})',
                        fontSize: 11,
                        padH: 9,
                        padV: 4,
                        onTap: _openChapterDrawer,
                      ),
                      const SizedBox(width: 6),
                    ],
                    GlassCapsule(
                      label: '字幕',
                      fontSize: 11,
                      padH: 9,
                      padV: 4,
                      onTap: _openSubtitlePanel,
                    ),
                    const SizedBox(width: 6),
                    GlassCapsule(
                      label: '${_speed}x',
                      fontSize: 11,
                      padH: 9,
                      padV: 4,
                      onTap: _openSpeedAspectMenu,
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  void _openChapterDrawer() {
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      builder: (ctx) {
        final pal = AveraThemeScope.paletteOf(ctx);
        return Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: pal.bgRaised,
            borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                children: [
                  const Text(
                    '剧情与章节时间轴',
                    style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                  ),
                  const Spacer(),
                  GlassCapsule(
                    label: _plotOnly ? '只看剧情: 已开启' : '开启只看剧情',
                    active: _plotOnly,
                    fontSize: 11.5,
                    onTap: () {
                      setState(() => _plotOnly = !_plotOnly);
                      Navigator.of(ctx).pop();
                    },
                  ),
                ],
              ),
              const SizedBox(height: 10),
              Flexible(
                child: ListView.separated(
                  shrinkWrap: true,
                  itemCount: widget.chapters.length,
                  separatorBuilder: (_, _) => const SizedBox(height: 6),
                  itemBuilder: (_, i) {
                    final ch = widget.chapters[i];
                    return ListTile(
                      dense: true,
                      tileColor: pal.card,
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                      leading: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                        decoration: BoxDecoration(
                          color: (ch.isPlot ? AveraTokens.gold : pal.accent).withValues(alpha: 0.2),
                          borderRadius: BorderRadius.circular(6),
                        ),
                        child: Text(
                          ch.isPlot ? '剧情' : '正片',
                          style: TextStyle(
                            fontSize: 10,
                            color: ch.isPlot ? AveraTokens.gold : pal.ink,
                          ),
                        ),
                      ),
                      title: Text(
                        ch.title.isNotEmpty ? ch.title : '第 ${ch.idx} 幕',
                        style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                      ),
                      subtitle: ch.quoteText.isNotEmpty
                          ? Text(
                              ch.quoteText,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                            )
                          : null,
                      trailing: Text(
                        clock(ch.startMs / 1000),
                        style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
                      ),
                      onTap: () {
                        _player.seek(Duration(milliseconds: ch.startMs));
                        Navigator.of(ctx).pop();
                      },
                    );
                  },
                ),
              ),
            ],
          ),
        );
      },
    );
  }

  void _openSubtitlePanel() {
    final app = AveraAppScope.of(context);
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      isScrollControlled: true,
      builder: (ctx) {
        var cfg = app.subStyle;
        return StatefulBuilder(
          builder: (ctx, setModal) {
            final pal = AveraThemeScope.paletteOf(ctx);
            final tracks = _player.state.tracks.subtitle;

            void update(SubStyleConfig next) {
              setModal(() => cfg = next);
              app.updateSubStyle(next);
              _applySubStyle(next);
            }

            return Container(
              constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(ctx).height * 0.8),
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: pal.bgRaised,
                borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
              ),
              child: SingleChildScrollView(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    const Text(
                      '字幕轨 · 样式与时间轴微调',
                      style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                    ),
                    const SizedBox(height: 12),
                    const Text('内置 / 外挂字幕轨', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        GlassCapsule(
                          label: '关闭字幕',
                          onTap: () => _player.setSubtitleTrack(SubtitleTrack.no()),
                        ),
                        for (final t in tracks)
                          if (t.id != 'no' && t.id != 'auto')
                            GlassCapsule(
                              label: t.title ?? t.language ?? '轨道 ${t.id}',
                              active: _player.state.track.subtitle.id == t.id,
                              onTap: () {
                                _player.setSubtitleTrack(t);
                                setModal(() {});
                              },
                            ),
                        for (final s in _serverSubs)
                          GlassCapsule(
                            label: '${s['filename'] ?? s['name'] ?? '外挂字幕'}',
                            onTap: () {
                              final sid = s['id'];
                              if (sid != null) {
                                final subUrl = app.api.resolveUrl('/api/v1/subtitle/$sid');
                                _player.setSubtitleTrack(SubtitleTrack.uri(subUrl));
                              }
                            },
                          ),
                      ],
                    ),
                    const SizedBox(height: 14),
                    const Text('字号', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                    const SizedBox(height: 6),
                    DiscretePillSelector<int>(
                      options: const [85, 100, 125, 150],
                      current: cfg.sizePercent,
                      labelBuilder: (v) => switch (v) { 85 => '小', 100 => '标准', 125 => '大', _ => '特大' },
                      onSelected: (v) => update(cfg.copyWith(sizePercent: v)),
                    ),
                    const SizedBox(height: 10),
                    const Text('描边粗细', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                    const SizedBox(height: 6),
                    DiscretePillSelector<int>(
                      options: const [0, 2, 3, 5],
                      current: cfg.outline,
                      labelBuilder: (v) => switch (v) { 0 => '无', 2 => '细', 3 => '标准', _ => '粗' },
                      onSelected: (v) => update(cfg.copyWith(outline: v)),
                    ),
                    const SizedBox(height: 10),
                    const Text('垂直位置', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                    const SizedBox(height: 6),
                    DiscretePillSelector<int>(
                      options: const [100, 88, 55, 15],
                      current: cfg.pos,
                      labelBuilder: (v) => switch (v) { 100 => '贴底', 88 => '略高', 55 => '中间', _ => '顶部' },
                      onSelected: (v) => update(cfg.copyWith(pos: v)),
                    ),
                    const SizedBox(height: 10),
                    const Text('底框背景', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                    const SizedBox(height: 6),
                    DiscretePillSelector<int>(
                      options: const [0, 1, 2],
                      current: cfg.bgMode,
                      labelBuilder: (v) => switch (v) { 0 => '无', 1 => '半透明', _ => '实底' },
                      onSelected: (v) => update(cfg.copyWith(bgMode: v)),
                    ),
                    const SizedBox(height: 12),
                    Text(
                      '时间轴微调：${cfg.delaySec >= 0 ? "+" : ""}${cfg.delaySec.toStringAsFixed(1)}s',
                      style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
                    ),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 8,
                      children: [
                        GlassCapsule(label: '-0.5s', onTap: () => update(cfg.copyWith(delaySec: cfg.delaySec - 0.5))),
                        GlassCapsule(label: '-0.1s', onTap: () => update(cfg.copyWith(delaySec: cfg.delaySec - 0.1))),
                        GlassCapsule(label: '归零', active: cfg.delaySec == 0, onTap: () => update(cfg.copyWith(delaySec: 0))),
                        GlassCapsule(label: '+0.1s', onTap: () => update(cfg.copyWith(delaySec: cfg.delaySec + 0.1))),
                        GlassCapsule(label: '+0.5s', onTap: () => update(cfg.copyWith(delaySec: cfg.delaySec + 0.5))),
                      ],
                    ),
                  ],
                ),
              ),
            );
          },
        );
      },
    );
  }

  void _openSpeedAspectMenu() {
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      builder: (ctx) {
        final pal = AveraThemeScope.paletteOf(ctx);
        return Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: pal.bgRaised,
            borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text('倍速播放', style: TextStyle(fontSize: 13, color: AveraTokens.textDim)),
              const SizedBox(height: 8),
              DiscretePillSelector<double>(
                options: const [0.75, 1.0, 1.25, 1.5, 2.0],
                current: _speed,
                labelBuilder: (v) => '${v}x',
                onSelected: (v) {
                  setState(() => _speed = v);
                  _player.setRate(v);
                  Navigator.of(ctx).pop();
                },
              ),
              const SizedBox(height: 14),
              const Text('画面比例', style: TextStyle(fontSize: 13, color: AveraTokens.textDim)),
              const SizedBox(height: 8),
              DiscretePillSelector<BoxFit>(
                options: const [BoxFit.contain, BoxFit.cover, BoxFit.fill],
                current: _videoFit,
                labelBuilder: (f) => switch (f) {
                  BoxFit.cover => '铺满裁切',
                  BoxFit.fill => '拉伸填满',
                  _ => '原始适应',
                },
                onSelected: (f) {
                  setState(() => _videoFit = f);
                  Navigator.of(ctx).pop();
                },
              ),
            ],
          ),
        );
      },
    );
  }
}

class _ChapterTrackPainter extends CustomPainter {
  _ChapterTrackPainter({
    required this.progress,
    required this.durationMs,
    required this.chapters,
    required this.accent,
    required this.plotColor,
  });

  final double progress;
  final int durationMs;
  final List<PlotChapter> chapters;
  final Color accent;
  final Color plotColor;

  @override
  void paint(Canvas canvas, Size size) {
    final cy = size.height / 2;
    const barH = 4.0;
    final bgRect = RRect.fromRectAndRadius(
      Rect.fromLTWH(0, cy - barH / 2, size.width, barH),
      const Radius.circular(2),
    );
    canvas.drawRRect(bgRect, Paint()..color = const Color(0x40FFFFFF));

    // Draw color-coded chapter segments
    if (durationMs > 0 && chapters.isNotEmpty) {
      for (final ch in chapters) {
        final x1 = (ch.startMs / durationMs).clamp(0.0, 1.0) * size.width;
        final x2 = (ch.endMs / durationMs).clamp(0.0, 1.0) * size.width;
        if (x2 - x1 > 1.5) {
          canvas.drawRRect(
            RRect.fromRectAndRadius(
              Rect.fromLTWH(x1, cy - barH / 2, (x2 - x1 - 1.2).clamp(1.0, size.width), barH),
              const Radius.circular(2),
            ),
            Paint()
              ..color = (ch.isPlot ? plotColor : accent).withValues(alpha: 0.55),
          );
        }
      }
    }

    // Active progress fill
    final fillW = (progress * size.width).clamp(0.0, size.width);
    canvas.drawRRect(
      RRect.fromRectAndRadius(
        Rect.fromLTWH(0, cy - barH / 2, fillW, barH),
        const Radius.circular(2),
      ),
      Paint()..color = accent,
    );

    // Thumb knob
    canvas.drawCircle(Offset(fillW, cy), 6.0, Paint()..color = Colors.white);
  }

  @override
  bool shouldRepaint(covariant _ChapterTrackPainter old) =>
      old.progress != progress || old.chapters.length != chapters.length;
}
