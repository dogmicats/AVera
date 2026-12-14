import 'dart:async';

/// Pure-Dart playback readiness, single compensatory start-seek, error
/// sanitization, and exit-flush synchronization helpers for AVera mobile.
///
/// Designed with zero Flutter / `media_kit` / platform-channel dependencies so
/// unit tests can exercise every transition deterministically.

/// Returns true only when libmpv reports a boolean property as `yes`.
bool isMpvPropertyYes(String? raw) {
  if (raw == null) return false;
  return raw.trim().toLowerCase() == 'yes';
}

/// Parses a strictly positive finite number from a libmpv property string.
double? parseMpvPositiveNumber(String? raw) {
  if (raw == null) return null;
  final trimmed = raw.trim();
  if (trimmed.isEmpty) return null;
  final value = double.tryParse(trimmed);
  if (value == null || !value.isFinite || value <= 0) return null;
  return value;
}

/// Snapshot of Android `NativePlayer.getProperty('vo-configured')` and `'width'`.
class VideoOutputProbe {
  const VideoOutputProbe({
    required this.voConfiguredRaw,
    required this.driver,
    required this.widthRaw,
    this.aborted = false,
  });

  final String? voConfiguredRaw;
  final String? driver;
  final String? widthRaw;
  final bool aborted;

  bool get voConfigured => isMpvPropertyYes(voConfiguredRaw);
  double? get width => parseMpvPositiveNumber(widthRaw);

  /// On Android, history writes and start-position settlement are unlocked ONLY
  /// when `vo-configured == 'yes'` and `width > 0`.
  // media_kit may briefly use --vo=null during surface setup. It can
  // advertise dimensions and even signal EOF without showing a single frame.
  bool get isReady {
    final current = driver?.trim().toLowerCase() ?? '';
    return voConfigured && width != null && current.isNotEmpty &&
        current != 'null' && current != 'no';
  }
}

/// Detects libmpv / graphics errors that indicate video output creation failed.
bool isVideoOutputFailureMessage(String raw) {
  final lower = raw.trim().toLowerCase();
  if (lower.isEmpty) return false;
  return lower.contains('video_out') ||
      lower.contains('vo-configured') ||
      lower.contains('video output') ||
      lower.contains('could not initialize video') ||
      lower.contains('failed to initialize a video') ||
      lower.contains('video chain') ||
      lower.contains('opengl') ||
      lower.contains('egl') ||
      lower.contains('vulkan') ||
      lower.contains('gpu-next') ||
      lower.contains('mediacodec') ||
      lower.contains('surface');
}

/// Identifies non-fatal external subtitle load errors that must not abort an
/// already-rendering video playback session.
bool isNonFatalSubtitleError(String raw) {
  final lower = raw.trim().toLowerCase();
  if (lower.isEmpty || isVideoOutputFailureMessage(lower)) return false;
  return lower.contains('/subtitle/') ||
      lower.contains('subtitle') ||
      lower.contains('sub-add') ||
      lower.contains('libass');
}

/// Maps any raw player/network/platform error to user-friendly Chinese copy.
/// Never leaks raw exception messages, file paths, hostnames, or URLs.
String sanitizePlaybackError(
  String raw, {
  bool videoOutputFailed = false,
}) {
  if (videoOutputFailed || isVideoOutputFailureMessage(raw)) {
    return '设备没能显示画面。请返回重试，或选择其他版本。';
  }
  final lower = raw.trim().toLowerCase();
  if (lower.contains('401') ||
      lower.contains('403') ||
      lower.contains('unauthorized') ||
      lower.contains('forbidden')) {
    return '登录状态已失效或暂无访问权限，请返回重新登录后重试。';
  }
  if (lower.contains('404') ||
      lower.contains('not found') ||
      lower.contains('no such file') ||
      lower.contains('enoent') ||
      lower.contains('failed to open') ||
      lower.contains('cannot open')) {
    return '影片文件暂不可用或处于离线状态，请返回检查后再试。';
  }
  if (lower.contains('timeout') ||
      lower.contains('timed out') ||
      lower.contains('connection') ||
      lower.contains('network') ||
      lower.contains('socket') ||
      lower.contains('dns') ||
      lower.contains('host') ||
      lower.contains('http') ||
      lower.contains('tls') ||
      lower.contains('ssl') ||
      lower.contains('broken pipe') ||
      lower.contains('reset by peer') ||
      lower.contains('io error')) {
    return '网络连接异常，暂时无法加载影片，请检查网络后重试。';
  }
  if (lower.contains('demux') ||
      lower.contains('codec') ||
      lower.contains('format') ||
      lower.contains('invalid data') ||
      lower.contains('unsupported') ||
      lower.contains('corrupt') ||
      lower.contains('no audio or video')) {
    return '设备没能播放这段视频。请返回重试，或选择其他版本。';
  }
  return '播放遇到问题，已停止播放，请返回重试。';
}

