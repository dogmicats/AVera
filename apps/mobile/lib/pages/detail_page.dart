import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../widgets/tonight.dart';
import '../widgets/source_finder.dart';
import 'site_rules.dart';
import '../core/experience_focus.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../core/playback_progress.dart';
import '../core/story_export.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/fx.dart';
import '../widgets/glass_kit.dart';
import '../widgets/local_copies.dart';
import '../widgets/source_correction_sheet.dart';
import '../widgets/mark_badges.dart';
import '../widgets/personal_tags.dart';
import '../widgets/poster_card.dart';
import '../widgets/saved_range.dart';
import '../widgets/stills_wall.dart';
import 'image_viewer_page.dart';
import 'field_refresh_page.dart';
import 'library_page.dart';
import 'player_page.dart';

/// Core Page #3: Film Detail Page (1:1 fidelity to amane-hap DetailPage.ets + DESIGN_UI_RULES §2.1).
///
/// Strict invariants enforced:
/// 1. Dynamic Ambient Glass (450ms transition using `detail.palette.dominant/secondary`).
/// 2. Two-line Resume CTA (`继续播放` + `MM:SS 起`) + secondary `⏮ 从头` glass button when resumable.
/// 3. `_startAt` single-consumption intent: cleared once consumed AND cleared when closing version sheet!
/// 4. NO anti-spoiler collapse on Plot Chapters Timeline!
/// 5. Trailers hidden by default unless `capabilities.trailersEnabled && detail.trailers.isNotEmpty`.
/// 6. Annotations / highlights jump directly with `file_key` for multi-version accuracy.
class DetailPage extends StatefulWidget {
  const DetailPage({
    super.key,
    required this.canonicalKey,
    this.previewItem,
    this.initialStartSec = -1,
    this.initialFileKey = '',
    this.chooseSceneVersion = false,
    this.focusSourceId = 0,
    this.fromSourceReview = false,
    this.autoPlayOnEnter = false,
  });

  final String canonicalKey;
  final MediaItem? previewItem;
  final double initialStartSec;
  final String initialFileKey;
  final bool chooseSceneVersion;
  final int focusSourceId;
  final bool fromSourceReview;
  final bool autoPlayOnEnter;

  @override
  State<DetailPage> createState() => _DetailPageState();
}

class _DetailPageState extends State<DetailPage> {
  MediaDetail? _detail;
  List<PlotChapter> _chapters = const [];
  List<MediaItem> _similar = const [];
  String _defaultFileKey = '';
  bool _loading = true;
  bool _plotExpanded = false;
  bool _rescraping = false;
  bool _autoPlayConsumed = false;
  bool _userPickedVersion = false;
  String _error = '';
  int _loadSeq = 0;
  int _jumpRequest = 0;
  int _progressRefreshSeq = 0;
  int _bookmarkSeq = 0;
  String _bookmarkBusyKey = '';
  bool _bookmarkSheetOpen = false;
  String _loadedScopeKey = '';
  final Object _focusToken = Object();
  bool _focusRegistered = false;
  bool _routeCurrent = true;
  bool _storyCapKnown = false;
  bool _storyCapEnabled = false;
  List<String> _cachedStoryStyles = const [];
  int _removeSeq = 0;
  bool _removingMetadata = false;
  bool _undoingMetadata = false;
  bool _metadataRemoved = false;
  int _removedItemId = 0;
  String _removedTitle = '';
  String _removedOriginSummary = '';
  String _removedScopeKey = '';
  String _undoKey = '';
  DateTime? _undoExpiresAt;
  Timer? _undoTimer;
  int _undoSecondsLeft = 0;
  bool _removeMenuOpen = false;
  String _loadedCanonicalKey = '';

  /// Single-consumption play start intent (`-1` = resume position, `>= 0` = explicit start).
  double _startAt = -1;

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  String _removeScopeKey(AveraAppState app) =>
      '${_scopeKey(app)}|${app.isAdmin ? 1 : 0}|${widget.canonicalKey}';

  void _invalidateRemovalTokens({bool clearRemovedView = false}) {
    _removeSeq++;
    _undoTimer?.cancel();
    _undoTimer = null;
    _undoKey = '';
    _undoExpiresAt = null;
    _undoSecondsLeft = 0;
    _removingMetadata = false;
    _undoingMetadata = false;
    if (clearRemovedView) {
      _metadataRemoved = false;
      _removedItemId = 0;
      _removedTitle = '';
      _removedOriginSummary = '';
      _removedScopeKey = '';
    }
  }

  int get _currentItemId {
    if (_metadataRemoved) return 0;
    final id = _detail?.item.id ?? widget.previewItem?.id ?? 0;
    return id > 0 ? id : 0;
  }

  void _syncDetailFocus(AveraAppState app) {
    ExperienceFocusCoordinator.instance.syncSession(
      api: app.api,
      loggedIn: app.isLoggedIn,
    );
    final itemId = _currentItemId;
    if (app.isLoggedIn && _routeCurrent && itemId > 0) {
      ExperienceFocusCoordinator.instance.setDetailFocus(
        token: _focusToken,
        itemId: itemId,
        sessionKey: app.api.sessionKey,
      );
      _focusRegistered = true;
    } else if (_focusRegistered) {
      ExperienceFocusCoordinator.instance.clearDetailFocus(_focusToken);
      _focusRegistered = false;
    }
  }

