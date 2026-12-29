import 'dart:async';
import 'dart:ui';
import 'package:path_provider/path_provider.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';
import 'package:wakelock_plus/wakelock_plus.dart';
import '../core/api_client.dart';
import '../core/playback_subtitles.dart';
import '../core/offline_playback.dart';
import '../core/app_state.dart';
import '../core/experience_focus.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../core/playback_bridge.dart';
import '../core/playback_progress.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/glass_kit.dart';
import '../widgets/saved_range.dart';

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
    this.offline = false,
    this.fileName = '',
    this.sourceTitle = '',
    this.isPart = false,
    this.startPositionSec = 0,
    this.startPositionExplicit = false,
    this.chapters = const [],
    this.itemId,
    this.reusedPlayer,
    this.reusedController,
    this.exitSync,
  });

  final String canonicalKey;
  final String number;
  final String title;
  final String streamUrl;
  final String fileKey;
  final bool offline;
  final String fileName;
  final String sourceTitle;
  final bool isPart;
  final double startPositionSec;
  final bool startPositionExplicit;
  final List<PlotChapter> chapters;
  final int? itemId;
  final Player? reusedPlayer;
  final VideoController? reusedController;
  final PlaybackExitSync? exitSync;

  @override
  State<AveraPlayerPage> createState() => _AveraPlayerPageState();
}