enum PlaybackLifecyclePhase {
  initializing,
  awaitingCompensatorySeek,
  ready,
  failed,
  closed,
}

enum CompensatorySeekStatus {
  notNeeded,
  pending,
  issued,
  landed,
  cancelledByUser,
  cancelledByLifecycle,
}

class PlaybackProgressSnapshot {
  const PlaybackProgressSnapshot({
    required this.positionSec,
    required this.durationSec,
    required this.finished,
  });

  final double positionSec;
  final double durationSec;
  final bool finished;

  String get dedupeKey =>
      '${(positionSec * 1000).round()}|${(durationSec * 1000).round()}|$finished';
}

class PlaybackStateUpdate {
  const PlaybackStateUpdate({
    this.seekTargetSec,
    this.failureMessage,
    this.shouldStopPlayback = false,
    this.shouldTriggerCompletedSave = false,
  });

  /// Non-null at most once per playback session when Android VO reinit resets
  /// an explicit positive start position and one compensatory seek is required.
  final double? seekTargetSec;

  /// Friendly Chinese failure copy when entering [PlaybackLifecyclePhase.failed].
  final String? failureMessage;

  /// True when confirmed failure requires stopping playback immediately.
  final bool shouldStopPlayback;

  /// True when a valid completion event should flush finished progress.
  final bool shouldTriggerCompletedSave;
}

/// Deterministic playback progress & start-target orchestration state machine.
///
/// Guarantees:
/// 1. On Android (`requireVideoOutputReady == true`), history writes are blocked
///    until `vo-configured == 'yes'` and `width > 0` are confirmed.
/// 2. Slow loading / buffering never triggers false VO-failure kills; only
///    active non-buffering playback advancing without VO (or premature EOF
///    without VO, or explicit VO/open error) confirms failure.
/// 3. Explicit positive start positions (including clips shorter than 3s) pass
///    through `initialMediaStart`, preserve normal `Media(start:)` boot without
///    extra seek, and issue at most ONE compensatory seek if video becomes ready
///    significantly earlier than the requested target.
/// 4. History writes remain gated while waiting for the compensatory seek to
///    actually land.
/// 5. Explicit user seek/scrub/skip/chapter actions cancel compensatory seek
///    immediately so the user is never pulled back.
class PlaybackProgressStateMachine {
  PlaybackProgressStateMachine({
    required this.requireVideoOutputReady,
    required double startPositionSec,
    this.voFailureMinWallMs = 3500,
    this.voFailureMinAdvanceSec = 2.0,
    this.finishRatio = 0.95,
    this.finishMinDurationSec = 30.0,
    this.periodicMinPositionSec = 3.0,
  })  : requestedStartSec = (startPositionSec.isFinite && startPositionSec > 0)
            ? startPositionSec
            : 0.0,
        _seekStatus = (startPositionSec.isFinite && startPositionSec > 0)
            ? CompensatorySeekStatus.pending
            : CompensatorySeekStatus.notNeeded;

  final bool requireVideoOutputReady;
  final double requestedStartSec;
  final int voFailureMinWallMs;
  final double voFailureMinAdvanceSec;
  final double finishRatio;
  final double finishMinDurationSec;
  final double periodicMinPositionSec;

  PlaybackLifecyclePhase _phase = PlaybackLifecyclePhase.initializing;
  CompensatorySeekStatus _seekStatus;

