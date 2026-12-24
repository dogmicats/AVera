import 'package:flutter/material.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/glass_kit.dart';
import '../widgets/poster_card.dart';
import '../widgets/saved_range.dart';
import '../widgets/stills_wall.dart';
import 'actors_page.dart';
import 'detail_page.dart';

/// Six-Type Favorites Page (1:1 from amane-hap FavoritesTab.ets):
/// 影片 / 剧照 / 演员 / 导演 / 标签 / 系列.
class FavoritesPage extends StatefulWidget {
  const FavoritesPage({super.key});

  @override
  State<FavoritesPage> createState() => _FavoritesPageState();
}

class _FavoritesPageState extends State<FavoritesPage> {
  static const _segs = [
    ('film', '影片'),
    ('still', '剧照'),
    ('actor', '演员'),
    ('director', '导演'),
    ('tag', '标签'),
    ('series', '系列'),
  ];

  String _seg = 'film';
  bool _loading = true;
  String _error = '';
  int _loadSeq = 0;
  String _loadedScopeKey = '';
  List<MediaItem> _films = const [];
  List<Map<String, dynamic>> _stills = const [];
  List<ActorSummary> _actors = const [];
  List<FacetItem> _facets = const [];

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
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
      _films = const [];
      _stills = const [];
      _actors = const [];
      _facets = const [];
      _error = '';
      _loading = app.isLoggedIn;
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _load();
        });
      }
    }
  }

  Future<void> _load({bool silent = false}) async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    _loadedScopeKey = reqScope;
    if (!app.isLoggedIn) {
      _loadSeq++;
      if (mounted) {
        setState(() {
          _films = const [];
          _stills = const [];
          _actors = const [];
          _facets = const [];
          _error = '';
          _loading = false;
        });
      }
      return;
    }
    final seq = ++_loadSeq;
    final seg = _seg;
    setState(() {
      if (!silent) _loading = true;
      _error = '';
    });
    try {
      switch (seg) {
        case 'film':
          final r = await app.api.listCatalogItems({'state': 'fav', 'limit': '80'});
          if (!mounted) return;
          final currentApp = AveraAppScope.of(context);
          if (seq != _loadSeq ||
              seg != _seg ||
              _scopeKey(currentApp) != reqScope ||
              !currentApp.isLoggedIn) {
            return;
          }
          setState(() {
            _films = r.items;
            _error = '';
            _loading = false;
          });
          break;
        case 'still':
          final r = await app.api.getJson('/api/v1/stills/liked');
          if (!mounted) return;
          final currentApp = AveraAppScope.of(context);
          if (seq != _loadSeq ||
              seg != _seg ||
              _scopeKey(currentApp) != reqScope ||
              !currentApp.isLoggedIn) {
            return;
          }
          setState(() {
            _stills = ((r['items'] as List?) ?? const [])
                .whereType<Map<String, dynamic>>()
                .toList();
            _error = '';
            _loading = false;
          });
          break;
        case 'actor':
          final r = await app.api.getJson('/api/v1/actors', query: {'favorite': 'true', 'limit': '80'});
          if (!mounted) return;
          final currentApp = AveraAppScope.of(context);
          if (seq != _loadSeq ||
              seg != _seg ||
              _scopeKey(currentApp) != reqScope ||
              !currentApp.isLoggedIn) {
            return;
          }
          setState(() {
            _actors = ((r['items'] as List?) ?? const [])
                .whereType<Map<String, dynamic>>()
                .map(ActorSummary.fromJson)
                .toList();
            _error = '';
            _loading = false;
          });
          break;
        default:
          final r = await app.api.getJson('/api/v1/facets/$seg', query: {'favorite': 'true', 'limit': '80'});
          if (!mounted) return;
          final currentApp = AveraAppScope.of(context);
          if (seq != _loadSeq ||
              seg != _seg ||
              _scopeKey(currentApp) != reqScope ||
              !currentApp.isLoggedIn) {
            return;
          }
          setState(() {
            _facets = ((r['items'] as List?) ?? const [])
                .whereType<Map<String, dynamic>>()
                .map((m) => FacetItem.fromJson(m, fallbackKind: seg))
                .toList();
            _error = '';
            _loading = false;
          });
      }
    } catch (_) {
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq || seg != _seg || _scopeKey(currentApp) != reqScope) {
        return;
      }
      setState(() {
        _error = '请检查网络连接后重试';
        _loading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            const NavHeader(title: '六类收藏', subtitle: '影片 · 剧照 · 演员 · 导演 · 标签 · 系列'),
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
              child: Row(
                children: _segs.map((s) {
                  return Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: GlassCapsule(
                      label: s.$2,
                      active: _seg == s.$1,
                      fontSize: 12,
                      onTap: () {
                        setState(() => _seg = s.$1);
                        _load();
                      },
                    ),
                  );
                }).toList(),
              ),
            ),
            Expanded(
              child: _loading
                  ? Center(child: CircularProgressIndicator(color: pal.accent))
                  : _buildBody(pal),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildBody(AveraPalette pal) {
    if (_error.isNotEmpty) {
      return AveraEmptyState(
        icon: Icons.cloud_off_rounded,
        title: '暂时无法加载收藏',
        subtitle: _error,
        actionLabel: '重试',
        onAction: () => _load(),
      );
    }
    if (_seg == 'film') {
      if (_films.isEmpty) {
        return const AveraEmptyState(icon: Icons.favorite_border_rounded, title: '还没有收藏影片');
      }
      return GridView.builder(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 28),
        itemCount: _films.length,
        gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
          crossAxisCount: 3,
          crossAxisSpacing: 10,
          mainAxisSpacing: 12,
          childAspectRatio: 0.49,
        ),
        itemBuilder: (_, i) => PosterCard(
          item: _films[i],
          onTap: () => Navigator.of(context)
              .push(
                MaterialPageRoute(
                  builder: (_) => DetailPage(
                    canonicalKey: _films[i].canonicalKey,
                    previewItem: _films[i],
                  ),
                ),
              )
              .then((_) {
            if (mounted && _seg == 'film') _load(silent: true);
          }),
        ),
      );
    }
    if (_seg == 'still') {
      if (_stills.isEmpty) {
        return const AveraEmptyState(icon: Icons.photo_outlined, title: '还没有收藏剧照');
      }
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [
          StillsWall(
            urls: _stills.map((e) => '${e['url'] ?? ''}').toList(),
            onPick: (i) {
              final ck = '${_stills[i]['canonical_key'] ?? ''}';
              if (ck.isNotEmpty) {
                Navigator.of(context).push(
                  MaterialPageRoute(builder: (_) => DetailPage(canonicalKey: ck)),
                );
              }
            },
          ),
        ],
      );
    }
    if (_seg == 'actor') {
      if (_actors.isEmpty) {
        return const AveraEmptyState(icon: Icons.person_outline_rounded, title: '还没有收藏演员');
      }
      return ListView.separated(
        padding: const EdgeInsets.all(16),
        itemCount: _actors.length,
        separatorBuilder: (_, _) => const SizedBox(height: 8),
        itemBuilder: (_, i) {
          final a = _actors[i];
          return ListTile(
            tileColor: pal.card,
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
            title: Text(a.name, style: const TextStyle(color: AveraTokens.textPrimary)),
            subtitle: Text('${a.count} 部作品', style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
            trailing: const Icon(Icons.chevron_right_rounded, color: AveraTokens.textFaint),
            onTap: () => Navigator.of(context).push(
              MaterialPageRoute(builder: (_) => ActorDetailPage(actorId: a.id, actorName: a.name)),
            ),
          );
        },
      );
    }
    if (_facets.isEmpty) {
      return const AveraEmptyState(icon: Icons.bookmark_border_rounded, title: '该分类下暂无收藏');
    }
    return ListView.separated(
      padding: const EdgeInsets.all(16),
      itemCount: _facets.length,
      separatorBuilder: (_, _) => const SizedBox(height: 8),
      itemBuilder: (_, i) {
        final f = _facets[i];
        return ListTile(
          tileColor: pal.card,
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          title: Text(f.name, style: const TextStyle(color: AveraTokens.textPrimary)),
          subtitle: Text('${f.count} 部作品', style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
        );
      },
    );
  }
}

