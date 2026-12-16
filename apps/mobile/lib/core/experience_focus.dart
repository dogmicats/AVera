import 'dart:async';
import 'dart:math';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/widgets.dart';
import 'api_client.dart';

/// Session-scoped coordinator reporting truly visible / active items to
/// `POST /api/v1/experience/focus` so local background organization prioritizes
/// the current viewport and yields during active playback.
class ExperienceFocusCoordinator with WidgetsBindingObserver {
  ExperienceFocusCoordinator._();

  static final ExperienceFocusCoordinator instance = ExperienceFocusCoordinator._();

  static const int _maxVisibleIds = 48;
  static const Duration _scrollDebounce = Duration(milliseconds: 450);
  static const Duration _detailDebounce = Duration(milliseconds: 120);
  static const Duration _renewInterval = Duration(seconds: 18);
  static const Duration _requestTimeout = Duration(seconds: 5);

  final Map<Object, _VisibleTarget> _visibleTargets = {};
  final Map<Object, _DetailFocusEntry> _detailEntries = {};
  final Map<Object, _PlayerFocusEntry> _playerEntries = {};

  bool _observerAttached = false;
  bool _inBackground = false;
  AveraApiClient? _api;
  String _sessionKey = '';
  String _unsupportedSessionKey = '';
  String _viewId = _generateViewId();
  int _generation = 0;
  int _entrySeq = 0;
  int _requestSequence = 0;

  bool _hasActiveLease = false;
  String _lastSentSignature = '';

  Timer? _debounceTimer;
  DateTime? _debounceDeadline;
  Timer? _renewTimer;
  bool _postFrameQueued = false;
  bool _pendingForceRenew = false;

  static String _generateViewId() {
    final rng = Random();
    final ts = DateTime.now().microsecondsSinceEpoch.toRadixString(36);
    final a = rng.nextInt(0x7fffffff).toRadixString(36);
    final b = rng.nextInt(0x7fffffff).toRadixString(36);
    final raw = 'mob_${ts}_${a}_$b';
    return raw.length < 80 ? raw : raw.substring(0, 79);
  }

  void _ensureObserver() {
    if (_observerAttached) return;
    _observerAttached = true;
    final binding = WidgetsBinding.instance;
    binding.addObserver(this);
    final state = binding.lifecycleState;
    _inBackground = _isBackgroundState(state);
  }

  static bool _isBackgroundState(AppLifecycleState? state) =>
      state == AppLifecycleState.paused ||
      state == AppLifecycleState.hidden ||
      state == AppLifecycleState.detached;

  /// Synchronize current server/account session. Any change in `api.sessionKey`
  /// or logout immediately invalidates pending timers and prior-session state.
  void syncSession({
    required AveraApiClient api,
    required bool loggedIn,
  }) {
    _ensureObserver();
    final activeKey =
        (loggedIn && api.isConfigured && api.hasAuth) ? api.sessionKey : '';
    if (activeKey.isEmpty) {
      if (_sessionKey.isNotEmpty || _api != null || _hasActiveLease) {
        _invalidateSession(api: null, sessionKey: '');
      }
      return;
    }
    if (!identical(_api, api) || _sessionKey != activeKey) {
      _invalidateSession(api: api, sessionKey: activeKey);
    }
  }

  void _invalidateSession({
    required AveraApiClient? api,
    required String sessionKey,
  }) {
    _debounceTimer?.cancel();
    _debounceTimer = null;
    _debounceDeadline = null;
    _renewTimer?.cancel();
    _renewTimer = null;
    _generation++;
    _api = api;
    _sessionKey = sessionKey;
    if (_unsupportedSessionKey != sessionKey) {
      _unsupportedSessionKey = '';
    }
    _hasActiveLease = false;
    _lastSentSignature = '';
    _viewId = _generateViewId();
    _visibleTargets.removeWhere((_, v) => v.sessionKey != sessionKey);
    _detailEntries.removeWhere((_, v) => v.sessionKey != sessionKey);
    _playerEntries.removeWhere((_, v) => v.sessionKey != sessionKey);
  }

