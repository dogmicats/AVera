part of 'discover_page.dart';

class _PoolCounts {
  const _PoolCounts({
    this.review = 0,
    this.recent = 0,
    this.wanted = 0,
    this.deferred = 0,
    this.fulfilled = 0,
    this.history = 0,
    this.present = false,
  });

  final int review;
  final int recent;
  final int wanted;
  final int deferred;
  final int fulfilled;
  final int history;
  final bool present;

  int countForState(String state) => switch (state) {
        'review' => review,
        'recent' => recent,
        'wanted' => wanted,
        'deferred' => deferred,
        'fulfilled' => fulfilled,
        'history' => history,
        _ => 0,
      };

  static _PoolCounts fromJson(Object? raw) {
    if (raw is! Map) return const _PoolCounts();
    int readInt(String key) => raw[key] is num ? (raw[key] as num).toInt() : 0;
    return _PoolCounts(
      review: readInt('review'),
      recent: readInt('recent'),
      wanted: readInt('wanted'),
      deferred: readInt('deferred'),
      fulfilled: readInt('fulfilled'),
      history: readInt('history'),
      present: true,
    );
  }
}

class _PoolSummary {
  const _PoolSummary({
    this.review = 0,
    this.recent = 0,
    this.wanted = 0,
    this.history = 0,
    this.issues = 0,
    this.available = false,
  });

  final int review;
  final int recent;
  final int wanted;
  final int history;
  final int issues;
  final bool available;

  static _PoolSummary fromJson(Object? raw) {
    if (raw is! Map) return const _PoolSummary();
    int readInt(String key) => raw[key] is num ? (raw[key] as num).toInt() : 0;
    return _PoolSummary(
      review: readInt('review'),
      recent: readInt('recent'),
      wanted: readInt('wanted'),
      history: readInt('history'),
      issues: readInt('issues'),
      available: true,
    );
  }
}

class _PoolJobRef {
  const _PoolJobRef({required this.taskId, required this.state});

  final String taskId;
  final String state;
}

class _PoolReviewInfo {
  const _PoolReviewInfo({
    this.originalTitle = '',
    this.series = '',
    this.stills = const [],
    this.reasons = const [],
    this.origins = const [],
    this.notes = const [],
    this.missing = const [],
    this.message = '',
    this.sources = const [],
    this.status = '',
    this.receivedAt = '',
    this.availableAt = '',
    this.rating,
    this.ratingSource = '',
    this.canCheck = false,
    this.auto = false,
    this.present = false,
  });

  final String originalTitle;
  final String series;
  final List<String> stills;
  final List<String> reasons;
  final List<String> origins;
  final List<String> notes;
  final List<String> missing;
  final String message;
  final List<String> sources;
  final String status;
  final String receivedAt;
  final String availableAt;
  final double? rating;
  final String ratingSource;
  final bool canCheck;
  final bool auto;
  final bool present;

  bool get hasVerifiedRating =>
      rating != null && rating!.isFinite && rating! > 0 && ratingSource.isNotEmpty;

  String get verifiedRatingLabel =>
      hasVerifiedRating ? '评分 ${rating!.toStringAsFixed(1)} · $ratingSource' : '';

  static List<String> _strList(Object? raw) {
    if (raw is! List) return const [];
    final out = <String>[];
    for (final e in raw) {
      final s = '$e'.trim();
      if (s.isNotEmpty) out.add(s);
    }
    return List<String>.unmodifiable(out);
  }

  static double? _parseRating(Object? raw) {
    final v = raw is num ? raw.toDouble() : (raw is String ? double.tryParse(raw.trim()) : null);
    if (v == null || !v.isFinite || v <= 0) return null;
    return v;
  }

  static String _parseFieldSource(Object? fieldSources, String key) {
    if (fieldSources is! Map) return '';
    final raw = fieldSources[key];
    if (raw is String) return raw.trim();
    if (raw is List) return _strList(raw).join(' / ');
    return '';
  }

  static _PoolReviewInfo fromJson(Object? raw) {
    if (raw is! Map) return const _PoolReviewInfo();
    final rawStills = _strList(raw['stills']).where(_isSafeServerRelativePath).toList(growable: false);
    final ratingSource = _parseFieldSource(raw['field_sources'], 'rating');
    return _PoolReviewInfo(
      originalTitle: '${raw['original_title'] ?? ''}'.trim(),
      series: '${raw['series'] ?? ''}'.trim(),
      stills: List<String>.unmodifiable(rawStills),
      reasons: _strList(raw['reasons']),
      origins: _strList(raw['origins']),
      notes: _strList(raw['notes']),
      missing: _strList(raw['missing']),
      message: '${raw['message'] ?? ''}'.trim(),
      sources: _strList(raw['sources']),
      status: '${raw['status'] ?? ''}'.trim().toLowerCase(),
      receivedAt: '${raw['received_at'] ?? ''}'.trim(),
      availableAt: '${raw['available_at'] ?? ''}'.trim(),
      rating: ratingSource.isNotEmpty ? _parseRating(raw['rating']) : null,
      ratingSource: ratingSource,
      canCheck: raw['can_check'] == true,
      auto: raw['auto'] == true,
      present: true,
    );
  }
}

class _PoolWorkInfo {
  const _PoolWorkInfo({
    this.archived = false,
    this.itemId,
    this.availability = 'none',
    this.statusLabel = '',
    this.progressLabel = '',
    this.marks = const [],
    this.newMarks = const [],
    this.resourceCount = 0,
    this.originCount = 0,
    this.stage = '',
    this.revision = '',
    this.firstSeen = '',
    this.jobs = const [],
    this.present = false,
  });

  final bool archived;
  final int? itemId;
  final String availability;
  final String statusLabel;
  final String progressLabel;
  final List<String> marks;
  final List<String> newMarks;
  final int resourceCount;
  final int originCount;
  final String stage;
  final String revision;
  final String firstSeen;
  final List<_PoolJobRef> jobs;
  final bool present;

  static _PoolWorkInfo fromJson(Object? raw) {
    if (raw is! Map) return const _PoolWorkInfo();
    final jobs = <_PoolJobRef>[];
    if (raw['jobs'] is List) {
      for (final e in (raw['jobs'] as List)) {
        if (e is Map) {
          final tid = '${e['task_id'] ?? ''}'.trim();
          final st = '${e['state'] ?? ''}'.trim();
          if (tid.isNotEmpty || st.isNotEmpty) {
            jobs.add(_PoolJobRef(taskId: tid, state: st));
          }
        }
      }
    }
    return _PoolWorkInfo(
      archived: raw['archived'] == true,
      itemId: raw['item_id'] is num ? (raw['item_id'] as num).toInt() : null,
      availability: '${raw['availability'] ?? 'none'}'.trim().toLowerCase(),
      statusLabel: '${raw['status_label'] ?? ''}'.trim(),
      progressLabel: '${raw['progress_label'] ?? ''}'.trim(),
      marks: _PoolReviewInfo._strList(raw['marks']),
      newMarks: _PoolReviewInfo._strList(raw['new_marks']),
      resourceCount: raw['resource_count'] is num ? (raw['resource_count'] as num).toInt() : 0,
      originCount: raw['origin_count'] is num ? (raw['origin_count'] as num).toInt() : 0,
      stage: '${raw['stage'] ?? ''}'.trim(),
      revision: '${raw['revision'] ?? ''}'.trim(),
      firstSeen: '${raw['first_seen'] ?? ''}'.trim(),
      jobs: List<_PoolJobRef>.unmodifiable(jobs),
      present: true,
    );
  }
}

class _SelectionCardData {
  const _SelectionCardData({
    required this.raw,
    required this.id,
    required this.canonicalKey,
    required this.title,
    required this.cover,
    required this.actors,
    required this.releaseDate,
    required this.runtimeSec,
    required this.studio,
    required this.tags,
    required this.plot,
    required this.state,
    required this.sourceChannel,
    required this.sourceLabel,
    required this.ingestNote,
    required this.waitTarget,
    required this.targetMet,
    required this.delivery,
    required this.review,
    required this.work,
    required this.legacyLinks,
  });

  final Map<String, dynamic> raw;
  final int id;
  final String canonicalKey;
  final String title;
  final String cover;
  final List<String> actors;
  final String releaseDate;
  final int runtimeSec;
  final String studio;
  final List<String> tags;
  final String plot;
  final String state;
  final String sourceChannel;
  final String sourceLabel;
  final String ingestNote;
  final Map? waitTarget;
  final bool targetMet;
  final Map? delivery;
  final _PoolReviewInfo review;
  final _PoolWorkInfo work;
  final List<({String uri, String label, String sizeText})> legacyLinks;

  static const Set<String> _kHistoricalStages = {'queued', 'verify', 'uncertain', 'ignored'};

  bool get hasResources => legacyLinks.isNotEmpty || work.resourceCount > 0;
  String get revision => work.revision;
  bool get isWanted => state == 'wanted';
  bool get isDeferred => state == 'deferred';
  bool get isFulfilled => state == 'fulfilled';
  bool get isTombstone => state == 'tombstone';
  bool get isHistoricalLocked => _kHistoricalStages.contains(work.stage.toLowerCase());
  bool get isHistoricalDownloadLinkable =>
      const {'queued', 'verify', 'uncertain'}.contains(work.stage.toLowerCase());
  bool get canUndo => isDeferred && !isHistoricalLocked;
  bool get isReviewInFlight => review.status == 'queued' || review.status == 'checking';
  bool get isBareCodeOnly =>
      cover.isEmpty &&
      (title.isEmpty || title == canonicalKey) &&
      actors.isEmpty &&
      plot.isEmpty;

  List<String> get visualCandidatePaths {
    final out = <String>[];
    if (cover.isNotEmpty) out.add(cover);
    for (final s in review.stills) {
      if (!out.contains(s)) out.add(s);
    }
    return out;
  }

  String get missingSummary {
    if (review.missing.isNotEmpty) return '暂缺：${review.missing.take(4).join('、')}';
    if (isBareCodeOnly) return '仅有编号，暂缺片名、演员与封面';
    return '';
  }

  String get nextStepHint {
    if (!isBareCodeOnly && review.missing.isEmpty) return '';
    if (isReviewInFlight) return '正在补查，可先稍后决定';
    if (review.canCheck) return '可点补查资料，或先稍后决定';
    if (!isHistoricalLocked && !isDeferred && !isFulfilled) return '可先稍后决定，待资料完善后再选';
    return '';
  }

  String get historicalHint => switch (work.stage.toLowerCase()) {
        'queued' => '历史记录 · 已进入下载队列，请前往下载中心查看进度',
        'verify' => '历史记录 · 已有原交付记录，请先在下载中心核对，避免重复提交',
        'uncertain' => '历史记录 · 原操作结果待核实，请先在下载中心或片库确认',
        'ignored' => '历史记录 · 已忽略，仅保留资料查阅',
        _ => '',
      };

  String get runtimeLabel {
    if (runtimeSec <= 0) return '';
    if (runtimeSec >= 60) return '${(runtimeSec / 60).round()} 分钟';
    return '$runtimeSec 秒';
  }
}

bool _isSafeServerRelativePath(String raw) {
  final s = raw.trim();
  if (s.isEmpty || !s.startsWith('/')) return false;
  if (s.startsWith('//')) return false;
  if (s.contains('\\') || s.contains('://') || s.contains('\n') || s.contains('\r')) {
    return false;
  }
  return true;
}

final RegExp _kIsoDateOnlyRe = RegExp(r'^\d{4}-\d{2}-\d{2}$');

