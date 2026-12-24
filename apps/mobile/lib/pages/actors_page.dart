import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/browse_options.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/contrast_flip_card.dart';
import '../widgets/glass_kit.dart';
import '../widgets/list_sheets.dart';
import '../widgets/poster_card.dart';
import '../widgets/still_motion.dart';
import '../widgets/stills_wall.dart';
import '../widgets/transfer_tray.dart';
import '../widgets/actor_local_copy_sheet.dart';
import 'detail_page.dart';
import 'image_viewer_page.dart';
import 'radar_catalogue_page.dart';

Map<String, dynamic> _asMap(dynamic raw) =>
    raw is Map ? Map<String, dynamic>.from(raw) : const <String, dynamic>{};

List<Map<String, dynamic>> _asMapList(dynamic raw) {
  if (raw is! List) return const <Map<String, dynamic>>[];
  return raw
      .whereType<Map>()
      .map((e) => Map<String, dynamic>.from(e))
      .toList(growable: false);
}

List<String> _asUrlList(dynamic raw) {
  if (raw is! List) return const <String>[];
  return raw
      .map((e) => e is Map ? e['url'] : e)
      .whereType<String>()
      .map((e) => e.trim())
      .where((e) => e.isNotEmpty)
      .toList(growable: false);
}

/// Top-Level Tab #3: Actors Wall (演员墙) + Living Actor Universe Detail Page.
class ActorsPage extends StatefulWidget {
  const ActorsPage({super.key});

  @override
  State<ActorsPage> createState() => _ActorsPageState();
}

class _ActorsPageState extends State<ActorsPage> {
  final TextEditingController _searchCtrl = TextEditingController();
  List<ActorSummary> _actors = const [];
  bool _loading = true;
  String _search = '';
  String _gender = '';
  bool _onlyFav = false;
  String _sort = 'count';
  String _order = 'desc';
  String? _sessionKey;
  int _loadSeq = 0;