  void registerVisibleTarget({
    required Object token,
    required int itemId,
    required String sessionKey,
    required BuildContext? Function() contextGetter,
    int priority = 1,
  }) {
    _ensureObserver();
    if (itemId <= 0 || sessionKey.isEmpty) {
      unregisterVisibleTarget(token);
      return;
    }
    final prev = _visibleTargets[token];
    final changed = prev == null ||
        prev.itemId != itemId ||
        prev.priority != priority ||
        prev.sessionKey != sessionKey;
    _visibleTargets[token] = _VisibleTarget(
      itemId: itemId,
      priority: priority,
      sessionKey: sessionKey,
      contextGetter: contextGetter,
    );
    if (changed) {
      scheduleRefresh(delay: _scrollDebounce, shortenOnly: false);
    }
  }

  void unregisterVisibleTarget(Object token) {
    if (_visibleTargets.remove(token) != null) {
      scheduleRefresh(delay: _scrollDebounce, shortenOnly: false);
    }
  }

  void setDetailFocus({
    required Object token,
    required int itemId,
    required String sessionKey,
  }) {
    _ensureObserver();
    if (itemId <= 0 || sessionKey.isEmpty) {
      clearDetailFocus(token);
      return;
    }
    final prev = _detailEntries[token];
    if (prev != null && prev.itemId == itemId && prev.sessionKey == sessionKey) {
      return;
    }
    _detailEntries[token] = _DetailFocusEntry(
      itemId: itemId,
      sessionKey: sessionKey,
      seq: ++_entrySeq,
    );
    scheduleRefresh(delay: _detailDebounce, shortenOnly: true);
  }

  void clearDetailFocus(Object token) {
    if (_detailEntries.remove(token) != null) {
      scheduleRefresh(delay: _detailDebounce, shortenOnly: true);
    }
  }

  void setPlayerFocus({
    required Object token,
    required int? activeId,
    required String sessionKey,
  }) {
    _ensureObserver();
    if (sessionKey.isEmpty) {
      clearPlayerFocus(token);
      return;
    }
    final normalizedId = (activeId != null && activeId > 0) ? activeId : null;
    final prev = _playerEntries[token];
    if (prev != null &&
        prev.activeId == normalizedId &&
        prev.sessionKey == sessionKey) {
      return;
    }
    _playerEntries[token] = _PlayerFocusEntry(
      activeId: normalizedId,
      sessionKey: sessionKey,
      seq: ++_entrySeq,
    );
    scheduleRefresh(delay: _detailDebounce, shortenOnly: true);
  }

  void clearPlayerFocus(Object token) {
    if (_playerEntries.remove(token) != null) {
      scheduleRefresh(delay: _detailDebounce, shortenOnly: true);
    }
  }

  /// Called on scroll notifications to coalesce scroll bursts to 450ms after settle.
  void notifyScrollActivity() {
    if (_inBackground || _sessionKey.isEmpty) return;
    if (_unsupportedSessionKey == _sessionKey) return;
    _armDebounce(_scrollDebounce);
  }

  /// Called on tab switch, overlay toggle, or explicit view replacement.
  void notifyViewChanged() {
    if (_inBackground || _sessionKey.isEmpty) return;
    if (_unsupportedSessionKey == _sessionKey) return;
    scheduleRefresh(delay: _detailDebounce, shortenOnly: true);
  }

  void scheduleRefresh({
    Duration delay = _scrollDebounce,
    bool shortenOnly = false,
  }) {
    if (_inBackground || _sessionKey.isEmpty) return;
    if (_unsupportedSessionKey == _sessionKey) return;

    final now = DateTime.now();
    final targetDeadline = now.add(delay);
    if (_debounceTimer != null && _debounceTimer!.isActive) {
      final existing = _debounceDeadline;
      if (existing != null) {
        if (shortenOnly && !targetDeadline.isBefore(existing)) {
          return;
        }
        if (!shortenOnly && existing.isBefore(targetDeadline)) {
          return;
        }
      }
    }
    _armDebounce(delay);
  }

