import 'dart:async';

import 'package:flutter/material.dart';

import '../core/app_state.dart';
import '../core/experience_focus.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../pages/detail_page.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'glass_kit.dart';

/// AI 剧情桥段墙（对齐鸿蒙 PlotTagPage 状态机）：
/// - 列表层仅展示单层横版桥段图片卡（无竖海报、无重复胶囊）；
/// - 封面按 covers 顺延/轮换，已签名图片不追加参数，坏图自动试下一张，全无图回落文字与台词；
/// - 列表 → 片段/影片 → 返回列表严格保留滚动位置；
/// - 仅点片段触发直跳：先查 chapter-target，file_key 非空才带时间戳与 initialFileKey，否则进作品详情提示版本待选；
/// - 内置切号/切服与迟到旧请求防护；无 Key 或未命中时静默展示空态不打扰。
class PlotWall extends StatefulWidget {
  const PlotWall({super.key});

  @override
  State<PlotWall> createState() => _PlotWallState();
}

class _PlotWallState extends State<PlotWall> {
  final ScrollController _wallScrollCtrl = ScrollController();
  final ScrollController _detailScrollCtrl = ScrollController();

  Object? _boundApi;
  String _boundSessionKey = '';
  bool _boundLoggedIn = false;
  bool _boundIsAdmin = false;

  int _sessionGen = 0;
  int _tagsSeq = 0;
  int _detailSeq = 0;
  int _jumpSeq = 0;

  bool _loadingTags = false;
  List<_PlotTag> _tags = const [];

  _PlotTag? _activeTag;
  String _activeTagTitle = '';
  bool _loadingDetail = false;
  String _detailTab = 'scenes'; // 'scenes' | 'movies'
  List<_PlotScene> _scenes = const [];
  List<_PlotFilm> _films = const [];
  String _jumpingSceneKey = '';

  int _wallTick = 0;
  Timer? _wallTimer;
  bool _visible = false;
  bool _animate = false;