String _formatEvidenceTime(String raw) {
  final s = raw.trim();
  if (s.isEmpty) return '';
  if (_kIsoDateOnlyRe.hasMatch(s)) return s;
  final dt = DateTime.tryParse(s)?.toLocal();
  if (dt == null) return '';
  String p(int n) => n.toString().padLeft(2, '0');
  final md = '${p(dt.month)}-${p(dt.day)} ${p(dt.hour)}:${p(dt.minute)}';
  return '${dt.year}-$md';
}

({String url, Map<String, String> headers})? _resolveAuthServerImage(
  AveraApiClient api,
  String rawPath,
) {
  if (!api.hasAuth || api.token.isEmpty || !_isSafeServerRelativePath(rawPath)) {
    return null;
  }
  final baseRaw = api.activeBase.isNotEmpty
      ? api.activeBase
      : (api.lanUrl.isNotEmpty ? api.lanUrl : api.wanUrl);
  if (baseRaw.isEmpty) return null;
  final base = baseRaw.endsWith('/') ? baseRaw.substring(0, baseRaw.length - 1) : baseRaw;
  return (
    url: '$base${rawPath.trim()}',
    headers: <String, String>{'Authorization': 'Bearer ${api.token}'},
  );
}

class _AuthFallbackImage extends StatefulWidget {
  const _AuthFallbackImage({
    super.key,
    required this.candidates,
    required this.width,
    required this.height,
    this.radius = 8,
    this.trailingGap = 0,
  });

  final List<({String url, Map<String, String> headers})> candidates;
  final double width;
  final double height;
  final double radius;
  final double trailingGap;

  @override
  State<_AuthFallbackImage> createState() => _AuthFallbackImageState();
}

class _AuthFallbackImageState extends State<_AuthFallbackImage> {
  int _idx = 0;
  bool _exhausted = false;
  bool _advancing = false;

  @override
  void didUpdateWidget(covariant _AuthFallbackImage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (_sameCandidates(oldWidget.candidates, widget.candidates)) return;
    _idx = 0;
    _exhausted = false;
    _advancing = false;
  }

  static bool _sameCandidates(
    List<({String url, Map<String, String> headers})> a,
    List<({String url, Map<String, String> headers})> b,
  ) {
    if (a.length != b.length) return false;
    for (var i = 0; i < a.length; i++) {
      if (a[i].url != b[i].url ||
          a[i].headers['Authorization'] != b[i].headers['Authorization']) {
        return false;
      }
    }
    return true;
  }

  void _onBroken(int failedIdx) {
    if (_advancing || !mounted || failedIdx != _idx) return;
    _advancing = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _advancing = false;
      if (!mounted || failedIdx != _idx) return;
      setState(() {
        if (_idx + 1 < widget.candidates.length) {
          _idx++;
        } else {
          _exhausted = true;
        }
      });
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_exhausted || widget.candidates.isEmpty || _idx >= widget.candidates.length) {
      return const SizedBox.shrink();
    }
    final activeIdx = _idx;
    final entry = widget.candidates[activeIdx];
    return Padding(
      padding: EdgeInsets.only(right: widget.trailingGap),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(widget.radius),
        child: Image.network(
          entry.url,
          headers: entry.headers,
          width: widget.width,
          height: widget.height,
          fit: BoxFit.cover,
          gaplessPlayback: false,
          errorBuilder: (_, __, ___) {
            _onBroken(activeIdx);
            return const SizedBox.shrink();
          },
        ),
      ),
    );
  }
}

extension _WorkSelectionExt on _DiscoverPageState {
  _SelectionCardData _parseSelectionCard(Map<String, dynamic> item) {
    final coverRaw = '${item['cover'] ?? ''}'.trim();
    return _SelectionCardData(
      raw: item,
      id: (item['id'] as num?)?.toInt() ?? 0,
      canonicalKey: '${item['canonical_key'] ?? ''}'.trim(),
      title: '${item['title'] ?? ''}'.trim(),
      cover: _isSafeServerRelativePath(coverRaw) ? coverRaw : '',
      actors: _PoolReviewInfo._strList(item['actors']),
      releaseDate: '${item['release_date'] ?? ''}'.trim(),
      runtimeSec: item['runtime_sec'] is num ? (item['runtime_sec'] as num).toInt() : 0,
      studio: '${item['studio'] ?? ''}'.trim(),
      tags: _PoolReviewInfo._strList(item['tags']),
      plot: '${item['plot'] ?? ''}'.trim(),
      state: '${item['state'] ?? item['decision'] ?? 'new'}'.trim(),
      sourceChannel: '${item['source_channel'] ?? item['channel'] ?? ''}'.trim(),
      sourceLabel: '${item['source_label'] ?? ''}'.trim(),
      ingestNote: '${item['ingest_note'] ?? ''}'.trim(),
      waitTarget: item['wait_target'] is Map ? item['wait_target'] as Map : null,
      targetMet: item['target_met'] == true,
      delivery: item['delivery'] is Map ? item['delivery'] as Map : null,
      review: _PoolReviewInfo.fromJson(item['review']),
      work: _PoolWorkInfo.fromJson(item['work']),
      legacyLinks: _candidateLinkEntries(item),
    );
  }

  bool _canShowPrivateSelectionVisuals(BuildContext ctx, AveraAppState app) {
    if (_appBackgrounded) return false;
    if (!TickerMode.of(ctx)) return false;
    return app.isLoggedIn && app.api.hasAuth && app.role.trim().toLowerCase() != 'demo';
  }

  Widget? _buildAuthThumb(
    BuildContext ctx,
    AveraAppState app,
    List<String> rawPaths, {
    required double width,
    required double height,
    double radius = 8,
    double trailingGap = 0,
    Key? key,
  }) {
    if (!_canShowPrivateSelectionVisuals(ctx, app) || rawPaths.isEmpty) return null;
    final resolved = <({String url, Map<String, String> headers})>[];
    for (final p in rawPaths) {
      final item = _resolveAuthServerImage(app.api, p);
      if (item != null) resolved.add(item);
    }
    if (resolved.isEmpty) return null;
    return _AuthFallbackImage(
      key: key,
      candidates: resolved,
      width: width,
      height: height,
      radius: radius,
      trailingGap: trailingGap,
    );
  }