  void _armDebounce(Duration delay) {
    _debounceTimer?.cancel();
    _debounceDeadline = DateTime.now().add(delay);
    final gen = _generation;
    _debounceTimer = Timer(delay, () {
      _debounceTimer = null;
      _debounceDeadline = null;
      if (gen != _generation || _inBackground) return;
      _measureAndFlushSoon(forceRenew: false);
    });
  }

  void _armRenewTimer() {
    _renewTimer?.cancel();
    if (_inBackground ||
        _sessionKey.isEmpty ||
        _unsupportedSessionKey == _sessionKey) {
      _renewTimer = null;
      return;
    }
    final gen = _generation;
    _renewTimer = Timer(_renewInterval, () {
      _renewTimer = null;
      if (gen != _generation || _inBackground) return;
      _measureAndFlushSoon(forceRenew: true);
    });
  }

  void _measureAndFlushSoon({required bool forceRenew}) {
    final phase = SchedulerBinding.instance.schedulerPhase;
    if (phase == SchedulerPhase.idle) {
      _flush(forceRenew: forceRenew);
      return;
    }
    _pendingForceRenew = _pendingForceRenew || forceRenew;
    if (_postFrameQueued) return;
    _postFrameQueued = true;
    final gen = _generation;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _postFrameQueued = false;
      final force = _pendingForceRenew;
      _pendingForceRenew = false;
      if (gen != _generation || _inBackground) return;
      _flush(forceRenew: force);
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (_isBackgroundState(state)) {
      if (_inBackground) return;
      _inBackground = true;
      _debounceTimer?.cancel();
      _debounceTimer = null;
      _debounceDeadline = null;
      _renewTimer?.cancel();
      _renewTimer = null;
      _clearLeaseIfActive();
    } else if (state == AppLifecycleState.resumed) {
      if (!_inBackground) return;
      _inBackground = false;
      if (_sessionKey.isNotEmpty && _unsupportedSessionKey != _sessionKey) {
        scheduleRefresh(delay: _detailDebounce, shortenOnly: true);
      }
    }
  }

  void _clearLeaseIfActive() {
    if (!_hasActiveLease) return;
    final api = _api;
    final key = _sessionKey;
    _hasActiveLease = false;
    _lastSentSignature = '';
    if (api == null || key.isEmpty || _unsupportedSessionKey == key) return;
    if (!api.isConfigured || !api.hasAuth || api.sessionKey != key) {
      _invalidateSession(api: null, sessionKey: '');
      return;
    }
    unawaited(_postSnapshot(
      api: api,
      sessionKey: key,
      generation: _generation,
      viewId: _viewId,
      snapshot: const _FocusSnapshot.empty(),
    ));
  }

  void _flush({required bool forceRenew}) {
    if (_inBackground) return;
    final api = _api;
    final key = _sessionKey;
    if (api == null || key.isEmpty) {
      _renewTimer?.cancel();
      _renewTimer = null;
      return;
    }
    if (!api.isConfigured || !api.hasAuth || api.sessionKey != key) {
      _invalidateSession(api: null, sessionKey: '');
      return;
    }
    if (_unsupportedSessionKey == key) {
      _renewTimer?.cancel();
      _renewTimer = null;
      return;
    }

    final snapshot = _computeSnapshot(key);
    if (!snapshot.hasContent) {
      _renewTimer?.cancel();
      _renewTimer = null;
      _clearLeaseIfActive();
      return;
    }

    if (!forceRenew && _hasActiveLease && snapshot.signature == _lastSentSignature) {
      if (_renewTimer == null || !_renewTimer!.isActive) {
        _armRenewTimer();
      }
      return;
    }

    _lastSentSignature = snapshot.signature;
    _hasActiveLease = true;
    _armRenewTimer();
    unawaited(_postSnapshot(
      api: api,
      sessionKey: key,
      generation: _generation,
      viewId: _viewId,
      snapshot: snapshot,
    ));
  }