/// Dynamic Smart Collections & Moment Playlists Page.
class PlaylistsPage extends StatefulWidget {
  const PlaylistsPage({super.key});

  @override
  State<PlaylistsPage> createState() => _PlaylistsPageState();
}

class _PlaylistsPageState extends State<PlaylistsPage>
    with WidgetsBindingObserver {
  static const List<String> _tabLabels = ['我的片单', '片段精选'];
  static const List<String> _emptyTitles = ['暂无片单', '暂无片段精选'];
  static const List<String> _emptySubtitles = [
    '从首页「今日策划片单」一键收藏，或手动创建的片单都会统一显示在这里。',
    '在作品详情或播放器中收藏章节与片段后，会整理在这里。',
  ];

  int _seg = 0; // 0: 我的片单（统一收口）, 1: 片段精选
  String _loadedScopeKey = '';
  bool _inForeground = true;
  int _epoch = 0;
  int _playSeq = 0;
  int _expandedPlaylistId = 0;
  static const int _pageSize = 12;
  int _visibleEntries = _pageSize;
  String _playingKey = '';
  String _playNotice = '';
  bool _confirmingRemove = false;
  final Set<String> _removingKeys = <String>{};

  final List<int> _tabSeq = [0, 0];
  final List<bool> _tabLoading = [false, false];
  final List<bool> _tabLoaded = [false, false];
  final List<String> _tabError = ['', ''];
  final List<int> _tabStatus = [0, 0];
  final List<List<Map<String, dynamic>>> _tabItems = [const [], const []];

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  bool _tabAlive(int epoch, String scope, int seg, int seq) {
    if (!mounted || epoch != _epoch || seq != _tabSeq[seg]) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && _scopeKey(app) == scope;
  }

  bool _actionAlive(int epoch, String scope) {
    if (!mounted || !_inForeground || epoch != _epoch) return false;
    final route = ModalRoute.of(context);
    if (route != null && !route.isCurrent) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && _scopeKey(app) == scope;
  }

  static int? _strictIntVal(dynamic v) {
    if (v is int) return v;
    if (v is num && v.isFinite && v.toInt() == v) return v.toInt();
    return null;
  }

  static String _trimStr(dynamic v) => v is String ? v.trim() : '';

  static bool _isQuickSave(dynamic v) =>
      v == true || (v is num && v.isFinite && v.toInt() == 1);

  static String _safeVersionLabel(dynamic raw) {
    final s = _trimStr(raw).replaceAll(RegExp(r'[\r\n]+'), ' ').trim();
    if (s.contains('://') || s.contains('\\\\') || s.startsWith('/') || RegExp(r'^[A-Za-z]:/').hasMatch(s)) return '';
    return s;
  }

  static List<Map<String, dynamic>> _playlistEntries(Map<String, dynamic> mp) {
    final raw = mp['items'];
    if (raw is! List) return const [];
    return raw.whereType<Map>().map((e) => Map<String, dynamic>.from(e)).toList();
  }

  static String _mapError(Object err, String fallback, {bool forDelete = false}) {
    if (err is ApiException) {
      final c = err.statusCode;
      if (c == 401) return '登录状态已失效，请重新登录后再试。';
      if (c == 403) return forDelete ? '当前账号无权移出这条收藏记录。' : '当前账号无权查看这部分清单。';
      if (c == 404) return forDelete ? '这条记录可能已被移出，请下拉刷新核对。' : '当前服务端版本暂不支持该清单接口。';
      if (c == 405 || c == 501) return '当前服务端版本暂不支持该功能，请升级后再试。';
      if (c == 408 || c == 504) return '请求超时，请检查网络后重试。';
      if (c == 429) return '操作过于频繁，请稍后再试。';
      if (c >= 500) return '服务端暂时繁忙，请稍后重试。';
    }
    return fallback;
  }

  static String _playReason(String reason) {
    if (reason == 'offline') return '原文件当前离线，暂不可直接回看，可前往作品详情查看其他版本。';
    if (reason == 'changed') return '片源版本已变动，不自动播放，请前往作品详情手动选择版本。';
    if (reason == 'unknown' || reason == 'unmatched' || reason == 'unassigned') {
      return '无法确认原版本位置，不自动播放，请前往作品详情手动选择版本。';
    }
    if (reason == 'forbidden' || reason == 'unauthorized') return '当前账号无权打开该片段。';
    return '暂时无法直接定位回看，请刷新后重试，或到作品详情手动选择版本。';
  }

  void _resetState() {
    _epoch++;
    _playSeq++;
    for (var i = 0; i < 2; i++) {
      _tabSeq[i]++;
      _tabLoading[i] = false;
      _tabLoaded[i] = false;
      _tabError[i] = '';
      _tabStatus[i] = 0;
      _tabItems[i] = const [];
    }
    _expandedPlaylistId = 0;
    _playingKey = '';
    _playNotice = '';
    _confirmingRemove = false;
    _removingKeys.clear();
  }

  void _scheduleLoadAll() {
    for (var i = 0; i < 2; i++) {
      _tabLoading[i] = true;
    }
    final epoch = _epoch;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && epoch == _epoch) _loadAll();
    });
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      if (app.isLoggedIn) _scheduleLoadAll();
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _resetState();
      if (app.isLoggedIn) _scheduleLoadAll();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) {
      _inForeground = false;
      _playSeq++;
      if (mounted && _playingKey.isNotEmpty) setState(() => _playingKey = '');
      return;
    }
    _inForeground = true;
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKey(app);
    if (_loadedScopeKey != nextScope) {
      setState(() {
        _loadedScopeKey = nextScope;
        _resetState();
        if (app.isLoggedIn) {
          for (var i = 0; i < 2; i++) {
            _tabLoading[i] = true;
          }
        }
      });
      if (app.isLoggedIn) _loadAll();
    } else if (app.isLoggedIn &&
        !_tabLoaded[_seg] &&
        !_tabLoading[_seg] &&
        _tabError[_seg].isEmpty &&
        _tabStatus[_seg] == 0) {
      _loadTab(_seg);
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _resetState();
    super.dispose();
  }

  Future<void> _loadAll() => Future.wait([_loadTab(0), _loadTab(1)]);

  Future<void> _loadTab(int seg, {bool silent = false}) async {
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final epoch = _epoch;
    final scope = _scopeKey(app);
    final seq = ++_tabSeq[seg];
    setState(() {
      if (!silent || !_tabLoaded[seg]) _tabLoading[seg] = true;
      _tabError[seg] = '';
      if (!silent) _tabStatus[seg] = 0;
    });
    try {
      final List<Map<String, dynamic>> list;
      if (seg == 0) {
        final results = await Future.wait([
          app.api.getJson('/api/v1/collections/smart').catchError((_) => <String, dynamic>{'items': const []}),
          app.api.getJson('/api/v1/collections'),
        ]);
        if (!_tabAlive(epoch, scope, seg, seq)) return;
        final smartList = ((results[0]['items'] as List?) ?? const [])
            .whereType<Map>()
            .map((e) => <String, dynamic>{...Map<String, dynamic>.from(e), '_auto_updating': true})
            .toList();
        final staticList = ((results[1]['items'] as List?) ?? const [])
            .whereType<Map>()
            .map((e) => <String, dynamic>{...Map<String, dynamic>.from(e), '_auto_updating': false})
            .toList();
        list = [...smartList, ...staticList];
      } else {
        final res = await app.api.getJson('/api/v1/collections/moments');
        if (!_tabAlive(epoch, scope, seg, seq)) return;
        if ((res.containsKey('raw') && !res.containsKey('items')) ||
            (res.containsKey('items') && res['items'] is! List)) {
          throw const FormatException('invalid payload');
        }
        final rawItems = res['items'] as List?;
        if (rawItems == null) {
          throw const FormatException('missing items');
        }
        list = rawItems
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
      }
      setState(() {
        _tabItems[seg] = list;
        _tabLoaded[seg] = true;
        _tabLoading[seg] = false;
        _tabError[seg] = '';
        _tabStatus[seg] = 0;
        if (seg == 1 && _expandedPlaylistId > 0) {
          final exists = list.any((mp) => _strictIntVal(mp['id']) == _expandedPlaylistId);
          if (!exists) {
            _expandedPlaylistId = 0;
            _playSeq++;
            _playingKey = '';
            _playNotice = '';
          }
        }
      });
    } catch (err) {
      if (!_tabAlive(epoch, scope, seg, seq)) return;
      final code = err is ApiException ? err.statusCode : 0;
      setState(() {
        _tabLoading[seg] = false;
        if (code == 401 || code == 403) {
          _tabItems[seg] = const [];
          _tabLoaded[seg] = false;
          _tabStatus[seg] = code;
          _tabError[seg] = '';
          if (seg == 1) {
            _expandedPlaylistId = 0;
            _playSeq++;
            _playingKey = '';
            _playNotice = '';
          }
        } else {
          _tabStatus[seg] = 0;
          _tabError[seg] = _mapError(err, '请检查网络连接后重试。');
        }
      });
    }
  }

  void _selectSeg(int nextSeg) {
    if (_seg == nextSeg) return;
    _playSeq++;
    setState(() {
      _seg = nextSeg;
      _playingKey = '';
      _playNotice = '';
    });
    final app = AveraAppScope.of(context);
    if (app.isLoggedIn && !_tabLoaded[nextSeg] && !_tabLoading[nextSeg]) {
      _loadTab(nextSeg);
    }
  }

  void _toggleMomentPlaylist(int playlistId) {
    if (playlistId <= 0) return;
    _playSeq++;
    setState(() {
      _expandedPlaylistId = _expandedPlaylistId == playlistId ? 0 : playlistId;
      _visibleEntries = _pageSize;
      _playingKey = '';
      _playNotice = '';
    });
  }

  void _openDetail(String canonicalKey) {
    final ck = canonicalKey.trim();
    if (ck.isEmpty) return;
    _playSeq++;
    if (_playingKey.isNotEmpty) setState(() => _playingKey = '');
    Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => DetailPage(canonicalKey: ck)),
    );
  }

  Future<void> _playMomentItem(int playlistId, Map<String, dynamic> seg) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || _playingKey.isNotEmpty || _seg != 1) return;
    final segId = _strictIntVal(seg['id']);
    final itemId = _strictIntVal(seg['item_id']);
    final kind = _trimStr(seg['moment_kind']);
    final startMs = _strictIntVal(seg['start_ms']);
    final sourceId = parseSavedRangeSourceId(_trimStr(seg['file_key']));
    final status = _trimStr(seg['version_status']);
    final ck = _trimStr(seg['canonical_key']);
    if (playlistId <= 0 ||
        segId == null ||
        segId <= 0 ||
        itemId == null ||
        itemId <= 0 ||
        (kind != 'chapter' && kind != 'segment') ||
        startMs == null ||
        startMs < 0 ||
        sourceId == null ||
        sourceId <= 0 ||
        status != 'matched' ||
        ck.isEmpty) {
      return;
    }
    final key = '$playlistId:$segId';
    if (_removingKeys.contains(key)) return;

    final epoch = _epoch;
    final scope = _scopeKey(app);
    final seq = ++_playSeq;
    setState(() {
      _playingKey = key;
      _playNotice = '';
    });

    try {
      final res = await app.api.postJson(
        '/api/v1/memories/$itemId/play',
        body: {'kind': kind, 'id': segId, 'source_id': sourceId, 'ms': startMs},
      );
      if (!_actionAlive(epoch, scope) ||
          seq != _playSeq ||
          _seg != 1 ||
          _expandedPlaylistId != playlistId ||
          _removingKeys.contains(key)) {
        return;
      }
      final stillHasItem = _tabItems[1].any(
        (mp) =>
            _strictIntVal(mp['id']) == playlistId &&
            _playlistEntries(mp).any(
              (e) =>
                  _strictIntVal(e['id']) == segId &&
                  _strictIntVal(e['item_id']) == itemId &&
                  _strictIntVal(e['start_ms']) == startMs &&
                  e['file_key'] == 'f$sourceId' && e['version_status'] == 'matched' &&
                  e['moment_kind'] == kind && e['canonical_key'] == ck,
            ),
      );
      if (!stillHasItem) {
        setState(() => _playingKey = '');
        return;
      }
      final sid = res['source_id'];
      final rms = res['ms'];
      final ok =
          res['ok'] == true &&
          sid is num &&
          sid.isFinite &&
          sid.toInt() == sid &&
          sid.toInt() == sourceId &&
          rms is num &&
          rms.isFinite &&
          rms.toInt() == rms &&
          rms.toInt() == startMs;
      if (ok && mounted) {
        _playSeq++;
        setState(() => _playingKey = '');
        Navigator.of(context).push(
          MaterialPageRoute(
            builder: (_) => DetailPage(
              canonicalKey: ck,
              initialFileKey: 'f$sourceId',
              initialStartSec: startMs / 1000,
              autoPlayOnEnter: true,
            ),
          ),
        );
      } else {
        setState(() {
          _playingKey = '';
          _playNotice = _playReason(_trimStr(res['reason']));
        });
      }
    } catch (err) {
      if (!_actionAlive(epoch, scope) ||
          seq != _playSeq ||
          _seg != 1 ||
          _expandedPlaylistId != playlistId) {
        return;
      }
      final msg =
          err is ApiException && (err.statusCode == 401 || err.statusCode == 403)
              ? (err.statusCode == 401 ? '登录状态已失效，请重新登录后再试。' : '当前账号无权打开该片段。')
              : _playReason('');
      setState(() {
        _playingKey = '';
        _playNotice = msg;
      });
    }
  }

  Future<void> _removeMomentItem(int playlistId, Map<String, dynamic> seg) async {
    final app = AveraAppScope.of(context);
    final segId = _strictIntVal(seg['id']);
    if (!app.isLoggedIn || playlistId <= 0 || segId == null || segId <= 0) return;
    final key = '$playlistId:$segId';
    if (_confirmingRemove || _removingKeys.contains(key)) return;

    if (_playingKey.isNotEmpty) {
      _playSeq++;
      setState(() => _playingKey = '');
    }

    final epoch = _epoch;
    final scope = _scopeKey(app);
    _confirmingRemove = true;
    String? choice;
    try {
      choice = await showSavedRangeNoticeSheet(
        context: context,
        title: '移出这条收藏记录？',
        message: '只移出此条记录，原视频和整片收藏保留。',
        primaryLabel: '确认移出',
        primaryAction: 'confirm',
      );
    } finally {
      _confirmingRemove = false;
    }

    if (choice != 'confirm') return;
    if (!_actionAlive(epoch, scope) ||
        _seg != 1 ||
        _expandedPlaylistId != playlistId ||
        _removingKeys.contains(key)) {
      return;
    }

    setState(() {
      _removingKeys.add(key);
      _playNotice = '';
    });

    try {
      final res = await app.api.deleteJson(
        '/api/v1/collections/moments/$playlistId/items/$segId',
      );
      if (!mounted || epoch != _epoch) return;
      final currentApp = AveraAppScope.of(context);
      if (!currentApp.isLoggedIn || _scopeKey(currentApp) != scope) return;

      final confirmed = res['ok'] == true && res['removed'] == 1;
      if (!confirmed) {
        setState(() {
          _removingKeys.remove(key);
          _playNotice = '服务端未确认移出结果，请刷新页面核对。';
        });
        return;
      }

      setState(() {
        _removingKeys.remove(key);
        _tabItems[1] = _tabItems[1].map((mp) {
          if (_strictIntVal(mp['id']) != playlistId) return mp;
          final nextEntries = _playlistEntries(mp)
              .where((e) => _strictIntVal(e['id']) != segId)
              .toList();
          return <String, dynamic>{...mp, 'items': nextEntries};
        }).toList();
      });
      await _loadTab(1, silent: true);
    } catch (err) {
      if (!mounted || epoch != _epoch) return;
      final currentApp = AveraAppScope.of(context);
      if (!currentApp.isLoggedIn || _scopeKey(currentApp) != scope) return;
      setState(() {
        _removingKeys.remove(key);
        _playNotice = _mapError(err, '移出失败，请检查网络后重试。', forDelete: true);
      });
    }
  }

  Widget _chip(
    String text,
    AveraPalette pal, {
    bool accent = false,
    Color? fg,
    Color? bg,
    Color? border,
    bool bold = false,
  }) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 7.5, vertical: 2.5),
    decoration: BoxDecoration(
      color: bg ?? (accent ? pal.accent.withValues(alpha: 0.18) : pal.cardHi),
      borderRadius: BorderRadius.circular(AveraTokens.rPill),
      border: Border.all(
        color: border ?? (accent ? pal.ink.withValues(alpha: 0.42) : AveraTokens.stroke),
        width: 0.5,
      ),
    ),
    child: Text(
      text,
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
      style: TextStyle(
        fontSize: 11,
        fontWeight: bold ? FontWeight.w600 : FontWeight.normal,
        color: fg ?? (accent ? pal.ink : AveraTokens.textDim),
        fontFeatures: const [FontFeature.tabularFigures()],
      ),
    ),
  );

  Widget _pillBtn(
    String label,
    AveraPalette pal, {
    bool accent = false,
    bool enabled = true,
    VoidCallback? onTap,
  }) => Opacity(
    opacity: enabled ? 1.0 : 0.45,
    child: GestureDetector(
      onTap: enabled ? onTap : null,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 5.5),
        decoration: BoxDecoration(
          color: accent ? pal.accent.withValues(alpha: 0.18) : pal.cardHi,
          borderRadius: BorderRadius.circular(AveraTokens.rPill),
          border: Border.all(
            color: accent ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
            width: 0.6,
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 11.5,
            fontWeight: FontWeight.w500,
            color: accent ? pal.ink : (enabled ? AveraTokens.textPrimary : AveraTokens.textFaint),
          ),
        ),
      ),
    ),
  );

  Widget _buildSimplePlaylistCard(Map<String, dynamic> item, AveraPalette pal) {
    final name = _trimStr(item['name']);
    final desc = _trimStr(item['description']);
    final autoUpdating = item['_auto_updating'] == true;
    final count = _strictIntVal(item['matched_count']) ??
        _strictIntVal(item['match_count']) ??
        _strictIntVal(item['count']) ??
        _strictIntVal(item['n']);
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(color: AveraTokens.stroke),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  name.isNotEmpty ? name : '未命名片单',
                  style: const TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
              ),
              if (autoUpdating)
                Container(
                  margin: const EdgeInsets.only(left: 6),
                  padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                  decoration: BoxDecoration(
                    color: const Color(0x2634D399),
                    borderRadius: BorderRadius.circular(99),
                    border: Border.all(color: const Color(0x5534D399), width: 0.6),
                  ),
                  child: const Text(
                    '自动更新',
                    style: TextStyle(fontSize: 10, color: Color(0xFF6EE7B7), fontWeight: FontWeight.w500),
                  ),
                ),
              if (count != null)
                Padding(
                  padding: const EdgeInsets.only(left: 8),
                  child: Text(
                    '$count 部',
                    style: TextStyle(fontSize: 12, color: pal.ink),
                  ),
                ),
            ],
          ),
          if (desc.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(desc, style: const TextStyle(fontSize: 12, color: AveraTokens.textDim)),
          ],
        ],
      ),
    );
  }

  Widget _buildMomentEntryCard(
    int playlistId,
    Map<String, dynamic> seg,
    AveraPalette pal,
    LinearGradient ctaGrad,
  ) {
    final segId = _strictIntVal(seg['id']);
    final itemId = _strictIntVal(seg['item_id']);
    final kind = _trimStr(seg['moment_kind']);
    final ck = _trimStr(seg['canonical_key']);
    final number = _trimStr(seg['number']);
    final title = _trimStr(seg['title']);
    final label = _trimStr(seg['label']);
    final quoteText = _trimStr(seg['quote_text']);
    final startMs = _strictIntVal(seg['start_ms']);
    final endMs = _strictIntVal(seg['end_ms']);
    final sourceId = parseSavedRangeSourceId(_trimStr(seg['file_key']));
    final fileLabel = _safeVersionLabel(seg['file_label']);
    final versionStatus = _trimStr(seg['version_status']);

    final isChapter = kind == 'chapter';
    final isSegment = kind == 'segment';
    final kindLabel = isChapter ? '章节' : (isSegment ? '片段' : '标记');
    final timeText = (startMs != null && startMs >= 0)
        ? ((endMs != null && endMs > startMs)
            ? formatSavedRangeMs(startMs, endMs)
            : formatSavedClockMs(startMs))
        : '时间待确认';

    final canPlay =
        versionStatus == 'matched' &&
        (isChapter || isSegment) &&
        segId != null &&
        segId > 0 &&
        itemId != null &&
        itemId > 0 &&
        startMs != null &&
        startMs >= 0 &&
        sourceId != null &&
        sourceId > 0 &&
        ck.isNotEmpty;

    final canRemove = playlistId > 0 && segId != null && segId > 0;
    final itemKey = canRemove ? '$playlistId:$segId' : '';
    final isPlaying = itemKey.isNotEmpty && _playingKey == itemKey;
    final isRemoving = itemKey.isNotEmpty && _removingKeys.contains(itemKey);

    final entryTitle = label.isNotEmpty
        ? label
        : (isChapter ? '收藏章节' : (isSegment ? '收藏片段' : '收藏记录'));
    final workLine = [
      if (title.isNotEmpty) title,
      if (number.isNotEmpty && number != title) number,
    ].join(' · ');
    final statusBadge = versionStatus == 'unmatched'
        ? '原版本不可用'
        : (versionStatus == 'unassigned' ? '未指定版本' : '版本待确认');
    final versionLine = fileLabel.isNotEmpty
        ? fileLabel
        : (versionStatus == 'unassigned'
            ? '版本：未指定'
            : (versionStatus == 'unmatched'
                ? '版本：原版本未匹配'
                : (canPlay ? '版本：已匹配' : '版本：待确认')));

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: AveraTokens.bgRoot.withValues(alpha: 0.45),
        borderRadius: BorderRadius.circular(AveraTokens.rImg),
        border: Border.all(color: AveraTokens.stroke, width: 0.5),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              _chip(
                kindLabel,
                pal,
                bold: true,
                fg: isChapter ? AveraTokens.gold : (isSegment ? pal.ink : AveraTokens.textDim),
                bg: isChapter
                    ? AveraTokens.gold.withValues(alpha: 0.2)
                    : (isSegment ? pal.accent.withValues(alpha: 0.2) : pal.cardHi),
                border: isChapter
                    ? AveraTokens.gold.withValues(alpha: 0.45)
                    : (isSegment ? pal.ink.withValues(alpha: 0.42) : AveraTokens.stroke),
              ),
              Text(
                timeText,
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                  color: pal.ink,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
              if (!canPlay) _chip(statusBadge, pal),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            entryTitle,
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w600,
              color: AveraTokens.textPrimary,
              height: 1.35,
            ),
          ),
          if (quoteText.isNotEmpty && quoteText != entryTitle) ...[
            const SizedBox(height: 4),
            Text(
              quoteText,
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim, height: 1.4),
            ),
          ],
          if (workLine.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              workLine,
              style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim, height: 1.35),
            ),
          ],
          const SizedBox(height: 3),
          Text(
            versionLine,
            style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint, height: 1.35),
          ),
          if (!canPlay) ...[
            const SizedBox(height: 4),
            const Text(
              '当前版本暂不可直接回看，可到作品详情手动选择版本。',
              style: TextStyle(fontSize: 11, color: AveraTokens.textFaint, height: 1.35),
            ),
          ],
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              if (canPlay)
                Opacity(
                  opacity: (_playingKey.isNotEmpty || isRemoving) ? 0.55 : 1.0,
                  child: GestureDetector(
                    onTap: (_playingKey.isNotEmpty || isRemoving)
                        ? null
                        : () => _playMomentItem(playlistId, seg),
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 5),
                      decoration: BoxDecoration(
                        gradient: ctaGrad,
                        borderRadius: BorderRadius.circular(AveraTokens.rPill),
                      ),
                      child: Text(
                        isPlaying ? '定位中…' : '回看',
                        style: TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w600,
                          color: pal.onAccent,
                        ),
                      ),
                    ),
                  ),
                )
              else if (ck.isNotEmpty)
                _pillBtn(
                  '去详情选版本',
                  pal,
                  accent: true,
                  enabled: !isRemoving,
                  onTap: () => _openDetail(ck),
                ),
              if (canPlay && ck.isNotEmpty)
                _pillBtn('作品详情', pal, enabled: !isRemoving, onTap: () => _openDetail(ck)),
              if (canRemove)
                _pillBtn(
                  isRemoving ? '移出中…' : '移出',
                  pal,
                  enabled: !isRemoving && !_confirmingRemove,
                  onTap: () => _removeMomentItem(playlistId, seg),
                ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildMomentPlaylistCard(
    Map<String, dynamic> mp,
    AveraPalette pal,
    LinearGradient ctaGrad,
  ) {
    final mpId = _strictIntVal(mp['id']) ?? 0;
    final name = _trimStr(mp['name']);
    final desc = _trimStr(mp['description']);
    final quickSave = _isQuickSave(mp['quick_save']);
    final entries = _playlistEntries(mp);
    final expanded = mpId > 0 && _expandedPlaylistId == mpId;
    final visible = entries.length < _visibleEntries ? entries.length : _visibleEntries;

    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(
          color: expanded ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          GestureDetector(
            onTap: mpId > 0 ? () => _toggleMomentPlaylist(mpId) : null,
            behavior: HitTestBehavior.opaque,
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        name.isNotEmpty ? name : '未命名片段精选',
                        style: const TextStyle(
                          fontSize: 15,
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
                          if (quickSave) _chip('默认收藏', pal, accent: true),
                          _chip('${entries.length} 条', pal),
                        ],
                      ),
                      if (desc.isNotEmpty) ...[
                        const SizedBox(height: 6),
                        Text(
                          desc,
                          style: const TextStyle(
                            fontSize: 12,
                            color: AveraTokens.textDim,
                            height: 1.4,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                if (mpId > 0) ...[
                  const SizedBox(width: 8),
                  Padding(
                    padding: const EdgeInsets.only(top: 2),
                    child: Icon(
                      expanded ? Icons.expand_less_rounded : Icons.expand_more_rounded,
                      size: 20,
                      color: expanded ? pal.ink : AveraTokens.textFaint,
                    ),
                  ),
                ],
              ],
            ),
          ),
          if (expanded) ...[
            const SizedBox(height: 10),
            const Divider(height: 1, thickness: 0.5, color: AveraTokens.stroke),
            const SizedBox(height: 10),
            if (entries.isEmpty)
              const Text(
                '该清单里还没有收藏的章节或片段。',
                style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
              )
            else
              for (var i = 0; i < visible; i++) ...[
                _buildMomentEntryCard(mpId, entries[i], pal, ctaGrad),
                if (i < visible - 1) const SizedBox(height: 8),
              ],
            if (entries.length > visible) ...[
              const SizedBox(height: 8),
              _pillBtn('再看一些', pal, onTap: () => setState(() => _visibleEntries += _pageSize)),
            ],
            if (_playNotice.isNotEmpty) ...[
              const SizedBox(height: 8),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
                decoration: BoxDecoration(
                  color: pal.cardHi,
                  borderRadius: BorderRadius.circular(AveraTokens.rImg),
                  border: Border.all(color: AveraTokens.stroke, width: 0.5),
                ),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Expanded(
                      child: Text(
                        _playNotice,
                        style: const TextStyle(
                          fontSize: 11.5,
                          color: AveraTokens.textDim,
                          height: 1.4,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    GestureDetector(
                      onTap: () => setState(() => _playNotice = ''),
                      behavior: HitTestBehavior.opaque,
                      child: const Padding(
                        padding: EdgeInsets.all(2),
                        child: Icon(Icons.close_rounded, size: 14, color: AveraTokens.textFaint),
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ],
        ],
      ),
    );
  }

  Widget _buildTabBody(AveraAppState app, AveraPalette pal, LinearGradient ctaGrad) {
    if (!app.isLoggedIn) {
      return const AveraEmptyState(
        icon: Icons.lock_outline_rounded,
        title: '请先登录账号',
        subtitle: '登录后可查看片单与片段精选。',
      );
    }

    final seg = _seg;
    final items = _tabItems[seg];
    final loading = _tabLoading[seg];
    final loaded = _tabLoaded[seg];
    final error = _tabError[seg];
    final status = _tabStatus[seg];

    if (loading && !loaded && items.isEmpty) {
      return Center(child: CircularProgressIndicator(color: pal.accent));
    }

    Widget wrapRefreshable(Widget child) => RefreshIndicator(
      color: pal.accent,
      onRefresh: () => _loadTab(seg, silent: true),
      child: LayoutBuilder(
        builder: (_, constraints) => SingleChildScrollView(
          physics: const AlwaysScrollableScrollPhysics(),
          child: ConstrainedBox(
            constraints: BoxConstraints(minHeight: constraints.maxHeight),
            child: child,
          ),
        ),
      ),
    );

    if (status == 401 || status == 403) {
      return wrapRefreshable(
        AveraEmptyState(
          icon: Icons.lock_outline_rounded,
          title: status == 401 ? '登录状态已失效' : '暂无查看权限',
          subtitle: status == 401 ? '请重新登录后再查看这部分清单。' : '当前账号无权查看这部分清单，请核对账号权限。',
          actionLabel: '重试',
          onAction: () => _loadTab(seg),
        ),
      );
    }

    if (error.isNotEmpty && items.isEmpty) {
      return wrapRefreshable(
        AveraEmptyState(
          icon: Icons.cloud_off_rounded,
          title: '暂时无法加载清单',
          subtitle: error,
          actionLabel: '重试',
          onAction: () => _loadTab(seg),
        ),
      );
    }

    if (items.isEmpty) {
      return wrapRefreshable(
        AveraEmptyState(
          icon: Icons.playlist_play_rounded,
          title: _emptyTitles[seg],
          subtitle: _emptySubtitles[seg],
        ),
      );
    }

    final bottomInset = MediaQuery.paddingOf(context).bottom;
    return RefreshIndicator(
      color: pal.accent,
      onRefresh: () => _loadTab(seg, silent: true),
      child: ListView.separated(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: EdgeInsets.fromLTRB(AveraTokens.pagePad, 4, AveraTokens.pagePad, 16 + bottomInset),
        itemCount: items.length,
        separatorBuilder: (_, _) => const SizedBox(height: 10),
        itemBuilder: (_, i) => seg == 1
            ? _buildMomentPlaylistCard(items[i], pal, ctaGrad)
            : _buildSimplePlaylistCard(items[i], pal),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final theme = AveraThemeScope.of(context);
    final pal = theme.palette;
    final ctaGrad = theme.ctaGradient();
    final danger = Theme.of(context).colorScheme.error;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            const NavHeader(title: '我的片单与片段精选', subtitle: '收藏与自动更新片单统一收纳 · 片段回看'),
            Padding(
              padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 0, AveraTokens.pagePad, 10),
              child: SizedBox(
                width: double.infinity,
                child: Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: List.generate(_tabLabels.length, (i) {
                    return GlassCapsule(
                      label: _tabLabels[i],
                      active: _seg == i,
                      onTap: () => _selectSeg(i),
                    );
                  }),
                ),
              ),
            ),
            if (app.isLoggedIn && _tabError[_seg].isNotEmpty && _tabItems[_seg].isNotEmpty)
              Padding(
                padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 0, AveraTokens.pagePad, 8),
                child: Row(
                  children: [
                    Expanded(
                      child: Text(
                        _tabError[_seg],
                        style: TextStyle(fontSize: 12, color: danger),
                      ),
                    ),
                    const SizedBox(width: 8),
                    _pillBtn('重试', pal, onTap: () => _loadTab(_seg, silent: true)),
                  ],
                ),
              ),
            Expanded(child: _buildTabBody(app, pal, ctaGrad)),
          ],
        ),
      ),
    );
  }
}