  static const _actorSorts = [
    SortOption('count', '作品数量', 'desc'),
    SortOption('name', '姓名', 'asc'),
    SortOption('myrating', '我的评分', 'desc'),
    SortOption('random', '随机', 'desc'),
  ];

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextKey = app.isLoggedIn ? app.api.sessionKey : '';
    if (nextKey == _sessionKey) return;
    _sessionKey = nextKey;
    _loadSeq++;
    _actors = const [];
    if (nextKey.isEmpty) {
      _loading = false;
      return;
    }
    _loading = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || _sessionKey != nextKey) return;
      _load();
    });
  }

  @override
  void dispose() {
    _searchCtrl.dispose();
    super.dispose();
  }

  // Do not reload or reorder a shuffled wall when just one portrait changes.
  void _replaceAvatar(int id, String url) {
    if (!mounted || url.isEmpty) return;
    final index = _actors.indexWhere((a) => a.id == id);
    if (index == -1 || _actors[index].image == url) return;
    final a = _actors[index];
    final updated = ActorSummary(
      id: id,
      image: url,
      name: a.name,
      count: a.count,
      gender: a.gender,
      favorite: a.favorite,
      myRating: a.myRating,
      aliases: a.aliases,
    );
    setState(() => _actors = [..._actors]..[index] = updated);
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    final sessionKey = app.isLoggedIn ? app.api.sessionKey : '';
    if (sessionKey.isEmpty) {
      if (mounted) {
        setState(() {
          _actors = const [];
          _loading = false;
        });
      }
      return;
    }
    final seq = ++_loadSeq;
    setState(() => _loading = true);
    try {
      final res = await app.api.getJson('/api/v1/actors', query: {
        'limit': '60',
        'sort_by': _sort,
        'order': _order,
        if (_search.trim().isNotEmpty) 'q': _search.trim(),
        if (_gender.isNotEmpty) 'gender': _gender,
        if (_onlyFav) 'favorite': 'true',
      });
      if (!mounted || seq != _loadSeq || !app.isLoggedIn || app.api.sessionKey != sessionKey) {
        return;
      }
      final parsed = _asMapList(res['items']).map(ActorSummary.fromJson).toList();
      setState(() {
        _actors = parsed;
        _loading = false;
      });
    } catch (_) {
      if (mounted && seq == _loadSeq) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final top = MediaQuery.paddingOf(context).top;
    final screenW = MediaQuery.sizeOf(context).width;
    final headerScale = MediaQuery.textScalerOf(context).scale(1.0).clamp(1.0, 2.0);
    final effectiveHeaderW = screenW / headerScale;
    final narrowHeader = effectiveHeaderW < 360;
    final tightHeader = effectiveHeaderW < 390;
    final headerPad = narrowHeader ? 10.0 : (tightHeader ? 12.0 : AveraTokens.pagePad);
    final headerGap = narrowHeader ? 4.0 : (tightHeader ? 5.0 : 6.0);
    final filterCount = (_gender.isNotEmpty ? 1 : 0) + (_onlyFav ? 1 : 0);
    final sortLabel = _actorSorts
        .firstWhere((e) => e.key == _sort, orElse: () => _actorSorts.first)
        .label;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        intensity: 0.7,
        child: Stack(
          children: [
            RefreshIndicator(
              color: pal.accent,
              edgeOffset: top + 56,
              onRefresh: _load,
              child: CustomScrollView(
                physics: const AlwaysScrollableScrollPhysics(parent: BouncingScrollPhysics()),
                slivers: [
                  SliverToBoxAdapter(child: SizedBox(height: top + 58)),
                  if (_loading)
                    SliverFillRemaining(
                      child: Center(child: CircularProgressIndicator(color: pal.accent)),
                    )
                  else if (_actors.isEmpty)
                    const SliverFillRemaining(
                      child: AveraEmptyState(
                        icon: Icons.people_outline_rounded,
                        title: '暂无演员数据',
                        subtitle: '完成媒体库扫描与元数据刮削后将自动聚合演员主页。',
                      ),
                    )
                  else
                    SliverPadding(
                      padding: const EdgeInsets.fromLTRB(
                        AveraTokens.pagePad,
                        4,
                        AveraTokens.pagePad,
                        AveraTokens.bottomSafe + 10,
                      ),
                      sliver: SliverGrid(
                        gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                          crossAxisCount: app.preferences.gridColumns,
                          crossAxisSpacing: 9,
                          mainAxisSpacing: 12,
                          childAspectRatio: 0.80, // Exact amane-hap ActorsTab Cell aspectRatio(0.8)
                        ),
                        delegate: SliverChildBuilderDelegate(
                          (ctx, i) {
                            final a = _actors[i];
                            return GestureDetector(
                              onTap: () => Navigator.of(context).push(
                                MaterialPageRoute(
                                  builder: (_) => ActorDetailPage(
                                    actorId: a.id,
                                    actorName: a.name,
                                    onPortraitChanged: (url) => _replaceAvatar(a.id, url),
                                  ),
                                ),
                              ),
                              child: Container(
                                decoration: BoxDecoration(
                                  color: pal.card,
                                  borderRadius: BorderRadius.circular(AveraTokens.rImg),
                                ),
                                clipBehavior: Clip.antiAlias,
                                child: Stack(
                                  fit: StackFit.expand,
                                  children: [
                                    a.image.isNotEmpty
                                        ? AveraCachedImage(url: app.api.resolveUrl(a.image))
                                        : Container(
                                            color: pal.cardHi,
                                            alignment: Alignment.center,
                                            child: Text(
                                              a.name.isNotEmpty ? a.name.substring(0, 1) : '?',
                                              style: const TextStyle(
                                                fontSize: 30,
                                                color: AveraTokens.textFaint,
                                              ),
                                            ),
                                          ),
                                    // Bottom 74vp obsidian gradient overlay (1:1 ActorsTab.ets:458-464)
                                    Positioned(
                                      left: 0,
                                      right: 0,
                                      bottom: 0,
                                      height: 74,
                                      child: Container(
                                        decoration: const BoxDecoration(
                                          gradient: LinearGradient(
                                            begin: Alignment.topCenter,
                                            end: Alignment.bottomCenter,
                                            colors: [Colors.transparent, Color(0xE60B0B0F)],
                                          ),
                                        ),
                                      ),
                                    ),
                                    if (a.favorite)
                                      const Positioned(
                                        top: 6,
                                        right: 6,
                                        child: Icon(Icons.favorite_rounded, size: 15, color: Color(0xFFFF6B93)),
                                      ),
                                    Positioned(
                                      left: 8,
                                      right: 8,
                                      bottom: 7,
                                      child: Column(
                                        crossAxisAlignment: CrossAxisAlignment.start,
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          Text(
                                            a.name.isNotEmpty ? a.name : '未命名',
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: const TextStyle(
                                              fontSize: 12,
                                              fontWeight: FontWeight.w500,
                                              color: AveraTokens.textPrimary,
                                            ),
                                          ),
                                          const SizedBox(height: 2),
                                          Text(
                                            '${a.count} 部',
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: const TextStyle(
                                              fontSize: 10,
                                              color: Color(0xFFC9C9D2),
                                              fontFeatures: [FontFeature.tabularFigures()],
                                            ),
                                          ),
                                        ],
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            );
                          },
                          childCount: _actors.length,
                        ),
                      ),
                    ),
                ],
              ),
            ),

            // Single-row floating 46px Glass Header (1:1 ActorsTab.ets:516-582):
            // `演员` GlassBox + morphing GlassSearchBar + independent `排序` / `筛选` pills + TransferTrayButton
            Positioned(
              top: top + 4,
              left: headerPad,
              right: headerPad,
              height: 46,
              child: Row(
                children: [
                  GlassBox(
                    height: 46,
                    radius: 23,
                    padH: narrowHeader ? 9 : (tightHeader ? 12 : 14),
                    child: PageTitle(text: '演员', fs: narrowHeader ? 17 : (tightHeader ? 19 : 20)),
                  ),
                  SizedBox(width: headerGap),
                  Expanded(
                    child: GlassSearchBar(
                      placeholder: '搜索演员',
                      boxH: narrowHeader ? 40 : 42,
                      radius: narrowHeader ? 20 : 21,
                      iconSize: 18,
                      onCommit: (kw) {
                        if (kw == _search) return;
                        setState(() => _search = kw);
                        _load();
                      },
                    ),
                  ),
                  SizedBox(width: headerGap),
                  GlassCapsule(
                    label: sortLabel,
                    fontSize: 12,
                    padH: narrowHeader ? 6 : (tightHeader ? 8 : 9),
                    padV: 8,
                    radius: 12,
                    maxWidth: narrowHeader ? 52 : (tightHeader ? 74 : 84),
                    onTap: () => showAveraSortSheet(
                      context,
                      options: _actorSorts,
                      current: _sort,
                      order: _order,
                      onChanged: (k, o) {
                        setState(() {
                          _sort = k;
                          _order = o;
                        });
                        _load();
                      },
                    ),
                  ),
                  SizedBox(width: headerGap),
                  GlassCapsule(
                    label: '筛选',
                    active: filterCount > 0,
                    badgeCount: filterCount,
                    fontSize: 12,
                    padH: narrowHeader ? 6 : (tightHeader ? 8 : 9),
                    padV: 8,
                    radius: 12,
                    maxWidth: narrowHeader
                        ? (filterCount > 0 ? 58 : 44)
                        : (tightHeader ? (filterCount > 0 ? 64 : 50) : null),
                    onTap: () => showAveraFilterSheet(
                      context,
                      title: '演员筛选',
                      onReset: () {
                        setState(() {
                          _gender = '';
                          _onlyFav = false;
                        });
                        Navigator.of(context).pop();
                        _load();
                      },
                      contentBuilder: (ctx) => StatefulBuilder(
                        builder: (ctx, setModal) => Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            ChipGroup(
                              title: '性别',
                              options: const [
                                ChipOption('', '全部'),
                                ChipOption('female', '女性'),
                                ChipOption('male', '男性'),
                              ],
                              current: _gender,
                              onPick: (k) {
                                setModal(() => _gender = k);
                                setState(() {});
                                _load();
                              },
                            ),
                            const SizedBox(height: 14),
                            ChipGroup(
                              title: '收藏状态',
                              options: const [
                                ChipOption('', '全部'),
                                ChipOption('1', '仅看已收藏'),
                              ],
                              current: _onlyFav ? '1' : '',
                              onPick: (k) {
                                setModal(() => _onlyFav = k == '1');
                                setState(() {});
                                _load();
                              },
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                  SizedBox(width: headerGap),
                  const TransferTrayButton(),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

enum _LivePortraitTaskState {
  idle,
  pending,
  running,
  paused,
  stopped,
  changed,
  miss,
  error,
  full,
  ready;

  bool get isActive => this == pending || this == running;
  bool get needsDetailSync => this == ready || this == changed;
  bool get canPause => this == pending || this == running;
  bool get canResume => this == paused;
  bool get canStop => this == pending || this == running || this == paused;
  bool get canRetry =>
      this == stopped || this == miss || this == error || this == full;

  static _LivePortraitTaskState? tryParse(dynamic raw) {
    if (raw is! String) return null;
    switch (raw.trim().toLowerCase()) {
      case 'idle':
        return _LivePortraitTaskState.idle;
      case 'pending':
        return _LivePortraitTaskState.pending;
      case 'running':
        return _LivePortraitTaskState.running;
      case 'paused':
        return _LivePortraitTaskState.paused;
      case 'stopped':
        return _LivePortraitTaskState.stopped;
      case 'changed':
        return _LivePortraitTaskState.changed;
      case 'miss':
        return _LivePortraitTaskState.miss;
      case 'error':
        return _LivePortraitTaskState.error;
      case 'full':
        return _LivePortraitTaskState.full;
      case 'ready':
        return _LivePortraitTaskState.ready;
      default:
        return null;
    }
  }
}

class _LivePortraitTaskStatus {
  const _LivePortraitTaskStatus({
    required this.ok,
    required this.state,
    required this.message,
    this.actorId,
    this.updated,
    this.auto,
    this.checked,
    this.frames,
  });

  final bool ok;
  final _LivePortraitTaskState state;
  final String message;
  final int? actorId;
  final double? updated;
  final bool? auto;
  final int? checked;
  final int? frames;

  static int? _asInt(dynamic raw) {
    if (raw is int) return raw;
    if (raw is num) return raw.toInt();
    if (raw is String) return int.tryParse(raw.trim());
    return null;
  }

  static double? _asDouble(dynamic raw) {
    if (raw is double) return raw;
    if (raw is num) return raw.toDouble();
    if (raw is String) return double.tryParse(raw.trim());
    return null;
  }

  static _LivePortraitTaskStatus? tryFromJson(Map<String, dynamic> raw) {
    final parsedState = _LivePortraitTaskState.tryParse(raw['state']);
    if (parsedState == null) return null;
    final msg = raw['message'] is String ? (raw['message'] as String).trim() : '';
    return _LivePortraitTaskStatus(
      ok: raw['ok'] == true,
      state: parsedState,
      message: msg,
      actorId: _asInt(raw['actor_id']),
      updated: _asDouble(raw['updated']),
      auto: raw['auto'] is bool ? raw['auto'] as bool : null,
      checked: _asInt(raw['checked']),
      frames: _asInt(raw['frames']),
    );
  }
}

class _WorksPageResult {
  const _WorksPageResult({
    required this.items,
    required this.total,
    required this.ok,
  });

  final List<MediaItem> items;
  final int total;
  final bool ok;
}

/// Living Actor Universe Detail Page (生涯曲线 / 人设衣橱 / 反差 3D 翻卡盲盒 / 写真画廊 / 共演).
class ActorDetailPage extends StatefulWidget {
  const ActorDetailPage({super.key, required this.actorId, required this.actorName, this.onPortraitChanged});
  final ValueChanged<String>? onPortraitChanged;
  final int actorId;
  final String actorName;

  @override
  State<ActorDetailPage> createState() => _ActorDetailPageState();
}

class _ActorDetailPageState extends State<ActorDetailPage> with WidgetsBindingObserver {
  static const Duration _livePortraitPollInterval = Duration(seconds: 3);
  static const int _worksPageSize = 30;

  final ScrollController _scrollCtrl = ScrollController();
  Map<String, dynamic> _detail = const {};
  Map<String, dynamic> _universe = const {};
  List<MediaItem> _works = const [];
  int? _worksTotal;
  int _worksOffset = 0;
  bool _worksHasMore = false;
  bool _worksLoadingMore = false;
  bool _worksInitialFailed = false;
  String _worksError = '';
  List<ContrastPair> _blindbox = const [];
  List<String> _gallery = const [];
  List<ActorStill> _stills = const [];
  List<String> _stillUrls = const [];
  List<double> _stillRatios = const [];
  List<String> _stillLiveUrls = const [];
  List<String> _workKeys = const [];
  bool get _showGallery => _detail.isNotEmpty && !const {'male', 'm', '男'}.contains(
      '${_detail['gender'] ?? ''}'.trim().toLowerCase());
  bool _fav = false;
  bool _loading = true;
  bool _livePortraitEnabled = false;
  String _failedLivePortraitUrl = '';
  _LivePortraitTaskStatus? _livePortraitTask;
  String _livePortraitError = '';
  bool _taskFetchInFlight = false;
  bool _taskActionInFlight = false;
  bool _detailSyncInFlight = false;
  bool _pendingUserGeneration = false;
  bool _pendingUserRegenerate = false;
  bool _livePortraitReadyJustFinished = false;
  String _lastSyncedTaskKey = '';
  Timer? _livePortraitPollTimer;
  bool _appVisible = true;
  bool _routeCurrent = true;
  bool _liveSheetOpen = false;
  String? _sessionKey;
  int _loadSeq = 0;
  int _worksReqSeq = 0;
  int _livePortraitSeq = 0;
  int _livePortraitActionSeq = 0;
  int _taskFetchToken = 0;
  int _detailSyncToken = 0;
  final ValueNotifier<int> _liveSheetTick = ValueNotifier<int>(0);

  bool get _isPageVisible => mounted && _appVisible && (_routeCurrent || _liveSheetOpen);

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _scrollCtrl.addListener(_onScroll);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final nextVisible = state == AppLifecycleState.resumed;
    if (nextVisible == _appVisible) return;
    _appVisible = nextVisible;
    _syncLivePortraitPollingVisibility(resumed: nextVisible);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextKey = app.isLoggedIn ? app.api.sessionKey : '';
    final nextRouteCurrent = ModalRoute.of(context)?.isCurrent ?? true;
    final routeVisibilityChanged = nextRouteCurrent != _routeCurrent;
    _routeCurrent = nextRouteCurrent;

    if (nextKey != _sessionKey) {
      _sessionKey = nextKey;
      _loadSeq++;
      _worksReqSeq++;
      _livePortraitSeq++;
      _livePortraitActionSeq++;
      _taskFetchToken++;
      _detailSyncToken++;
      _clearData();
      if (nextKey.isEmpty) {
        _loading = false;
        return;
      }
      _loading = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || _sessionKey != nextKey) return;
        _load();
      });
      return;
    }

    if (routeVisibilityChanged) {
      _syncLivePortraitPollingVisibility();
    }
  }

  @override
  void didUpdateWidget(covariant ActorDetailPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.actorId != widget.actorId || oldWidget.actorName != widget.actorName) {
      _loadSeq++;
      _worksReqSeq++;
      _livePortraitSeq++;
      _livePortraitActionSeq++;
      _taskFetchToken++;
      _detailSyncToken++;
      _clearData();
      _loading = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    }
  }

  @override
  void dispose() {
    _stopLivePortraitPollTimer();
    _scrollCtrl.removeListener(_onScroll);
    _scrollCtrl.dispose();
    WidgetsBinding.instance.removeObserver(this);
    _liveSheetTick.dispose();
    _loadSeq++;
    _worksReqSeq++;
    _livePortraitSeq++;
    _livePortraitActionSeq++;
    _taskFetchToken++;
    _detailSyncToken++;
    super.dispose();
  }

  void _clearData() {
    _stopLivePortraitPollTimer();
    _detail = const {};
    _universe = const {};
    _works = const [];
    _worksTotal = null;
    _worksOffset = 0;
    _worksHasMore = false;
    _worksLoadingMore = false;
    _worksInitialFailed = false;
    _worksError = '';
    _blindbox = const [];
    _gallery = const [];
    _syncStillView(const []);
    _fav = false;
    _livePortraitEnabled = false;
    _failedLivePortraitUrl = '';
    _livePortraitTask = null;
    _livePortraitError = '';
    _taskFetchInFlight = false;
    _taskActionInFlight = false;
    _detailSyncInFlight = false;
    _pendingUserGeneration = false;
    _pendingUserRegenerate = false;
    _livePortraitReadyJustFinished = false;
    _lastSyncedTaskKey = '';
    _bumpLiveSheet();
  }

  void _syncStillView(List<ActorStill> list) {
    _stills = list;
    _stillUrls = list.map((e) => e.url).toList(growable: false);
    _stillRatios = list.map((e) => e.ratio).toList(growable: false);
    _stillLiveUrls = list
        .map((e) => pickStillLiveUrl(e.liveCoverWide, e.liveCover))
        .toList(growable: false);
    _workKeys = list.map((e) => e.workKey).toList(growable: false);
  }

  void _removeStill(String badUrl) {
    final target = badUrl.trim();
    if (target.isEmpty) return;
    final next = _stills.where((s) => s.url != target).toList(growable: false);
    if (next.length == _stills.length) return;
    setState(() => _syncStillView(next));
  }

  void _removeBlindboxPair(ContrastPair bad) {
    final next = _blindbox
        .where(
          (p) =>
              !(p.id == bad.id &&
                  p.canonicalKey == bad.canonicalKey &&
                  p.frontUrl == bad.frontUrl &&
                  p.backUrl == bad.backUrl),
        )
        .toList(growable: false);
    if (next.length == _blindbox.length) return;
    setState(() => _blindbox = next);
  }

  Map<String, String>? _worksQuery({int offset = 0}) {
    final name = widget.actorName.trim();
    final Map<String, String> query;
    if (widget.actorId > 0) {
      query = {'actor_id': '${widget.actorId}'};
    } else if (name.isNotEmpty) {
      query = {'actor': name};
    } else {
      return null;
    }
    query['limit'] = '$_worksPageSize';
    if (offset > 0) {
      query['offset'] = '$offset';
    }
    return query;
  }

  static List<MediaItem> _mergeUniqueWorks(
    List<MediaItem> existing,
    List<MediaItem> incoming,
  ) {
    final seenIds = <int>{};
    final seenKeys = <String>{};
    final out = <MediaItem>[];
    void addAll(List<MediaItem> list) {
      for (final item in list) {
        final hasId = item.id > 0;
        final ck = item.canonicalKey.trim();
        if (hasId && seenIds.contains(item.id)) continue;
        if (ck.isNotEmpty && seenKeys.contains(ck)) continue;
        if (hasId) seenIds.add(item.id);
        if (ck.isNotEmpty) seenKeys.add(ck);
        out.add(item);
      }
    }

    addAll(existing);
    addAll(incoming);
    return out;
  }

  Future<_WorksPageResult> _fetchWorksPage(
    AveraApiClient api, {
    required int offset,
  }) async {
    final query = _worksQuery(offset: offset);
    if (query == null) {
      return const _WorksPageResult(items: <MediaItem>[], total: 0, ok: true);
    }
    try {
      final res = await api.listCatalogItems(query);
      return _WorksPageResult(items: res.items, total: res.total, ok: true);
    } catch (_) {
      return const _WorksPageResult(items: <MediaItem>[], total: 0, ok: false);
    }
  }

  void _onScroll() {
    if (!_scrollCtrl.hasClients ||
        _loading ||
        _worksLoadingMore ||
        !_worksHasMore ||
        _worksError.isNotEmpty) {
      return;
    }
    final pos = _scrollCtrl.position;
    if (pos.maxScrollExtent - pos.pixels <= 320) {
      _loadMoreWorks();
    }
  }

  Future<void> _loadMoreWorks({bool reset = false, bool fromUser = false}) async {
    if (_loading || _worksLoadingMore) return;
    if (!reset) {
      if (!_worksHasMore) return;
      if (!fromUser && _worksError.isNotEmpty) return;
    }
    final app = AveraAppScope.of(context);
    final sessionKey = app.isLoggedIn ? app.api.sessionKey : '';
    if (sessionKey.isEmpty) return;
    final reqOffset = reset ? 0 : _worksOffset;
    if (_worksQuery(offset: reqOffset) == null) return;

    final reqSeq = ++_worksReqSeq;
    final loadSeq = _loadSeq;
    final targetActorId = widget.actorId;
    final targetActorName = widget.actorName;

    setState(() {
      _worksLoadingMore = true;
      _worksError = '';
    });

    final res = await _fetchWorksPage(app.api, offset: reqOffset);
    if (!mounted ||
        reqSeq != _worksReqSeq ||
        loadSeq != _loadSeq ||
        targetActorId != widget.actorId ||
        targetActorName != widget.actorName ||
        !app.isLoggedIn ||
        app.api.sessionKey != sessionKey) {
      return;
    }

    if (!res.ok) {
      setState(() {
        _worksLoadingMore = false;
        if (reset) {
          _worksInitialFailed = true;
          _worksError = '作品列表加载失败，请重试';
        } else {
          _worksError = '加载更多失败，请重试';
        }
      });
      return;
    }

    final base = reset ? const <MediaItem>[] : _works;
    final merged = _mergeUniqueWorks(base, res.items);
    final nextOffset = reqOffset + res.items.length;
    final effectiveTotal = res.total > merged.length ? res.total : merged.length;
    setState(() {
      _works = merged;
      _worksTotal = effectiveTotal;
      _worksOffset = nextOffset;
      _worksHasMore = res.items.isNotEmpty && nextOffset < effectiveTotal;
      _worksInitialFailed = false;
      _worksLoadingMore = false;
      _worksError = '';
    });
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    final sessionKey = app.isLoggedIn ? app.api.sessionKey : '';
    if (sessionKey.isEmpty) {
      if (mounted) {
        setState(() {
          _clearData();
          _loading = false;
        });
      }
      return;
    }
    final seq = ++_loadSeq;
    _worksReqSeq++;
    setState(() {
      _loading = true;
      _worksLoadingMore = false;
      _worksInitialFailed = false;
      _worksError = '';
    });
    try {
      final actor = widget.actorId > 0
          ? app.api.getJson('/api/v1/actors/${widget.actorId}').catchError((_) => <String, dynamic>{})
          : Future<Map<String, dynamic>>.value(const <String, dynamic>{});
      final results = await Future.wait<dynamic>([
        actor,
        widget.actorName.isNotEmpty
            ? app.api
                .getJson('/api/v1/actors/${Uri.encodeComponent(widget.actorName)}/universe')
                .catchError((_) => <String, dynamic>{})
            : Future<Map<String, dynamic>>.value(const <String, dynamic>{}),
        _fetchWorksPage(app.api, offset: 0),
        actor.then((data) {
          final gender = '${data['gender'] ?? ''}'.trim().toLowerCase();
          if (widget.actorName.isEmpty || const {'male', 'm', '男'}.contains(gender) ||
              !mounted || seq != _loadSeq || app.api.sessionKey != sessionKey) {
            return <ContrastPair>[];
          }
          return app.api.getContrastBlindbox(limit: 12, actor: widget.actorName)
              .catchError((_) => <ContrastPair>[]);
        }),
        widget.actorId > 0
            ? app.api
                .getJson('/api/v1/actors/${widget.actorId}/stills', query: {'limit': '12'})
                .catchError((_) => <String, dynamic>{})
            : Future<Map<String, dynamic>>.value(const <String, dynamic>{}),
      ]);
      if (!mounted || seq != _loadSeq || !app.isLoggedIn || app.api.sessionKey != sessionKey) {
        return;
      }
      final det = _asMap(results[0]);
      final uni = _asMap(results[1]);
      final worksRes = results[2] is _WorksPageResult
          ? results[2] as _WorksPageResult
          : const _WorksPageResult(items: <MediaItem>[], total: 0, ok: false);
      final works = worksRes.ok
          ? _mergeUniqueWorks(const <MediaItem>[], worksRes.items)
          : const <MediaItem>[];
      final worksTotal = worksRes.ok
          ? (worksRes.total > works.length ? worksRes.total : works.length)
          : null;
      final worksOffset = worksRes.ok ? worksRes.items.length : 0;
      final worksHasMore = worksRes.ok &&
          worksRes.items.isNotEmpty &&
          worksTotal != null &&
          worksOffset < worksTotal;
      final rawBlindbox =
          results[3] is List<ContrastPair> ? results[3] as List<ContrastPair> : const <ContrastPair>[];
      final blindbox = rawBlindbox
          .where((p) => p.frontUrl.isNotEmpty && p.backUrl.isNotEmpty)
          .toList(growable: false);
      final stMap = _asMap(results[4]);
      final stills = _asMapList(stMap['items'])
          .map(ActorStill.tryFromJson)
          .whereType<ActorStill>()
          .toList(growable: false);
      final gallery = _asUrlList(det['photos'] ?? det['gallery'] ?? det['avatars']);
      final isInitialTaskCheck = _livePortraitTask == null;
      final canGen = det['can_generate_live_portrait'] == true;
      if (!canGen) {
        _stopLivePortraitPollTimer();
      }
      setState(() {
        _detail = det;
        _universe = uni;
        _works = works;
        _worksTotal = worksTotal;
        _worksOffset = worksOffset;
        _worksHasMore = worksHasMore;
        _worksInitialFailed = !worksRes.ok;
        _worksLoadingMore = false;
        _worksError = worksRes.ok ? '' : '作品列表加载失败，请重试';
        _blindbox = blindbox;
        _fav = det['is_favorite'] == true || det['favorite'] == true;
        _gallery = gallery;
        _syncStillView(stills);
        if (!canGen) {
          _livePortraitTask = null;
          _livePortraitError = '';
          _pendingUserGeneration = false;
          _pendingUserRegenerate = false;
          _livePortraitReadyJustFinished = false;
        }
        _loading = false;
      });
      _bumpLiveSheet();
      if (widget.actorId > 0 && canGen) {
        _fetchLivePortraitTask(initial: isInitialTaskCheck);
      }
    } catch (_) {
      if (mounted && seq == _loadSeq) {
        setState(() {
          _loading = false;
          _worksLoadingMore = false;
          if (_worksTotal == null) {
            _worksInitialFailed = true;
            _worksError = '作品列表加载失败，请重试';
          }
        });
      }
    }
  }

  Future<void> _toggleFav() async {
    final app = AveraAppScope.of(context);
    final sessionKey = app.isLoggedIn ? app.api.sessionKey : '';
    if (sessionKey.isEmpty) return;
    final want = !_fav;
    setState(() => _fav = want);
    try {
      await app.api.postJson('/api/v1/actors/${widget.actorId}/favorite', body: {'favorite': want});
    } catch (_) {
      if (mounted && app.isLoggedIn && app.api.sessionKey == sessionKey) {
        setState(() => _fav = !want);
      }
    }
  }

  Future<void> _uploadGalleryPhoto() async {
    final app = AveraAppScope.of(context);
    final sessionKey = app.isLoggedIn ? app.api.sessionKey : '';
    if (sessionKey.isEmpty) return;
    final id = widget.actorId;
    bool current() => mounted && app.isLoggedIn && app.api.sessionKey == sessionKey && id == widget.actorId;
    try {
      final file = await ImagePicker().pickImage(source: ImageSource.gallery, imageQuality: 90);
      if (file == null || !current()) return;
      final bytes = await file.readAsBytes();
      if (!current()) return;
      final ext = file.path.toLowerCase().endsWith('.png') ? 'png' : 'jpg';
      await app.api.postJson(
        '/api/v1/actors/$id/gallery/upload',
        body: {'data': base64Encode(bytes), 'ext': ext},
      );
      if (!mounted || !current()) return;
      _load();
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('已上传写真到演员画廊')));
    } catch (_) {
      if (!mounted || !current()) return;
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('未能添加写真，请检查图片和相册权限后再试。'),
      ));
    }
  }

  String _pickNonEmpty(dynamic first, [dynamic second]) {
    if (first is String && first.trim().isNotEmpty) return first.trim();
    if (second is String && second.trim().isNotEmpty) return second.trim();
    return '';
  }

  String _avatarRaw() => _pickNonEmpty(_detail['avatar'], _detail['image']);

  String _livePortraitRaw() => _pickNonEmpty(_detail['live_portrait']);

  bool _canGenerateLivePortrait() => _detail['can_generate_live_portrait'] == true;

  bool _isReduceMotion(BuildContext context) =>
      MediaQuery.maybeDisableAnimationsOf(context) ??
      WidgetsBinding.instance.platformDispatcher.accessibilityFeatures.disableAnimations;

  void _showMessage(String message) {
    if (!mounted || message.trim().isEmpty) return;
    final messenger = ScaffoldMessenger.maybeOf(context);
    if (messenger == null) return;
    messenger.hideCurrentSnackBar();
    messenger.showSnackBar(SnackBar(content: Text(message.trim())));
  }

  void _toggleLivePortraitMode(BuildContext context) {
    final app = AveraAppScope.of(context);
    final liveRaw = _livePortraitRaw();
    if (liveRaw.isEmpty) return;
    final resolvedLive = app.api.resolveUrl(liveRaw);
    final reduceMotion = _isReduceMotion(context);
    final showingLive = _livePortraitEnabled &&
        !reduceMotion &&
        _failedLivePortraitUrl != resolvedLive;
    if (showingLive) {
      setState(() => _livePortraitEnabled = false);
      return;
    }
    if (reduceMotion) {
      _showMessage('系统已开启减弱动态，当前保持静态显示');
      return;
    }
    setState(() {
      _failedLivePortraitUrl = '';
      _livePortraitEnabled = true;
    });
  }

  void _bumpLiveSheet() {
    if (mounted) _liveSheetTick.value++;
  }

  void _stopLivePortraitPollTimer() {
    _livePortraitPollTimer?.cancel();
    _livePortraitPollTimer = null;
  }

  void _scheduleLivePortraitPoll() {
    _stopLivePortraitPollTimer();
    if (!_isPageVisible ||
        !_canGenerateLivePortrait() ||
        _livePortraitTask?.state.isActive != true ||
        _livePortraitError.isNotEmpty) {
      return;
    }
    final scheduledSeq = _livePortraitSeq;
    final scheduledActionSeq = _livePortraitActionSeq;
    _livePortraitPollTimer = Timer(_livePortraitPollInterval, () {
      _livePortraitPollTimer = null;
      if (!mounted ||
          scheduledSeq != _livePortraitSeq ||
          scheduledActionSeq != _livePortraitActionSeq ||
          !_isPageVisible ||
          !_canGenerateLivePortrait() ||
          _livePortraitTask?.state.isActive != true ||
          _livePortraitError.isNotEmpty) {
        return;
      }
      _fetchLivePortraitTask();
    });
  }

  void _syncLivePortraitPollingVisibility({bool resumed = false}) {
    if (!_isPageVisible) {
      _stopLivePortraitPollTimer();
      return;
    }
    if (_taskFetchInFlight || _taskActionInFlight || _livePortraitPollTimer != null ||
        _livePortraitTask?.state.isActive != true || _livePortraitError.isNotEmpty) {
      return;
    }
    // Dismissing the action sheet briefly covers and uncovers this route.
    // Only a real app resume needs an immediate read after a successful POST.
    if (resumed) {
      _fetchLivePortraitTask();
    } else {
      _scheduleLivePortraitPoll();
    }
  }

  String _livePortraitFallbackMessage(_LivePortraitTaskStatus status, bool hasLivePortrait) {
    if (status.state == _LivePortraitTaskState.ready && !hasLivePortrait) {
      return '任务已结束，但暂未获取到可用动态肖像，可稍后重试。';
    }
    switch (status.state) {
      case _LivePortraitTaskState.idle:
        return '';
      case _LivePortraitTaskState.pending:
        return '已加入后台制作队列，离开页面也会继续';
      case _LivePortraitTaskState.running:
        if ((status.checked ?? 0) > 0 || (status.frames ?? 0) > 0) {
          final parts = <String>[];
          if ((status.checked ?? 0) > 0) parts.add('已检查 ${status.checked} 部');
          if ((status.frames ?? 0) > 0) parts.add('已采样 ${status.frames} 帧');
          return '正在后台制作动态肖像（${parts.join('，')}）';
        }
        return '正在后台筛选本地作品制作动态肖像，离开页面也会继续';
      case _LivePortraitTaskState.paused:
        return '动态肖像任务已暂停，可随时继续或停止';
      case _LivePortraitTaskState.stopped:
        return '动态肖像任务已停止，可随时重试';
      case _LivePortraitTaskState.changed:
        return '制作期间已手动更换肖像，已保留当前选择';
      case _LivePortraitTaskState.miss:
        return '已遍历本地作品暂未命中合适片段，可稍后重试';
      case _LivePortraitTaskState.error:
        return '动态肖像制作未能完成，已保留原有头像，可稍后重试';
      case _LivePortraitTaskState.full:
        return '当前后台制作队列已满，请稍后重试';
      case _LivePortraitTaskState.ready:
        return '动态肖像已就绪';
    }
  }

  String _livePortraitStatusText(bool hasLivePortrait) {
    final status = _livePortraitTask;
    if (status == null) return '';
    if (status.state == _LivePortraitTaskState.ready && !hasLivePortrait) {
      return _livePortraitFallbackMessage(status, hasLivePortrait);
    }
    if (status.message.isNotEmpty) return status.message;
    return _livePortraitFallbackMessage(status, hasLivePortrait);
  }

  bool _shouldShowLivePortraitInline(bool hasLivePortrait) {
    if (_livePortraitError.isNotEmpty) return true;
    final status = _livePortraitTask;
    if (status == null) return false;
    switch (status.state) {
      case _LivePortraitTaskState.idle:
        return false;
      case _LivePortraitTaskState.ready:
        return _livePortraitReadyJustFinished ||
            status.auto != true ||
            !hasLivePortrait;
      case _LivePortraitTaskState.pending:
      case _LivePortraitTaskState.running:
      case _LivePortraitTaskState.paused:
      case _LivePortraitTaskState.stopped:
      case _LivePortraitTaskState.changed:
      case _LivePortraitTaskState.miss:
      case _LivePortraitTaskState.error:
      case _LivePortraitTaskState.full:
        return true;
    }
  }

  IconData _livePortraitStateIcon(_LivePortraitTaskState? state) {
    switch (state) {
      case _LivePortraitTaskState.pending:
      case _LivePortraitTaskState.running:
        return Icons.hourglass_top_rounded;
      case _LivePortraitTaskState.paused:
        return Icons.pause_circle_outline_rounded;
      case _LivePortraitTaskState.stopped:
        return Icons.stop_circle_outlined;
      case _LivePortraitTaskState.changed:
        return Icons.check_circle_outline_rounded;
      case _LivePortraitTaskState.ready:
        return Icons.auto_awesome_rounded;
      case _LivePortraitTaskState.miss:
      case _LivePortraitTaskState.error:
      case _LivePortraitTaskState.full:
        return Icons.info_outline_rounded;
      case _LivePortraitTaskState.idle:
      case null:
        return Icons.info_outline_rounded;
    }
  }

  String _livePortraitCapsuleLabel(bool showingLivePortrait) {
    if (_taskActionInFlight) return '生成中…';
    final state = _livePortraitTask?.state;
    if (state == _LivePortraitTaskState.pending) return '排队中…';
    if (state == _LivePortraitTaskState.running) return '制作中…';
    if (state == _LivePortraitTaskState.paused) return '已暂停';
    return showingLivePortrait ? '动态中' : '动态肖像';
  }

  IconData _livePortraitCapsuleIcon(bool showingLivePortrait) {
    final state = _livePortraitTask?.state;
    if (state == _LivePortraitTaskState.pending ||
        state == _LivePortraitTaskState.running) {
      return Icons.hourglass_top_rounded;
    }
    if (state == _LivePortraitTaskState.paused) {
      return Icons.pause_circle_outline_rounded;
    }
    return showingLivePortrait
        ? Icons.motion_photos_on_rounded
        : Icons.auto_awesome_outlined;
  }

  Future<void> _syncPortraitDetail(
    AveraApiClient api,
    int targetActorId,
    String sessionKey,
    int seq,
    _LivePortraitTaskStatus status, {
    required String syncKey,
    required bool activateLive,
    required bool regenerate,
  }) async {
    if (_detailSyncInFlight) return;
    final token = ++_detailSyncToken;
    _detailSyncInFlight = true;
    bool isCurrent() {
      if (!mounted || seq != _livePortraitSeq || targetActorId != widget.actorId) {
        return false;
      }
      final app = AveraAppScope.of(context);
      return app.isLoggedIn && app.api.sessionKey == sessionKey;
    }

    try {
      final det = _asMap(await api.getJson('/api/v1/actors/$targetActorId'));
      if (!isCurrent()) return;
      if (det.isEmpty) {
        setState(() {
          _livePortraitError = activateLive
              ? '动态肖像已完成，但暂时未能刷新详情，请稍后重新查询。'
              : '肖像状态已更新，但暂时未能刷新详情，请稍后重新查询。';
        });
        _bumpLiveSheet();
        return;
      }
      final freshLive = _pickNonEmpty(det['live_portrait']);
      final freshAvatar = _pickNonEmpty(det['avatar'], det['image']);
      final prevLive = _livePortraitRaw();
      final prevAvatar = _avatarRaw();
      final nextDetail = Map<String, dynamic>.from(_detail);
      var avatarUpdated = false;
      if (freshLive != prevLive) {
        nextDetail['live_portrait'] = freshLive;
      }
      if (freshAvatar.isNotEmpty && freshAvatar != freshLive && freshAvatar != prevAvatar) {
        nextDetail['avatar'] = freshAvatar;
        avatarUpdated = true;
      }
      if (det['can_generate_live_portrait'] is bool) {
        nextDetail['can_generate_live_portrait'] = det['can_generate_live_portrait'];
      }
      final canStillGen = nextDetail['can_generate_live_portrait'] == true;
      if (!canStillGen) {
        _stopLivePortraitPollTimer();
      }
      if (status.state != _LivePortraitTaskState.ready || freshLive.isNotEmpty) {
        _lastSyncedTaskKey = syncKey;
      }

      if (status.state == _LivePortraitTaskState.ready) {
        if (freshLive.isEmpty) {
          setState(() {
            _detail = nextDetail;
            _livePortraitEnabled = false;
            _livePortraitReadyJustFinished = false;
            if (activateLive) {
              _livePortraitError = '任务已结束，但暂未获取到新的动态肖像，可稍后重试。';
            }
          });
          if (avatarUpdated) widget.onPortraitChanged?.call(freshAvatar);
          _bumpLiveSheet();
          return;
        }
        setState(() {
          _detail = nextDetail;
          _livePortraitError = '';
          if (freshLive != prevLive || activateLive) {
            _failedLivePortraitUrl = '';
          }
          if (activateLive) {
            _livePortraitEnabled = true;
            _livePortraitReadyJustFinished = true;
          }
        });
        if (avatarUpdated) widget.onPortraitChanged?.call(freshAvatar);
        _bumpLiveSheet();
        if (mounted && activateLive) {
          final reduceMotion = _isReduceMotion(context);
          if (reduceMotion) {
            _showMessage(
              regenerate
                  ? '已换一帧（减弱动态已开启，保持静态显示）'
                  : '动态肖像已生成（减弱动态已开启，保持静态显示）',
            );
          } else {
            _showMessage(regenerate ? '已换取新的动态肖像片段' : '动态肖像已生成');
          }
        }
        return;
      }

      // state == changed
      setState(() {
        _detail = nextDetail;
        _livePortraitError = '';
        if (freshLive.isEmpty) {
          _livePortraitEnabled = false;
          _failedLivePortraitUrl = '';
        } else if (freshLive != prevLive) {
          _failedLivePortraitUrl = '';
        }
      });
      if (avatarUpdated) widget.onPortraitChanged?.call(freshAvatar);
      _bumpLiveSheet();
    } catch (_) {
      if (!isCurrent()) return;
      setState(() {
        _livePortraitError = activateLive
            ? '动态肖像已完成，但暂时未能刷新详情，请稍后重新查询。'
            : '肖像状态已更新，但暂时未能刷新详情，请稍后重新查询。';
      });
      _bumpLiveSheet();
    } finally {
      if (_detailSyncToken == token) {
        _detailSyncInFlight = false;
      }
    }
  }

  void _applyLivePortraitTaskStatus(
    AveraApiClient api,
    int targetActorId,
    String sessionKey,
    int seq,
    _LivePortraitTaskStatus status, {
    required bool initial,
  }) {
    final hasLive = _livePortraitRaw().isNotEmpty;
    final fallbackErr =
        (!status.ok && status.state == _LivePortraitTaskState.idle && status.message.isEmpty)
            ? '当前请求未能生效，请稍后重试。'
            : '';

    if (status.state.isActive) {
      setState(() {
        _livePortraitTask = status;
        _livePortraitError = '';
        _livePortraitReadyJustFinished = false;
      });
      _bumpLiveSheet();
      _scheduleLivePortraitPoll();
      return;
    }

    _stopLivePortraitPollTimer();

    if (status.state.needsDetailSync) {
      final syncKey = '${status.state.name}:${status.updated ?? 'none'}';
      final userRequestedReady = !initial &&
          status.state == _LivePortraitTaskState.ready &&
          status.ok &&
          _pendingUserGeneration &&
          status.auto != true;
      final regenerate = _pendingUserRegenerate;
      _pendingUserGeneration = false;
      _pendingUserRegenerate = false;

      setState(() {
        _livePortraitTask = status;
        _livePortraitError = fallbackErr;
      });
      _bumpLiveSheet();

      if (initial) {
        if (status.state == _LivePortraitTaskState.ready &&
            !hasLive &&
            _lastSyncedTaskKey != syncKey) {
          _syncPortraitDetail(
            api,
            targetActorId,
            sessionKey,
            seq,
            status,
            syncKey: syncKey,
            activateLive: false,
            regenerate: false,
          );
        } else {
          _lastSyncedTaskKey = syncKey;
        }
        return;
      }

      if (syncKey != _lastSyncedTaskKey || userRequestedReady) {
        _syncPortraitDetail(
          api,
          targetActorId,
          sessionKey,
          seq,
          status,
          syncKey: syncKey,
          activateLive: userRequestedReady,
          regenerate: regenerate,
        );
      }
      return;
    }

    if (status.state != _LivePortraitTaskState.paused) {
      _pendingUserGeneration = false;
      _pendingUserRegenerate = false;
    }
    setState(() {
      _livePortraitTask = status;
      _livePortraitError = fallbackErr;
      _livePortraitReadyJustFinished = false;
    });
    _bumpLiveSheet();
  }

  Future<void> _fetchLivePortraitTask({
    bool initial = false,
    bool manual = false,
  }) async {
    final app = AveraAppScope.of(context);
    final sessionKey = app.isLoggedIn ? app.api.sessionKey : '';
    final targetActorId = widget.actorId;
    if (sessionKey.isEmpty ||
        targetActorId <= 0 ||
        !_canGenerateLivePortrait() ||
        _taskFetchInFlight ||
        _taskActionInFlight) {
      return;
    }
    if (!initial && !manual && !_isPageVisible) return;

    _stopLivePortraitPollTimer();
    final seq = _livePortraitSeq;
    final actionSeq = _livePortraitActionSeq;
    final token = ++_taskFetchToken;
    _taskFetchInFlight = true;
    if (manual) {
      setState(() => _livePortraitError = '');
      _bumpLiveSheet();
    }

    bool isCurrent() =>
        mounted &&
        seq == _livePortraitSeq &&
        actionSeq == _livePortraitActionSeq &&
        targetActorId == widget.actorId &&
        app.isLoggedIn &&
        app.api.sessionKey == sessionKey;

    try {
      final res = _asMap(
        await app.api.getJson('/api/user/actors/$targetActorId/live-portrait/task'),
      );
      if (!isCurrent() || (initial && res.isEmpty)) return;
      final parsed = _LivePortraitTaskStatus.tryFromJson(res);
      if (parsed == null) {
        setState(() {
          _livePortraitError = '暂时无法获取动态肖像进度，已保留当前资料，可重新查询。';
        });
        _bumpLiveSheet();
        return;
      }
      if (parsed.actorId != null &&
          parsed.actorId! > 0 &&
          parsed.actorId != targetActorId) {
        return;
      }
      _applyLivePortraitTaskStatus(
        app.api,
        targetActorId,
        sessionKey,
        seq,
        parsed,
        initial: initial,
      );
    } on ApiException catch (error) {
      if (!isCurrent() || (initial && error.statusCode == 404)) return;
      _stopLivePortraitPollTimer();
      setState(() {
        _livePortraitError = error.statusCode == 401 || error.statusCode == 403
            ? '当前账号暂无动态肖像任务权限，请检查登录状态和片库权限。'
            : '暂时无法获取动态肖像进度，已保留当前资料，可重新查询。';
      });
      _bumpLiveSheet();
    } on TimeoutException {
      if (!isCurrent()) return;
      _stopLivePortraitPollTimer();
      setState(() {
        _livePortraitError = '查询动态肖像状态超时，已保留当前资料，可重新查询。';
      });
      _bumpLiveSheet();
    } catch (error) {
      if (!isCurrent()) return;
      _stopLivePortraitPollTimer();
      setState(() {
        _livePortraitError = '暂时无法获取动态肖像进度，已保留当前资料，可重新查询。';
      });
      _bumpLiveSheet();
    } finally {
      if (_taskFetchToken == token) {
        _taskFetchInFlight = false;
        if (mounted && manual) {
          setState(() {});
        }
        _bumpLiveSheet();
        if (mounted &&
            _isPageVisible &&
            _canGenerateLivePortrait() &&
            _livePortraitTask?.state.isActive == true &&
            _livePortraitError.isEmpty &&
            !_taskActionInFlight &&
            _livePortraitPollTimer == null) {
          _scheduleLivePortraitPoll();
        }
      }
    }
  }

  Future<void> _startLivePortrait() => _sendLivePortraitAction(null);

  Future<void> _controlLivePortraitTask(String action) => _sendLivePortraitAction(action);

  Future<void> _sendLivePortraitAction(String? action) async {
    final app = AveraAppScope.of(context);
    final sessionKey = app.isLoggedIn ? app.api.sessionKey : '';
    final target = widget.actorId;
    if (sessionKey.isEmpty || target <= 0 || !_canGenerateLivePortrait() ||
        _taskActionInFlight || _detailSyncInFlight) {
      return;
    }

    _stopLivePortraitPollTimer();
    final seq = _livePortraitSeq;
    final actionSeq = ++_livePortraitActionSeq;
    final regenerate = _livePortraitRaw().isNotEmpty;
    final start = action == null;
    final path = '/api/user/actors/$target/live-portrait';

    bool current() => mounted && seq == _livePortraitSeq &&
        actionSeq == _livePortraitActionSeq && target == widget.actorId &&
        app.isLoggedIn && app.api.sessionKey == sessionKey;

    void showError(String message) {
      if (!current()) return;
      setState(() => _livePortraitError = message);
      _bumpLiveSheet();
    }

    setState(() {
      _taskActionInFlight = true;
      _livePortraitError = '';
    });
    _bumpLiveSheet();
    try {
      final res = _asMap(await app.api.postJson(
        start ? path : '$path/task',
        body: start
            ? {'background': true, 'regenerate': regenerate}
            : {'action': action},
      ));
      if (!current()) return;
      // Older services return the result to the same POST. Never submit twice.
      if (start && !res.containsKey('state')) {
        if (res['ok'] == true && _pickNonEmpty(res['live_portrait']).isNotEmpty) {
          res['state'] = 'ready';
        } else {
          final message = _pickNonEmpty(res['error']);
          showError(message.length <= 96 && RegExp(r'[\u4e00-\u9fff]').hasMatch(message) &&
                  !RegExp(r'[/\\<>]|https?:', caseSensitive: false).hasMatch(message)
              ? message : '暂时无法制作，原头像已保留。');
          return;
        }
      }
      final task = _LivePortraitTaskStatus.tryFromJson(res);
      if (task == null || (task.actorId != null && task.actorId != target)) {
        showError('暂时无法确认任务状态，请重新查询。');
        return;
      }
      if (start) {
        _pendingUserGeneration = task.ok && (task.state.isActive || task.state == _LivePortraitTaskState.ready);
        _pendingUserRegenerate = _pendingUserGeneration && regenerate;
      } else if (action == 'stop') {
        _pendingUserGeneration = false;
        _pendingUserRegenerate = false;
      }
      _applyLivePortraitTaskStatus(app.api, target, sessionKey, seq, task, initial: false);
    } on ApiException catch (error) {
      showError(error.statusCode == 401 || error.statusCode == 403
          ? '当前账号无法使用这些本地作品，请检查登录状态和片库权限。'
          : '暂时无法确认任务状态，请重新查询。');
    } on TimeoutException {
      showError('请求超时，请重新查询任务进度。');
    } catch (_) {
      showError('暂时无法连接，请检查网络后重新查询。');
    } finally {
      if (current()) {
        setState(() => _taskActionInFlight = false);
        _bumpLiveSheet();
      }
    }
  }

  List<Widget> _buildLivePortraitInlineActions(bool hasLivePortrait) {
    final task = _livePortraitTask;
    final state = task?.state;
    final busy = _taskActionInFlight;
    final buttons = <Widget>[];

    if (state?.canPause == true) {
      buttons.add(
        GlassCapsule(
          label: busy ? '处理中…' : '暂停',
          icon: Icons.pause_rounded,
          fontSize: 11,
          padH: 10,
          padV: 5,
          onTap: busy ? null : () => _controlLivePortraitTask('pause'),
        ),
      );
    }
    if (state?.canResume == true) {
      buttons.add(
        GlassCapsule(
          label: busy ? '处理中…' : '继续',
          icon: Icons.play_arrow_rounded,
          active: !busy,
          fontSize: 11,
          padH: 10,
          padV: 5,
          onTap: busy ? null : () => _controlLivePortraitTask('resume'),
        ),
      );
    }
    if (state?.canStop == true) {
      buttons.add(
        GlassCapsule(
          label: '停止',
          icon: Icons.stop_rounded,
          fontSize: 11,
          padH: 10,
          padV: 5,
          onTap: busy ? null : () => _controlLivePortraitTask('stop'),
        ),
      );
    }
    if (state?.canRetry == true ||
        (state == _LivePortraitTaskState.ready && !hasLivePortrait)) {
      buttons.add(
        GlassCapsule(
          label: busy ? '提交中…' : '重试',
          icon: Icons.refresh_rounded,
          active: !busy,
          fontSize: 11,
          padH: 10,
          padV: 5,
          onTap: busy ? null : _startLivePortrait,
        ),
      );
    }
    if (_livePortraitError.isNotEmpty) {
      final querying = _taskFetchInFlight;
      buttons.add(
        GlassCapsule(
          label: querying ? '查询中…' : '重新查询',
          icon: Icons.sync_rounded,
          fontSize: 11,
          padH: 10,
          padV: 5,
          onTap: (busy || querying)
              ? null
              : () => _fetchLivePortraitTask(manual: true),
        ),
      );
    }
    return buttons;
  }

  void _openLivePortraitSheet(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final openSeq = _livePortraitSeq;
    final hasLiveInit = _livePortraitRaw().isNotEmpty;
    final canGenInit = _canGenerateLivePortrait();
    if (!hasLiveInit && !canGenInit) return;

    _liveSheetOpen = true;
    showModalBottomSheet<void>(
      context: context,
      useSafeArea: true,
      isScrollControlled: true,
      backgroundColor: pal.card,
      shape: RoundedRectangleBorder(
        borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
        side: const BorderSide(color: AveraTokens.stroke, width: 0.75),
      ),
      builder: (sheetCtx) => ValueListenableBuilder<int>(
        valueListenable: _liveSheetTick,
        builder: (sheetCtx, _, _) {
          if (!mounted || openSeq != _livePortraitSeq) {
            return const SizedBox.shrink();
          }
          final liveRaw = _livePortraitRaw();
          final hasLive = liveRaw.isNotEmpty;
          final canGen = _canGenerateLivePortrait();
          final resolvedLive = hasLive ? app.api.resolveUrl(liveRaw) : '';
          final reduceMotion = _isReduceMotion(sheetCtx);
          final showingLive = hasLive &&
              _livePortraitEnabled &&
              !reduceMotion &&
              _failedLivePortraitUrl != resolvedLive;
          final task = _livePortraitTask;
          final state = task?.state;
          final statusText = canGen ? _livePortraitStatusText(hasLive) : '';
          final busy = _taskActionInFlight;
          final querying = _taskFetchInFlight;

          return SafeArea(
            top: false,
            child: SingleChildScrollView(
              padding: const EdgeInsets.fromLTRB(16, 12, 16, 16),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Center(
                    child: Container(
                      width: 36,
                      height: 4,
                      decoration: BoxDecoration(
                        color: AveraTokens.stroke,
                        borderRadius: BorderRadius.circular(2),
                      ),
                    ),
                  ),
                  const SizedBox(height: 12),
                  const Text(
                    '动态肖像',
                    style: TextStyle(
                      fontSize: 16,
                      fontWeight: FontWeight.bold,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                  if (statusText.isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Text(
                      statusText,
                      style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                    ),
                  ] else if (hasLive && reduceMotion) ...[
                    const SizedBox(height: 4),
                    const Text(
                      '系统已开启减弱动态，当前保持静态展示',
                      style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                    ),
                  ],
                  if (canGen && _livePortraitError.isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Text(
                      _livePortraitError,
                      style: const TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                    ),
                  ],
                  const SizedBox(height: 8),
                  if (hasLive)
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      leading: Icon(
                        showingLive
                            ? Icons.pause_circle_outline_rounded
                            : Icons.play_circle_outline_rounded,
                        color: pal.ink,
                      ),
                      title: Text(
                        showingLive ? '切为静态' : '显示动态',
                        style: const TextStyle(color: AveraTokens.textPrimary),
                      ),
                      subtitle: reduceMotion && !showingLive
                          ? const Text(
                              '已跟随系统减弱动态保持静态',
                              style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                            )
                          : null,
                      onTap: () {
                        Navigator.of(sheetCtx).pop();
                        if (mounted && openSeq == _livePortraitSeq) {
                          _toggleLivePortraitMode(context);
                        }
                      },
                    ),
                  if (canGen && state?.canPause == true) ...[
                    if (task?.auto == true)
                      ListTile(
                        enabled: !busy,
                        contentPadding: EdgeInsets.zero,
                        leading: Icon(
                          Icons.bolt_rounded,
                          color: busy ? AveraTokens.textFaint : pal.ink,
                        ),
                        title: Text(
                          busy ? '提交中…' : '优先手动制作',
                          style: TextStyle(
                            color: busy ? AveraTokens.textFaint : AveraTokens.textPrimary,
                          ),
                        ),
                        subtitle: const Text(
                          '提升当前演员动态肖像后台制作优先级',
                          style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                        ),
                        onTap: busy
                            ? null
                            : () {
                                Navigator.of(sheetCtx).pop();
                                if (mounted && openSeq == _livePortraitSeq) {
                                  _startLivePortrait();
                                }
                              },
                      ),
                    ListTile(
                      enabled: !busy,
                      contentPadding: EdgeInsets.zero,
                      leading: Icon(
                        Icons.pause_rounded,
                        color: busy ? AveraTokens.textFaint : pal.ink,
                      ),
                      title: Text(
                        busy ? '处理中…' : '暂停制作',
                        style: TextStyle(
                          color: busy ? AveraTokens.textFaint : AveraTokens.textPrimary,
                        ),
                      ),
                      subtitle: const Text(
                        '暂停当前后台任务，稍后可随时继续',
                        style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                      ),
                      onTap: busy
                          ? null
                          : () {
                              Navigator.of(sheetCtx).pop();
                              if (mounted && openSeq == _livePortraitSeq) {
                                _controlLivePortraitTask('pause');
                              }
                            },
                    ),
                  ],
                  if (canGen && state?.canResume == true)
                    ListTile(
                      enabled: !busy,
                      contentPadding: EdgeInsets.zero,
                      leading: Icon(
                        Icons.play_arrow_rounded,
                        color: busy ? AveraTokens.textFaint : pal.ink,
                      ),
                      title: Text(
                        busy ? '处理中…' : '继续制作',
                        style: TextStyle(
                          color: busy ? AveraTokens.textFaint : AveraTokens.textPrimary,
                        ),
                      ),
                      subtitle: const Text(
                        '从上次进度继续在后台制作动态肖像',
                        style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                      ),
                      onTap: busy
                          ? null
                          : () {
                              Navigator.of(sheetCtx).pop();
                              if (mounted && openSeq == _livePortraitSeq) {
                                _controlLivePortraitTask('resume');
                              }
                            },
                    ),
                  if (canGen && state?.canStop == true)
                    ListTile(
                      enabled: !busy,
                      contentPadding: EdgeInsets.zero,
                      leading: Icon(
                        Icons.stop_rounded,
                        color: busy ? AveraTokens.textFaint : pal.ink,
                      ),
                      title: Text(
                        '停止制作',
                        style: TextStyle(
                          color: busy ? AveraTokens.textFaint : AveraTokens.textPrimary,
                        ),
                      ),
                      subtitle: const Text(
                        '终止当前后台任务并保留现有头像',
                        style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                      ),
                      onTap: busy
                          ? null
                          : () {
                              Navigator.of(sheetCtx).pop();
                              if (mounted && openSeq == _livePortraitSeq) {
                                _controlLivePortraitTask('stop');
                              }
                            },
                    ),
                  if (canGen && state?.isActive != true && state != _LivePortraitTaskState.paused)
                    ListTile(
                      enabled: !busy,
                      contentPadding: EdgeInsets.zero,
                      leading: Icon(
                        (state?.canRetry == true || hasLive)
                            ? Icons.refresh_rounded
                            : Icons.auto_awesome_rounded,
                        color: busy ? AveraTokens.textFaint : pal.ink,
                      ),
                      title: Text(
                        busy
                            ? '提交中…'
                            : (state?.canRetry == true
                                ? '重试制作动态肖像'
                                : (hasLive ? '使用本地作品换一帧' : '使用本地作品生成动态肖像')),
                        style: TextStyle(
                          color: busy ? AveraTokens.textFaint : AveraTokens.textPrimary,
                        ),
                      ),
                      subtitle: const Text(
                        '后台持续筛选本地作品提取无声动态肖像，离开页面也会继续',
                        style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                      ),
                      onTap: busy
                          ? null
                          : () {
                              Navigator.of(sheetCtx).pop();
                              if (mounted && openSeq == _livePortraitSeq) {
                                _startLivePortrait();
                              }
                            },
                    ),
                  if (canGen && _livePortraitError.isNotEmpty)
                    ListTile(
                      enabled: !busy && !querying,
                      contentPadding: EdgeInsets.zero,
                      leading: Icon(
                        Icons.sync_rounded,
                        color: (busy || querying) ? AveraTokens.textFaint : pal.ink,
                      ),
                      title: Text(
                        querying ? '查询中…' : '重新查询状态',
                        style: TextStyle(
                          color: (busy || querying)
                              ? AveraTokens.textFaint
                              : AveraTokens.textPrimary,
                        ),
                      ),
                      onTap: (busy || querying)
                          ? null
                          : () {
                              Navigator.of(sheetCtx).pop();
                              if (mounted && openSeq == _livePortraitSeq) {
                                _fetchLivePortraitTask(manual: true);
                              }
                            },
                    ),
                  const SizedBox(height: 4),
                  SizedBox(
                    width: double.infinity,
                    child: TextButton(
                      onPressed: () => Navigator.of(sheetCtx).pop(),
                      child: const Text(
                        '取消',
                        style: TextStyle(color: AveraTokens.textDim),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    ).whenComplete(() {
      _liveSheetOpen = false;
      if (mounted) _syncLivePortraitPollingVisibility();
    });
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final rawSpan = _universe['career_span'];
    final span = rawSpan is Map ? Map<String, dynamic>.from(rawSpan) : null;
    final hasSpan = span != null && span['from_year'] != null && span['to_year'] != null;
    final wardrobe = _asMapList(_universe['wardrobe']);
    final costars = _asMapList(_universe['costars']);
    final avatarRaw = _avatarRaw();
    final resolvedAvatar = avatarRaw.isNotEmpty ? app.api.resolveUrl(avatarRaw) : '';
    final livePortraitRaw = _livePortraitRaw();
    final resolvedLivePortrait =
        livePortraitRaw.isNotEmpty ? app.api.resolveUrl(livePortraitRaw) : '';
    final hasLivePortrait = resolvedLivePortrait.isNotEmpty;
    final canGenLivePortrait = _canGenerateLivePortrait();
    final hasLivePortraitEntry = hasLivePortrait || canGenLivePortrait;
    final reduceMotion = _isReduceMotion(context);
    final showingLivePortrait = hasLivePortrait &&
        _livePortraitEnabled &&
        !reduceMotion &&
        _failedLivePortraitUrl != resolvedLivePortrait;
    final liveActive =
        !_loading && app.isLoggedIn && (ModalRoute.of(context)?.isCurrent ?? true);
    final textScale =
        MediaQuery.textScalerOf(context).scale(1.0).clamp(1.0, 1.5).toDouble();
    final gridAspectRatio =
        textScale > 1.05 ? (0.47 / (0.85 + 0.15 * textScale)) : 0.47;
    final spanLabel = hasSpan
        ? '活跃年份 ${span['from_year']}–${span['to_year']}'
        : '';
    final String headerSubtitle;
    if (_loading) {
      headerSubtitle = spanLabel.isNotEmpty ? spanLabel : '正在加载作品…';
    } else if (_worksTotal == null) {
      if (_worksInitialFailed) {
        headerSubtitle =
            spanLabel.isNotEmpty ? '$spanLabel · 作品加载失败' : '作品加载失败';
      } else {
        headerSubtitle = spanLabel;
      }
    } else {
      final total = _worksTotal!;
      headerSubtitle =
          spanLabel.isNotEmpty ? '$spanLabel · $total 部' : '$total 部作品';
    }
    final worksCountLabel = _worksTotal != null
        ? '${_worksTotal!} 部'
        : (_worksLoadingMore
            ? '加载中…'
            : (_worksInitialFailed ? '加载失败' : ''));

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(
              title: widget.actorName,
              subtitle: headerSubtitle,
              trailing: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  GlassIconButton(
                    icon: _fav ? Icons.favorite_rounded : Icons.favorite_border_rounded,
                    active: _fav,
                    onTap: _toggleFav,
                  ),
                  if (_showGallery) ...[
                    const SizedBox(width: 6),
                    GlassIconButton(
                      icon: Icons.add_photo_alternate_outlined,
                      onTap: _uploadGalleryPhoto,
                    ),
                  ],
                ],
              ),
            ),
            Expanded(
              child: _loading
                  ? Center(child: CircularProgressIndicator(color: pal.accent))
                  : ListView(
                      controller: _scrollCtrl,
                      padding: const EdgeInsets.fromLTRB(16, 4, 16, 36),
                      children: [
                        // Header Profile Card
                        Container(
                          padding: const EdgeInsets.all(14),
                          decoration: BoxDecoration(
                            color: pal.card,
                            borderRadius: BorderRadius.circular(16),
                            border: Border.all(color: AveraTokens.stroke),
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Row(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  ClipRRect(
                                    borderRadius: BorderRadius.circular(12),
                                    child: SizedBox(
                                      width: 72,
                                      height: 92,
                                      child: StillMotionImage(
                                        staticUrl: resolvedAvatar,
                                        liveUrl: showingLivePortrait ? resolvedLivePortrait : '',
                                        liveActive: liveActive,
                                        fallback: ColoredBox(
                                          color: pal.cardHi,
                                          child: Center(
                                            child: Text(
                                              widget.actorName.trim().characters.firstOrNull ?? '?',
                                              style: const TextStyle(
                                                fontSize: 28,
                                                fontWeight: FontWeight.w600,
                                                color: AveraTokens.textFaint,
                                              ),
                                            ),
                                          ),
                                        ),
                                        onLiveError: (badUrl) {
                                          if (!mounted || _failedLivePortraitUrl == badUrl) return;
                                          setState(() => _failedLivePortraitUrl = badUrl);
                                          _showMessage('动态肖像暂时未能加载，已保留静态画面。');
                                        },
                                      ),
                                    ),
                                  ),
                                  const SizedBox(width: 14),
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment: CrossAxisAlignment.start,
                                      children: [
                                        Text(
                                          widget.actorName,
                                          maxLines: 2,
                                          overflow: TextOverflow.ellipsis,
                                          style: const TextStyle(
                                            fontSize: 18,
                                            fontWeight: FontWeight.bold,
                                            color: AveraTokens.textPrimary,
                                          ),
                                        ),
                                        const SizedBox(height: 4),
                                        if (hasSpan)
                                          Text(
                                            '生涯跨度：${span['from_year']} — ${span['to_year']}',
                                            maxLines: 2,
                                            overflow: TextOverflow.ellipsis,
                                            style: TextStyle(fontSize: 12, color: pal.ink),
                                          ),
                                        const SizedBox(height: 6),
                                        Wrap(
                                          spacing: 8,
                                          runSpacing: 6,
                                          children: [
                                            GlassCapsule(
                                              label: '关注追更雷达',
                                              icon: Icons.radar_rounded,
                                              fontSize: 11,
                                              padH: 10,
                                              padV: 5,
                                              onTap: () async {
                                                try {
                                                  await app.api.postJson('/api/v1/radar/follows', body: {'actor_key': widget.actorName});
                                                  if (context.mounted) {
                                                    ScaffoldMessenger.of(context).showSnackBar(
                                                      SnackBar(content: Text('已将 ${widget.actorName} 加入追更雷达')),
                                                    );
                                                  }
                                                } catch (e) {
                                                  if (context.mounted) {
                                                    ScaffoldMessenger.of(context).showSnackBar(
                                                      SnackBar(content: Text('追更失败：$e')),
                                                    );
                                                  }
                                                }
                                              },
                                            ),
                                            GlassCapsule(
                                              label: '全部作品目录',
                                              icon: Icons.list_alt_rounded,
                                              fontSize: 11,
                                              padH: 10,
                                              padV: 5,
                                              onTap: () => Navigator.of(context).push(
                                                MaterialPageRoute<void>(
                                                  builder: (_) => RadarCataloguePage(initialActorName: widget.actorName),
                                                ),
                                              ),
                                            ),
                                            if (app.isLoggedIn && app.isAdmin)
                                              GlassCapsule(
                                                label: '网盘转存本地',
                                                icon: Icons.storage_rounded,
                                                fontSize: 11,
                                                padH: 10,
                                                padV: 5,
                                                onTap: () => showActorLocalCopySheet(
                                                  context,
                                                  actorId: widget.actorId,
                                                  actorName: widget.actorName,
                                                ),
                                              ),
                                            if (hasLivePortraitEntry)
                                              GlassCapsule(
                                                label: _livePortraitCapsuleLabel(showingLivePortrait),
                                                icon: _livePortraitCapsuleIcon(showingLivePortrait),
                                                active: showingLivePortrait ||
                                                    _livePortraitTask?.state.isActive == true ||
                                                    _livePortraitTask?.state ==
                                                        _LivePortraitTaskState.paused,
                                                fontSize: 11,
                                                padH: 10,
                                                padV: 5,
                                                onTap: _taskActionInFlight ? null : () => _openLivePortraitSheet(context),
                                              ),
                                          ],
                                        ),
                                      ],
                                    ),
                                  ),
                                ],
                              ),
                              if (canGenLivePortrait &&
                                  _shouldShowLivePortraitInline(hasLivePortrait)) ...[
                                const SizedBox(height: 10),
                                Container(
                                  width: double.infinity,
                                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                                  decoration: BoxDecoration(
                                    color: pal.cardHi,
                                    borderRadius: BorderRadius.circular(10),
                                    border: Border.all(color: AveraTokens.stroke),
                                  ),
                                  child: Builder(
                                    builder: (_) {
                                      final statusText = _livePortraitStatusText(hasLivePortrait);
                                      final actions =
                                          _buildLivePortraitInlineActions(hasLivePortrait);
                                      return Column(
                                        crossAxisAlignment: CrossAxisAlignment.start,
                                        children: [
                                          if (statusText.isNotEmpty)
                                            Row(
                                              crossAxisAlignment: CrossAxisAlignment.start,
                                              children: [
                                                Padding(
                                                  padding: const EdgeInsets.only(top: 1),
                                                  child: Icon(
                                                    _livePortraitStateIcon(_livePortraitTask?.state),
                                                    size: 14,
                                                    color: _livePortraitTask?.state.isActive == true
                                                        ? pal.ink
                                                        : AveraTokens.textDim,
                                                  ),
                                                ),
                                                const SizedBox(width: 6),
                                                Expanded(
                                                  child: Text(
                                                    statusText,
                                                    style: const TextStyle(
                                                      fontSize: 12,
                                                      height: 1.35,
                                                      color: AveraTokens.textPrimary,
                                                    ),
                                                  ),
                                                ),
                                              ],
                                            ),
                                          if (_livePortraitError.isNotEmpty) ...[
                                            if (statusText.isNotEmpty) const SizedBox(height: 4),
                                            Text(
                                              _livePortraitError,
                                              style: const TextStyle(
                                                fontSize: 11.5,
                                                height: 1.35,
                                                color: AveraTokens.textDim,
                                              ),
                                            ),
                                          ],
                                          if (actions.isNotEmpty) ...[
                                            const SizedBox(height: 8),
                                            Wrap(
                                              spacing: 8,
                                              runSpacing: 6,
                                              children: actions,
                                            ),
                                          ],
                                        ],
                                      );
                                    },
                                  ),
                                ),
                              ],
                            ],
                          ),
                        ),

                        // Wardrobe Showcase (>=2 items)
                        if (_showGallery && wardrobe.isNotEmpty) ...[
                          const SizedBox(height: 18),
                          const SectionHead(title: '人设衣橱'),
                          const SizedBox(height: 8),
                          Wrap(
                            spacing: 8,
                            runSpacing: 8,
                            children: wardrobe
                                .map((w) => GlassCapsule(
                                      label: '${w['label']} (${w['count']})',
                                      fontSize: 11.5,
                                      padH: 11,
                                      padV: 6,
                                    ))
                                .toList(),
                          ),
                        ],

                        // Co-stars Graph
                        if (costars.isNotEmpty) ...[
                          const SizedBox(height: 18),
                          const SectionHead(title: '高频共演'),
                          const SizedBox(height: 8),
                          Wrap(
                            spacing: 8,
                            runSpacing: 8,
                            children: costars
                                .map((c) => GlassCapsule(
                                      label: '${c['name']} · ${c['shared_films']}部',
                                      fontSize: 11.5,
                                      padH: 10,
                                      padV: 5,
                                    ))
                                .toList(),
                          ),
                        ],

                        // Actor Photo Gallery
                        if (_showGallery && _gallery.isNotEmpty) ...[
                          const SizedBox(height: 18),
                          SectionHead(title: '写真画廊', count: '${_gallery.length} 张'),
                          const SizedBox(height: 8),
                          SizedBox(
                            height: 128,
                            child: ListView.separated(
                              scrollDirection: Axis.horizontal,
                              itemCount: _gallery.length,
                              separatorBuilder: (_, _) => const SizedBox(width: 8),
                              itemBuilder: (_, i) => GestureDetector(
                                onTap: () => Navigator.of(context).push(
                                  MaterialPageRoute(
                                    builder: (_) => ImageViewerPage(
                                      urls: _gallery.map(app.api.resolveUrl).toList(),
                                      initialIndex: i,
                                      title: '${widget.actorName} · 写真',
                                    ),
                                  ),
                                ),
                                child: ClipRRect(
                                  borderRadius: BorderRadius.circular(10),
                                  child: AveraCachedImage(
                                    url: app.api.resolveUrl(_gallery[i]),
                                    width: 96,
                                    height: 128,
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ],

                        // Contrast 3D Flip Card Blindbox
                        if (_showGallery && _blindbox.isNotEmpty) ...[
                          const SizedBox(height: 18),
                          const SectionHead(title: '反差 3D 翻卡盲盒'),
                          const SizedBox(height: 8),
                          ContrastFlipWall(
                            pairs: _blindbox,
                            liveActive: liveActive,
                            onInvalid: _removeBlindboxPair,
                            onOpenDetail: (pair) {
                              if (pair.canonicalKey.isEmpty) return;
                              Navigator.of(context).push(
                                MaterialPageRoute(
                                  builder: (_) => DetailPage(canonicalKey: pair.canonicalKey),
                                ),
                              );
                            },
                          ),
                        ],

                        // Random Stills
                        if (_stills.isNotEmpty) ...[
                          const SizedBox(height: 18),
                          const SectionHead(title: '精选剧照'),
                          const SizedBox(height: 8),
                          ActorWallMotion(
                            enabled: liveActive && !reduceMotion,
                            urls: _stillLiveUrls,
                            works: _workKeys,
                            builder: (active) => StillsWall(
                              urls: _stillUrls,
                              ratios: _stillRatios,
                              liveUrls: active,
                              liveActive: liveActive,
                              onPick: (i) {
                                if (i < 0 || i >= _stills.length) return;
                                final ck = _stills[i].canonicalKey;
                                if (ck.isNotEmpty) {
                                  Navigator.of(context).push(
                                    MaterialPageRoute(builder: (_) => DetailPage(canonicalKey: ck)),
                                  );
                                }
                              },
                              onImageError: (_, url) => _removeStill(url),
                            ),
                          ),
                        ],

                        // Works Grid
                        const SizedBox(height: 18),
                        SectionHead(title: '全部作品', count: worksCountLabel),
                        const SizedBox(height: 10),
                        if (_worksInitialFailed && _works.isEmpty)
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 16),
                            decoration: BoxDecoration(
                              color: pal.card,
                              borderRadius: BorderRadius.circular(14),
                              border: Border.all(color: AveraTokens.stroke),
                            ),
                            child: Row(
                              children: [
                                Expanded(
                                  child: Text(
                                    _worksError.isNotEmpty ? _worksError : '作品列表加载失败，请重试',
                                    style: const TextStyle(
                                      fontSize: 12.5,
                                      color: AveraTokens.textDim,
                                    ),
                                  ),
                                ),
                                const SizedBox(width: 10),
                                GlassCapsule(
                                  label: _worksLoadingMore ? '加载中…' : '重试',
                                  icon: Icons.refresh_rounded,
                                  fontSize: 11.5,
                                  padH: 10,
                                  padV: 6,
                                  onTap: _worksLoadingMore
                                      ? null
                                      : () => _loadMoreWorks(reset: true, fromUser: true),
                                ),
                              ],
                            ),
                          )
                        else if (_works.isNotEmpty) ...[
                          GridView.builder(
                            shrinkWrap: true,
                            physics: const NeverScrollableScrollPhysics(),
                            itemCount: _works.length,
                            gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                              crossAxisCount: 3,
                              crossAxisSpacing: 10,
                              mainAxisSpacing: 12,
                              childAspectRatio: gridAspectRatio,
                            ),
                            itemBuilder: (_, i) => PosterCard(
                              item: _works[i],
                              showFileFact: true,
                              onTap: () => Navigator.of(context).push(
                                MaterialPageRoute(
                                  builder: (_) => DetailPage(
                                    canonicalKey: _works[i].canonicalKey,
                                    previewItem: _works[i],
                                  ),
                                ),
                              ),
                            ),
                          ),
                          if (_worksLoadingMore) ...[
                            const SizedBox(height: 14),
                            Row(
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                SizedBox(
                                  width: 16,
                                  height: 16,
                                  child: CircularProgressIndicator(
                                    strokeWidth: 2,
                                    color: pal.accent,
                                  ),
                                ),
                                const SizedBox(width: 8),
                                const Text(
                                  '正在加载更多作品…',
                                  style: TextStyle(
                                    fontSize: 12,
                                    color: AveraTokens.textDim,
                                  ),
                                ),
                              ],
                            ),
                          ] else if (_worksError.isNotEmpty) ...[
                            const SizedBox(height: 12),
                            Row(
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                Flexible(
                                  child: Text(
                                    _worksError,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(
                                      fontSize: 12,
                                      color: AveraTokens.textDim,
                                    ),
                                  ),
                                ),
                                const SizedBox(width: 10),
                                GlassCapsule(
                                  label: '重试',
                                  icon: Icons.refresh_rounded,
                                  fontSize: 11.5,
                                  padH: 10,
                                  padV: 5,
                                  onTap: () => _loadMoreWorks(fromUser: true),
                                ),
                              ],
                            ),
                          ] else if (_worksHasMore) ...[
                            const SizedBox(height: 12),
                            Center(
                              child: GlassCapsule(
                                label: '加载更多 (${_works.length}/${_worksTotal ?? _works.length})',
                                icon: Icons.expand_more_rounded,
                                fontSize: 11.5,
                                padH: 12,
                                padV: 6,
                                onTap: () => _loadMoreWorks(fromUser: true),
                              ),
                            ),
                          ],
                        ] else if (_worksTotal == 0)
                          const Padding(
                            padding: EdgeInsets.symmetric(vertical: 12),
                            child: Text(
                              '暂无作品',
                              style: TextStyle(
                                fontSize: 12.5,
                                color: AveraTokens.textFaint,
                              ),
                            ),
                          ),
                      ],
                    ),
            ),
          ],
        ),
      ),
    );
  }
}