  Future<List<({String uri, String label, String sizeText})>> _resolveItemResources(
    _SelectionCardData data,
  ) async {
    if (data.legacyLinks.isNotEmpty) return data.legacyLinks;
    final cached = _resourceCache[data.id];
    if (cached != null && cached.isNotEmpty) return cached;
    if (data.id <= 0) return const [];
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth || app.role.trim().toLowerCase() == 'demo') {
      return const [];
    }
    final owner = _scopeKey(app);
    if (_resourceFetchingIds.contains(data.id)) return const [];
    _updateSelectionState(() => _resourceFetchingIds.add(data.id));
    try {
      final res = await app.api.postJson('/api/v1/pool/items/${data.id}/resources', body: const {});
      if (!mounted) return const [];
      final curApp = AveraAppScope.of(context);
      if (owner != _scopeKey(curApp) || !curApp.isLoggedIn || !curApp.api.hasAuth) {
        return const [];
      }
      final seen = <String>{};
      final parsed = <({String uri, String label, String sizeText})>[];
      final rawItems = res['items'];
      if (rawItems is List) {
        for (final e in rawItems) {
          if (e is! Map) continue;
          final uri = '${e['uri'] ?? ''}'.trim();
          final lower = uri.toLowerCase();
          if (!(lower.startsWith('magnet:?') || lower.startsWith('ed2k://|file|'))) {
            continue;
          }
          if (!seen.add(uri)) continue;
          var label = '${e['label'] ?? ''}'.trim();
          if (label.isEmpty && e['sources'] is List) {
            final srcs = _PoolReviewInfo._strList(e['sources']);
            if (srcs.isNotEmpty) label = srcs.join(' · ');
          }
          final sizeText = '${e['size_text'] ?? ''}'.trim();
          parsed.add((uri: uri, label: label, sizeText: sizeText));
        }
      }
      if (parsed.isNotEmpty) {
        _resourceCache[data.id] = parsed;
      }
      return parsed;
    } catch (_) {
      if (mounted && owner == _scopeKey(AveraAppScope.of(context))) {
        _poolNote('暂时无法读取该条目的可用链接，请稍后再试');
      }
      return const [];
    } finally {
      if (mounted) {
        _updateSelectionState(() => _resourceFetchingIds.remove(data.id));
      } else {
        _resourceFetchingIds.remove(data.id);
      }
    }
  }

  Future<void> _onTapDownloadResource(_SelectionCardData data) async {
    final entries = await _resolveItemResources(data);
    if (!mounted) return;
    if (entries.isEmpty) {
      _poolNote('当前条目暂无可用链接');
      return;
    }
    await _deliver(data.id, entries);
  }

  Future<void> _onTapSaveResource(_SelectionCardData data) async {
    final entries = await _resolveItemResources(data);
    if (!mounted) return;
    if (entries.isEmpty) {
      _poolNote('当前条目暂无可保存链接');
      return;
    }
    await _savePoolLink(data.id, data.canonicalKey, data.title, entries);
  }

  Future<void> _onTapCopyResource(_SelectionCardData data) async {
    if (data.legacyLinks.isNotEmpty) {
      await _copyMagnetLinks(
        data.canonicalKey,
        data.legacyLinks.map((e) => e.uri).toList(growable: false),
      );
      return;
    }
    if (data.work.present && data.work.resourceCount > 0) {
      final entries = await _resolveItemResources(data);
      if (!mounted) return;
      if (entries.isEmpty) {
        _poolNote('当前条目暂无可复制链接');
        return;
      }
      await _copyMagnetLinks(
        data.canonicalKey,
        entries.map((e) => e.uri).toList(growable: false),
      );
      return;
    }
    if (!data.work.present) {
      await _copyMagnetLinks(data.canonicalKey, const []);
    } else {
      _poolNote('当前条目暂无可复制链接');
    }
  }

  Future<void> _confirmAndRefreshReview(_SelectionCardData data) async {
    if (data.id <= 0 || !data.review.canCheck || _reviewBusyIds.contains(data.id)) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth || app.role.trim().toLowerCase() == 'demo') {
      return;
    }
    final owner = _scopeKey(app);
    final pal = AveraThemeScope.paletteOf(context);
    final ok = await showDialog<bool>(
      context: context,
      builder: (dlg) => AlertDialog(
        backgroundColor: pal.bgRaised,
        title: const Text(
          '补查作品资料',
          style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: AveraTokens.textPrimary),
        ),
        content: Text(
          '仅使用编号「${data.canonicalKey}」向已启用的资料源核对资料；若已有作品档案，仅可能补充空缺字段，不会覆盖你手动修改的信息，也不会改动想看或挑选状态。是否继续？',
          style: const TextStyle(fontSize: 13, color: AveraTokens.textDim, height: 1.45),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dlg, false),
            child: const Text('取消'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: pal.accent, foregroundColor: pal.onAccent),
            onPressed: () => Navigator.pop(dlg, true),
            child: const Text('确认补查'),
          ),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    final curApp = AveraAppScope.of(context);
    if (owner != _scopeKey(curApp) || !curApp.isLoggedIn || !curApp.api.hasAuth) return;
    _updateSelectionState(() => _reviewBusyIds.add(data.id));
    if (_activeDetailItemId == data.id) _onActiveDetailUpdated?.call(data);
    try {
      final res = await curApp.api.postJson('/api/v1/pool/review', body: {
        'action': 'refresh',
        'ids': [data.id],
        'confirm': true,
      });
      if (!mounted) return;
      final afterApp = AveraAppScope.of(context);
      if (owner != _scopeKey(afterApp) || !afterApp.isLoggedIn) return;
      final queued = (res['queued'] as num?)?.toInt() ?? 0;
      _poolNote(queued > 0 ? '已提交资料补查，稍后自动更新' : '已更新资料');
      final updated = await _refreshSingleItemInPlace(
        targetId: data.id,
        owner: owner,
        listSerial: _poolSerial,
      );
      if (queued > 0 || (updated != null && updated.isReviewInFlight)) {
        _scheduleBoundedReviewRefresh(
          targetId: data.id,
          owner: owner,
          listSerial: _poolSerial,
          attempt: 0,
          allowListItem: true,
        );
      }
    } catch (_) {
      if (mounted && owner == _scopeKey(AveraAppScope.of(context))) {
        _poolNote('资料补查暂未完成，请稍后重试');
      }
    } finally {
      if (mounted) {
        _updateSelectionState(() => _reviewBusyIds.remove(data.id));
        if (_activeDetailItemId == data.id) {
          final latest = _poolItems.where((e) => ((e['id'] as num?)?.toInt() ?? 0) == data.id);
          _onActiveDetailUpdated?.call(
            latest.isNotEmpty ? _parseSelectionCard(latest.first) : data,
          );
        }
      } else {
        _reviewBusyIds.remove(data.id);
      }
    }
  }

  _SelectionCardData? _activeSwipeCard() {
    for (final raw in _poolItems) {
      final d = _parseSelectionCard(raw);
      if (!d.isHistoricalLocked) return d;
    }
    return null;
  }

  bool _isTargetCurrentlyShown(int targetId) {
    if (_activeDetailItemId == targetId) return true;
    if (_swipeMode && _activeSwipeCard()?.id == targetId) return true;
    return false;
  }

  Future<_SelectionCardData?> _refreshSingleItemInPlace({
    required int targetId,
    required String owner,
    required int listSerial,
  }) async {
    if (!mounted || _appBackgrounded || _poolSaving) return null;
    final app = AveraAppScope.of(context);
    if (!_canShowPrivateSelectionVisuals(context, app) || owner != _scopeKey(app)) {
      return null;
    }
    try {
      final res = await app.api.getJson('/api/v1/pool/items', query: {
        if (_poolChannel.isNotEmpty) 'source_channel': _poolChannel,
        if (_poolState.isNotEmpty) 'state': _poolState,
        'limit': '36',
        'offset': '$_poolOffset',
        if (_poolQuery.isNotEmpty) 'search': _poolQuery,
      });
      if (!mounted || _appBackgrounded || _poolSaving) return null;
      final curApp = AveraAppScope.of(context);
      if (listSerial != _poolSerial || owner != _scopeKey(curApp) || !curApp.isLoggedIn) {
        return null;
      }
      final rawItems = ((res['items'] as List?) ?? const []).whereType<Map<String, dynamic>>();
      Map<String, dynamic>? matched;
      for (final raw in rawItems) {
        if (((raw['id'] as num?)?.toInt() ?? 0) == targetId) {
          matched = raw;
          break;
        }
      }
      if (matched == null) return null;
      final idx = _poolItems.indexWhere((e) => ((e['id'] as num?)?.toInt() ?? 0) == targetId);
      if (idx < 0) return null;
      final nextItems = List<Map<String, dynamic>>.from(_poolItems);
      nextItems[idx] = matched;
      _updateSelectionState(() {
        _poolItems = nextItems;
      });
      final parsed = _parseSelectionCard(matched);
      if (_activeDetailItemId == targetId) {
        _onActiveDetailUpdated?.call(parsed);
      }
      return parsed;
    } catch (_) {
      return null;
    }
  }

  void _scheduleBoundedReviewRefresh({
    required int targetId,
    required String owner,
    required int listSerial,
    required int attempt,
    bool allowListItem = false,
  }) {
    const delays = [
      Duration(milliseconds: 2500),
      Duration(milliseconds: 3500),
      Duration(milliseconds: 5000),
    ];
    if (attempt >= delays.length || !mounted || _appBackgrounded) return;
    _reviewPollTimer?.cancel();
    final pollSeq = attempt == 0 ? ++_reviewPollSeq : _reviewPollSeq;
    _reviewPollTimer = Timer(delays[attempt], () async {
      if (!mounted || _appBackgrounded || pollSeq != _reviewPollSeq || listSerial != _poolSerial) {
        return;
      }
      final curApp = AveraAppScope.of(context);
      final stillVisible = _isTargetCurrentlyShown(targetId) ||
          (allowListItem &&
              _seg == 5 &&
              _poolItems.any((e) => ((e['id'] as num?)?.toInt() ?? 0) == targetId));
      if (!_canShowPrivateSelectionVisuals(context, curApp) ||
          owner != _scopeKey(curApp) ||
          !stillVisible) {
        return;
      }
      if (_poolSaving) return;
      final updated = await _refreshSingleItemInPlace(
        targetId: targetId,
        owner: owner,
        listSerial: listSerial,
      );
      if (!mounted || _appBackgrounded || pollSeq != _reviewPollSeq || listSerial != _poolSerial) {
        return;
      }
      final keepWatching = _isTargetCurrentlyShown(targetId) ||
          (allowListItem &&
              _seg == 5 &&
              _poolItems.any((e) => ((e['id'] as num?)?.toInt() ?? 0) == targetId));
      if (updated != null && updated.isReviewInFlight && keepWatching) {
        _scheduleBoundedReviewRefresh(
          targetId: targetId,
          owner: owner,
          listSerial: listSerial,
          attempt: attempt + 1,
          allowListItem: allowListItem,
        );
      }
    });
  }

  void _requestVisibleReviewIfAllowed(_SelectionCardData data) {
    if (!mounted || _appBackgrounded || _poolSaving || data.id <= 0) return;
    final app = AveraAppScope.of(context);
    if (!_canShowPrivateSelectionVisuals(context, app)) return;
    final owner = _scopeKey(app);
    final serial = _poolSerial;
    if (data.isReviewInFlight) {
      _scheduleBoundedReviewRefresh(
        targetId: data.id,
        owner: owner,
        listSerial: serial,
        attempt: 0,
      );
      return;
    }
    if (!_reviewAutoEnabled || !data.review.present || data.review.auto != true) return;
    if (_autoCheckedIds.length >= 20 || _autoCheckedIds.contains(data.id)) return;
    _autoCheckedIds.add(data.id);
    app.api
        .postJson('/api/v1/pool/review', body: {
          'action': 'visible',
          'ids': [data.id],
          'confirm': false,
        })
        .then((res) {
          if (!mounted || _appBackgrounded) return;
          final curApp = AveraAppScope.of(context);
          if (serial != _poolSerial ||
              owner != _scopeKey(curApp) ||
              !_canShowPrivateSelectionVisuals(context, curApp) ||
              !_isTargetCurrentlyShown(data.id)) {
            return;
          }
          final queued = (res['queued'] as num?)?.toInt() ?? 0;
          final updated = (res['updated'] as num?)?.toInt() ?? 0;
          if (queued > 0) {
            _scheduleBoundedReviewRefresh(
              targetId: data.id,
              owner: owner,
              listSerial: serial,
              attempt: 0,
            );
          } else if (updated > 0 || res['changed'] == true) {
            _refreshSingleItemInPlace(
              targetId: data.id,
              owner: owner,
              listSerial: serial,
            );
          }
        })
        .catchError((_) {});
  }

  Future<void> _openSourcesSheet() async {
    final app = AveraAppScope.of(context);
    if (_appBackgrounded ||
        !app.isLoggedIn ||
        !app.api.hasAuth ||
        app.role.trim().toLowerCase() == 'demo') {
      return;
    }
    final owner = _scopeKey(app);
    final pal = AveraThemeScope.paletteOf(context);
    final channels = _poolChannels.isNotEmpty
        ? _poolChannels
        : const [
            PoolChannelInfo(channel: 'actor_radar', name: '演员雷达'),
            PoolChannelInfo(channel: 'userscript_import', name: '油猴导入'),
            PoolChannelInfo(channel: 'rss_forum', name: 'RSS/社区'),
            PoolChannelInfo(channel: 'quality_upgrade', name: '洗版推荐'),
            PoolChannelInfo(channel: 'manual_mcp', name: '手动/MCP'),
          ];
    await showModalBottomSheet<void>(
      context: context,
      backgroundColor: pal.bgRaised,
      isScrollControlled: true,
      useSafeArea: true,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(22)),
      ),
      builder: (_) => _SourcesAndIntakeSheet(
        expectedOwner: owner,
        scopeKeyOf: _scopeKey,
        channels: channels,
        activeChannel: _poolChannel,
        radarFollowCount: _radarFollows.length,
        channelDisplayName: _channelDisplayName,
        onOpenRadarShelf: _openRadarShelf,
        onOpenChannelStrategy: _openChannelStrategySheet,
        onSelectChannel: (slug, label) {
          _lastSwipeAutoItemId = null;
          _stopReviewPoll();
          _updateSelectionState(() {
            _poolChannel = slug;
            _selectedSourceLabel = label;
            _selectedSourceFromServer = '';
            _poolOffset = 0;
            _selectedPoolIds.clear();
          });
          _loadPoolAndRadar();
        },
        onOpenConflicts: () {
          _lastSwipeAutoItemId = null;
          _stopReviewPoll();
          _updateSelectionState(() {
            _poolState = 'needs_review';
            _poolOffset = 0;
            _selectedPoolIds.clear();
          });
          _loadPoolAndRadar();
        },
        onIntakeConfirmed: (msg) {
          _poolNote(msg);
          _loadPoolAndRadar();
        },
      ),
    );
  }

  String _reviewStatusLabel(String status) => switch (status) {
        'queued' => '排队补查资料',
        'checking' => '正在补查资料',
        'partial' => '部分资料已就绪',
        'missing' => '待补查资料',
        'miss' => '暂未查到资料',
        'error' => '资料查询失败',
        'unmatched' => '未匹配到公开资料',
        _ => '',
      };

  String _availabilityLabel(String availability) => switch (availability) {
        'online' => '库内可播',
        'offline' => '库内离线',
        _ => '',
      };

  String _jobStateLabel(String state) => switch (state) {
        'queued' || 'pending' => '排队中',
        'running' || 'downloading' || 'active' => '下载中',
        'paused' => '已暂停',
        'waiting_login' => '待连接账号',
        'waiting_destination' => '待选目录',
        'downloaded' || 'completed' || 'done' => '云端已完成',
        'failed' => '异常待核对',
        _ => state,
      };

  Widget _buildMetaChip(AveraPalette pal, String text, {bool highlight = false}) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      decoration: BoxDecoration(
        color: highlight ? pal.accent.withValues(alpha: 0.18) : pal.cardHi,
        borderRadius: BorderRadius.circular(6),
        border: Border.all(
          color: highlight ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
          width: 0.6,
        ),
      ),
      child: Text(
        text,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          fontSize: 10.5,
          color: highlight ? pal.ink : AveraTokens.textDim,
        ),
      ),
    );
  }

  void _openWorkDetailPage(_SelectionCardData data) {
    if (data.canonicalKey.isEmpty) return;
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => DetailPage(canonicalKey: data.canonicalKey),
      ),
    );
  }

  Future<void> _openSelectionDetailSheet(AveraPalette pal, _SelectionCardData data) async {
    final app = AveraAppScope.of(context);
    final owner = _scopeKey(app);
    var currentData = data;
    StateSetter? sheetSetState;
    _activeDetailItemId = data.id;
    _onActiveDetailUpdated = (updated) {
      currentData = updated;
      sheetSetState?.call(() {});
    };
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && _activeDetailItemId == data.id) {
        _requestVisibleReviewIfAllowed(currentData);
      }
    });
    try {
      await showModalBottomSheet<void>(
        context: context,
        backgroundColor: pal.bgRaised,
        isScrollControlled: true,
        useSafeArea: true,
        shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(top: Radius.circular(22)),
        ),
        builder: (sheetCtx) => StatefulBuilder(
          builder: (sheetCtx, setSheet) {
            sheetSetState = setSheet;
            return DraggableScrollableSheet(
              expand: false,
              initialChildSize: 0.72,
              minChildSize: 0.45,
              maxChildSize: 0.92,
              builder: (_, sc) {
                final sheetApp = AveraAppScope.of(sheetCtx);
                if (!mounted ||
                    !sheetApp.isLoggedIn ||
                    !sheetApp.api.hasAuth ||
                    owner != _scopeKey(sheetApp)) {
                  return Padding(
                    padding: const EdgeInsets.all(20),
                    child: Center(
                      child: TextButton(
                        onPressed: () => Navigator.pop(sheetCtx),
                        child: const Text('账号状态已变化，返回列表'),
                      ),
                    ),
                  );
                }
                final d = currentData;
                final showVisuals = _canShowPrivateSelectionVisuals(sheetCtx, sheetApp);
                final narrowSheet = MediaQuery.sizeOf(sheetCtx).width < 340 ||
                    MediaQuery.textScalerOf(sheetCtx).scale(1.0) >= 1.35;
                final thumb = d.visualCandidatePaths.isNotEmpty
                    ? _buildAuthThumb(
                        sheetCtx,
                        sheetApp,
                        d.visualCandidatePaths,
                        key: ValueKey('detail-thumb-${d.id}-${d.visualCandidatePaths.length}'),
                        width: narrowSheet ? 68 : 84,
                        height: narrowSheet ? 94 : 116,
                        radius: 10,
                        trailingGap: 12,
                      )
                    : null;
                final metaParts = <String>[
                  if (d.studio.isNotEmpty) d.studio,
                  if (d.releaseDate.isNotEmpty) '发行 ${d.releaseDate}',
                  if (d.runtimeLabel.isNotEmpty) d.runtimeLabel,
                ];
                final receivedText = _formatEvidenceTime(d.review.receivedAt);
                final firstSeenText = _formatEvidenceTime(d.work.firstSeen);
                final availableText = _formatEvidenceTime(d.review.availableAt);
                final evidenceTimes = <String>[
                  if (receivedText.isNotEmpty) '线索收到 $receivedText',
                  if (firstSeenText.isNotEmpty) '首次收录 $firstSeenText',
                  if (availableText.isNotEmpty) '片源到库 $availableText',
                ];
                final locked = d.isHistoricalLocked;
                final canOpenCenter = sheetApp.role.trim().toLowerCase() != 'demo';
                final canSaveLink = !locked &&
                    sheetApp.canDownload &&
                    canOpenCenter &&
                    _downloadChoices?.linkShelf == true &&
                    d.hasResources;
                final canDownload = !locked &&
                    !d.isFulfilled &&
                    d.hasResources &&
                    (_poolTools.isNotEmpty || _downloadChoices != null || _downloadChoicesFailed);

                return ListView(
                  controller: sc,
                  padding: EdgeInsets.fromLTRB(18, 12, 18, 22 + MediaQuery.viewPaddingOf(sheetCtx).bottom),
                  children: [
                    Center(
                      child: Container(
                        width: 36,
                        height: 4,
                        decoration: BoxDecoration(
                          color: AveraTokens.strokeHi,
                          borderRadius: BorderRadius.circular(2),
                        ),
                      ),
                    ),
                    const SizedBox(height: 14),
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        if (thumb != null) thumb,
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Wrap(
                                spacing: 6,
                                runSpacing: 4,
                                crossAxisAlignment: WrapCrossAlignment.center,
                                children: [
                                  Text(
                                    d.canonicalKey,
                                    style: TextStyle(
                                      fontSize: 15,
                                      fontWeight: FontWeight.bold,
                                      color: pal.ink,
                                      fontFeatures: const [FontFeature.tabularFigures()],
                                    ),
                                  ),
                                  _buildMetaChip(pal, _stateDisplayName(d.state), highlight: d.isWanted),
                                  if (d.review.hasVerifiedRating)
                                    _buildMetaChip(pal, d.review.verifiedRatingLabel),
                                ],
                              ),
                              if (d.title.isNotEmpty && d.title != d.canonicalKey) ...[
                                const SizedBox(height: 6),
                                Text(
                                  d.title,
                                  style: const TextStyle(
                                    fontSize: 14.5,
                                    fontWeight: FontWeight.w600,
                                    color: AveraTokens.textPrimary,
                                    height: 1.35,
                                  ),
                                ),
                              ],
                              if (d.review.originalTitle.isNotEmpty &&
                                  d.review.originalTitle != d.title) ...[
                                const SizedBox(height: 4),
                                Text(
                                  d.review.originalTitle,
                                  style: const TextStyle(fontSize: 12, color: AveraTokens.textDim, height: 1.35),
                                ),
                              ],
                              if (d.review.series.isNotEmpty) ...[
                                const SizedBox(height: 4),
                                Text(
                                  '系列：${d.review.series}',
                                  style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                                ),
                              ],
                              if (metaParts.isNotEmpty) ...[
                                const SizedBox(height: 5),
                                Text(
                                  metaParts.join(' · '),
                                  style: const TextStyle(
                                    fontSize: 11.5,
                                    color: AveraTokens.textFaint,
                                    fontFeatures: [FontFeature.tabularFigures()],
                                  ),
                                ),
                              ],
                            ],
                          ),
                        ),
                      ],
                    ),
                    if (locked && d.historicalHint.isNotEmpty) ...[
                      const SizedBox(height: 12),
                      Container(
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(
                          color: pal.cardHi,
                          borderRadius: BorderRadius.circular(10),
                          border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
                        ),
                        child: Text(
                          d.historicalHint,
                          style: const TextStyle(fontSize: 12, color: AveraTokens.textPrimary, height: 1.4),
                        ),
                      ),
                    ],
                    if (d.isBareCodeOnly && d.missingSummary.isNotEmpty) ...[
                      const SizedBox(height: 10),
                      Container(
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(
                          color: pal.card,
                          borderRadius: BorderRadius.circular(10),
                          border: Border.all(color: AveraTokens.stroke, width: 0.75),
                        ),
                        child: Text(
                          [
                            d.missingSummary,
                            if (d.nextStepHint.isNotEmpty) d.nextStepHint,
                          ].join('；'),
                          style: const TextStyle(fontSize: 12, color: AveraTokens.textDim, height: 1.4),
                        ),
                      ),
                    ],
                    if (d.actors.isNotEmpty) ...[
                      const SizedBox(height: 12),
                      Text(
                        '出演：${d.actors.join('、')}',
                        style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary, height: 1.4),
                      ),
                    ],
                    if (d.tags.isNotEmpty) ...[
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 6,
                        runSpacing: 6,
                        children: [
                          for (final tag in d.tags.take(12)) _buildMetaChip(pal, tag),
                        ],
                      ),
                    ],
                    if (d.plot.isNotEmpty) ...[
                      const SizedBox(height: 12),
                      const Text(
                        '简介',
                        style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: AveraTokens.textDim),
                      ),
                      const SizedBox(height: 4),
                      Text(
                        d.plot,
                        style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary, height: 1.5),
                      ),
                    ],
                    if (showVisuals && d.review.stills.isNotEmpty) ...[
                      const SizedBox(height: 12),
                      const Text(
                        '预览图',
                        style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: AveraTokens.textDim),
                      ),
                      const SizedBox(height: 6),
                      SingleChildScrollView(
                        scrollDirection: Axis.horizontal,
                        child: Row(
                          children: [
                            for (var idx = 0; idx < d.review.stills.length; idx++)
                              _buildAuthThumb(
                                    sheetCtx,
                                    sheetApp,
                                    [d.review.stills[idx]],
                                    key: ValueKey('detail-still-${d.id}-$idx'),
                                    width: 138,
                                    height: 92,
                                    radius: 8,
                                    trailingGap: 8,
                                  ) ??
                                  const SizedBox.shrink(),
                          ],
                        ),
                      ),
                    ],
                    if (d.work.present ||
                        d.review.present ||
                        d.ingestNote.isNotEmpty ||
                        evidenceTimes.isNotEmpty) ...[
                      const SizedBox(height: 14),
                      Container(
                        padding: const EdgeInsets.all(12),
                        decoration: BoxDecoration(
                          color: pal.card,
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: AveraTokens.stroke, width: 0.75),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            if (d.work.statusLabel.isNotEmpty || d.work.progressLabel.isNotEmpty)
                              Text(
                                [
                                  if (d.work.statusLabel.isNotEmpty) d.work.statusLabel,
                                  if (d.work.progressLabel.isNotEmpty) d.work.progressLabel,
                                ].join(' · '),
                                style: const TextStyle(
                                  fontSize: 12.5,
                                  fontWeight: FontWeight.w600,
                                  color: AveraTokens.textPrimary,
                                ),
                              ),
                            if (d.work.marks.isNotEmpty) ...[
                              const SizedBox(height: 6),
                              Text(
                                d.work.marks.length > 1
                                    ? '库内已有版本（各文件分别含，不代表同一文件同时具备）：'
                                    : '库内已有版本：',
                                style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                              ),
                              const SizedBox(height: 4),
                              Wrap(
                                spacing: 6,
                                runSpacing: 6,
                                children: [
                                  for (final m in d.work.marks) _buildMetaChip(pal, m),
                                ],
                              ),
                            ],
                            if (d.work.newMarks.isNotEmpty) ...[
                              const SizedBox(height: 6),
                              const Text(
                                '本次来源声称（未实测）：',
                                style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                              ),
                              const SizedBox(height: 4),
                              Wrap(
                                spacing: 6,
                                runSpacing: 6,
                                children: [
                                  for (final nm in d.work.newMarks)
                                    _buildMetaChip(pal, '声称 $nm', highlight: true),
                                ],
                              ),
                            ],
                            if (evidenceTimes.isNotEmpty) ...[
                              const SizedBox(height: 6),
                              Text(
                                evidenceTimes.join(' · '),
                                style: const TextStyle(
                                  fontSize: 11.5,
                                  color: AveraTokens.textDim,
                                  fontFeatures: [FontFeature.tabularFigures()],
                                ),
                              ),
                            ],
                            if (d.work.jobs.isNotEmpty) ...[
                              const SizedBox(height: 6),
                              Text(
                                '关联任务：${d.work.jobs.map((j) => _jobStateLabel(j.state)).where((s) => s.isNotEmpty).join('、')}',
                                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                              ),
                            ],
                            if (d.review.origins.isNotEmpty) ...[
                              const SizedBox(height: 6),
                              Text(
                                '来源：${d.review.origins.join(' / ')}',
                                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                              ),
                            ] else if (d.sourceLabel.isNotEmpty || d.sourceChannel.isNotEmpty) ...[
                              const SizedBox(height: 6),
                              Text(
                                '来源：${d.sourceLabel.isNotEmpty ? d.sourceLabel : _channelDisplayName(d.sourceChannel)}',
                                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                              ),
                            ],
                            if (d.review.reasons.isNotEmpty) ...[
                              const SizedBox(height: 4),
                              Text(
                                '线索：${d.review.reasons.join(' · ')}',
                                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                              ),
                            ],
                            if (d.review.notes.isNotEmpty) ...[
                              const SizedBox(height: 4),
                              Text(
                                d.review.notes.join(' · '),
                                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                              ),
                            ] else if (d.ingestNote.isNotEmpty) ...[
                              const SizedBox(height: 4),
                              Text(
                                d.ingestNote,
                                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                              ),
                            ],
                            if (!d.isBareCodeOnly && d.review.missing.isNotEmpty) ...[
                              const SizedBox(height: 4),
                              Text(
                                [
                                  '暂缺资料：${d.review.missing.join('、')}',
                                  if (d.nextStepHint.isNotEmpty) d.nextStepHint,
                                ].join('；'),
                                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
                              ),
                            ],
                            if (d.review.message.isNotEmpty || d.isReviewInFlight) ...[
                              const SizedBox(height: 4),
                              Text(
                                d.review.message.isNotEmpty
                                    ? d.review.message
                                    : _reviewStatusLabel(d.review.status),
                                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
                              ),
                            ],
                            if (d.review.sources.isNotEmpty) ...[
                              const SizedBox(height: 4),
                              Text(
                                '资料来源：${d.review.sources.join('、')}',
                                style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                              ),
                            ],
                          ],
                        ),
                      ),
                    ],
                    const SizedBox(height: 14),
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        if (!locked && !d.isWanted && !d.isFulfilled)
                          GlassCapsule(
                            label: '想看',
                            active: true,
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              Navigator.pop(sheetCtx);
                              _decidePoolItem(d.id, 'want', revision: d.revision);
                            },
                          ),
                        if (!locked && d.isWanted)
                          GlassCapsule(
                            label: '取消想看',
                            active: true,
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              Navigator.pop(sheetCtx);
                              _decidePoolItem(d.id, 'cancel', revision: d.revision);
                            },
                          ),
                        if (!locked && !d.isDeferred && !d.isFulfilled)
                          GlassCapsule(
                            label: '稍后决定',
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              Navigator.pop(sheetCtx);
                              _decidePoolItem(d.id, 'defer', revision: d.revision);
                            },
                          ),
                        if (!locked && !d.isTombstone && !d.isFulfilled)
                          GlassCapsule(
                            label: '跳过',
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              Navigator.pop(sheetCtx);
                              _decidePoolItem(d.id, 'tombstone', revision: d.revision);
                            },
                          ),
                        if (d.canUndo)
                          GlassCapsule(
                            label: '回到待挑选',
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              Navigator.pop(sheetCtx);
                              _decidePoolItem(d.id, 'undo', revision: d.revision);
                            },
                          ),
                        if (d.review.canCheck)
                          GlassCapsule(
                            label: _reviewBusyIds.contains(d.id) ? '补查中…' : '补查资料',
                            icon: Icons.manage_search_rounded,
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              if (!_reviewBusyIds.contains(d.id)) {
                                _confirmAndRefreshReview(d);
                              }
                            },
                          ),
                        if (locked && d.isHistoricalDownloadLinkable && canOpenCenter)
                          GlassCapsule(
                            label: '前往下载中心',
                            icon: Icons.downloading_outlined,
                            active: true,
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              Navigator.pop(sheetCtx);
                              _openDownloadCenter();
                            },
                          ),
                        if (d.work.archived && d.canonicalKey.isNotEmpty)
                          GlassCapsule(
                            label: '打开作品档案',
                            icon: Icons.open_in_new_rounded,
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              Navigator.pop(sheetCtx);
                              _openWorkDetailPage(d);
                            },
                          ),
                        if (canSaveLink)
                          GlassCapsule(
                            label: '保存链接',
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              Navigator.pop(sheetCtx);
                              _onTapSaveResource(d);
                            },
                          ),
                        if (canDownload)
                          GlassCapsule(
                            label: '下载',
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              Navigator.pop(sheetCtx);
                              _onTapDownloadResource(d);
                            },
                          ),
                        if (!locked && (d.hasResources || !d.work.present))
                          GlassCapsule(
                            label: '复制链接',
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              Navigator.pop(sheetCtx);
                              _onTapCopyResource(d);
                            },
                          ),
                      ],
                    ),
                  ],
                );
              },
            );
          },
        ),
      );
    } finally {
      sheetSetState = null;
      if (_activeDetailItemId == data.id) {
        _activeDetailItemId = null;
        _onActiveDetailUpdated = null;
      }
      _stopReviewPoll();
    }
  }

  Widget _buildSelectionItemCard(AveraPalette pal, Map<String, dynamic> item) {
    final app = AveraAppScope.of(context);
    final data = _parseSelectionCard(item);
    final id = data.id;
    final locked = data.isHistoricalLocked;
    final selected = !locked && _selectedPoolIds.contains(id);
    final busyResource = _resourceFetchingIds.contains(id);
    final busyReview = _reviewBusyIds.contains(id);
    final canOpenCenter = app.role.trim().toLowerCase() != 'demo';
    final canSaveLink = !locked &&
        app.isLoggedIn &&
        app.api.hasAuth &&
        app.canDownload &&
        canOpenCenter &&
        _downloadChoices?.linkShelf == true &&
        data.hasResources;
    final canUseDownloadChoice = data.legacyLinks.isNotEmpty
        ? _hasDownloadChoiceForLinks(data.legacyLinks)
        : (_downloadChoices != null &&
            (!_downloadChoices!.restricted || _downloadChoices!.selection?.hasAvailableRule == true));
    final canRetryChoices = _downloadChoices == null && _downloadChoicesFailed;
    final canHandoff = !locked &&
        !data.isDeferred &&
        !data.isFulfilled &&
        data.hasResources &&
        (_poolTools.isNotEmpty || canUseDownloadChoice || canRetryChoices) &&
        (data.delivery == null || data.delivery!['state'] == 'failed');

    final originText = data.review.origins.isNotEmpty
        ? data.review.origins.first
        : (data.sourceLabel.isNotEmpty ? data.sourceLabel : _channelDisplayName(data.sourceChannel));
    final compactCard = MediaQuery.sizeOf(context).width < 340 ||
        MediaQuery.textScalerOf(context).scale(1.0) >= 1.35;
    final thumb = data.visualCandidatePaths.isNotEmpty
        ? _buildAuthThumb(
            context,
            app,
            data.visualCandidatePaths,
            key: ValueKey('card-thumb-$id-${data.visualCandidatePaths.length}'),
            width: compactCard ? 52 : 62,
            height: compactCard ? 72 : 86,
            radius: 8,
            trailingGap: 10,
          )
        : null;

    final actorSummary = data.actors.isEmpty
        ? ''
        : (data.actors.length > 3
            ? '${data.actors.take(3).join('、')} 等${data.actors.length}人'
            : data.actors.join('、'));
    final metaLine = [
      if (actorSummary.isNotEmpty) actorSummary,
      if (data.studio.isNotEmpty) data.studio,
      if (data.releaseDate.isNotEmpty) data.releaseDate,
      if (data.runtimeLabel.isNotEmpty) data.runtimeLabel,
    ].join(' · ');

    final availLabel = _availabilityLabel(data.work.availability);
    final statusParts = [
      if (data.work.statusLabel.isNotEmpty) data.work.statusLabel,
      if (data.work.progressLabel.isNotEmpty) data.work.progressLabel,
      if (availLabel.isNotEmpty && !data.work.statusLabel.contains(availLabel)) availLabel,
      if (data.work.resourceCount > 0) '${data.work.resourceCount} 条资源',
    ];
    final reviewStatusText = _reviewStatusLabel(data.review.status);
    final reasonText = data.review.reasons.isNotEmpty
        ? data.review.reasons.take(2).join(' · ')
        : data.ingestNote;
    final bareHint = (data.isBareCodeOnly || (data.cover.isEmpty && data.title.isEmpty && data.missingSummary.isNotEmpty))
        ? [
            if (data.missingSummary.isNotEmpty) data.missingSummary,
            if (data.nextStepHint.isNotEmpty) data.nextStepHint,
          ].join(' · ')
        : '';

    return GestureDetector(
      onTap: () {
        if (_batchMode && id > 0) {
          if (locked) {
            _openSelectionDetailSheet(pal, data);
            return;
          }
          _updateSelectionState(() {
            if (selected) {
              _selectedPoolIds.remove(id);
            } else {
              _selectedPoolIds.add(id);
            }
          });
          return;
        }
        _openSelectionDetailSheet(pal, data);
      },
      child: Container(
        margin: const EdgeInsets.only(bottom: 10),
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: selected ? pal.accent.withValues(alpha: 0.14) : pal.card,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(
            color: selected ? pal.ink.withValues(alpha: 0.65) : AveraTokens.stroke,
            width: selected ? 1.1 : 0.75,
          ),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (thumb != null) thumb,
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Wrap(
                        spacing: 6,
                        runSpacing: 4,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          if (_batchMode)
                            Icon(
                              locked
                                  ? Icons.history_rounded
                                  : (selected ? Icons.check_circle_rounded : Icons.radio_button_unchecked_rounded),
                              size: 18,
                              color: locked
                                  ? AveraTokens.textFaint
                                  : (selected ? pal.ink : AveraTokens.textFaint),
                            ),
                          Text(
                            data.canonicalKey,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 13.5,
                              fontWeight: FontWeight.bold,
                              color: pal.ink,
                              fontFeatures: const [FontFeature.tabularFigures()],
                            ),
                          ),
                          _buildMetaChip(
                            pal,
                            originText.isNotEmpty
                                ? '${_stateDisplayName(data.state)} · $originText'
                                : _stateDisplayName(data.state),
                            highlight: data.isWanted,
                          ),
                          if (data.review.hasVerifiedRating)
                            _buildMetaChip(pal, data.review.verifiedRatingLabel),
                        ],
                      ),
                      if (data.title.isNotEmpty && data.title != data.canonicalKey) ...[
                        const SizedBox(height: 5),
                        Text(
                          data.title,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 13,
                            fontWeight: FontWeight.w600,
                            color: AveraTokens.textPrimary,
                            height: 1.3,
                          ),
                        ),
                      ],
                      if (metaLine.isNotEmpty) ...[
                        const SizedBox(height: 4),
                        Text(
                          metaLine,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 11.5,
                            color: AveraTokens.textDim,
                            height: 1.35,
                            fontFeatures: [FontFeature.tabularFigures()],
                          ),
                        ),
                      ],
                      if (bareHint.isNotEmpty) ...[
                        const SizedBox(height: 4),
                        Text(
                          bareHint,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 11.5,
                            color: AveraTokens.textFaint,
                            height: 1.35,
                          ),
                        ),
                      ],
                      if (data.tags.isNotEmpty) ...[
                        const SizedBox(height: 5),
                        Wrap(
                          spacing: 4,
                          runSpacing: 4,
                          children: [
                            for (final t in data.tags.take(3)) _buildMetaChip(pal, t),
                          ],
                        ),
                      ],
                    ],
                  ),
                ),
              ],
            ),
            if (statusParts.isNotEmpty || data.work.marks.isNotEmpty || data.work.newMarks.isNotEmpty) ...[
              const SizedBox(height: 7),
              Wrap(
                spacing: 6,
                runSpacing: 4,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  if (statusParts.isNotEmpty)
                    Text(
                      statusParts.join(' · '),
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: AveraTokens.textPrimary,
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                  if (data.work.marks.isNotEmpty) ...[
                    Text(
                      data.work.marks.length > 1 ? '库内分文件含' : '库内已有',
                      style: const TextStyle(fontSize: 10.5, color: AveraTokens.textFaint),
                    ),
                    for (final m in data.work.marks.take(3)) _buildMetaChip(pal, m),
                  ],
                  for (final nm in data.work.newMarks.take(2))
                    _buildMetaChip(pal, '来源声称 $nm', highlight: true),
                ],
              ),
            ],
            if (reasonText.isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(
                reasonText,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim, height: 1.35),
              ),
            ],
            if (data.review.message.isNotEmpty || reviewStatusText.isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(
                data.review.message.isNotEmpty ? data.review.message : reviewStatusText,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
              ),
            ],
            if (data.delivery != null && '${data.delivery!['message'] ?? ''}'.trim().isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(
                '${data.delivery!['message'] ?? ''}',
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: AveraTokens.textDim, fontSize: 11.5),
              ),
            ],
            if (locked && data.historicalHint.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text(
                data.historicalHint,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textPrimary, height: 1.35),
              ),
            ],
            if (!_batchMode) ...[
              const SizedBox(height: 9),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  if (!locked && !data.isWanted && !data.isFulfilled)
                    GlassCapsule(
                      label: '想看',
                      fontSize: 11,
                      padH: 10,
                      padV: 5,
                      onTap: () => _decidePoolItem(id, 'want', revision: data.revision),
                    ),
                  if (!locked && data.isWanted)
                    GlassCapsule(
                      label: '取消想看',
                      active: true,
                      fontSize: 11,
                      padH: 10,
                      padV: 5,
                      onTap: () => _decidePoolItem(id, 'cancel', revision: data.revision),
                    ),
                  if (!locked && !data.isDeferred && !data.isFulfilled)
                    GlassCapsule(
                      label: '稍后决定',
                      fontSize: 11,
                      padH: 10,
                      padV: 5,
                      onTap: () => _decidePoolItem(id, 'defer', revision: data.revision),
                    ),
                  if (!locked && !data.isTombstone && !data.isFulfilled)
                    GlassCapsule(
                      label: '跳过',
                      fontSize: 11,
                      padH: 10,
                      padV: 5,
                      onTap: () => _decidePoolItem(id, 'tombstone', revision: data.revision),
                    ),
                  if (data.canUndo)
                    GlassCapsule(
                      label: '回到待挑选',
                      fontSize: 11,
                      padH: 9,
                      padV: 5,
                      onTap: () => _decidePoolItem(id, 'undo', revision: data.revision),
                    ),
                  if (data.review.canCheck)
                    GlassCapsule(
                      label: busyReview ? '补查中…' : '补查资料',
                      fontSize: 11,
                      padH: 9,
                      padV: 5,
                      onTap: () {
                        if (!busyReview) _confirmAndRefreshReview(data);
                      },
                    ),
                  if (locked && data.isHistoricalDownloadLinkable && canOpenCenter)
                    GlassCapsule(
                      label: '前往下载中心',
                      icon: Icons.downloading_outlined,
                      active: true,
                      fontSize: 11,
                      padH: 9,
                      padV: 5,
                      onTap: _openDownloadCenter,
                    ),
                  if (canSaveLink)
                    GlassCapsule(
                      label: busyResource ? '读取中…' : '保存链接',
                      active: true,
                      fontSize: 11,
                      padH: 10,
                      padV: 5,
                      onTap: () {
                        if (!busyResource) _onTapSaveResource(data);
                      },
                    ),
                  if (!locked && !data.isFulfilled && data.delivery?['can_retry'] == true)
                    GlassCapsule(
                      label: '重试交付',
                      fontSize: 11,
                      padH: 10,
                      padV: 5,
                      onTap: () => _deliver(id, data.legacyLinks, retry: true),
                    ),
                  if (!locked &&
                      !data.isFulfilled &&
                      canHandoff &&
                      (data.delivery?['can_retry'] != true || canUseDownloadChoice || canRetryChoices))
                    GlassCapsule(
                      label: busyResource ? '读取中…' : '下载',
                      fontSize: 11,
                      padH: 10,
                      padV: 5,
                      onTap: () {
                        if (!busyResource) _onTapDownloadResource(data);
                      },
                    ),
                  if (!locked && !data.isFulfilled)
                    GlassCapsule(
                      label: _targetLabel(data.waitTarget, data.targetMet),
                      active: data.waitTarget != null,
                      fontSize: 11,
                      padH: 9,
                      padV: 5,
                      onTap: () => _waitForEdition(id, data.waitTarget),
                    ),
                  if (!locked && (data.hasResources || !data.work.present))
                    GlassCapsule(
                      label: '复制链接',
                      fontSize: 11,
                      padH: 9,
                      padV: 5,
                      onTap: () {
                        if (!busyResource) _onTapCopyResource(data);
                      },
                    ),
                  if (data.work.archived && data.canonicalKey.isNotEmpty)
                    GlassCapsule(
                      label: '打开档案',
                      icon: Icons.open_in_new_rounded,
                      fontSize: 11,
                      padH: 9,
                      padV: 5,
                      onTap: () => _openWorkDetailPage(data),
                    ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildSelectionSwipeDeck(AveraPalette pal) {
    final app = AveraAppScope.of(context);
    final data = _activeSwipeCard();
    if (data == null) {
      return Container(
        padding: const EdgeInsets.all(18),
        decoration: BoxDecoration(
          color: pal.card,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: AveraTokens.strokeHi),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              '当前视图暂无可挑选条目',
              style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
            ),
            const SizedBox(height: 6),
            const Text(
              '历史记录仅支持查阅资料，可切回卡片列表逐条查看。',
              style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim, height: 1.45),
            ),
            const SizedBox(height: 12),
            GlassCapsule(
              label: '切回卡片列表',
              active: true,
              fontSize: 12,
              padH: 12,
              padV: 7,
              onTap: () {
                _lastSwipeAutoItemId = null;
                _stopReviewPoll();
                _updateSelectionState(() => _swipeMode = false);
              },
            ),
          ],
        ),
      );
    }
    final id = data.id;
    if (_canShowPrivateSelectionVisuals(context, app) && _lastSwipeAutoItemId != id) {
      _lastSwipeAutoItemId = id;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _swipeMode && _activeSwipeCard()?.id == id) {
          _requestVisibleReviewIfAllowed(data);
        }
      });
    }
    final compactSwipe = MediaQuery.sizeOf(context).width < 340 ||
        MediaQuery.textScalerOf(context).scale(1.0) >= 1.35;
    final thumb = data.visualCandidatePaths.isNotEmpty
        ? _buildAuthThumb(
            context,
            app,
            data.visualCandidatePaths,
            key: ValueKey('swipe-thumb-$id-${data.visualCandidatePaths.length}'),
            width: compactSwipe ? 60 : 76,
            height: compactSwipe ? 84 : 106,
            radius: 10,
            trailingGap: 12,
          )
        : null;
    final metaLine = [
      if (data.actors.isNotEmpty) data.actors.take(3).join('、'),
      if (data.studio.isNotEmpty) data.studio,
      if (data.releaseDate.isNotEmpty) data.releaseDate,
      if (data.runtimeLabel.isNotEmpty) data.runtimeLabel,
    ].join(' · ');
    final swipeBareHint = data.isBareCodeOnly
        ? [
            if (data.missingSummary.isNotEmpty) data.missingSummary,
            if (data.nextStepHint.isNotEmpty) data.nextStepHint,
          ].join(' · ')
        : '';

    return Dismissible(
      key: ValueKey('swipe-$id-${data.revision}'),
      onDismissed: (dir) {
        _decidePoolItem(
          id,
          dir == DismissDirection.startToEnd ? 'want' : 'tombstone',
          revision: data.revision,
        );
      },
      background: Container(
        alignment: Alignment.centerLeft,
        padding: const EdgeInsets.only(left: 24),
        decoration: BoxDecoration(
          color: pal.accent.withValues(alpha: 0.22),
          borderRadius: BorderRadius.circular(18),
        ),
        child: Text('右滑 · 想看', style: TextStyle(color: pal.ink, fontWeight: FontWeight.bold)),
      ),
      secondaryBackground: Container(
        alignment: Alignment.centerRight,
        padding: const EdgeInsets.only(right: 24),
        decoration: BoxDecoration(
          color: AveraTokens.danger.withValues(alpha: 0.2),
          borderRadius: BorderRadius.circular(18),
        ),
        child: const Text('左滑 · 跳过', style: TextStyle(color: AveraTokens.danger, fontWeight: FontWeight.bold)),
      ),
      child: GestureDetector(
        onTap: () => _openSelectionDetailSheet(pal, data),
        child: Container(
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(18),
            border: Border.all(color: AveraTokens.strokeHi),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (thumb != null) thumb,
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Wrap(
                          spacing: 6,
                          runSpacing: 4,
                          crossAxisAlignment: WrapCrossAlignment.center,
                          children: [
                            Text(
                              data.canonicalKey,
                              style: TextStyle(
                                fontSize: 18,
                                fontWeight: FontWeight.bold,
                                color: pal.ink,
                                fontFeatures: const [FontFeature.tabularFigures()],
                              ),
                            ),
                            if (data.review.hasVerifiedRating)
                              _buildMetaChip(pal, data.review.verifiedRatingLabel),
                          ],
                        ),
                        if (data.title.isNotEmpty && data.title != data.canonicalKey) ...[
                          const SizedBox(height: 5),
                          Text(
                            data.title,
                            maxLines: 3,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 14,
                              fontWeight: FontWeight.w600,
                              color: AveraTokens.textPrimary,
                              height: 1.35,
                            ),
                          ),
                        ],
                        if (metaLine.isNotEmpty) ...[
                          const SizedBox(height: 5),
                          Text(
                            metaLine,
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                          ),
                        ],
                      ],
                    ),
                  ),
                ],
              ),
              if (swipeBareHint.isNotEmpty) ...[
                const SizedBox(height: 8),
                Text(
                  swipeBareHint,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 12, color: AveraTokens.textFaint, height: 1.4),
                ),
              ],
              if (data.work.statusLabel.isNotEmpty || data.review.reasons.isNotEmpty || data.ingestNote.isNotEmpty) ...[
                const SizedBox(height: 10),
                Text(
                  [
                    if (data.work.statusLabel.isNotEmpty) data.work.statusLabel,
                    if (data.review.reasons.isNotEmpty)
                      data.review.reasons.take(2).join(' · ')
                    else if (data.ingestNote.isNotEmpty)
                      data.ingestNote,
                  ].join(' · '),
                  maxLines: 3,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 12.5, color: AveraTokens.textDim, height: 1.45),
                ),
              ] else if (swipeBareHint.isEmpty) ...[
                const SizedBox(height: 10),
                const Text(
                  '点卡片看资料；右滑想看，左滑跳过',
                  style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim, height: 1.45),
                ),
              ],
              const SizedBox(height: 14),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  GlassCapsule(
                    label: '跳过',
                    fontSize: 12,
                    padH: 14,
                    padV: 8,
                    onTap: () => _decidePoolItem(id, 'tombstone', revision: data.revision),
                  ),
                  GlassCapsule(
                    label: '稍后决定',
                    fontSize: 12,
                    padH: 14,
                    padV: 8,
                    onTap: () => _decidePoolItem(id, 'defer', revision: data.revision),
                  ),
                  GlassCapsule(
                    label: '想看',
                    active: true,
                    fontSize: 12,
                    padH: 16,
                    padV: 8,
                    onTap: () => _decidePoolItem(id, 'want', revision: data.revision),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _IntakeFeed {
  const _IntakeFeed({
    required this.key,
    required this.label,
    required this.total,
    required this.review,
    required this.channel,
  });

  final String key;
  final String label;
  final int total;
  final int review;
  final String channel;

  static _IntakeFeed? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final key = '${raw['key'] ?? ''}'.trim();
    if (key.isEmpty) return null;
    final rawLabel = '${raw['label'] ?? ''}'.trim();
    final label = (rawLabel.isNotEmpty && !rawLabel.startsWith('@')) ? rawLabel : '个人订阅源';
    return _IntakeFeed(
      key: key,
      label: label,
      total: raw['total'] is num ? (raw['total'] as num).toInt() : 0,
      review: raw['review'] is num ? (raw['review'] as num).toInt() : 0,
      channel: '${raw['channel'] ?? ''}'.trim(),
    );
  }
}