  @override
  void initState() {
    super.initState();
    _wallTimer = Timer.periodic(const Duration(seconds: 4), (_) {
      if (!mounted || !_animate || _activeTag != null || _tags.isEmpty) return;
      setState(() => _wallTick++);
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final shown = !ExperienceFocusBoundary.isOccludedOf(context) &&
        (ModalRoute.isCurrentOf(context) ?? true);
    if (_visible && !shown) {
      _jumpSeq++;
      _jumpingSceneKey = '';
    }
    _visible = shown;
    _animate = shown && !MediaQuery.disableAnimationsOf(context);
    final curLoggedIn = app.isLoggedIn;
    final curSessionKey = app.api.sessionKey;
    final curAdmin = app.isAdmin;
    final changed = _boundApi == null ||
        !identical(app.api, _boundApi) ||
        curSessionKey != _boundSessionKey ||
        curLoggedIn != _boundLoggedIn ||
        curAdmin != _boundIsAdmin;
    if (changed) {
      _boundApi = app.api;
      _boundSessionKey = curSessionKey;
      _boundLoggedIn = curLoggedIn;
      _boundIsAdmin = curAdmin;
      _sessionGen++;
      _tagsSeq++;
      _detailSeq++;
      _jumpSeq++;
      _resetForSession();
      if (curLoggedIn) {
        _loadingTags = true;
        final seq = ++_tagsSeq;
        _fetchTags(
          reqSession: _sessionGen,
          reqApi: app.api,
          reqSessionKey: curSessionKey,
          seq: seq,
        );
      }
    }
  }

  @override
  void dispose() {
    _wallTimer?.cancel();
    _wallScrollCtrl.dispose();
    _detailScrollCtrl.dispose();
    super.dispose();
  }

  void _resetForSession() {
    _loadingTags = false;
    _tags = const [];
    _activeTag = null;
    _activeTagTitle = '';
    _loadingDetail = false;
    _detailTab = 'scenes';
    _scenes = const [];
    _films = const [];
    _jumpingSceneKey = '';
    _wallTick = 0;
  }

  bool _isSessionValid(int reqSession, Object reqApi, String reqSessionKey) {
    if (!mounted || _sessionGen != reqSession) return false;
    final cur = AveraAppScope.of(context);
    return cur.isLoggedIn &&
        identical(cur.api, reqApi) &&
        cur.api.sessionKey == reqSessionKey;
  }

  Future<void> _fetchTags({
    required int reqSession,
    required Object reqApi,
    required String reqSessionKey,
    required int seq,
  }) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    try {
      final res = await app.api.getJson(
        '/api/user/plot-tags',
        query: const {'limit': '120'},
      );
      if (!_isSessionValid(reqSession, reqApi, reqSessionKey) || seq != _tagsSeq) {
        return;
      }
      final rawItems = (res['items'] as List?) ?? const [];
      final parsed = <_PlotTag>[];
      for (final entry in rawItems) {
        if (entry is Map<String, dynamic>) {
          final tag = _PlotTag.fromJson(entry);
          if (tag.id > 0 && tag.name.isNotEmpty && tag.displayCount > 0) {
            parsed.add(tag);
          }
        }
      }
      setState(() {
        _tags = parsed;
        _loadingTags = false;
      });
    } catch (_) {
      if (!_isSessionValid(reqSession, reqApi, reqSessionKey) || seq != _tagsSeq) {
        return;
      }
      setState(() {
        _tags = const [];
        _loadingTags = false;
      });
    }
  }

  Future<void> _openTag(_PlotTag tag) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final reqApi = app.api;
    final reqSessionKey = app.api.sessionKey;
    final reqSession = _sessionGen;
    final seq = ++_detailSeq;
    _jumpSeq++;

    setState(() {
      _activeTag = tag;
      _activeTagTitle = tag.name;
      _loadingDetail = true;
      _detailTab = 'scenes';
      _scenes = const [];
      _films = const [];
      _jumpingSceneKey = '';
    });
    if (_detailScrollCtrl.hasClients) {
      _detailScrollCtrl.jumpTo(0);
    }

    try {
      final res = await app.api.getJson(
        '/api/user/plot-tags/${tag.id}/media',
        query: const {'page': '1', 'page_size': '60'},
      );
      if (!_isSessionValid(reqSession, reqApi, reqSessionKey) ||
          seq != _detailSeq ||
          _activeTag?.id != tag.id) {
        return;
      }
      final rawScenes = (res['scenes'] as List?) ?? const [];
      final scenes = <_PlotScene>[];
      for (final entry in rawScenes) {
        if (entry is Map<String, dynamic>) {
          scenes.add(_PlotScene.fromJson(entry));
        }
      }
      final rawFilms = (res['items'] as List?) ?? const [];
      final films = <_PlotFilm>[];
      for (final entry in rawFilms) {
        if (entry is Map<String, dynamic>) {
          films.add(_PlotFilm.fromJson(entry));
        }
      }
      String resolvedName = tag.name;
      final tagObj = res['tag'];
      if (tagObj is Map<String, dynamic>) {
        final serverName = _cleanStr(tagObj['name']);
        if (serverName.isNotEmpty) {
          resolvedName = serverName;
        }
      }
      setState(() {
        _activeTagTitle = resolvedName;
        _scenes = scenes;
        _films = films;
        _detailTab = scenes.isNotEmpty ? 'scenes' : 'movies';
        _loadingDetail = false;
      });
    } catch (_) {
      if (!_isSessionValid(reqSession, reqApi, reqSessionKey) ||
          seq != _detailSeq ||
          _activeTag?.id != tag.id) {
        return;
      }
      setState(() {
        _scenes = const [];
        _films = const [];
        _loadingDetail = false;
      });
    }
  }

  void _backToWall() {
    _detailSeq++;
    _jumpSeq++;
    setState(() {
      _activeTag = null;
      _activeTagTitle = '';
      _loadingDetail = false;
      _scenes = const [];
      _films = const [];
      _jumpingSceneKey = '';
    });
  }

  String _resolveCanonicalKey(_PlotScene sc, [String fallback = '']) {
    if (sc.canonicalKey.isNotEmpty) return sc.canonicalKey;
    if (fallback.isNotEmpty) return fallback;
    if (sc.number.isNotEmpty) return sc.number;
    for (final f in _films) {
      if (sc.metadataId > 0 && f.id == sc.metadataId && f.canonicalKey.isNotEmpty) {
        return f.canonicalKey;
      }
    }
    return '';
  }