class _AveraPlayerPageState extends State<AveraPlayerPage>
    with WidgetsBindingObserver {
  late final Player _player;
  late final VideoController _videoController;
  late final PlaybackExitSync _exitSync;
  bool _handedOffToFloat = false;
  AveraAppState? _boundApp;
  AveraApiClient? _boundApi;
  String _boundSessionKey = '';
  String _boundDisplayName = '';
  String _boundLocalScope = '';
  bool get _isOffline => widget.offline || OfflinePlayback.looksLocal(widget.streamUrl);
  bool _verifiedOffline = false;
  bool _saveAfterSeek = false;
  int _offlineSeekTargetMs = 0;
  late PlaybackProgressStateMachine _progressMachine;
  int _opGeneration = 0;
  bool _exiting = false;
  bool _disposed = false;
  bool _exitFinalized = false;
  bool _voProbeInFlight = false;
  bool _screenLockedOff = false;
  bool _backgroundSafePaused = false;
  Future<bool>? _inFlightSave;
  String _inFlightSaveKey = '';
  String _lastSavedKey = '';
  bool _anyProgressSaved = false;
  bool _didMutateServer = false;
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
  Timer? _voProbeTimer;

  // Plot-only skip mode + 1.5s undo rewind capsule
  bool _plotOnly = false;
  int? _undoTargetMs;
  Timer? _undoCapsuleTimer;
  DateTime _lastSkipAt = DateTime.fromMillisecondsSinceEpoch(0);

  // Segment & chapter bookmarking state
  int? _segmentStartMs;
  bool _bookmarkSaving = false;
  int _bookmarkSeq = 0;

  // External subtitles discovered from server
  final _captions = PlaybackSubtitles();
  final List<StreamSubscription<dynamic>> _subs = [];
  StreamSubscription<void>? _screenOffSub;

  bool get _requireVideoOutputReady =>
      !kIsWeb && defaultTargetPlatform == TargetPlatform.android;

  int _nowMs() => DateTime.now().millisecondsSinceEpoch;

  PlaybackProgressStateMachine _createProgressMachine({
    required double startPositionSec,
  }) =>
      PlaybackProgressStateMachine(
        requireVideoOutputReady: _requireVideoOutputReady,
        startPositionSec: startPositionSec,
      );

  bool _isBoundSessionValid() {
    final app = _boundApp;
    final api = _boundApi;
    if (app == null || api == null) return true;
    if (_isOffline ? (!app.api.hasAuth || app.localScope.isEmpty || app.localScope != _boundLocalScope) : !app.isLoggedIn) return false;
    if (!identical(app.api, api)) return false;
    if (api.sessionKey != _boundSessionKey) return false;
    if (_boundDisplayName.isNotEmpty &&
        app.displayName.isNotEmpty &&
        app.displayName != _boundDisplayName) {
      return false;
    }
    return true;
  }

  bool _isOpActive(int gen) =>
      mounted &&
      !_disposed &&
      !_exiting &&
      !_handedOffToFloat &&
      gen == _opGeneration &&
      _isBoundSessionValid();

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _enterLandscapeFullscreen();
    _exitSync = widget.exitSync ?? PlaybackExitSync();
    _progressMachine = _createProgressMachine(
      startPositionSec:
          widget.reusedPlayer != null ? 0.0 : widget.startPositionSec,
    );

    if (widget.reusedPlayer != null && widget.reusedController != null) {
      _player = widget.reusedPlayer!;
      _videoController = widget.reusedController!;
      _position = _player.state.position;
      _duration = _player.state.duration;
      _playing = _player.state.playing;
      final nowMs = _nowMs();
      if (_duration > Duration.zero) {
        _progressMachine.onDuration(
          _duration.inMilliseconds / 1000.0,
          nowMs: nowMs,
        );
      }
      if (_position > Duration.zero) {
        _progressMachine.onPosition(
          _position.inMilliseconds / 1000.0,
          nowMs: nowMs,
        );
      }
      if (_playing) {
        _progressMachine.onPlaying(true, nowMs: nowMs);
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
      if (_disposed || _exiting || _handedOffToFloat) return;
      final gen = _opGeneration;
      final update = _progressMachine.onPosition(
        d.inMilliseconds / 1000.0,
        nowMs: _nowMs(),
      );
      _handleProgressUpdate(update, gen);
      if (_saveAfterSeek && (d.inMilliseconds - _offlineSeekTargetMs).abs() <= 2000 && _progressMachine.canWriteHistory) {
        _saveAfterSeek = false;
        unawaited(_saveProgress(true));
      }
      if (_requireVideoOutputReady &&
          !_progressMachine.isPlaybackReady &&
          !_progressMachine.isFailed) {
        unawaited(_probeAndroidVideoOutput(gen));
      }
      if (!mounted || _progressMachine.isFailed) return;
      setState(() => _position = d);
      if (_progressMachine.phase == PlaybackLifecyclePhase.ready) {
        _checkPlotOnlySkip(d.inMilliseconds);
      }
    }));
    _subs.add(_player.stream.duration.listen((d) {
      if (_disposed || _exiting || _handedOffToFloat) return;
      final gen = _opGeneration;
      final update = _progressMachine.onDuration(
        d.inMilliseconds / 1000.0,
        nowMs: _nowMs(),
      );
      _handleProgressUpdate(update, gen);
      if (_requireVideoOutputReady &&
          d > Duration.zero &&
          !_progressMachine.isPlaybackReady &&
          !_progressMachine.isFailed) {
        unawaited(_probeAndroidVideoOutput(gen));
      }
      if (mounted && !_progressMachine.isFailed) {
        setState(() => _duration = d);
      }
    }));
    _subs.add(_player.stream.playing.listen((p) {
      if (_disposed || _exiting || _handedOffToFloat) return;
      final gen = _opGeneration;
      if (_progressMachine.isFailed || _progressMachine.isClosed || !_isBoundSessionValid()) {
        if (p) {
          unawaited(_player.stop().catchError((_) {}));
        }
        return;
      }
      final update = _progressMachine.onPlaying(p, nowMs: _nowMs());
      _handleProgressUpdate(update, gen);
      if (_requireVideoOutputReady &&
          p &&
          !_progressMachine.isPlaybackReady &&
          !_progressMachine.isFailed) {
        unawaited(_probeAndroidVideoOutput(gen));
      }
      if (!mounted || _progressMachine.isFailed) return;
      setState(() => _playing = p);
      if (!p) unawaited(_saveProgress(true));
      WakelockPlus.toggle(enable: p);
      _syncPlaybackFocus();
    }));
    _subs.add(_player.stream.completed.listen((done) {
      if (!done || _disposed || _exiting || _handedOffToFloat) return;
      unawaited(_handlePlaybackCompleted(_opGeneration));
    }));
    _subs.add(_player.stream.buffering.listen((b) {
      if (_disposed || _exiting || _handedOffToFloat) return;
      final gen = _opGeneration;
      final update = _progressMachine.onBuffering(b, nowMs: _nowMs());
      _handleProgressUpdate(update, gen);
      if (mounted && !_progressMachine.isFailed) {
        setState(() => _buffering = b);
      }
    }));
    _subs.add(_player.stream.error.listen((err) {
      if (err.isEmpty || _disposed || _exiting || _handedOffToFloat) return;
      final update = _progressMachine.onStreamError(err);
      _handleProgressUpdate(update, _opGeneration);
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
    _boundLocalScope = app.localScope;
  }

  void _onSessionInvalidated() {
    _opGeneration++;
    _bookmarkSeq++;
    _segmentStartMs = null;
    _bookmarkSaving = false;
    _stopAndroidVoProbeLoop();
    _saveProgressTimer?.cancel();
    _screenWatchTimer?.cancel();
    _progressMachine.close();
    if (_focusRegistered) {
      ExperienceFocusCoordinator.instance.clearPlayerFocus(_focusToken);
      _focusRegistered = false;
    }
    if (!_handedOffToFloat) {
      unawaited(_player.stop().catchError((_) {}));
      _errorText = '登录已变更，请返回后重新打开影片。';
    }
    WakelockPlus.disable();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    if (_boundApp == null) {
      _bindSession(app);
    } else if (!_isBoundSessionValid()) {
      _onSessionInvalidated();
    }
    _syncPlaybackFocus();
  }

  @override
  void didUpdateWidget(covariant AveraPlayerPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.streamUrl != oldWidget.streamUrl ||
        widget.fileKey != oldWidget.fileKey ||
        widget.canonicalKey != oldWidget.canonicalKey ||
        widget.itemId != oldWidget.itemId) {
      _bookmarkSeq++;
      _segmentStartMs = null;
      _bookmarkSaving = false;
    }
    final changedMedia = widget.streamUrl != oldWidget.streamUrl ||
        widget.fileKey != oldWidget.fileKey ||
        widget.canonicalKey != oldWidget.canonicalKey;
    if (changedMedia && widget.reusedPlayer == null) {
      final previous = _progressMachine.buildSaveSnapshot(force: true);
      if (previous != null) {
        unawaited(_submitProgressSnapshot(previous, force: true, owner: oldWidget));
      }
      _verifiedOffline = false;
      _saveAfterSeek = false;
      _opGeneration++;
      _stopAndroidVoProbeLoop();
      _voProbeInFlight = false;
      _progressMachine.close();
      _progressMachine = _createProgressMachine(
        startPositionSec: widget.startPositionSec,
      );
      _lastSavedKey = '';
      if (mounted) {
        setState(() {
          _position = Duration.zero;
          _duration = Duration.zero;
          _playing = false;
          _buffering = false;
          _errorText = '';
          _scrubSec = null;
          _undoTargetMs = null;
          _hudText = '';
        });
      }
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && !_disposed && !_exiting) {
          _bootPlayback();
        }
      });
    }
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
    if (validSession && _playing && !_progressMachine.isFailed && !_exiting) {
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

  bool _canWriteHistory([AveraPlayerPage? owner]) {
    final media = owner ?? widget;
    final offline = media.offline || OfflinePlayback.looksLocal(media.streamUrl);
    if (offline) return _verifiedOffline && _isBoundSessionValid() && media.canonicalKey.isNotEmpty;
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
    if (media.canonicalKey.trim().isEmpty) return false;
    return true;
  }

  Future<void> _bootPlayback() async {
    if (!mounted || _disposed || _exiting || _handedOffToFloat) return;
    final app = AveraAppScope.of(context);
    _bindSession(app);
    final gen = ++_opGeneration;
    if (!_isOpActive(gen)) return;

    // Stop any previous float player before opening new media
    if (widget.reusedPlayer == null && app.floatPlayer.isActive) {
      app.floatPlayer.closeAndDispose();
    }
    await FrozenMpvConfig.applyTo(_player);
    if (!_isOpActive(gen)) return;
    await _applySubStyle(app.subStyle);
    if (!_isOpActive(gen)) return;

    // Pre-arm system PiP ONLY if user explicitly enabled it in settings (default OFF)
    if (app.pipSupported && app.playerPipAuto) {
      await PlaybackPlatformBridge.instance.setAutoPip(true);
      if (!_isOpActive(gen)) return;
    }

    if (widget.reusedPlayer == null) {
      PlaybackSource source;
      try {
        source = await PlaybackSource.prepare(
          offline: _isOffline, raw: widget.streamUrl, token: app.api.token,
          local: () async {
          final docs = await getApplicationDocumentsDirectory();
          return OfflinePlayback.verifiedUri(
            raw: widget.streamUrl, scope: app.localScope, documentsPath: docs.path,
            canonicalKey: widget.canonicalKey, fileKey: widget.fileKey, tasks: app.offlineTasks,
          );
          },
          remote: () async {
            try { await app.api.preferLanForPlay(); } catch (_) {}
            return app.api.resolveUrl(widget.streamUrl);
          },
        );
      } catch (e) {
        if (_isOpActive(gen)) setState(() => _errorText = e is FormatException ? e.message : '离线文件无法打开');
        return;
      }
      if (!_isOpActive(gen)) return;
      final url = source.uri;
      if (url.trim().isEmpty) {
        _handleProgressUpdate(_progressMachine.onError('file not found'), gen);
        return;
      }
      if (_isOffline) {
        _verifiedOffline = true;
        final progress = app.offlineProgress(widget.canonicalKey, widget.fileKey);
        _progressMachine = _createProgressMachine(startPositionSec: OfflinePlayback.resumePosition(
          progress, explicitStart: widget.startPositionExplicit ? widget.startPositionSec : null,
        ));
      }
      final start = _progressMachine.initialMediaStart;
      final shouldPlay = !_screenLockedOff && !_backgroundSafePaused;
      try {
        await _player.open(
          Media(url, httpHeaders: source.headers, start: start),
          play: shouldPlay,
        );
        if (_isOffline) {
          final subtitle = await OfflinePlayback.sidecarUri(url);
          if (subtitle != null && _isOpActive(gen)) {
            await _player.setSubtitleTrack(SubtitleTrack.uri(subtitle, title: '本地外挂字幕'));
          }
        }
      } catch (e) {
        if (_isOpActive(gen)) {
          _handleProgressUpdate(_progressMachine.onError('$e'), gen);
        }
        return;
      }
      if (!_isOpActive(gen)) return;
      if (_screenLockedOff || _backgroundSafePaused) {
        unawaited(_player.pause().catchError((_) {}));
      }
    }

    if (_requireVideoOutputReady &&
        !_progressMachine.isPlaybackReady &&
        !_progressMachine.isFailed) {
      _startAndroidVoProbeLoop(gen);
      unawaited(_probeAndroidVideoOutput(gen));
    }
    if (!_isOffline) _loadServerSubtitles(gen);
  }

  void _startAndroidVoProbeLoop(int gen) {
    _stopAndroidVoProbeLoop();
    _voProbeTimer = Timer.periodic(
      const Duration(milliseconds: 250),
      (_) {
        if (!_isOpActive(gen) ||
            _progressMachine.isPlaybackReady ||
            _progressMachine.isFailed) {
          _stopAndroidVoProbeLoop();
          return;
        }
        unawaited(_probeAndroidVideoOutput(gen));
      },
    );
  }

  void _stopAndroidVoProbeLoop() {
    _voProbeTimer?.cancel();
    _voProbeTimer = null;
  }

  Future<VideoOutputProbe> _readVideoOutputProbe() async {
    final platform = _player.platform;
    if (platform is NativePlayer) {
      String? driver;
      String? voRaw;
      String? widthRaw;
      try {
        voRaw = await platform.getProperty('vo-configured');
      } catch (_) {}
      try {
        widthRaw = await platform.getProperty('width');
      } catch (_) {}
      try {
        driver = await platform.getProperty('current-vo');
      } catch (_) {}
      var aborted = false;
      if (_progressMachine.pendingDecoderWarning) {
        try {
          aborted = isMpvPropertyYes(await platform.getProperty('idle-active')) &&
              isMpvPropertyYes(await platform.getProperty('playback-abort'));
        } catch (_) {}
      }
      return VideoOutputProbe(
        voConfiguredRaw: voRaw, widthRaw: widthRaw,
        driver: driver, aborted: aborted,
      );
    }
    return const VideoOutputProbe(voConfiguredRaw: null, widthRaw: null, driver: null);
  }

  Future<void> _probeAndroidVideoOutput(
    int gen, {
    bool bypassInFlight = false,
  }) async {
    if (!_requireVideoOutputReady) return;
    if (!_isOpActive(gen) ||
        _progressMachine.isPlaybackReady ||
        _progressMachine.isFailed) {
      _stopAndroidVoProbeLoop();
      return;
    }
    if (_voProbeInFlight && !bypassInFlight) return;
    if (!bypassInFlight) {
      _voProbeInFlight = true;
    }
    VideoOutputProbe probe;
    try {
      probe = await _readVideoOutputProbe();
    } catch (_) {
      probe = const VideoOutputProbe(voConfiguredRaw: null, widthRaw: null, driver: null);
    } finally {
      if (!bypassInFlight) {
        _voProbeInFlight = false;
      }
    }
    if (!_isOpActive(gen)) return;

    final nowMs = _nowMs();
    final stateDur = _player.state.duration;
    if (_duration == Duration.zero && stateDur > Duration.zero) {
      _duration = stateDur;
      _handleProgressUpdate(
        _progressMachine.onDuration(
          stateDur.inMilliseconds / 1000.0,
          nowMs: nowMs,
        ),
        gen,
      );
      if (!_isOpActive(gen) || _progressMachine.isFailed) return;
    }
    final statePos = _player.state.position;
    if (_position == Duration.zero && statePos > Duration.zero) {
      _position = statePos;
      _handleProgressUpdate(
        _progressMachine.onPosition(
          statePos.inMilliseconds / 1000.0,
          nowMs: nowMs,
        ),
        gen,
      );
      if (!_isOpActive(gen) || _progressMachine.isFailed) return;
    }

    final update = _progressMachine.onVideoOutputProbe(probe, nowMs: nowMs);
    _handleProgressUpdate(update, gen);
    if (_progressMachine.isPlaybackReady || _progressMachine.isFailed) {
      _stopAndroidVoProbeLoop();
      if (mounted && !_progressMachine.isFailed) {
        setState(() {});
      }
    }
  }

  Future<void> _handlePlaybackCompleted(int gen) async {
    if (!_isOpActive(gen)) return;
    if (_requireVideoOutputReady && !_progressMachine.isPlaybackReady) {
      await _probeAndroidVideoOutput(gen, bypassInFlight: true);
      if (!_isOpActive(gen)) return;
    }
    final update = _progressMachine.onCompleted(nowMs: _nowMs());
    _handleProgressUpdate(update, gen);
  }

  Future<void> _executeCompensatorySeek(double targetSec, int gen) async {
    if (!_isOpActive(gen)) return;
    if (_screenLockedOff || _backgroundSafePaused) {
      _progressMachine.cancelCompensatorySeekByLifecycle();
      return;
    }
    try {
      await _player.seek(Duration(milliseconds: (targetSec * 1000).round()));
    } catch (_) {}
  }

  void _handleProgressUpdate(PlaybackStateUpdate update, int gen) {
    if (!_isOpActive(gen)) return;
    if (update.shouldStopPlayback) {
      _stopAndroidVoProbeLoop();
      _hideControlsTimer?.cancel();
      _saveProgressTimer?.cancel();
      _undoCapsuleTimer?.cancel();
      if (_focusRegistered) {
        ExperienceFocusCoordinator.instance.clearPlayerFocus(_focusToken);
        _focusRegistered = false;
      }
      WakelockPlus.disable();
      unawaited(_player.stop().catchError((_) {}));
      if (mounted) {
        setState(() {
          _playing = false;
          _buffering = false;
          _showControls = false;
          _scrubSec = null;
          _undoTargetMs = null;
          _hudText = '';
          if (update.failureMessage != null &&
              update.failureMessage!.isNotEmpty) {
            _errorText = update.failureMessage!;
          }
        });
      }
      return;
    }
    if (update.failureMessage != null &&
        update.failureMessage!.isNotEmpty &&
        mounted) {
      setState(() => _errorText = update.failureMessage!);
    }
    if (update.seekTargetSec != null) {
      if (mounted) {
        setState(() {});
      }
      unawaited(_executeCompensatorySeek(update.seekTargetSec!, gen));
    }
    if (update.shouldTriggerCompletedSave) {
      unawaited(_saveProgress(true, completedOverride: true));
    }
  }

  void _onUserScrubStart() {
    if (_exiting || _disposed || _handedOffToFloat || _progressMachine.isFailed) {
      return;
    }
    _progressMachine.onUserSeekIntent();
  }

  void _seekByUser(Duration target) {
    if (_exiting || _disposed || _handedOffToFloat || _progressMachine.isFailed) {
      return;
    }
    final clampedMs = _duration.inMilliseconds > 0
        ? target.inMilliseconds.clamp(0, _duration.inMilliseconds)
        : (target.inMilliseconds < 0 ? 0 : target.inMilliseconds);
    final clamped = Duration(milliseconds: clampedMs);
    _progressMachine.onUserSeekIntent(targetSec: clampedMs / 1000.0);
    if (_isOffline) {
      _saveAfterSeek = true;
      _offlineSeekTargetMs = clampedMs;
      unawaited(_saveProgress(true));
    }
    if (mounted) {
      setState(() => _position = clamped);
    }
    _player.seek(clamped);
  }

  Duration get _effectivePosition => Duration(
        milliseconds: (_progressMachine.displayPositionSec * 1000).round(),
      );

  Future<void> _loadServerSubtitles(int gen) async {
    final app = _boundApp;
    if (app == null || !_isOpActive(gen)) return;
    await _captions.bind(
      api: app.api, player: _player, canonicalKey: widget.canonicalKey,
      itemId: _confirmedItemId, sourceId: _confirmedSourceId,
      active: () => _isOpActive(gen), message: _flashHud,
    );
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
    if (_disposed || _exiting || _handedOffToFloat) return;
    _screenLockedOff = true;
    _progressMachine.cancelCompensatorySeekByLifecycle();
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
    if (!mounted || _disposed || _exiting || _handedOffToFloat) return;
    final app = _boundApp ?? AveraAppScope.of(context);
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      unawaited(_saveProgress(true));
    }
    if (state == AppLifecycleState.paused || state == AppLifecycleState.hidden) {
      final gen = _opGeneration;
      // Check screen-lock immediately & poll every 600ms while backgrounded
      PlaybackPlatformBridge.instance.isScreenOff().then((off) {
        if (!_isOpActive(gen)) return;
        if (off) {
          _stopImmediatelyForScreenLock();
          return;
        }
        // Mutual exclusion & default-off policy:
        // If neither PiP nor bgPlay is enabled, pause immediately on background!
        if (!(app.pipSupported && app.playerPipAuto) && !app.playerBgPlay) {
          _backgroundSafePaused = true;
          _progressMachine.cancelCompensatorySeekByLifecycle();
          if (_playing) {
            _player.pause();
          }
        } else if (_playing) {
          _screenWatchTimer?.cancel();
          _screenWatchTimer = Timer.periodic(
            const Duration(milliseconds: 600),
            (_) async {
              if (!_isOpActive(gen)) {
                _screenWatchTimer?.cancel();
                _screenWatchTimer = null;
                return;
              }
              if (await PlaybackPlatformBridge.instance.isScreenOff()) {
                _stopImmediatelyForScreenLock();
              }
            },
          );
        }
      });
    } else if (state == AppLifecycleState.resumed) {
      _screenLockedOff = false;
      _backgroundSafePaused = false;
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

  String _snapshotKey(AveraPlayerPage media, PlaybackProgressSnapshot snapshot) =>
      '${media.canonicalKey}|${media.fileKey}|${snapshot.dedupeKey}';

  Future<bool> _submitProgressSnapshot(
    PlaybackProgressSnapshot snapshot, {
    required bool force,
    AveraPlayerPage? owner,
  }) async {
    final media = owner ?? widget;
    if (!_canWriteHistory(media)) return false;
    final offline = media.offline || OfflinePlayback.looksLocal(media.streamUrl);
    final saveKey = _snapshotKey(media, snapshot);
    if (_inFlightSave != null && _inFlightSaveKey == saveKey) {
      return await _inFlightSave!;
    }
    if (!force && _lastSavedKey == saveKey) {
      return true;
    }
    final api = _boundApi;
    if (api == null) return false;
    _inFlightSaveKey = saveKey;
    final future = () async {
      try {
        if (offline) {
          final app = _boundApp;
          if (app == null) return false;
          await app.saveOfflineProgress(_boundLocalScope, media.canonicalKey, media.fileKey, snapshot.positionSec, snapshot.durationSec);
          _lastSavedKey = saveKey;
          _anyProgressSaved = true;
          return true;
        }
        await api.upsertHistory(
          canonicalKey: media.canonicalKey,
          position: snapshot.positionSec,
          duration: snapshot.durationSec,
          finished: snapshot.finished,
          fileKey: media.fileKey,
        );
        if (!identical(media, widget) || !_isBoundSessionValid()) return true;
        _lastSavedKey = saveKey;
        _anyProgressSaved = true;
        _didMutateServer = true;
        return true;
      } catch (_) {
        return false;
      }
    }();
    _inFlightSave = future;
    try {
      return await future;
    } finally {
      if (identical(_inFlightSave, future)) {
        _inFlightSave = null;
        _inFlightSaveKey = '';
      }
    }
  }

  Future<bool> _saveProgress(bool force, {bool completedOverride = false}) async {
    if (!force && !mounted) return false;
    if (!_canWriteHistory()) return false;
    final snapshot = _buildProgressSnapshot(
      force: force,
      completedOverride: completedOverride,
    );
    if (snapshot == null) return false;
    return _submitProgressSnapshot(snapshot, force: force);
  }

  PlaybackProgressSnapshot? _buildProgressSnapshot({required bool force, bool completedOverride = false}) {
    final snapshot = _progressMachine.buildSaveSnapshot(force: force, completedOverride: completedOverride);
    if (snapshot != null) return snapshot;
    if (_isOffline && force && _progressMachine.canWriteHistory && _progressMachine.positionSec == 0 && _progressMachine.durationSec > 0) {
      return PlaybackProgressSnapshot(positionSec: 0, durationSec: _progressMachine.durationSec, finished: false);
    }
    return null;
  }

  void _finalizeOnExit() {
    if (_exitFinalized) return;
    _exitFinalized = true;
    _exiting = true;
    _opGeneration++;
    _bookmarkSeq++;
    _segmentStartMs = null;
    _bookmarkSaving = false;
    _stopAndroidVoProbeLoop();
    _hideControlsTimer?.cancel();
    _saveProgressTimer?.cancel();
    _screenWatchTimer?.cancel();
    _undoCapsuleTimer?.cancel();
    if (_focusRegistered) {
      ExperienceFocusCoordinator.instance.clearPlayerFocus(_focusToken);
      _focusRegistered = false;
    }

    if (_handedOffToFloat) {
      _progressMachine.close();
      _exitSync.complete(
        PlaybackExitOutcome(
          reason: PlaybackExitReason.handedOffToFloat,
          anyProgressSaved: _anyProgressSaved,
          didMutateServer: _didMutateServer,
        ),
      );
      return;
    }

    final snapshot = _buildProgressSnapshot(force: true);
    _progressMachine.close();
    unawaited(_player.pause().catchError((_) {}));

    if (snapshot != null && _canWriteHistory()) {
      final key = _snapshotKey(widget, snapshot);
      if (_inFlightSave != null && _inFlightSaveKey == key) {
        _exitSync.attachFinalSave(
          saveFuture: _inFlightSave!,
          anyProgressSavedBeforeExit: _anyProgressSaved,
          didMutateServerBeforeExit: _didMutateServer,
          finalSnapshot: snapshot,
        );
        return;
      }
      if (_inFlightSave == null && _lastSavedKey == key) {
        _exitSync.complete(
          PlaybackExitOutcome(
            reason: PlaybackExitReason.noFinalSaveNeeded,
            anyProgressSaved: _anyProgressSaved,
            didMutateServer: _didMutateServer,
            finalSnapshot: snapshot,
          ),
        );
        return;
      }
      final saveFuture = _submitProgressSnapshot(snapshot, force: true);
      _exitSync.attachFinalSave(
        saveFuture: saveFuture,
        anyProgressSavedBeforeExit: _anyProgressSaved,
        didMutateServerBeforeExit: _didMutateServer,
        finalSnapshot: snapshot,
      );
      return;
    }

    _exitSync.complete(
      PlaybackExitOutcome(
        reason: PlaybackExitReason.noFinalSaveNeeded,
        anyProgressSaved: _anyProgressSaved,
        didMutateServer: _didMutateServer,
      ),
    );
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
    if (_errorText.isNotEmpty) return;
    setState(() => _showControls = !_showControls);
    if (_showControls) _armHideControls();
  }

  void _handoffToInAppFloat() {
    if (_exitFinalized) return;
    final app = AveraAppScope.of(context);
    if (!_progressMachine.isPlaybackReady || !_progressMachine.isStartTargetSettled || !_isBoundSessionValid()) {
      _flashHud('画面就绪后可切换到小窗');
      return;
    }
    unawaited(_saveProgress(true));
    _handedOffToFloat = true;
    _exiting = true;
    _exitFinalized = true;
    _opGeneration++;
    _bookmarkSeq++;
    _segmentStartMs = null;
    _bookmarkSaving = false;
    _stopAndroidVoProbeLoop();
    _hideControlsTimer?.cancel();
    _saveProgressTimer?.cancel();
    _screenWatchTimer?.cancel();
    _undoCapsuleTimer?.cancel();
    _progressMachine.close();
    if (_focusRegistered) {
      ExperienceFocusCoordinator.instance.clearPlayerFocus(_focusToken);
      _focusRegistered = false;
    }
    _exitSync.complete(
      PlaybackExitOutcome(
        reason: PlaybackExitReason.handedOffToFloat,
        anyProgressSaved: _anyProgressSaved,
        didMutateServer: _didMutateServer,
      ),
    );
    app.floatPlayer.attach(
      player: _player,
      videoController: _videoController,
      canonicalKey: widget.canonicalKey,
      number: widget.number,
      title: widget.title,
      streamUrl: widget.streamUrl,
      fileKey: widget.fileKey,
      itemId: widget.itemId,
    );
    _restorePortrait();
    Navigator.of(context).pop();
  }

  Future<void> _snapCurrentFrame() async {
    final app = AveraAppScope.of(context);
    final ms = _position.inMilliseconds;
    try {
      await app.api.snapHighlight(widget.canonicalKey, ms, fileKey: widget.fileKey);
      _didMutateServer = true;
      _flashHud('已截取 ${clock(ms / 1000)} 高光帧');
    } catch (_) {
      _flashHud('截帧失败（可能为离线资源）');
    }
  }

  int? get _confirmedItemId =>
      (widget.itemId != null && widget.itemId! > 0) ? widget.itemId : null;

  int? get _confirmedSourceId => parseSavedRangeSourceId(widget.fileKey);

  bool get _canConfirmCurrentVersion =>
      _confirmedItemId != null && _confirmedSourceId != null;

  String get _trimmedSourceTitle => widget.sourceTitle.trim();

  String get _currentTargetPrefix {
    if (widget.isPart) return '当前分段';
    if (_trimmedSourceTitle.isNotEmpty) return '当前播放';
    return '当前版本';
  }

  String get _confirmedVersionLabel {
    final st = _trimmedSourceTitle;
    final shortName = mediaDisplayName(widget.fileName);
    if (st.isNotEmpty) {
      if (shortName.isNotEmpty && shortName != st) {
        return '$st · $shortName';
      }
      return st;
    }
    if (shortName.isNotEmpty) return shortName;
    return widget.fileKey.trim();
  }

  int _currentBookmarkMs() {
    final raw = _scrubSec != null
        ? (_scrubSec! * 1000).round()
        : _effectivePosition.inMilliseconds;
    final dur = _duration.inMilliseconds;
    if (raw < 0) return 0;
    if (dur > 0 && raw > dur) return dur;
    return raw;
  }

  bool _isBookmarkAlive(
    int seq,
    int itemId,
    String fileKey,
    String canonicalKey,
  ) {
    if (!mounted || _disposed || _exiting || _handedOffToFloat) return false;
    if (seq != _bookmarkSeq) return false;
    if (!_isBoundSessionValid()) return false;
    final app = _boundApp;
    if (app == null || !app.isLoggedIn) return false;
    if (widget.itemId != itemId ||
        widget.fileKey != fileKey ||
        widget.canonicalKey != canonicalKey) {
      return false;
    }
    return true;
  }

  Future<void> _onTapBookmarkSegment({bool openCustomDirectly = false}) async {
    _armHideControls();
    final app = _boundApp ?? AveraAppScope.of(context);
    if (!app.isLoggedIn || !_isBoundSessionValid()) {
      _flashHud('登录状态已失效，请重新登录后再试');
      return;
    }
    final itemId = _confirmedItemId;
    final sourceId = _confirmedSourceId;
    if (itemId == null || sourceId == null) {
      _flashHud(
        widget.isPart
            ? '当前播放分段未确认，无法收藏片段'
            : '当前播放版本未确认，无法收藏片段',
        duration: const Duration(milliseconds: 2400),
      );
      return;
    }
    if (_bookmarkSaving) return;

    final curMs = _currentBookmarkMs();
    if (_segmentStartMs == null && !openCustomDirectly) {
      setState(() => _segmentStartMs = curMs);
      _flashHud('已设起点 ${formatSavedClockMs(curMs)}，再点定终点');
      return;
    }

    final startMs = _segmentStartMs ?? curMs;
    final endMs = curMs;
    final seq = ++_bookmarkSeq;
    final fileKey = widget.fileKey;
    final canonicalKey = widget.canonicalKey;

    final saved = await showSegmentBookmarkSheet(
      context: context,
      initialStartMs: startMs,
      initialEndMs: endMs,
      durationMs: _duration.inMilliseconds,
      versionLabel: _confirmedVersionLabel,
      isPart: widget.isPart,
      hasSourceTitle: _trimmedSourceTitle.isNotEmpty,
      readCurrentMs: _currentBookmarkMs,
      isAlive: () => _isBookmarkAlive(seq, itemId, fileKey, canonicalKey),
      onSubmit: (sMs, eMs) async {
        if (_bookmarkSaving) return const SavedRangeOutcome.cancelled();
        setState(() => _bookmarkSaving = true);
        try {
          return await saveRangeBookmark(
            api: app.api,
            itemId: itemId,
            kind: 'segment',
            sourceId: sourceId,
            startMs: sMs,
            endMs: eMs,
            isAlive: () => _isBookmarkAlive(seq, itemId, fileKey, canonicalKey),
          );
        } finally {
          if (mounted && seq == _bookmarkSeq) {
            setState(() => _bookmarkSaving = false);
          }
        }
      },
    );

    if (!mounted || !_isBookmarkAlive(seq, itemId, fileKey, canonicalKey)) {
      return;
    }
    if (saved != null) {
      _didMutateServer = true;
      setState(() => _segmentStartMs = null);
      _flashHud(
        saved.confirmationMessage,
        duration: const Duration(milliseconds: 3000),
      );
    } else if (_segmentStartMs != null) {
      setState(() => _segmentStartMs = null);
    }
  }

  void _flashHud(
    String text, {
    Duration duration = const Duration(milliseconds: 1600),
  }) {
    if (!mounted) return;
    setState(() => _hudText = text);
    Timer(duration, () {
      if (mounted && _hudText == text) setState(() => _hudText = '');
    });
  }

  @override
  void dispose() {
    _disposed = true;
    _finalizeOnExit();
    _captions.dispose();
    WidgetsBinding.instance.removeObserver(this);
    _hideControlsTimer?.cancel();
    _saveProgressTimer?.cancel();
    _screenWatchTimer?.cancel();
    _undoCapsuleTimer?.cancel();
    _stopAndroidVoProbeLoop();
    _screenOffSub?.cancel();
    for (final s in _subs) {
      s.cancel();
    }
    WakelockPlus.disable();
    PlaybackPlatformBridge.instance.setAutoPip(false);
    if (!_handedOffToFloat) {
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
    final curSec = _scrubSec ?? _progressMachine.displayPositionSec;
    final hasError = _errorText.isNotEmpty;

    return PopScope(
      canPop: true,
      onPopInvokedWithResult: (didPop, _) {
        if (didPop) {
          _finalizeOnExit();
        }
      },
      child: Scaffold(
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
            if (!hasError)
              Positioned.fill(
                child: GestureDetector(
                  behavior: HitTestBehavior.translucent,
                  onTap: _toggleControls,
                  onDoubleTap: _locked ? null : () => _player.playOrPause(),
                  onHorizontalDragStart: _locked
                      ? null
                      : (_) {
                          _onUserScrubStart();
                          setState(() => _scrubSec = curSec);
                        },
                  onHorizontalDragUpdate: _locked
                      ? null
                      : (d) {
                          if (totalSec <= 0) return;
                          final deltaSec = d.delta.dx * 0.45;
                          final next =
                              ((_scrubSec ?? curSec) + deltaSec).clamp(0.0, totalSec);
                          setState(() {
                            _scrubSec = next;
                            _hudText = '${clock(next)} / ${clock(totalSec)}';
                          });
                        },
                  onHorizontalDragCancel: _locked
                      ? null
                      : () {
                          setState(() {
                            _scrubSec = null;
                            _hudText = '';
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
                            _seekByUser(
                              Duration(milliseconds: (target * 1000).round()),
                            );
                          }
                        },
                ),
              ),

            // 3. Buffering indicator
            if (_buffering && !hasError)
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

            // 4. Center HUD toast
            if (_hudText.isNotEmpty && !hasError)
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

            // 5. Plot-only 1.5s rewind undo capsule
            if (_undoTargetMs != null && !hasError)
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
                      _seekByUser(Duration(milliseconds: ms));
                      _flashHud('已回退并暂停只看剧情');
                    },
                  ),
                ),
              ),

            // 6. Frosted Glass Player Chrome (1:1 PlayerChrome.ets: top pill + center 3 orbs + left lock + bottom bar)
            if (_showControls && !hasError) ...[
              if (!_locked) _buildTopBar(app, pal),
              if (!_locked) _buildCenterBar(pal),
              _buildLeftLockButton(),
              if (!_locked) _buildBottomBar(pal, curSec, totalSec),
            ],

            // 7. Full-cover Error overlay (highest z-order, never covered by controls)
            if (hasError)
              Positioned.fill(
                child: ColoredBox(
                  color: AveraTokens.bgRoot.withValues(alpha: 0.92),
                  child: Center(
                    child: SingleChildScrollView(
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(maxWidth: 380),
                      child: Container(
                        margin: const EdgeInsets.all(24),
                        padding: const EdgeInsets.symmetric(
                          horizontal: 22,
                          vertical: 20,
                        ),
                        decoration: BoxDecoration(
                          color: pal.bgRaised,
                          borderRadius: BorderRadius.circular(18),
                          border: Border.all(
                            color: AveraTokens.danger.withValues(alpha: 0.65),
                          ),
                        ),
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            const Icon(
                              Icons.error_outline_rounded,
                              size: 32,
                              color: AveraTokens.danger,
                            ),
                            const SizedBox(height: 10),
                            const Text(
                              '播放遇到问题',
                              style: TextStyle(
                                fontSize: 15.5,
                                fontWeight: FontWeight.bold,
                                color: AveraTokens.textPrimary,
                              ),
                            ),
                            const SizedBox(height: 8),
                            Text(
                              _errorText,
                              textAlign: TextAlign.center,
                              style: const TextStyle(
                                fontSize: 12.5,
                                height: 1.5,
                                color: AveraTokens.textDim,
                              ),
                            ),
                            const SizedBox(height: 16),
                            GlassPrimaryButton(
                              label: '返回',
                              height: 38,
                              onTap: () => Navigator.of(context).pop(),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                  ),
                ),
              ),
          ],
        ),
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
            final target = _effectivePosition - const Duration(seconds: 10);
            _seekByUser(target.isNegative ? Duration.zero : target);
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
            final target = _effectivePosition + const Duration(seconds: 10);
            _seekByUser(target > _duration ? _duration : target);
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
    final pad = MediaQuery.paddingOf(context);
    return Positioned(
      top: pad.top + 10,
      left: pad.left + 16,
      right: pad.right + 16,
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
                if (_trimmedSourceTitle.isNotEmpty) ...[
                  const SizedBox(width: 6),
                  ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 130),
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                      decoration: BoxDecoration(
                        color: pal.accent.withValues(alpha: 0.22),
                        borderRadius: BorderRadius.circular(6),
                        border: Border.all(
                          color: pal.accent.withValues(alpha: 0.45),
                          width: 0.5,
                        ),
                      ),
                      child: Text(
                        _trimmedSourceTitle,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 10,
                          fontWeight: FontWeight.w600,
                          color: pal.ink,
                        ),
                      ),
                    ),
                  ),
                ],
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
                if ((widget.itemId ?? 0) > 0)
                  IconButton(
                    tooltip: '伴读小说',
                    icon: const Icon(Icons.menu_book_rounded, size: 18, color: Color(0xFFE6BC7B)),
                    onPressed: _openCompanionStorySheet,
                  ),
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
                  onPressed: () async {
                    final ok = await PlaybackPlatformBridge.instance.enterPip();
                    if (!ok && mounted) _flashHud('当前系统暂不支持或无法进入系统画中画');
                  },
                ),
              ],
            ),
          ),
        ),
      ),
      ),
    );
  }

  bool _translatingSub = false;

  Future<void> _startSubtitleTranslation(String mode) async {
    final mid = widget.itemId ?? 0;
    if (mid <= 0 || _translatingSub) return;
    final app = AveraAppScope.of(context);
    setState(() => _translatingSub = true);
    _flashHud('正在核验可翻译源字幕轨…');
    try {
      final status = await app.api.getJson('/api/v1/subtitles/translation/$mid');
      if (!mounted) return;
      if (status['can_translate'] == false) {
        _flashHud('${status['reason'] ?? '当前无翻译权限或未配置 AI 模型'}');
        return;
      }
      var sid = _captions.selectedId.trim();
      var revision = '${status['revision'] ?? ''}'.trim();
      final tracks = ((status['source_tracks'] as List?) ?? (status['tracks'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      final validSids = tracks
          .map((t) => '${t['sid'] ?? t['id'] ?? ''}'.trim())
          .where((s) => s.isNotEmpty)
          .toSet();
      if (sid.isEmpty || (validSids.isNotEmpty && !validSids.contains(sid))) {
        final rec = '${status['recommended_sid'] ?? ''}'.trim();
        sid = rec.isNotEmpty ? rec : (validSids.isNotEmpty ? validSids.first : '');
      }
      if (sid.isEmpty) {
        _flashHud('未检测到可核验的外语源字幕轨，暂无法发起翻译');
        return;
      }
      final res = await app.api.postJson(
        '/api/v1/subtitles/translation/$mid',
        body: {
          'source_sid': sid,
          'mode': mode,
          if (revision.isNotEmpty) 'revision': revision,
        },
      );
      if (!mounted) return;
      if (res['ok'] == false) {
        _flashHud('${res['error'] ?? '字幕翻译提交未受理'}');
      } else {
        _flashHud(mode == 'bilingual' ? '双语字幕翻译已受理，完成后可在字幕面板启用' : '中文字幕翻译已受理，完成后可在字幕面板启用');
      }
    } catch (_) {
      if (mounted) {
        _flashHud('核验或启动字幕翻译失败，请确认已配置 AI 模型且有可用外语字幕');
      }
    } finally {
      if (mounted) setState(() => _translatingSub = false);
    }
  }

  Future<void> _openCompanionStorySheet() async {
    final mid = widget.itemId ?? 0;
    if (mid <= 0) return;
    final app = AveraAppScope.of(context);
    const gold = Color(0xFFE6BC7B);
    // 将正文拉取固定在本次打开的单一 Future 上，避免播放位置流刷新重复拉全文
    final storyFuture = app.api.getJson(
      '/api/user/story/$mid',
      query: const {'style': 'ultimate', 'auto': '1', 'read_only': '1', 'voices': '1'},
    );
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: const Color(0xF012101A),
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(18))),
      builder: (ctx) => FutureBuilder<Map<String, dynamic>>(
        future: storyFuture,
        builder: (ctx, snap) {
          final data = snap.data;
          final pages = ((data?['pages'] as List?) ?? const [])
              .whereType<Map>()
              .map((e) => Map<String, dynamic>.from(e))
              .toList();
          return DraggableScrollableSheet(
            expand: false,
            initialChildSize: 0.62,
            minChildSize: 0.35,
            maxChildSize: 0.9,
            builder: (ctx, scrollCtrl) => Column(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 12, 10, 8),
                  child: Row(
                    children: [
                      const Icon(Icons.menu_book_rounded, size: 16, color: gold),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          '${data?['story_title'] ?? ''}'.trim().isNotEmpty
                              ? '${data?['story_title']}'
                              : '同屏伴读小说',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: Color(0xFFFAF6EE)),
                        ),
                      ),
                      IconButton(
                        icon: const Icon(Icons.close_rounded, size: 18, color: Colors.white70),
                        onPressed: () => Navigator.of(ctx).pop(),
                      ),
                    ],
                  ),
                ),
                const Divider(height: 1, color: Colors.white12),
                Expanded(
                  child: snap.connectionState == ConnectionState.waiting
                      ? const Center(child: CircularProgressIndicator(color: gold))
                      : snap.hasError
                          ? const Center(
                              child: Padding(
                                padding: EdgeInsets.all(24),
                                child: Text(
                                  '读取伴读小说失败，请检查网络连接后重试。',
                                  textAlign: TextAlign.center,
                                  style: TextStyle(color: AveraTokens.textDim, fontSize: 13),
                                ),
                              ),
                            )
                          : pages.isEmpty
                              ? const Center(
                                  child: Padding(
                                    padding: EdgeInsets.all(24),
                                    child: Text(
                                      '这部影片还没有已成书的视觉小说，可先在详情页或故事书架执笔生成。',
                                      textAlign: TextAlign.center,
                                      style: TextStyle(color: AveraTokens.textDim, fontSize: 13),
                                    ),
                                  ),
                                )
                              : StreamBuilder<Duration>(
                                  stream: _player.stream.position,
                                  initialData: _player.state.position,
                                  builder: (ctx, posSnap) {
                                    final nowMs = (posSnap.data ?? _player.state.position).inMilliseconds;
                                    var activeIdx = 0;
                                    for (var i = 0; i < pages.length; i++) {
                                      final sm = (pages[i]['start_ms'] as num?)?.toInt() ?? 0;
                                      if (sm <= nowMs) activeIdx = i;
                                    }
                                    return ListView.separated(
                                      controller: scrollCtrl,
                                      padding: const EdgeInsets.all(14),
                                      itemCount: pages.length,
                                      separatorBuilder: (_, __) => const SizedBox(height: 10),
                                      itemBuilder: (_, idx) {
                                        final pg = pages[idx];
                                        final active = idx == activeIdx;
                                        final startMs = (pg['start_ms'] as num?)?.toInt() ?? 0;
                                        return Container(
                                          padding: const EdgeInsets.all(12),
                                          decoration: BoxDecoration(
                                            color: active ? gold.withValues(alpha: 0.16) : Colors.white.withValues(alpha: 0.05),
                                            borderRadius: BorderRadius.circular(12),
                                            border: Border.all(
                                              color: active ? gold.withValues(alpha: 0.55) : Colors.white12,
                                              width: 0.75,
                                            ),
                                          ),
                                          child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      GestureDetector(
                                        onTap: () {
                                          _player.seek(Duration(milliseconds: startMs));
                                          Navigator.of(ctx).pop();
                                          _flashHud('已跳到第 ${idx + 1} 章');
                                        },
                                        child: Row(
                                          children: [
                                            Expanded(
                                              child: Text(
                                                '第 ${idx + 1} 章 · ${pg['title'] ?? ''}',
                                                style: TextStyle(
                                                  fontSize: 13,
                                                  fontWeight: active ? FontWeight.bold : FontWeight.w600,
                                                  color: active ? gold : Colors.white,
                                                ),
                                              ),
                                            ),
                                            Text(
                                              clock(startMs / 1000),
                                              style: const TextStyle(fontSize: 11, color: Colors.white60),
                                            ),
                                          ],
                                        ),
                                      ),
                                      const SizedBox(height: 6),
                                      Text(
                                        '${pg['narration'] ?? ''}',
                                        style: TextStyle(
                                          fontSize: 13,
                                          height: 1.65,
                                          color: active ? const Color(0xFFF5F0E6) : Colors.white70,
                                        ),
                                      ),
                                    ],
                                  ),
                                );
                              },
                            );
                          },
                        ),
                ),
              ],
            ),
          );
        },
      ),
    );
  }

  Widget _buildLeftLockButton() {
    final pad = MediaQuery.paddingOf(context);
    return Positioned(
      left: pad.left + 16,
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
    final pad = MediaQuery.paddingOf(context);
    final ratio = totalSec > 0 ? (curSec / totalSec).clamp(0.0, 1.0) : 0.0;
    return Positioned(
      left: pad.left + 16,
      right: pad.right + 16,
      bottom: (pad.bottom > 12.0 ? pad.bottom : 12.0) + 14,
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
                if (_segmentStartMs != null) ...[
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          '片段起点 ${formatSavedClockMs(_segmentStartMs!)}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 11,
                            fontWeight: FontWeight.w600,
                            color: pal.ink,
                            fontFeatures: const [FontFeature.tabularFigures()],
                          ),
                        ),
                      ),
                      const SizedBox(width: 6),
                      GlassCapsule(
                        label: '自定义',
                        fontSize: 10.5,
                        padH: 8,
                        padV: 3,
                        onTap: () => _onTapBookmarkSegment(openCustomDirectly: true),
                      ),
                      const SizedBox(width: 6),
                      GlassCapsule(
                        label: '取消',
                        dim: true,
                        fontSize: 10.5,
                        padH: 8,
                        padV: 3,
                        onTap: () {
                          setState(() => _segmentStartMs = null);
                          _flashHud('已取消片段收藏');
                        },
                      ),
                    ],
                  ),
                  const SizedBox(height: 6),
                ],
                // Color-coded chapter progress track + interactive scrub
                LayoutBuilder(
                  builder: (ctx, box) {
                    return GestureDetector(
                      behavior: HitTestBehavior.opaque,
                      onHorizontalDragStart: (_) => _onUserScrubStart(),
                      onHorizontalDragUpdate: (d) {
                        if (totalSec <= 0) return;
                        _onUserScrubStart();
                        final f = (d.localPosition.dx / box.maxWidth).clamp(0.0, 1.0);
                        setState(() => _scrubSec = f * totalSec);
                      },
                      onHorizontalDragCancel: () {
                        setState(() => _scrubSec = null);
                      },
                      onHorizontalDragEnd: (_) {
                        final t = _scrubSec;
                        setState(() => _scrubSec = null);
                        if (t != null) {
                          _seekByUser(Duration(milliseconds: (t * 1000).round()));
                        }
                      },
                      onTapDown: (d) {
                        if (totalSec <= 0) return;
                        final f = (d.localPosition.dx / box.maxWidth).clamp(0.0, 1.0);
                        _seekByUser(Duration(milliseconds: (f * totalSec * 1000).round()));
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
                    const SizedBox(width: 8),
                    Expanded(
                      child: Align(
                        alignment: Alignment.centerRight,
                        child: SingleChildScrollView(
                          scrollDirection: Axis.horizontal,
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              GlassCapsule(
                                label: _segmentStartMs == null ? '收藏片段' : '定终点',
                                icon: _segmentStartMs == null
                                    ? Icons.bookmark_add_outlined
                                    : Icons.flag_outlined,
                                active: _segmentStartMs != null,
                                dim: !_canConfirmCurrentVersion &&
                                    _segmentStartMs == null,
                                fontSize: 11,
                                padH: 9,
                                padV: 4,
                                onTap: () => _onTapBookmarkSegment(),
                              ),
                              const SizedBox(width: 6),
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
                        ),
                      ),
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
      isScrollControlled: true,
      builder: (ctx) {
        String savingKey = '';
        String drawerNotice = '';
        bool drawerNoticeIsError = false;
        return StatefulBuilder(
          builder: (ctx, setModal) {
            final pal = AveraThemeScope.paletteOf(ctx);

            Future<void> saveChapter(PlotChapter ch) async {
              final app = _boundApp ?? AveraAppScope.of(context);
              if (!app.isLoggedIn || !_isBoundSessionValid()) {
                setModal(() {
                  drawerNotice = '登录状态已失效，请重新登录后再试。';
                  drawerNoticeIsError = true;
                });
                return;
              }
              final itemId = _confirmedItemId;
              final sourceId = _confirmedSourceId;
              if (itemId == null || sourceId == null) {
                setModal(() {
                  drawerNotice = widget.isPart
                      ? '当前播放分段未确认，无法收藏本章。'
                      : '当前播放版本未确认，无法收藏本章。';
                  drawerNoticeIsError = true;
                });
                return;
              }
              if (ch.startMs < 0 || ch.endMs <= ch.startMs) {
                setModal(() {
                  drawerNotice = '该章节起止时间不完整，请刷新后核对。';
                  drawerNoticeIsError = true;
                });
                return;
              }
              if (savingKey.isNotEmpty || _bookmarkSaving) return;

              final key = '${ch.idx}:${ch.startMs}:${ch.endMs}';
              final seq = ++_bookmarkSeq;
              final fileKey = widget.fileKey;
              final canonicalKey = widget.canonicalKey;
              _bookmarkSaving = true;
              setModal(() {
                savingKey = key;
                drawerNotice = '';
                drawerNoticeIsError = false;
              });
              try {
                final outcome = await saveRangeBookmark(
                  api: app.api,
                  itemId: itemId,
                  kind: 'chapter',
                  sourceId: sourceId,
                  startMs: ch.startMs,
                  endMs: ch.endMs,
                  isAlive: () =>
                      _isBookmarkAlive(seq, itemId, fileKey, canonicalKey),
                );
                if (!mounted ||
                    !_isBookmarkAlive(seq, itemId, fileKey, canonicalKey)) {
                  return;
                }
                if (outcome.isOk) {
                  _didMutateServer = true;
                  final msg = outcome.result!.confirmationMessage;
                  _flashHud(msg, duration: const Duration(milliseconds: 3000));
                  if (ctx.mounted) {
                    setModal(() {
                      drawerNotice = msg;
                      drawerNoticeIsError = false;
                    });
                  }
                } else if (!outcome.cancelled && ctx.mounted) {
                  setModal(() {
                    drawerNotice = outcome.errorMessage;
                    drawerNoticeIsError = true;
                  });
                }
              } finally {
                if (seq == _bookmarkSeq) {
                  _bookmarkSaving = false;
                }
                if (ctx.mounted) {
                  setModal(() => savingKey = '');
                }
              }
            }

            return Container(
              constraints: BoxConstraints(
                maxHeight: MediaQuery.sizeOf(ctx).height * 0.85,
              ),
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: pal.bgRaised,
                borderRadius:
                    const BorderRadius.vertical(top: Radius.circular(18)),
              ),
              child: SafeArea(
                top: false,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        const Expanded(
                          child: Text(
                            '剧情与章节时间轴',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 15,
                              fontWeight: FontWeight.bold,
                              color: AveraTokens.textPrimary,
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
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
                    if (_canConfirmCurrentVersion) ...[
                      const SizedBox(height: 4),
                      Text(
                        '$_currentTargetPrefix：$_confirmedVersionLabel',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 11,
                          color: AveraTokens.textDim,
                        ),
                      ),
                    ],
                    if (drawerNotice.isNotEmpty) ...[
                      const SizedBox(height: 8),
                      Container(
                        width: double.infinity,
                        padding: const EdgeInsets.symmetric(
                          horizontal: 10,
                          vertical: 7,
                        ),
                        decoration: BoxDecoration(
                          color: pal.card,
                          borderRadius: BorderRadius.circular(10),
                          border: Border.all(
                            color: (drawerNoticeIsError
                                    ? AveraTokens.danger
                                    : pal.ink)
                                .withValues(alpha: 0.5),
                            width: 0.75,
                          ),
                        ),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                drawerNotice,
                                style: TextStyle(
                                  fontSize: 11.5,
                                  height: 1.4,
                                  color: drawerNoticeIsError
                                      ? AveraTokens.danger
                                      : pal.ink,
                                ),
                              ),
                            ),
                            const SizedBox(width: 8),
                            GestureDetector(
                              onTap: () => setModal(() => drawerNotice = ''),
                              child: const Icon(
                                Icons.close_rounded,
                                size: 15,
                                color: AveraTokens.textFaint,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
                    const SizedBox(height: 10),
                    Flexible(
                      child: ListView.separated(
                        shrinkWrap: true,
                        itemCount: widget.chapters.length,
                        separatorBuilder: (_, _) => const SizedBox(height: 6),
                        itemBuilder: (_, i) {
                          final ch = widget.chapters[i];
                          final key = '${ch.idx}:${ch.startMs}:${ch.endMs}';
                          final savingThis = savingKey == key;
                          final hasRange =
                              ch.startMs >= 0 && ch.endMs > ch.startMs;
                          return Material(
                            color: pal.card,
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(12),
                            ),
                            clipBehavior: Clip.antiAlias,
                            child: InkWell(
                              onTap: () {
                                _seekByUser(Duration(milliseconds: ch.startMs));
                                Navigator.of(ctx).pop();
                              },
                              child: Padding(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 12,
                                  vertical: 9,
                                ),
                                child: Row(
                                  children: [
                                    Container(
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 7,
                                        vertical: 3,
                                      ),
                                      decoration: BoxDecoration(
                                        color: (ch.isPlot
                                                ? AveraTokens.gold
                                                : pal.accent)
                                            .withValues(alpha: 0.2),
                                        borderRadius: BorderRadius.circular(6),
                                      ),
                                      child: Text(
                                        ch.isPlot ? '剧情' : '正片',
                                        style: TextStyle(
                                          fontSize: 10,
                                          color: ch.isPlot
                                              ? AveraTokens.gold
                                              : pal.ink,
                                        ),
                                      ),
                                    ),
                                    const SizedBox(width: 10),
                                    Expanded(
                                      child: Column(
                                        crossAxisAlignment:
                                            CrossAxisAlignment.start,
                                        children: [
                                          Text(
                                            ch.title.isNotEmpty
                                                ? ch.title
                                                : '第 ${ch.idx} 幕',
                                            maxLines: 2,
                                            overflow: TextOverflow.ellipsis,
                                            style: const TextStyle(
                                              fontSize: 13,
                                              color: AveraTokens.textPrimary,
                                            ),
                                          ),
                                          if (ch.quoteText.isNotEmpty)
                                            Text(
                                              ch.quoteText,
                                              maxLines: 1,
                                              overflow: TextOverflow.ellipsis,
                                              style: const TextStyle(
                                                fontSize: 11,
                                                color: AveraTokens.textDim,
                                              ),
                                            ),
                                          Text(
                                            hasRange
                                                ? formatSavedRangeMs(
                                                    ch.startMs,
                                                    ch.endMs,
                                                  )
                                                : clock(ch.startMs / 1000),
                                            style: const TextStyle(
                                              fontSize: 11,
                                              color: AveraTokens.textFaint,
                                              fontFeatures: [
                                                FontFeature.tabularFigures(),
                                              ],
                                            ),
                                          ),
                                        ],
                                      ),
                                    ),
                                    if (hasRange) ...[
                                      const SizedBox(width: 8),
                                      GlassCapsule(
                                        label: savingThis ? '收藏中…' : '收藏本章',
                                        icon: Icons.bookmark_add_outlined,
                                        active: savingThis,
                                        dim: !_canConfirmCurrentVersion ||
                                            (savingKey.isNotEmpty &&
                                                !savingThis),
                                        fontSize: 10.5,
                                        padH: 8,
                                        padV: 4,
                                        onTap: () {
                                          if (savingKey.isEmpty &&
                                              !_bookmarkSaving) {
                                            saveChapter(ch);
                                          }
                                        },
                                      ),
                                    ],
                                  ],
                                ),
                              ),
                            ),
                          );
                        },
                      ),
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
                    ListenableBuilder(
                      listenable: _captions,
                      builder: (ctx, _) {
                        final busy = _captions.busy;
                        final currentId = _player.state.track.subtitle.id;
                        const cap = BoxConstraints(maxWidth: 220);
                        return Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
                          Wrap(spacing: 8, runSpacing: 8, children: [
                            GlassCapsule(label: '关闭字幕', active: _isOffline ? currentId == 'no' : _captions.disabled, onTap: busy ? null : () { if (_isOffline) { _player.setSubtitleTrack(SubtitleTrack.no()); setModal(() {}); } else { _captions.turnOff(); } }),
                            for (final t in tracks)
                              if (t.id != 'no' && t.id != 'auto' && !_captions.owns(t))
                                ConstrainedBox(
                                  constraints: cap,
                                  child: GlassCapsule(
                                    label: t.title ?? t.language ?? '轨道 ${t.id}',
                                    active: (_isOffline || (!_captions.disabled && _captions.selectedId.isEmpty)) && currentId == t.id,
                                    onTap: busy ? null : () { if (_isOffline) { _player.setSubtitleTrack(t); setModal(() {}); } else { _captions.internal(t); } },
                                  ),
                                ),
                            for (final s in _captions.items)
                              ConstrainedBox(
                                constraints: cap,
                                child: GlassCapsule(
                                  label: s.label,
                                  active: !_captions.disabled && _captions.selectedId == s.id,
                                  onTap: busy ? null : () => _captions.select(s),
                                ),
                              ),
                          ]),
                          if (_captions.problem.isNotEmpty)
                            Padding(
                              padding: const EdgeInsets.only(top: 6),
                              child: Text(_captions.problem, style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                            ),
                          if (!_isOffline && (widget.itemId ?? 0) > 0) ...[
                            const SizedBox(height: 10),
                            Wrap(
                              spacing: 8,
                              runSpacing: 6,
                              children: [
                                GlassCapsule(
                                  label: 'AI 译中文',
                                  icon: Icons.translate_rounded,
                                  fontSize: 11,
                                  onTap: () => _startSubtitleTranslation('zh'),
                                ),
                                GlassCapsule(
                                  label: 'AI 译双语',
                                  icon: Icons.subtitles_outlined,
                                  fontSize: 11,
                                  onTap: () => _startSubtitleTranslation('bilingual'),
                                ),
                              ],
                            ),
                          ],
                        ]);
                      },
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