  _FocusSnapshot _computeSnapshot(String activeSessionKey) {
    // 1. Active playback pauses background compute with highest priority.
    _PlayerFocusEntry? activePlayer;
    for (final entry in _playerEntries.values) {
      if (entry.sessionKey != activeSessionKey) continue;
      if (activePlayer == null || entry.seq > activePlayer.seq) {
        activePlayer = entry;
      }
    }
    if (activePlayer != null) {
      return _FocusSnapshot(
        visibleIds: const <int>[],
        activeId: activePlayer.activeId,
        playing: true,
      );
    }

    // 2. Active detail item if currently open on top route.
    _DetailFocusEntry? activeDetail;
    for (final entry in _detailEntries.values) {
      if (entry.sessionKey != activeSessionKey) continue;
      if (activeDetail == null || entry.seq > activeDetail.seq) {
        activeDetail = entry;
      }
    }

    // 3. Measure only mounted, non-occluded, on-screen visible targets.
    final measured = <_MeasuredTarget>[];
    final staleTokens = <Object>[];
    _visibleTargets.forEach((token, target) {
      if (target.sessionKey != activeSessionKey) return;
      final ctx = target.contextGetter();
      if (ctx == null || !ctx.mounted) {
        staleTokens.add(token);
        return;
      }
      final rect = _measureVisibleRect(ctx);
      if (rect == null) return;
      measured.add(_MeasuredTarget(
        itemId: target.itemId,
        priority: target.priority,
        top: rect.top,
        left: rect.left,
      ));
    });
    for (final token in staleTokens) {
      _visibleTargets.remove(token);
    }

    measured.sort((a, b) {
      final p = a.priority.compareTo(b.priority);
      if (p != 0) return p;
      final rowA = (a.top / 36.0).floor();
      final rowB = (b.top / 36.0).floor();
      if (rowA != rowB) return rowA.compareTo(rowB);
      return a.left.compareTo(b.left);
    });

    final visibleIds = <int>[];
    final seen = <int>{};
    for (final m in measured) {
      if (m.itemId <= 0) continue;
      if (seen.add(m.itemId)) {
        visibleIds.add(m.itemId);
        if (visibleIds.length >= _maxVisibleIds) break;
      }
    }

    return _FocusSnapshot(
      visibleIds: visibleIds,
      activeId: activeDetail?.itemId,
      playing: false,
    );
  }

  static Rect? _measureVisibleRect(BuildContext context) {
    if (!context.mounted) return null;
    final renderObj = context.findRenderObject();
    if (renderObj is! RenderBox || !renderObj.attached || !renderObj.hasSize) {
      return null;
    }
    final size = renderObj.size;
    if (size.width <= 1 || size.height <= 1) return null;

    // First walk ancestors to reject inactive IndexedStack / Offstage / invisible subtrees
    // before performing coordinate transforms, and collect enclosing viewports.
    final viewports = <RenderBox>[];
    RenderBox? rootBox;
    RenderObject? child = renderObj;
    RenderObject? ancestor = renderObj.parent;
    while (ancestor != null) {
      if (ancestor is RenderOffstage && ancestor.offstage) {
        return null;
      }
      if (ancestor is RenderIndexedStack) {
        final activeIndex = ancestor.index;
        if (activeIndex == null) return null;
        var idx = 0;
        RenderBox? cursor = ancestor.firstChild;
        RenderBox? activeChild;
        while (cursor != null) {
          if (idx == activeIndex) {
            activeChild = cursor;
            break;
          }
          cursor = ancestor.childAfter(cursor);
          idx++;
        }
        if (!identical(activeChild, child)) {
          return null;
        }
      }
      if (ancestor is RenderOpacity && ancestor.opacity <= 0.01) {
        return null;
      }
      if (ancestor is RenderSliverOpacity && ancestor.opacity <= 0.01) {
        return null;
      }
      if (ancestor is RenderAnimatedOpacity && ancestor.opacity.value <= 0.01) {
        return null;
      }
      if (ancestor is RenderSliverAnimatedOpacity &&
          ancestor.opacity.value <= 0.01) {
        return null;
      }
      if (ancestor is RenderBox && ancestor.attached && ancestor.hasSize) {
        rootBox = ancestor;
        if (ancestor is RenderAbstractViewport) {
          viewports.add(ancestor);
        }
      }
      child = ancestor;
      ancestor = ancestor.parent;
    }

    final topLeft = renderObj.localToGlobal(Offset.zero);
    final bottomRight = renderObj.localToGlobal(Offset(size.width, size.height));
    if (!topLeft.dx.isFinite ||
        !topLeft.dy.isFinite ||
        !bottomRight.dx.isFinite ||
        !bottomRight.dy.isFinite) {
      return null;
    }

    var visible = Rect.fromPoints(topLeft, bottomRight);
    if (visible.isEmpty) return null;

    for (final vp in viewports) {
      final vpOrigin = vp.localToGlobal(Offset.zero);
      if (vpOrigin.dx.isFinite && vpOrigin.dy.isFinite) {
        visible = visible.intersect(vpOrigin & vp.size);
        if (visible.isEmpty) return null;
      }
    }

    if (rootBox != null && !rootBox.size.isEmpty) {
      visible = visible.intersect(Offset.zero & rootBox.size);
      if (visible.isEmpty) return null;
    }

    final minW = min(16.0, size.width * 0.2);
    final minH = min(16.0, size.height * 0.2);
    if (visible.width < minW || visible.height < minH) {
      return null;
    }
    return visible;
  }

