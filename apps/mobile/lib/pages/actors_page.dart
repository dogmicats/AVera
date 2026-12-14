import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';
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
import '../widgets/stills_wall.dart';
import 'detail_page.dart';
import 'image_viewer_page.dart';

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

  static const _actorSorts = [
    SortOption('count', '作品数量', 'desc'),
    SortOption('name', '姓名', 'asc'),
    SortOption('myrating', '我的评分', 'desc'),
    SortOption('random', '随机', 'desc'),
  ];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void dispose() {
    _searchCtrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) {
      setState(() => _loading = false);
      return;
    }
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
      final raw = (res['items'] as List?) ?? const [];
      if (!mounted) return;
      setState(() {
        _actors = raw.whereType<Map<String, dynamic>>().map(ActorSummary.fromJson).toList();
        _loading = false;
      });
    } catch (_) {
      if (mounted) setState(() => _loading = false);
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
                                  builder: (_) => ActorDetailPage(actorId: a.id, actorName: a.name),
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
  const ActorDetailPage({super.key, required this.actorId, required this.actorName});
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
  List<Map<String, dynamic>> _stills = const [];
  bool _fav = false;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    setState(() => _loading = true);
    try {
      final results = await Future.wait<dynamic>([
        app.api.getJson('/api/v1/actors/${widget.actorId}').catchError((_) => <String, dynamic>{}),
        app.api
            .getJson('/api/v1/actors/${Uri.encodeComponent(widget.actorName)}/universe')
            .catchError((_) => <String, dynamic>{}),
        app.api
            .listCatalogItems({'actor': widget.actorName, 'limit': '30'})
            .then((r) => r.items)
            .catchError((_) => <MediaItem>[]),
        app.api
            .getContrastBlindbox(limit: 12, actor: widget.actorName)
            .catchError((_) => <ContrastPair>[]),
        app.api
            .getJson('/api/v1/actors/${widget.actorId}/stills', query: {'limit': '12'})
            .catchError((_) => <String, dynamic>{}),
      ]);
      final det = results[0] as Map<String, dynamic>;
      final stMap = results[4] as Map<String, dynamic>;
      if (!mounted) return;
      setState(() {
        _detail = det;
        _universe = results[1] as Map<String, dynamic>;
        _works = results[2] as List<MediaItem>;
        _blindbox = results[3] as List<ContrastPair>;
        _fav = det['is_favorite'] == true || det['favorite'] == true;
        _gallery = ((det['gallery'] as List?) ?? const []).map((e) => '$e').toList();
        _stills = ((stMap['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
        _loading = false;
      });
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _toggleFav() async {
    final app = AveraAppScope.of(context);
    final want = !_fav;
    setState(() => _fav = want);
    try {
      await app.api.postJson('/api/v1/actors/${widget.actorId}/favorite', body: {'favorite': want});
    } catch (_) {
      if (mounted) setState(() => _fav = !want);
    }
  }

  Future<void> _uploadGalleryPhoto() async {
    final app = AveraAppScope.of(context);
    final picker = ImagePicker();
    final file = await picker.pickImage(source: ImageSource.gallery, imageQuality: 90);
    if (file == null) return;
    final bytes = await file.readAsBytes();
    final ext = file.path.toLowerCase().endsWith('.png') ? 'png' : 'jpg';
    try {
      await app.api.postJson(
        '/api/v1/actors/${widget.actorId}/gallery/upload',
        body: {'data': base64Encode(bytes), 'ext': ext},
      );
      _load();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('已上传写真到演员画廊')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('上传失败：$e')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final span = _universe['career_span'] as Map<String, dynamic>?;
    final wardrobe = ((_universe['wardrobe'] as List?) ?? const [])
        .whereType<Map<String, dynamic>>()
        .toList();
    final costars = ((_universe['costars'] as List?) ?? const [])
        .whereType<Map<String, dynamic>>()
        .toList();
    final avatar = '${_detail['image'] ?? _detail['avatar'] ?? ''}';

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(
              title: widget.actorName,
              subtitle: span != null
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
                  const SizedBox(width: 6),
                  GlassIconButton(
                    icon: Icons.add_photo_alternate_outlined,
                    onTap: _uploadGalleryPhoto,
                  ),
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
                            children: [
                              ClipRRect(
                                borderRadius: BorderRadius.circular(12),
                                child: AveraCachedImage(
                                  url: app.api.resolveUrl(avatar),
                                  width: 72,
                                  height: 92,
                                ),
                              ),
                              const SizedBox(width: 14),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      widget.actorName,
                                      style: const TextStyle(
                                        fontSize: 18,
                                        fontWeight: FontWeight.bold,
                                        color: AveraTokens.textPrimary,
                                      ),
                                    ),
                                    const SizedBox(height: 4),
                                    if (span != null)
                                      Text(
                                        '生涯跨度：${span['from_year']} — ${span['to_year']}',
                                        style: TextStyle(fontSize: 12, color: pal.ink),
                                      ),
                                    const SizedBox(height: 6),
                                    GlassCapsule(
                                      label: '关注追更雷达',
                                      icon: Icons.radar_rounded,
                                      fontSize: 11,
                                      padH: 10,
                                      padV: 5,
                                      onTap: () async {
                                        await app.api.postJson('/api/v1/radar/follows', body: {'actor_key': widget.actorName});
                                        if (context.mounted) {
                                          ScaffoldMessenger.of(context).showSnackBar(
                                            SnackBar(content: Text('已将 ${widget.actorName} 加入追更雷达')),
                                          );
                                        }
                                      },
                                    ),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),

                        // Wardrobe Showcase (>=2 items)
                        if (wardrobe.isNotEmpty) ...[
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
                        if (_gallery.isNotEmpty) ...[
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
                        if (_blindbox.isNotEmpty) ...[
                          const SizedBox(height: 18),
                          const SectionHead(title: '反差 3D 翻卡盲盒'),
                          const SizedBox(height: 8),
                          ContrastFlipWall(
                            pairs: _blindbox,
                            onOpenDetail: (pair) => Navigator.of(context).push(
                              MaterialPageRoute(
                                builder: (_) => DetailPage(canonicalKey: pair.canonicalKey),
                              ),
                            ),
                          ),
                        ],

                        // Random Stills
                        if (_stills.isNotEmpty) ...[
                          const SizedBox(height: 18),
                          const SectionHead(title: '精选剧照'),
                          const SizedBox(height: 8),
                          StillsWall(
                            urls: _stills.map((e) => '${e['url'] ?? ''}').toList(),
                            ratios: _stills
                                .map((e) => (e['ratio'] as num?)?.toDouble() ?? 1.5)
                                .toList(),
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