  // Android can report the requested position, configure the VO, and only then
  // reset to zero when the first real surface replaces the temporary surface.
  // Watch the first second of media advance, never subsequent user seeks.
  bool _watchInitialSurface = false;
  bool _decoderWarning = false;
  bool _videoOutputReady = false;
  bool _hasObservedVoNotReady = false;
  bool _iosStarted = false;
  bool _hasPositionAfterLoad = false;

  double _positionSec = 0.0;
  double _durationSec = 0.0;
  bool _playing = false;
  bool _buffering = false;
  bool _completed = false;
  double? _issuedSeekTargetSec;
  String _failureMessage = '';

  double? _unreadyAdvanceAnchorSec;
  int? _unreadyAdvanceStartMs;

  PlaybackLifecyclePhase get phase => _phase;
  CompensatorySeekStatus get seekStatus => _seekStatus;
  String get failureMessage => _failureMessage;
  bool get isFailed => _phase == PlaybackLifecyclePhase.failed;
  bool get isClosed => _phase == PlaybackLifecyclePhase.closed;
  double get positionSec => _positionSec;
  double get durationSec => _durationSec;

  /// Initial start offset passed to `Media(url, start: ...)`.
  /// Preserves explicit positive targets even when shorter than 3 seconds.
  Duration get initialMediaStart => requestedStartSec > 0
      ? Duration(milliseconds: (requestedStartSec * 1000).round())
      : Duration.zero;

  /// Whether playback output is confirmed ready (VO-gated on Android; original
  /// readiness path on iOS).
  bool get isPlaybackReady {
    if (_phase == PlaybackLifecyclePhase.failed ||
        _phase == PlaybackLifecyclePhase.closed) {
      return false;
    }
    return requireVideoOutputReady ? _videoOutputReady : _iosStarted;
  }

  /// Whether the initial start target has either settled or been cancelled.
  bool get isStartTargetSettled =>
      _seekStatus == CompensatorySeekStatus.notNeeded ||
      _seekStatus == CompensatorySeekStatus.landed ||
      _seekStatus == CompensatorySeekStatus.cancelledByUser;

  /// Single source of truth for whether watch history may be written.
  bool get canWriteHistory =>
      _phase == PlaybackLifecyclePhase.ready &&
      isPlaybackReady &&
      isStartTargetSettled &&
      _durationSec > 0;

  /// Display position that avoids flashing `00:00` while a single compensatory
  /// seek is in flight.
  double get displayPositionSec {
    if (_phase == PlaybackLifecyclePhase.awaitingCompensatorySeek &&
        _issuedSeekTargetSec != null) {
      return _issuedSeekTargetSec!;
    }
    return _positionSec;
  }

  /// Clamped effective target once duration is known.
  double get effectiveTargetSec {
    if (requestedStartSec <= 0) return 0.0;
    if (_durationSec <= 0) return requestedStartSec;
    final maxTarget =
        _durationSec > 0.5 ? (_durationSec - 0.25) : _durationSec;
    return requestedStartSec.clamp(0.0, maxTarget);
  }

  /// Tolerance below [targetSec] that distinguishes normal keyframe rounding
  /// from an OpenGL/VO reset back toward `0`. Scales down for `< 3s` targets.
  static double earlyToleranceSec(double targetSec) {
    if (!targetSec.isFinite || targetSec <= 0) return 0.0;
    if (targetSec < 1.0) return targetSec * 0.45;
    return (targetSec * 0.35).clamp(0.35, 2.0);
  }

  bool _isSignificantlyEarly(double posSec, double targetSec) {
    if (targetSec <= 0) return false;
    return posSec < (targetSec - earlyToleranceSec(targetSec));
  }

  PlaybackStateUpdate onDuration(double durationSec, {int? nowMs}) {
    if (_isTerminal) return const PlaybackStateUpdate();
    if (durationSec.isFinite && durationSec >= 0) {
      _durationSec = durationSec;
      if (!requireVideoOutputReady && durationSec > 0) {
        _iosStarted = true;
      }
      if (durationSec > 0 && _positionSec > 0) {
        _hasPositionAfterLoad = true;
      }
    }
    return _evaluate(nowMs: nowMs);
  }

