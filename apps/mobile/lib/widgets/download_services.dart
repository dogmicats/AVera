import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';
import 'dart:ui' as ui;
import 'package:flutter/scheduler.dart' show SchedulerPhase;
import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'download_arrivals.dart';
import 'download_connect.dart';
import 'folder_rules.dart';

AveraPalette _servicesPaletteOf(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<AveraThemeScope>()?.notifier?.palette ??
    AveraTokens.paletteOf(AveraTokens.defaultThemeKey);

const _kPollInterval = Duration(seconds: 3);
const _kMinTtlSec = 1, _kMaxTtlSec = 300;
const _kMaxQrBytes = 384 * 1024;
const _kPngHeader = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];
final _kSafePngDataUrlRe = RegExp(r'^data:image/png;base64,[A-Za-z0-9+/=\s]+$');

const _kExpiredMsg = '本次登录二维码已过期并已清除。系统不会自动续期，请手动点击「扫码登录」重新获取。';
const _kMismatchMsg = '扫码账号与该服务原绑定账号不一致，已拦截本次授权以防目录与任务错乱。请换回原账号后重新扫码。';

int? _optNonNegInt(Object? raw) =>
    raw is int ? (raw >= 0 ? raw : null) : (raw is num && raw.isFinite && raw >= 0 ? raw.toInt() : null);

int _clampTtlSec(Object? raw) {
  final sec = raw is num && raw.isFinite ? raw.floor() : 0;
  return sec <= 0 ? 0 : sec.clamp(_kMinTtlSec, _kMaxTtlSec);
}

Uint8List? _decodeSafePngDataUrl(Object? raw) {
  if (raw is! String) return null;
  final trimmed = raw.trim();
  if (trimmed.isEmpty || !_kSafePngDataUrlRe.hasMatch(trimmed)) return null;
  final comma = trimmed.indexOf(',');
  if (comma < 0 || comma + 1 >= trimmed.length) return null;
  final payload = trimmed.substring(comma + 1).replaceAll(RegExp(r'\s+'), '');
  if (payload.isEmpty || payload.length > (_kMaxQrBytes * 4 ~/ 3) + 16) return null;
  try {
    final bytes = base64Decode(payload);
    if (bytes.length < _kPngHeader.length || bytes.length > _kMaxQrBytes) return null;
    for (var i = 0; i < _kPngHeader.length; i++) {
      if (bytes[i] != _kPngHeader[i]) return null;
    }
    if (bytes.length < 33) return null;
    final data = ByteData.sublistView(bytes);
    if (data.getUint32(8) != 13 || data.getUint32(12) != 0x49484452) return null;
    final w = data.getUint32(16), h = data.getUint32(20);
    if (w < 16 || h < 16 || w > 1200 || h > 1200) return null;
    return bytes;
  } catch (_) {
    return null;
  }
}

String _formatBytes(int? bytes) {
  if (bytes == null || bytes < 0) return '未获取';
  if (bytes == 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  var value = bytes.toDouble();
  var idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx++;
  }
  return '${(value >= 100 || idx == 0) ? value.toStringAsFixed(0) : value.toStringAsFixed(1)} ${units[idx]}';
}

String _providerPath(String id) => '/api/v1/downloads/providers/${Uri.encodeComponent(id)}';

class DownloadDestinationInfo {
  const DownloadDestinationInfo({
    required this.key,
    required this.label,
    required this.name,
    this.description = '',
    this.custom = false,
    this.waitingCount = 0,
    this.waitingRevision = '',
  });
  final String key, label, name, description, waitingRevision;
  final bool custom;
  final int waitingCount;
  bool get hasBound => name.isNotEmpty;
  String get displayLabel => label.isNotEmpty ? label : key;

  static DownloadDestinationInfo? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final key = '${raw['key'] ?? ''}'.trim();
    if (key.isEmpty) return null;
    return DownloadDestinationInfo(
      key: key,
      label: '${raw['label'] ?? ''}'.trim(),
      name: '${raw['name'] ?? ''}'.trim(),
      description: '${raw['description'] ?? ''}'.trim(),
      custom: raw['custom'] == true,
      waitingCount: _optNonNegInt(raw['waiting_count']) ?? 0,
      waitingRevision: '${raw['waiting_revision'] ?? ''}'.trim(),
    );
  }
}

class DownloadProviderInfo {
  const DownloadProviderInfo({
    required this.id,
    required this.name,
    required this.state,
    required this.authorization,
    required this.accountLabel,
    this.connectionChecked,
    this.quotaTotal,
    this.quotaLeft,
    this.freeBytes,
    this.destinations = const [],
    this.placeRules = false,
    this.inboxMapping = false,
    this.accountSetup,
  });

  final String id, name, state, authorization, accountLabel;
  final bool? connectionChecked;
  final int? quotaTotal, quotaLeft, freeBytes;
  final List<DownloadDestinationInfo> destinations;
  final bool placeRules;
  final bool inboxMapping;
  final DownloadAccountSetup? accountSetup;

  String get normalizedState => state.trim().toLowerCase();
  bool get isExternal => authorization == 'external';
  bool get isAccount => authorization == 'account';
  bool get canConnectAccount => isAccount && accountSetup != null && !isUnavailable;
  bool get isUnavailable => normalizedState == 'unavailable';
  bool get isWaitingLogin => normalizedState == 'waiting_login';
  bool get isWaitingDestination =>
      normalizedState == 'waiting_destination' || destinations.any((d) => !d.custom && !d.hasBound);
  bool get canManagePlaceRules =>
      placeRules &&
      (normalizedState == 'ready' ||
          normalizedState == 'waiting_quota' ||
          normalizedState == 'waiting_space');
  bool get needsAttention =>
      isWaitingLogin || isWaitingDestination || normalizedState == 'waiting_quota' ||
      normalizedState == 'waiting_space' || isUnavailable || connectionChecked == false;

  DownloadProviderInfo copyWithDestinations(List<DownloadDestinationInfo> next) =>
      DownloadProviderInfo(
        id: id,
        name: name,
        state: state,
        authorization: authorization,
        accountLabel: accountLabel,
        connectionChecked: connectionChecked,
        quotaTotal: quotaTotal,
        quotaLeft: quotaLeft,
        freeBytes: freeBytes,
        destinations: List<DownloadDestinationInfo>.unmodifiable(next),
        placeRules: placeRules,
        inboxMapping: inboxMapping,
        accountSetup: accountSetup,
      );

  String get displayName {
    final tid = id.trim(), tname = name.trim();
    if (tname.isNotEmpty && tname.toLowerCase() != tid.toLowerCase()) return tname;
    return switch (tid.toLowerCase()) {
      'pending' => '原选择（等资源）',
      'bridge' => '旧工具',
      _ => tname.isNotEmpty ? tname : tid,
    };
  }

  static DownloadProviderInfo? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = '${raw['id'] ?? ''}'.trim();
    if (id.isEmpty) return null;
    final auth = '${raw['authorization'] ?? ''}'.trim().toLowerCase();
    final normalizedAuth = auth == 'external'
        ? 'external'
        : (auth == 'qr' ? 'qr' : (auth == 'account' ? 'account' : ''));
    final dests = <DownloadDestinationInfo>[];
    if (raw['destinations'] is List) {
      for (final item in raw['destinations'] as List) {
        final d = DownloadDestinationInfo.fromJson(item);
        if (d != null) dests.add(d);
      }
    }
    return DownloadProviderInfo(
      id: id,
      name: '${raw['name'] ?? ''}'.trim(),
      state: '${raw['state'] ?? ''}'.trim(),
      authorization: normalizedAuth,
      accountLabel: '${raw['account_label'] ?? ''}'.trim(),
      connectionChecked: raw['connection_checked'] is bool ? raw['connection_checked'] as bool : null,
      quotaTotal: _optNonNegInt(raw['quota_total']),
      quotaLeft: _optNonNegInt(raw['quota_left']),
      freeBytes: _optNonNegInt(raw['free_bytes']),
      destinations: List<DownloadDestinationInfo>.unmodifiable(dests),
      placeRules: raw['place_rules'] == true,
      inboxMapping: raw['inbox_mapping'] == true,
      accountSetup: normalizedAuth == 'account'
          ? DownloadAccountSetup.fromJson(raw['account_setup'])
          : null,
    );
  }
}