  Future<void> _postSnapshot({
    required AveraApiClient api,
    required String sessionKey,
    required int generation,
    required String viewId,
    required _FocusSnapshot snapshot,
  }) async {
    if (generation != _generation) return;
    if (!api.isConfigured || !api.hasAuth || api.sessionKey != sessionKey) {
      return;
    }
    final sequence = ++_requestSequence;
    try {
      await api.postJson(
        '/api/v1/experience/focus',
        body: {
          'view_id': viewId,
          'sequence': sequence,
          'visible_ids': snapshot.visibleIds,
          'active_id': snapshot.activeId,
          'nearby_ids': const <int>[],
          'playing': snapshot.playing,
        },
        timeout: _requestTimeout,
      );
    } on ApiException catch (e) {
      if (generation == _generation &&
          (e.statusCode == 404 || e.statusCode == 405 || e.statusCode == 501)) {
        _unsupportedSessionKey = sessionKey;
        _hasActiveLease = false;
        _renewTimer?.cancel();
        _renewTimer = null;
      }
    } catch (_) {
      // Silent degrade on offline / unreachable / incompatible server.
    }
  }
}

/// Lightweight boundary that observes scroll notifications and propagates
/// occlusion state (e.g. inactive tab or full-screen slide-over drawer) to
/// descendant [ExperienceFocusItem] widgets without affecting layout.
class ExperienceFocusBoundary extends StatelessWidget {
  const ExperienceFocusBoundary({
    super.key,
    this.occluded = false,
    required this.child,
  });

  final bool occluded;
  final Widget child;

  static bool isOccludedOf(BuildContext context) {
    final scope =
        context.dependOnInheritedWidgetOfExactType<_ExperienceFocusScope>();
    return scope?.occluded ?? false;
  }

  @override
  Widget build(BuildContext context) {
    final parentOccluded = isOccludedOf(context);
    final effectiveOccluded = occluded || parentOccluded;
    return _ExperienceFocusScope(
      occluded: effectiveOccluded,
      child: NotificationListener<ScrollNotification>(
        onNotification: (notification) {
          if (!effectiveOccluded &&
              (notification is ScrollStartNotification ||
                  notification is ScrollUpdateNotification ||
                  notification is ScrollEndNotification ||
                  notification is UserScrollNotification)) {
            ExperienceFocusCoordinator.instance.notifyScrollActivity();
          }
          return false;
        },
        child: child,
      ),
    );
  }
}

class _ExperienceFocusScope extends InheritedWidget {
  const _ExperienceFocusScope({
    required this.occluded,
    required super.child,
  });

