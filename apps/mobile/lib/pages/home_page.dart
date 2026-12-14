import 'dart:async';
import 'dart:ui';
import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/fx.dart';
import '../widgets/glass_kit.dart';
import '../widgets/mark_badges.dart';
import '../widgets/poster_card.dart';
import 'advanced_filter_page.dart';
import 'detail_page.dart';

/// Core Page #1: Home Tab (pixel-for-pixel 1:1 from amane-hap HomeTab.ets + HeroBanner.ets + BannerRow.ets + MediaRow.ets).
class HomePage extends StatefulWidget {
  const HomePage({
    super.key,
    required this.onOpenLibrary,
    required this.onOpenSearch,
    this.onOpenShorts,
    this.onScrollDelta,
  });

  final ValueChanged<String?> onOpenLibrary;
  final VoidCallback onOpenSearch;
  final VoidCallback? onOpenShorts;
  final ValueChanged<double>? onScrollDelta;

  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> {
  final PageController _heroCtrl = PageController();
  final ScrollController _scrollCtrl = ScrollController();
  Timer? _heroTimer;

  bool _loading = true;
  String _error = '';
  int _heroIdx = 0;
  int _dailySeg = 0; // 0 = 影片, 1 = 桥段
  double _lastOffset = 0;
  int _loadSeq = 0;
  String _loadedScopeKey = '';

  List<MediaItem> _heroItems = const [];
  List<MediaItem> _continueItems = const [];
  List<MediaItem> _dailyFilms = const [];
  List<Map<String, dynamic>> _dailyScenes = const [];
  Color? _heroTint;
  Color? _heroTint2;

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  List<MediaItem> _parseMediaList(dynamic raw) {
    if (raw is List) {
      return raw
          .whereType<Map>()
          .map((e) => MediaItem.fromJson(Map<String, dynamic>.from(e)))
          .toList();
    }
    if (raw is Map) {
      return [MediaItem.fromJson(Map<String, dynamic>.from(raw))];
    }
    return const [];
  }

  List<Map<String, dynamic>> _parseMapList(dynamic raw) {
    if (raw is List) {
      return raw
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
    }
    return const [];
  }

  @override
  void initState() {
    super.initState();
    _scrollCtrl.addListener(_onScroll);
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
    _heroTimer = Timer.periodic(const Duration(seconds: 7), (_) {
      if (!mounted || _heroItems.length <= 1 || !_heroCtrl.hasClients) return;
      final next = (_heroIdx + 1) % _heroItems.length;
      _heroCtrl.animateToPage(
        next,
        duration: const Duration(milliseconds: 520),
        curve: Curves.easeOutCubic,
      );
    });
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
      _heroItems = const [];
      _continueItems = const [];
      _dailyFilms = const [];
      _dailyScenes = const [];
      _heroTint = null;
      _heroTint2 = null;
      _heroIdx = 0;
      _dailySeg = 0;
      _error = '';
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
    _heroTimer?.cancel();
    _heroCtrl.dispose();
    _scrollCtrl.dispose();
    super.dispose();
  }

  void _onScroll() {
    FxBudget.markScroll();
    final cur = _scrollCtrl.offset;
    final delta = cur - _lastOffset;
    _lastOffset = cur;
    if (cur <= 24) {
      widget.onScrollDelta?.call(-999);
    } else if (delta.abs() > 2) {
      widget.onScrollDelta?.call(delta);
    }
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    _loadedScopeKey = reqScope;
    if (!app.isLoggedIn) {
      _loadSeq++;
      setState(() {
        _heroItems = const [];
        _continueItems = const [];
        _dailyFilms = const [];
        _dailyScenes = const [];
        _heroTint = null;
        _heroTint2 = null;
        _error = '';
        _loading = false;
      });
      return;
    }
    final seq = ++_loadSeq;
    setState(() {
      _loading = _heroItems.isEmpty && _dailyFilms.isEmpty;
      _error = '';
    });
    try {
      final results = await Future.wait<dynamic>([
        app.api.getBanners(limit: 8).catchError((_) => <MediaItem>[]),
        app.api.getUserHome(),
      ]);

      final origBanners = results[0] as List<MediaItem>;
      final home = results[1] as Map<String, dynamic>;

      final homeBanners = _parseMediaList(home['banners']);
      final homeHero = _parseMediaList(home['hero']);

      final rawDaily = home['daily'];
      List<MediaItem> dailyFilms = const [];
      List<Map<String, dynamic>> dailyScenes = const [];
      if (rawDaily is List) {
        dailyFilms = _parseMediaList(rawDaily);
      } else if (rawDaily is Map) {
        final dm = Map<String, dynamic>.from(rawDaily);
        dailyFilms = _parseMediaList(dm['items'] ?? dm['films']);
        dailyScenes = _parseMapList(dm['scenes'] ?? dm['highlights']);
      }
      if (dailyScenes.isEmpty) {
        dailyScenes = _parseMapList(
          home['daily_scenes'] ?? home['scenes'] ?? home['highlights'],
        );
      }

      final rawContinue = home['continue_watching'] ?? home['continue'];
      final cont = _parseMediaList(rawContinue)
          .where((item) =>
              item.canonicalKey.isNotEmpty &&
              item.history.hasContinueProgress)
          .toList();

      var recent = _parseMediaList(
        home['recent'] ?? home['recently_added'] ?? home['latest'],
      );
      final hasHeroCandidate =
          origBanners.isNotEmpty || homeBanners.isNotEmpty || homeHero.isNotEmpty;
      if (recent.isEmpty && (!hasHeroCandidate || dailyFilms.isEmpty)) {
        recent = await app.api
            .listCatalogItems({'sort': 'recent', 'limit': '16'})
            .then((r) => r.items)
            .catchError((_) => <MediaItem>[]);
      }

      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq ||
          _scopeKey(currentApp) != reqScope ||
          !currentApp.isLoggedIn) {
        return;
      }

      final nextHero = origBanners.isNotEmpty
          ? origBanners
          : (homeBanners.isNotEmpty
              ? homeBanners
              : (homeHero.isNotEmpty ? homeHero : recent.take(6).toList()));
      final nextDaily = dailyFilms.isNotEmpty ? dailyFilms : recent;
      final nextHeroIdx = nextHero.isEmpty
          ? 0
          : _heroIdx.clamp(0, nextHero.length - 1);
      final heroIdxChanged = nextHeroIdx != _heroIdx;

      setState(() {
        _heroItems = nextHero;
        _heroIdx = nextHeroIdx;
        _continueItems = cont;
        _dailyFilms = nextDaily;
        _dailyScenes = dailyScenes;
        if (_dailyScenes.isEmpty) _dailySeg = 0;
        _loading = false;
      });
      if (heroIdxChanged && _heroCtrl.hasClients && nextHero.isNotEmpty) {
        _heroCtrl.jumpToPage(nextHeroIdx);
      }
      _loadHeroPalette(nextHeroIdx);
    } catch (_) {
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq || _scopeKey(currentApp) != reqScope) return;
      setState(() {
        _error = '请检查网络连接或服务端状态后重试';
        _loading = false;
      });
    }
  }

  Future<void> _loadHeroPalette(int idx) async {
    if (idx < 0 || idx >= _heroItems.length) return;
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    final seq = _loadSeq;
    final item = _heroItems[idx];
    if (item.canonicalKey.isEmpty) return;
    try {
      final pal = await app.api.getPalette(item.canonicalKey);
      if (!mounted || seq != _loadSeq || idx != _heroIdx) return;
      if (_scopeKey(AveraAppScope.of(context)) != reqScope) return;
      setState(() {
        _heroTint = parseHexColor(pal.dominant);
        _heroTint2 = parseHexColor(pal.secondary);
      });
    } catch (_) {}
  }

  void _openDetail(MediaItem item, {bool autoPlay = false}) {
    Navigator.of(context)
        .push(
          MaterialPageRoute(
            builder: (_) => DetailPage(
              canonicalKey: item.canonicalKey,
              previewItem: item,
              autoPlayOnEnter: autoPlay,
            ),
          ),
        )
        .then((_) {
      if (mounted) _load();
    });
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final top = MediaQuery.paddingOf(context).top;

    return Material(
      color: AveraTokens.bgRoot,
      child: DynamicAmbientBackdrop(
        dominant: _heroTint,
        secondary: _heroTint2,
        child: Stack(
        children: [
          if (_loading)
            const Center(child: CircularProgressIndicator())
          else if (_error.isNotEmpty && _heroItems.isEmpty && _dailyFilms.isEmpty)
            AveraEmptyState(
              icon: Icons.cloud_off_rounded,
              title: '首页暂时无法拉取',
              subtitle: _error,
              actionLabel: '重试',
              onAction: _load,
            )
          else
            RefreshIndicator(
              color: pal.accent,
              backgroundColor: pal.card,
              edgeOffset: top + 56,
              onRefresh: _load,
              child: CustomScrollView(
                controller: _scrollCtrl,
                physics: const AlwaysScrollableScrollPhysics(parent: BouncingScrollPhysics()),
                slivers: [
                  // 1. FULL-BLEED 430vp Edge-to-Edge Cinema Hero Banner (1:1 HeroBanner.ets)
                  SliverToBoxAdapter(
                    child: _buildFullBleedHero(context, app, pal),
                  ),

                  const SliverToBoxAdapter(child: SizedBox(height: 14)),

                  // 2. Customizable Home Modules (1:1 HomeTab.ets order)
                  ..._buildModules(context, app, pal),

                  // 3. Footer matching HomeTab.ets
                  SliverToBoxAdapter(
                    child: Padding(
                      padding: const EdgeInsets.only(top: 6, bottom: AveraTokens.bottomSafe + 12),
                      child: Text(
                        '共 ${app.libraries.length} 个媒体库 · AVera',
                        textAlign: TextAlign.center,
                        style: const TextStyle(
                          fontSize: 11,
                          color: AveraTokens.textFaint,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),

          // Left-edge subtle 2-layer radial glow hint for Minus-One Shorts (1:1 HomeTab.ets:1228-1271)
          if (widget.onOpenShorts != null)
            Positioned(
              left: 0,
              top: 0,
              bottom: 0,
              width: 110,
              child: IgnorePointer(
                child: Stack(
                  children: [
                    Container(
                      decoration: BoxDecoration(
                        gradient: RadialGradient(
                          center: Alignment.centerLeft,
                          radius: 1.5,
                          colors: [
                            pal.accent.withValues(alpha: 0.14),
                            pal.accent.withValues(alpha: 0.06),
                            Colors.transparent,
                          ],
                          stops: const [0.0, 0.42, 1.0],
                        ),
                      ),
                    ),
                    Container(
                      decoration: BoxDecoration(
                        gradient: RadialGradient(
                          center: Alignment.centerLeft,
                          radius: 0.85,
                          colors: [
                            pal.accent.withValues(alpha: 0.24),
                            pal.accent.withValues(alpha: 0.08),
                            Colors.transparent,
                          ],
                          stops: const [0.0, 0.35, 1.0],
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),

          // Left 12vp tap edge trigger to open Minus-One Shorts (1:1 HomeTab.ets:1440-1446)
          if (widget.onOpenShorts != null)
            Positioned(
              left: 0,
              top: top + 64,
              bottom: AveraTokens.bottomSafe,
              width: 12,
              child: GestureDetector(
                behavior: HitTestBehavior.translucent,
                onTap: widget.onOpenShorts,
                onHorizontalDragEnd: (d) {
                  if ((d.primaryVelocity ?? 0) > 120) {
                    widget.onOpenShorts?.call();
                  }
                },
              ),
            ),

          // Floating Glass Top Header OVER Hero Banner (1:1 HomeTab.ets:1036-1077)
          Positioned(
            top: top + 8,
            left: AveraTokens.pagePad,
            right: AveraTokens.pagePad,
            height: 46,
            child: Row(
              children: [
                GlassBox(
                  radius: 23,
                  padH: 14,
                  padV: 9,
                  height: 46,
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      ClipRRect(
                        borderRadius: BorderRadius.circular(6),
                        child: Image.asset(
                          'assets/icon/avera-icon-1024.png',
                          width: 22,
                          height: 22,
                          errorBuilder: (_, __, ___) =>
                              Icon(Icons.play_circle_filled_rounded, color: pal.accent, size: 20),
                        ),
                      ),
                      const SizedBox(width: 8),
                      const PageTitle(text: 'AVera', fs: 20),
                    ],
                  ),
                ),
                const Spacer(),
                // Unified 42x42 radius 21 search sphere (1:1 HomeTab.ets:1059)
                GlassIconButton(
                  icon: Icons.search_rounded,
                  size: 42,
                  iconSize: 18,
                  radius: 21,
                  onTap: widget.onOpenSearch,
                ),
              ],
            ),
          ),
        ],
      ),
    ),
    );
  }

  /// 1:1 translation of amane-hap HeroBanner.ets (430vp full-bleed edge-to-edge).
  Widget _buildFullBleedHero(BuildContext context, AveraAppState app, AveraPalette pal) {
    if (_heroItems.isEmpty) {
      return SizedBox(
        height: 240,
        child: AveraEmptyState(
          icon: Icons.movie_filter_rounded,
          title: '片库暂无影片',
          subtitle: '请先在服务端扫描媒体目录后下拉刷新',
          actionLabel: '刷新',
          onAction: _load,
        ),
      );
    }

    final glow = _heroTint ?? pal.accent;
    final glow2 = _heroTint2 ?? pal.accent2;

    return SizedBox(
      width: double.infinity,
      height: AveraTokens.heroH, // 430vp exact!
      child: Stack(
        children: [
          PageView.builder(
            controller: _heroCtrl,
            itemCount: _heroItems.length,
            onPageChanged: (i) {
              setState(() => _heroIdx = i);
              _loadHeroPalette(i);
            },
            itemBuilder: (_, idx) {
              final item = _heroItems[idx];
              final imgUrl = app.api.resolveUrl(
                item.bestBanner.isNotEmpty ? item.bestBanner : item.bestPoster,
              );
              return GestureDetector(
                onTap: () => _openDetail(item),
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    AveraCachedImage(url: imgUrl, fit: BoxFit.cover),

                    // Top 30% dark vignette protecting status bar & glass header (HeroBanner.ets:144-152)
                    Positioned(
                      top: 0,
                      left: 0,
                      right: 0,
                      height: AveraTokens.heroH * 0.30,
                      child: IgnorePointer(
                        child: Container(
                          decoration: const BoxDecoration(
                            gradient: LinearGradient(
                              begin: Alignment.topCenter,
                              end: Alignment.bottomCenter,
                              colors: [Color(0x38000000), Color(0x14000000), Colors.transparent],
                              stops: [0.0, 0.55, 1.0],
                            ),
                          ),
                        ),
                      ),
                    ),

                    // Bottom 4-stop obsidian blend (HeroBanner.ets:154-166)
                    IgnorePointer(
                      child: Container(
                        decoration: const BoxDecoration(
                          gradient: LinearGradient(
                            begin: Alignment.topCenter,
                            end: Alignment.bottomCenter,
                            colors: [
                              Colors.transparent,
                              Color(0x520B0B0F),
                              Color(0xB80B0B0F),
                              Color(0xF50B0B0F),
                            ],
                            stops: [0.36, 0.70, 0.90, 1.0],
                          ),
                        ),
                      ),
                    ),

                    // Breathing GlowOrbs (HeroBanner.ets:170-200)
                    Positioned(
                      left: -96,
                      bottom: -96,
                      child: GlowOrb(color: glow, diameter: 340, alpha: 0.42, periodMs: 3400),
                    ),
                    Positioned(
                      right: -70,
                      top: -80,
                      child: GlowOrb(color: glow2, diameter: 240, alpha: 0.16, periodMs: 4600),
                    ),

                    // Bottom info overlay (HeroBanner.ets:202-338)
                    Positioned(
                      left: AveraTokens.pagePad,
                      right: AveraTokens.pagePad,
                      bottom: 16,
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          // Gold badge: 「✦ 翻牌子 | 下拉换一批」 (HeroBanner.ets:205-225)
                          ClipRRect(
                            borderRadius: BorderRadius.circular(11),
                            child: BackdropFilter(
                              filter: ImageFilter.blur(sigmaX: 14, sigmaY: 14),
                              child: Container(
                                padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
                                decoration: BoxDecoration(
                                  color: const Color(0x4D000000),
                                  borderRadius: BorderRadius.circular(11),
                                  border: Border.all(color: const Color(0x2EFFFFFF), width: 0.5),
                                ),
                                child: const Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Icon(Icons.auto_awesome_rounded, size: 10, color: AveraTokens.gold),
                                    SizedBox(width: 5),
                                    Text(
                                      '翻牌子',
                                      style: TextStyle(
                                        fontSize: 10,
                                        fontWeight: FontWeight.w500,
                                        color: AveraTokens.gold,
                                      ),
                                    ),
                                    SizedBox(width: 5),
                                    Text('|', style: TextStyle(fontSize: 9, color: Color(0x4DFFFFFF))),
                                    SizedBox(width: 5),
                                    Text(
                                      '下拉换一批',
                                      style: TextStyle(fontSize: 9, color: Color(0xCCFFFFFF)),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                          const SizedBox(height: 8),

                          // Number + MarkBadges + Studio (HeroBanner.ets:227-247)
                          Row(
                            children: [
                              if (item.number.isNotEmpty)
                                Container(
                                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                  decoration: BoxDecoration(
                                    color: glow.withValues(alpha: 0.30),
                                    borderRadius: BorderRadius.circular(4),
                                  ),
                                  child: Text(
                                    item.number,
                                    style: const TextStyle(
                                      fontSize: 11,
                                      fontWeight: FontWeight.w600,
                                      color: AveraTokens.textPrimary,
                                    ),
                                  ),
                                ),
                              if (item.marks.isNotEmpty) ...[
                                const SizedBox(width: 6),
                                MarkBadges(marks: item.marks, max: 3, badgeSize: 9, onDark: true),
                              ],
                              if (item.studio.isNotEmpty) ...[
                                const SizedBox(width: 6),
                                Expanded(
                                  child: Text(
                                    item.studio,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                                  ),
                                ),
                              ],
                            ],
                          ),
                          const SizedBox(height: 6),

                          // Title 22px Bold lineHeight 29 maxLines 2 (HeroBanner.ets:255-263)
                          Text(
                            item.title.isNotEmpty ? item.title : item.number,
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 22,
                              height: 29 / 22,
                              fontWeight: FontWeight.w700,
                              color: AveraTokens.textPrimary,
                              shadows: kPillTextShadows,
                            ),
                          ),
                          const SizedBox(height: 6),

                          // Runtime 11px textFaint (HeroBanner.ets:270-274)
                          if (item.runtimeSec > 0) ...[
                            Text(
                              runtimeText(item.runtimeSec),
                              style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                            ),
                            const SizedBox(height: 12),
                          ] else
                            const SizedBox(height: 8),

                          // CTA Row 38px high + inline right pill dots (HeroBanner.ets:276-334)
                          Row(
                            children: [
                              GlassPrimaryButton(
                                label: (!item.history.finished && item.history.position > 0)
                                    ? '继续播放'
                                    : '立即播放',
                                icon: Icons.play_arrow_rounded,
                                height: 38,
                                startColor: _heroTint,
                                endColor: _heroTint2,
                                onTap: () => _openDetail(item, autoPlay: true),
                              ),
                              const SizedBox(width: 10),
                              GlassCapsule(
                                label: '详情',
                                fontSize: 14,
                                padH: 18,
                                padV: 9,
                                radius: 19,
                                tint: const Color(0x29FFFFFF),
                                onTap: () => _openDetail(item),
                              ),
                              const Spacer(),
                              if (_heroItems.length > 1)
                                Row(
                                  children: List.generate(_heroItems.length, (i) {
                                    final active = i == _heroIdx;
                                    return AnimatedContainer(
                                      duration: const Duration(milliseconds: 220),
                                      width: active ? 16 : 5,
                                      height: 4,
                                      margin: const EdgeInsets.only(left: 4),
                                      decoration: BoxDecoration(
                                        color: active
                                            ? const Color(0xF2FFFFFF)
                                            : const Color(0x4DFFFFFF),
                                        borderRadius: BorderRadius.circular(2),
                                      ),
                                    );
                                  }),
                                ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              );
            },
          ),

          // Floating dust motes over Hero (HeroBanner.ets:363-365)
          const Positioned.fill(
            child: ParticleField(count: 22, color: Colors.white, alpha: 0.34, drift: 1.0),
          ),
        ],
      ),
    );
  }

  List<Widget> _buildModules(BuildContext context, AveraAppState app, AveraPalette pal) {
    final out = <Widget>[];
    var dailyAdded = false;
    // Cast Entry card («甄选 · 特色», 1:1 HomeTab.ets:1112-1174)
    out.add(SliverToBoxAdapter(child: _buildCastEntry(context, pal)));

    for (final mod in app.preferences.homeModules) {
      if (mod == 'continue' && _continueItems.isNotEmpty) {
        out.add(SliverToBoxAdapter(child: _buildContinueRow(context, app)));
      } else if ((mod == 'banners' || mod == 'daily' || mod == 'recommend') &&
          !dailyAdded &&
          (_dailyFilms.isNotEmpty || _dailyScenes.isNotEmpty)) {
        dailyAdded = true;
        out.add(SliverToBoxAdapter(child: _buildDailyBannerRow(context, app, pal)));
      } else if (mod == 'libraries' && app.libraries.isNotEmpty) {
        out.add(SliverToBoxAdapter(child: _buildLibrariesRow(context, app, pal)));
      }
    }
    return out;
  }

  /// 1:1 from amane-hap HomeTab.ets `CastEntry()` (lines 1112-1174).
  Widget _buildCastEntry(BuildContext context, AveraPalette pal) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 0, AveraTokens.pagePad, 16),
      child: GestureDetector(
        onTap: () => Navigator.of(context).push(
          MaterialPageRoute(builder: (_) => const AdvancedFilterPage()),
        ),
        child: Container(
          padding: const EdgeInsets.fromLTRB(12, 12, 14, 12),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(AveraTokens.rCard),
            border: Border.all(color: const Color(0x24FFFFFF), width: 0.75),
          ),
          child: Row(
            children: [
              Container(
                width: 38,
                height: 38,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: pal.accent.withValues(alpha: 0.14),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: pal.ink.withValues(alpha: 0.30), width: 0.5),
                ),
                child: Icon(Icons.layers_rounded, size: 18, color: pal.ink),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        const Text(
                          '甄选',
                          style: TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w700,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                        const SizedBox(width: 6),
                        Container(
                          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                          decoration: BoxDecoration(
                            color: const Color(0x24FFD06B),
                            borderRadius: BorderRadius.circular(6),
                            border: Border.all(color: const Color(0x4DFFD06B), width: 0.5),
                          ),
                          child: const Text(
                            '特色',
                            style: TextStyle(
                              fontSize: 9,
                              fontWeight: FontWeight.w500,
                              color: AveraTokens.gold,
                            ),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 3),
                    const Text(
                      '按演员、标签与片库组合筛片',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 10),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
                decoration: BoxDecoration(
                  color: pal.accent.withValues(alpha: 0.18),
                  borderRadius: BorderRadius.circular(AveraTokens.rPill),
                  border: Border.all(color: pal.ink.withValues(alpha: 0.44), width: 0.75),
                ),
                child: Text(
                  '去试 ›',
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w500,
                    color: pal.ink,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  /// 1:1 from amane-hap MediaRow.ets (title 17 Bold + subtitle 11 faint + `全部 ›` + 116vp PosterCard row).
  Widget _buildContinueRow(BuildContext context, AveraAppState app) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 0, AveraTokens.pagePad, 10),
            child: Row(
              children: [
                const Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '继续观看',
                      style: TextStyle(
                        fontSize: 17,
                        fontWeight: FontWeight.w700,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                    SizedBox(height: 2),
                    Text(
                      '接着上次的进度',
                      style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                    ),
                  ],
                ),
                const Spacer(),
                GestureDetector(
                  onTap: () => widget.onOpenLibrary(''),
                  child: const Text(
                    '全部 ›',
                    style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                  ),
                ),
              ],
            ),
          ),
          SizedBox(
            height: 214,
            child: ListView.separated(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: AveraTokens.pagePad),
              itemCount: _continueItems.length,
              separatorBuilder: (_, __) => const SizedBox(width: 12),
              itemBuilder: (_, idx) {
                final item = _continueItems[idx];
                return PosterCard(
                  item: item,
                  fixedWidth: AveraTokens.posterW, // 116vp exact
                  onTap: () => _openDetail(item),
                );
              },
            ),
          ),
        ],
      ),
    );
  }

  /// 1:1 from amane-hap BannerRow.ets: 168vp landscape banner cards + 「每天固定」 + 「快选」 + 「影片 | 桥段」.
  Widget _buildDailyBannerRow(BuildContext context, AveraAppState app, AveraPalette pal) {
    final theme = AveraThemeScope.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 0, AveraTokens.pagePad, 10),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          const Text(
                            '每日推荐',
                            style: TextStyle(
                              fontSize: 17,
                              fontWeight: FontWeight.w700,
                              color: AveraTokens.textPrimary,
                            ),
                          ),
                          const SizedBox(width: 6),
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                            decoration: BoxDecoration(
                              color: pal.cardHi,
                              borderRadius: BorderRadius.circular(8),
                              border: Border.all(color: const Color(0x24FFFFFF), width: 0.5),
                            ),
                            child: const Text(
                              '每天固定',
                              style: TextStyle(fontSize: 9, color: AveraTokens.textDim),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 2),
                      const Text(
                        '为你挑出的今日私藏片单',
                        style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                      ),
                    ],
                  ),
                ),
                // Dual-segment switch `影片 | 桥段` when scenes exist
                if (_dailyScenes.isNotEmpty) ...[
                  Container(
                    padding: const EdgeInsets.all(2),
                    decoration: BoxDecoration(
                      color: pal.cardHi,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: AveraTokens.stroke, width: 0.75),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        _segPill('影片', 0, pal),
                        _segPill('桥段', 1, pal),
                      ],
                    ),
                  ),
                  const SizedBox(width: 6),
                ],
                // Gradient 「快选」 chip (1:1 BannerRow.ets:101-121)
                GestureDetector(
                  onTap: () => widget.onOpenLibrary(''),
                  child: Container(
                    padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4.5),
                    decoration: BoxDecoration(
                      gradient: theme.ctaGradient(),
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: const Color(0x38FFFFFF), width: 0.5),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(Icons.style_rounded, size: 11, color: pal.onAccent),
                        const SizedBox(width: 3),
                        Text(
                          '快选',
                          style: TextStyle(
                            fontSize: 10.5,
                            fontWeight: FontWeight.w500,
                            color: pal.onAccent,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),

          if (_dailySeg == 0 || _dailyScenes.isEmpty)
            SizedBox(
              height: 168 + 38,
              child: ListView.separated(
                scrollDirection: Axis.horizontal,
                padding: const EdgeInsets.symmetric(horizontal: AveraTokens.pagePad),
                itemCount: _dailyFilms.length,
                separatorBuilder: (_, __) => const SizedBox(width: 12),
                itemBuilder: (_, idx) {
                  final item = _dailyFilms[idx];
                  const cardW = 264.0;
                  final imgUrl = app.api.resolveUrl(
                    item.bestBanner.isNotEmpty ? item.bestBanner : item.bestPoster,
                  );
                  return GestureDetector(
                    onTap: () => _openDetail(item),
                    child: SizedBox(
                      width: cardW,
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Container(
                            width: cardW,
                            height: 168,
                            decoration: BoxDecoration(
                              color: pal.card,
                              borderRadius: BorderRadius.circular(AveraTokens.rImg),
                              border: Border.all(color: AveraTokens.stroke, width: 0.75),
                            ),
                            clipBehavior: Clip.antiAlias,
                            child: Stack(
                              fit: StackFit.expand,
                              children: [
                                AveraCachedImage(url: imgUrl, fit: BoxFit.cover),
                                Container(
                                  decoration: const BoxDecoration(
                                    gradient: LinearGradient(
                                      begin: Alignment.topCenter,
                                      end: Alignment.bottomCenter,
                                      colors: [Colors.transparent, Color(0xCC000000)],
                                      stops: [0.35, 1.0],
                                    ),
                                  ),
                                ),
                                Positioned(
                                  left: 10,
                                  right: 10,
                                  bottom: 10,
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      Row(
                                        children: [
                                          Flexible(
                                            child: Text(
                                              item.number.isNotEmpty ? item.number : item.canonicalKey,
                                              maxLines: 1,
                                              overflow: TextOverflow.ellipsis,
                                              style: const TextStyle(
                                                fontSize: 12,
                                                fontWeight: FontWeight.w500,
                                                color: Colors.white,
                                              ),
                                            ),
                                          ),
                                          if (item.marks.isNotEmpty) ...[
                                            const SizedBox(width: 6),
                                            MarkBadges(marks: item.marks, max: 2, badgeSize: 8, onDark: true),
                                          ],
                                          if (item.score > 0) ...[
                                            const SizedBox(width: 6),
                                            Text(
                                              scoreText(item.score),
                                              style: const TextStyle(
                                                fontSize: 10,
                                                color: AveraTokens.gold,
                                                fontFeatures: [FontFeature.tabularFigures()],
                                              ),
                                            ),
                                          ],
                                        ],
                                      ),
                                      const SizedBox(height: 4),
                                      Text(
                                        item.title.isNotEmpty ? item.title : item.number,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(
                                          fontSize: 11,
                                          color: Color(0xE6FFFFFF),
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                              ],
                            ),
                          ),
                          if (item.tags.isNotEmpty) ...[
                            const SizedBox(height: 5),
                            Text(
                              '推荐：${item.tags.take(3).join(' · ')}',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                fontSize: 11,
                                color: AveraTokens.gold,
                              ),
                            ),
                          ],
                        ],
                      ),
                    ),
                  );
                },
              ),
            )
          else
            SizedBox(
              height: 122,
              child: ListView.separated(
                scrollDirection: Axis.horizontal,
                padding: const EdgeInsets.symmetric(horizontal: AveraTokens.pagePad),
                itemCount: _dailyScenes.length,
                separatorBuilder: (_, __) => const SizedBox(width: 10),
                itemBuilder: (_, idx) {
                  final sc = _dailyScenes[idx];
                  final ck = '${sc['canonical_key'] ?? ''}';
                  final label = '${sc['title'] ?? sc['chapter_title'] ?? '精选桥段'}';
                  final startMs = (sc['start_ms'] as num?)?.toInt() ?? 0;
                  final summary = '${sc['summary'] ?? sc['mood'] ?? ''}';
                  return GestureDetector(
                    onTap: ck.isEmpty
                        ? null
                        : () => Navigator.of(context)
                            .push(
                              MaterialPageRoute(
                                builder: (_) => DetailPage(
                                  canonicalKey: ck,
                                  initialStartSec: startMs / 1000.0,
                                  autoPlayOnEnter: true,
                                ),
                              ),
                            )
                            .then((_) {
                              if (mounted) _load();
                            }),
                    child: Container(
                      width: 224,
                      padding: const EdgeInsets.all(12),
                      decoration: BoxDecoration(
                        color: pal.card,
                        borderRadius: BorderRadius.circular(14),
                        border: Border.all(color: AveraTokens.stroke, width: 0.75),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            children: [
                              Icon(Icons.auto_awesome_rounded, size: 13, color: pal.ink),
                              const SizedBox(width: 4),
                              Expanded(
                                child: Text(
                                  label,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 12.5,
                                    fontWeight: FontWeight.w600,
                                    color: AveraTokens.textPrimary,
                                  ),
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: 6),
                          Expanded(
                            child: Text(
                              summary.isNotEmpty ? summary : 'AI 自动拆解的高光时刻，点击直达对应时间轴',
                              maxLines: 3,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(fontSize: 11, color: AveraTokens.textDim, height: 1.35),
                            ),
                          ),
                          Text(
                            '空降 ${clock(startMs / 1000.0)} ›',
                            style: TextStyle(fontSize: 11, color: pal.ink, fontWeight: FontWeight.w500),
                          ),
                        ],
                      ),
                    ),
                  );
                },
              ),
            ),
        ],
      ),
    );
  }

  Widget _segPill(String label, int idx, AveraPalette pal) {
    final active = _dailySeg == idx;
    return GestureDetector(
      onTap: () => setState(() => _dailySeg = idx),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 180),
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
        decoration: BoxDecoration(
          color: active ? pal.accent.withValues(alpha: 0.24) : Colors.transparent,
          borderRadius: BorderRadius.circular(10),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 11,
            fontWeight: FontWeight.w500,
            color: active ? pal.ink : AveraTokens.textDim,
          ),
        ),
      ),
    );
  }

  /// 1:1 from amane-hap HomeTab.ets `LibraryRow`.
  Widget _buildLibrariesRow(BuildContext context, AveraAppState app, AveraPalette pal) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Padding(
            padding: EdgeInsets.fromLTRB(AveraTokens.pagePad, 0, AveraTokens.pagePad, 10),
            child: Text(
              '媒体库',
              style: TextStyle(
                fontSize: 17,
                fontWeight: FontWeight.w700,
                color: AveraTokens.textPrimary,
              ),
            ),
          ),
          SizedBox(
            height: 118,
            child: ListView.separated(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: AveraTokens.pagePad),
              itemCount: app.libraries.length,
              separatorBuilder: (_, __) => const SizedBox(width: 10),
              itemBuilder: (_, idx) {
                final lib = app.libraries[idx];
                return GestureDetector(
                  onTap: () => widget.onOpenLibrary(lib.libraryKey),
                  child: SizedBox(
                    width: 152,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Container(
                          width: 152,
                          height: 86,
                          decoration: BoxDecoration(
                            color: pal.card,
                            borderRadius: BorderRadius.circular(AveraTokens.rImg),
                            border: Border.all(color: AveraTokens.stroke, width: 0.75),
                          ),
                          clipBehavior: Clip.antiAlias,
                          child: Stack(
                            fit: StackFit.expand,
                            children: [
                              if (lib.cover.isNotEmpty)
                                AveraCachedImage(url: app.api.resolveUrl(lib.cover))
                              else
                                Container(
                                  decoration: BoxDecoration(
                                    gradient: LinearGradient(
                                      begin: Alignment.topLeft,
                                      end: Alignment.bottomRight,
                                      colors: [pal.cardHi, pal.card],
                                    ),
                                  ),
                                  alignment: Alignment.center,
                                  child: Text(
                                    lib.name.isNotEmpty ? lib.name.substring(0, 1) : '库',
                                    style: TextStyle(
                                      fontSize: 28,
                                      fontWeight: FontWeight.bold,
                                      color: pal.ink,
                                    ),
                                  ),
                                ),
                              Positioned(
                                right: 6,
                                bottom: 6,
                                child: Container(
                                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                  decoration: BoxDecoration(
                                    color: const Color(0xB30B0B0F),
                                    borderRadius: BorderRadius.circular(6),
                                  ),
                                  child: Text(
                                    '${lib.count} 部',
                                    style: const TextStyle(
                                      fontSize: 9.5,
                                      color: AveraTokens.textPrimary,
                                      fontFeatures: [FontFeature.tabularFigures()],
                                    ),
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(height: 6),
                        Text(
                          lib.name,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w500,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                      ],
                    ),
                  ),
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}