List<DownloadProviderInfo> parseDownloadProviders(Object? raw) {
  if (raw is! List) return const [];
  final out = <DownloadProviderInfo>[];
  final seen = <String>{};
  for (final item in raw) {
    final p = DownloadProviderInfo.fromJson(item);
    if (p != null && seen.add(p.id)) out.add(p);
  }
  return List<DownloadProviderInfo>.unmodifiable(out);
}

enum _Tone { neutral, gold, danger }

({String label, String hint, _Tone tone}) _stateMetaOf(DownloadProviderInfo p) {
  if (p.isExternal && p.isWaitingLogin) {
    return p.connectionChecked == true
        ? (label: '待授权', hint: '请在接收工具中完成本人授权，再点「检查连接」。', tone: _Tone.gold)
        : (label: '待检查连接', hint: '工具可能已经配好。先点「检查连接」，连接后再选云端目录。', tone: _Tone.gold);
  }
  if (p.isAccount && p.isWaitingLogin) {
    return (
      label: '待连接',
      hint: '请由管理员点击「连接账号」完成本人连接，连接后再手动选择保存目录。',
      tone: _Tone.gold,
    );
  }
  return switch (p.normalizedState) {
    'ready' => (label: '已就绪', hint: '', tone: _Tone.neutral),
    'waiting_login' => (label: '待登录', hint: '请点击「扫码登录」完成授权。', tone: _Tone.gold),
    'waiting_destination' => (label: '待选目录', hint: '请在下方为对应用途点选具体文件夹。', tone: _Tone.gold),
    'waiting_quota' => (label: '配额不足', hint: '当前服务配额不足，恢复后可手动刷新状态。', tone: _Tone.gold),
    'waiting_space' => (label: '空间不足', hint: '可用存储空间不足，清理后可手动刷新状态。', tone: _Tone.gold),
    'unavailable' => (label: '暂不可用', hint: '当前服务暂未就绪，请等待恢复，不会自动改投其他服务。', tone: _Tone.danger),
    _ => (label: '状态待确认', hint: '', tone: _Tone.neutral),
  };
}

enum _LoginOutcome { success, mismatch, expired, cancelled, failed, scanned, pending, unknown }

_LoginOutcome _classifyLoginStatus(Map<String, dynamic> res) {
  final code = '${res['code'] ?? ''}'.trim().toLowerCase();
  final state = '${res['state'] ?? ''}'.trim().toLowerCase();
  if (code == 'account_mismatch' || state == 'account_mismatch') return _LoginOutcome.mismatch;
  const ok = {'completed', 'success', 'succeeded', 'authenticated', 'authorized', 'logged_in', 'ready', 'done', 'ok'};
  if (ok.contains(state)) return _LoginOutcome.success;
  if (state == 'expired' || state == 'timeout' || code == 'expired') return _LoginOutcome.expired;
  if (state == 'cancelled' || state == 'canceled' || state == 'rejected' || state == 'denied') {
    return _LoginOutcome.cancelled;
  }
  if (state == 'failed' || state == 'error') return _LoginOutcome.failed;
  if (state == 'scanned' || state == 'confirming' || state == 'confirmed_pending') return _LoginOutcome.scanned;
  const pending = {'pending', 'waiting', 'waiting_scan', 'qr_ready', 'qr', 'init', 'in_progress', 'checking', 'created', 'polling'};
  return pending.contains(state) ? _LoginOutcome.pending : _LoginOutcome.unknown;
}

class _RemoteFolder {
  const _RemoteFolder({required this.id, required this.name});
  final String id, name;

  static _RemoteFolder? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = '${raw['id'] ?? ''}'.trim();
    if (id.isEmpty || id == '0') return null;
    final name = '${raw['name'] ?? ''}'.trim();
    return _RemoteFolder(id: id, name: name.isEmpty ? id : name);
  }
}

class _ActiveQrSession {
  const _ActiveQrSession({
    required this.providerId,
    required this.loginId,
    required this.qrBytes,
    required this.expiresAtMs,
    required this.statusText,
  });

  final String providerId, loginId, statusText;
  final Uint8List qrBytes;
  final int expiresAtMs;

  _ActiveQrSession copyWith({int? expiresAtMs, String? statusText}) => _ActiveQrSession(
    providerId: providerId,
    loginId: loginId,
    qrBytes: qrBytes,
    expiresAtMs: expiresAtMs ?? this.expiresAtMs,
    statusText: statusText ?? this.statusText,
  );
}

class _ProviderFeedback {
  const _ProviderFeedback(this.providerId, this.tone, this.message);
  final String providerId, message;
  final _Tone tone;
}

class DownloadServicesPage extends StatefulWidget {
  const DownloadServicesPage({
    super.key,
    required this.initialProviders,
    required this.onChanged,
    this.initialInstallable = const [],
  });

  final List<DownloadProviderInfo> initialProviders;
  final ValueChanged<DownloadProviderInfo?> onChanged;
  final List<DownloadInstallableReceiver> initialInstallable;

  @override
  State<DownloadServicesPage> createState() => _DownloadServicesPageState();
}

class _DownloadServicesPageState extends State<DownloadServicesPage> with WidgetsBindingObserver {
  String _sessionKey = '';
  bool _appResumed = true;
  late List<DownloadProviderInfo> _providers;
  late List<DownloadInstallableReceiver> _installable;
  String? _enablingReceiverId;

  bool _actionLocked = false;
  String? _busyKind, _busyProviderId, _busyDestKey;

  int _loginSeq = 0, _folderSeq = 0, _actionSeq = 0;
  int _nowMs = DateTime.now().millisecondsSinceEpoch;
  Timer? _pollTimer, _countdownTimer;
  bool _pollInFlight = false;

  _ActiveQrSession? _qrSession;
  _ProviderFeedback? _feedback;
  VoidCallback? _dismissOverlay;

  @override
  void initState() {
    super.initState();
    _providers = List<DownloadProviderInfo>.from(widget.initialProviders);
    _installable = List<DownloadInstallableReceiver>.from(widget.initialInstallable);
    WidgetsBinding.instance.addObserver(this);
  }

  String _sessionKeyOf(AveraAppState app) {
    final authed = app.isLoggedIn && app.api.hasAuth;
    return '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${app.canDownload}|${authed ? 1 : 0}';
  }