/// Tier List Page (1:1 from amane-hap TierPage.ets — S/A/B/C/D 5 tiers across 6 kinds).
class TierPage extends StatefulWidget {
  const TierPage({super.key});

  @override
  State<TierPage> createState() => _TierPageState();
}

class _TierPageState extends State<TierPage> {
  String _kind = 'film';
  bool _loading = true;
  bool _generating = false;
  String _title = '';
  List<Map<String, dynamic>> _tiers = const [];

  static const _tierColors = [
    Color(0xFFFF5A7A),
    Color(0xFFFFB347),
    Color(0xFF7BC98A),
    Color(0xFF5FC9C0),
    Color(0xFF6FA8DC),
  ];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    setState(() => _loading = true);
    try {
      final res = await app.api.getJson('/api/v1/tier/current');
      final data = (res['data'] as Map<String, dynamic>?) ?? const {};
      if (mounted) {
        setState(() {
          _title = '${data['title'] ?? data['summary'] ?? '个人天梯榜'}';
          _tiers = ((data['tiers'] as List?) ?? const [])
              .whereType<Map<String, dynamic>>()
              .toList();
          _loading = false;
        });
      }
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _generate() async {
    final app = AveraAppScope.of(context);
    setState(() => _generating = true);
    try {
      await app.api.postJson('/api/v1/tier/generate', body: {
        'kinds': [_kind],
        'include_unrated': false,
      });
      await _load();
    } catch (_) {}
    if (mounted) setState(() => _generating = false);
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    const kinds = [('film', '影片'), ('actor', '演员'), ('director', '导演'), ('studio', '片商'), ('tag', '标签'), ('series', '系列')];

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(
              title: '个人天梯榜',
              subtitle: _title,
              trailing: GlassPrimaryButton(
                label: '一键生成',
                height: 34,
                busy: _generating,
                onTap: _generate,
              ),
            ),
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
              child: Row(
                children: kinds.map((k) {
                  return Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: GlassCapsule(
                      label: k.$2,
                      active: _kind == k.$1,
                      fontSize: 11.5,
                      onTap: () => setState(() => _kind = k.$1),
                    ),
                  );
                }).toList(),
              ),
            ),
            Expanded(
              child: _loading
                  ? Center(child: CircularProgressIndicator(color: pal.accent))
                  : _tiers.isEmpty
                      ? AveraEmptyState(
                          icon: Icons.leaderboard_outlined,
                          title: '还没有生成天梯榜',
                          subtitle: '给喜爱的影片或演员打分后，点右上角即可一键生成 S/A/B/C 分级榜。',
                          actionLabel: '立即生成',
                          onAction: _generate,
                        )
                      : ListView.separated(
                          padding: const EdgeInsets.all(16),
                          itemCount: _tiers.length,
                          separatorBuilder: (_, _) => const SizedBox(height: 8),
                          itemBuilder: (_, i) {
                            final row = _tiers[i];
                            final items = ((row['items'] as List?) ?? const [])
                                .whereType<Map<String, dynamic>>()
                                .toList();
                            final col = _tierColors[i % _tierColors.length];
                            return Container(
                              height: 92,
                              decoration: BoxDecoration(
                                color: pal.card,
                                borderRadius: BorderRadius.circular(12),
                                border: Border.all(color: AveraTokens.stroke),
                              ),
                              clipBehavior: Clip.antiAlias,
                              child: Row(
                                children: [
                                  Container(
                                    width: 56,
                                    color: col.withValues(alpha: 0.25),
                                    alignment: Alignment.center,
                                    child: Text(
                                      '${row['title'] ?? 'T${5 - i}'}',
                                      textAlign: TextAlign.center,
                                      style: TextStyle(
                                        fontSize: 12,
                                        fontWeight: FontWeight.bold,
                                        color: col,
                                      ),
                                    ),
                                  ),
                                  Expanded(
                                    child: ListView.separated(
                                      scrollDirection: Axis.horizontal,
                                      padding: const EdgeInsets.all(8),
                                      itemCount: items.length,
                                      separatorBuilder: (_, _) => const SizedBox(width: 6),
                                      itemBuilder: (_, j) {
                                        final it = items[j];
                                        return ClipRRect(
                                          borderRadius: BorderRadius.circular(6),
                                          child: AveraCachedImage(
                                            url: app.api.resolveUrl('${it['image'] ?? ''}'),
                                            width: 54,
                                            height: 76,
                                          ),
                                        );
                                      },
                                    ),
                                  ),
                                ],
                              ),
                            );
                          },
                        ),
            ),
          ],
        ),
      ),
    );
  }
}