  PlaybackStateUpdate onPosition(double positionSec, {int? nowMs}) {
    if (_isTerminal) return const PlaybackStateUpdate();
    if (positionSec.isFinite && positionSec >= 0) {
      if (_watchInitialSurface && _seekStatus == CompensatorySeekStatus.landed) {
        final target = effectiveTargetSec;
        if (positionSec >= target + 1 || _completed) {
          _watchInitialSurface = false;
        } else if (_positionSec > positionSec && _isSignificantlyEarly(positionSec, target)) {
          _watchInitialSurface = false;
          _seekStatus = CompensatorySeekStatus.pending;
        }
      }
      if (_completed && positionSec > 0 && positionSec < _durationSec - 1) {
        _completed = false;
      }
      _positionSec = positionSec;
      if (!requireVideoOutputReady && positionSec > 0) {
        _iosStarted = true;
      }
      if (positionSec > 0 || (isPlaybackReady && _durationSec > 0)) {
        _hasPositionAfterLoad = true;
      }
    }
    return _evaluate(nowMs: nowMs);
  }

  PlaybackStateUpdate onPlaying(bool playing, {int? nowMs}) {
    if (_isTerminal) return const PlaybackStateUpdate();
    _playing = playing;
    if (!requireVideoOutputReady && playing) {
      _iosStarted = true;
    }
    if (!playing) {
      _unreadyAdvanceAnchorSec = null;
      _unreadyAdvanceStartMs = null;
    }
    return _evaluate(nowMs: nowMs);
  }

  PlaybackStateUpdate onBuffering(bool buffering, {int? nowMs}) {
    if (_isTerminal) return const PlaybackStateUpdate();
    _buffering = buffering;
    if (buffering) {
      _unreadyAdvanceAnchorSec = null;
      _unreadyAdvanceStartMs = null;
    }
    return _evaluate(nowMs: nowMs);
  }

  /// Processes an Android `vo-configured` + `width` probe.
  /// Handles initial VO reinit where early probes report `no`/`0` before ready.
  PlaybackStateUpdate onVideoOutputProbe(
    VideoOutputProbe probe, {
    int? nowMs,
  }) {
    if (_isTerminal) return const PlaybackStateUpdate();
    if (probe.isReady) {
      _decoderWarning = false;
      _videoOutputReady = true;
      _unreadyAdvanceAnchorSec = null;
      _unreadyAdvanceStartMs = null;
    } else if (!_videoOutputReady) {
      if (_decoderWarning && probe.aborted) {
        return _enterFailure(sanitizePlaybackError('decoder codec'));
      }
      _hasObservedVoNotReady = true;
    }
    return _evaluate(nowMs: nowMs);
  }

  /// Handles `player.stream.completed == true`.
  /// On Android, hitting EOF before VO ever became ready is treated as a
  /// confirmed playback failure (never falsely marks a video-only clip finished).
  PlaybackStateUpdate onCompleted({int? nowMs}) {
    if (_isTerminal) return const PlaybackStateUpdate();
    if (!isPlaybackReady) {
      if (requireVideoOutputReady) {
        return _enterFailure(
          sanitizePlaybackError('', videoOutputFailed: true),
        );
      }
      // iOS: do not mark completed if playback never actually loaded/started.
      return const PlaybackStateUpdate();
    }
    if (_phase == PlaybackLifecyclePhase.awaitingCompensatorySeek) {
      final target = _issuedSeekTargetSec ?? effectiveTargetSec;
      final nearEnd = _durationSec > 0 && target >= (_durationSec - 2.0);
      if (!nearEnd) {
        return const PlaybackStateUpdate();
      }
      _seekStatus = CompensatorySeekStatus.landed;
      _phase = PlaybackLifecyclePhase.ready;
    }
    if (_phase == PlaybackLifecyclePhase.ready && _durationSec > 0) {
      _completed = true;
      return const PlaybackStateUpdate(shouldTriggerCompletedSave: true);
    }
    return const PlaybackStateUpdate();
  }

  // media_kit forwards individual decoder log entries, including failed
  // attempts followed by a working decoder. An open() exception is final.
  bool get pendingDecoderWarning => _decoderWarning && !_videoOutputReady;