  bool _sameSession(String captured) {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && app.api.hasAuth && _sessionKeyOf(app) == captured;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextKey = _sessionKeyOf(app);
    final authed = app.isLoggedIn && app.api.hasAuth;
    if (_sessionKey.isEmpty) {
      _sessionKey = nextKey;
      if (!authed) {
        _providers = const [];
        _installable = const [];
      }
      return;
    }
    if (nextKey != _sessionKey || !authed) {
      _sessionKey = nextKey;
      _actionSeq++;
      _clearTransient(clearFeedback: true, clearProviders: true);
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    final backgrounded =
        state == AppLifecycleState.inactive ||
        state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached;
    _appResumed = resumed;
    if (!resumed) _stopPolling();
    if (backgrounded) {
      _actionSeq++;
      _clearTransient(clearFeedback: true);
    }
  }

  @override
  void dispose() {
    _actionSeq++;
    _loginSeq++;
    _folderSeq++;
    _stopPolling();
    _stopCountdown();
    _qrSession = null;
    _dismissOverlay = null;
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _stopPolling() {
    _pollTimer?.cancel();
    _pollTimer = null;
    _pollInFlight = false;
  }

  void _stopCountdown() {
    _countdownTimer?.cancel();
    _countdownTimer = null;
  }

  void _clearTransient({bool clearFeedback = false, bool clearProviders = false}) {
    _stopPolling();
    _stopCountdown();
    _loginSeq++;
    _folderSeq++;
    final dismiss = _dismissOverlay;
    _dismissOverlay = null;
    if (dismiss != null) {
      if (WidgetsBinding.instance.schedulerPhase == SchedulerPhase.persistentCallbacks) {
        WidgetsBinding.instance.addPostFrameCallback((_) => dismiss());
      } else {
        dismiss();
      }
    }
    _actionLocked = false;
    _busyKind = _busyProviderId = _busyDestKey = null;
    _enablingReceiverId = null;
    if (mounted) {
      setState(() {
        _qrSession = null;
        if (clearFeedback) _feedback = null;
        if (clearProviders) {
          _providers = const [];
          _installable = const [];
        }
      });
    } else {
      _qrSession = null;
      if (clearFeedback) _feedback = null;
      if (clearProviders) {
        _providers = const [];
        _installable = const [];
      }
    }
  }

  void _endQrWithFeedback(String providerId, _Tone tone, String msg, {int? nowMs}) {
    _loginSeq++;
    _stopPolling();
    _stopCountdown();
    if (!mounted) {
      _qrSession = null;
      return;
    }
    setState(() {
      if (nowMs != null) _nowMs = nowMs;
      _qrSession = null;
      _feedback = _ProviderFeedback(providerId, tone, msg);
    });
  }

  void _startCountdown() {
    _stopCountdown();
    _countdownTimer = Timer.periodic(const Duration(seconds: 1), (_) {
      final session = _qrSession;
      if (!mounted || session == null) {
        _stopCountdown();
        return;
      }
      if (!_appResumed || !_sameSession(_sessionKey)) {
        _clearTransient(clearFeedback: true);
        return;
      }
      final now = DateTime.now().millisecondsSinceEpoch;
      if (now >= session.expiresAtMs) {
        _endQrWithFeedback(session.providerId, _Tone.gold, _kExpiredMsg, nowMs: now);
      } else {
        setState(() => _nowMs = now);
      }
    });
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)..hideCurrentSnackBar()..showSnackBar(SnackBar(content: Text(msg)));
  }

  void _applyProviderUpdate(DownloadProviderInfo? updated) {
    if (updated != null) {
      final idx = _providers.indexWhere((p) => p.id == updated.id);
      if (idx >= 0) {
        final next = List<DownloadProviderInfo>.from(_providers);
        next[idx] = updated;
        setState(() => _providers = next);
      }
    }
    widget.onChanged(updated);
  }

  void _setBusy(String? kind, {String? providerId, String? destKey}) {
    _actionLocked = kind != null;
    void assign() {
      _busyKind = kind;
      _busyProviderId = providerId;
      _busyDestKey = destKey;
    }
    mounted ? setState(assign) : assign();
  }

  Future<void> _refreshProvider(
    DownloadProviderInfo provider, {
    String? customSuccessFeedback,
    bool showToast = true,
  }) async {
    if (_actionLocked || !_sameSession(_sessionKey)) return;
    final app = AveraAppScope.of(context);
    final captured = _sessionKey;
    final seq = ++_actionSeq;
    _setBusy('refresh', providerId: provider.id);
    try {
      final res = await app.api.postJson(
        '${_providerPath(provider.id)}/status',
        body: const <String, dynamic>{},
      );
      if (!mounted || seq != _actionSeq || !_sameSession(captured) || !_appResumed) return;
      final updated = DownloadProviderInfo.fromJson(res);
      if (updated == null || updated.id != provider.id) throw const FormatException();
      _applyProviderUpdate(updated);
      if (customSuccessFeedback != null) {
        setState(() => _feedback = _ProviderFeedback(provider.id, _Tone.neutral, customSuccessFeedback));
      }
      if (showToast) _toast('${provider.displayName} 状态已更新');
    } catch (_) {
      if (!mounted || seq != _actionSeq || !_sameSession(captured)) return;
      if (customSuccessFeedback != null) {
        setState(() => _feedback = _ProviderFeedback(provider.id, _Tone.neutral, '登录已完成，但同步状态未成功，请手动点击「刷新状态」。'));
      } else if (showToast) {
        _toast('刷新 ${provider.displayName} 状态失败，请稍后重试');
      }
    } finally {
      if (seq == _actionSeq) _setBusy(null);
    }
  }

  Future<void> _startLogin(DownloadProviderInfo provider) async {
    // Hard guard: never invoke login or poll for external-auth, account-auth, or unavailable providers.
    if (provider.isExternal || provider.isAccount || provider.isUnavailable) return;
    if (_actionLocked || !_sameSession(_sessionKey) || !_appResumed) return;

    final app = AveraAppScope.of(context);
    final captured = _sessionKey;
    _stopPolling();
    _stopCountdown();
    final seq = ++_loginSeq;
    final actSeq = ++_actionSeq;
    setState(() {
      _qrSession = null;
      _feedback = null;
    });
    _setBusy('login', providerId: provider.id);

    try {
      final res = await app.api.postJson(
        '${_providerPath(provider.id)}/login',
        body: const <String, dynamic>{},
      );
      if (!mounted || seq != _loginSeq || !_sameSession(captured) || !_appResumed) return;

      final outcome = _classifyLoginStatus(res);
      if (outcome == _LoginOutcome.mismatch) {
        setState(() => _feedback = _ProviderFeedback(provider.id, _Tone.danger, _kMismatchMsg));
        _toast('扫码账号与原绑定账号不一致');
        return;
      }
      if (outcome == _LoginOutcome.expired) {
        setState(() => _feedback = _ProviderFeedback(provider.id, _Tone.gold, _kExpiredMsg));
        return;
      }
      if (outcome == _LoginOutcome.success) {
        _setBusy(null);
        _toast('${provider.displayName} 已登录');
        await _refreshProvider(provider, customSuccessFeedback: '当前服务已处于登录状态。', showToast: false);
        return;
      }
      if (outcome == _LoginOutcome.failed || outcome == _LoginOutcome.cancelled) {
        setState(() => _feedback = _ProviderFeedback(provider.id, _Tone.danger, '当前无法发起扫码登录，请稍后手动重试。'));
        return;
      }

      final qrBytes = _decodeSafePngDataUrl(res['qr_data_url']);
      final loginId = '${res['login_id'] ?? ''}'.trim();
      if (qrBytes == null || loginId.isEmpty) {
        setState(() => _feedback = _ProviderFeedback(provider.id, _Tone.danger, '未收到有效的二维码图片，已取消本次登录。'));
        return;
      }

      final now = DateTime.now().millisecondsSinceEpoch;
      final expiresAtMs = now + _clampTtlSec(res['expires_in']) * 1000;
      setState(() {
        _nowMs = now;
        _qrSession = _ActiveQrSession(
          providerId: provider.id,
          loginId: loginId,
          qrBytes: qrBytes,
          expiresAtMs: expiresAtMs,
          statusText: '请使用对应客户端扫描二维码',
        );
      });
      _startCountdown();
      _scheduleNextPoll(provider, loginId, expiresAtMs, seq, captured);
    } catch (_) {
      if (!mounted || seq != _loginSeq || !_sameSession(captured)) return;
      setState(() => _feedback = _ProviderFeedback(provider.id, _Tone.danger, '发起 ${provider.displayName} 扫码登录失败，请稍后重试。'));
    } finally {
      if (actSeq == _actionSeq && _actionLocked) _setBusy(null);
    }
  }

  void _scheduleNextPoll(
    DownloadProviderInfo provider,
    String loginId,
    int expiresAtMs,
    int seq,
    String capturedSession,
  ) {
    if (provider.isExternal || provider.isAccount) return;
    _stopPolling();
    if (expiresAtMs - DateTime.now().millisecondsSinceEpoch <= 500) {
      if (mounted && seq == _loginSeq) _endQrWithFeedback(provider.id, _Tone.gold, _kExpiredMsg);
      return;
    }

    _pollTimer = Timer(_kPollInterval, () async {
      _pollTimer = null;
      if (!mounted || seq != _loginSeq) return;
      if (!_sameSession(capturedSession) || !_appResumed) {
        _clearTransient(clearFeedback: true);
        return;
      }
      if (DateTime.now().millisecondsSinceEpoch >= expiresAtMs) {
        _endQrWithFeedback(provider.id, _Tone.gold, _kExpiredMsg);
        return;
      }
      if (_pollInFlight) return;

      _pollInFlight = true;
      try {
        final app = AveraAppScope.of(context);
        final res = await app.api.postJson(
          '${_providerPath(provider.id)}/login/poll',
          body: <String, dynamic>{'login_id': loginId},
        );
        _pollInFlight = false;
        if (!mounted || seq != _loginSeq) return;
        if (!_sameSession(capturedSession) || !_appResumed) {
          _clearTransient(clearFeedback: true);
          return;
        }

        final outcome = _classifyLoginStatus(res);
        if (outcome == _LoginOutcome.success) {
          _endQrWithFeedback(provider.id, _Tone.neutral, '登录已完成，正在同步状态。');
          _toast('服务登录成功');
          if (_actionLocked) {
            setState(() => _feedback = _ProviderFeedback(provider.id, _Tone.neutral, '登录已完成，请点击「刷新状态」更新账号与配额。'));
            widget.onChanged(null);
          } else {
            unawaited(_refreshProvider(provider, customSuccessFeedback: '登录已完成，服务状态已更新。', showToast: false));
          }
          return;
        }
        if (outcome == _LoginOutcome.mismatch) {
          _endQrWithFeedback(provider.id, _Tone.danger, _kMismatchMsg);
          _toast('扫码账号与原绑定账号不一致');
          return;
        }
        if (outcome == _LoginOutcome.expired) {
          _endQrWithFeedback(provider.id, _Tone.gold, _kExpiredMsg);
          return;
        }
        if (outcome == _LoginOutcome.cancelled || outcome == _LoginOutcome.failed || outcome == _LoginOutcome.unknown) {
          _endQrWithFeedback(
            provider.id,
            _Tone.danger,
            outcome == _LoginOutcome.cancelled ? '扫码已在客户端取消，本次登录已终止。' : '扫码登录未完成，已停止检查，请手动重新扫码。',
          );
          return;
        }

        final rawExp = res['expires_in'];
        final nowMs = DateTime.now().millisecondsSinceEpoch;
        final candidate = (rawExp is num && rawExp.isFinite && rawExp > 0)
            ? nowMs + _clampTtlSec(rawExp) * 1000
            : expiresAtMs;
        final nextDeadline = candidate < expiresAtMs ? candidate : expiresAtMs;
        if (nowMs >= nextDeadline) {
          _endQrWithFeedback(provider.id, _Tone.gold, _kExpiredMsg);
          return;
        }

        final cur = _qrSession;
        if (cur != null && cur.loginId == loginId && cur.providerId == provider.id) {
          setState(() {
            _qrSession = cur.copyWith(
              expiresAtMs: nextDeadline,
              statusText: outcome == _LoginOutcome.scanned ? '已扫码，请在客户端确认授权' : '请使用对应客户端扫描二维码',
            );
          });
        }
        _scheduleNextPoll(provider, loginId, nextDeadline, seq, capturedSession);
      } catch (_) {
        _pollInFlight = false;
        if (!mounted || seq != _loginSeq) return;
        if (!_sameSession(capturedSession) || !_appResumed) {
          _clearTransient(clearFeedback: true);
          return;
        }
        _endQrWithFeedback(provider.id, _Tone.danger, '检查扫码状态失败，已停止轮询并清除二维码，请手动重新扫码。');
      }
    });
  }

  void _closeQr() {
    _stopPolling();
    _stopCountdown();
    _loginSeq++;
    setState(() => _qrSession = null);
  }

  Future<void> _reloadFromDownloads(String captured) async {
    if (!mounted || !_sameSession(captured) || !_appResumed) return;
    final app = AveraAppScope.of(context);
    try {
      final data = await app.api.getJson(
        '/api/v1/downloads',
        query: const {'tab': 'active', 'offset': '0', 'limit': '1'},
      );
      if (!mounted || !_sameSession(captured) || !_appResumed) return;
      final nextProviders = parseDownloadProviders(data['providers']);
      final nextInstallable = parseInstallableReceivers(data['installable']);
      setState(() {
        _providers = nextProviders;
        _installable = nextInstallable;
      });
    } catch (_) {
      // Keep current list on transient reload failure; parent refreshes on return.
    }
  }

  Future<void> _enableReceiver(DownloadInstallableReceiver receiver) async {
    final app = AveraAppScope.of(context);
    if (!app.isAdmin ||
        _actionLocked ||
        _enablingReceiverId != null ||
        !_sameSession(_sessionKey) ||
        !_appResumed) {
      return;
    }
    final captured = _sessionKey;
    final seq = ++_actionSeq;
    try {
      final outcome = await confirmAndEnableReceiver(
        context: context,
        receiver: receiver,
        beforeSend: () {
          if (!mounted || seq != _actionSeq || !_appResumed || !_sameSession(captured)) return false;
          _enablingReceiverId = receiver.id;
          _setBusy('enable', providerId: receiver.id);
          return true;
        },
      );
      if (!mounted || seq != _actionSeq || !_sameSession(captured)) return;
      if (outcome.enabled) {
        widget.onChanged(null);
        await _reloadFromDownloads(captured);
        if (!mounted || seq != _actionSeq || !_sameSession(captured)) return;
        _toast('已启用「${receiver.displayName}」，每位管理员需单独连接并手动选目录');
      } else if (outcome.error != null) {
        _toast(outcome.error!);
      }
    } finally {
      if (seq == _actionSeq) {
        _enablingReceiverId = null;
        _setBusy(null);
      }
    }
  }

  Future<void> _openAccountConnect(DownloadProviderInfo provider) async {
    final app = AveraAppScope.of(context);
    if (!app.isAdmin ||
        !provider.canConnectAccount ||
        _actionLocked ||
        !_sameSession(_sessionKey) ||
        !_appResumed) {
      return;
    }
    final captured = _sessionKey;
    final result = await Navigator.of(context).push<DownloadConnectResult>(
      MaterialPageRoute<DownloadConnectResult>(
        builder: (_) => DownloadConnectPage(provider: provider),
      ),
    );
    if (result == null || !result.connected || !mounted || !_sameSession(captured)) {
      return;
    }
    final updated = result.provider;
    if (updated != null && updated.id == provider.id) {
      _applyProviderUpdate(updated);
    } else {
      widget.onChanged(null);
    }
    await _reloadFromDownloads(captured);
    if (!mounted || !_sameSession(captured)) return;
    setState(() {
      _feedback = _ProviderFeedback(
        provider.id,
        _Tone.neutral,
        '账号已连接，请在下方手动选择保存目录；已收藏的链接不会自动发送。',
      );
    });
    _toast('${provider.displayName} 已连接，请手动选择保存目录');
  }

  Future<void> _openInboxMapping(DownloadProviderInfo provider) async {
    final app = AveraAppScope.of(context);
    if (!app.isAdmin || !provider.inboxMapping || _actionLocked || !_sameSession(_sessionKey) || !_appResumed) {
      return;
    }
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => ProviderInboxMappingPage(provider: provider),
      ),
    );
  }

  Future<void> _openFolderRules(DownloadProviderInfo provider) async {
    if (!provider.canManagePlaceRules || _actionLocked || !_sameSession(_sessionKey) || !_appResumed) {
      return;
    }
    final captured = _sessionKey;
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => FolderRulesPage(
          provider: provider,
          onDestinationsChanged: (nextDests) {
            if (!mounted || !_sameSession(captured)) return;
            final idx = _providers.indexWhere((p) => p.id == provider.id);
            if (idx >= 0) {
              _applyProviderUpdate(_providers[idx].copyWithDestinations(nextDests));
            }
          },
        ),
      ),
    );
  }

  Future<void> _openFolderPicker(DownloadProviderInfo provider, DownloadDestinationInfo dest) async {
    if (dest.custom || _actionLocked || provider.isUnavailable || provider.isWaitingLogin || !_sameSession(_sessionKey) || !_appResumed) {
      return;
    }

    final captured = _sessionKey;
    final openWaitingCount = dest.waitingCount;
    final openWaitingRevision = dest.waitingRevision.trim();
    final stack = <_RemoteFolder>[];
    var items = <_RemoteFolder>[];
    _RemoteFolder? selected;
    var loading = true, saving = false, sheetClosed = false;
    String? error;
    StateSetter? sheetSetState;
    BuildContext? confirmDialogCtx;

    void updateSheet(VoidCallback fn) {
      if (sheetClosed) return;
      sheetSetState != null ? sheetSetState!(fn) : fn();
    }

    Future<void> loadLevel(String parentId, List<_RemoteFolder> nextStack) async {
      final seq = ++_folderSeq;
      updateSheet(() {
        stack..clear()..addAll(nextStack);
        items = const [];
        selected = null;
        loading = true;
        error = null;
      });
      try {
        final app = AveraAppScope.of(context);
        final res = await app.api.postJson(
          '${_providerPath(provider.id)}/folders',
          body: <String, dynamic>{'parent_id': parentId.isEmpty ? '0' : parentId},
        );
        if (!mounted || sheetClosed || seq != _folderSeq) return;
        if (!_sameSession(captured) || !_appResumed) {
          _clearTransient(clearFeedback: true);
          return;
        }
        final parsed = <_RemoteFolder>[];
        if (res['items'] is List) {
          for (final entry in res['items'] as List) {
            final f = _RemoteFolder.fromJson(entry);
            if (f != null) parsed.add(f);
          }
        }
        updateSheet(() {
          items = parsed;
          loading = false;
          error = null;
        });
      } catch (_) {
        if (!mounted || sheetClosed || seq != _folderSeq || !_sameSession(captured)) return;
        updateSheet(() {
          loading = false;
          error = '读取目录失败，请确认服务已登录后重试。';
        });
      }
    }

    String buildSelectedPath(_RemoteFolder target) => [
      for (final f in stack) f.name,
      if (stack.isEmpty || stack.last.id != target.id) target.name,
    ].join(' / ');

    Future<void> confirmAndSave(BuildContext sheetCtx) async {
      final target = selected;
      if (target == null || target.id.isEmpty || target.id == '0' ||
          loading || saving || error != null || _actionLocked || !_sameSession(captured)) {
        return;
      }
      final pathText = buildSelectedPath(target);
      final dialogPal = _servicesPaletteOf(sheetCtx);
      final ok = await showDialog<bool>(
        context: sheetCtx,
        builder: (dialogCtx) {
          confirmDialogCtx = dialogCtx;
          return AlertDialog(
            backgroundColor: dialogPal.bgRaised,
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(AveraTokens.rCard),
              side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
            ),
            title: const Text('确认保存目录', style: TextStyle(color: AveraTokens.textPrimary)),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('服务：${provider.displayName}', style: const TextStyle(color: AveraTokens.textPrimary)),
                  const SizedBox(height: 6),
                  Text('用途：${dest.displayLabel}', style: const TextStyle(color: AveraTokens.textPrimary)),
                  const SizedBox(height: 6),
                  Text('目录：$pathText', style: const TextStyle(color: AveraTokens.textPrimary)),
                  const SizedBox(height: 12),
                  Text(
                    openWaitingCount > 0
                        ? '确认后将作为以后同类的默认目录，并同时应用于当前 $openWaitingCount 笔已确认但待目录的任务（已暂停或受授权额度限制的任务仍按规则等候）。'
                        : '确认后将作为以后同类的默认目录；等待这个目录且符合条件的任务可能开始下载。',
                    style: const TextStyle(fontSize: 12, color: AveraTokens.textDim, height: 1.4),
                  ),
                ],
              ),
            ),
            actions: [
              TextButton(
                style: TextButton.styleFrom(foregroundColor: AveraTokens.textDim),
                onPressed: () => Navigator.of(dialogCtx).pop(false),
                child: const Text('返回修改'),
              ),
              FilledButton(
                style: FilledButton.styleFrom(
                  backgroundColor: dialogPal.accent,
                  foregroundColor: dialogPal.onAccent,
                ),
                onPressed: () => Navigator.of(dialogCtx).pop(true),
                child: const Text('确认绑定'),
              ),
            ],
          );
        },
      );
      confirmDialogCtx = null;
      if (ok != true || sheetClosed || !mounted || !_sameSession(captured) || !_appResumed) return;

      final seq = ++_folderSeq;
      final actSeq = ++_actionSeq;
      _setBusy('destination', providerId: provider.id, destKey: dest.key);
      updateSheet(() {
        saving = true;
        error = null;
      });
      try {
        final app = AveraAppScope.of(context);
        final res = await app.api.postJson(
          '${_providerPath(provider.id)}/destination',
          body: <String, dynamic>{
            'key': dest.key,
            'folder_id': target.id,
            if (openWaitingRevision.isNotEmpty) 'waiting_revision': openWaitingRevision,
          },
        );
        if (!mounted || sheetClosed || seq != _folderSeq) return;
        if (!_sameSession(captured) || !_appResumed) {
          _clearTransient(clearFeedback: true);
          return;
        }
        final updated = DownloadProviderInfo.fromJson(res);
        if (updated == null || updated.id != provider.id ||
            !updated.destinations.any((d) => d.key == dest.key && d.hasBound)) {
          throw const FormatException();
        }
        _applyProviderUpdate(updated);
        if (sheetCtx.mounted) Navigator.of(sheetCtx).pop();
        _toast('保存目录已更新');
      } catch (e) {
        if (!mounted || sheetClosed || seq != _folderSeq || !_sameSession(captured)) return;
        final conflict = e is ApiException && e.statusCode == 409;
        updateSheet(() {
          saving = false;
          error = conflict
              ? '等候该目录的任务已变化，请关闭后刷新服务列表再试。'
              : '未确认保存结果。请关闭后刷新原服务，先核对目录。';
        });
      } finally {
        if (actSeq == _actionSeq) _setBusy(null);
      }
    }

    unawaited(loadLevel('', const []));

    final sheetPal = _servicesPaletteOf(context);
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: sheetPal.bgRaised,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
      ),
      builder: (sheetCtx) {
        _dismissOverlay = () {
          for (final overlay in [confirmDialogCtx, sheetCtx]) {
            if (overlay == null || !overlay.mounted) continue;
            final route = ModalRoute.of(overlay);
            if (route != null && route.isActive) route.navigator?.removeRoute(route);
          }
        };
        final pal = _servicesPaletteOf(sheetCtx);
        final maxH = MediaQuery.sizeOf(sheetCtx).height * 0.85;
        final secondaryBtn = OutlinedButton.styleFrom(
          visualDensity: VisualDensity.compact,
          backgroundColor: pal.cardHi,
          foregroundColor: AveraTokens.textPrimary,
          side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
        );
        return StatefulBuilder(
          builder: (sheetCtx, setModalState) {
            sheetSetState = setModalState;
            final currentParent = stack.isNotEmpty ? stack.last : null;
            final canSave = selected != null && selected!.id.isNotEmpty && selected!.id != '0' &&
                !loading && !saving && error == null;
            return ConstrainedBox(
              constraints: BoxConstraints(maxHeight: maxH),
              child: Container(
                decoration: BoxDecoration(
                  color: pal.bgRaised,
                  borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
                  border: const Border(top: BorderSide(color: AveraTokens.strokeHi, width: 0.75)),
                ),
                child: Padding(
                  padding: EdgeInsets.only(bottom: MediaQuery.viewPaddingOf(sheetCtx).bottom),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Padding(
                        padding: const EdgeInsets.fromLTRB(16, 14, 8, 10),
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    '选择目录 · ${provider.displayName}',
                                    maxLines: 2,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                                  ),
                                  const SizedBox(height: 2),
                                  Text(
                                    dest.hasBound ? '${dest.displayLabel}（当前：${dest.name}）' : dest.displayLabel,
                                    maxLines: 2,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                                  ),
                                ],
                              ),
                            ),
                            IconButton(
                              tooltip: '关闭',
                              color: AveraTokens.textDim,
                              onPressed: saving ? null : () => Navigator.of(sheetCtx).pop(),
                              icon: const Icon(Icons.close),
                            ),
                          ],
                        ),
                      ),
                      const Divider(height: 1, color: AveraTokens.stroke),
                      Container(
                        color: pal.card,
                        padding: const EdgeInsets.all(12),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Wrap(
                              spacing: 4,
                              runSpacing: 4,
                              crossAxisAlignment: WrapCrossAlignment.center,
                              children: [
                                InkWell(
                                  onTap: (loading || saving) ? null : () => loadLevel('', const []),
                                  borderRadius: BorderRadius.circular(6),
                                  child: Padding(
                                    padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
                                    child: Text('全部目录', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w500, color: pal.ink)),
                                  ),
                                ),
                                for (var i = 0; i < stack.length; i++) ...[
                                  const Icon(Icons.chevron_right, size: 14, color: AveraTokens.textDim),
                                  InkWell(
                                    onTap: (loading || saving) ? null : () => loadLevel(stack[i].id, stack.sublist(0, i + 1)),
                                    borderRadius: BorderRadius.circular(6),
                                    child: ConstrainedBox(
                                      constraints: const BoxConstraints(maxWidth: 160),
                                      child: Padding(
                                        padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
                                        child: Text(
                                          stack[i].name,
                                          maxLines: 1,
                                          overflow: TextOverflow.ellipsis,
                                          style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w500, color: AveraTokens.textPrimary),
                                        ),
                                      ),
                                    ),
                                  ),
                                ],
                              ],
                            ),
                            const SizedBox(height: 8),
                            Wrap(
                              spacing: 8,
                              runSpacing: 6,
                              children: [
                                if (stack.isNotEmpty)
                                  OutlinedButton.icon(
                                    style: secondaryBtn,
                                    onPressed: (loading || saving)
                                        ? null
                                        : () {
                                            final next = stack.sublist(0, stack.length - 1);
                                            loadLevel(next.isNotEmpty ? next.last.id : '', next);
                                          },
                                    icon: const Icon(Icons.chevron_left, size: 16),
                                    label: const Text('上一级'),
                                  ),
                                OutlinedButton.icon(
                                  style: secondaryBtn,
                                  onPressed: (loading || saving)
                                      ? null
                                      : () => loadLevel(currentParent?.id ?? '', List<_RemoteFolder>.from(stack)),
                                  icon: const Icon(Icons.refresh, size: 15),
                                  label: const Text('刷新'),
                                ),
                                if (currentParent != null)
                                  ChoiceChip(
                                    showCheckmark: false,
                                    label: Text('选当前：${currentParent.name}', maxLines: 1, overflow: TextOverflow.ellipsis),
                                    selected: selected?.id == currentParent.id,
                                    backgroundColor: pal.cardHi,
                                    selectedColor: pal.soft,
                                    side: BorderSide(
                                      color: selected?.id == currentParent.id
                                          ? pal.ink.withValues(alpha: 0.42)
                                          : AveraTokens.strokeHi,
                                      width: 0.75,
                                    ),
                                    labelStyle: TextStyle(
                                      color: selected?.id == currentParent.id ? pal.ink : AveraTokens.textPrimary,
                                      fontSize: 12,
                                    ),
                                    onSelected: saving ? null : (picked) => updateSheet(() => selected = picked ? currentParent : null),
                                  ),
                              ],
                            ),
                          ],
                        ),
                      ),
                      const Divider(height: 1, color: AveraTokens.stroke),
                      Flexible(
                        child: loading
                            ? Padding(
                                padding: const EdgeInsets.symmetric(vertical: 36),
                                child: Center(
                                  child: Column(
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      CircularProgressIndicator(strokeWidth: 2, color: pal.accent),
                                      const SizedBox(height: 10),
                                      const Text('正在读取目录…', style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                                    ],
                                  ),
                                ),
                              )
                            : error != null
                                ? Padding(padding: const EdgeInsets.all(16), child: Text(error!, style: const TextStyle(fontSize: 13, color: AveraTokens.danger)))
                                : items.isEmpty
                                    ? Padding(
                                        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 28),
                                        child: Text(
                                          currentParent != null ? '当前层级没有子文件夹，可点上方「选当前：${currentParent.name}」。' : '当前层级没有子文件夹。',
                                          textAlign: TextAlign.center,
                                          style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                                        ),
                                      )
                                    : ListView.separated(
                                        shrinkWrap: true,
                                        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                                        itemCount: items.length,
                                        separatorBuilder: (_, __) => const SizedBox(height: 8),
                                        itemBuilder: (_, idx) {
                                          final folder = items[idx];
                                          final isSel = selected?.id == folder.id;
                                          return Container(
                                            decoration: BoxDecoration(
                                              color: isSel ? pal.soft : pal.card,
                                              borderRadius: BorderRadius.circular(10),
                                              border: Border.all(
                                                color: isSel ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
                                                width: isSel ? 0.9 : 0.75,
                                              ),
                                            ),
                                            child: Row(
                                              children: [
                                                Expanded(
                                                  child: InkWell(
                                                    borderRadius: BorderRadius.circular(10),
                                                    onTap: saving ? null : () => updateSheet(() => selected = isSel ? null : folder),
                                                    child: Padding(
                                                      padding: const EdgeInsets.all(10),
                                                      child: Row(
                                                        children: [
                                                          Icon(
                                                            isSel ? Icons.check_circle : Icons.radio_button_unchecked,
                                                            size: 18,
                                                            color: isSel ? pal.ink : AveraTokens.textDim,
                                                          ),
                                                          const SizedBox(width: 8),
                                                          const Icon(Icons.folder_outlined, size: 18, color: AveraTokens.gold),
                                                          const SizedBox(width: 8),
                                                          Expanded(
                                                            child: Text(
                                                              folder.name,
                                                              maxLines: 2,
                                                              overflow: TextOverflow.ellipsis,
                                                              style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                                                            ),
                                                          ),
                                                        ],
                                                      ),
                                                    ),
                                                  ),
                                                ),
                                                TextButton.icon(
                                                  style: TextButton.styleFrom(foregroundColor: AveraTokens.textDim),
                                                  onPressed: (loading || saving) ? null : () => loadLevel(folder.id, [...stack, folder]),
                                                  icon: const Text('进入'),
                                                  label: const Icon(Icons.chevron_right, size: 16),
                                                ),
                                              ],
                                            ),
                                          );
                                        },
                                      ),
                      ),
                      const Divider(height: 1, color: AveraTokens.stroke),
                      Padding(
                        padding: const EdgeInsets.fromLTRB(16, 10, 16, 12),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            Text(
                              selected != null ? '已选：${buildSelectedPath(selected!)}' : '请点选具体文件夹（不含根目录）',
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                            ),
                            const SizedBox(height: 10),
                            Wrap(
                              alignment: WrapAlignment.end,
                              spacing: 8,
                              runSpacing: 8,
                              children: [
                                OutlinedButton(
                                  style: OutlinedButton.styleFrom(
                                    backgroundColor: pal.cardHi,
                                    foregroundColor: AveraTokens.textPrimary,
                                    side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                                  ),
                                  onPressed: saving ? null : () => Navigator.of(sheetCtx).pop(),
                                  child: const Text('取消'),
                                ),
                                FilledButton(
                                  style: FilledButton.styleFrom(
                                    backgroundColor: pal.accent,
                                    foregroundColor: pal.onAccent,
                                    disabledBackgroundColor: pal.cardHi,
                                    disabledForegroundColor: AveraTokens.textFaint,
                                  ),
                                  onPressed: canSave ? () => confirmAndSave(sheetCtx) : null,
                                  child: Text(saving ? '保存中…' : '下一步确认'),
                                ),
                              ],
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            );
          },
        );
      },
    );

    sheetClosed = true;
    sheetSetState = null;
    _dismissOverlay = null;
    _folderSeq++;
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = _servicesPaletteOf(context);
    final authed = app.isLoggedIn && app.api.hasAuth;
    final localTheme = Theme.of(context).copyWith(
      scaffoldBackgroundColor: AveraTokens.bgRoot,
      dividerColor: AveraTokens.stroke,
      colorScheme: Theme.of(context).colorScheme.copyWith(
        primary: pal.accent,
        onPrimary: pal.onAccent,
        surface: pal.card,
        onSurface: AveraTokens.textPrimary,
        outline: AveraTokens.strokeHi,
        outlineVariant: AveraTokens.stroke,
      ),
    );

    return Theme(
      data: localTheme,
      child: Scaffold(
        backgroundColor: AveraTokens.bgRoot,
        appBar: AppBar(
          backgroundColor: AveraTokens.bgRoot,
          surfaceTintColor: Colors.transparent,
          title: const Text('下载服务', maxLines: 1, overflow: TextOverflow.ellipsis),
        ),
        body: !authed
            ? const Center(
                child: Padding(
                  padding: EdgeInsets.all(24),
                  child: Text('请先登录后查看下载服务', textAlign: TextAlign.center, style: TextStyle(color: AveraTokens.textDim, fontSize: 14)),
                ),
              )
            : _providers.isEmpty
                ? (app.isAdmin && _installable.isNotEmpty
                    ? ListView(
                        padding: const EdgeInsets.fromLTRB(12, 10, 12, 24),
                        children: [
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                            decoration: BoxDecoration(
                              color: pal.card,
                              borderRadius: BorderRadius.circular(10),
                              border: Border.all(color: AveraTokens.stroke, width: 0.75),
                            ),
                            child: const Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Padding(padding: EdgeInsets.only(top: 1), child: Icon(Icons.info_outline, size: 15, color: AveraTokens.textDim)),
                                SizedBox(width: 8),
                                Expanded(
                                  child: Text(
                                    '当前尚未启用接收服务。管理员可在下方按需启用可选插件，启用后需各自连接并手动选目录。',
                                    style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                                  ),
                                ),
                              ],
                            ),
                          ),
                          const SizedBox(height: 12),
                          InstallableReceiversSection(
                            receivers: _installable,
                            busyId: _enablingReceiverId,
                            disabled: _actionLocked,
                            onEnable: _enableReceiver,
                          ),
                        ],
                      )
                    : const Center(
                        child: Padding(
                          padding: EdgeInsets.all(24),
                          child: Column(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(
                                '当前未附网盘下载器',
                                textAlign: TextAlign.center,
                                style: TextStyle(color: AveraTokens.textPrimary, fontSize: 15, fontWeight: FontWeight.w600),
                              ),
                              SizedBox(height: 8),
                              Text(
                                '可向可信开发者取得兼容插件，交由管理员从 MCP 安装；脚本属于高级自建方式，未装下载器也可先在下载中心保存链接。',
                                textAlign: TextAlign.center,
                                style: TextStyle(color: AveraTokens.textDim, fontSize: 13),
                              ),
                            ],
                          ),
                        ),
                      ))
                : ListView.separated(
                    padding: const EdgeInsets.fromLTRB(12, 10, 12, 24),
                    itemCount: _providers.length + 1 + (app.isAdmin && _installable.isNotEmpty ? 1 : 0),
                    separatorBuilder: (_, __) => const SizedBox(height: 10),
                    itemBuilder: (_, idx) {
                      if (idx == 0) {
                        return Container(
                          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                          decoration: BoxDecoration(
                            color: pal.card,
                            borderRadius: BorderRadius.circular(10),
                            border: Border.all(color: AveraTokens.stroke, width: 0.75),
                          ),
                          child: const Row(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Padding(padding: EdgeInsets.only(top: 1), child: Icon(Icons.info_outline, size: 15, color: AveraTokens.textDim)),
                              SizedBox(width: 8),
                              Expanded(
                                child: Text(
                                  '仅在点击时查询状态、扫码或目录；绑定目录后，等候中的任务可能继续。',
                                  style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                                ),
                              ),
                            ],
                          ),
                        );
                      }
                      if (idx <= _providers.length) {
                        return _providerCard(pal, _providers[idx - 1]);
                      }
                      return InstallableReceiversSection(
                        receivers: _installable,
                        busyId: _enablingReceiverId,
                        disabled: _actionLocked,
                        onEnable: _enableReceiver,
                      );
                    },
                  ),
      ),
    );
  }

  Widget _providerCard(AveraPalette pal, DownloadProviderInfo provider) {
    final meta = _stateMetaOf(provider);
    final isRefreshing = _busyKind == 'refresh' && _busyProviderId == provider.id;
    final isStartingLogin = _busyKind == 'login' && _busyProviderId == provider.id;
    final activeQr = !provider.isExternal && !provider.isAccount && _qrSession?.providerId == provider.id ? _qrSession : null;
    final feedback = _feedback?.providerId == provider.id ? _feedback : null;
    final accountText = provider.accountLabel.isNotEmpty
        ? provider.accountLabel
        : ((provider.isWaitingLogin || provider.isUnavailable) ? '未连接' : '已连接');

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(provider.displayName, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary)),
              _tonePill(pal, meta.label, meta.tone),
              if (provider.connectionChecked == true && provider.normalizedState == 'ready')
                _tonePill(pal, '已核验', _Tone.neutral)
              else if (provider.connectionChecked == false && !provider.isUnavailable)
                _tonePill(pal, '未核验', _Tone.gold),
            ],
          ),
          const SizedBox(height: 6),
          Text('账号：$accountText', maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 12, color: AveraTokens.textDim)),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              OutlinedButton.icon(
                style: OutlinedButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  backgroundColor: pal.cardHi,
                  foregroundColor: AveraTokens.textPrimary,
                  side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                ),
                onPressed: _actionLocked ? null : () => _refreshProvider(provider),
                icon: isRefreshing
                    ? SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2, color: pal.ink))
                    : const Icon(Icons.refresh, size: 16),
                label: Text(
                  provider.isExternal
                      ? (isRefreshing ? '检查中' : '检查连接')
                      : (isRefreshing ? '刷新中' : '刷新状态'),
                ),
              ),
              if (!provider.isExternal && !provider.isAccount && !provider.isUnavailable)
                FilledButton.tonalIcon(
                  style: FilledButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    backgroundColor: pal.soft,
                    foregroundColor: pal.ink,
                    side: BorderSide(color: pal.ink.withValues(alpha: 0.35), width: 0.75),
                  ),
                  onPressed: _actionLocked ? null : () => _startLogin(provider),
                  icon: isStartingLogin
                      ? SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2, color: pal.ink))
                      : const Icon(Icons.qr_code_2, size: 16),
                  label: Text(isStartingLogin ? '获取中' : (activeQr != null ? '重新扫码' : '扫码登录')),
                ),
              if (AveraAppScope.of(context).isAdmin && provider.canConnectAccount)
                FilledButton.tonalIcon(
                  style: FilledButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    backgroundColor: pal.soft,
                    foregroundColor: pal.ink,
                    side: BorderSide(color: pal.ink.withValues(alpha: 0.35), width: 0.75),
                  ),
                  onPressed: _actionLocked ? null : () => _openAccountConnect(provider),
                  icon: const Icon(Icons.vpn_key_outlined, size: 16),
                  label: Text(provider.isWaitingLogin ? '连接账号' : '重新连接'),
                ),
              if (provider.canManagePlaceRules)
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    backgroundColor: pal.cardHi,
                    foregroundColor: AveraTokens.textPrimary,
                    side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                  ),
                  onPressed: _actionLocked ? null : () => _openFolderRules(provider),
                  icon: const Icon(Icons.tune_rounded, size: 16),
                  label: const Text('保存位置与规则'),
                ),
              if (AveraAppScope.of(context).isAdmin && provider.inboxMapping)
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    backgroundColor: pal.cardHi,
                    foregroundColor: AveraTokens.textPrimary,
                    side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                  ),
                  onPressed: _actionLocked ? null : () => _openInboxMapping(provider),
                  icon: const Icon(Icons.link_rounded, size: 16),
                  label: const Text('关联片库'),
                ),
            ],
          ),
          if (meta.hint.isNotEmpty && (provider.isExternal || provider.isAccount || !provider.isWaitingLogin)) ...[
            const SizedBox(height: 10),
            _toneNotice(pal, meta.hint, meta.tone),
          ] else if (provider.connectionChecked == false && !provider.isUnavailable && !provider.isWaitingLogin) ...[
            const SizedBox(height: 10),
            _toneNotice(
              pal,
              '连接状态尚未核验，请点击「${provider.isExternal ? '检查连接' : '刷新状态'}」确认。',
              _Tone.gold,
            ),
          ],
          if (provider.quotaLeft != null || provider.freeBytes != null) ...[
            const SizedBox(height: 10),
            Wrap(
              spacing: 12,
              runSpacing: 6,
              children: [
                if (provider.quotaLeft != null)
                  Text(
                    provider.quotaTotal != null && provider.quotaTotal! > 0
                        ? '可用配额：${provider.quotaLeft} / ${provider.quotaTotal}'
                        : '可用配额：${provider.quotaLeft}',
                    style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                  ),
                if (provider.freeBytes != null)
                  Text('可用空间：${_formatBytes(provider.freeBytes)}', style: const TextStyle(fontSize: 12, color: AveraTokens.textDim)),
              ],
            ),
          ],
          if (feedback != null) ...[
            const SizedBox(height: 10),
            _toneNotice(pal, feedback.message, feedback.tone, onClose: () => setState(() => _feedback = null)),
          ],
          if (activeQr != null) ...[
            const SizedBox(height: 12),
            _qrCard(pal, activeQr),
          ],
          if (provider.destinations.isNotEmpty) ...[
            const SizedBox(height: 12),
            const Divider(height: 1, color: AveraTokens.stroke),
            const SizedBox(height: 10),
            for (var i = 0; i < provider.destinations.length; i++) ...[
              if (i > 0) const SizedBox(height: 8),
              _destinationRow(pal, provider, provider.destinations[i]),
            ],
          ],
        ],
      ),
    );
  }

  Widget _qrCard(AveraPalette pal, _ActiveQrSession qr) {
    final remainingSec = ((qr.expiresAtMs - _nowMs) / 1000).ceil().clamp(0, 999);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.bgRaised,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        children: [
          Container(
            padding: const EdgeInsets.all(8),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
            ),
            child: _EphemeralCode(qr.qrBytes, key: ObjectKey(qr.qrBytes)),
          ),
          const SizedBox(height: 10),
          Wrap(
            alignment: WrapAlignment.center,
            spacing: 8,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(qr.statusText, textAlign: TextAlign.center, style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w500, color: AveraTokens.textPrimary)),
              _tonePill(pal, '$remainingSec 秒', _Tone.gold),
            ],
          ),
          const SizedBox(height: 6),
          const Text('每 3 秒检查一次，切后台、关闭或过期自动清除。', textAlign: TextAlign.center, style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
          const SizedBox(height: 10),
          OutlinedButton(
            style: OutlinedButton.styleFrom(
              backgroundColor: pal.cardHi,
              foregroundColor: AveraTokens.textPrimary,
              side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
            ),
            onPressed: _closeQr,
            child: const Text('关闭二维码'),
          ),
        ],
      ),
    );
  }

  Widget _destinationRow(AveraPalette pal, DownloadProviderInfo provider, DownloadDestinationInfo dest) {
    final isSavingThis = _busyKind == 'destination' && _busyProviderId == provider.id && _busyDestKey == dest.key;
    final folderText = dest.hasBound ? dest.name : (provider.isWaitingLogin ? '连接账号后选择目录' : '未选目录');
    final highlightPick = !dest.hasBound && !provider.isWaitingLogin;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: pal.bgRaised,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(dest.displayLabel, maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary)),
              if (dest.custom) _tonePill(pal, '自定义', _Tone.neutral),
              if (!dest.custom && dest.waitingCount > 0)
                _tonePill(pal, '待目录 ${dest.waitingCount} 笔', _Tone.gold),
            ],
          ),
          if (dest.description.isNotEmpty) ...[
            const SizedBox(height: 3),
            Text(dest.description, maxLines: 3, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
          ],
          if (!dest.custom && dest.waitingCount > 0) ...[
            const SizedBox(height: 3),
            Text(
              '设置默认目录将影响以后同类及当前 ${dest.waitingCount} 笔已确认但待目录任务。',
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 11.5, color: AveraTokens.gold),
            ),
          ],
          const SizedBox(height: 4),
          Row(
            children: [
              Icon(Icons.folder_outlined, size: 15, color: dest.hasBound ? AveraTokens.textDim : AveraTokens.gold),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  folderText,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 12, color: dest.hasBound ? AveraTokens.textDim : AveraTokens.gold),
                ),
              ),
            ],
          ),
          if (!provider.isUnavailable && !dest.custom) ...[
            const SizedBox(height: 8),
            OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                visualDensity: VisualDensity.compact,
                backgroundColor: highlightPick ? pal.soft : pal.cardHi,
                foregroundColor: highlightPick ? pal.ink : AveraTokens.textPrimary,
                side: BorderSide(
                  color: highlightPick ? pal.ink.withValues(alpha: 0.35) : AveraTokens.strokeHi,
                  width: 0.75,
                ),
              ),
              onPressed: (_actionLocked || provider.isWaitingLogin) ? null : () => _openFolderPicker(provider, dest),
              icon: const Icon(Icons.folder_open_outlined, size: 15),
              label: Text(isSavingThis ? '保存中' : (dest.hasBound ? '更改目录' : '选择目录')),
            ),
          ],
        ],
      ),
    );
  }

  (Color, Color, Color) _toneColors(AveraPalette pal, _Tone tone) => switch (tone) {
    _Tone.danger => (
      AveraTokens.danger.withValues(alpha: 0.14),
      AveraTokens.danger,
      AveraTokens.danger.withValues(alpha: 0.34),
    ),
    _Tone.gold => (
      AveraTokens.gold.withValues(alpha: 0.14),
      AveraTokens.gold,
      AveraTokens.gold.withValues(alpha: 0.34),
    ),
    _Tone.neutral => (pal.cardHi, AveraTokens.textPrimary, AveraTokens.stroke),
  };

  Widget _tonePill(AveraPalette pal, String text, _Tone tone) {
    final (bg, fg, border) = _toneColors(pal, tone);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: border, width: 0.75),
      ),
      child: Text(text, maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(color: fg, fontSize: 12, fontWeight: FontWeight.w500)),
    );
  }

  Widget _toneNotice(AveraPalette pal, String text, _Tone tone, {VoidCallback? onClose}) {
    final (bg, fg, border) = _toneColors(pal, tone);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: border, width: 0.75),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(child: Text(text, style: TextStyle(fontSize: 12, color: fg))),
          if (onClose != null)
            IconButton(
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 24, minHeight: 24),
              iconSize: 16,
              color: fg,
              tooltip: '关闭提示',
              onPressed: onClose,
              icon: const Icon(Icons.close),
            ),
        ],
      ),
    );
  }
}