class _IntakeClueItem {
  const _IntakeClueItem({
    required this.ref,
    required this.revision,
    required this.title,
    required this.source,
    required this.message,
    required this.seenAt,
    required this.suggested,
    required this.canConfirm,
  });

  final String ref;
  final String revision;
  final String title;
  final String source;
  final String message;
  final String seenAt;
  final String suggested;
  final bool canConfirm;

  static _IntakeClueItem? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final ref = '${raw['ref'] ?? ''}'.trim();
    if (ref.isEmpty) return null;
    return _IntakeClueItem(
      ref: ref,
      revision: '${raw['revision'] ?? ''}'.trim(),
      title: '${raw['title'] ?? ''}'.trim(),
      source: '${raw['source'] ?? ''}'.trim(),
      message: '${raw['message'] ?? ''}'.trim(),
      seenAt: '${raw['seen_at'] ?? ''}'.trim(),
      suggested: '${raw['suggested'] ?? ''}'.trim(),
      canConfirm: raw['can_confirm'] == true,
    );
  }
}

class _IntakeResponse {
  const _IntakeResponse({
    this.feeds = const [],
    this.items = const [],
    this.total = 0,
    this.hasMore = false,
    this.historyConflicts = 0,
  });

  final List<_IntakeFeed> feeds;
  final List<_IntakeClueItem> items;
  final int total;
  final bool hasMore;
  final int historyConflicts;

