import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/glass_kit.dart';
import '../widgets/poster_card.dart';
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

class _PlaylistsPageState extends State<PlaylistsPage> {
  int _seg = 0; // 0: 智能片单, 1: 片段精选, 2: 静态收藏夹
  bool _loading = true;
  List<Map<String, dynamic>> _smart = const [];
  List<Map<String, dynamic>> _moments = const [];
  List<Map<String, dynamic>> _staticCols = const [];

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
        app.api.getJson('/api/v1/collections/smart').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/collections/moments').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/collections').catchError((_) => <String, dynamic>{}),
      ]);
      if (!mounted) return;
      setState(() {
        _smart = ((res[0]['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
        _moments = ((res[1]['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
        _staticCols = ((res[2]['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
        _loading = false;
      });
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final list = _seg == 0 ? _smart : (_seg == 1 ? _moments : _staticCols);

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            const NavHeader(title: '片单与片段精选', subtitle: '动态规则片单 · 片段连播 · 收藏夹'),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
              child: Row(
                children: [
                  GlassCapsule(label: '动态智能片单', active: _seg == 0, onTap: () => setState(() => _seg = 0)),
                  const SizedBox(width: 8),
                  GlassCapsule(label: '片段精选', active: _seg == 1, onTap: () => setState(() => _seg = 1)),
                  const SizedBox(width: 8),
                  GlassCapsule(label: '静态收藏夹', active: _seg == 2, onTap: () => setState(() => _seg = 2)),
                ],
              ),
            ),
            Expanded(
              child: _loading
                  ? Center(child: CircularProgressIndicator(color: pal.accent))
                  : list.isEmpty
                      ? const AveraEmptyState(icon: Icons.playlist_play_rounded, title: '暂无片单')
                      : ListView.separated(
                          padding: const EdgeInsets.all(16),
                          itemCount: list.length,
                          separatorBuilder: (_, _) => const SizedBox(height: 10),
                          itemBuilder: (_, i) {
                            final item = list[i];
                            return Container(
                              padding: const EdgeInsets.all(14),
                              decoration: BoxDecoration(
                                color: pal.card,
                                borderRadius: BorderRadius.circular(14),
                                border: Border.all(color: AveraTokens.stroke),
                              ),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    '${item['name'] ?? '未命名片单'}',
                                    style: const TextStyle(
                                      fontSize: 15,
                                      fontWeight: FontWeight.w600,
                                      color: AveraTokens.textPrimary,
                                    ),
                                  ),
                                  if ('${item['description'] ?? ''}'.isNotEmpty) ...[
                                    const SizedBox(height: 4),
                                    Text(
                                      '${item['description']}',
                                      style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                                    ),
                                  ],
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