  PlaybackStateUpdate onStreamError(String rawMessage) {
    final lower = rawMessage.toLowerCase();
    if (requireVideoOutputReady && !_isTerminal &&
        (lower.contains('codec') || lower.contains('decoder'))) {
      if (!_videoOutputReady) _decoderWarning = true;
      return const PlaybackStateUpdate();
    }
    return onError(rawMessage);
  }

  /// Handles terminal media errors without leaking the input or URL.
  PlaybackStateUpdate onError(String rawMessage) {
    final trimmed = rawMessage.trim();
    if (trimmed.isEmpty || _isTerminal) return const PlaybackStateUpdate();
    if (isNonFatalSubtitleError(trimmed)) {
      return const PlaybackStateUpdate();
    }
    final voFailed = isVideoOutputFailureMessage(trimmed);
    return _enterFailure(
      sanitizePlaybackError(trimmed, videoOutputFailed: voFailed),
    );
  }

  /// Cancels any pending or in-flight compensatory seek immediately upon an
  /// explicit user scrub, skip button press, chapter pick, or undo rewind.
  void onUserSeekIntent({double? targetSec}) {
    if (_isTerminal) return;
    if (_seekStatus == CompensatorySeekStatus.pending ||
        _seekStatus == CompensatorySeekStatus.issued) {
      _seekStatus = CompensatorySeekStatus.cancelledByUser;
    }
    _completed = false;
    _watchInitialSurface = false;
    if (_seekStatus == CompensatorySeekStatus.cancelledByLifecycle) {
      _seekStatus = CompensatorySeekStatus.cancelledByUser;
    }
    _issuedSeekTargetSec = null;
    if (targetSec != null && targetSec.isFinite && targetSec >= 0) {
      _positionSec = targetSec;
      if (_durationSec > 0 || targetSec > 0) {
        _hasPositionAfterLoad = true;
      }
    }
    _unreadyAdvanceAnchorSec = null;
    _unreadyAdvanceStartMs = null;
    if (isPlaybackReady && isStartTargetSettled) {
      _phase = PlaybackLifecyclePhase.ready;
    }
  }

  /// Cancels pending/in-flight compensatory seek on screen lock or safe pause
  /// without permanently closing playback.
  void cancelCompensatorySeekByLifecycle() {
    _watchInitialSurface = false;
    if (_isTerminal) return;
    if (_seekStatus == CompensatorySeekStatus.pending ||
        _seekStatus == CompensatorySeekStatus.issued) {
      _seekStatus = CompensatorySeekStatus.cancelledByLifecycle;
    }
    _issuedSeekTargetSec = null;
    _unreadyAdvanceAnchorSec = null;
    _unreadyAdvanceStartMs = null;
  }

  /// Permanently closes the state machine on exit, edition switch, float
  /// handoff, or account switch.
  void close() {
    if (_phase == PlaybackLifecyclePhase.closed) return;
    _phase = PlaybackLifecyclePhase.closed;
    if (_seekStatus == CompensatorySeekStatus.pending ||
        _seekStatus == CompensatorySeekStatus.issued) {
      _seekStatus = CompensatorySeekStatus.cancelledByLifecycle;
    }
    _issuedSeekTargetSec = null;
    _unreadyAdvanceAnchorSec = null;
    _unreadyAdvanceStartMs = null;
  }

  /// Builds a history save snapshot ONLY when both playback readiness and
  /// start-target settlement gates are satisfied.
  PlaybackProgressSnapshot? buildSaveSnapshot({
    required bool force,
    bool completedOverride = false,
  }) {
    if (!canWriteHistory) return null;
    final durSec = _durationSec;
    if (!durSec.isFinite || durSec <= 0) return null;
    final treatCompleted = completedOverride || _completed;
    final posSec = treatCompleted ? durSec : _positionSec;
    if (!posSec.isFinite || posSec <= 0) return null;
    if (!force && posSec < periodicMinPositionSec) return null;
    final finished = treatCompleted ||
        (durSec > finishMinDurationSec && (posSec / durSec) >= finishRatio);
    return PlaybackProgressSnapshot(
      positionSec: posSec,
      durationSec: durSec,
      finished: finished,
    );
  }

