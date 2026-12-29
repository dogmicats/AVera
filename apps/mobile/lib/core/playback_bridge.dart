import 'dart:async';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';

/// Platform bridge to Android MainActivity.kt / iOS AppDelegate.swift for:
/// - Screen lock / screen-off detection (stops playback immediately per DESIGN_CLIENTS_PARITY §4.4)
/// - System Picture-in-Picture (PiP) auto-arm & manual enter
/// - Wi-Fi detection for offline download guard
class PlaybackPlatformBridge {
  PlaybackPlatformBridge._() {
    _channel.setMethodCallHandler(_handleNativeCall);
  }

  static final PlaybackPlatformBridge instance = PlaybackPlatformBridge._();
  static const _channel = MethodChannel('io.github.dogmicats.avera/playback');

  final StreamController<void> _screenOffCtrl = StreamController<void>.broadcast();
  Stream<void> get onScreenOff => _screenOffCtrl.stream;

  Future<dynamic> _handleNativeCall(MethodCall call) async {
    if (call.method == 'onScreenOff') {
      _screenOffCtrl.add(null);
    }
    return null;
  }

  Future<bool> isScreenOff() async {
    try {
      final res = await _channel.invokeMethod<bool>('isScreenOff');
      return res ?? false;
    } catch (_) {
      return false;
    }
  }

  Future<bool> isOnWifi() async {
    try {
      final res = await _channel.invokeMethod<bool>('isOnWifi');
      return res ?? false;
    } catch (_) {
      return false;
    }
  }

  Future<bool> isPipSupported() async {
    try {
      return await _channel.invokeMethod<bool>('isPipSupported') ?? false;
    } catch (_) {
      return false;
    }
  }

  Future<bool> setAutoPip(bool enabled) async {
    try {
      final res = await _channel.invokeMethod<bool>('setAutoPip', {'enabled': enabled});
      return res ?? false;
    } catch (_) {
      return false;
    }
  }

  Future<bool> enterPip() async {
    try {
      final res = await _channel.invokeMethod<bool>('enterPip');
      return res ?? false;
    } catch (_) {
      return false;
    }
  }
}

/// Frozen `media_kit(libmpv)` parameters (DESIGN_ENGINEERING_GOVERNANCE §5.3 & frozen_manifest.json).
class FrozenMpvConfig {
  static const String hwdec = 'auto-safe';
  static const double pauseWait = 1.0;
  static const int readaheadSecs = 20;
  static const int maxBytesMiB = 64;
  static const int backBytesMiB = 32;
  static const String hrSeek = 'no';
  static const String streamBufferSize = '4MiB';
  static const int probeSizeBytes = 262144; // 256 KB fast start

  /// Apply frozen libmpv properties onto a [Player] instance safely.
  static Future<void> applyTo(Player player) async {
    final platform = player.platform;
    if (platform is NativePlayer) {
      Future<void> setProp(String k, String v) async {
        try {
          await platform.setProperty(k, v);
        } catch (_) {}
      }

      await setProp('hwdec', hwdec);
      await setProp('keep-open', 'yes');
      await setProp('keepaspect', 'yes');
      await setProp('cache', 'yes');
      await setProp('stream-buffer-size', streamBufferSize);
      await setProp('demuxer-max-bytes', '${maxBytesMiB}MiB');
      await setProp('demuxer-max-back-bytes', '${backBytesMiB}MiB');
      await setProp('demuxer-lavf-probesize', '$probeSizeBytes');
      await setProp('demuxer-lavf-analyzeduration', '0.4');
      await setProp('cache-pause-initial', 'no');
      await setProp('demuxer-readahead-secs', '$readaheadSecs');
      await setProp('cache-pause', 'yes');
      await setProp('cache-pause-wait', '$pauseWait');
      await setProp('demuxer-seekable-cache', 'yes');
      await setProp('hr-seek', hrSeek);
    }
  }
}

/// Global In-App Floating Mini-Player Controller (DESIGN_CLIENTS_PARITY §4.4).
///
/// Product contract:
/// - ONLY opened when user explicitly clicks the Float button inside the player.
/// - Exiting DetailPage NEVER auto-opens a floating window.
/// - Outer Stack MUST pass touches through to underlying scrollable lists.
class FloatPlayerController extends ChangeNotifier {
  Player? _player;
  VideoController? _videoController;
  String canonicalKey = '';
  String title = '';
  String number = '';
  String streamUrl = '';
  String fileKey = '';
  int? itemId;
  bool _active = false;
  Offset offset = const Offset(16, 110);

  bool get isActive => _active && _player != null && _videoController != null;
  Player? get player => _player;
  VideoController? get videoController => _videoController;

  void attach({
    required Player player,
    required VideoController videoController,
    required String canonicalKey,
    required String number,
    required String title,
    required String streamUrl,
    required String fileKey,
    required int? itemId,
  }) {
    if (_player != null && _player != player) {
      try {
        _player!.dispose();
      } catch (_) {}
    }
    _player = player;
    _videoController = videoController;
    this.canonicalKey = canonicalKey;
    this.number = number;
    this.title = title;
    this.streamUrl = streamUrl;
    this.fileKey = fileKey;
    this.itemId = itemId;
    _active = true;
    notifyListeners();
  }

  void moveBy(Offset delta, Size screenSize) {
    final nx = (offset.dx + delta.dx).clamp(8.0, (screenSize.width - 216).clamp(8.0, 1000.0));
    final ny = (offset.dy + delta.dy).clamp(56.0, (screenSize.height - 200).clamp(56.0, 2000.0));
    offset = Offset(nx, ny);
    notifyListeners();
  }

  /// Hand ownership back to fullscreen player without disposing.
  ({Player player, VideoController controller})? detachForExpand() {
    if (_player == null || _videoController == null) return null;
    final res = (player: _player!, controller: _videoController!);
    _player = null;
    _videoController = null;
    _active = false;
    notifyListeners();
    return res;
  }

  void closeAndDispose() {
    final p = _player;
    _player = null;
    _videoController = null;
    _active = false;
    canonicalKey = '';
    title = number = streamUrl = fileKey = '';
    itemId = null;
    notifyListeners();
    if (p != null) {
      try {
        p.stop();
        p.dispose();
      } catch (_) {}
    }
  }
}