  factory _IntakeResponse.fromJson(Map<String, dynamic> json) {
    final feeds = <_IntakeFeed>[];
    final seenKeys = <String>{};
    if (json['feeds'] is List) {
      for (final e in json['feeds'] as List) {
        final f = _IntakeFeed.fromJson(e);
        if (f != null && seenKeys.add(f.key)) feeds.add(f);
      }
    }
    final items = <_IntakeClueItem>[];
    final seenRefs = <String>{};
    if (json['items'] is List) {
      for (final e in json['items'] as List) {
        final it = _IntakeClueItem.fromJson(e);
        if (it != null && seenRefs.add(it.ref)) items.add(it);
      }
    }
    return _IntakeResponse(
      feeds: List<_IntakeFeed>.unmodifiable(feeds),
      items: List<_IntakeClueItem>.unmodifiable(items),
      total: json['total'] is num ? (json['total'] as num).toInt() : items.length,
      hasMore: json['has_more'] == true,
      historyConflicts:
          json['history_conflicts'] is num ? (json['history_conflicts'] as num).toInt() : 0,
    );
  }
}

class _SourcesAndIntakeSheet extends StatefulWidget {
  const _SourcesAndIntakeSheet({
    required this.expectedOwner,
    required this.scopeKeyOf,
    required this.channels,
    required this.activeChannel,
    required this.radarFollowCount,
    required this.channelDisplayName,
    required this.onOpenRadarShelf,
    required this.onOpenChannelStrategy,
    required this.onSelectChannel,
    required this.onOpenConflicts,
    required this.onIntakeConfirmed,
  });