  bool get _isTerminal =>
      _phase == PlaybackLifecyclePhase.failed ||
      _phase == PlaybackLifecyclePhase.closed;

  PlaybackStateUpdate _evaluate({int? nowMs}) {
    if (_isTerminal) return const PlaybackStateUpdate();

    // 1. Check silent VO failure on Android while VO is still not ready.
    if (requireVideoOutputReady && !_videoOutputReady) {
      return _checkSilentVoFailure(nowMs);
    }

    // 2. If playback isn't ready yet (iOS pre-start), keep initializing.
    if (!isPlaybackReady) {
      return const PlaybackStateUpdate();
    }

    // 3. No explicit positive start target (or already settled / cancelled):
    //    unlock history writes immediately once playback is ready.
    if (_seekStatus == CompensatorySeekStatus.notNeeded ||
        _seekStatus == CompensatorySeekStatus.landed ||
        _seekStatus == CompensatorySeekStatus.cancelledByUser) {
      _phase = PlaybackLifecyclePhase.ready;
      return const PlaybackStateUpdate();
    }

    // 4. Cancelled by lifecycle (e.g., screen lock / safe pause before target
    //    settled): do not issue a stale seek, and keep writes blocked until
    //    the user explicitly seeks or playback reaches the target.
    if (_seekStatus == CompensatorySeekStatus.cancelledByLifecycle) {
      final target = effectiveTargetSec;
      if (_durationSec > 0 &&
          _hasPositionAfterLoad &&
          !_isSignificantlyEarly(_positionSec, target)) {
        _seekStatus = CompensatorySeekStatus.landed;
        _phase = PlaybackLifecyclePhase.ready;
      }
      return const PlaybackStateUpdate();
    }

    // 5. Explicit positive start target: wait until duration and a post-load
    //    position are known before deciding whether Media(start:) landed.
    if (_durationSec <= 0 || !_hasPositionAfterLoad) {
      return const PlaybackStateUpdate();
    }

    final target = effectiveTargetSec;
    if (target <= 0) {
      _seekStatus = CompensatorySeekStatus.notNeeded;
      _phase = PlaybackLifecyclePhase.ready;
      return const PlaybackStateUpdate();
    }

    if (_seekStatus == CompensatorySeekStatus.pending) {
      if (!requireVideoOutputReady) {
        _seekStatus = CompensatorySeekStatus.landed;
        _phase = PlaybackLifecyclePhase.ready;
        return const PlaybackStateUpdate();
      }
      if (!_isSignificantlyEarly(_positionSec, target)) {
        _watchInitialSurface = _positionSec < target + 1;
        // Normal Media(start:) startup landed cleanly — no extra seek needed!
        _seekStatus = CompensatorySeekStatus.landed;
        _phase = PlaybackLifecyclePhase.ready;
        return const PlaybackStateUpdate();
      }
      // Video is ready, yet position is significantly earlier than target:
      // issue exactly ONE compensatory seek and hold history writes until it lands.
      _seekStatus = CompensatorySeekStatus.issued;
      _issuedSeekTargetSec = target;
      _phase = PlaybackLifecyclePhase.awaitingCompensatorySeek;
      return PlaybackStateUpdate(seekTargetSec: target);
    }

    if (_seekStatus == CompensatorySeekStatus.issued) {
      final expected = _issuedSeekTargetSec ?? target;
      if (!_isSignificantlyEarly(_positionSec, expected)) {
        _seekStatus = CompensatorySeekStatus.landed;
        _issuedSeekTargetSec = null;
        _phase = PlaybackLifecyclePhase.ready;
      }
      return const PlaybackStateUpdate();
    }

    return const PlaybackStateUpdate();
  }

