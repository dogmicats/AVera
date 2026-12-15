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
import 'detail_page.dart';
import 'image_viewer_page.dart';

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
            // `演员` GlassBox + morphing 42x42 GlassSearchBar + independent `排序` / `筛选` pills
            Positioned(
              top: top + 4,
              left: AveraTokens.pagePad,
              right: AveraTokens.pagePad,
              height: 46,
              child: Row(
                children: [
                  const GlassBox(
                    height: 46,
                    radius: 23,
                    padH: 14,
                    child: PageTitle(text: '演员', fs: 20),
                  ),
                  const SizedBox(width: 6),
                  Expanded(
                    child: GlassSearchBar(
                      placeholder: '搜索演员',
                      boxH: 42,
                      radius: 21,
                      iconSize: 18,
                      onCommit: (kw) {
                        if (kw == _search) return;
                        setState(() => _search = kw);
                        _load();
                      },
                    ),
                  ),
                  const SizedBox(width: 6),
                  GlassCapsule(
                    label: sortLabel,
                    fontSize: 12,
                    padH: 9,
                    padV: 8,
                    radius: 12,
                    maxWidth: 84,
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
                  const SizedBox(width: 6),
                  GlassCapsule(
                    label: '筛选',
                    active: filterCount > 0,
                    badgeCount: filterCount,
                    fontSize: 12,
                    padH: 9,
                    padV: 8,
                    radius: 12,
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
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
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

class _ActorDetailPageState extends State<ActorDetailPage> {
  Map<String, dynamic> _detail = const {};
  Map<String, dynamic> _universe = const {};
  List<MediaItem> _works = const [];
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
  bool _livePortraitBusy = false;
  String _failedLivePortraitUrl = '';
  String? _sessionKey;
  int _loadSeq = 0;
  int _livePortraitSeq = 0;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextKey = app.isLoggedIn ? app.api.sessionKey : '';
    if (nextKey == _sessionKey) return;
    _sessionKey = nextKey;
    _loadSeq++;
    _livePortraitSeq++;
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
  }

  @override
  void didUpdateWidget(covariant ActorDetailPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.actorId != widget.actorId || oldWidget.actorName != widget.actorName) {
      _loadSeq++;
      _livePortraitSeq++;
      _clearData();
      _loading = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    }
  }

  @override
  void dispose() {
    _loadSeq++;
    _livePortraitSeq++;
    super.dispose();
  }

  void _clearData() {
    _detail = const {};
    _universe = const {};
    _works = const [];
    _blindbox = const [];
    _gallery = const [];
    _syncStillView(const []);
    _fav = false;
    _livePortraitEnabled = false;
    _livePortraitBusy = false;
    _failedLivePortraitUrl = '';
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
    setState(() => _loading = true);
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
        widget.actorName.isNotEmpty
            ? app.api
                .listCatalogItems({'actor': widget.actorName, 'limit': '30'})
                .then((r) => r.items)
                .catchError((_) => <MediaItem>[])
            : Future<List<MediaItem>>.value(const <MediaItem>[]),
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
      final works = results[2] is List<MediaItem> ? results[2] as List<MediaItem> : const <MediaItem>[];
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
      setState(() {
        _detail = det;
        _universe = uni;
        _works = works;
        _blindbox = blindbox;
        _fav = det['is_favorite'] == true || det['favorite'] == true;
        _gallery = gallery;
        _syncStillView(stills);
        _loading = false;
      });
    } catch (_) {
      if (mounted && seq == _loadSeq) setState(() => _loading = false);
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
      if (!current()) return;
      _load();
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('已上传写真到演员画廊')));
    } catch (_) {
      if (!current()) return;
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

  Future<void> _refreshPortraitFields(
    AveraApiClient api,
    int targetActorId,
    String sessionKey,
    int seq,
    String liveUrl,
  ) async {
    try {
      final det = _asMap(await api.getJson('/api/v1/actors/$targetActorId'));
      if (!mounted) return;
      final app = AveraAppScope.of(context);
      if (seq != _livePortraitSeq ||
          targetActorId != widget.actorId ||
          !app.isLoggedIn ||
          app.api.sessionKey != sessionKey) {
        return;
      }
      final freshAvatar = _pickNonEmpty(det['avatar'], det['image']);
      final nextDetail = Map<String, dynamic>.from(_detail);
      var changed = false;
      if (freshAvatar.isNotEmpty && freshAvatar != liveUrl && freshAvatar != _avatarRaw()) {
        nextDetail['avatar'] = freshAvatar;
        widget.onPortraitChanged?.call(freshAvatar);
        changed = true;
      }
      if (det['can_generate_live_portrait'] is bool &&
          det['can_generate_live_portrait'] != _detail['can_generate_live_portrait']) {
        nextDetail['can_generate_live_portrait'] = det['can_generate_live_portrait'];
        changed = true;
      }
      if (changed) {
        setState(() => _detail = nextDetail);
      }
    } catch (_) {
      // 仅补刷头像首帧，失败时保留已生成的动态肖像与原头像
    }
  }

  Future<void> _generateLivePortrait() async {
    final app = AveraAppScope.of(context);
    final sessionKey = app.isLoggedIn ? app.api.sessionKey : '';
    final targetActorId = widget.actorId;
    if (sessionKey.isEmpty ||
        targetActorId <= 0 ||
        !_canGenerateLivePortrait() ||
        _livePortraitBusy) {
      return;
    }
    final seq = ++_livePortraitSeq;
    final regenerate = _livePortraitRaw().isNotEmpty;
    final prevAvatar = _avatarRaw();
    bool isCurrent() =>
        mounted &&
        seq == _livePortraitSeq &&
        targetActorId == widget.actorId &&
        app.isLoggedIn &&
        app.api.sessionKey == sessionKey;

    setState(() => _livePortraitBusy = true);
    try {
      final res = await app.api.postJson(
        '/api/user/actors/$targetActorId/live-portrait',
        body: {'regenerate': regenerate},
        timeout: const Duration(seconds: 90),
      );
      if (!mounted || !isCurrent()) return;
      final ok = res['ok'] == true;
      final nextLive = _pickNonEmpty(res['live_portrait']);
      if (!ok || nextLive.isEmpty) {
        final serverErr = _pickNonEmpty(
          _pickNonEmpty(res['error'], res['detail']),
          res['message'],
        );
        _showMessage(serverErr.isNotEmpty ? serverErr : '动态肖像生成失败');
        return;
      }
      final respAvatar = _pickNonEmpty(res['avatar'], res['image']);
      final nextDetail = Map<String, dynamic>.from(_detail);
      nextDetail['live_portrait'] = nextLive;
      if (respAvatar.isNotEmpty && respAvatar != nextLive) {
        nextDetail['avatar'] = respAvatar;
        widget.onPortraitChanged?.call(respAvatar);
      }
      setState(() {
        _detail = nextDetail;
        _failedLivePortraitUrl = '';
        _livePortraitEnabled = true;
      });
      final reduceMotion = _isReduceMotion(context);
      if (reduceMotion) {
        _showMessage(
          regenerate ? '已换一帧（减弱动态已开启，保持静态显示）' : '动态肖像已生成（减弱动态已开启，保持静态显示）',
        );
      } else {
        _showMessage(regenerate ? '已换取新的动态肖像片段' : '动态肖像已生成');
      }
      if (respAvatar.isEmpty && (prevAvatar.isEmpty || regenerate)) {
        _refreshPortraitFields(app.api, targetActorId, sessionKey, seq, nextLive);
      }
    } on ApiException catch (error) {
      if (!isCurrent()) return;
      _showMessage(error.statusCode == 401 || error.statusCode == 403
          ? '当前账号无法使用这些本地作品，请检查登录状态和片库权限。'
          : '暂时无法生成动态肖像，请稍后重试。');
    } on TimeoutException {
      if (!isCurrent()) return;
      _showMessage('动态肖像生成超时，请稍后重试');
    } catch (_) {
      if (!isCurrent()) return;
      _showMessage('动态肖像生成失败，请稍后重试');
    } finally {
      if (mounted && seq == _livePortraitSeq) {
        setState(() => _livePortraitBusy = false);
      }
    }
  }

  void _openLivePortraitSheet(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final liveRaw = _livePortraitRaw();
    final hasLive = liveRaw.isNotEmpty;
    final openSeq = _livePortraitSeq;
    final canGen = _canGenerateLivePortrait();
    if (!hasLive && !canGen) return;
    if (_livePortraitBusy && !hasLive) {
      _showMessage('正在从本地作品生成动态肖像，请稍候…');
      return;
    }
    final resolvedLive = hasLive ? app.api.resolveUrl(liveRaw) : '';
    final reduceMotion = _isReduceMotion(context);
    final showingLive = hasLive &&
        _livePortraitEnabled &&
        !reduceMotion &&
        _failedLivePortraitUrl != resolvedLive;

    showModalBottomSheet<void>(
      context: context,
      useSafeArea: true,
      isScrollControlled: true,
      backgroundColor: pal.card,
      shape: RoundedRectangleBorder(
        borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
        side: const BorderSide(color: AveraTokens.stroke, width: 0.75),
      ),
      builder: (sheetCtx) => SafeArea(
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
              if (_livePortraitBusy || (hasLive && reduceMotion)) ...[
                const SizedBox(height: 4),
                Text(
                  _livePortraitBusy
                      ? '正在从本地作品生成动态肖像，请稍候…'
                      : '系统已开启减弱动态，当前保持静态展示',
                  style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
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
                    if (mounted && openSeq == _livePortraitSeq) _toggleLivePortraitMode(context);
                  },
                ),
              if (canGen)
                ListTile(
                  enabled: !_livePortraitBusy,
                  contentPadding: EdgeInsets.zero,
                  leading: Icon(
                    hasLive ? Icons.refresh_rounded : Icons.auto_awesome_rounded,
                    color: _livePortraitBusy ? AveraTokens.textFaint : pal.ink,
                  ),
                  title: Text(
                    _livePortraitBusy
                        ? '生成中…'
                        : (hasLive ? '使用本地作品换一帧' : '使用本地作品生成动态肖像'),
                    style: TextStyle(
                      color: _livePortraitBusy
                          ? AveraTokens.textFaint
                          : AveraTokens.textPrimary,
                    ),
                  ),
                  subtitle: const Text(
                    '从本地作品提取无声动态肖像片段',
                    style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                  ),
                  onTap: _livePortraitBusy
                      ? null
                      : () {
                          Navigator.of(sheetCtx).pop();
                          if (mounted && openSeq == _livePortraitSeq) _generateLivePortrait();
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
      ),
    );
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

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(
              title: widget.actorName,
              subtitle: hasSpan
                  ? '活跃年份 ${span['from_year']}–${span['to_year']} · ${_works.length} 部'
                  : '${_works.length} 部作品',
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
                          child: Row(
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
                                        if (hasLivePortraitEntry)
                                          GlassCapsule(
                                            label: _livePortraitBusy
                                                ? '生成中…'
                                                : (showingLivePortrait ? '动态中' : '动态肖像'),
                                            icon: _livePortraitBusy
                                                ? Icons.hourglass_top_rounded
                                                : (showingLivePortrait
                                                    ? Icons.motion_photos_on_rounded
                                                    : Icons.auto_awesome_outlined),
                                            active: showingLivePortrait || _livePortraitBusy,
                                            fontSize: 11,
                                            padH: 10,
                                            padV: 5,
                                            onTap: () => _openLivePortraitSheet(context),
                                          ),
                                      ],
                                    ),
                                  ],
                                ),
                              ),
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
                        SectionHead(title: '全部作品', count: '${_works.length} 部'),
                        const SizedBox(height: 10),
                        GridView.builder(
                          shrinkWrap: true,
                          physics: const NeverScrollableScrollPhysics(),
                          itemCount: _works.length,
                          gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                            crossAxisCount: 3,
                            crossAxisSpacing: 10,
                            mainAxisSpacing: 12,
                            childAspectRatio: 0.49,
                          ),
                          itemBuilder: (_, i) => PosterCard(
                            item: _works[i],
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
                      ],
                    ),
            ),
          ],
        ),
      ),
    );
  }
}