/// 14-Report Watch Statistics & Annual Report Page (1:1 from amane-hap StatsPage.ets).
class StatsPage extends StatefulWidget {
  const StatsPage({super.key});

  @override
  State<StatsPage> createState() => _StatsPageState();
}

class _StatsPageState extends State<StatsPage> {
  bool _loading = true;
  Map<String, dynamic> _overview = const {};
  List<Map<String, dynamic>> _trendWeeks = const [];
  List<Map<String, dynamic>> _topActors = const [];
  Map<String, dynamic> _taste = const {};
  Map<String, dynamic> _annual = const {};

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    setState(() => _loading = true);
    try {
      final res = await Future.wait([
        app.api.getJson('/api/v1/stats/overview').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/stats/trend').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/stats/top', query: {'kind': 'actor'}).catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/ai/taste').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/stats/annual').catchError((_) => <String, dynamic>{}),
      ]);
      if (!mounted) return;
      setState(() {
        _overview = (res[0]['data'] as Map<String, dynamic>?) ?? const {};
        _trendWeeks = ((res[1]['data']?['weeks'] as List?) ?? const [])
            .whereType<Map<String, dynamic>>()
            .toList();
        _topActors = ((res[2]['data']?['items'] as List?) ?? const [])
            .whereType<Map<String, dynamic>>()
            .toList();
        _taste = res[3];
        _annual = (res[4]['data'] as Map<String, dynamic>?) ?? res[4];
        _loading = false;
      });
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final films = (_overview['films'] as num?)?.toInt() ?? 0;
    final secs = (_overview['seconds'] as num?)?.toInt() ?? 0;
    final streak = (_overview['longest_streak'] as num?)?.toInt() ?? 0;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            const NavHeader(title: '观影统计与年度报告', subtitle: '14 项统计引擎 · 双维口味画像'),
            Expanded(
              child: _loading
                  ? Center(child: CircularProgressIndicator(color: pal.accent))
                  : ListView(
                      padding: const EdgeInsets.fromLTRB(16, 4, 16, 36),
                      children: [
                        Row(
                          children: [
                            _metricTile(pal, '累计观看', '$films 部'),
                            const SizedBox(width: 8),
                            _metricTile(pal, '累计时长', '${(secs / 3600).toStringAsFixed(1)} 小时'),
                            const SizedBox(width: 8),
                            _metricTile(pal, '最长连看', '$streak 天'),
                          ],
                        ),
                        const SizedBox(height: 16),
                        if (_trendWeeks.isNotEmpty) ...[
                          const SectionHead(title: '近 12 周观影趋势'),
                          const SizedBox(height: 10),
                          Container(
                            height: 136,
                            padding: const EdgeInsets.all(12),
                            decoration: BoxDecoration(
                              color: pal.card,
                              borderRadius: BorderRadius.circular(14),
                              border: Border.all(color: AveraTokens.stroke),
                            ),
                            child: Row(
                              crossAxisAlignment: CrossAxisAlignment.end,
                              children: _trendWeeks.take(12).map((w) {
                                final h = (w['hours'] as num?)?.toDouble() ?? 0;
                                final barH = (h * 18).clamp(6.0, 92.0);
                                return Expanded(
                                  child: Padding(
                                    padding: const EdgeInsets.symmetric(horizontal: 3),
                                    child: Column(
                                      mainAxisAlignment: MainAxisAlignment.end,
                                      children: [
                                        Container(
                                          height: barH,
                                          decoration: BoxDecoration(
                                            color: pal.accent,
                                            borderRadius: BorderRadius.circular(4),
                                          ),
                                        ),
                                        const SizedBox(height: 4),
                                        Text(
                                          '${w['week'] ?? ''}'.split('-').last,
                                          style: const TextStyle(fontSize: 8.5, color: AveraTokens.textFaint),
                                        ),
                                      ],
                                    ),
                                  ),
                                );
                              }).toList(),
                            ),
                          ),
                          const SizedBox(height: 16),
                        ],
                        if (_topActors.isNotEmpty) ...[
                          const SectionHead(title: '常看偏好榜'),
                          const SizedBox(height: 8),
                          for (final t in _topActors.take(8))
                            Container(
                              margin: const EdgeInsets.only(bottom: 6),
                              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                              decoration: BoxDecoration(
                                color: pal.card,
                                borderRadius: BorderRadius.circular(10),
                                border: Border.all(color: AveraTokens.stroke),
                              ),
                              child: Row(
                                children: [
                                  Expanded(
                                    child: Text(
                                      '${t['name'] ?? ''}',
                                      style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                                    ),
                                  ),
                                  Text(
                                    '${t['films'] ?? 0} 部 · ${((t['hours'] as num?)?.toDouble() ?? 0).toStringAsFixed(1)}h',
                                    style: TextStyle(fontSize: 11.5, color: pal.ink),
                                  ),
                                ],
                              ),
                            ),
                        ],
                        if (_taste.isNotEmpty || _annual.isNotEmpty) ...[
                          const SizedBox(height: 16),
                          const SectionHead(title: '年度观影简报 & 口味画像'),
                          const SizedBox(height: 8),
                          Container(
                            padding: const EdgeInsets.all(14),
                            decoration: BoxDecoration(
                              color: pal.card,
                              borderRadius: BorderRadius.circular(14),
                              border: Border.all(color: AveraTokens.stroke),
                            ),
                            child: Text(
                              '年度累计观影：${_annual['total_films'] ?? films} 部 · 完成率：${((_annual['finish_rate'] as num?)?.toDouble() ?? 0).toStringAsFixed(0)}%\n'
                              '双维口味标签：${((_taste['top_tags'] as List?) ?? const []).take(6).map((e) => e is Map ? e['name'] : e).join(" / ")}',
                              style: const TextStyle(
                                fontSize: 12.5,
                                height: 1.55,
                                color: AveraTokens.textDim,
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
    );
  }

  Widget _metricTile(AveraPalette pal, String label, String value) => Expanded(
        child: Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: AveraTokens.stroke),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(label, style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
              const SizedBox(height: 4),
              Text(
                value,
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: pal.ink),
              ),
            ],
          ),
        ),
      );
}
