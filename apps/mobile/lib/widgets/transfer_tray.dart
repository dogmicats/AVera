import 'dart:async';
import 'dart:ui';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart' show SchedulerPhase;

import '../core/app_state.dart';
import '../core/experience_focus.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'download_center.dart';
import 'glass_kit.dart';
import 'local_copies.dart';

AveraPalette _trayPaletteOf(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<AveraThemeScope>()?.notifier?.palette ??
    AveraTokens.paletteOf(AveraTokens.defaultThemeKey);

const Duration _kIdlePollInterval = Duration(seconds: 60);
const Duration _kBusyPollInterval = Duration(seconds: 15);
const Duration _kSheetPollInterval = Duration(seconds: 4);

const Map<String, String> _kCloudActionLabels = {
  'pause': '暂停',
  'resume': '继续',
  'check': '核对',
};

const Map<String, String> _kLocalActionLabels = {
  'pause': '暂停',
  'resume': '继续',
  'retry': '重试',
};

enum _TrayErr { unauth, forbidden, unsupported, conflict, offline, failed }

enum _TrayNav { downloads, localCopies }

bool _isAuthed(AveraAppState app) => app.isLoggedIn && app.api.hasAuth;

String _sessionKeyOf(AveraAppState app) =>
    '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.displayName}|${app.role}|${app.isAdmin ? 1 : 0}|${_isAuthed(app) ? 1 : 0}';

int _nonNegInt(dynamic raw) {
  if (raw is int) return raw >= 0 ? raw : 0;
  if (raw is num && raw.isFinite && raw >= 0) return raw.toInt();
  if (raw is String) {
    final v = int.tryParse(raw.trim());
    if (v != null && v >= 0) return v;
  }
  return 0;
}

int? _posIntOrNull(dynamic raw) {
  if (raw is int) return raw > 0 ? raw : null;
  if (raw is num && raw.isFinite && raw > 0) return raw.round();
  if (raw is String) {
    final v = int.tryParse(raw.trim());
    if (v != null && v > 0) return v;
  }
  return null;
}

double? _percentOrNull(dynamic raw) {
  if (raw is num && raw.isFinite && raw >= 0) {
    return raw.toDouble().clamp(0.0, 100.0);
  }
  if (raw is String) {
    final v = double.tryParse(raw.trim());
    if (v != null && v.isFinite && v >= 0) return v.clamp(0.0, 100.0);
  }
  return null;
}

String _cleanShort(dynamic raw, {int maxLen = 120}) {
  if (raw is! String) return '';
  final s = raw.trim().replaceAll(RegExp(r'[\r\n\t]+'), ' ');
  if (s.isEmpty) return '';
  return s.length > maxLen ? '${s.substring(0, maxLen)}…' : s;
}

String _fmtBytes(int bytes) {
  if (bytes <= 0) return '0 B';
  if (bytes >= 1024 * 1024 * 1024) {
    return '${(bytes / (1024 * 1024 * 1024)).toStringAsFixed(2)} GB';
  }
  if (bytes >= 1024 * 1024) {
    return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
  }
  if (bytes >= 1024) {
    return '${(bytes / 1024).toStringAsFixed(0)} KB';
  }
  return '$bytes B';
}

String _fmtRate(int bps) => bps > 0 ? '${_fmtBytes(bps)}/s' : '';

_TrayErr _classifyError(Object error) {
  if (error is FormatException) return _TrayErr.unsupported;
  final s = error.toString().toLowerCase();
  if (RegExp(r'\b401\b').hasMatch(s) || s.contains('unauthorized')) {
    return _TrayErr.unauth;
  }
  if (RegExp(r'\b403\b').hasMatch(s) || s.contains('forbidden')) {
    return _TrayErr.forbidden;
  }
  if (RegExp(r'\b(404|405|501)\b').hasMatch(s) || s.contains('not found')) {
    return _TrayErr.unsupported;
  }
  if (RegExp(r'\b409\b').hasMatch(s) || s.contains('conflict')) {
    return _TrayErr.conflict;
  }
  if (s.contains('socket') ||
      s.contains('timeout') ||
      s.contains('timed out') ||
      s.contains('connection') ||
      s.contains('network') ||
      s.contains('offline') ||
      s.contains('failed host') ||
      s.contains('handshake')) {
    return _TrayErr.offline;
  }
  return _TrayErr.failed;
}

class _ActivityItem {
  const _ActivityItem({
    required this.kind,
    required this.id,
    required this.title,
    required this.status,
    required this.detail,
    required this.progress,
    required this.bytesDone,
    required this.bytesTotal,
    required this.rateBps,
    required this.actions,
    required this.revision,
    required this.needsSetup,
    required this.bucket,
  });

  final String kind; // cloud | local
  final String id;
  final String title;
  final String status;
  final String detail;
  final double? progress; // 0..100 or null
  final int bytesDone;
  final int bytesTotal; // 0 = unknown
  final int? rateBps;
  final List<String> actions;
  final int revision;
  final bool needsSetup;
  final String bucket; // active | attention | done

  String get busyKey => '$kind:$id';

  bool get isCloud => kind == 'cloud';

  double? get progressRatio {
    if (progress != null) return (progress! / 100.0).clamp(0.0, 1.0);
    if (bytesTotal > 0) return (bytesDone / bytesTotal).clamp(0.0, 1.0);
    return null;
  }

  String get kindLabel => isCloud ? '云端' : 'NAS';

  String get displayStatus {
    if (status.isNotEmpty) return status;
    if (bucket == 'done') return isCloud ? '云端已完成' : '本地已入库';
    if (bucket == 'attention') return '待处理';
    return isCloud ? '云端处理中' : '本地保存中';
  }

  static _ActivityItem? fromJson(Map<String, dynamic> m) {
    final kind = _cleanShort(m['kind'], maxLen: 16).toLowerCase();
    if (kind != 'cloud' && kind != 'local') return null;
    final id = _cleanShort(m['id'], maxLen: 128);
    if (id.isEmpty) return null;
    final allowedMap =
        kind == 'cloud' ? _kCloudActionLabels : _kLocalActionLabels;
    final rawActions = m['actions'];
    final actions = <String>[];
    if (rawActions is List) {
      for (final entry in rawActions) {
        final act = _cleanShort(entry, maxLen: 24).toLowerCase();
        if (allowedMap.containsKey(act) && !actions.contains(act)) {
          actions.add(act);
        }
      }
    }
    final rawBucket = _cleanShort(m['bucket'], maxLen: 24).toLowerCase();
    final bucket =
        (rawBucket == 'active' ||
                rawBucket == 'attention' ||
                rawBucket == 'done')
            ? rawBucket
            : 'active';
    final title = _cleanShort(m['title']);
    return _ActivityItem(
      kind: kind,
      id: id,
      title: title.isEmpty ? '未命名任务' : title,
      status: _cleanShort(m['status'], maxLen: 40),
      detail: _cleanShort(m['detail'], maxLen: 140),
      progress: _percentOrNull(m['progress']),
      bytesDone: _nonNegInt(m['bytes_done']),
      bytesTotal: _nonNegInt(m['bytes_total']),
      rateBps: _posIntOrNull(m['rate_bps']),
      actions: List<String>.unmodifiable(actions),
      revision: _nonNegInt(m['revision']),
      needsSetup: m['needs_setup'] == true,
      bucket: bucket,
    );
  }
}

class _ActivitySnapshot {
  const _ActivitySnapshot({
    this.userId = 0,
    this.active = 0,
    this.attention = 0,
    this.canLocal = false,
    this.setup = false,
    this.items = const [],
  });

  final int userId;
  final int active;
  final int attention;
  final bool canLocal;
  final bool setup;
  final List<_ActivityItem> items;

  bool get hasActiveWork =>
      active > 0 || items.any((it) => it.bucket == 'active');

  _ActivitySnapshot summaryOnly() => _ActivitySnapshot(
    userId: userId,
    active: active,
    attention: attention,
    canLocal: canLocal,
    setup: setup,
  );

  static _ActivitySnapshot? fromJson(Map<String, dynamic> j) {
    final hasAnyField =
        j.containsKey('active') ||
        j.containsKey('attention') ||
        j.containsKey('items') ||
        j.containsKey('user_id');
    if (!hasAnyField) return null;
    final parsedItems = <_ActivityItem>[];
    final rawItems = j['items'];
    if (rawItems is List) {
      for (final entry in rawItems) {
        if (entry is! Map) continue;
        final item = _ActivityItem.fromJson(Map<String, dynamic>.from(entry));
        if (item != null) parsedItems.add(item);
      }
    }
    return _ActivitySnapshot(
      userId: _nonNegInt(j['user_id']),
      active: _nonNegInt(j['active']),
      attention: _nonNegInt(j['attention']),
      canLocal: j['can_local'] == true,
      setup: j['setup'] == true,
      items: List<_ActivityItem>.unmodifiable(parsedItems),
    );
  }
}

/// Top-bar persistent transfer tray button for server cloud downloads & NAS local copies.
class TransferTrayButton extends StatefulWidget {
  const TransferTrayButton({super.key});

  @override
  State<TransferTrayButton> createState() => _TransferTrayButtonState();
}

class _TransferTrayButtonState extends State<TransferTrayButton>
    with WidgetsBindingObserver {
  String _sessionKey = '';
  int _seq = 0;
  bool _appResumed = true;
  bool _pageVisible = true;
  bool _sheetOpen = false;
  bool _polling = false;
  bool _unsupported = false;
  _ActivitySnapshot _summary = const _ActivitySnapshot();
  Timer? _pollTimer;
  VoidCallback? _dismissSheet;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextSession = _sessionKeyOf(app);
    final authed = _isAuthed(app);
    final routeCurrent = ModalRoute.of(context)?.isCurrent ?? true;
    final tickerEnabled = TickerMode.valuesOf(context).enabled;
    final nextVisible = routeCurrent &&
        tickerEnabled &&
        !ExperienceFocusBoundary.isOccludedOf(context);

    if (nextSession != _sessionKey) {
      _sessionKey = nextSession;
      _resetForSessionChange();
      if (authed && _appResumed && nextVisible) {
        _pageVisible = true;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) unawaited(_pollCounts());
        });
      } else {
        _pageVisible = nextVisible;
      }
      return;
    }

    final becameVisible = !_pageVisible && nextVisible;
    _pageVisible = nextVisible;
    if (!authed) {
      _resetForSessionChange();
      return;
    }
    if (!nextVisible || !_appResumed || _sheetOpen) {
      _cancelTimer();
    } else if (becameVisible && !_unsupported) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) unawaited(_pollCounts());
      });
    } else {
      _scheduleNextPoll();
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
    if (!resumed) {
      _cancelTimer();
    }
    if (backgrounded) {
      _seq++;
      _polling = false;
      _dismissSheet?.call();
      if (mounted) {
        setState(() {
          _summary = const _ActivitySnapshot();
          _unsupported = false;
        });
      } else {
        _summary = const _ActivitySnapshot();
        _unsupported = false;
      }
      return;
    }
    if (resumed && mounted) {
      final app = AveraAppScope.of(context);
      if (_isAuthed(app) && _pageVisible && !_sheetOpen && !_unsupported) {
        unawaited(_pollCounts());
      }
    }
  }

  @override
  void dispose() {
    _seq++;
    _cancelTimer();
    final dismiss = _dismissSheet;
    _dismissSheet = null;
    if (dismiss != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) => dismiss());
    }
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _resetForSessionChange() {
    _seq++;
    _polling = false;
    _cancelTimer();
    _unsupported = false;
    _summary = const _ActivitySnapshot();
    _dismissSheet?.call();
  }

  void _cancelTimer() {
    _pollTimer?.cancel();
    _pollTimer = null;
  }

  bool _canPollNow(AveraAppState app) =>
      mounted &&
      _isAuthed(app) &&
      _appResumed &&
      _pageVisible &&
      !_sheetOpen &&
      !_unsupported;

  void _scheduleNextPoll() {
    _cancelTimer();
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    if (!_canPollNow(app)) return;
    final delay =
        _summary.active > 0 ? _kBusyPollInterval : _kIdlePollInterval;
    _pollTimer = Timer(delay, () {
      if (!mounted) return;
      unawaited(_pollCounts());
    });
  }

  Future<void> _pollCounts() async {
    if (!mounted || _polling) return;
    final app = AveraAppScope.of(context);
    if (!_canPollNow(app)) return;
    final session = _sessionKey;
    final seq = ++_seq;
    _polling = true;
    _cancelTimer();
    try {
      final res = await app.api.getJson(
        '/api/v1/downloads/activity',
        timeout: const Duration(seconds: 12),
      );
      if (!mounted || seq != _seq || session != _sessionKey) return;
      final curApp = AveraAppScope.of(context);
      if (!_isAuthed(curApp) || _sessionKeyOf(curApp) != session) return;
      final parsed = _ActivitySnapshot.fromJson(res);
      if (parsed == null) {
        setState(() {
          _unsupported = true;
          _summary = const _ActivitySnapshot();
        });
        return;
      }
      if (parsed.userId <= 0 ||
          (curApp.currentUser.id > 0 && parsed.userId != curApp.currentUser.id)) {
        setState(() => _summary = const _ActivitySnapshot());
        return;
      }
      setState(() => _summary = parsed.summaryOnly());
    } catch (e) {
      if (!mounted || seq != _seq || session != _sessionKey) return;
      final kind = _classifyError(e);
      if (kind == _TrayErr.unsupported) {
        setState(() {
          _unsupported = true;
          _summary = const _ActivitySnapshot();
        });
        return;
      }
      if (kind == _TrayErr.unauth || kind == _TrayErr.forbidden) {
        setState(() => _summary = const _ActivitySnapshot());
        return;
      }
    } finally {
      if (mounted && seq == _seq && session == _sessionKey) {
        _polling = false;
        _scheduleNextPoll();
      }
    }
  }

  Future<void> _openSheet() async {
    if (!mounted || _sheetOpen) return;
    final app = AveraAppScope.of(context);
    if (!_isAuthed(app)) return;
    final session = _sessionKey;
    _sheetOpen = true;
    _seq++;
    _polling = false;
    _cancelTimer();

    _TrayNav? nav;
    try {
      nav = await showModalBottomSheet<_TrayNav>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        backgroundColor: Colors.transparent,
        builder:
            (_) => _TransferTraySheet(
              initialSummary: _summary,
              onRegisterDismiss: (fn) => _dismissSheet = fn,
              onSummaryUpdated: (next) {
                if (!mounted || session != _sessionKey) return;
                setState(() {
                  _unsupported = false;
                  _summary = next.summaryOnly();
                });
              },
            ),
      );
    } finally {
      _dismissSheet = null;
      _sheetOpen = false;
    }

    if (!mounted || session != _sessionKey) return;
    final curApp = AveraAppScope.of(context);
    if (!_isAuthed(curApp) || _sessionKeyOf(curApp) != session) return;

    if (nav == _TrayNav.downloads) {
      await Navigator.of(context).push(
        MaterialPageRoute<void>(builder: (_) => const DownloadCenterPage()),
      );
      if (mounted &&
          session == _sessionKey &&
          _isAuthed(AveraAppScope.of(context)) &&
          _appResumed) {
        unawaited(_pollCounts());
      }
      return;
    }
    if (nav == _TrayNav.localCopies && curApp.isAdmin && _summary.canLocal) {
      await Navigator.of(context).push(
        MaterialPageRoute<void>(builder: (_) => const LocalCopiesPage()),
      );
      if (mounted &&
          session == _sessionKey &&
          _isAuthed(AveraAppScope.of(context)) &&
          _appResumed) {
        unawaited(_pollCounts());
      }
      return;
    }
    _scheduleNextPoll();
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!_isAuthed(app)) return const SizedBox.shrink();

    final pal = _trayPaletteOf(context);
    final active = _summary.active;
    final attention = _summary.attention;
    final hasSetup = _summary.setup;
    final badgeCount = active + attention;
    final badgeText = badgeCount > 99 ? '99+' : '$badgeCount';
    final tooltip =
        active > 0
            ? '传输进度（进行中 $active${attention > 0 ? '，待处理 $attention' : ''}）'
            : (attention > 0
                ? '传输进度（待处理 $attention）'
                : (hasSetup ? '传输进度（需要连接下载服务）' : '传输进度'));

    return Semantics(
      button: true,
      label: tooltip,
      child: Tooltip(
        message: tooltip,
        child: SizedBox(
          width: 42,
          height: 42,
          child: Stack(
            clipBehavior: Clip.none,
            alignment: Alignment.center,
            children: [
              IgnorePointer(
                child: Container(
                  width: 42,
                  height: 42,
                  decoration: const BoxDecoration(
                    shape: BoxShape.circle,
                    boxShadow: [kPillFloatShadow],
                  ),
                  child: ClipOval(
                    child: BackdropFilter(
                      filter: ImageFilter.blur(sigmaX: 18, sigmaY: 18),
                      child: Container(
                        decoration: BoxDecoration(
                          shape: BoxShape.circle,
                          color:
                              active > 0
                                  ? pal.accent.withValues(alpha: 0.22)
                                  : kPillBase,
                          border: Border.all(
                            color:
                                active > 0
                                    ? pal.ink.withValues(alpha: 0.48)
                                    : kPillEdge,
                            width: 0.75,
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
              IconButton(
                onPressed: _openSheet,
                padding: EdgeInsets.zero,
                style: IconButton.styleFrom(
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                ),
                constraints: const BoxConstraints.tightFor(width: 42, height: 42),
                icon: Icon(
                  active > 0
                      ? Icons.downloading_rounded
                      : Icons.download_outlined,
                  size: 19,
                  color: active > 0 ? pal.ink : AveraTokens.textPrimary,
                ),
              ),
              if (badgeCount > 0)
                Positioned(
                  top: -2,
                  right: -2,
                  child: IgnorePointer(
                    child: MediaQuery.withClampedTextScaling(
                      maxScaleFactor: 1.2,
                      child: Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 4,
                          vertical: 1,
                        ),
                        constraints: const BoxConstraints(
                          minWidth: 16,
                          minHeight: 16,
                        ),
                        decoration: BoxDecoration(
                          color: active > 0 ? pal.accent : AveraTokens.danger,
                          borderRadius: BorderRadius.circular(999),
                        ),
                        alignment: Alignment.center,
                        child: Text(
                          badgeText,
                          maxLines: 1,
                          softWrap: false,
                          style: TextStyle(
                            fontSize: 9.5,
                            fontWeight: FontWeight.w700,
                            height: 1.1,
                            color:
                                active > 0
                                    ? pal.onAccent
                                    : AveraTokens.textPrimary,
                            fontFeatures: const [FontFeature.tabularFigures()],
                          ),
                        ),
                      ),
                    ),
                  ),
                )
              else if (hasSetup)
                Positioned(
                  top: 3,
                  right: 3,
                  child: IgnorePointer(
                    child: Container(
                      width: 7,
                      height: 7,
                      decoration: const BoxDecoration(
                        color: AveraTokens.gold,
                        shape: BoxShape.circle,
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _TransferTraySheet extends StatefulWidget {
  const _TransferTraySheet({
    required this.initialSummary,
    required this.onRegisterDismiss,
    required this.onSummaryUpdated,
  });

  final _ActivitySnapshot initialSummary;
  final ValueChanged<VoidCallback?> onRegisterDismiss;
  final ValueChanged<_ActivitySnapshot> onSummaryUpdated;

  @override
  State<_TransferTraySheet> createState() => _TransferTraySheetState();
}

class _TransferTraySheetState extends State<_TransferTraySheet>
    with WidgetsBindingObserver {
  String _sessionKey = '';
  int _seq = 0;
  bool _appResumed = true;
  bool _routeCurrent = true;
  bool _loading = true;
  bool _inFlight = false;
  bool _dismissing = false;
  _TrayErr? _err;
  String _actionNotice = '';
  late _ActivitySnapshot _activity;
  final Map<String, String> _busyActions = <String, String>{};
  Timer? _refreshTimer;

  @override
  void initState() {
    super.initState();
    _activity = widget.initialSummary;
    WidgetsBinding.instance.addObserver(this);
    widget.onRegisterDismiss(_clearAndDismiss);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) unawaited(_load(silent: false));
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextSession = _sessionKeyOf(app);
    final authed = _isAuthed(app);
    final nextCurrent =
        (ModalRoute.of(context)?.isCurrent ?? true) &&
        TickerMode.valuesOf(context).enabled;
    _routeCurrent = nextCurrent;

    if (_sessionKey.isEmpty) {
      _sessionKey = nextSession;
      if (!authed) {
        _clearAndDismiss();
      }
      return;
    }
    if (nextSession != _sessionKey || !authed) {
      _sessionKey = nextSession;
      _clearAndDismiss();
      return;
    }
    if (!nextCurrent || !_appResumed) {
      _cancelTimer();
    } else {
      _syncRefreshTimer();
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
    if (!resumed) _cancelTimer();
    if (backgrounded) {
      _clearAndDismiss();
      return;
    }
    if (resumed && mounted && _routeCurrent) {
      unawaited(_load(silent: true));
    }
  }

  @override
  void dispose() {
    _seq++;
    _cancelTimer();
    widget.onRegisterDismiss(null);
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _cancelTimer() {
    _refreshTimer?.cancel();
    _refreshTimer = null;
  }

  void _clearAndDismiss() {
    _seq++;
    _cancelTimer();
    _activity = const _ActivitySnapshot();
    _busyActions.clear();
    _actionNotice = '';
    if (!mounted || _dismissing) return;
    // A paused app cannot animate a bottom sheet out. Remove only this
    // precise route, after any in-progress navigator rebuild has settled.
    final route = ModalRoute.of(context);
    if (route == null) return;
    _dismissing = true;
    void remove() {
      if (route.isActive) route.navigator?.removeRoute(route);
    }
    if (WidgetsBinding.instance.schedulerPhase == SchedulerPhase.persistentCallbacks) {
      WidgetsBinding.instance.addPostFrameCallback((_) => remove());
    } else {
      remove();
    }
  }

  void _dismissSelf() {
    if (!mounted || _dismissing) return;
    final route = ModalRoute.of(context);
    if (route == null || !route.isActive) return;
    _dismissing = true;
    final nav = Navigator.of(context);
    if (route.isCurrent) {
      nav.pop();
    } else {
      nav.removeRoute(route);
    }
  }

  void _syncRefreshTimer() {
    _cancelTimer();
    if (!mounted ||
        !_appResumed ||
        !_routeCurrent ||
        _err == _TrayErr.unauth ||
        _err == _TrayErr.forbidden ||
        _err == _TrayErr.unsupported ||
        _busyActions.isNotEmpty) {
      return;
    }
    final app = AveraAppScope.of(context);
    if (!_isAuthed(app)) return;
    _refreshTimer = Timer(_activity.hasActiveWork && _err == null ? _kSheetPollInterval : _kBusyPollInterval, () {
      if (!mounted) return;
      unawaited(_load(silent: true));
    });
  }

  Future<void> _load({required bool silent}) async {
    if (!mounted) return;
    if (silent && _inFlight) return;
    final app = AveraAppScope.of(context);
    if (!_isAuthed(app)) {
      _clearAndDismiss();
      return;
    }
    final session = _sessionKey;
    final seq = ++_seq;
    _inFlight = true;
    _cancelTimer();
    if (!silent) {
      setState(() {
        _loading = true;
      });
    }
    try {
      final res = await app.api.getJson(
        '/api/v1/downloads/activity',
        query: const {'details': 'true'},
        timeout: const Duration(seconds: 15),
      );
      if (!mounted || seq != _seq || session != _sessionKey) return;
      final curApp = AveraAppScope.of(context);
      if (!_isAuthed(curApp) || _sessionKeyOf(curApp) != session) {
        _clearAndDismiss();
        return;
      }
      final parsed = _ActivitySnapshot.fromJson(res);
      if (parsed == null) {
        setState(() {
          _loading = false;
          _err = _TrayErr.unsupported;
          _activity = const _ActivitySnapshot();
        });
        return;
      }
      if (parsed.userId <= 0 ||
          (curApp.currentUser.id > 0 && parsed.userId != curApp.currentUser.id) ||
          (_activity.userId > 0 && parsed.userId != _activity.userId)) {
        _clearAndDismiss();
        return;
      }
      setState(() {
        _activity = parsed;
        _loading = false;
        _err = null;
      });
      widget.onSummaryUpdated(parsed);
    } catch (e) {
      if (!mounted || seq != _seq || session != _sessionKey) return;
      final kind = _classifyError(e);
      if (kind == _TrayErr.unauth || kind == _TrayErr.forbidden) {
        widget.onSummaryUpdated(const _ActivitySnapshot());
        setState(() {
          _loading = false;
          _err = kind;
          _activity = const _ActivitySnapshot();
        });
        return;
      }
      setState(() {
        _loading = false;
        _err = kind;
      });
    } finally {
      _inFlight = false;
      if (mounted && seq == _seq && session == _sessionKey) {
        _syncRefreshTimer();
      }
    }
  }

  Future<void> _runAction(_ActivityItem item, String action) async {
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    if (!_isAuthed(app)) {
      _clearAndDismiss();
      return;
    }
    if (_err != null || !_activity.items.contains(item) || !item.actions.contains(action)) return;
    if (item.isCloud) {
      if (!_kCloudActionLabels.containsKey(action)) return;
    } else {
      if (!_activity.canLocal || !app.isAdmin) return;
      if (!_kLocalActionLabels.containsKey(action)) return;
    }
    if (_busyActions.containsKey(item.busyKey)) return;

    final session = _sessionKey;
    final expectedUserId = _activity.userId;
    setState(() {
      _busyActions[item.busyKey] = action;
      _actionNotice = '';
    });
    _cancelTimer();

    try {
      final encodedId = Uri.encodeComponent(item.id);
      if (item.isCloud) {
        await app.api.postJson(
          '/api/v1/downloads/tasks/$encodedId',
          body: <String, dynamic>{
            'action': action,
            'revision': item.revision,
          },
          timeout: const Duration(seconds: 15),
        );
      } else {
        final verb = action == 'pause' ? 'pause' : 'retry';
        await app.api.postJson(
          '/api/v1/local-copies/$encodedId/$verb',
          query: <String, String>{'generation': '${item.revision}'},
          body: const <String, dynamic>{},
          timeout: const Duration(seconds: 15),
        );
      }
      if (!mounted || session != _sessionKey) return;
      final curApp = AveraAppScope.of(context);
      if (!_isAuthed(curApp) ||
          _sessionKeyOf(curApp) != session ||
          (expectedUserId > 0 &&
              _activity.userId > 0 &&
              _activity.userId != expectedUserId)) {
        _clearAndDismiss();
        return;
      }
      await _load(silent: true);
    } catch (e) {
      if (!mounted || session != _sessionKey) return;
      final kind = _classifyError(e);
      setState(() {
        _actionNotice = switch (kind) {
          _TrayErr.unauth => '登录状态已失效，请重新登录',
          _TrayErr.forbidden => '当前账号暂无此操作权限',
          _TrayErr.unsupported => '当前服务端暂不支持此操作',
          _TrayErr.conflict => '任务状态已变化，正在刷新核实',
          _TrayErr.offline => '网络暂不可用，请稍后刷新核实',
          _TrayErr.failed => '操作未确认，请刷新核实',
        };
      });
      if (kind != _TrayErr.unauth && kind != _TrayErr.forbidden) {
        await _load(silent: true);
      }
    } finally {
      if (mounted && session == _sessionKey) {
        setState(() => _busyActions.remove(item.busyKey));
        _syncRefreshTimer();
      }
    }
  }

  String _errTitle(_TrayErr err) => switch (err) {
    _TrayErr.unauth => '登录状态已失效',
    _TrayErr.forbidden => '暂无查看权限',
    _TrayErr.unsupported => '当前服务端暂不支持',
    _TrayErr.conflict => '状态已变化',
    _TrayErr.offline => '暂未连接到服务器',
    _TrayErr.failed => '暂时无法读取传输进度',
  };

  String _errHint(_TrayErr err) => switch (err) {
    _TrayErr.unauth => '请重新登录后再查看传输队列',
    _TrayErr.forbidden => '当前账号无法读取此传输状态',
    _TrayErr.unsupported => '可先打开完整下载中心查看或升级服务端',
    _TrayErr.conflict => '请点击刷新获取最新队列状态',
    _TrayErr.offline => '请检查网络连接后点击刷新重试',
    _TrayErr.failed => '请稍后点击刷新重试',
  };

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = _trayPaletteOf(context);
    if (_dismissing || !_isAuthed(app) || _sessionKeyOf(app) != _sessionKey) {
      return const SizedBox.shrink();
    }
    final maxH = MediaQuery.sizeOf(context).height * 0.78;
    final canOpenLocal = _activity.canLocal && app.isAdmin;
    final showSetupHint =
        _activity.setup || _activity.items.any((it) => it.needsSetup);
    final sheetTheme = Theme.of(context).copyWith(
      dividerColor: AveraTokens.stroke,
      colorScheme: Theme.of(context).colorScheme.copyWith(
        primary: pal.accent,
        onPrimary: pal.onAccent,
        surface: pal.bgRaised,
        onSurface: AveraTokens.textPrimary,
        outline: AveraTokens.strokeHi,
        outlineVariant: AveraTokens.stroke,
      ),
    );

    return Theme(
      data: sheetTheme,
      child: ConstrainedBox(
        constraints: BoxConstraints(maxHeight: maxH),
        child: Container(
          decoration: BoxDecoration(
            color: pal.bgRaised,
            borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
            border: const Border(
              top: BorderSide(color: AveraTokens.strokeHi, width: 0.75),
            ),
          ),
          child: SafeArea(
            top: false,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                // Drag handle + header
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 10, 8, 6),
                  child: Column(
                    children: [
                      Container(
                        width: 36,
                        height: 4,
                        decoration: BoxDecoration(
                          color: AveraTokens.strokeHi,
                          borderRadius: BorderRadius.circular(2),
                        ),
                      ),
                      const SizedBox(height: 8),
                      Row(
                        children: [
                          const Expanded(
                            child: Text(
                              '传输进度',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 16,
                                fontWeight: FontWeight.w700,
                                color: AveraTokens.textPrimary,
                              ),
                            ),
                          ),
                          IconButton(
                            tooltip: '刷新',
                            color: AveraTokens.textDim,
                            visualDensity: VisualDensity.compact,
                            onPressed:
                                _loading ? null : () => _load(silent: false),
                            icon: const Icon(Icons.refresh, size: 20),
                          ),
                          IconButton(
                            tooltip: '关闭',
                            color: AveraTokens.textDim,
                            visualDensity: VisualDensity.compact,
                            onPressed: _dismissSelf,
                            icon: const Icon(Icons.close, size: 20),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
                if (_loading && _activity.items.isNotEmpty)
                  LinearProgressIndicator(
                    minHeight: 2,
                    backgroundColor: pal.cardHi,
                    valueColor: AlwaysStoppedAnimation<Color>(pal.accent),
                  ),
                if (_err == null &&
                    (_activity.active > 0 ||
                        _activity.attention > 0 ||
                        showSetupHint))
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        if (_activity.active > 0 || _activity.attention > 0)
                          Wrap(
                            spacing: 8,
                            runSpacing: 6,
                            children: [
                              if (_activity.active > 0)
                                _pill(
                                  '队列 ${_activity.active}',
                                  pal.soft,
                                  pal.ink,
                                  border: pal.ink.withValues(alpha: 0.28),
                                ),
                              if (_activity.attention > 0)
                                _pill(
                                  '待处理 ${_activity.attention}',
                                  AveraTokens.gold.withValues(alpha: 0.14),
                                  AveraTokens.gold,
                                  border: AveraTokens.gold.withValues(
                                    alpha: 0.34,
                                  ),
                                ),
                            ],
                          ),
                        if (showSetupHint) ...[
                          if (_activity.active > 0 || _activity.attention > 0)
                            const SizedBox(height: 8),
                          Container(
                            width: double.infinity,
                            padding: const EdgeInsets.symmetric(
                              horizontal: 10,
                              vertical: 8,
                            ),
                            decoration: BoxDecoration(
                              color: pal.card,
                              borderRadius: BorderRadius.circular(10),
                              border: Border.all(
                                color: AveraTokens.stroke,
                                width: 0.75,
                              ),
                            ),
                            child: const Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Padding(
                                  padding: EdgeInsets.only(top: 1),
                                  child: Icon(
                                    Icons.info_outline,
                                    size: 15,
                                    color: AveraTokens.gold,
                                  ),
                                ),
                                SizedBox(width: 8),
                                Expanded(
                                  child: Text(
                                    '可在下载中心「下载服务」连接账号并选目录。',
                                    maxLines: 3,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontSize: 12,
                                      color: AveraTokens.textDim,
                                    ),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                if (_actionNotice.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
                    child: Container(
                      width: double.infinity,
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 8,
                      ),
                      decoration: BoxDecoration(
                        color: AveraTokens.danger.withValues(alpha: 0.12),
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(
                          color: AveraTokens.danger.withValues(alpha: 0.34),
                          width: 0.75,
                        ),
                      ),
                      child: Text(
                        _actionNotice,
                        maxLines: 3,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 12,
                          color: AveraTokens.danger,
                        ),
                      ),
                    ),
                  ),
                if (_err != null && _activity.items.isNotEmpty)
                  const Padding(
                    padding: EdgeInsets.symmetric(horizontal: 16, vertical: 6),
                    child: Text(
                      '更新失败，当前显示上一次记录，请刷新后再操作。',
                      style: TextStyle(color: AveraTokens.danger, fontSize: 12),
                    ),
                  ),
                Flexible(child: _buildBody(pal, app)),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.fromLTRB(16, 10, 16, 12),
                  decoration: const BoxDecoration(
                    border: Border(
                      top: BorderSide(color: AveraTokens.stroke, width: 0.75),
                    ),
                  ),
                  child: Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      OutlinedButton.icon(
                        style: OutlinedButton.styleFrom(
                          visualDensity: VisualDensity.compact,
                          backgroundColor: pal.soft,
                          foregroundColor: pal.ink,
                          side: BorderSide(
                            color: pal.ink.withValues(alpha: 0.34),
                            width: 0.75,
                          ),
                        ),
                        onPressed:
                            () => Navigator.of(context).pop(_TrayNav.downloads),
                        icon: const Icon(Icons.downloading_outlined, size: 17),
                        label: const Text('下载中心'),
                      ),
                      if (canOpenLocal)
                        OutlinedButton.icon(
                          style: OutlinedButton.styleFrom(
                            visualDensity: VisualDensity.compact,
                            backgroundColor: pal.cardHi,
                            foregroundColor: AveraTokens.textPrimary,
                            side: const BorderSide(
                              color: AveraTokens.strokeHi,
                              width: 0.75,
                            ),
                          ),
                          onPressed:
                              () => Navigator.of(
                                context,
                              ).pop(_TrayNav.localCopies),
                          icon: const Icon(Icons.storage_rounded, size: 17),
                          label: const Text('本地保存管理'),
                        ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildBody(AveraPalette pal, AveraAppState app) {
    if (_loading && _activity.items.isEmpty) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 36),
        child: Center(child: CircularProgressIndicator(color: pal.accent)),
      );
    }
    if (_err != null && _activity.items.isEmpty) {
      final err = _err!;
      return SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(20, 24, 20, 24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              _errTitle(err),
              textAlign: TextAlign.center,
              style: const TextStyle(
                fontSize: 15,
                fontWeight: FontWeight.w600,
                color: AveraTokens.textPrimary,
              ),
            ),
            const SizedBox(height: 6),
            Text(
              _errHint(err),
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 12.5, color: AveraTokens.textDim),
            ),
            if (err != _TrayErr.unauth && err != _TrayErr.forbidden) ...[
              const SizedBox(height: 12),
              OutlinedButton(
                style: OutlinedButton.styleFrom(
                  backgroundColor: pal.cardHi,
                  foregroundColor: AveraTokens.textPrimary,
                  side: const BorderSide(
                    color: AveraTokens.strokeHi,
                    width: 0.75,
                  ),
                ),
                onPressed: _loading ? null : () => _load(silent: false),
                child: const Text('刷新'),
              ),
            ],
          ],
        ),
      );
    }
    if (_activity.items.isEmpty) {
      return const SingleChildScrollView(
        padding: EdgeInsets.fromLTRB(20, 28, 20, 28),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              '当前暂无传输中的任务',
              textAlign: TextAlign.center,
              style: TextStyle(
                fontSize: 14.5,
                fontWeight: FontWeight.w600,
                color: AveraTokens.textPrimary,
              ),
            ),
            SizedBox(height: 6),
            Text(
              '与本机离线分开，完整记录可在下载中心查看。',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          ],
        ),
      );
    }
    return ListView.separated(
      shrinkWrap: true,
      padding: const EdgeInsets.fromLTRB(16, 4, 16, 12),
      itemCount: _activity.items.length,
      separatorBuilder: (_, __) => const SizedBox(height: 8),
      itemBuilder: (_, i) => _buildItemCard(pal, app, _activity.items[i]),
    );
  }

  Widget _buildItemCard(
    AveraPalette pal,
    AveraAppState app,
    _ActivityItem item,
  ) {
    final busyAct = _busyActions[item.busyKey];
    final busy = busyAct != null;
    final ratio = item.progressRatio;
    // Unknown progress is not proof of a running transfer. Use bytes per
    // second only while receiving data. Never parse the translated label.
    final showProgressBar = item.bucket != 'done' &&
        (ratio != null ||
            (item.bucket == 'active' && (item.rateBps ?? 0) > 0));
    final canAct =
        _err == null && (item.isCloud || (_activity.canLocal && app.isAdmin));
    final actionLabels =
        item.isCloud ? _kCloudActionLabels : _kLocalActionLabels;
    final visibleActions =
        canAct
            ? item.actions
                .where(actionLabels.containsKey)
                .toList(growable: false)
            : const <String>[];

    final stats = <String>[
      if (ratio != null && item.bucket != 'done')
        '${(ratio * 100).round()}%',
      if (item.bytesTotal > 0)
        '${_fmtBytes(item.bytesDone)} / ${_fmtBytes(item.bytesTotal)}'
      else if (item.bytesDone > 0)
        '已传 ${_fmtBytes(item.bytesDone)}',
      if (item.rateBps != null && item.rateBps! > 0 && item.bucket == 'active')
        _fmtRate(item.rateBps!),
    ];

    final statusText = item.displayStatus;
    final hideDupSetupTag =
        statusText.contains('等待连接') || statusText.contains('待连接');

    final (statusBg, statusFg, statusBorder) = switch (item.bucket) {
      'done' =>
        item.isCloud
            ? (pal.cardHi, pal.accent2, AveraTokens.strokeHi)
            : (pal.soft, pal.ink, pal.ink.withValues(alpha: 0.3)),
      'attention' => (
        AveraTokens.gold.withValues(alpha: 0.14),
        AveraTokens.gold,
        AveraTokens.gold.withValues(alpha: 0.34),
      ),
      _ => (pal.soft, pal.ink, pal.ink.withValues(alpha: 0.28)),
    };

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            item.title,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 13.5,
              fontWeight: FontWeight.w600,
              color: AveraTokens.textPrimary,
            ),
          ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                item.kindLabel,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 11.5,
                  color: AveraTokens.textFaint,
                ),
              ),
              _pill(statusText, statusBg, statusFg, border: statusBorder),
              if (item.needsSetup && !hideDupSetupTag)
                _pill(
                  '待连接',
                  AveraTokens.gold.withValues(alpha: 0.14),
                  AveraTokens.gold,
                  border: AveraTokens.gold.withValues(alpha: 0.34),
                ),
            ],
          ),
          if (item.detail.isNotEmpty) ...[
            const SizedBox(height: 5),
            Text(
              item.detail,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
            ),
          ],
          if (showProgressBar) ...[
            const SizedBox(height: 8),
            ClipRRect(
              borderRadius: BorderRadius.circular(4),
              child: LinearProgressIndicator(
                value: ratio,
                minHeight: 4,
                backgroundColor: pal.cardHi,
                valueColor: AlwaysStoppedAnimation<Color>(pal.accent),
              ),
            ),
          ],
          if (stats.isNotEmpty) ...[
            const SizedBox(height: 5),
            Wrap(
              spacing: 8,
              runSpacing: 2,
              children: [
                for (final part in stats)
                  Text(
                    part,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 11.5,
                      color: AveraTokens.textDim,
                      fontFeatures: [FontFeature.tabularFigures()],
                    ),
                  ),
              ],
            ),
          ],
          if (visibleActions.isNotEmpty) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                for (final act in visibleActions)
                  OutlinedButton(
                    style: OutlinedButton.styleFrom(
                      visualDensity: VisualDensity.compact,
                      backgroundColor: pal.cardHi,
                      foregroundColor: AveraTokens.textPrimary,
                      side: const BorderSide(
                        color: AveraTokens.strokeHi,
                        width: 0.75,
                      ),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 4,
                      ),
                      minimumSize: const Size(0, 32),
                    ),
                    onPressed: busy ? null : () => _runAction(item, act),
                    child: Text(busyAct == act ? '处理中…' : actionLabels[act]!),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  Widget _pill(String text, Color bg, Color fg, {Color? border}) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2.5),
    decoration: BoxDecoration(
      color: bg,
      borderRadius: BorderRadius.circular(6),
      border: border == null ? null : Border.all(color: border, width: 0.75),
    ),
    child: Text(
      text,
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
      style: TextStyle(color: fg, fontSize: 11.5, fontWeight: FontWeight.w500),
    ),
  );
}