  void _openFilmDetail(String canonicalKey, {MediaItem? previewItem}) {
    _jumpSeq++;
    if (_jumpingSceneKey.isNotEmpty && mounted) {
      setState(() => _jumpingSceneKey = '');
    }
    final ck = canonicalKey.trim();
    if (ck.isEmpty) return;
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => DetailPage(
          canonicalKey: ck,
          previewItem: previewItem,
        ),
      ),
    );
  }

  Future<void> _jumpScene(_PlotScene sc) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final reqApi = app.api;
    final reqSessionKey = app.api.sessionKey;
    final reqSession = _sessionGen;
    final reqTagId = _activeTag?.id ?? 0;
    final seq = ++_jumpSeq;

    setState(() => _jumpingSceneKey = sc.uniqueKey);

    String fileKey = '';
    String serverCk = '';
    if (sc.metadataId > 0) {
      try {
        final res = await app.api.getJson(
          '/api/v1/memories/${sc.metadataId}/chapter-target',
        );
        fileKey = _cleanStr(res['file_key']);
        serverCk = _cleanStr(res['canonical_key']);
      } catch (_) {
        fileKey = '';
      }
    }

    if (!mounted || !_visible ||
        !_isSessionValid(reqSession, reqApi, reqSessionKey) ||
        seq != _jumpSeq ||
        (_activeTag?.id ?? 0) != reqTagId) {
      return;
    }
    setState(() => _jumpingSceneKey = '');

    final ck = _resolveCanonicalKey(sc, serverCk);
    if (ck.isEmpty) return;

    if (RegExp(r'^f[1-9]\d*$').hasMatch(fileKey)) {
      Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) => DetailPage(
            canonicalKey: ck,
            initialStartSec: sc.startMs > 0 ? sc.startMs / 1000.0 : 0.0,
            autoPlayOnEnter: true,
            initialFileKey: fileKey,
          ),
        ),
      );
      return;
    }

    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => DetailPage(
          canonicalKey: ck,
          initialStartSec: sc.startMs > 0 ? sc.startMs / 1000.0 : 0.0,
          autoPlayOnEnter: true,
          chooseSceneVersion: true,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);

    return PopScope(
      canPop: !_visible || _activeTag == null,
      onPopInvokedWithResult: (didPop, _) {
        if (_visible && !didPop && _activeTag != null) {
          _backToWall();
        }
      },
      child: IndexedStack(
        index: _activeTag == null ? 0 : 1,
        children: [
          _buildWallView(app.api.resolveUrl, pal),
          _buildDetailView(app.api.resolveUrl, pal),
        ],
      ),
    );
  }

  Widget _buildWallView(String Function(String) resolveUrl, AveraPalette pal) {
    if (_loadingTags && _tags.isEmpty) {
      return Center(
        child: SizedBox(
          width: 26,
          height: 26,
          child: CircularProgressIndicator(strokeWidth: 2.2, color: pal.accent),
        ),
      );
    }

    if (_tags.isEmpty) {
      return ListView(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, AveraTokens.bottomSafe),
        children: const [
          AveraEmptyState(
            icon: Icons.theaters_outlined,
            title: '暂未生成剧情桥段',
            subtitle: '随着影片剧情拆解推进，桥段墙会自动生长。',
          ),
        ],
      );
    }

    final width = MediaQuery.sizeOf(context).width;
    final scale = MediaQuery.textScalerOf(context).scale(14) / 14;
    final count = ((width - 22) / (154 * scale.clamp(1.0, 1.4))).floor().clamp(1, 5);
    return GridView.builder(
      key: const PageStorageKey<String>('avera_plot_wall_grid'),
      controller: _wallScrollCtrl,
      padding: const EdgeInsets.fromLTRB(16, 4, 16, AveraTokens.bottomSafe),
      itemCount: _tags.length,
      gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
        crossAxisCount: count,
        crossAxisSpacing: 10,
        mainAxisSpacing: 10,
        childAspectRatio: 1.42,
      ),
      itemBuilder: (_, i) {
        final tag = _tags[i];
        return _PlotTagCard(
          tag: tag,
          resolveUrl: resolveUrl,
          pal: pal,
          tick: _wallTick,
          stagger: i,
          onTap: () => _openTag(tag),
        );
      },
    );
  }

  Widget _buildDetailView(String Function(String) resolveUrl, AveraPalette pal) {
    final tag = _activeTag;
    if (tag == null) {
      return const SizedBox.shrink();
    }

    final summaryText = _scenes.isNotEmpty
        ? '${_scenes.length} 幕 · ${_films.length} 部'
        : '${_films.length} 部';

    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 2, 16, 8),
          child: Row(
            children: [
              GlassCapsule(
                label: '返回',
                icon: Icons.arrow_back_ios_new_rounded,
                fontSize: 11.5,
                padH: 10,
                padV: 5,
                onTap: _backToWall,
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  '# $_activeTagTitle',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 15.5,
                    fontWeight: FontWeight.bold,
                    color: AveraTokens.textPrimary,
                  ),
                ),
              ),
              if (!_loadingDetail && (_scenes.isNotEmpty || _films.isNotEmpty))
                Text(
                  summaryText,
                  style: const TextStyle(
                    fontSize: 11.5,
                    color: AveraTokens.textDim,
                    fontFeatures: [FontFeature.tabularFigures()],
                  ),
                ),
            ],
          ),
        ),
        if (_loadingDetail)
          Expanded(
            child: Center(
              child: SizedBox(
                width: 26,
                height: 26,
                child: CircularProgressIndicator(strokeWidth: 2.2, color: pal.accent),
              ),
            ),
          )
        else if (_scenes.isEmpty && _films.isEmpty)
          const Expanded(
            child: Center(
              child: AveraEmptyState(
                icon: Icons.movie_filter_outlined,
                title: '该桥段暂无片段',
                subtitle: '当前还没有已完成拆解的桥段片段或关联影片。',
              ),
            ),
          )
        else ...[
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
            child: Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                GlassCapsule(
                  label: '片段 ${_scenes.length}',
                  active: _detailTab == 'scenes',
                  fontSize: 12,
                  padH: 12,
                  padV: 6,
                  onTap: () => setState(() => _detailTab = 'scenes'),
                ),
                GlassCapsule(
                  label: '关联影片 ${_films.length}',
                  active: _detailTab == 'movies',
                  fontSize: 12,
                  padH: 12,
                  padV: 6,
                  onTap: () => setState(() => _detailTab = 'movies'),
                ),
              ],
            ),
          ),
          Expanded(
            child: _detailTab == 'scenes' && _scenes.isNotEmpty
                ? ListView.separated(
                    controller: _detailScrollCtrl,
                    padding: const EdgeInsets.fromLTRB(16, 2, 16, AveraTokens.bottomSafe),
                    itemCount: _scenes.length,
                    separatorBuilder: (_, __) => const SizedBox(height: 12),
                    itemBuilder: (_, i) {
                      final sc = _scenes[i];
                      return _PlotSceneCard(
                        scene: sc,
                        fallbackTitle: _activeTagTitle,
                        jumping: _jumpingSceneKey == sc.uniqueKey,
                        resolveUrl: resolveUrl,
                        pal: pal,
                        onJump: () => _jumpScene(sc),
                        onOpenDetail: () => _openFilmDetail(_resolveCanonicalKey(sc)),
                      );
                    },
                  )
                : ListView.separated(
                    controller: _detailScrollCtrl,
                    padding: const EdgeInsets.fromLTRB(16, 2, 16, AveraTokens.bottomSafe),
                    itemCount: _films.length,
                    separatorBuilder: (_, __) => const SizedBox(height: 10),
                    itemBuilder: (_, i) {
                      final film = _films[i];
                      return _PlotFilmCard(
                        film: film,
                        resolveUrl: resolveUrl,
                        pal: pal,
                        onTap: () => _openFilmDetail(
                          film.canonicalKey,
                          previewItem: film.previewItem,
                        ),
                      );
                    },
                  ),
          ),
        ],
      ],
    );
  }
}