  final String expectedOwner;
  final String Function(AveraAppState) scopeKeyOf;
  final List<PoolChannelInfo> channels;
  final String activeChannel;
  final int radarFollowCount;
  final String Function(String) channelDisplayName;
  final VoidCallback onOpenRadarShelf;
  final ValueChanged<PoolChannelInfo> onOpenChannelStrategy;
  final void Function(String slug, String label) onSelectChannel;
  final VoidCallback onOpenConflicts;
  final ValueChanged<String> onIntakeConfirmed;

  @override
  State<_SourcesAndIntakeSheet> createState() => _SourcesAndIntakeSheetState();
}

class _SourcesAndIntakeSheetState extends State<_SourcesAndIntakeSheet>
    with WidgetsBindingObserver {
  int _seq = 0;
  int _offset = 0;
  bool _loading = true;
  bool _failed = false;
  bool _unsupported = false;
  bool _feedsExpanded = true;
  bool _cluesExpanded = false;
  bool _channelsExpanded = true;
  _IntakeResponse _intake = const _IntakeResponse();
  String? _confirmingRef;
  BuildContext? _confirmDialogCtx;
  final Map<String, TextEditingController> _numCtrls = <String, TextEditingController>{};
  final Map<String, String> _clueErrors = <String, String>{};

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadIntake(offset: 0);
    });
  }

  void _closeSafe() {
    _seq++;
    final dlg = _confirmDialogCtx;
    _confirmDialogCtx = null;
    if (dlg != null && dlg.mounted) {
      final dlgRoute = ModalRoute.of(dlg);
      if (dlgRoute != null && dlgRoute.isActive) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (dlgRoute.isActive) dlgRoute.navigator?.removeRoute(dlgRoute);
        });
      }
    }
    if (!mounted) return;
    final route = ModalRoute.of(context);
    if (route != null && route.isActive) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (route.isActive) route.navigator?.removeRoute(route);
      });
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_sameOwner()) {
      _closeSafe();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) {
      _closeSafe();
    }
  }

  @override
  void dispose() {
    _seq++;
    _confirmDialogCtx = null;
    WidgetsBinding.instance.removeObserver(this);
    for (final c in _numCtrls.values) {
      c.dispose();
    }
    _numCtrls.clear();
    super.dispose();
  }

  bool _sameOwner() {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn &&
        app.api.hasAuth &&
        app.role.trim().toLowerCase() != 'demo' &&
        widget.scopeKeyOf(app) == widget.expectedOwner;
  }

  TextEditingController _ctrlForClue(_IntakeClueItem item) {
    return _numCtrls.putIfAbsent(
      item.ref,
      () => TextEditingController(text: item.suggested),
    );
  }

  Future<void> _loadIntake({required int offset}) async {
    if (!_sameOwner() || !TickerMode.of(context)) return;
    final seq = ++_seq;
    final safeOffset = offset < 0 ? 0 : offset;
    setState(() {
      _offset = safeOffset;
      _loading = true;
      _failed = false;
      _unsupported = false;
    });
    try {
      final app = AveraAppScope.of(context);
      final res = await app.api.getJson(
        '/api/v1/pool/intake',
        query: {'offset': '$safeOffset', 'limit': '20'},
      );
      if (!mounted || seq != _seq || !_sameOwner()) return;
      final parsed = _IntakeResponse.fromJson(res);
      if (safeOffset > 0 && parsed.items.isEmpty && parsed.total <= safeOffset) {
        final clamped = parsed.total > 0 ? ((parsed.total - 1) ~/ 20) * 20 : 0;
        if (clamped != safeOffset) {
          await _loadIntake(offset: clamped);
          return;
        }
      }
      final validRefs = parsed.items.map((e) => e.ref).toSet();
      final staleRefs = _numCtrls.keys.where((k) => !validRefs.contains(k)).toList();
      for (final k in staleRefs) {
        _numCtrls.remove(k)?.dispose();
        _clueErrors.remove(k);
      }
      setState(() {
        _intake = parsed;
        _loading = false;
        _failed = false;
        _unsupported = false;
      });
    } catch (e) {
      if (!mounted || seq != _seq || !_sameOwner()) return;
      final code = e is ApiException ? e.statusCode : 0;
      setState(() {
        _loading = false;
        _unsupported = code == 404 || code == 405 || code == 501;
        _failed = !_unsupported;
      });
    }
  }

  Future<void> _confirmClue(_IntakeClueItem item) async {
    if (_confirmingRef != null || !item.canConfirm || !_sameOwner()) return;
    final number = _ctrlForClue(item).text.trim();
    if (number.isEmpty) {
      setState(() => _clueErrors[item.ref] = '请先输入要确认的作品编号');
      return;
    }
    if (item.revision.isEmpty) {
      setState(() => _clueErrors[item.ref] = '线索版本信息缺失，请刷新后再试');
      return;
    }
    final pal = AveraThemeScope.paletteOf(context);
    final ok = await showDialog<bool>(
      context: context,
      builder: (dlgCtx) {
        _confirmDialogCtx = dlgCtx;
        return AlertDialog(
          backgroundColor: pal.bgRaised,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AveraTokens.rCard),
            side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
          ),
          title: const Text(
            '确认按编号收录档案',
            style: TextStyle(
              fontSize: 16,
              fontWeight: FontWeight.w700,
              color: AveraTokens.textPrimary,
            ),
          ),
          content: SingleChildScrollView(
            child: Text(
              '将以编号「$number」收录或复用本人可见的作品档案。\n\n仅记录该编号对应档案，不附用整帖内容、图片和链接，不替你标记想看，不会发起下载，也不会隐藏其他未选线索。是否继续？',
              style: const TextStyle(fontSize: 13, color: AveraTokens.textDim, height: 1.45),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(dlgCtx).pop(false),
              child: const Text('取消'),
            ),
            FilledButton(
              style: FilledButton.styleFrom(
                backgroundColor: pal.accent,
                foregroundColor: pal.onAccent,
              ),
              onPressed: () => Navigator.of(dlgCtx).pop(true),
              child: const Text('确认收录'),
            ),
          ],
        );
      },
    );
    _confirmDialogCtx = null;
    if (ok != true || !mounted || !_sameOwner() || _confirmingRef != null) return;

    final seq = ++_seq;
    setState(() {
      _confirmingRef = item.ref;
      _clueErrors.remove(item.ref);
    });
    try {
      final app = AveraAppScope.of(context);
      final res = await app.api.postJson(
        '/api/v1/pool/intake/confirm',
        body: <String, dynamic>{
          'ref': item.ref,
          'revision': item.revision,
          'number': number,
          'confirm': true,
        },
      );
      if (!mounted || seq != _seq || !_sameOwner()) return;
      final ck = '${res['canonical_key'] ?? ''}'.trim();
      final added = res['added'] == true;
      final safeCk = ck.isNotEmpty ? ck : number;
      setState(() {
        _confirmingRef = null;
        _clueErrors.remove(item.ref);
      });
      widget.onIntakeConfirmed(
        added ? '已收录作品档案「$safeCk」（未标记想看，未下载）' : '已复用已有档案「$safeCk」（未标记想看，未下载）',
      );
      await _loadIntake(offset: _offset);
    } catch (e) {
      if (!mounted || seq != _seq || !_sameOwner()) return;
      final code = e is ApiException ? e.statusCode : 0;
      setState(() {
        _confirmingRef = null;
        if (code == 409) {
          _clueErrors[item.ref] = '线索版本已变化，已保留输入并正在刷新，请核对后再确认';
        } else if (code == 400 || code == 422) {
          _clueErrors[item.ref] = '编号格式或线索状态暂不可确认，已保留输入，请检查后重试';
        } else {
          _clueErrors[item.ref] = '收录暂未确认，已保留输入，请稍后重试';
        }
      });
      if (code == 409) {
        await _loadIntake(offset: _offset);
      }
    }
  }

  Widget _sectionToggle({
    required AveraPalette pal,
    required String title,
    required bool expanded,
    required VoidCallback onTap,
    String? badge,
  }) {
    return InkWell(
      borderRadius: BorderRadius.circular(10),
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: Row(
          children: [
            Expanded(
              child: Wrap(
                spacing: 6,
                runSpacing: 4,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  Text(
                    title,
                    style: const TextStyle(
                      fontSize: 13.5,
                      fontWeight: FontWeight.w700,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                  if (badge != null && badge.isNotEmpty)
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1.5),
                      decoration: BoxDecoration(
                        color: pal.cardHi,
                        borderRadius: BorderRadius.circular(6),
                        border: Border.all(color: AveraTokens.stroke, width: 0.6),
                      ),
                      child: Text(
                        badge,
                        style: const TextStyle(
                          fontSize: 11,
                          color: AveraTokens.textDim,
                          fontFeatures: [FontFeature.tabularFigures()],
                        ),
                      ),
                    ),
                ],
              ),
            ),
            Icon(
              expanded ? Icons.expand_less_rounded : Icons.expand_more_rounded,
              size: 20,
              color: AveraTokens.textDim,
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final sheetApp = AveraAppScope.of(context);
    if (!_sameOwner()) {
      return Padding(
        padding: const EdgeInsets.all(20),
        child: Center(
          child: TextButton(
            onPressed: () => Navigator.of(context).pop(),
            child: const Text('账号状态已变化，返回列表'),
          ),
        ),
      );
    }

    return DraggableScrollableSheet(
      expand: false,
      initialChildSize: 0.72,
      minChildSize: 0.45,
      maxChildSize: 0.92,
      builder: (_, sc) => ListView(
        controller: sc,
        padding: EdgeInsets.fromLTRB(
          16,
          12,
          16,
          22 + MediaQuery.viewInsetsOf(context).bottom + MediaQuery.viewPaddingOf(context).bottom,
        ),
        children: [
          Center(
            child: Container(
              width: 36,
              height: 4,
              decoration: BoxDecoration(
                color: AveraTokens.strokeHi,
                borderRadius: BorderRadius.circular(2),
              ),
            ),
          ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              const Text(
                '追更来源与线索',
                style: TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.bold,
                  color: AveraTokens.textPrimary,
                ),
              ),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  if (widget.activeChannel.isNotEmpty)
                    GlassCapsule(
                      label: '清除筛选',
                      icon: Icons.close_rounded,
                      fontSize: 11.5,
                      padH: 9,
                      padV: 5,
                      onTap: () {
                        Navigator.of(context).pop();
                        widget.onSelectChannel('', '');
                      },
                    ),
                  GlassCapsule(
                    label: '关注查缺',
                    icon: Icons.collections_bookmark_outlined,
                    fontSize: 11.5,
                    padH: 10,
                    padV: 5,
                    onTap: () {
                      Navigator.of(context).pop();
                      widget.onOpenRadarShelf();
                    },
                  ),
                ],
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            sheetApp.isAdmin
                ? '可按本人具体订阅源或来源分池筛选；管理员可对分池调整接收与自动流转策略。'
                : '可按本人具体订阅源或来源分池筛选；已保存追更关注共 ${widget.radarFollowCount} 项。',
            style: const TextStyle(fontSize: 12, color: AveraTokens.textDim, height: 1.4),
          ),
          if (!_unsupported && _intake.historyConflicts > 0) ...[
            const SizedBox(height: 10),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
              decoration: BoxDecoration(
                color: pal.card,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: AveraTokens.gold.withValues(alpha: 0.4), width: 0.75),
              ),
              child: Wrap(
                spacing: 8,
                runSpacing: 6,
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  Text(
                    '有 ${_intake.historyConflicts} 条旧决定存在冲突',
                    style: const TextStyle(
                      fontSize: 12,
                      color: AveraTokens.gold,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  GlassCapsule(
                    label: '查看冲突待核对',
                    active: true,
                    fontSize: 11,
                    padH: 10,
                    padV: 5,
                    onTap: () {
                      Navigator.of(context).pop();
                      widget.onOpenConflicts();
                    },
                  ),
                ],
              ),
            ),
          ],
          if (!_unsupported) ...[
            const SizedBox(height: 10),
            _sectionToggle(
              pal: pal,
              title: '本人订阅来源',
              badge: _loading ? '读取中' : '${_intake.feeds.length} 个',
              expanded: _feedsExpanded,
              onTap: () => setState(() => _feedsExpanded = !_feedsExpanded),
            ),
            if (_feedsExpanded) ...[
              if (_loading && _intake.feeds.isEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 12),
                  child: Center(
                    child: SizedBox(
                      width: 20,
                      height: 20,
                      child: CircularProgressIndicator(strokeWidth: 2, color: pal.accent),
                    ),
                  ),
                )
              else if (_failed)
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: pal.card,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AveraTokens.stroke, width: 0.75),
                  ),
                  child: Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      const Text(
                        '暂时无法读取本人订阅来源与线索',
                        style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                      ),
                      GlassCapsule(
                        label: '重试',
                        fontSize: 11,
                        padH: 9,
                        padV: 4,
                        onTap: () => _loadIntake(offset: _offset),
                      ),
                    ],
                  ),
                )
              else if (_intake.feeds.isEmpty)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 6),
                  child: Text(
                    '暂无本人具体订阅源记录',
                    style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                  ),
                )
              else
                for (final feed in _intake.feeds)
                  Container(
                    margin: const EdgeInsets.only(bottom: 7),
                    decoration: BoxDecoration(
                      color: widget.activeChannel == feed.key ? pal.soft : pal.card,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(
                        color: widget.activeChannel == feed.key
                            ? pal.ink.withValues(alpha: 0.5)
                            : AveraTokens.stroke,
                        width: 0.75,
                      ),
                    ),
                    child: InkWell(
                      borderRadius: BorderRadius.circular(12),
                      onTap: () {
                        Navigator.of(context).pop();
                        widget.onSelectChannel(feed.key, feed.label);
                      },
                      child: Padding(
                        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              feed.label,
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.w600,
                                color: widget.activeChannel == feed.key
                                    ? pal.ink
                                    : AveraTokens.textPrimary,
                              ),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              [
                                if (feed.channel.isNotEmpty) widget.channelDisplayName(feed.channel),
                                '待挑选 ${feed.review}',
                                '共 ${feed.total} 条',
                              ].join(' · '),
                              style: const TextStyle(
                                fontSize: 11.5,
                                color: AveraTokens.textFaint,
                                fontFeatures: [FontFeature.tabularFigures()],
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
            ],
            const SizedBox(height: 8),
            _sectionToggle(
              pal: pal,
              title: '未识别线索',
              badge: _loading ? '读取中' : '${_intake.total} 条',
              expanded: _cluesExpanded,
              onTap: () => setState(() => _cluesExpanded = !_cluesExpanded),
            ),
            if (_cluesExpanded) ...[
              const Padding(
                padding: EdgeInsets.only(bottom: 8),
                child: Text(
                  '仅收录或复用作品档案，不附用整帖内容、图片和链接，不替你想看或下载，也不会隐藏未选线索。',
                  style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim, height: 1.4),
                ),
              ),
              if (_loading && _intake.items.isEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 12),
                  child: Center(
                    child: SizedBox(
                      width: 20,
                      height: 20,
                      child: CircularProgressIndicator(strokeWidth: 2, color: pal.accent),
                    ),
                  ),
                )
              else if (_intake.items.isEmpty)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 6),
                  child: Text(
                    '当前暂无未识别线索',
                    style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                  ),
                )
              else ...[
                for (final clue in _intake.items) _buildClueCard(pal, clue),
                if (_offset > 0 || _intake.hasMore)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      alignment: WrapAlignment.spaceBetween,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        TextButton(
                          onPressed: (_loading || _offset <= 0)
                              ? null
                              : () => _loadIntake(offset: (_offset - 20).clamp(0, _offset)),
                          child: const Text('上一页'),
                        ),
                        Text(
                          '第 ${_offset ~/ 20 + 1} 页 · 共 ${_intake.total} 条',
                          style: const TextStyle(
                            fontSize: 12,
                            color: AveraTokens.textDim,
                            fontFeatures: [FontFeature.tabularFigures()],
                          ),
                        ),
                        TextButton(
                          onPressed: (_loading || !_intake.hasMore)
                              ? null
                              : () => _loadIntake(offset: _offset + 20),
                          child: const Text('下一页'),
                        ),
                      ],
                    ),
                  ),
              ],
            ],
          ],
          const SizedBox(height: 8),
          _sectionToggle(
            pal: pal,
            title: '来源分池与策略',
            badge: '${widget.channels.length} 项',
            expanded: _channelsExpanded,
            onTap: () => setState(() => _channelsExpanded = !_channelsExpanded),
          ),
          if (_channelsExpanded)
            for (final ch in widget.channels)
              Container(
                margin: const EdgeInsets.only(bottom: 8),
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                decoration: BoxDecoration(
                  color: pal.card,
                  borderRadius: BorderRadius.circular(14),
                  border: Border.all(
                    color: widget.activeChannel == ch.channel
                        ? pal.ink.withValues(alpha: 0.5)
                        : AveraTokens.stroke,
                    width: 0.75,
                  ),
                ),
                child: Row(
                  children: [
                    Expanded(
                      child: GestureDetector(
                        behavior: HitTestBehavior.opaque,
                        onTap: () {
                          Navigator.of(context).pop();
                          widget.onSelectChannel(ch.channel, '');
                        },
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              '${ch.name}${ch.enabled ? "" : "（已停用）"}',
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.w600,
                                color: AveraTokens.textPrimary,
                              ),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              ch.readOnly
                                  ? '历史导入 · 只读保留'
                                  : '${ch.isAutoPush ? "自动加入想看" : "人工挑选"} · 待挑选 ${ch.pendingCount} · 想看 ${ch.wantedCount}',
                              style: const TextStyle(
                                fontSize: 11.5,
                                color: AveraTokens.textFaint,
                                fontFeatures: [FontFeature.tabularFigures()],
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                    if (sheetApp.isAdmin && !ch.readOnly) ...[
                      const SizedBox(width: 8),
                      GlassCapsule(
                        label: '策略设置',
                        icon: Icons.tune_rounded,
                        fontSize: 11,
                        padH: 9,
                        padV: 5,
                        onTap: () {
                          Navigator.of(context).pop();
                          widget.onOpenChannelStrategy(ch);
                        },
                      ),
                    ],
                  ],
                ),
              ),
        ],
      ),
    );
  }

  Widget _buildClueCard(AveraPalette pal, _IntakeClueItem clue) {
    final seenText = _formatEvidenceTime(clue.seenAt);
    final metaLine = [
      if (clue.source.isNotEmpty) clue.source,
      if (seenText.isNotEmpty) seenText,
    ].join(' · ');
    final busy = _loading || _confirmingRef != null;
    final busyThis = _confirmingRef == clue.ref;
    final err = _clueErrors[clue.ref];

    return Container(
      margin: const EdgeInsets.only(bottom: 8),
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
            clue.title.isNotEmpty ? clue.title : '未命名线索',
            maxLines: 3,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w600,
              color: AveraTokens.textPrimary,
              height: 1.35,
            ),
          ),
          if (metaLine.isNotEmpty) ...[
            const SizedBox(height: 3),
            Text(
              metaLine,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 11,
                color: AveraTokens.textFaint,
                fontFeatures: [FontFeature.tabularFigures()],
              ),
            ),
          ],
          if (clue.message.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              clue.message,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim, height: 1.35),
            ),
          ],
          if (clue.canConfirm) ...[
            const SizedBox(height: 8),
            TextField(
              controller: _ctrlForClue(clue),
              enabled: !busy,
              maxLength: 64,
              style: const TextStyle(
                fontSize: 13,
                color: AveraTokens.textPrimary,
                fontFeatures: [FontFeature.tabularFigures()],
              ),
              decoration: InputDecoration(
                isDense: true,
                counterText: '',
                hintText: '输入确认编号',
                hintStyle: const TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                filled: true,
                fillColor: AveraTokens.bgRoot,
                contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
                border: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(10),
                  borderSide: const BorderSide(color: AveraTokens.stroke),
                ),
                enabledBorder: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(10),
                  borderSide: const BorderSide(color: AveraTokens.stroke),
                ),
              ),
            ),
            if (err != null && err.isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(
                err,
                style: const TextStyle(fontSize: 11.5, color: AveraTokens.danger, height: 1.35),
              ),
            ],
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                FilledButton(
                  style: FilledButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    backgroundColor: pal.accent,
                    foregroundColor: pal.onAccent,
                    disabledBackgroundColor: pal.cardHi,
                    disabledForegroundColor: AveraTokens.textFaint,
                  ),
                  onPressed: busy ? null : () => _confirmClue(clue),
                  child: Text(busyThis ? '收录中…' : '确认收录档案'),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}