// Connection codes are one-use secrets. Decoding a private frame directly
// keeps both the key and the decoded frame out of the shared ImageCache.
class _EphemeralCode extends StatefulWidget {
  const _EphemeralCode(this.bytes, {super.key});
  final Uint8List bytes;
  @override
  State<_EphemeralCode> createState() => _EphemeralCodeState();
}

class _EphemeralCodeState extends State<_EphemeralCode> {
  ui.Image? frame;
  bool error = false;

  @override
  void initState() {
    super.initState();
    unawaited(_decode());
  }

  Future<void> _decode() async {
    ui.Codec? codec;
    try {
      codec = await ui.instantiateImageCodec(widget.bytes);
      if (!mounted) return;
      if (codec.frameCount != 1) throw const FormatException();
      final decoded = await codec.getNextFrame();
      if (mounted) {
        setState(() => frame = decoded.image);
      } else {
        decoded.image.dispose();
      }
    } catch (_) {
      if (mounted) setState(() => error = true);
    } finally {
      codec?.dispose();
    }
  }

  @override
  void dispose() {
    frame?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => SizedBox.square(
    dimension: 176,
    child: error
        ? const Center(child: Text('二维码无法显示，请关闭后重新获取。'))
        : RawImage(image: frame, fit: BoxFit.contain, filterQuality: FilterQuality.none),
  );
}