class _PlotTagCard extends StatelessWidget {
  const _PlotTagCard({
    required this.tag,
    required this.resolveUrl,
    required this.pal,
    required this.tick,
    required this.stagger,
    required this.onTap,
  });

  final _PlotTag tag;
  final String Function(String) resolveUrl;
  final AveraPalette pal;
  final int tick;
  final int stagger;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final fallbackBg = DecoratedBox(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [pal.cardHi, pal.card],
        ),
      ),
    );

    return GestureDetector(
      onTap: onTap,
      child: Container(
        decoration: BoxDecoration(
          color: pal.cardHi,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: AveraTokens.stroke, width: 0.75),
        ),
        clipBehavior: Clip.antiAlias,
        child: Stack(
          fit: StackFit.expand,
          children: [
            _PlotCoverImage(
              rawUrls: tag.covers,
              resolveUrl: resolveUrl,
              tick: tick,
              stagger: stagger,
              fallback: fallbackBg,
            ),
            IgnorePointer(
              child: DecoratedBox(
                decoration: BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topCenter,
                    end: Alignment.bottomCenter,
                    stops: const [0.15, 0.62, 1.0],
                    colors: [
                      Colors.transparent,
                      AveraTokens.bgRoot.withValues(alpha: 0.48),
                      AveraTokens.bgRoot.withValues(alpha: 0.90),
                    ],
                  ),
                ),
              ),
            ),
            Positioned(
              top: 8,
              right: 8,
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2.5),
                decoration: BoxDecoration(
                  color: AveraTokens.bgRoot.withValues(alpha: 0.62),
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: AveraTokens.strokeHi, width: 0.5),
                ),
                child: Text(
                  tag.badgeText,
                  style: const TextStyle(
                    fontSize: 10,
                    fontWeight: FontWeight.w500,
                    color: AveraTokens.textPrimary,
                    fontFeatures: [FontFeature.tabularFigures()],
                  ),
                ),
              ),
            ),
            Positioned(
              left: 10,
              right: 10,
              bottom: 9,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    '# ${tag.name}',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 13.5,
                      fontWeight: FontWeight.bold,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                  if (tag.hookQuote.isNotEmpty) ...[
                    const SizedBox(height: 3),
                    Text(
                      '“${tag.hookQuote}”',
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 10.5,
                        height: 1.35,
                        color: AveraTokens.textPrimary.withValues(alpha: 0.80),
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
}

class _PlotSceneCard extends StatelessWidget {
  const _PlotSceneCard({
    required this.scene,
    required this.fallbackTitle,
    required this.jumping,
    required this.resolveUrl,
    required this.pal,
    required this.onJump,
    required this.onOpenDetail,
  });

  final _PlotScene scene;
  final String fallbackTitle;
  final bool jumping;
  final String Function(String) resolveUrl;
  final AveraPalette pal;
  final VoidCallback onJump;
  final VoidCallback onOpenDetail;

  @override
  Widget build(BuildContext context) {
    final title = scene.chapterTitle.isNotEmpty ? scene.chapterTitle : fallbackTitle;
    final code = scene.number.isNotEmpty ? scene.number : scene.canonicalKey;
    final meta = scene.actors.isNotEmpty
        ? scene.actors.take(2).join(' · ')
        : scene.title;

    final largeText = MediaQuery.textScalerOf(context).scale(14) > 17 ||
        MediaQuery.sizeOf(context).width < 360;
    // The title and quote remain legible below the image when the artwork fails.
    final textFallback = DecoratedBox(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [pal.cardHi, pal.card],
        ),
      ),
      child: Center(child: Icon(Icons.play_circle_outline, size: 38, color: pal.ink)),
    );

    return Container(
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          GestureDetector(
            onTap: onJump,
            child: ClipRRect(
              borderRadius: BorderRadius.circular(11),
              child: AspectRatio(
                aspectRatio: 16 / 9,
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    _PlotCoverImage(
                      rawUrls: scene.horizontalImages,
                      resolveUrl: resolveUrl,
                      tick: 0,
                      stagger: 0,
                      fallback: textFallback,
                    ),
                    IgnorePointer(
                      child: DecoratedBox(
                        decoration: BoxDecoration(
                          gradient: LinearGradient(
                            begin: Alignment.topCenter,
                            end: Alignment.bottomCenter,
                            stops: const [0.35, 1.0],
                            colors: [
                              Colors.transparent,
                              AveraTokens.bgRoot.withValues(alpha: 0.86),
                            ],
                          ),
                        ),
                      ),
                    ),
                    Positioned(
                      left: 10,
                      right: 10,
                      bottom: 10,
                      child: Row(
                        children: [
                          GlassCapsule(
                            label: '▶ ${clock(scene.startMs / 1000.0)}',
                            active: true,
                            fontSize: 11,
                            padH: 9,
                            padV: 4,
                          ),
                          const SizedBox(width: 6),
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3.5),
                            decoration: BoxDecoration(
                              color: AveraTokens.bgRoot.withValues(alpha: 0.62),
                              borderRadius: BorderRadius.circular(8),
                            ),
                            child: Text(
                              scene.kind == 'nsfw' ? '高能幕' : '剧情幕',
                              style: const TextStyle(
                                fontSize: 10,
                                color: AveraTokens.textPrimary,
                              ),
                            ),
                          ),
                          const Spacer(),
                          if (!largeText)
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3.5),
                            decoration: BoxDecoration(
                              color: AveraTokens.bgRoot.withValues(alpha: 0.56),
                              borderRadius: BorderRadius.circular(8),
                            ),
                            child: Text(
                              jumping ? '定位中…' : '从这里播放',
                              style: const TextStyle(
                                fontSize: 10,
                                color: AveraTokens.textDim,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
          const SizedBox(height: 9),
          Text(
            title,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 14.5,
              fontWeight: FontWeight.bold,
              color: AveraTokens.textPrimary,
            ),
          ),
          if (scene.quoteText.isNotEmpty) ...[
            const SizedBox(height: 6),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
              decoration: BoxDecoration(
                color: pal.accent.withValues(alpha: 0.11),
                borderRadius: BorderRadius.circular(8),
              ),
              child: Row(
                children: [
                  Container(
                    width: 2.5,
                    height: 20,
                    decoration: BoxDecoration(
                      color: pal.accent,
                      borderRadius: BorderRadius.circular(2),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      '「${scene.quoteText}」',
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w500,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ],
          if (scene.detail.isNotEmpty) ...[
            const SizedBox(height: 5),
            Text(
              scene.detail,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 12,
                height: 1.45,
                color: AveraTokens.textDim,
              ),
            ),
          ],
          const SizedBox(height: 9),
          Row(
            children: [
              Expanded(
                child: Text.rich(
                  TextSpan(children: [
                    if (code.isNotEmpty)
                      TextSpan(
                        text: code,
                        style: TextStyle(
                          fontWeight: FontWeight.bold,
                          color: pal.ink,
                          fontFeatures: const [FontFeature.tabularFigures()],
                        ),
                      ),
                    if (meta.isNotEmpty) TextSpan(text: '  $meta'),
                  ]),
                  maxLines: largeText ? 2 : 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                ),
              ),
              const SizedBox(width: 8),
              GestureDetector(
                onTap: onOpenDetail,
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                  decoration: BoxDecoration(
                    color: pal.cardHi,
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: AveraTokens.stroke, width: 0.5),
                  ),
                  child: const Text(
                    '影片详情 ›',
                    style: TextStyle(fontSize: 11, color: AveraTokens.textDim),
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _PlotFilmCard extends StatelessWidget {
  const _PlotFilmCard({
    required this.film,
    required this.resolveUrl,
    required this.pal,
    required this.onTap,
  });

  final _PlotFilm film;
  final String Function(String) resolveUrl;
  final AveraPalette pal;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final code = film.number.isNotEmpty ? film.number : film.canonicalKey;
    final sub = film.actors.isNotEmpty ? film.actors.take(3).join(' · ') : film.studio;

    final thumbFallback = Container(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [pal.cardHi, pal.card],
        ),
      ),
      alignment: Alignment.center,
      padding: const EdgeInsets.symmetric(horizontal: 6),
      child: Text(
        code.isNotEmpty ? code : '影片',
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          fontSize: 11,
          fontWeight: FontWeight.bold,
          color: pal.ink,
        ),
      ),
    );

    return GestureDetector(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(
          color: pal.card,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: AveraTokens.stroke, width: 0.75),
        ),
        child: Row(
          children: [
            ClipRRect(
              borderRadius: BorderRadius.circular(10),
              child: SizedBox(
                width: 120,
                height: 68,
                child: _PlotCoverImage(
                  rawUrls: film.fanart.isNotEmpty ? [film.fanart] : const [],
                  resolveUrl: resolveUrl,
                  tick: 0,
                  stagger: 0,
                  fallback: thumbFallback,
                ),
              ),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (code.isNotEmpty)
                    Text(
                      code,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.bold,
                        color: pal.ink,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  if (film.title.isNotEmpty) ...[
                    const SizedBox(height: 3),
                    Text(
                      film.title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w500,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ],
                  if (sub.isNotEmpty) ...[
                    const SizedBox(height: 3),
                    Text(
                      sub,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 11,
                        color: AveraTokens.textFaint,
                      ),
                    ),
                  ],
                ],
              ),
            ),
            const Icon(
              Icons.chevron_right_rounded,
              size: 18,
              color: AveraTokens.textFaint,
            ),
          ],
        ),
      ),
    );
  }
}

/// 横版封面渲染：按序兜底与轻度轮换，已签名地址直接透传，坏图自动尝试下一张，无可用图回落文字卡片。
class _PlotCoverImage extends StatefulWidget {
  const _PlotCoverImage({
    required this.rawUrls,
    required this.resolveUrl,
    required this.tick,
    required this.stagger,
    required this.fallback,
  });

  final List<String> rawUrls;
  final String Function(String) resolveUrl;
  final int tick;
  final int stagger;
  final Widget fallback;

  @override
  State<_PlotCoverImage> createState() => _PlotCoverImageState();
}

class _PlotCoverImageState extends State<_PlotCoverImage> {
  final Set<String> _failed = <String>{};

  @override
  void didUpdateWidget(covariant _PlotCoverImage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!_sameStringList(oldWidget.rawUrls, widget.rawUrls)) {
      _failed.clear();
    }
  }

  void _markFailed(String raw) {
    if (_failed.contains(raw)) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (widget.rawUrls.contains(raw) && _failed.add(raw)) {
        setState(() {});
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final valid = <String>[];
    for (final raw in widget.rawUrls) {
      if (raw.isNotEmpty && !_failed.contains(raw)) {
        valid.add(raw);
      }
    }
    if (valid.isEmpty) {
      return widget.fallback;
    }
    final activeRaw = valid[(widget.tick + widget.stagger) % valid.length];
    final resolved = widget.resolveUrl(activeRaw);
    if (resolved.isEmpty) {
      _markFailed(activeRaw);
      return widget.fallback;
    }

    return AnimatedSwitcher(
      duration: const Duration(milliseconds: 520),
      switchInCurve: Curves.easeInOut,
      switchOutCurve: Curves.easeInOut,
      layoutBuilder: (currentChild, previousChildren) => Stack(
        fit: StackFit.expand,
        children: [
          ...previousChildren,
          if (currentChild != null) currentChild,
        ],
      ),
      child: Image.network(
        resolved,
        key: ValueKey<String>(resolved),
        fit: BoxFit.cover,
        width: double.infinity,
        height: double.infinity,
        gaplessPlayback: true,
        errorBuilder: (_, __, ___) {
          _markFailed(activeRaw);
          return widget.fallback;
        },
      ),
    );
  }
}

class _PlotTag {
  const _PlotTag({
    required this.id,
    required this.name,
    required this.filmCount,
    required this.sceneCount,
    required this.count,
    required this.covers,
    required this.hookQuote,
  });

  final int id;
  final String name;
  final int filmCount;
  final int sceneCount;
  final int count;
  final List<String> covers;
  final String hookQuote;

  int get displayCount {
    if (filmCount > 0) return filmCount;
    if (count > 0) return count;
    return sceneCount;
  }

  String get badgeText {
    if (filmCount > 0) return '$filmCount 部';
    if (count > 0) return '$count 部';
    return '$sceneCount 幕';
  }

  factory _PlotTag.fromJson(Map<String, dynamic> j) {
    final id = _cleanInt(j['id']);
    final name = _cleanStr(j['name']);
    final tag = _cleanStr(j['tag']);
    final covers = _collectUrls(j['covers'], j['cover']);
    return _PlotTag(
      id: id,
      name: name.isNotEmpty ? name : tag,
      filmCount: _cleanInt(j['film_count']),
      sceneCount: _cleanInt(j['scene_count']),
      count: _cleanInt(j['count']),
      covers: covers,
      hookQuote: _cleanStr(j['hook_quote']),
    );
  }
}

class _PlotScene {
  const _PlotScene({
    required this.metadataId,
    required this.canonicalKey,
    required this.number,
    required this.title,
    required this.actors,
    required this.chapterIdx,
    required this.chapterTitle,
    required this.quoteText,
    required this.detail,
    required this.kind,
    required this.startMs,
    required this.horizontalImages,
  });

  final int metadataId;
  final String canonicalKey;
  final String number;
  final String title;
  final List<String> actors;
  final int chapterIdx;
  final String chapterTitle;
  final String quoteText;
  final String detail;
  final String kind;
  final int startMs;
  final List<String> horizontalImages;

  String get uniqueKey => '$metadataId-$chapterIdx-$startMs';

  factory _PlotScene.fromJson(Map<String, dynamic> j) {
    final actors = <String>[];
    final rawActors = j['actors'];
    if (rawActors is List) {
      for (final a in rawActors) {
        final s = _cleanStr(a);
        if (s.isNotEmpty) actors.add(s);
      }
    }
    final imgs = <String>[];
    final thumb = _cleanStr(j['thumb']);
    final fanart = _cleanStr(j['fanart']);
    if (thumb.isNotEmpty) imgs.add(thumb);
    if (fanart.isNotEmpty && !imgs.contains(fanart)) imgs.add(fanart);
    return _PlotScene(
      metadataId: _cleanInt(j['metadata_id']),
      canonicalKey: _cleanStr(j['canonical_key']),
      number: _cleanStr(j['number']),
      title: _cleanStr(j['title']),
      actors: actors,
      chapterIdx: _cleanInt(j['chapter_idx']),
      chapterTitle: _cleanStr(j['chapter_title']),
      quoteText: _cleanStr(j['quote_text']),
      detail: _cleanStr(j['detail']),
      kind: _cleanStr(j['kind']),
      startMs: _cleanInt(j['start_ms']),
      horizontalImages: imgs,
    );
  }
}

class _PlotFilm {
  const _PlotFilm({
    required this.id,
    required this.canonicalKey,
    required this.number,
    required this.title,
    required this.fanart,
    required this.studio,
    required this.actors,
    required this.previewItem,
  });

  final int id;
  final String canonicalKey;
  final String number;
  final String title;
  final String fanart;
  final String studio;
  final List<String> actors;
  final MediaItem? previewItem;

  factory _PlotFilm.fromJson(Map<String, dynamic> j) {
    final actors = <String>[];
    final rawActors = j['actors'];
    if (rawActors is List) {
      for (final a in rawActors) {
        final s = _cleanStr(a);
        if (s.isNotEmpty) actors.add(s);
      }
    }
    MediaItem? item;
    try {
      item = MediaItem.fromJson(j);
    } catch (_) {
      item = null;
    }
    final ck = _cleanStr(j['canonical_key']);
    final numStr = _cleanStr(j['number']);
    final resolvedCk = ck.isNotEmpty
        ? ck
        : (item != null && item.canonicalKey.isNotEmpty ? item.canonicalKey : numStr);
    return _PlotFilm(
      id: _cleanInt(j['id'] ?? j['metadata_id']),
      canonicalKey: resolvedCk,
      number: numStr,
      title: _cleanStr(j['title']),
      fanart: _cleanStr(j['fanart']),
      studio: _cleanStr(j['studio']),
      actors: actors,
      previewItem: item,
    );
  }
}

String _cleanStr(Object? v) {
  if (v is String) return v.trim();
  return '';
}

int _cleanInt(Object? v) {
  if (v is num) return v.toInt();
  if (v is String) return int.tryParse(v.trim()) ?? 0;
  return 0;
}

List<String> _collectUrls(Object? listVal, Object? singleVal) {
  final out = <String>[];
  if (listVal is List) {
    for (final entry in listVal) {
      final s = _cleanStr(entry);
      if (s.isNotEmpty && !out.contains(s)) {
        out.add(s);
      }
    }
  }
  final fb = _cleanStr(singleVal);
  if (fb.isNotEmpty && !out.contains(fb)) {
    out.add(fb);
  }
  return out;
}

bool _sameStringList(List<String> a, List<String> b) {
  if (identical(a, b)) return true;
  if (a.length != b.length) return false;
  for (var i = 0; i < a.length; i++) {
    if (a[i] != b[i]) return false;
  }
  return true;
}