  PlaybackStateUpdate _checkSilentVoFailure(int? nowMs) {
    if (nowMs == null) return const PlaybackStateUpdate();
    if (!_playing || _buffering || _durationSec <= 0) {
      _unreadyAdvanceAnchorSec = null;
      _unreadyAdvanceStartMs = null;
      return const PlaybackStateUpdate();
    }
    if (_unreadyAdvanceAnchorSec == null || _unreadyAdvanceStartMs == null) {
      _unreadyAdvanceAnchorSec = _positionSec;
      _unreadyAdvanceStartMs = nowMs;
      return const PlaybackStateUpdate();
    }
    if (_positionSec < _unreadyAdvanceAnchorSec!) {
      _unreadyAdvanceAnchorSec = _positionSec;
      _unreadyAdvanceStartMs = nowMs;
      return const PlaybackStateUpdate();
    }
    final advancedSec = _positionSec - _unreadyAdvanceAnchorSec!;
    if (advancedSec < 0.25) {
      _unreadyAdvanceStartMs = nowMs;
      return const PlaybackStateUpdate();
    }
    final wallElapsedMs = nowMs - _unreadyAdvanceStartMs!;
    if (_hasObservedVoNotReady &&
        advancedSec >= voFailureMinAdvanceSec &&
        wallElapsedMs >= voFailureMinWallMs) {
      return _enterFailure(
        sanitizePlaybackError('', videoOutputFailed: true),
      );
    }
    return const PlaybackStateUpdate();
  }

  PlaybackStateUpdate _enterFailure(String message) {
    _phase = PlaybackLifecyclePhase.failed;
    _failureMessage = message;
    if (_seekStatus == CompensatorySeekStatus.pending ||
        _seekStatus == CompensatorySeekStatus.issued) {
      _seekStatus = CompensatorySeekStatus.cancelledByLifecycle;
    }
    _issuedSeekTargetSec = null;
    _unreadyAdvanceAnchorSec = null;
    _unreadyAdvanceStartMs = null;
    return PlaybackStateUpdate(
      failureMessage: message,
      shouldStopPlayback: true,
    );
  }
}

enum PlaybackExitReason {
  finalSaveCompleted,
  finalSaveFailed,
  noFinalSaveNeeded,
  handedOffToFloat,
}

class PlaybackExitOutcome {
  const PlaybackExitOutcome({
    required this.reason,
    this.anyProgressSaved = false,
    this.didMutateServer = false,
    this.finalSnapshot,
  });

  final PlaybackExitReason reason;
  final bool anyProgressSaved;
  final bool didMutateServer;
  final PlaybackProgressSnapshot? finalSnapshot;

  bool get shouldRefreshDetail =>
      reason == PlaybackExitReason.finalSaveCompleted ||
      reason == PlaybackExitReason.finalSaveFailed ||
      anyProgressSaved ||
      didMutateServer;
}

/// Event-driven exit synchronization handle shared between `DetailPage` and
/// `AveraPlayerPage`. Allows instant Back navigation while ensuring `DetailPage`
/// reads fresh progress strictly after the final history upload settles (with
/// zero fixed delays).
class PlaybackExitSync {
  final Completer<PlaybackExitOutcome> _completer =
      Completer<PlaybackExitOutcome>();

  bool _settled = false;
  bool get isSettled => _settled;

  Future<PlaybackExitOutcome> waitForSettlement() => _completer.future;

  void complete(PlaybackExitOutcome outcome) {
    if (_settled) return;
    _settled = true;
    _completer.complete(outcome);
  }

  void attachFinalSave({
    required Future<bool> saveFuture,
    required bool anyProgressSavedBeforeExit,
    required bool didMutateServerBeforeExit,
    PlaybackProgressSnapshot? finalSnapshot,
  }) {
    if (_settled) return;
    saveFuture.then(
      (ok) {
        complete(
          PlaybackExitOutcome(
            reason: ok
                ? PlaybackExitReason.finalSaveCompleted
                : PlaybackExitReason.finalSaveFailed,
            anyProgressSaved: anyProgressSavedBeforeExit || ok,
            didMutateServer: didMutateServerBeforeExit || ok,
            finalSnapshot: ok ? finalSnapshot : null,
          ),
        );
      },
      onError: (_) {
        complete(
          PlaybackExitOutcome(
            reason: PlaybackExitReason.finalSaveFailed,
            anyProgressSaved: anyProgressSavedBeforeExit,
            didMutateServer: didMutateServerBeforeExit,
          ),
        );
      },
    );
  }
}