  final bool occluded;

  @override
  bool updateShouldNotify(covariant _ExperienceFocusScope oldWidget) =>
      occluded != oldWidget.occluded;
}

/// Zero-layout wrapper registering a media card or hero banner for lightweight
/// visibility measurement on the active route.
class ExperienceFocusItem extends StatefulWidget {
  const ExperienceFocusItem({
    super.key,
    required this.itemId,
    required this.api,
    required this.loggedIn,
    this.priority = 1,
    required this.child,
  });

  final int itemId;
  final AveraApiClient api;
  final bool loggedIn;
  final int priority;
  final Widget child;

  @override
  State<ExperienceFocusItem> createState() => _ExperienceFocusItemState();
}

class _ExperienceFocusItemState extends State<ExperienceFocusItem> {
  final Object _token = Object();
  bool _registered = false;
  bool _routeCurrent = true;
  bool _occluded = false;
  String _lastSessionKey = '';

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _routeCurrent = ModalRoute.of(context)?.isCurrent ?? true;
    _occluded = ExperienceFocusBoundary.isOccludedOf(context);
    _sync();
  }

  @override
  void didUpdateWidget(covariant ExperienceFocusItem oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.itemId != oldWidget.itemId ||
        widget.priority != oldWidget.priority ||
        widget.loggedIn != oldWidget.loggedIn ||
        !identical(widget.api, oldWidget.api) ||
        widget.api.sessionKey != _lastSessionKey) {
      _sync();
    }
  }

  void _sync() {
    _lastSessionKey = widget.api.sessionKey;
    ExperienceFocusCoordinator.instance.syncSession(
      api: widget.api,
      loggedIn: widget.loggedIn,
    );
    if (widget.loggedIn &&
        widget.itemId > 0 &&
        _routeCurrent &&
        !_occluded &&
        widget.api.isConfigured &&
        widget.api.hasAuth) {
      ExperienceFocusCoordinator.instance.registerVisibleTarget(
        token: _token,
        itemId: widget.itemId,
        sessionKey: widget.api.sessionKey,
        contextGetter: () => mounted ? context : null,
        priority: widget.priority,
      );
      _registered = true;
    } else if (_registered) {
      ExperienceFocusCoordinator.instance.unregisterVisibleTarget(_token);
      _registered = false;
    }
  }

  @override
  void dispose() {
    if (_registered) {
      ExperienceFocusCoordinator.instance.unregisterVisibleTarget(_token);
      _registered = false;
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}

class _VisibleTarget {
  const _VisibleTarget({
    required this.itemId,
    required this.priority,
    required this.sessionKey,
    required this.contextGetter,
  });

  final int itemId;
  final int priority;
  final String sessionKey;
  final BuildContext? Function() contextGetter;
}

class _DetailFocusEntry {
  const _DetailFocusEntry({
    required this.itemId,
    required this.sessionKey,
    required this.seq,
  });

  final int itemId;
  final String sessionKey;
  final int seq;
}

class _PlayerFocusEntry {
  const _PlayerFocusEntry({
    required this.activeId,
    required this.sessionKey,
    required this.seq,
  });

  final int? activeId;
  final String sessionKey;
  final int seq;
}

class _MeasuredTarget {
  const _MeasuredTarget({
    required this.itemId,
    required this.priority,
    required this.top,
    required this.left,
  });

  final int itemId;
  final int priority;
  final double top;
  final double left;
}

class _FocusSnapshot {
  const _FocusSnapshot({
    required this.visibleIds,
    required this.activeId,
    required this.playing,
  });

  const _FocusSnapshot.empty()
      : visibleIds = const <int>[],
        activeId = null,
        playing = false;

  final List<int> visibleIds;
  final int? activeId;
  final bool playing;

  bool get hasContent =>
      visibleIds.isNotEmpty || activeId != null || playing;

  String get signature =>
      '${playing ? 1 : 0}|${activeId ?? ''}|${visibleIds.join(',')}';
}