  @override
  void initState() {
    super.initState();
    _startAt = widget.initialStartSec;
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _routeCurrent = ModalRoute.of(context)?.isCurrent ?? true;
    if (!_routeCurrent) {
      _jumpRequest++;
      if (!_bookmarkSheetOpen) {
        _bookmarkSeq++;
        _bookmarkBusyKey = '';
      }
      if (!_removeMenuOpen) {
        _invalidateRemovalTokens();
      }
      if (widget.focusSourceId > 0) _autoPlayConsumed = true;
    }
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      _syncDetailFocus(app);
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _loadedCanonicalKey = '';
      _jumpRequest++;
      _bookmarkSeq++;
      _bookmarkBusyKey = '';
      _invalidateRemovalTokens(clearRemovedView: true);
      _autoPlayConsumed = true;
      _startAt = -1;
      _loadSeq++;
      _progressRefreshSeq++;
      _detail = null;
      _chapters = const [];
      _similar = const [];
      _defaultFileKey = '';
      _userPickedVersion = false;
      _storyCapKnown = false;
      _storyCapEnabled = false;
      _cachedStoryStyles = const [];
      _error = '';
      _loading = app.isLoggedIn;
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _load();
        });
      }
    } else if (_removedScopeKey.isNotEmpty &&
        (!app.isLoggedIn ||
            !app.isAdmin ||
            _removedScopeKey != _removeScopeKey(app))) {
      _invalidateRemovalTokens(clearRemovedView: !app.isLoggedIn);
    }
    _syncDetailFocus(app);
  }

  @override
  void didUpdateWidget(covariant DetailPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.canonicalKey != oldWidget.canonicalKey) {
      _loadedCanonicalKey = '';
      _jumpRequest++;
      _bookmarkSeq++;
      _bookmarkBusyKey = '';
      _invalidateRemovalTokens(clearRemovedView: true);
      _loadSeq++;
      _progressRefreshSeq++;
      _detail = null;
      _chapters = const [];
      _similar = const [];
      _defaultFileKey = '';
      _userPickedVersion = false;
      _storyCapKnown = false;
      _storyCapEnabled = false;
      _cachedStoryStyles = const [];
      _startAt = widget.initialStartSec;
      _autoPlayConsumed = false;
      _error = '';
      _loading = true;
      _syncDetailFocus(AveraAppScope.of(context));
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    } else if (widget.previewItem?.id != oldWidget.previewItem?.id) {
      _syncDetailFocus(AveraAppScope.of(context));
    }
  }

  @override
  void dispose() {
    _bookmarkSeq++;
    _invalidateRemovalTokens(clearRemovedView: true);
    if (_focusRegistered) {
      ExperienceFocusCoordinator.instance.clearDetailFocus(_focusToken);
      _focusRegistered = false;
    }
    super.dispose();
  }

  String _resolvePlayableUrl(AveraAppState app, MediaDetail d, MediaSource src) {
    final offline = app.findOfflineTask(d.item.canonicalKey, src.fileKey);
    if (offline != null &&
        offline.status == 'done' &&
        offline.localPath.isNotEmpty) {
      return offline.localPath;
    }
    if (!src.isOnline) return '';
    return src.playDirect.isNotEmpty ? src.playDirect : src.playRemux;
  }

  bool _isSourcePlayable(AveraAppState app, MediaDetail d, MediaSource src) =>
      _resolvePlayableUrl(app, d, src).isNotEmpty;

  PlaybackPlan _resolvePrimaryPlayPlan(
    AveraAppState app, MediaDetail d, {String requested = ''}
  ) => d.planPlayback(
    requested: requested,
    defaultKey: _defaultFileKey,
    pickedHere: _userPickedVersion,
    playable: (source) => _isSourcePlayable(app, d, source),
  );

  bool _finderOpen = false;

  bool _hasSniffCode(MediaDetail d) {
    final code = d.item.canonicalKey.trim();
    return !const {'cn_selfie', 'clip', 'comic_3d'}.contains(d.contentType) &&
        code.isNotEmpty && !code.toUpperCase().startsWith('NONSTD-') &&
        RegExp(r'^[A-Za-z0-9][A-Za-z0-9_.-]{1,95}$').hasMatch(code);
  }

  Future<void> _findSource(MediaDetail d) async {
    final app = AveraAppScope.of(context);
    if (_finderOpen || d.item.id <= 0 || !app.isLoggedIn || _loadedScopeKey != _scopeKey(app)) return;
    final bound = _scopeKey(app);
    final canSearch = _hasSniffCode(d);
    _finderOpen = true;
    var changed = false;
    var repair = false;
    try {
      await showModalBottomSheet<void>(
        context: context,
        backgroundColor: AveraTokens.bgRoot,
        isScrollControlled: true,
        useSafeArea: true,
        enableDrag: false,
        builder: (sheet) => SourceFinderSheet(
          itemId: d.item.id,
          code: canSearch ? d.item.canonicalKey.trim() : d.item.number.trim(),
          title: d.item.title,
          canSniff: canSearch && !d.sources.any((s) => s.isOnline),
          onChanged: () => changed = true,
          onRepair: () {
            if (_scopeKey(app) != bound || ModalRoute.of(sheet)?.isCurrent != true) return;
            repair = true;
            Navigator.of(sheet).pop();
          },
        ),
      );
    } finally {
      _finderOpen = false;
    }
    if (!mounted || !app.isLoggedIn || bound != _scopeKey(app) || _detail?.item.id != d.item.id) return;
    if (changed) {
      _autoPlayConsumed = true;
      // After an explicit reassignment a stale playable response is unsafe to reuse.
      _detail = null;
      _defaultFileKey = '';
      _userPickedVersion = false;
      await _load();
    }
    if (!mounted || !app.isLoggedIn || bound != _scopeKey(app) || _detail?.item.id != d.item.id) return;
    if (repair && app.isAdmin) {
      await Navigator.of(context).push(
        MaterialPageRoute<void>(builder: (_) => const SiteRulesPage(group: '资源嗅探')),
      );
    }
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    final reqKey = widget.canonicalKey;
    _loadedScopeKey = reqScope;
    if (!app.isLoggedIn) {
      _loadSeq++;
      setState(() {
        _loadedCanonicalKey = '';
        _storyCapKnown = false;
        _storyCapEnabled = false;
        _cachedStoryStyles = const [];
        _loading = false;
        _error = '';
      });
      _syncDetailFocus(app);
      return;
    }
    final seq = ++_loadSeq;
    setState(() {
      _loading = _detail == null;
      _error = '';
    });
    try {
      final previewId = widget.previewItem?.id ?? 0;
      bool isStillActive() {
        if (!mounted) return false;
        final cur = AveraAppScope.of(context);
        return seq == _loadSeq &&
            !_metadataRemoved &&
            widget.canonicalKey == reqKey &&
            _scopeKey(cur) == reqScope &&
            cur.isLoggedIn;
      }

      // Start auxiliary calls in parallel, but render the detail body as soon as getItemDetail resolves.
      final detailFuture = app.api.getItemDetail(reqKey);
      final chaptersFuture = app.api.getChapters(reqKey).catchError((_) => <PlotChapter>[]);
      final similarFuture = app.api.getSimilarItems(reqKey).catchError((_) => <MediaItem>[]);
      final choiceFuture = app.api.getStreamChoice(reqKey).catchError((_) => '');
      final previewCapFuture = previewId > 0
          ? app.api
              .getExperienceCapabilities(previewId)
              .then<Map<String, dynamic>?>((v) => v)
              .catchError((_) => null)
          : null;

      final d = await detailFuture;
      if (!isStillActive()) return;
      final currentApp = AveraAppScope.of(context);
      setState(() {
        _detail = d;
        _loadedCanonicalKey = reqKey;
        _defaultFileKey = d.sourceByKey(_defaultFileKey)?.fileKey ?? '';
        _loading = false;
      });
      _syncDetailFocus(currentApp);

      void applyCap(Map<String, dynamic>? expCap) {
        if (!isStillActive()) return;
        final parsedCap = _parseStoryCapabilities(expCap);
        setState(() {
          _storyCapKnown = parsedCap.known;
          _storyCapEnabled = parsedCap.storyEnabled;
          _cachedStoryStyles = parsedCap.cachedStyles;
        });
      }

      if (d.item.id > 0 && d.item.id != previewId) {
        unawaited(
          app.api
              .getExperienceCapabilities(d.item.id)
              .then<Map<String, dynamic>?>((v) => v)
              .catchError((_) => null)
              .then(applyCap),
        );
      } else if (previewCapFuture != null) {
        unawaited(previewCapFuture.then(applyCap));
      } else {
        applyCap(null);
      }

      unawaited(chaptersFuture.then((rows) {
        if (!isStillActive()) return;
        setState(() => _chapters = rows);
      }));
      unawaited(similarFuture.then((rows) {
        if (!isStillActive()) return;
        setState(() => _similar = rows);
      }));
      unawaited(choiceFuture.then((rawChoice) {
        if (!isStillActive()) return;
        final choice = normalizeMediaFileKey(rawChoice);
        if (choice.isNotEmpty) {
          setState(() => _defaultFileKey = choice);
        }
      }));
      if (!_autoPlayConsumed && _routeCurrent && widget.focusSourceId > 0) {
        _autoPlayConsumed = true;
        final found =
            d.sources.any((src) => src.matchesSourceId(widget.focusSourceId));
        _showVersionSheet(
          notice: widget.fromSourceReview
              ? (found ? '已标出要核对的文件。' : '这份文件暂不可用，片库记录仍保留。')
              : found
              ? (d.hasPartSources ? '这次更新的分段或文件已标出。' : '这次更新的版本已标出。')
              : (d.hasPartSources
                  ? '这次更新的分段或文件暂不可用，可查看其他文件。'
                  : '这次更新的版本暂不可用，可查看其他版本。'),
          focusSourceId: widget.focusSourceId,
        );
      } else if (widget.autoPlayOnEnter && !_autoPlayConsumed && _routeCurrent) {
        _autoPlayConsumed = true;
        if (d.sources.isEmpty) return;
        if (widget.initialFileKey.isNotEmpty) {
          _playExplicitTarget(
            sec: _startAt >= 0 ? _startAt : null,
            fileKey: widget.initialFileKey,
          );
        } else if (_startAt >= 0) {
          _playAt(_startAt, choose: widget.chooseSceneVersion);
        } else {
          _triggerPlay(fromStart: false);
        }
      }
    } catch (_) {
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq || _scopeKey(currentApp) != reqScope) return;
      setState(() {
        _loading = false;
        _error = '请检查网络连接后重试';
      });
    }
  }

  void _triggerPlay({required bool fromStart}) =>
      _playExplicitTarget(sec: fromStart ? 0 : null);

  Future<void> _playAt(double sec, {String fileKey = '', bool choose = false}) async {
    if (!sec.isFinite || sec < 0) return;
    if (fileKey.trim().isNotEmpty) {
      _playExplicitTarget(sec: sec, fileKey: fileKey);
      return;
    }
    final app = AveraAppScope.of(context);
    final d = _detail;
    if (d == null || !app.isLoggedIn || _loadedScopeKey != _scopeKey(app)) return;
    final seq = ++_jumpRequest;
    final scope = _scopeKey(app);
    _startAt = -1;
    String key = '';
    if (!choose && d.item.id > 0) {
      try {
        final res = await app.api.getJson('/api/v1/memories/${d.item.id}/chapter-target',
            timeout: const Duration(seconds: 10));
        key = '${res['file_key'] ?? ''}'.trim();
      } catch (_) {
        // Keep the target time visible. No guess based on the preferred cut.
      }
    }
    if (!mounted || !_routeCurrent || seq != _jumpRequest ||
        !identical(d, _detail) || !app.isLoggedIn || scope != _scopeKey(app)) {
      return;
    }
    if (RegExp(r'^f[1-9]\d*$').hasMatch(key) &&
        d.sources.length == 1 && d.sourceByKey(key) != null) {
      _playExplicitTarget(sec: sec, fileKey: key);
      return;
    }
    _showVersionSheet(
      notice: d.hasPartSources
          ? '原分段或版本未确定。选择一个文件从 ${clock(sec)} 播放，仅这次使用。'
          : '原版本未确定。选择一个版本从 ${clock(sec)} 播放，仅这次使用。',
      chapterStart: sec,
    );
  }

  String _chapterBusyKey(PlotChapter ch) =>
      '${ch.idx}:${ch.startMs}:${ch.endMs}';

  Future<void> _bookmarkChapter(PlotChapter ch) async {
    final app = AveraAppScope.of(context);
    final d = _detail;
    if (!app.isLoggedIn) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('请先登录后再收藏章节。')),
      );
      return;
    }
    if (d == null || d.item.id <= 0 || _loadedScopeKey != _scopeKey(app)) {
      return;
    }
    if (_bookmarkBusyKey.isNotEmpty) return;
    if (ch.startMs < 0 || ch.endMs <= ch.startMs) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('该章节起止时间不完整，请刷新页面并核对后再试。')),
      );
      return;
    }

    final busyKey = _chapterBusyKey(ch);
    final seq = ++_bookmarkSeq;
    final scope = _scopeKey(app);
    final itemId = d.item.id;
    final canonicalKey = widget.canonicalKey;

    bool isAlive({bool allowSheet = false}) {
      if (!mounted || seq != _bookmarkSeq) return false;
      if (!allowSheet) {
        final route = ModalRoute.of(context);
        if (route != null && !route.isCurrent) return false;
      }
      if (!identical(d, _detail) || widget.canonicalKey != canonicalKey) {
        return false;
      }
      final cur = AveraAppScope.of(context);
      return cur.isLoggedIn && _scopeKey(cur) == scope;
    }

    setState(() => _bookmarkBusyKey = busyKey);
    String? nextAction;
    try {
      final lookup = await fetchChapterTargetSourceId(
        api: app.api,
        itemId: itemId,
        isAlive: () => isAlive(),
      );
      if (!mounted || lookup.stale || !isAlive()) return;

      int? sourceId = lookup.sourceId;
      if (lookup.hasError) {
        _bookmarkSheetOpen = true;
        try {
          nextAction = await showSavedRangeNoticeSheet(
            context: context,
            title: lookup.isAuthError
                ? '暂无法收藏本章'
                : (lookup.isConflict ? '章节或版本已变动' : '暂时无法确认章节版本'),
            message: lookup.errorMessage,
            primaryLabel: lookup.isAuthError
                ? null
                : (lookup.isConflict ? '刷新页面' : '重试'),
            primaryAction: lookup.isAuthError
                ? null
                : (lookup.isConflict ? 'refresh' : 'retry'),
            secondaryLabel:
                lookup.isConflict || lookup.isAuthError ? null : '刷新页面',
            secondaryAction:
                lookup.isConflict || lookup.isAuthError ? null : 'refresh',
          );
        } finally {
          _bookmarkSheetOpen = false;
        }
        return;
      }

      if (sourceId == null) {
        final options = <SavedRangeSourceOption>[];
        for (final src in d.sources) {
          final sid = verifiedSourceIdFor(src);
          if (sid == null) continue;
          if (!_isSourcePlayable(app, d, src)) continue;
          final off = app.findOfflineTask(d.item.canonicalKey, src.fileKey);
          final cached = off != null &&
              off.status == 'done' &&
              off.localPath.isNotEmpty;
          options.add(
            SavedRangeSourceOption(
              source: src,
              sourceId: sid,
              isCached: cached,
            ),
          );
        }
        if (options.isEmpty) {
          _bookmarkSheetOpen = true;
          try {
            nextAction = await showSavedRangeNoticeSheet(
              context: context,
              title: d.hasPartSources ? '暂无可用分段或版本' : '暂无可用版本',
              message: d.hasPartSources
                  ? '这部影片当前没有可播放的分段或版本文件，无法直接收藏本章。请检查存储连接或刷新页面后重试。'
                  : '这部影片当前没有可播放的版本文件，无法直接收藏本章。请检查存储连接或刷新页面后重试。',
              primaryLabel: '刷新页面',
              primaryAction: 'refresh',
            );
          } finally {
            _bookmarkSheetOpen = false;
          }
          return;
        }
        _bookmarkSheetOpen = true;
        SavedRangeSourceOption? picked;
        try {
          picked = await showChapterVersionPickerSheet(
            context: context,
            chapterTitle: ch.title,
            startMs: ch.startMs,
            endMs: ch.endMs,
            options: options,
            isAlive: () => isAlive(allowSheet: true),
          );
        } finally {
          _bookmarkSheetOpen = false;
        }
        if (picked == null || !isAlive(allowSheet: true)) return;
        sourceId = picked.sourceId;
      }

      final outcome = await saveRangeBookmark(
        api: app.api,
        itemId: itemId,
        kind: 'chapter',
        sourceId: sourceId,
        startMs: ch.startMs,
        endMs: ch.endMs,
        isAlive: () => isAlive(),
      );
      if (!mounted || outcome.cancelled || !isAlive()) return;
      if (outcome.isOk) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(outcome.result!.confirmationMessage)),
        );
        return;
      }
      _bookmarkSheetOpen = true;
      try {
        nextAction = await showSavedRangeNoticeSheet(
          context: context,
          title: outcome.isConflict
              ? '请刷新并核对'
              : (outcome.isAuthError ? '无权限或登录已失效' : '收藏本章失败'),
          message: outcome.errorMessage,
          primaryLabel: outcome.isAuthError
              ? null
              : (outcome.isConflict ? '刷新页面' : '重试'),
          primaryAction: outcome.isAuthError
              ? null
              : (outcome.isConflict ? 'refresh' : 'retry'),
          secondaryLabel:
              outcome.isConflict || outcome.isAuthError ? null : '刷新页面',
          secondaryAction:
              outcome.isConflict || outcome.isAuthError ? null : 'refresh',
        );
      } finally {
        _bookmarkSheetOpen = false;
      }
    } finally {
      if (mounted && seq == _bookmarkSeq && _bookmarkBusyKey == busyKey) {
        setState(() => _bookmarkBusyKey = '');
        // Early lookup and empty-edition notices return through this path too.
        if (nextAction != null && isAlive()) {
          if (nextAction == 'refresh') {
            unawaited(_load());
          } else if (nextAction == 'retry') {
            unawaited(_bookmarkChapter(ch));
          }
        }
      }
    }
  }

  void _playExplicitTarget({double? sec, String fileKey = ''}) {
    _jumpRequest++;
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || _loadedScopeKey != _scopeKey(app)) return;
    final plan = _resolvePrimaryPlayPlan(app, d, requested: fileKey);
    final target = plan.directSource;
    _startAt = sec != null && sec.isFinite && sec >= 0 ? sec : -1;
    if (target != null) {
      _playSource(target);
      return;
    }
    // An explicit start belongs to its original cut. A replacement can only
    // use its own history. A deliberate restart still starts at zero.
    if (fileKey.isNotEmpty || !plan.requireManualChoice) _startAt = -1;
    if (plan.requireManualChoice) {
      _showVersionSheet(notice: plan.notice);
      return;
    }
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(plan.notice)),
    );
  }

  void _playSource(MediaSource src) {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    // Single-consumption intent: read & clear immediately so next tap never reuses old startAt!
    final explicitStart = _startAt;
    _startAt = -1;

    final startPos =
        explicitStart >= 0 ? explicitStart : d.positionFor(src);

    // Prefer local offline cached file if downloaded!
    final url = _resolvePlayableUrl(app, d, src);

    if (url.isEmpty) {
      final hasSaved = d.positionFor(src) > 5;
      final sourceTitle = src.displaySourceTitle;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            sourceTitle.isNotEmpty
                ? (hasSaved
                    ? '「$sourceTitle」当前处于离线状态（观看进度已保留），无法直接起播'
                    : '「$sourceTitle」当前处于冷盘离线状态，无法直接起播')
                : (hasSaved
                    ? '该版本文件当前处于离线状态（观看进度已保留），无法直接起播'
                    : '该版本文件当前处于冷盘离线状态，无法直接起播'),
          ),
        ),
      );
      return;
    }

    final pushScope = _scopeKey(app);
    final pushKey = widget.canonicalKey;
    final exitSync = PlaybackExitSync();

    Navigator.of(context)
        .push(
          MaterialPageRoute(
            builder: (_) => AveraPlayerPage(
              canonicalKey: d.item.canonicalKey,
              number: d.item.number,
              title: d.item.title,
              streamUrl: url,
              fileKey: src.fileKey,
              fileName: src.fileName,
              sourceTitle: src.displaySourceTitle,
              isPart: src.isPart,
              startPositionSec: startPos,
              startPositionExplicit: explicitStart >= 0,
              chapters: _chapters,
              itemId: d.item.id > 0 ? d.item.id : null,
              exitSync: exitSync,
            ),
          ),
        )
        .then((_) {
      unawaited(
        _refreshAfterPlayerExit(
          exitSync: exitSync,
          expectedScope: pushScope,
          expectedCanonicalKey: pushKey,
        ),
      );
    });
  }

  Future<void> _refreshAfterPlayerExit({
    required PlaybackExitSync exitSync,
    required String expectedScope,
    required String expectedCanonicalKey,
  }) async {
    if (!mounted) return;
    final appBefore = AveraAppScope.of(context);
    if (!appBefore.isLoggedIn ||
        _scopeKey(appBefore) != expectedScope ||
        widget.canonicalKey != expectedCanonicalKey) {
      return;
    }

    final outcome = await exitSync.waitForSettlement();
    if (!mounted) return;
    final appAfter = AveraAppScope.of(context);
    if (!appAfter.isLoggedIn ||
        _scopeKey(appAfter) != expectedScope ||
        widget.canonicalKey != expectedCanonicalKey) {
      return;
    }

    if (!outcome.shouldRefreshDetail) return;

    if (_detail == null) {
      await _load();
      return;
    }

    await _refreshDetailProgressSilently(
      app: appAfter,
      expectedScope: expectedScope,
      expectedCanonicalKey: expectedCanonicalKey,
    );
  }

  Future<void> _refreshDetailProgressSilently({
    required AveraAppState app,
    required String expectedScope,
    required String expectedCanonicalKey,
  }) async {
    final capturedLoadSeq = _loadSeq;
    final refreshSeq = ++_progressRefreshSeq;
    try {
      final fresh = await app.api.getItemDetail(expectedCanonicalKey);
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (capturedLoadSeq != _loadSeq ||
          refreshSeq != _progressRefreshSeq ||
          _metadataRemoved ||
          !currentApp.isLoggedIn ||
          _scopeKey(currentApp) != expectedScope ||
          widget.canonicalKey != expectedCanonicalKey) {
        return;
      }
      setState(() {
        _detail = fresh;
        if (_defaultFileKey.isNotEmpty &&
            fresh.sourceByKey(_defaultFileKey) == null) {
          _defaultFileKey = '';
        }
      });
      _syncDetailFocus(currentApp);
    } catch (_) {
      // Silent refresh: keep current detail visible without spinner or error.
    }
  }

  String _sourceMetadataSummary(MediaDetail d) {
    if (d.hasPartSources) {
      if (d.sources.length == 1) {
        return d.sources.first.displaySourceTitle;
      }
      return d.allSourcesAreParts
          ? '分段 · ${d.sources.length} 个文件'
          : '含分段 · ${d.sources.length} 个文件';
    }
    if (d.sources.length > 1) return '${d.sources.length} 个版本';
    return '';
  }

  String _sourceTitleFor(MediaSource src, {bool focused = false}) {
    final st = src.displaySourceTitle;
    final base = st.isNotEmpty
        ? st
        : (src.fileName.trim().isNotEmpty ? src.fileName : src.fileKey);
    return focused ? (widget.fromSourceReview ? '正在核对 · $base' : '本次更新 · $base') : base;
  }

  String _sourceSubtitleLines(
    AveraAppState app,
    MediaDetail d,
    MediaSource src,
  ) {
    final st = src.displaySourceTitle;
    final shortName = src.shortFileName;
    final offline = app.findOfflineTask(d.item.canonicalKey, src.fileKey);
    final hasOffline = offline != null &&
        offline.status == 'done' &&
        offline.localPath.isNotEmpty;
    final playable = _isSourcePlayable(app, d, src);
    final verPos = d.positionFor(src);
    final rv = d.item.history.versionFor(src.fileKey);
    final isMatchedKey =
        normalizeMediaFileKey(src.fileKey) == d.item.history.resumeFileKey &&
            d.item.history.resumeFileKey.isNotEmpty;
    final isFinished = rv?.finished == true ||
        (rv == null && isMatchedKey && d.item.history.finished);
    final statusLabel = src.isOnline
        ? '在线'
        : (hasOffline ? '已缓存' : '离线');
    final fact = src.fileFact;
    final seconds = fact == null ? src.durationSec : fact.seconds ?? 0;
    final size = fact == null ? src.fileSize : fact.bytes ?? 0;
    final showUnknownDur = fact != null || src.isPart || st.isNotEmpty || d.hasPartSources;
    final edition = <String>[
      if (src.libraryName.isNotEmpty &&
          !RegExp(r'[\\/\r\n]').hasMatch(src.libraryName))
        src.libraryName,
      if (fact != null && fact.format.isNotEmpty) fact.format,
      if (fact != null && fact.resolution.isNotEmpty) fact.resolution,
      if (seconds > 0)
        '文件 ${clock(seconds.toDouble())}'
      else if (showUnknownDur)
        fact?.evidence == 'reference' ? '原片时长未知' : '时长未读取',
    ].join(' · ');
    final progressLabel = verPos > 5
        ? (playable
            ? ' · 续播 ${clock(verPos)}'
            : ' · 进度 ${clock(verPos)} 已保留')
        : (isFinished ? ' · 已看完' : '');
    final tags = src.versionTags.join(' ');
    return [
      if (st.isNotEmpty && shortName.isNotEmpty && shortName != st) shortName,
      if (edition.isNotEmpty) edition,
      if (fact != null && !fact.online)
        fact.missing ? '原位置找不到，显示上次记录' : '离线，显示上次记录',
      if (fact?.groupParts != null)
        '同版 ${fact!.groupParts} 段合计 · ${fact.groupBytes == null ? "大小未知" : sizeText(fact.groupBytes!)} · ${fact.groupSeconds == null ? "时长未知" : clock(fact.groupSeconds!.toDouble())}',
      '$statusLabel · ${size > 0 ? sizeText(size) : "大小未知"}${tags.isNotEmpty ? ' $tags' : ''}$progressLabel',
    ].join('\n');
  }

  String _annotationSourceLabel(MediaDetail d, MediaAnnotation a) {
    if (!d.hasPartSources || a.fileKey.trim().isEmpty) return '';
    final src = d.sourceByKey(a.fileKey);
    if (src == null) return '';
    final st = src.displaySourceTitle;
    final shortName = src.shortFileName;
    if (st.isNotEmpty && shortName.isNotEmpty && shortName != st) {
      return '$st · $shortName';
    }
    return st.isNotEmpty ? st : shortName;
  }

  void _selectSourceFromDetail(
    AveraAppState app,
    MediaDetail d,
    MediaSource src,
  ) {
    if (!app.isLoggedIn ||
        _loadedScopeKey != _scopeKey(app) ||
        !identical(d, _detail)) {
      return;
    }
    if (!_isSourcePlayable(app, d, src)) {
      final verPos = d.positionFor(src);
      final st = src.displaySourceTitle;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            st.isNotEmpty
                ? (verPos > 5
                    ? '「$st」当前处于离线状态（观看进度已保留），无法起播'
                    : '「$st」当前处于离线状态，无法起播')
                : (verPos > 5
                    ? '该版本当前处于离线状态（观看进度已保留），无法起播'
                    : '该版本当前处于离线状态，无法起播'),
          ),
        ),
      );
      return;
    }
    _jumpRequest++;
    setState(() {
      _defaultFileKey = src.fileKey;
      _userPickedVersion = true;
    });
    unawaited(
      app.api
          .saveStreamChoice(d.item.canonicalKey, src.fileKey)
          .catchError((_) {}),
    );
    _startAt = -1;
    _playSource(src);
  }

  int? _preferredLocalCopySourceId(MediaDetail d, PlaybackPlan? playPlan) {
    if (_defaultFileKey.isNotEmpty) {
      final chosen = d.sourceByKey(_defaultFileKey);
      if (chosen != null) {
        final sid = verifiedSourceIdFor(chosen);
        if (sid != null) return sid;
      }
    }
    final direct = playPlan?.directSource;
    if (direct != null) {
      final sid = verifiedSourceIdFor(direct);
      if (sid != null) return sid;
    }
    if (d.sources.length == 1) {
      return verifiedSourceIdFor(d.sources.first);
    }
    return null;
  }

  Future<void> _openLocalCopySheet(
    MediaDetail d, {
    int? initialSourceId,
  }) async {
    final app = AveraAppScope.of(context);
    if (!app.isAdmin ||
        !app.isLoggedIn ||
        d.item.id <= 0 ||
        _loadedScopeKey != _scopeKey(app) ||
        !identical(d, _detail)) {
      return;
    }
    final scope = _scopeKey(app);
    final key = widget.canonicalKey;
    final changed = await showLocalCopyItemSheet(
      context: context,
      itemId: d.item.id,
      workTitle: d.item.title,
      workNumber: d.item.number,
      initialSourceId: initialSourceId,
    );
    if (!changed || !mounted) return;
    final cur = AveraAppScope.of(context);
    if (!cur.isLoggedIn ||
        _scopeKey(cur) != scope ||
        widget.canonicalKey != key) {
      return;
    }
    await _refreshDetailProgressSilently(
      app: cur,
      expectedScope: scope,
      expectedCanonicalKey: key,
    );
  }

  void _showVersionSheet({
    String? notice,
    double? chapterStart,
    int focusSourceId = 0,
    bool downloadMode = false,
  }) {
    _jumpRequest++;
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    final plan = _resolvePrimaryPlayPlan(app, d);
    final openedScope = _scopeKey(app);
    final sources = focusSourceId > 0 ? [
      ...d.sources.where((src) => src.matchesSourceId(focusSourceId)),
      ...d.sources.where((src) => !src.matchesSourceId(focusSourceId)),
    ] : d.sources;
    final sheetNotice =
        (notice != null && notice.isNotEmpty) ? notice : plan.notice;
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
          child: SafeArea(
            top: false,
            child: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    downloadMode
                        ? '选择要离线下载的版本（共 ${d.sources.length} 个文件）'
                        : d.hasPartSources
                            ? (d.allSourcesAreParts
                                ? '选择播放分段（共 ${d.sources.length} 个文件）'
                                : '选择分段或版本（共 ${d.sources.length} 个文件）')
                            : '选择播放版本（共 ${d.sources.length} 个文件）',
                    style: const TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                  ),
                  if (app.isAdmin && app.isLoggedIn && d.item.id > 0) ...[
                    const SizedBox(height: 4),
                    const Text(
                      '下载到这台设备可离线观看，保存到片库后所有设备都能看。',
                      style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                    ),
                  ],
                  if (sheetNotice.isNotEmpty) ...[
                    const SizedBox(height: 8),
                    Container(
                      width: double.infinity,
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                      decoration: BoxDecoration(
                        color: pal.card,
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(color: pal.ink.withValues(alpha: 0.35), width: 0.75),
                      ),
                      child: Text(
                        sheetNotice,
                        style: const TextStyle(
                          fontSize: 11.5,
                          height: 1.4,
                          color: AveraTokens.textDim,
                        ),
                      ),
                    ),
                  ],
                  const SizedBox(height: 10),
                  for (final src in sources)
                    Builder(
                      builder: (_) {
                        final playable = _isSourcePlayable(app, d, src);
                        final verPos = d.positionFor(src);
                        final isFocused =
                            focusSourceId > 0 && src.matchesSourceId(focusSourceId);
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 8),
                          child: Material(
                            color: pal.card,
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(12),
                              side: BorderSide(
                                color: _defaultFileKey.isNotEmpty &&
                                        normalizeMediaFileKey(src.fileKey) ==
                                            normalizeMediaFileKey(_defaultFileKey)
                                    ? pal.ink
                                    : AveraTokens.stroke,
                              ),
                            ),
                            clipBehavior: Clip.antiAlias,
                            child: ListTile(
                              dense: true,
                              title: Text(
                                _sourceTitleFor(src, focused: isFocused),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                              ),
                              subtitle: Text(
                                _sourceSubtitleLines(app, d, src),
                                style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                              ),
                              trailing: Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  IconButton(
                                    icon: const Icon(Icons.download_rounded, size: 18, color: AveraTokens.textDim),
                                    tooltip: '下载到此设备（离线）',
                                    constraints: const BoxConstraints(minWidth: 34, minHeight: 34),
                                    padding: EdgeInsets.zero,
                                    visualDensity: VisualDensity.compact,
                                    onPressed: () async {
                                      final msg = await app.enqueueOfflineDownload(
                                        canonicalKey: d.item.canonicalKey,
                                        fileKey: src.fileKey,
                                        number: d.item.number,
                                        title: d.item.title,
                                        streamUrl: src.playDirect,
                                        poster: d.item.bestPoster,
                                      );
                                      if (ctx.mounted) {
                                        ScaffoldMessenger.of(ctx).showSnackBar(SnackBar(content: Text(msg)));
                                      }
                                    },
                                  ),
                                  if (app.isAdmin &&
                                      app.isLoggedIn &&
                                      d.item.id > 0 &&
                                      verifiedSourceIdFor(src) != null)
                                    IconButton(
                                      icon: const Icon(Icons.storage_rounded, size: 18, color: AveraTokens.textDim),
                                      tooltip: '本地保存到片库',
                                      constraints: const BoxConstraints(minWidth: 34, minHeight: 34),
                                      padding: EdgeInsets.zero,
                                      visualDensity: VisualDensity.compact,
                                      onPressed: () {
                                        final sid = verifiedSourceIdFor(src);
                                        if (sid == null) return;
                                        Navigator.of(ctx).pop();
                                        if (!mounted ||
                                            !app.isLoggedIn ||
                                            !app.isAdmin ||
                                            openedScope != _scopeKey(app) ||
                                            !identical(d, _detail)) {
                                          return;
                                        }
                                        unawaited(
                                          _openLocalCopySheet(
                                            d,
                                            initialSourceId: sid,
                                          ),
                                        );
                                      },
                                    ),
                                  if (app.isAdmin &&
                                      app.isLoggedIn &&
                                      d.item.id > 0 &&
                                      verifiedSourceIdFor(src) != null)
                                    IconButton(
                                      icon: const Icon(Icons.help_outline_rounded, size: 18, color: Color(0xFFFCD34D)),
                                      tooltip: '识别错了？',
                                      constraints: const BoxConstraints(minWidth: 34, minHeight: 34),
                                      padding: EdgeInsets.zero,
                                      visualDensity: VisualDensity.compact,
                                      onPressed: () async {
                                        final sid = verifiedSourceIdFor(src);
                                        if (sid == null) return;
                                        Navigator.of(ctx).pop();
                                        final changed = await showSourceCorrectionSheet(context, sourceId: sid);
                                        if (changed && mounted) {
                                          unawaited(_load());
                                        }
                                      },
                                    ),
                                  const SizedBox(width: 2),
                                  Icon(
                                    downloadMode ? Icons.download_for_offline_rounded : Icons.play_circle_fill_rounded,
                                    color: playable ? pal.accent : AveraTokens.textFaint,
                                    size: 28,
                                  ),
                                ],
                              ),
                              onTap: () async {
                                if (!playable) {
                                  final st = src.displaySourceTitle;
                                  ScaffoldMessenger.of(ctx).showSnackBar(
                                    SnackBar(
                                      content: Text(
                                        st.isNotEmpty
                                            ? (verPos > 5
                                                ? '「$st」当前处于离线状态（观看进度已保留），无法操作'
                                                : '「$st」当前处于离线状态，无法操作')
                                            : (verPos > 5
                                                ? '该版本当前处于离线状态（观看进度已保留），无法操作'
                                                : '该版本当前处于离线状态，无法操作'),
                                      ),
                                    ),
                                  );
                                  return;
                                }
                                if (downloadMode) {
                                  Navigator.of(ctx).pop();
                                  final msg = await app.enqueueOfflineDownload(
                                    canonicalKey: d.item.canonicalKey,
                                    fileKey: src.fileKey,
                                    number: d.item.number,
                                    title: d.item.title,
                                    streamUrl: src.playDirect,
                                    poster: d.item.bestPoster,
                                  );
                                  if (mounted) {
                                    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
                                  }
                                  return;
                                }
                                Navigator.of(ctx).pop();
                                if (!mounted || !app.isLoggedIn ||
                                    openedScope != _scopeKey(app) ||
                                    !identical(d, _detail)) {
                                  return;
                                }
                                if (chapterStart == null && focusSourceId == 0) {
                                  _startAt = -1;
                                  setState(() {
                                    _defaultFileKey = src.fileKey;
                                    _userPickedVersion = true;
                                  });
                                  unawaited(app.api.saveStreamChoice(d.item.canonicalKey, src.fileKey).catchError((_) {}));
                                } else {
                                  _startAt = chapterStart ?? -1;
                                }
                                _playSource(src);
                              },
                            ),
                          ),
                        );
                      },
                    ),
                ],
              ),
            ),
          ),
        );
      },
    ).whenComplete(() {
      // CRITICAL INVARIANT: Dismissing version sheet clears pending startAt!
      _startAt = -1;
    });
  }

  Future<void> _toggleFav() async {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    final want = !d.item.favorite;
    try {
      await app.api.setFavorite(d.item.canonicalKey, want);
      await _load();
      app.bumpRefresh();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('操作失败：$e')));
      }
    }
  }

  Future<void> _toggleWatchLater() async {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    try {
      await app.api.setWatchLater(d.item.canonicalKey, !d.watchLater);
      await _load();
    } catch (_) {}
  }

  Future<void> _rateItem(int score) async {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    final next = d.item.myRating == score ? 0 : score;
    try {
      await app.api.setRating(d.item.canonicalKey, next);
      await _load();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(next > 0 ? '已评 $next 星 · ${rateLabel(next)}' : '已清除评分')),
        );
      }
    } catch (_) {}
  }

  Future<void> _quickRescrape() async {
    final d = _detail;
    if (d == null || _rescraping) return;
    final app = AveraAppScope.of(context);
    if (!app.isAdmin) return;
    setState(() => _rescraping = true);
    try {
      final res = await app.api.postJson(
        '/api/v1/scraper/recompute/${Uri.encodeComponent(d.item.canonicalKey)}',
      );
      if (!mounted) return;
      final ok = res['ok'] == true;
      if (!ok) {
        final detail = '${res['detail'] ?? ''}'.trim();
        final reason = detail.isNotEmpty
            ? detail
            : '${res['reason_human'] ?? res['error'] ?? res['message'] ?? '暂无有效缓存，请改用联网重新刮削'}';
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(reason)));
        return;
      }
      final persisted = res['persisted'] == true;
      final changed = (res['changed_fields'] is List) ? (res['changed_fields'] as List).length : null;
      if (persisted) await _load();
      if (mounted) {
        final msg = !persisted
            ? '快速重刮仅生成预览，未写回片库'
            : (changed != null && changed == 0
                ? '快速重刮完成：资料已最新，无字段变更'
                : '快速重刮完成，已保存并保留人工锁定字段');
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('重刮失败：$e')));
      }
    } finally {
      if (mounted) setState(() => _rescraping = false);
    }
  }

  Future<void> _pickAndUploadCover() async {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    final picker = ImagePicker();
    final picked = await picker.pickImage(source: ImageSource.gallery, imageQuality: 90);
    if (picked == null) return;
    final bytes = await picked.readAsBytes();
    final ext = picked.path.toLowerCase().endsWith('.png') ? 'png' : 'jpg';
    try {
      await app.api.postJson(
        '/api/v1/cover/${Uri.encodeComponent(d.item.canonicalKey)}',
        body: {'data': base64Encode(bytes), 'ext': ext},
      );
      await _load();
      app.bumpRefresh();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('封面已更新并自动加锁')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('更换封面失败：$e')));
      }
    }
  }

  ({bool known, bool storyEnabled, List<String> cachedStyles}) _parseStoryCapabilities(
    Map<String, dynamic>? raw,
  ) {
    if (raw == null) {
      return (known: false, storyEnabled: false, cachedStyles: const <String>[]);
    }
    final styles = <String>[];
    final rawStyles = raw['cached_story_styles'];
    if (rawStyles is List) {
      for (final s in rawStyles) {
        if (s is! String) continue;
        final cleaned = s.trim();
        if (cleaned.isNotEmpty && !styles.contains(cleaned)) {
          styles.add(cleaned);
        }
      }
    }
    return (
      known: true,
      storyEnabled: raw['story'] == true,
      cachedStyles: styles,
    );
  }

  bool _canShowStoryEntry(MediaDetail? d) {
    final itemId = d?.item.id ?? 0;
    if (itemId <= 0 || !_storyCapKnown) return false;
    if (_cachedStoryStyles.isNotEmpty) return true;
    final hasReadableChapters = _chapters.any(
      (ch) =>
          ch.title.trim().isNotEmpty ||
          ch.detail.trim().isNotEmpty ||
          ch.quoteText.trim().isNotEmpty,
    );
    return _storyCapEnabled && hasReadableChapters;
  }

  String _preferredStoryStyle() {
    if (_cachedStoryStyles.contains('ultimate')) return 'ultimate';
    if (_cachedStoryStyles.isNotEmpty) return _cachedStoryStyles.first;
    return 'ultimate';
  }

  void _openPersonalTag(PersonalTagItem tag) {
    if (tag.id <= 0) return;
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => LibraryPage(
          userTagId: tag.id,
          userTagName: tag.name,
        ),
      ),
    );
  }

  void _openStoryMode() {
    final d = _detail;
    if (d == null || d.item.id <= 0) return;
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => _StoryModeReaderPage(
          itemId: d.item.id,
          fallbackTitle: d.item.title.isNotEmpty ? d.item.title : d.item.number,
          style: _preferredStoryStyle(),
          onJumpMs: (ms) {
            Navigator.of(context).pop();
            _playAt(ms / 1000.0);
          },
        ),
      ),
    );
  }

  Future<void> _showCommentDialog() async {
    final d = _detail;
    if (d == null) return;
    final ctrl = TextEditingController();
    final app = AveraAppScope.of(context);
    await showDialog<void>(
      context: context,
      builder: (ctx) {
        final pal = AveraThemeScope.paletteOf(ctx);
        return AlertDialog(
          backgroundColor: pal.bgRaised,
          title: const Text('写一条观影笔记', style: TextStyle(color: AveraTokens.textPrimary, fontSize: 16)),
          content: TextField(
            controller: ctrl,
            maxLines: 4,
            style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 13.5),
            decoration: const InputDecoration(
              hintText: '记录观影感受或看点…',
              hintStyle: TextStyle(color: AveraTokens.textFaint),
            ),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.of(ctx).pop(), child: const Text('取消')),
            TextButton(
              onPressed: () async {
                final text = ctrl.text.trim();
                if (text.isEmpty) return;
                Navigator.of(ctx).pop();
                await app.api.addComment(d.item.canonicalKey, text);
                _load();
              },
              child: const Text('保存'),
            ),
          ],
        );
      },
    );
    ctrl.dispose();
  }

  bool _canRemoveMetadata(AveraAppState app, MediaDetail? d) {
    if (_metadataRemoved || _removingMetadata || _undoingMetadata) return false;
    if (!app.isLoggedIn || !app.isAdmin || !app.api.hasAuth) return false;
    if (d == null || !identical(d, _detail)) return false;
    if (_loadedScopeKey.isEmpty || _loadedScopeKey != _scopeKey(app)) {
      return false;
    }
    if (_loadedCanonicalKey != widget.canonicalKey) return false;
    if (d.item.id <= 0) return false;
    if (!d.hasNoPhysicalSources) return false;
    if (d.removalRevision.trim().isEmpty) return false;
    return true;
  }

  String _friendlyRemoveError(Object error) {
    if (error is ApiException) {
      switch (error.statusCode) {
        case 401:
          return '登录状态已失效，请重新登录后再试。';
        case 403:
          return '当前账号无权删除片库资料。';
        case 404:
          return '这条资料已不存在，请刷新后查看。';
        case 409:
        case 412:
        case 422:
          return '资料状态或关联片源已变化，当前无法删除，请刷新后重新核对。';
        default:
          return '暂时无法删除这条资料，当前内容已保留。';
      }
    }
    return '网络连接异常，未能删除这条资料，当前内容已保留。';
  }

  String _friendlyUndoError(Object error) {
    if (error is ApiException) {
      switch (error.statusCode) {
        case 401:
          return '登录状态已失效，无法撤销本次删除。';
        case 403:
          return '当前账号无权撤销本次删除。';
        case 404:
        case 409:
        case 410:
        case 422:
          return '撤销令牌已失效或超过时限，无法撤销本次删除。';
        default:
          return '暂时无法撤销本次删除，请稍后刷新片库查看。';
      }
    }
    return '网络连接异常，未能撤销本次删除。';
  }

  Future<void> _openMoreSheet(MediaDetail d) async {
    final app = AveraAppScope.of(context);
    if (_removeMenuOpen || !_canRemoveMetadata(app, d)) return;
    final openedScope = _removeScopeKey(app);
    final itemId = d.item.id;
    final revision = d.removalRevision.trim();
    _removeMenuOpen = true;
    String? picked;
    try {
      picked = await showModalBottomSheet<String>(
        context: context,
        backgroundColor: Colors.transparent,
        builder: (ctx) {
          final pal = AveraThemeScope.paletteOf(ctx);
          return Container(
            padding: const EdgeInsets.fromLTRB(16, 16, 16, 12),
            decoration: BoxDecoration(
              color: pal.bgRaised,
              borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
            ),
            child: SafeArea(
              top: false,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    '更多',
                    style: TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.bold,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                  const SizedBox(height: 10),
                  Material(
                    color: pal.card,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(12),
                      side: const BorderSide(color: AveraTokens.stroke),
                    ),
                    clipBehavior: Clip.antiAlias,
                    child: ListTile(
                      leading: const Icon(
                        Icons.delete_outline_rounded,
                        color: AveraTokens.danger,
                      ),
                      title: const Text(
                        '删除这条资料',
                        style: TextStyle(
                          fontSize: 14,
                          fontWeight: FontWeight.w600,
                          color: AveraTokens.danger,
                        ),
                      ),
                      subtitle: const Text(
                        '仅删除片库资料，不删除媒体文件，也不会清除个人记录',
                        style: TextStyle(
                          fontSize: 11.5,
                          color: AveraTokens.textDim,
                        ),
                      ),
                      onTap: () => Navigator.of(ctx).pop('remove_metadata'),
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      );
    } finally {
      _removeMenuOpen = false;
    }
    if (picked != 'remove_metadata' || !mounted) return;
    final curApp = AveraAppScope.of(context);
    if (_removeScopeKey(curApp) != openedScope ||
        !_canRemoveMetadata(curApp, d) ||
        d.item.id != itemId ||
        d.removalRevision.trim() != revision) {
      return;
    }
    await _confirmAndRemoveMetadata(d, expectedScope: openedScope);
  }

  Future<void> _confirmAndRemoveMetadata(
    MediaDetail d, {
    required String expectedScope,
  }) async {
    final app = AveraAppScope.of(context);
    if (_removeMenuOpen ||
        _removeScopeKey(app) != expectedScope ||
        !_canRemoveMetadata(app, d)) {
      return;
    }
    final titleText = d.item.effectiveTitle;
    final numberText = d.item.number.trim();
    final originText = d.item.metadataOrigin?.readableSummary ?? '';
    final itemId = d.item.id;
    final revision = d.removalRevision.trim();

    _removeMenuOpen = true;
    bool? confirmed;
    try {
      confirmed = await showDialog<bool>(
        context: context,
        builder: (ctx) {
          final pal = AveraThemeScope.paletteOf(ctx);
          return AlertDialog(
            backgroundColor: pal.bgRaised,
            title: const Text(
              '确认删除这条资料？',
              style: TextStyle(
                color: AveraTokens.textPrimary,
                fontSize: 16,
                fontWeight: FontWeight.bold,
              ),
            ),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '标题：$titleText',
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textPrimary,
                      height: 1.4,
                    ),
                  ),
                  if (numberText.isNotEmpty && !titleText.contains(numberText)) ...[
                    const SizedBox(height: 4),
                    Text(
                      '编号：$numberText',
                      style: const TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  ],
                  const SizedBox(height: 6),
                  Text(
                    '来源：${originText.isNotEmpty ? originText : '未记录具体来源'}',
                    style: const TextStyle(
                      fontSize: 12.5,
                      color: AveraTokens.textDim,
                      height: 1.4,
                    ),
                  ),
                  const SizedBox(height: 12),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: pal.card,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: AveraTokens.stroke),
                    ),
                    child: const Text(
                      '• 仅删除片库中的这条资料\n• 不会删除任何媒体文件\n• 不会清除个人观影记录、收藏、评分或笔记\n• 删除后可在 15 秒内点击撤销恢复',
                      style: TextStyle(
                        fontSize: 12,
                        height: 1.55,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  ),
                ],
              ),
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.of(ctx).pop(false),
                child: const Text('取消'),
              ),
              TextButton(
                onPressed: () => Navigator.of(ctx).pop(true),
                child: const Text(
                  '删除这条资料',
                  style: TextStyle(
                    color: AveraTokens.danger,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
            ],
          );
        },
      );
    } finally {
      _removeMenuOpen = false;
    }

    if (confirmed != true || !mounted) return;
    final curApp = AveraAppScope.of(context);
    if (_removeScopeKey(curApp) != expectedScope ||
        !_canRemoveMetadata(curApp, d) ||
        d.item.id != itemId ||
        d.removalRevision.trim() != revision) {
      return;
    }

    final seq = ++_removeSeq;
    setState(() => _removingMetadata = true);
    try {
      final res = await curApp.api.removeCatalogMetadata(
        itemId: itemId,
        revision: revision,
      );
      if (!mounted) return;
      final afterApp = AveraAppScope.of(context);
      if (seq != _removeSeq ||
          _removeScopeKey(afterApp) != expectedScope ||
          !afterApp.isLoggedIn ||
          !afterApp.isAdmin ||
          !identical(_detail, d)) {
        return;
      }
      if (!res.ok) {
        setState(() => _removingMetadata = false);
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('暂时无法删除这条资料，当前内容已保留。')),
        );
        return;
      }
      afterApp.bumpRefresh();
      _loadSeq++;
      _progressRefreshSeq++;
      _undoTimer?.cancel();
      _undoTimer = null;
      final undoKey = res.undoKey;
      setState(() {
        _removingMetadata = false;
        _metadataRemoved = true;
        _removedItemId = itemId;
        _removedTitle = titleText;
        _removedOriginSummary = originText;
        _removedScopeKey = expectedScope;
        _detail = null;
        _undoKey = undoKey;
        _undoExpiresAt = undoKey.isNotEmpty
            ? DateTime.now().add(const Duration(seconds: 15))
            : null;
        _undoSecondsLeft = undoKey.isNotEmpty ? 15 : 0;
      });
      _syncDetailFocus(afterApp);
      if (undoKey.isNotEmpty) {
        _startUndoCountdown(seq: seq, expectedScope: expectedScope);
      }
    } catch (e) {
      if (!mounted) return;
      final afterApp = AveraAppScope.of(context);
      if (seq != _removeSeq || _removeScopeKey(afterApp) != expectedScope) {
        return;
      }
      setState(() => _removingMetadata = false);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(_friendlyRemoveError(e))),
      );
    }
  }

  void _startUndoCountdown({
    required int seq,
    required String expectedScope,
  }) {
    _undoTimer?.cancel();
    _undoTimer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (!mounted) {
        timer.cancel();
        return;
      }
      final app = AveraAppScope.of(context);
      final exp = _undoExpiresAt;
      if (seq != _removeSeq ||
          !_metadataRemoved ||
          _undoKey.isEmpty ||
          exp == null ||
          !app.isLoggedIn ||
          !app.isAdmin ||
          _removeScopeKey(app) != expectedScope) {
        timer.cancel();
        if (_undoTimer == timer) _undoTimer = null;
        if (_undoKey.isNotEmpty || _undoSecondsLeft != 0) {
          setState(() {
            _undoKey = '';
            _undoExpiresAt = null;
            _undoSecondsLeft = 0;
          });
        }
        return;
      }
      final remainingMs = exp.difference(DateTime.now()).inMilliseconds;
      if (remainingMs <= 0) {
        timer.cancel();
        if (_undoTimer == timer) _undoTimer = null;
        setState(() {
          _undoKey = '';
          _undoExpiresAt = null;
          _undoSecondsLeft = 0;
        });
        return;
      }
      final nextSec = (remainingMs / 1000).ceil().clamp(1, 15);
      if (nextSec != _undoSecondsLeft) {
        setState(() => _undoSecondsLeft = nextSec);
      }
    });
  }

  Future<void> _undoRemoveMetadata() async {
    if (_undoingMetadata || !_metadataRemoved) return;
    final app = AveraAppScope.of(context);
    final expectedScope = _removedScopeKey;
    if (!app.isLoggedIn ||
        !app.isAdmin ||
        !app.api.hasAuth ||
        expectedScope.isEmpty ||
        _removeScopeKey(app) != expectedScope) {
      setState(() => _invalidateRemovalTokens(clearRemovedView: true));
      return;
    }
    final exp = _undoExpiresAt;
    final undoKey = _undoKey.trim();
    final itemId = _removedItemId;
    if (undoKey.isEmpty ||
        itemId <= 0 ||
        exp == null ||
        !DateTime.now().isBefore(exp)) {
      _undoTimer?.cancel();
      _undoTimer = null;
      setState(() {
        _undoKey = '';
        _undoExpiresAt = null;
        _undoSecondsLeft = 0;
      });
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('已超过 15 秒撤销时效，无法撤销。')),
      );
      return;
    }
    final seq = ++_removeSeq;
    _undoTimer?.cancel();
    _undoTimer = null;
    setState(() {
      _undoingMetadata = true;
      _undoKey = '';
      _undoExpiresAt = null;
      _undoSecondsLeft = 0;
    });
    try {
      final ok = await app.api.undoRemoveCatalogMetadata(
        itemId: itemId,
        undoKey: undoKey,
      );
      if (!mounted) return;
      final afterApp = AveraAppScope.of(context);
      if (seq != _removeSeq ||
          !afterApp.isLoggedIn ||
          !afterApp.isAdmin ||
          _removeScopeKey(afterApp) != expectedScope) {
        return;
      }
      if (!ok) {
        setState(() => _undoingMetadata = false);
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('未能撤销本次删除，请刷新片库查看。')),
        );
        return;
      }
      afterApp.bumpRefresh();
      setState(() {
        _metadataRemoved = false;
        _undoingMetadata = false;
        _removedItemId = 0;
        _removedTitle = '';
        _removedOriginSummary = '';
        _removedScopeKey = '';
      });
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('已撤销删除，片库资料已恢复')),
      );
      unawaited(_load());
    } catch (e) {
      if (!mounted) return;
      final afterApp = AveraAppScope.of(context);
      if (seq != _removeSeq || _removeScopeKey(afterApp) != expectedScope) {
        return;
      }
      setState(() => _undoingMetadata = false);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(_friendlyUndoError(e))),
      );
    }
  }

  String _displayField(String raw) {
    final value = raw.trim();
    if (value.toUpperCase() == widget.canonicalKey.trim().toUpperCase() &&
        RegExp(r'^(?:nonstd|local|file|path|sha\d*)[:_-]', caseSensitive: false)
            .hasMatch(value)) {
      return '';
    }
    return value;
  }

  Widget _buildCoverHintPoster(
    CoverHint h,
    AveraPalette pal, {
    required String headline,
    required List<MediaSource> sources,
  }) {
    final titleNorm = headline.trim().toLowerCase();
    final hintTitleNorm = h.title.trim().toLowerCase();
    bool repeatsTitle(String s) {
      final low = s.trim().toLowerCase();
      if (low.isEmpty) return true;
      return low == titleNorm ||
          (hintTitleNorm.isNotEmpty && low == hintTitleNorm);
    }

    final facts = <String>[];
    void addFact(String raw) {
      final cleaned = raw.trim();
      if (repeatsTitle(cleaned)) return;
      if (facts.any((f) => f.toLowerCase() == cleaned.toLowerCase())) return;
      facts.add(cleaned);
    }

    addFact(h.creator);
    addFact(h.group);
    addFact(h.detail);
    if (h.detail.trim().isEmpty &&
        facts.length < 2 &&
        sources.length == 1 &&
        sources.first.fileSize > 0) {
      addFact(sizeText(sources.first.fileSize));
    }

    return MediaQuery.withClampedTextScaling(
      maxScaleFactor: 1.2,
      child: Container(
        width: 104,
        height: 148,
        padding: const EdgeInsets.fromLTRB(8, 26, 8, 9),
        decoration: coverHintDecoration(h, pal).copyWith(
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: AveraTokens.stroke, width: 1),
        ),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.end,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            coverHintAccentBar(h, pal, compact: true),
            if (h.cloud) ...[
              const SizedBox(height: 5),
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.cloud_outlined, size: 11, color: pal.ink),
                  const SizedBox(width: 3),
                  Flexible(
                    child: Text(
                      '网盘',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 10, color: pal.ink),
                    ),
                  ),
                ],
              ),
            ],
            if (facts.isNotEmpty) ...[
              const SizedBox(height: 5),
              Text(
                facts[0],
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w600,
                  height: 1.25,
                  color: AveraTokens.textPrimary,
                ),
              ),
            ],
            if (facts.length > 1) ...[
              const SizedBox(height: 4),
              Text(
                facts[1],
                maxLines: facts.length > 2 ? 1 : 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 10,
                  height: 1.25,
                  color: AveraTokens.textDim,
                ),
              ),
            ],
            if (facts.length > 2) ...[
              const SizedBox(height: 3),
              Text(
                facts[2],
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 9.5,
                  height: 1.25,
                  color: AveraTokens.textFaint,
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildMetadataOriginBanner(
    AveraPalette pal, {
    required bool metadataOnly,
    required String originSummary,
  }) {
    final String text;
    if (metadataOnly) {
      if (originSummary.isNotEmpty) {
        text = originSummary.startsWith('只有资料') ||
                originSummary.startsWith('仅有资料')
            ? originSummary
            : '仅有资料 · 来源：$originSummary';
      } else {
        text = '当前片库仅有资料，暂无关联媒体文件';
      }
    } else {
      text = '资料来源：$originSummary';
    }
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Padding(
            padding: EdgeInsets.only(top: 1),
            child: Icon(
              Icons.info_outline_rounded,
              size: 14.5,
              color: AveraTokens.textDim,
            ),
          ),
          const SizedBox(width: 7),
          Expanded(
            child: Text(
              text,
              style: const TextStyle(
                fontSize: 11.5,
                height: 1.4,
                color: AveraTokens.textDim,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildRemovedSuccessView(AveraPalette pal, double top) {
    final canUndo = _undoKey.isNotEmpty && _undoSecondsLeft > 0;
    return Stack(
      children: [
        Center(
          child: SingleChildScrollView(
            padding: EdgeInsets.fromLTRB(
              AveraTokens.pagePad,
              top + 64,
              AveraTokens.pagePad,
              32,
            ),
            child: Container(
              width: double.infinity,
              padding: const EdgeInsets.all(20),
              decoration: BoxDecoration(
                color: pal.card,
                borderRadius: BorderRadius.circular(16),
                border: Border.all(color: AveraTokens.stroke),
              ),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Icon(
                        Icons.check_circle_outline_rounded,
                        size: 24,
                        color: pal.accent,
                      ),
                      const SizedBox(width: 10),
                      const Expanded(
                        child: Text(
                          '已删除这条资料',
                          style: TextStyle(
                            fontSize: 16.5,
                            fontWeight: FontWeight.bold,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                      ),
                    ],
                  ),
                  if (_removedTitle.isNotEmpty) ...[
                    const SizedBox(height: 10),
                    Text(
                      _removedTitle,
                      maxLines: 3,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w600,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ],
                  if (_removedOriginSummary.isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Text(
                      '来源：$_removedOriginSummary',
                      style: const TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  ],
                  const SizedBox(height: 10),
                  const Text(
                    '仅删除了片库资料，未删除任何媒体文件，也不会清除个人观影记录、收藏、评分或笔记。',
                    style: TextStyle(
                      fontSize: 12,
                      height: 1.5,
                      color: AveraTokens.textDim,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    canUndo
                        ? '可在 $_undoSecondsLeft 秒内点一次撤销恢复；离开此页或切换账号后撤销将失效。'
                        : (_undoingMetadata
                            ? '正在撤销本次删除…'
                            : '撤销时效已结束，你可以返回上一页。'),
                    style: const TextStyle(
                      fontSize: 11.5,
                      height: 1.45,
                      color: AveraTokens.textFaint,
                      fontFeatures: [FontFeature.tabularFigures()],
                    ),
                  ),
                  const SizedBox(height: 16),
                  Wrap(
                    spacing: 10,
                    runSpacing: 10,
                    children: [
                      if (canUndo || _undoingMetadata)
                        GlassCapsule(
                          label: _undoingMetadata
                              ? '正在撤销…'
                              : '撤销删除 (${_undoSecondsLeft}s)',
                          icon: Icons.undo_rounded,
                          active: true,
                          dim: _undoingMetadata,
                          fontSize: 12.5,
                          padH: 14,
                          padV: 8,
                          onTap: _undoingMetadata ? null : _undoRemoveMetadata,
                        ),
                      GlassCapsule(
                        label: '返回上一页',
                        icon: Icons.arrow_back_rounded,
                        fontSize: 12.5,
                        padH: 14,
                        padV: 8,
                        onTap: () => Navigator.of(context).maybePop(),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
        ),
        Positioned(
          top: top + 8,
          left: 12,
          child: const GlassBack(scrim: true),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final d = _detail;
    final item = d?.item ?? widget.previewItem;
    final dom = parseHexColor(d?.palette.dominant);
    final sec = parseHexColor(d?.palette.secondary);
    final top = MediaQuery.paddingOf(context).top;
    if (_metadataRemoved) {
      return Scaffold(
        backgroundColor: AveraTokens.bgRoot,
        body: DynamicAmbientBackdrop(
          dominant: dom,
          secondary: sec,
          child: _buildRemovedSuccessView(pal, top),
        ),
      );
    }
    final playPlan = d != null ? _resolvePrimaryPlayPlan(app, d) : null;
    final metadataOnly = d != null && d.sourcesReported && d.sources.isEmpty;
    final offlineOnly = d != null && d.sources.isNotEmpty &&
        !d.sources.any((s) => _isSourcePlayable(app, d, s));
    final unknownFiles = d == null || (!d.sourcesReported && d.sources.isEmpty);
    final hasNoPlayback = unknownFiles || metadataOnly || offlineOnly;
    final showResume = !hasNoPlayback && playPlan?.showResumeCta == true;
    final origin = item?.metadataOrigin;
    final originBadge = origin?.badgeLabel ?? '';
    final originSummary = origin?.readableSummary ?? '';
    final previewMetadataOnly =
        d == null && item != null && item.sourceCount == 0 && originSummary.isNotEmpty;
    final showOriginBanner =
        metadataOnly || previewMetadataOnly || (d != null && originSummary.isNotEmpty);
    final canRemoveMetadata = _canRemoveMetadata(app, d);
    final sourceLabel = unknownFiles
        ? (_loading ? '正在核对片源' : '暂时无法确认片源')
        : metadataOnly
            ? (originBadge.isNotEmpty ? originBadge : '只有资料')
            : '文件暂时离线';
    final primaryLabel = unknownFiles
        ? (_loading ? '正在核对片源' : '重新核对片源')
        : metadataOnly ? '找片源' : '查看离线文件';
    void primaryAction() {
      if (unknownFiles) {
        if (!_loading) unawaited(_load());
      } else if (metadataOnly) {
        _findSource(d);
      } else if (offlineOnly) {
        _showVersionSheet(notice: '文件暂时离线，观看进度仍会保留。');
      } else {
        _triggerPlay(fromStart: false);
      }
    }
    final resumeSec = playPlan?.resumeSec ?? 0.0;
    final directSourceTitle = playPlan?.directSource?.displaySourceTitle ?? '';
    final sourceSummary = d != null ? _sourceMetadataSummary(d) : '';
    final headerDuration = formatDetailDuration(
      sources: d?.sources ?? const [],
      reportedSourceCount: d?.reportedSourceCount,
      selectedFileKey: _defaultFileKey.isNotEmpty ? _defaultFileKey :
          (showResume ? playPlan?.directSource?.fileKey ?? '' : ''),
      metadataSeconds: item?.runtimeSec ?? 0,
    );
    final showStoryEntry = _canShowStoryEntry(d);
    final showTrailers = app.capabilities.trailersEnabled &&
        (d?.trailers.isNotEmpty ?? false);
    final showLocalCopyEntry =
        app.isAdmin &&
        app.isLoggedIn &&
        d != null &&
        d.item.id > 0 &&
        d.sources.isNotEmpty;

    final hint = item?.coverHint;
    final visibleNumber = _displayField(item?.number ?? widget.canonicalKey);
    final headlineText = [
      item?.effectiveTitle,
      item?.title,
      hint?.title,
      hint?.creator,
      hint?.group,
      visibleNumber,
    ].whereType<String>().map(_displayField).firstWhere(
      (text) => text.isNotEmpty, orElse: () => '',
    );
    final explicitBanner = item == null
        ? ''
        : (item.fanart.trim().isNotEmpty
            ? item.fanart.trim()
            : item.poster.trim());
    final explicitPoster = item == null
        ? ''
        : (item.poster.trim().isNotEmpty
            ? item.poster.trim()
            : item.fanart.trim());
    final heroBannerUrl = item == null
        ? ''
        : (hint != null
            ? (explicitBanner.isEmpty ? '' : app.api.resolveUrl(explicitBanner))
            : app.api.resolveUrl(item.bestBanner));
    final headerPosterUrl = item == null
        ? ''
        : (hint != null
            ? (explicitPoster.isEmpty ? '' : app.api.resolveUrl(explicitPoster))
            : app.api.resolveUrl(item.bestPoster));

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        dominant: dom,
        secondary: sec,
        child: _loading && item == null
            ? Center(child: CircularProgressIndicator(color: pal.accent))
            : _error.isNotEmpty && d == null
                ? AveraEmptyState(
                    icon: Icons.error_outline_rounded,
                    title: '加载失败',
                    subtitle: _error,
                    actionLabel: '重试',
                    onAction: _load,
                  )
                : Stack(
                    children: [
                      ExperienceFocusBoundary(
                        child: ListView(
                        padding: const EdgeInsets.only(bottom: 42),
                        children: [
                          // 16:9 Top Cinema PosterPlay Hero (1:1 DetailPage.ets:3076-3150)
                          GestureDetector(
                            onTap: primaryAction,
                            child: AspectRatio(
                              aspectRatio: 16 / 9,
                              child: Stack(
                                fit: StackFit.expand,
                                children: [
                                  AveraCachedImage(
                                    url: heroBannerUrl,
                                    fit: BoxFit.cover,
                                    errorWidget: hint == null
                                        ? null
                                        : DecoratedBox(decoration: coverHintDecoration(hint, pal)),
                                  ),
                                  DecoratedBox(
                                    decoration: BoxDecoration(
                                      gradient: LinearGradient(
                                        begin: Alignment.topCenter,
                                        end: Alignment.bottomCenter,
                                        stops: const [0.0, 0.30, 0.74, 1.0],
                                        colors: [
                                          const Color(0x47000000),
                                          Colors.transparent,
                                          (dom ?? pal.accent).withValues(alpha: 0.30),
                                          const Color(0xB80B0B0F),
                                        ],
                                      ),
                                    ),
                                  ),
                                  // Projector GlowOrb behind play circle
                                  Center(
                                    child: GlowOrb(
                                      color: dom ?? pal.accent,
                                      diameter: 210,
                                      alpha: 0.30,
                                      periodMs: 3000,
                                    ),
                                  ),
                                  // Outer 74px ring + inner 54px frosted glowing play button + caption
                                  Center(
                                    child: Column(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        SizedBox(
                                          width: 74,
                                          height: 74,
                                          child: Stack(
                                            alignment: Alignment.center,
                                            children: [
                                              Container(
                                                width: 74,
                                                height: 74,
                                                decoration: BoxDecoration(
                                                  shape: BoxShape.circle,
                                                  border: Border.all(
                                                    color: (dom ?? pal.accent).withValues(alpha: 0.58),
                                                    width: 1,
                                                  ),
                                                ),
                                              ),
                                              Container(
                                                width: 54,
                                                height: 54,
                                                alignment: Alignment.center,
                                                decoration: BoxDecoration(
                                                  color: const Color(0x59000000),
                                                  shape: BoxShape.circle,
                                                  border: Border.all(
                                                    color: (dom ?? pal.accent).withValues(alpha: 0.95),
                                                    width: 1,
                                                  ),
                                                  boxShadow: [
                                                    BoxShadow(
                                                      color: (dom ?? pal.accent).withValues(alpha: 0.85),
                                                      blurRadius: 28,
                                                    ),
                                                  ],
                                                ),
                                                child: Icon(
                                                  hasNoPlayback ? Icons.search_rounded : Icons.play_arrow_rounded,
                                                  size: 28,
                                                  color: Colors.white,
                                                ),
                                              ),
                                            ],
                                          ),
                                        ),
                                        const SizedBox(height: 7),
                                        Text(
                                          hasNoPlayback ? sourceLabel : showResume
                                              ? (directSourceTitle.isNotEmpty
                                                  ? '继续播放 $directSourceTitle · ${clock(resumeSec)}'
                                                  : '继续播放 ${clock(resumeSec)}')
                                              : (directSourceTitle.isNotEmpty
                                                  ? '播放 $directSourceTitle'
                                                  : '播放'),
                                          style: const TextStyle(
                                            fontSize: 11,
                                            color: Color(0xF2FFFFFF),
                                            fontFeatures: [FontFeature.tabularFigures()],
                                            shadows: kPillTextShadows,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                  const Positioned.fill(
                                    child: ParticleField(count: 12, color: Colors.white, alpha: 0.22, drift: 0.8),
                                  ),
                                ],
                              ),
                            ),
                          ),

                          Padding(
                            padding: const EdgeInsets.symmetric(horizontal: AveraTokens.pagePad),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                // Header row: 104x148 Poster + metadata
                                Row(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    GestureDetector(
                                      onLongPress: app.canEditMeta ? _pickAndUploadCover : null,
                                      child: Stack(
                                        children: [
                                          ClipRRect(
                                            borderRadius: BorderRadius.circular(12),
                                            child: AveraCachedImage(
                                              url: headerPosterUrl,
                                              width: 104,
                                              height: 148,
                                              errorWidget: hint == null
                                                  ? null
                                                  : _buildCoverHintPoster(
                                                      hint,
                                                      pal,
                                                      headline: headlineText,
                                                      sources: d?.sources ?? const [],
                                                    ),
                                            ),
                                          ),
                                          if (app.canEditMeta)
                                            Positioned(
                                              top: 4,
                                              right: 4,
                                              child: GestureDetector(
                                                onTap: _pickAndUploadCover,
                                                child: Container(
                                                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                                  decoration: BoxDecoration(
                                                    color: const Color(0xB3000000),
                                                    borderRadius: BorderRadius.circular(6),
                                                  ),
                                                  child: const Text(
                                                    '换',
                                                    style: TextStyle(fontSize: 9.5, color: Colors.white),
                                                  ),
                                                ),
                                              ),
                                            ),
                                        ],
                                      ),
                                    ),
                                    const SizedBox(width: 14),
                                    Expanded(
                                      child: Column(
                                        crossAxisAlignment: CrossAxisAlignment.start,
                                        children: [
                                          Wrap(
                                            alignment: WrapAlignment.spaceBetween,
                                            crossAxisAlignment: WrapCrossAlignment.center,
                                            spacing: 4,
                                            runSpacing: 4,
                                            children: [
                                              if (visibleNumber.isNotEmpty)
                                                Container(
                                                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2.5),
                                                  decoration: BoxDecoration(
                                                    color: (dom ?? pal.accent).withValues(alpha: 0.2),
                                                    borderRadius: BorderRadius.circular(8),
                                                    border: Border.all(
                                                      color: (dom ?? pal.accent).withValues(alpha: 0.45),
                                                      width: 0.5,
                                                    ),
                                                  ),
                                                  child: Text(
                                                    visibleNumber,
                                                    maxLines: 1,
                                                    overflow: TextOverflow.ellipsis,
                                                    style: TextStyle(
                                                      fontSize: 11,
                                                      fontWeight: FontWeight.w600,
                                                      color: dom ?? pal.ink,
                                                    ),
                                                  ),
                                                ),
                                              if (app.isAdmin) GlassCapsule(
                                                label: _rescraping ? '重刮中…' : '3秒重刮',
                                                fontSize: 10.5,
                                                padH: 9,
                                                padV: 4,
                                                onTap: _quickRescrape,
                                              ),
                                              if (app.isAdmin && (d?.item.id ?? 0) > 0) GlassCapsule(
                                                label: '按字段更新',
                                                fontSize: 10.5,
                                                padH: 9,
                                                padV: 4,
                                                onTap: () async {
                                                  final scope = _scopeKey(app);
                                                  final itemId = d!.item.id;
                                                  final applied = await Navigator.of(context).push<bool>(
                                                    MaterialPageRoute(builder: (_) => FieldRefreshPage(itemId: itemId)),
                                                  );
                                                  if (!mounted || applied != true) return;
                                                  if (_scopeKey(AveraAppScope.of(this.context)) != scope) return;
                                                  await _load();
                                                  if (!mounted || _scopeKey(AveraAppScope.of(this.context)) != scope) return;
                                                  ScaffoldMessenger.of(this.context).showSnackBar(SnackBar(content: Text(
                                                    _error.isEmpty && _detail?.item.id == itemId
                                                        ? '已保存，资料已重新加载'
                                                        : '已收到保存回执，但重新加载失败，请刷新核对',
                                                  )));
                                                },
                                              ),
                                            ],
                                          ),
                                          const SizedBox(height: 6),
                                          Text(
                                            headlineText,
                                            maxLines: 3,
                                            overflow: TextOverflow.ellipsis,
                                            style: const TextStyle(
                                              fontSize: 17.5,
                                              height: 1.3,
                                              fontWeight: FontWeight.bold,
                                              color: AveraTokens.textPrimary,
                                            ),
                                          ),
                                          const SizedBox(height: 5),
                                          Text(
                                            [
                                              if ((item?.releaseDate ?? '').isNotEmpty) dateText(item!.releaseDate),
                                              if (headerDuration.isNotEmpty) headerDuration,
                                              if ((item?.studio ?? '').isNotEmpty) item!.studio,
                                              if (sourceSummary.isNotEmpty) sourceSummary,
                                            ].join(' · '),
                                            style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                                          ),
                                          const SizedBox(height: 6),
                                          Row(
                                            children: [
                                              if ((item?.score ?? 0) > 0) ...[
                                                const Icon(Icons.star_rounded, size: 14, color: AveraTokens.gold),
                                                const SizedBox(width: 2),
                                                Text(
                                                  scoreText(item!.score),
                                                  style: const TextStyle(
                                                    fontSize: 12,
                                                    fontWeight: FontWeight.w600,
                                                    color: AveraTokens.gold,
                                                  ),
                                                ),
                                                const SizedBox(width: 8),
                                              ],
                                              Expanded(
                                                child: MarkBadges(
                                                  marks: item?.marks ?? const [],
                                                  max: 4,
                                                  badgeSize: 9.5,
                                                  onDark: false,
                                                ),
                                              ),
                                            ],
                                          ),
                                        ],
                                      ),
                                    ),
                                  ],
                                ),

                                if (showOriginBanner) ...[
                                  const SizedBox(height: 12),
                                  _buildMetadataOriginBanner(
                                    pal,
                                    metadataOnly: metadataOnly || previewMetadataOnly,
                                    originSummary: originSummary,
                                  ),
                                  const SizedBox(height: 12),
                                ] else
                                  const SizedBox(height: 16),

                                // Primary Play CTA row:
                                // STRICT CONTRACT (DESIGN_UI_RULES §2.1):
                                // When resumable, main play button MUST be two-line (`继续播放` + `MM:SS 起`)
                                // paired with secondary `⏮ 从头` button!
                                Row(
                                  children: [
                                    Expanded(
                                      child: GlassPrimaryButton(
                                        label: hasNoPlayback ? primaryLabel : showResume ? '继续播放' : '立即播放',
                                        subLabel: hasNoPlayback ? null : showResume
                                            ? (directSourceTitle.isNotEmpty
                                                ? '$directSourceTitle · ${clock(resumeSec)} 起'
                                                : '${clock(resumeSec)} 起')
                                            : (directSourceTitle.isNotEmpty
                                                ? directSourceTitle
                                                : null),
                                        icon: hasNoPlayback ? Icons.search_rounded : Icons.play_arrow_rounded,
                                        height: 46,
                                        startColor: dom,
                                        endColor: sec,
                                        onTap: primaryAction,
                                      ),
                                    ),
                                    if (showResume) ...[
                                      const SizedBox(width: 10),
                                      GlassCapsule(
                                        icon: Icons.skip_previous_rounded,
                                        label: '从头',
                                        padH: 14,
                                        padV: 13,
                                        onTap: () => _triggerPlay(fromStart: true),
                                      ),
                                    ],
                                    if (!hasNoPlayback && d.sources.length > 1) ...[
                                      const SizedBox(width: 8),
                                      GlassIconButton(
                                        icon: Icons.layers_outlined,
                                        size: 46,
                                        radius: 23,
                                        onTap: () => _showVersionSheet(),
                                      ),
                                    ],
                                  ],
                                ),

                                const SizedBox(height: 10),

                                // Secondary Action Row: Favorite / Download / WatchLater / Story Mode
                                Row(
                                  children: [
                                    Expanded(
                                      child: GlassCapsule(
                                        label: d?.item.favorite == true ? '已收藏' : '收藏',
                                        icon: d?.item.favorite == true
                                            ? Icons.favorite_rounded
                                            : Icons.favorite_border_rounded,
                                        active: d?.item.favorite == true,
                                        onTap: _toggleFav,
                                      ),
                                    ),
                                    if (app.canDownload && d != null && !hasNoPlayback) ...[
                                      const SizedBox(width: 8),
                                      Expanded(
                                        child: GlassCapsule(
                                          label: app.findOfflineTask(widget.canonicalKey)?.status == 'done'
                                              ? '本机已缓存'
                                              : '本机离线',
                                          icon: Icons.download_rounded,
                                          active: app.findOfflineTask(widget.canonicalKey)?.status == 'done',
                                          onTap: () {
                                            if (d.sources.isEmpty) return;
                                            if (d.sources.length > 1) {
                                              _showVersionSheet(downloadMode: true);
                                            } else {
                                              final s = d.sources.first;
                                              app
                                                  .enqueueOfflineDownload(
                                                    canonicalKey: d.item.canonicalKey,
                                                    fileKey: s.fileKey,
                                                    number: d.item.number,
                                                    title: d.item.title,
                                                    streamUrl: s.playDirect,
                                                    poster: d.item.bestPoster,
                                                  )
                                                  .then((msg) {
                                                if (mounted) {
                                                  ScaffoldMessenger.of(this.context)
                                                      .showSnackBar(SnackBar(content: Text(msg)));
                                                }
                                              });
                                            }
                                          },
                                        ),
                                      ),
                                    ],
                                    const SizedBox(width: 8),
                                    Expanded(
                                      child: TonightButton(
                                        itemId: item?.id ?? 0,
                                        saved: d?.watchLater == true,
                                        onSaveLater: d == null ? null : _toggleWatchLater,
                                      ),
                                    ),
                                  ],
                                ),

                                if (showStoryEntry || showTrailers || showLocalCopyEntry || offlineOnly) ...[
                                  const SizedBox(height: 10),
                                  Wrap(
                                    spacing: 8,
                                    runSpacing: 8,
                                    children: [
                                      if (showStoryEntry)
                                        GlassCapsule(
                                          label: '视觉轻小说故事模式',
                                          icon: Icons.auto_stories_outlined,
                                          fontSize: 11.5,
                                          onTap: _openStoryMode,
                                        ),
                                      if (showTrailers)
                                        GlassCapsule(
                                          label: '预告片 (${d!.trailers.length})',
                                          icon: Icons.movie_creation_outlined,
                                          fontSize: 11.5,
                                          onTap: () => Navigator.of(context).push(
                                            MaterialPageRoute(
                                              builder: (_) => AveraPlayerPage(
                                                canonicalKey: d.item.canonicalKey,
                                                number: '${d.item.number} · 预告片',
                                                title: d.item.title,
                                                streamUrl: d.trailers.first,
                                                itemId: d.item.id > 0 ? d.item.id : null,
                                              ),
                                            ),
                                          ),
                                        ),
                                      if (showLocalCopyEntry || offlineOnly)
                                        GlassCapsule(
                                          label: offlineOnly ? '找其他片源' : '核对文件归属',
                                          icon: Icons.manage_search_outlined,
                                          fontSize: 11.5,
                                          onTap: () => _findSource(d),
                                        ),
                                      if (showLocalCopyEntry)
                                        GlassCapsule(
                                          label: '存到电脑或 NAS',
                                          icon: Icons.storage_rounded,
                                          fontSize: 11.5,
                                          onTap: () => _openLocalCopySheet(
                                            d,
                                            initialSourceId:
                                                _preferredLocalCopySourceId(
                                                  d,
                                                  playPlan,
                                                ),
                                          ),
                                        ),
                                    ],
                                  ),
                                ],

                                if (d != null && d.hasPartSources) ...[
                                  const SizedBox(height: 16),
                                  SectionHead(
                                    title: d.allSourcesAreParts ? '分段播放' : '分段与版本',
                                    count: '${d.sources.length} 个文件',
                                  ),
                                  const SizedBox(height: 8),
                                  for (final src in d.sources)
                                    Builder(
                                      builder: (_) {
                                        final playable = _isSourcePlayable(app, d, src);
                                        final activeKey = _defaultFileKey.isNotEmpty
                                            ? normalizeMediaFileKey(_defaultFileKey)
                                            : normalizeMediaFileKey(playPlan?.directSource?.fileKey);
                                        final selected = activeKey.isNotEmpty &&
                                            normalizeMediaFileKey(src.fileKey) == activeKey;
                                        return Padding(
                                          padding: const EdgeInsets.only(bottom: 8),
                                          child: Material(
                                            color: pal.card,
                                            shape: RoundedRectangleBorder(
                                              borderRadius: BorderRadius.circular(12),
                                              side: BorderSide(
                                                color: selected ? pal.ink : AveraTokens.stroke,
                                              ),
                                            ),
                                            clipBehavior: Clip.antiAlias,
                                            child: ListTile(
                                              dense: true,
                                              title: Text(
                                                _sourceTitleFor(src),
                                                maxLines: 1,
                                                overflow: TextOverflow.ellipsis,
                                                style: const TextStyle(
                                                  fontSize: 13,
                                                  fontWeight: FontWeight.w600,
                                                  color: AveraTokens.textPrimary,
                                                ),
                                              ),
                                              subtitle: Text(
                                                _sourceSubtitleLines(app, d, src),
                                                style: const TextStyle(
                                                  fontSize: 11,
                                                  color: AveraTokens.textDim,
                                                ),
                                              ),
                                              trailing:
                                                  app.isAdmin &&
                                                          app.isLoggedIn &&
                                                          d.item.id > 0 &&
                                                          verifiedSourceIdFor(src) != null
                                                      ? Row(
                                                        mainAxisSize: MainAxisSize.min,
                                                        children: [
                                                          IconButton(
                                                            icon: const Icon(
                                                              Icons.storage_rounded,
                                                              size: 18,
                                                              color: AveraTokens.textDim,
                                                            ),
                                                            tooltip: '本地保存到片库',
                                                            constraints: const BoxConstraints(
                                                              minWidth: 34,
                                                              minHeight: 34,
                                                            ),
                                                            padding: EdgeInsets.zero,
                                                            visualDensity: VisualDensity.compact,
                                                            onPressed: () {
                                                              final sid = verifiedSourceIdFor(src);
                                                              if (sid == null) return;
                                                              unawaited(
                                                                _openLocalCopySheet(
                                                                  d,
                                                                  initialSourceId: sid,
                                                                ),
                                                              );
                                                            },
                                                          ),
                                                          IconButton(
                                                            icon: const Icon(
                                                              Icons.help_outline_rounded,
                                                              size: 18,
                                                              color: Color(0xFFFCD34D),
                                                            ),
                                                            tooltip: '识别错了？',
                                                            constraints: const BoxConstraints(
                                                              minWidth: 34,
                                                              minHeight: 34,
                                                            ),
                                                            padding: EdgeInsets.zero,
                                                            visualDensity: VisualDensity.compact,
                                                            onPressed: () async {
                                                              final sid = verifiedSourceIdFor(src);
                                                              if (sid == null) return;
                                                              final changed = await showSourceCorrectionSheet(
                                                                context,
                                                                sourceId: sid,
                                                              );
                                                              if (changed && mounted) {
                                                                unawaited(_load());
                                                              }
                                                            },
                                                          ),
                                                          const SizedBox(width: 2),
                                                          Icon(
                                                            Icons.play_circle_fill_rounded,
                                                            color: playable ? pal.accent : AveraTokens.textFaint,
                                                            size: 26,
                                                          ),
                                                        ],
                                                      )
                                                      : Icon(
                                                        Icons.play_circle_fill_rounded,
                                                        color: playable ? pal.accent : AveraTokens.textFaint,
                                                        size: 26,
                                                      ),
                                              onTap: () => _selectSourceFromDetail(app, d, src),
                                            ),
                                          ),
                                        );
                                      },
                                    ),
                                ],

                                // Personal 5-star rating card
                                const SizedBox(height: 16),
                                Container(
                                  padding: const EdgeInsets.all(14),
                                  decoration: BoxDecoration(
                                    color: pal.card,
                                    borderRadius: BorderRadius.circular(14),
                                    border: Border.all(color: AveraTokens.stroke),
                                  ),
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Row(
                                        children: [
                                          const Text(
                                            '我的评分',
                                            style: TextStyle(
                                              fontSize: 13.5,
                                              fontWeight: FontWeight.w600,
                                              color: AveraTokens.textPrimary,
                                            ),
                                          ),
                                          const Spacer(),
                                          Text(
                                            (d?.item.myRating ?? 0) > 0
                                                ? '${d!.item.myRating} 星 · ${rateLabel(d.item.myRating)}'
                                                : '点星星打分',
                                            style: TextStyle(
                                              fontSize: 11.5,
                                              color: (d?.item.myRating ?? 0) > 0
                                                  ? rateColor(d!.item.myRating)
                                                  : AveraTokens.textFaint,
                                            ),
                                          ),
                                        ],
                                      ),
                                      const SizedBox(height: 8),
                                      Row(
                                        children: List.generate(5, (i) {
                                          final star = i + 1;
                                          final filled = star <= (d?.item.myRating ?? 0);
                                          return GestureDetector(
                                            onTap: () => _rateItem(star),
                                            child: Padding(
                                              padding: const EdgeInsets.only(right: 10),
                                              child: Icon(
                                                filled ? Icons.star_rounded : Icons.star_border_rounded,
                                                size: 28,
                                                color: filled
                                                    ? rateColor(d!.item.myRating)
                                                    : AveraTokens.textFaint,
                                              ),
                                            ),
                                          );
                                        }),
                                      ),
                                    ],
                                  ),
                                ),

                                // Full Plot Chapters Timeline (NO anti-spoiler collapse!)
                                if (_chapters.isNotEmpty) ...[
                                  const SizedBox(height: 18),
                                  SectionHead(
                                    title: '完整剧情时间线',
                                    count: '${_chapters.length} 幕 · 点击空降',
                                  ),
                                  const SizedBox(height: 8),
                                  for (final ch in _chapters)
                                    Builder(
                                      builder: (_) {
                                        final busyKey = _chapterBusyKey(ch);
                                        final savingThis =
                                            _bookmarkBusyKey == busyKey;
                                        final hasRange =
                                            ch.startMs >= 0 && ch.endMs > ch.startMs;
                                        return GestureDetector(
                                          onTap: () => _playAt(ch.startMs / 1000.0),
                                          child: Container(
                                            margin: const EdgeInsets.only(bottom: 8),
                                            padding: const EdgeInsets.all(12),
                                            decoration: BoxDecoration(
                                              color: pal.card,
                                              borderRadius: BorderRadius.circular(12),
                                              border: Border.all(color: AveraTokens.stroke),
                                            ),
                                            child: Column(
                                              crossAxisAlignment: CrossAxisAlignment.start,
                                              children: [
                                                Row(
                                                  children: [
                                                    Container(
                                                      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                                      decoration: BoxDecoration(
                                                        color: (ch.isPlot ? AveraTokens.gold : pal.accent)
                                                            .withValues(alpha: 0.2),
                                                        borderRadius: BorderRadius.circular(5),
                                                      ),
                                                      child: Text(
                                                        ch.isPlot ? '剧情' : '正片',
                                                        style: TextStyle(
                                                          fontSize: 10,
                                                          color: ch.isPlot ? AveraTokens.gold : pal.ink,
                                                        ),
                                                      ),
                                                    ),
                                                    const SizedBox(width: 8),
                                                    Expanded(
                                                      child: Text(
                                                        ch.title,
                                                        style: const TextStyle(
                                                          fontSize: 13,
                                                          fontWeight: FontWeight.w600,
                                                          color: AveraTokens.textPrimary,
                                                        ),
                                                      ),
                                                    ),
                                                    const SizedBox(width: 6),
                                                    Text(
                                                      clock(ch.startMs / 1000.0),
                                                      style: const TextStyle(
                                                        fontSize: 11,
                                                        color: AveraTokens.textFaint,
                                                        fontFeatures: [FontFeature.tabularFigures()],
                                                      ),
                                                    ),
                                                  ],
                                                ),
                                                if (ch.detail.isNotEmpty) ...[
                                                  const SizedBox(height: 4),
                                                  Text(
                                                    ch.detail,
                                                    style: const TextStyle(
                                                      fontSize: 12,
                                                      color: AveraTokens.textDim,
                                                      height: 1.4,
                                                    ),
                                                  ),
                                                ],
                                                if (ch.quoteText.isNotEmpty) ...[
                                                  const SizedBox(height: 4),
                                                  Text(
                                                    '“${ch.quoteText}”',
                                                    style: TextStyle(
                                                      fontSize: 11.5,
                                                      fontStyle: FontStyle.italic,
                                                      color: pal.ink,
                                                    ),
                                                  ),
                                                ],
                                                if (d != null && d.item.id > 0 && hasRange) ...[
                                                  const SizedBox(height: 8),
                                                  Wrap(
                                                    spacing: 8,
                                                    runSpacing: 6,
                                                    crossAxisAlignment: WrapCrossAlignment.center,
                                                    children: [
                                                      Text(
                                                        formatSavedRangeMs(ch.startMs, ch.endMs),
                                                        style: const TextStyle(
                                                          fontSize: 10.5,
                                                          color: AveraTokens.textFaint,
                                                          fontFeatures: [FontFeature.tabularFigures()],
                                                        ),
                                                      ),
                                                      GlassCapsule(
                                                        label: savingThis ? '收藏中…' : '收藏本章',
                                                        icon: Icons.bookmark_add_outlined,
                                                        active: savingThis,
                                                        dim: _bookmarkBusyKey.isNotEmpty && !savingThis,
                                                        fontSize: 11,
                                                        padH: 9,
                                                        padV: 4,
                                                        onTap: () {
                                                          if (_bookmarkBusyKey.isEmpty) {
                                                            _bookmarkChapter(ch);
                                                          }
                                                        },
                                                      ),
                                                    ],
                                                  ),
                                                ],
                                              ],
                                            ),
                                          ),
                                        );
                                      },
                                    ),
                                ],

                                // Actors chips
                                if ((item?.actors.isNotEmpty ?? false)) ...[
                                  const SizedBox(height: 16),
                                  const SectionHead(title: '出演'),
                                  const SizedBox(height: 8),
                                  Wrap(
                                    spacing: 8,
                                    runSpacing: 8,
                                    children: item!.actors
                                        .map((a) => GlassCapsule(
                                              label: a,
                                              fontSize: 12,
                                              padH: 11,
                                              padV: 6,
                                            ))
                                        .toList(),
                                  ),
                                ],

                                // Personal tags (account-private, independent from source tags)
                                if (_currentItemId > 0)
                                  PersonalTagsSection(
                                    itemId: _currentItemId,
                                    onOpenTag: _openPersonalTag,
                                  ),

                                // Tags chips
                                if ((item?.tags.isNotEmpty ?? false)) ...[
                                  const SizedBox(height: 16),
                                  const SectionHead(title: '标签与属性'),
                                  const SizedBox(height: 8),
                                  Wrap(
                                    spacing: 6,
                                    runSpacing: 6,
                                    children: item!.tags
                                        .map((t) => Container(
                                              padding: const EdgeInsets.symmetric(
                                                horizontal: 9,
                                                vertical: 4,
                                              ),
                                              decoration: BoxDecoration(
                                                color: pal.cardHi,
                                                borderRadius: BorderRadius.circular(10),
                                                border: Border.all(color: AveraTokens.stroke),
                                              ),
                                              child: Text(
                                                t,
                                                style: const TextStyle(
                                                  fontSize: 11,
                                                  color: AveraTokens.textDim,
                                                ),
                                              ),
                                            ))
                                        .toList(),
                                  ),
                                ],

                                // Plot synopsis
                                if ((item?.plot.isNotEmpty ?? false)) ...[
                                  const SizedBox(height: 16),
                                  const SectionHead(title: '简介'),
                                  const SizedBox(height: 6),
                                  Text(
                                    item!.plot,
                                    maxLines: _plotExpanded ? 40 : 4,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(
                                      fontSize: 12.5,
                                      height: 1.55,
                                      color: AveraTokens.textDim,
                                    ),
                                  ),
                                  GestureDetector(
                                    onTap: () => setState(() => _plotExpanded = !_plotExpanded),
                                    child: Padding(
                                      padding: const EdgeInsets.only(top: 4),
                                      child: Text(
                                        _plotExpanded ? '收起' : '展开全部',
                                        style: TextStyle(fontSize: 11.5, color: pal.ink),
                                      ),
                                    ),
                                  ),
                                ],

                                // Timeline Annotations (jump with file_key!)
                                if ((d?.annotations.isNotEmpty ?? false)) ...[
                                  const SizedBox(height: 16),
                                  SectionHead(title: '时间轴亮点批注', count: '${d!.annotations.length}'),
                                  const SizedBox(height: 8),
                                  for (final a in d.annotations)
                                    Builder(
                                      builder: (_) {
                                        final sourceHint = _annotationSourceLabel(d, a);
                                        return ListTile(
                                          dense: true,
                                          tileColor: pal.card,
                                          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                                          leading: Text(
                                            clock(a.tMs / 1000.0),
                                            style: TextStyle(
                                              fontSize: 12,
                                              fontWeight: FontWeight.w600,
                                              color: pal.ink,
                                            ),
                                          ),
                                          title: Text(
                                            a.body,
                                            style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                                          ),
                                          subtitle: sourceHint.isNotEmpty
                                              ? Text(
                                                  sourceHint,
                                                  maxLines: 1,
                                                  overflow: TextOverflow.ellipsis,
                                                  style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                                                )
                                              : null,
                                          onTap: () => _playAt(a.tMs / 1000.0, fileKey: a.fileKey),
                                        );
                                      },
                                    ),
                                ],

                                // Stills Waterfall Wall
                                if ((d?.stills.isNotEmpty ?? false)) ...[
                                  const SizedBox(height: 18),
                                  SectionHead(title: '剧照', count: '${d!.stills.length} 张'),
                                  const SizedBox(height: 8),
                                  StillsWall(
                                    urls: d.stills,
                                    ratios: d.stillRatios,
                                    onPick: (idx) => Navigator.of(context).push(
                                      MaterialPageRoute(
                                        builder: (_) => ImageViewerPage(
                                          urls: d.stills.map(app.api.resolveUrl).toList(),
                                          initialIndex: idx,
                                          title: d.item.number,
                                        ),
                                      ),
                                    ),
                                  ),
                                ],

                                // User Comments
                                const SizedBox(height: 18),
                                SectionHead(
                                  title: '观影笔记与评价',
                                  count: '${d?.comments.length ?? 0} 条',
                                  trailing: GlassCapsule(
                                    label: '写笔记',
                                    fontSize: 11,
                                    padH: 10,
                                    padV: 4,
                                    onTap: _showCommentDialog,
                                  ),
                                ),
                                const SizedBox(height: 8),
                                if ((d?.comments.isEmpty ?? true))
                                  const Text(
                                    '还没有评价或笔记，点右上角记录第一条。',
                                    style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                                  )
                                else
                                  for (final c in d!.comments.take(6))
                                    Container(
                                      margin: const EdgeInsets.only(bottom: 8),
                                      padding: const EdgeInsets.all(12),
                                      decoration: BoxDecoration(
                                        color: pal.card,
                                        borderRadius: BorderRadius.circular(12),
                                        border: Border.all(color: AveraTokens.stroke),
                                      ),
                                      child: Column(
                                        crossAxisAlignment: CrossAxisAlignment.start,
                                        children: [
                                          Text(
                                            c.body,
                                            style: const TextStyle(
                                              fontSize: 12.5,
                                              color: AveraTokens.textDim,
                                              height: 1.45,
                                            ),
                                          ),
                                          const SizedBox(height: 6),
                                          Row(
                                            children: [
                                              Text(
                                                dateText(c.createdAt),
                                                style: const TextStyle(fontSize: 10, color: AveraTokens.textFaint),
                                              ),
                                              const Spacer(),
                                              if (c.mine)
                                                GestureDetector(
                                                  onTap: () async {
                                                    await app.api.deleteComment(d.item.canonicalKey, c.id);
                                                    _load();
                                                  },
                                                  child: const Text(
                                                    '删除',
                                                    style: TextStyle(fontSize: 10.5, color: AveraTokens.danger),
                                                  ),
                                                ),
                                            ],
                                          ),
                                        ],
                                      ),
                                    ),

                                // Similar Films Row
                                if (_similar.isNotEmpty) ...[
                                  const SizedBox(height: 18),
                                  const SectionHead(title: '相似推荐'),
                                  const SizedBox(height: 10),
                                  SizedBox(
                                    height: 214,
                                    child: ListView.separated(
                                      scrollDirection: Axis.horizontal,
                                      itemCount: _similar.length,
                                      separatorBuilder: (_, _) => const SizedBox(width: 10),
                                      itemBuilder: (_, i) => PosterCard(
                                        item: _similar[i],
                                        fixedWidth: 112,
                                        onTap: () => Navigator.of(context).push(
                                          MaterialPageRoute(
                                            builder: (_) => DetailPage(
                                              canonicalKey: _similar[i].canonicalKey,
                                              previewItem: _similar[i],
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                ],
                              ],
                            ),
                          ),
                        ],
                      ),
                      ),

                      // Floating GlassBack over hero banner
                      Positioned(
                        top: top + 8,
                        left: 12,
                        child: const GlassBack(scrim: true),
                      ),
                      if (canRemoveMetadata || _removingMetadata)
                        Positioned(
                          top: top + 8,
                          right: 12,
                          child: Semantics(
                            label: '更多',
                            button: true,
                            child: Tooltip(
                              message: '更多',
                              child: Material(
                                color: const Color(0x59000000),
                                shape: const CircleBorder(
                                  side: BorderSide(
                                    color: AveraTokens.strokeHi,
                                    width: 0.75,
                                  ),
                                ),
                                clipBehavior: Clip.antiAlias,
                                child: InkWell(
                                  onTap: _removingMetadata || d == null
                                      ? null
                                      : () => _openMoreSheet(d),
                                  child: SizedBox(
                                    width: 38,
                                    height: 38,
                                    child: Center(
                                      child: _removingMetadata
                                          ? const SizedBox(
                                              width: 16,
                                              height: 16,
                                              child: CircularProgressIndicator(
                                                strokeWidth: 2,
                                                color: Colors.white,
                                              ),
                                            )
                                          : const Icon(
                                              Icons.more_horiz_rounded,
                                              size: 20,
                                              color: Colors.white,
                                            ),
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
}

/// Opens the existing story reader for a tracked writing job from Profile -> Writing Activity.
Future<void> openWritingStoryReader(
  BuildContext context, {
  required int itemId,
  required String resumeTicket,
  String fallbackTitle = '',
  String fallbackCanonicalKey = '',
  String style = '',
  int initialChapter = 0,
}) async {
  final ticket = resumeTicket.trim();
  if (itemId <= 0 || ticket.isEmpty) return;
  await Navigator.of(context).push<void>(
    MaterialPageRoute<void>(
      builder: (_) => _StoryModeReaderPage(
        itemId: itemId,
        fallbackTitle: fallbackTitle,
        fallbackCanonicalKey: fallbackCanonicalKey,
        style: style.trim().isNotEmpty ? style.trim() : 'ultimate',
        resumeTicket: ticket,
        initialChapter: initialChapter,
      ),
    ),
  );
}

/// Visual Light-Novel Story Mode Reader (DESIGN_AI_EXPERIENCE.md §2).
class _StoryModeReaderPage extends StatefulWidget {
  const _StoryModeReaderPage({
    required this.itemId,
    required this.fallbackTitle,
    required this.style,
    this.onJumpMs,
    this.fallbackCanonicalKey = '',
    this.resumeTicket = '',
    this.initialChapter = 0,
  });

  final int itemId;
  final String fallbackTitle;
  final String style;
  final ValueChanged<int>? onJumpMs;
  final String fallbackCanonicalKey;
  final String resumeTicket;
  final int initialChapter;

  @override
  State<_StoryModeReaderPage> createState() => _StoryModeReaderPageState();
}

class _StoryModeReaderPageState extends State<_StoryModeReaderPage> {
  bool _loading = true;
  bool _isPendingWriting = false;
  bool _resumeFailed = false;
  bool _resumeAccountSwitched = false;
  String _errorTitle = '';
  String _errorSubtitle = '';
  String _resumeStyle = '';
  String _resolvedCanonicalKey = '';
  _StoryDocument? _doc;
  bool _canWrite = false;
  bool _canSwap = false;
  bool _previous = false;
  String _style = '';
  String _currentId = '';
  String _priorId = '';
  List<String> _available = const [];
  final ScrollController _scrollCtrl = ScrollController();
  final Set<String> _markedSeenTickets = <String>{};
  List<GlobalKey> _pageKeys = const [];
  int? _highlightedPageIdx;
  static const _styleLabels = {
    'ultimate': '交织叙事',
    'light_novel': '轻小说',
    'diary_female': '女主视角',
    'diary_male': '男主视角',
    'erotica': '官能',
    'noir': '速览',
  };

  String _name(String key) => _styleLabels[key] ?? '已存版本';

  String _voiceRevision = '';
  String _explicitRevision = '';
  int? _changingChapter;
  bool _exporting = false;
  int _exportSeq = 0;
  static const _exportSaver = StoryExportSaver();
  static const _voices = {'female': '女主视角', 'male': '男主视角', 'third': '第三人称'};

  String get _activeReadingRevision {
    final primary = _previous ? _priorId : _currentId;
    return primary.isNotEmpty ? primary : _explicitRevision;
  }

  bool _hasVoice(_StoryPageItem page) => !_previous && _voiceRevision.isNotEmpty &&
      page.voice['position'] is int && (_canWrite || page.saved.isNotEmpty);

  Future<void> _choices(_StoryPageItem page, AveraPalette pal) async {
    if (!_hasVoice(page) || _changingChapter != null) return;
    final selected = page.voice['selected'];
    final origin = _voices[page.voice['origin']];
    final position = page.voice['position'] as int;
    final choices = {
      'original': origin == null ? '原文' : '原文 · $origin',
      for (final entry in _voices.entries)
        if (entry.key != page.voice['origin'] && (_canWrite || page.saved.contains(entry.key)))
          entry.key: entry.value,
    };
    final app = AveraAppScope.of(context);
    final scope = _loadedScopeKey;
    final seq = _loadSeq;
    bool reading() => mounted && seq == _loadSeq && scope == _loadedScopeKey &&
        scope == _scopeKey(app) && app.isLoggedIn;
    bool needsWriting(String option) => option != 'original' && !page.saved.contains(option);
    final pick = await showModalBottomSheet<String>(
      context: context, backgroundColor: pal.bgRaised, isScrollControlled: true,
      builder: (ctx) {
        if (!reading() || scope != _scopeKey(AveraAppScope.of(ctx))) {
          return const SizedBox.shrink();
        }
        return SafeArea(child: SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(20, 18, 20, 16),
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('第 $position 章 · 换视角', style: TextStyle(fontSize: 17, color: pal.ink, fontWeight: FontWeight.bold)),
            const SizedBox(height: 10),
            Text(choices.keys.any(needsWriting)
                ? '仅换这一章。新写会参考原文和前后章，使用模型额度。随时可以切回原文。'
                : '只改变你阅读这章的视角，切换已存内容不使用模型。'),
            for (final entry in choices.entries)
              ListTile(
                title: Text(entry.value), contentPadding: EdgeInsets.zero,
                trailing: entry.key == selected ? const Icon(Icons.check) :
                    Text(needsWriting(entry.key) ? '写这一章' : '直接读'),
                onTap: entry.key == selected ? null : () => Navigator.pop(ctx, entry.key),
              ),
          ]),
        ));
      },
    );
    if (!reading() || pick == null || pick == selected) return;
    setState(() {
      _changingChapter = position;
      _exportSeq++;
      _exporting = false;
    });
    void explain(String message) {
      if (mounted && reading()) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
      }
    }
    try {
      final response = await app.api.selectChapterVoice(widget.itemId,
        style: _style, revision: _currentId, voiceRevision: _voiceRevision,
        position: position, pov: pick, write: needsWriting(pick), stillReading: reading,
        onPending: () => explain('正在写作这一章，可离开，从我的 → 写作记录找回'));
      if (!reading()) return;
      if (response['ok'] != true) {
        final detail = _cleanText(response['detail'] ?? response['error']);
        explain(detail.isEmpty ? '这次没能换视角，原文仍可阅读。' : detail);
        return;
      }
      final res = await app.api.getUserStory(widget.itemId, style: _style,
          auto: false, readOnly: true, stillReading: reading);
      if (!reading()) return;
      final document = _parseStoryResponse(res, widget.fallbackTitle);
      if (document == null || res['active_revision'] != _currentId || res['style'] != _style ||
          !document.pages.any((p) => p.voice['position'] == position && p.voice['selected'] == pick)) {
        explain('这一稿已变化，请重新打开阅读。');
        return;
      }
      setState(() {
        _doc = document;
        _voiceRevision = _cleanText(res['voice_revision']);
        _explicitRevision = _cleanText(res['revision']);
      });
    } on ApiException catch (e) {
      explain(e.statusCode == 409 ? '这一稿已变化，请重新打开阅读。'
          : e.statusCode == 403 ? '当前账号不能新写这一章，原文仍可阅读。'
          : '暂时无法更新这一章，请稍后重新打开。');
    } catch (_) {
      explain('暂时无法更新这一章，请稍后重新打开。');
    } finally {
      if (reading()) setState(() => _changingChapter = null);
    }
  }

  Future<bool> _confirm(String title, String note, String action) async {
    final scope = _loadedScopeKey;
    final ok = await showDialog<bool>(context: context, builder: (ctx) => AlertDialog(
      title: Text(title), content: Text(note), actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('取消')),
        TextButton(onPressed: () => Navigator.pop(ctx, true), child: Text(action)),
      ],
    ));
    return ok == true && mounted && _loadedScopeKey == scope;
  }

  Future<void> _replace() async {
    if (!await _confirm('换回上一稿？', '片库会优先打开这一稿。两稿都会保留。', '换回')) return;
    if (!mounted) return;
    final scope = _loadedScopeKey;
    final app = AveraAppScope.of(context);
    try {
      await app.api.swapStoryDrafts(widget.itemId, _style, _currentId, _priorId);
      if (mounted && scope == _loadedScopeKey) await _load(style: _style);
    } catch (_) {
      if (mounted && scope == _loadedScopeKey) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('稿件可能已经变化，请重新打开对照')));
      }
    }
  }

  String _progress = '';

  Future<void> _write(String style, {bool rewrite = false}) async {
    final saved = _available.contains(style) && !rewrite;
    if (!saved && !await _confirm('${rewrite ? "重写" : "新写"}${_name(style)}？',
      '长篇分段写作会使用较多模型额度。${rewrite ? "完成后保留新稿和当前稿。" : "已有的其他版本会保留。"}', '开始')) {
      return;
    }
    if (mounted) await _load(style: style, rewrite: rewrite);
  }

  Future<void> _exportStoryHtml() async {
    if (_exporting || _loading || _changingChapter != null || _doc == null) {
      return;
    }
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('请先登录后再导出图文网页。')),
      );
      return;
    }

    final scope = _loadedScopeKey;
    final loadSeq = _loadSeq;
    final exportSeq = ++_exportSeq;
    final style = _style.trim();
    final previous = _previous;
    final revision = _activeReadingRevision.trim();
    final voiceRevision = previous ? '' : _voiceRevision.trim();
    final docTitle = _doc!.title;

    bool isStillCurrent() =>
        mounted &&
        exportSeq == _exportSeq &&
        loadSeq == _loadSeq &&
        scope == _loadedScopeKey &&
        scope == _scopeKey(app) &&
        app.isLoggedIn &&
        _style.trim() == style &&
        _previous == previous &&
        _activeReadingRevision.trim() == revision &&
        (previous || _voiceRevision.trim() == voiceRevision) &&
        _changingChapter == null;

    if (widget.itemId <= 0 || style.isEmpty || revision.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('当前稿件版本信息不完整，可能是服务端版本较旧，请升级服务端或重新打开阅读页后再试。'),
        ),
      );
      return;
    }

    setState(() => _exporting = true);
    try {
      final request = StoryExportRequest(
        itemId: widget.itemId,
        style: style,
        plotOnly: false,
        previous: previous,
        revision: revision,
        voiceRevision: voiceRevision,
      );
      final fileName = buildSafeStoryExportFileName(
        title: docTitle.isNotEmpty ? docTitle : widget.fallbackTitle,
        itemId: widget.itemId,
        styleLabel: _name(style),
        previous: previous,
      );
      final outcome = await exportIllustratedStoryHtml(
        request: request,
        fileName: fileName,
        fetchHtml: app.api.exportUserStoryHtml,
        isStillCurrent: isStillCurrent,
        saver: _exportSaver,
      );
      if (!mounted || scope != _loadedScopeKey) return;
      if (outcome == StoryExportOutcome.saved) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('图文网页已保存到所选位置')),
        );
      } else if (outcome == StoryExportOutcome.cancelled &&
          exportSeq == _exportSeq) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('已取消保存')),
        );
      }
    } on StoryExportException catch (e) {
      if (mounted &&
          scope == _loadedScopeKey &&
          loadSeq == _loadSeq &&
          exportSeq == _exportSeq) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(e.userMessage)),
        );
      }
    } catch (_) {
      if (mounted &&
          scope == _loadedScopeKey &&
          loadSeq == _loadSeq &&
          exportSeq == _exportSeq) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('导出图文网页失败，请稍后重试。')),
        );
      }
    } finally {
      if (mounted && exportSeq == _exportSeq) {
        setState(() => _exporting = false);
      }
    }
  }

  Widget _storyTools() => Wrap(spacing: 8, runSpacing: 6, children: [
    PopupMenuButton<String>(
      onSelected: (value) => _write(value),
      itemBuilder: (_) => [
        for (final entry in _styleLabels.entries)
          if (_canWrite || _available.contains(entry.key))
            PopupMenuItem(value: entry.key, child: Text('${entry.value}  ·  ${_available.contains(entry.key) ? "已保存" : "写这一版"}')),
      ],
      child: Chip(label: Text('${_name(_style)} ▾')),
    ),
    if (_priorId.isNotEmpty || _previous)
      ActionChip(label: Text(_previous ? '回到当前稿' : '读上一稿'),
        onPressed: () => _load(style: _style, previous: !_previous)),
    if (_previous && _canSwap)
      ActionChip(label: const Text('换回这一稿'), onPressed: _replace),
    if (_canWrite && !_previous)
      ActionChip(label: const Text('重写'), onPressed: () => _write(_style, rewrite: true)),
    ActionChip(
      label: Text(_exporting ? '正在导出…' : '导出图文网页'),
      onPressed: _exporting || _changingChapter != null ? null : _exportStoryHtml,
    ),
  ]);
  int _loadSeq = 0;
  String _loadedScopeKey = '';

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  @override
  void initState() {
    super.initState();
    _resolvedCanonicalKey = widget.fallbackCanonicalKey.trim();
    _resumeStyle = widget.style.trim();
    WidgetsBinding.instance.addPostFrameCallback(
      (_) => _load(resumeTicket: widget.resumeTicket),
    );
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _loadSeq++;
      _exportSeq++;
      _canWrite = false;
      _available = const [];
      _previous = false;
      _style = '';
      _currentId = '';
      _priorId = '';
      _voiceRevision = '';
      _explicitRevision = '';
      _changingChapter = null;
      _exporting = false;
      _isPendingWriting = false;
      _resumeFailed = false;
      _highlightedPageIdx = null;
      _pageKeys = const [];
      _doc = null;
      _errorTitle = '';
      _errorSubtitle = '';
      if (widget.resumeTicket.isNotEmpty) {
        _resumeAccountSwitched = true;
        _loading = false;
        _errorTitle = '账号或会话已切换';
        _errorSubtitle = '请返回写作记录重新查看当前账号的稿件';
        return;
      }
      _loading = app.isLoggedIn;
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _load();
        });
      }
    }
  }

  @override
  void dispose() {
    _loadSeq++;
    _exportSeq++;
    _scrollCtrl.dispose();
    super.dispose();
  }

  void _markTicketSeen(AveraAppState app, String ticket, String expectedScope) {
    final clean = ticket.trim();
    if (clean.isEmpty || !_markedSeenTickets.add(clean)) return;
    if (!app.isLoggedIn || _scopeKey(app) != expectedScope) return;
    unawaited(app.api.markWritingSeen(clean).catchError((_) {}));
  }

  int? _resolveResumePageIndex(_StoryDocument doc, int chapter1Based) {
    if (chapter1Based < 1 || doc.pages.isEmpty) return null;
    for (int i = 0; i < doc.pages.length; i++) {
      final p = doc.pages[i];
      if (p.voice['position'] == chapter1Based || p.idx == chapter1Based) {
        return i;
      }
    }
    return (chapter1Based - 1).clamp(0, doc.pages.length - 1);
  }

  void _scrollToChapterIndex(int? idx, int seq) {
    if (idx == null || idx < 0 || idx >= _pageKeys.length) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || seq != _loadSeq) return;
      final ctx = _pageKeys[idx].currentContext;
      if (ctx != null) {
        Scrollable.ensureVisible(
          ctx,
          duration: const Duration(milliseconds: 280),
          alignment: 0.06,
        );
      }
    });
  }

  void _handleJumpMs(int ms) {
    final cb = widget.onJumpMs;
    if (cb != null) {
      cb(ms);
      return;
    }
    final key = _resolvedCanonicalKey.trim();
    if (key.isEmpty) return;
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => DetailPage(
          canonicalKey: key,
          initialStartSec: ms / 1000.0,
          autoPlayOnEnter: true,
        ),
      ),
    );
  }

  static String _friendlyFailureText(dynamic raw) {
    final s = _cleanText(raw);
    if (s.isEmpty || s.length > 120) return '';
    if (RegExp(r'(https?://|[\\/]|traceback|exception|stack\s*trace)', caseSensitive: false)
        .hasMatch(s)) {
      return '';
    }
    if (!RegExp(r'[\u4e00-\u9fff]').hasMatch(s)) return '';
    return s;
  }

  static String _cleanText(dynamic raw) {
    if (raw is! String) return '';
    return raw.trim();
  }

  static _StoryDocument? _parseStoryResponse(
    Map<String, dynamic> res,
    String fallbackTitle,
  ) {
    if (res['ok'] != true) return null;
    final rawPages = res['pages'];
    if (rawPages is! List) return null;

    final pages = <_StoryPageItem>[];
    for (final raw in rawPages) {
      if (raw is! Map) continue;
      final m = Map<String, dynamic>.from(raw);
      final title = _cleanText(m['title']);
      final idx = (m['idx'] as num?)?.toInt();
      final rawStart = (m['start_ms'] as num?)?.toInt() ?? 0;
      final startMs = rawStart < 0 ? 0 : rawStart;
      final rawEnd = (m['end_ms'] as num?)?.toInt() ?? 0;
      final endMs = rawEnd < 0 ? 0 : rawEnd;
      final narration = _cleanText(m['narration']);
      final quote = m['inline_dialogue'] == true ? '' : _cleanText(m['quote']);
      final contextText = _cleanText(m['context']);

      if (narration.isEmpty && quote.isEmpty && contextText.isEmpty) {
        continue;
      }

      final images = <String>[];
      final rawFrames = m['frames'];
      if (rawFrames is List) {
        for (final f in rawFrames) {
          final cleaned = _cleanText(f);
          if (cleaned.isNotEmpty && !images.contains(cleaned)) {
            images.add(cleaned);
          }
        }
      }
      if (images.isEmpty) {
        final thumb = _cleanText(m['thumb']);
        if (thumb.isNotEmpty) images.add(thumb);
      }

      pages.add(_StoryPageItem(
        title: title,
        idx: idx,
        startMs: startMs,
        endMs: endMs,
        narration: narration,
        quote: quote,
        contextText: contextText,
        pov: _cleanText(m['pov']),
        voice: m['voice'] is Map ? Map<String, dynamic>.from(m['voice']) : const {},
        images: images,
      ));
    }

    if (pages.isEmpty) return null;

    final parsedTitle = _cleanText(res['title']);
    return _StoryDocument(
      title: parsedTitle.isNotEmpty ? parsedTitle : fallbackTitle,
      epigraph: _cleanText(res['epigraph']),
      pages: pages,
    );
  }

  Future<void> _load({
    String? style,
    bool previous = false,
    bool rewrite = false,
    String resumeTicket = '',
    bool forceReadOnly = false,
  }) async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    _loadedScopeKey = reqScope;
    if (!app.isLoggedIn) {
      _loadSeq++;
      setState(() {
        _loading = false;
        _isPendingWriting = false;
        _resumeFailed = false;
        _doc = null;
        _errorTitle = '请先登录后再查看';
        _errorSubtitle = '登录账号后可重新尝试打开故事模式';
      });
      return;
    }

    final ticket = resumeTicket.trim();
    final isResume = ticket.isNotEmpty;
    final seq = ++_loadSeq;
    _exportSeq++;
    setState(() {
      _changingChapter = null;
      _exporting = false;
      _loading = true;
      _isPendingWriting = false;
      _resumeFailed = false;
      _highlightedPageIdx = null;
      _progress = '';
      _errorTitle = '';
      _errorSubtitle = '';
    });

    bool stillHere() => mounted && seq == _loadSeq && _loadedScopeKey == reqScope;

    try {
      Map<String, dynamic> caps = const {};
      if (isResume) {
        try {
          caps = await app.api.getExperienceCapabilities(widget.itemId);
        } catch (_) {
          caps = const {};
        }
      } else {
        caps = await app.api.getExperienceCapabilities(widget.itemId);
      }
      if (!stillHere()) return;

      final Map<String, dynamic> res;
      if (isResume) {
        res = await app.api.resumeUserStory(
          widget.itemId,
          ticket: ticket,
          stillReading: stillHere,
          onProgress: (done, total) {
            if (!stillHere()) return;
            setState(() {
              _isPendingWriting = true;
              _progress = total <= 0
                  ? '正在准备中…'
                  : (done <= 0
                      ? '正在安排 $total 章的讲述者和情节…'
                      : '已写 $done / $total 章');
            });
          },
        );
      } else {
        final saved = caps['cached_story_styles'];
        final hasSaved = saved is List && saved.isNotEmpty;
        final cached = saved is List && saved.contains(style);
        res = await app.api.getUserStory(
          widget.itemId,
          style: style ?? widget.style,
          auto: style == null,
          readOnly: forceReadOnly ||
              previous ||
              (!rewrite && (caps['story'] != true || cached || (style == null && hasSaved))),
          previous: previous,
          regenerate: rewrite,
          revision: rewrite ? _currentId : '',
          stillReading: stillHere,
          onProgress: (done, total) {
            if (!stillHere()) return;
            setState(() {
              _isPendingWriting = true;
              _progress = total <= 0
                  ? '正在准备中…'
                  : (done <= 0
                      ? '正在安排 $total 章的讲述者和情节…'
                      : '已写 $done / $total 章');
            });
          },
        );
      }
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq ||
          _scopeKey(currentApp) != reqScope ||
          !currentApp.isLoggedIn) {
        return;
      }
      if (res.isEmpty) return;

      final doc = _parseStoryResponse(res, widget.fallbackTitle);
      final warning = _cleanText(res['warning']);
      final errorMsg = _friendlyFailureText(res['error'] ?? res['detail']);
      if (doc != null && warning.isNotEmpty) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(warning)));
      } else if (!isResume && doc == null) {
        final message = _cleanText(res['warning'] ?? res['error']);
        if (message.isNotEmpty) {
          ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
        }
      }
      if (doc == null && _doc != null && !isResume) {
        setState(() {
          _loading = false;
          _isPendingWriting = false;
        });
        return;
      }
      if (doc == null) {
        if (isResume) {
          _markTicketSeen(currentApp, ticket, reqScope);
          final resStyle = _cleanText(res['style']);
          final stateStr = _cleanText(res['state']).toLowerCase();
          final interrupted = stateStr == 'interrupted';
          setState(() {
            _doc = null;
            _canWrite = caps['story'] == true;
            _resumeFailed = true;
            if (resStyle.isNotEmpty) _resumeStyle = resStyle;
            _loading = false;
            _isPendingWriting = false;
            _errorTitle = interrupted ? '本次写作已中断' : '本次写作未能完成';
            _errorSubtitle = errorMsg.isNotEmpty
                ? errorMsg
                : (warning.isNotEmpty
                    ? warning
                    : '原有已存旧稿不受影响，可直接查看旧稿，不会自动重新写作。');
          });
          return;
        }
        setState(() {
          _doc = null;
          _loading = false;
          _isPendingWriting = false;
          _errorTitle = '暂无可阅读的故事内容';
          _errorSubtitle = forceReadOnly
              ? '当前风格尚未保存旧稿，如需写作可返回或手动触发'
              : '本片故事尚未准备好，请稍后重试';
        });
        return;
      }

      final resumeChapterRaw = (res['resume_chapter'] as num?)?.toInt() ?? 0;
      final targetChapter = isResume
          ? (resumeChapterRaw > 0 ? resumeChapterRaw : widget.initialChapter)
          : 0;
      final targetIdx = targetChapter > 0
          ? _resolveResumePageIndex(doc, targetChapter)
          : null;
      final nextKeys = List<GlobalKey>.generate(doc.pages.length, (_) => GlobalKey());
      final ck = _cleanText(res['canonical_key']);
      final nextStyle = _cleanText(res['style']);

      setState(() {
        _doc = doc;
        _pageKeys = nextKeys;
        _highlightedPageIdx = targetIdx;
        if (ck.isNotEmpty) _resolvedCanonicalKey = ck;
        _canWrite = caps['story'] == true;
        _previous = res['previous'] == true;
        _style = nextStyle.isNotEmpty ? nextStyle : (style ?? widget.style);
        if (_style.isNotEmpty) _resumeStyle = _style;
        _currentId = _cleanText(res['active_revision']);
        _voiceRevision = _cleanText(res['voice_revision']);
        _priorId = _cleanText(res['previous_revision']);
        _explicitRevision = _cleanText(res['revision']);
        _canSwap = res['can_swap'] == true;
        final ids = res['available_styles'];
        _available = ids is List ? ids.whereType<String>().toList() : [_style];
        _loading = false;
        _isPendingWriting = false;
        _resumeFailed = false;
      });
      if (isResume) {
        _markTicketSeen(currentApp, ticket, reqScope);
        _scrollToChapterIndex(targetIdx, seq);
      }
    } on ApiException catch (e) {
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq || _scopeKey(currentApp) != reqScope) return;
      final isDenied = e.statusCode == 401 || e.statusCode == 403;
      final isUnavailable =
          e.statusCode == 400 || e.statusCode == 404 || e.statusCode == 410 || e.statusCode == 503;
      setState(() {
        _doc = null;
        _loading = false;
        _isPendingWriting = false;
        _resumeFailed = isResume && (e.statusCode == 404 || e.statusCode == 410);
        _errorTitle = isDenied
            ? '暂未开放故事阅读'
            : (isResume && (e.statusCode == 404 || e.statusCode == 410)
                ? '这次写作记录已失效或未完成'
                : (isUnavailable ? '故事暂不可用' : '故事加载失败'));
        _errorSubtitle = isDenied
            ? '当前账号暂无法查看该故事内容'
            : (isResume && (e.statusCode == 404 || e.statusCode == 410)
                ? '可直接查看已存旧稿，系统不会自动重新写作'
                : (isUnavailable
                    ? '本片暂未生成可阅读的故事内容，请稍后重试'
                    : '暂时无法获取故事内容，请稍后重试'));
      });
    } catch (_) {
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq || _scopeKey(currentApp) != reqScope) return;
      setState(() {
        _doc = null;
        _loading = false;
        _isPendingWriting = false;
        _errorTitle = '故事加载失败';
        _errorSubtitle = '网络连接不太稳定，请稍后重试';
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final doc = _doc;
    final headerSubtitle = doc?.title ?? widget.fallbackTitle;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(title: '视觉轻小说故事模式', subtitle: headerSubtitle),
            Expanded(
              child: _loading
                  ? Center(
                      child: Padding(
                        padding: const EdgeInsets.symmetric(horizontal: 24),
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            CircularProgressIndicator(color: pal.accent),
                            const SizedBox(height: 12),
                            Text(
                              _progress.isEmpty ? '正在准备故事章节…' : _progress,
                              textAlign: TextAlign.center,
                              style: const TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.w500,
                                color: AveraTokens.textPrimary,
                              ),
                            ),
                            if (_isPendingWriting) ...[
                              const SizedBox(height: 8),
                              const Text(
                                '可离开，从我的 → 写作记录找回',
                                textAlign: TextAlign.center,
                                style: TextStyle(
                                  fontSize: 12.5,
                                  color: AveraTokens.textDim,
                                ),
                              ),
                              const SizedBox(height: 4),
                              const Text(
                                '离开此页仅停止查询，不会中断写作',
                                textAlign: TextAlign.center,
                                style: TextStyle(
                                  fontSize: 11.5,
                                  color: AveraTokens.textFaint,
                                ),
                              ),
                            ],
                          ],
                        ),
                      ),
                    )
                  : doc == null
                      ? _buildEmptyOrFailure(pal)
                      : SingleChildScrollView(
                          controller: _scrollCtrl,
                          padding: const EdgeInsets.fromLTRB(16, 4, 16, 36),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              _storyTools(),
                              if (_style == 'ultimate')
                                const Text('每章一个视角，文风随情绪变化', style: TextStyle(color: AveraTokens.textDim)),
                              const SizedBox(height: 12),
                              if (doc.epigraph.isNotEmpty) ...[
                                Container(
                                  padding: const EdgeInsets.all(14),
                                  decoration: BoxDecoration(
                                    color: pal.card,
                                    borderRadius: BorderRadius.circular(14),
                                    border: Border.all(color: AveraTokens.stroke),
                                  ),
                                  child: Text(
                                    doc.epigraph,
                                    style: const TextStyle(
                                      fontSize: 13.5,
                                      height: 1.6,
                                      color: AveraTokens.textPrimary,
                                    ),
                                  ),
                                ),
                                const SizedBox(height: 14),
                              ],
                              for (int i = 0; i < doc.pages.length; i++)
                                _buildPageCard(app, pal, doc.pages[i], i),
                            ],
                          ),
                        ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildEmptyOrFailure(AveraPalette pal) {
    if (_resumeAccountSwitched) {
      return AveraEmptyState(
        icon: Icons.switch_account_rounded,
        title: _errorTitle.isNotEmpty ? _errorTitle : '账号或会话已切换',
        subtitle: _errorSubtitle.isNotEmpty ? _errorSubtitle : '请返回重新打开写作记录',
        actionLabel: '返回',
        onAction: () => Navigator.of(context).maybePop(),
      );
    }
    if (_resumeFailed) {
      final targetStyle =
          _resumeStyle.isNotEmpty ? _resumeStyle : widget.style;
      return Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(24, 24, 24, 32),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.menu_book_outlined, size: 40, color: AveraTokens.textFaint),
              const SizedBox(height: 12),
              Text(
                _errorTitle.isNotEmpty ? _errorTitle : '本次写作未能完成',
                textAlign: TextAlign.center,
                style: const TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.w600,
                  color: AveraTokens.textPrimary,
                ),
              ),
              const SizedBox(height: 8),
              Text(
                _errorSubtitle.isNotEmpty
                    ? _errorSubtitle
                    : '原有已存旧稿不受影响，可直接查看旧稿，不会自动重新写作。',
                textAlign: TextAlign.center,
                style: const TextStyle(
                  fontSize: 13,
                  height: 1.5,
                  color: AveraTokens.textDim,
                ),
              ),
              const SizedBox(height: 16),
              Wrap(
                spacing: 10,
                runSpacing: 10,
                alignment: WrapAlignment.center,
                children: [
                  GlassCapsule(
                    label: '查看已存旧稿',
                    active: true,
                    fontSize: 12.5,
                    padH: 14,
                    padV: 8,
                    onTap: () => _load(
                      style: targetStyle.isNotEmpty ? targetStyle : null,
                      forceReadOnly: true,
                    ),
                  ),
                  if (_canWrite && targetStyle.isNotEmpty)
                    GlassCapsule(
                      label: '重新写作',
                      fontSize: 12.5,
                      padH: 14,
                      padV: 8,
                      onTap: () => _write(targetStyle, rewrite: true),
                    ),
                ],
              ),
            ],
          ),
        ),
      );
    }
    return AveraEmptyState(
      icon: Icons.menu_book_outlined,
      title: _errorTitle.isNotEmpty ? _errorTitle : '暂无可阅读的故事内容',
      subtitle: _errorSubtitle.isNotEmpty ? _errorSubtitle : '请稍后重试',
      actionLabel: widget.resumeTicket.isNotEmpty ? '重新查询' : '重试',
      onAction: () => _load(resumeTicket: widget.resumeTicket),
    );
  }

  Widget _buildPageCard(
    AveraAppState app,
    AveraPalette pal,
    _StoryPageItem page,
    int index,
  ) {
    final resolvedImages = page.images
        .map(app.api.resolveUrl)
        .where((u) => u.isNotEmpty)
        .toList();
    final pageTitle = page.title.isNotEmpty
        ? page.title
        : '第 ${page.idx ?? (index + 1)} 幕';
    final isHighlighted = _highlightedPageIdx == index;
    final cardKey = index < _pageKeys.length ? _pageKeys[index] : null;
    final canJump = widget.onJumpMs != null || _resolvedCanonicalKey.isNotEmpty;

    return Container(
      key: cardKey,
      margin: const EdgeInsets.only(bottom: 14),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(
          color: isHighlighted ? pal.ink.withValues(alpha: 0.55) : AveraTokens.stroke,
          width: isHighlighted ? 1.2 : 1,
        ),
      ),
      clipBehavior: Clip.antiAlias,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (resolvedImages.isNotEmpty)
            _StoryPageFrames(urls: resolvedImages, pal: pal),
          Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        pageTitle,
                        style: TextStyle(
                          fontSize: 14.5,
                          fontWeight: FontWeight.bold,
                          color: pal.ink,
                        ),
                      ),
                    ),
                    if (canJump) ...[
                      const SizedBox(width: 8),
                      GlassCapsule(
                        label: '空降 ${clock(page.startMs / 1000)}',
                        fontSize: 11,
                        padH: 9,
                        padV: 4,
                        onTap: () => _handleJumpMs(page.startMs),
                      ),
                    ],
                  ],
                ),
                if (_hasVoice(page))
                  TextButton.icon(
                    onPressed: _changingChapter == null ? () => _choices(page, pal) : null,
                    icon: const Icon(Icons.record_voice_over_outlined, size: 17),
                    label: Text(_changingChapter == page.voice['position']
                        ? '正在换视角…' : '${_voices[page.pov] ?? "原文"} · 换视角'),
                  )
                else if (_voices.containsKey(page.pov))
                  Text(_voices[page.pov]!, style: TextStyle(fontSize: 12, color: pal.ink)),
                if (page.narration.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  Text(
                    page.narration,
                    style: const TextStyle(
                      fontSize: 15.5,
                      height: 1.85,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                ],
                if (page.quote.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  ClipRRect(
                    borderRadius: BorderRadius.circular(10),
                    child: Container(
                      width: double.infinity,
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 8,
                      ),
                      decoration: BoxDecoration(
                        color: pal.cardHi,
                        border: Border(
                          left: BorderSide(
                            color: pal.accent.withValues(alpha: 0.6),
                            width: 2.5,
                          ),
                        ),
                      ),
                      child: Text(
                        '“${page.quote}”',
                        style: TextStyle(
                          fontSize: 12.5,
                          height: 1.5,
                          fontStyle: FontStyle.italic,
                          color: pal.ink,
                        ),
                      ),
                    ),
                  ),
                ],
                if (page.contextText.isNotEmpty && page.pov.isEmpty) ...[
                  const SizedBox(height: 6),
                  Text(
                    page.contextText,
                    style: const TextStyle(
                      fontSize: 11.5,
                      height: 1.45,
                      color: AveraTokens.textDim,
                    ),
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _StoryPageFrames extends StatefulWidget {
  const _StoryPageFrames({
    required this.urls,
    required this.pal,
  });

  final List<String> urls;
  final AveraPalette pal;

  @override
  State<_StoryPageFrames> createState() => _StoryPageFramesState();
}

class _StoryPageFramesState extends State<_StoryPageFrames> {
  int _idx = 0;

  @override
  Widget build(BuildContext context) {
    if (widget.urls.length == 1) {
      return AspectRatio(
        aspectRatio: 16 / 9,
        child: AveraCachedImage(url: widget.urls.first, fit: BoxFit.cover),
      );
    }
    final activeIdx = _idx.clamp(0, widget.urls.length - 1);
    return AspectRatio(
      aspectRatio: 16 / 9,
      child: Stack(
        fit: StackFit.expand,
        children: [
          PageView.builder(
            itemCount: widget.urls.length,
            onPageChanged: (i) => setState(() => _idx = i),
            itemBuilder: (_, i) => AveraCachedImage(
              url: widget.urls[i],
              fit: BoxFit.cover,
            ),
          ),
          Positioned(
            right: 8,
            bottom: 8,
            child: IgnorePointer(
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                decoration: BoxDecoration(
                  color: widget.pal.bgRaised.withValues(alpha: 0.78),
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: AveraTokens.stroke, width: 0.5),
                ),
                child: Text(
                  '${activeIdx + 1} / ${widget.urls.length}',
                  style: const TextStyle(
                    fontSize: 10,
                    color: AveraTokens.textPrimary,
                    fontFeatures: [FontFeature.tabularFigures()],
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _StoryDocument {
  const _StoryDocument({
    required this.title,
    required this.epigraph,
    required this.pages,
  });

  final String title;
  final String epigraph;
  final List<_StoryPageItem> pages;
}

class _StoryPageItem {
  const _StoryPageItem({
    required this.title,
    required this.idx,
    required this.startMs,
    required this.endMs,
    required this.narration,
    required this.quote,
    required this.contextText,
    required this.pov,
    required this.voice,
    required this.images,
  });

  final String title;
  final int? idx;
  final int startMs;
  final int endMs;
  final String narration;
  final String quote;
  final String contextText;
  final String pov;
  final Map<String, dynamic> voice;
  List get saved => voice['saved'] is List ? voice['saved'] as List : const [];
  final List<String> images;
}
