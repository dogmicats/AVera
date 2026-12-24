import 'dart:async';
import 'dart:math' as math;
import 'dart:ui';
import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../widgets/tonight.dart';
import '../widgets/daily_quick_pick.dart';
import '../core/experience_focus.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/fx.dart';
import '../widgets/glass_kit.dart';
import '../widgets/mark_badges.dart';
import '../widgets/poster_card.dart';
import '../widgets/transfer_tray.dart';
import 'advanced_filter_page.dart';
import 'arrivals_page.dart';
import 'story_bookshelf_page.dart';
import 'library_page.dart';
import 'creators_page.dart';
import 'detail_page.dart';
import 'my_dramas.dart';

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

const double _kHeroWideBreakpoint = 720.0;
const int _kHeroIntervalStaticMs = 7000;
const int _kHeroIntervalLiveMs = 10500;
const double _kHeroPhoneInfoBaseH = 196.0;

class _HomePageState extends State<HomePage> with WidgetsBindingObserver {
  static bool _savedPreferStatic = false;

  final PageController _heroCtrl = PageController();
  final ScrollController _scrollCtrl = ScrollController();
  Timer? _heroTimer;
  Timer? _previewDelay;
  int? _previewTarget;
  final Map<int, String> _wideById = {};
  final Set<int> _attempted = {};

  bool _loading = true;
  String _error = '';
  int _heroIdx = 0;
  bool _quickPickOpen = false;
  int _dailySeg = 0; // 0 = 影片, 1 = 桥段
  double _lastOffset = 0;
  int _loadSeq = 0;
  String _loadedScopeKey = '';

  bool _preferStatic = false;
  bool _heroInView = true;
  bool _appResumed = true;
  bool _routeCovered = false;
  bool _userDraggingHero = false;
  double _heroAlpha = 1.0;
  int _firstHeroId = -1;
  double _lastHeroTopPad = 62.0;
  double _lastHeroSlideH = 380.0;
  String _heroTimerKey = '';
  final Map<int, bool> _failedFanart = <int, bool>{};
  final Map<int, bool> _failedPoster = <int, bool>{};
  final Map<int, String> _failedLiveUrl = <int, String>{};

  List<MediaItem> _heroItems = const [];
  List<MediaItem> _continueItems = const [];
  List<MediaItem> _dailyFilms = const [];
  List<Map<String, dynamic>> _dailyDecks = const [];
  String _dailyMode = 'all';
  int _dailyBatch = 0;
  bool _shufflingDaily = false;
  List<Map<String, dynamic>> _dailyScenes = const [];
  List<Map<String, dynamic>> _pinnedGroupRows = const [];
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
    WidgetsBinding.instance.addObserver(this);
    _preferStatic = _savedPreferStatic;
    _scrollCtrl.addListener(_onScroll);
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    if (resumed == _appResumed) return;
    setState(() => _appResumed = resumed);
    if (!resumed) {
      _cancelHeroTimer();
    }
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
      _cancelPreview();
      _wideById.clear();
      _attempted.clear();
      _loadSeq++;
      _heroItems = const [];
      _continueItems = const [];
      _dailyFilms = const [];
      _dailyScenes = const [];
      _dailyDecks = const [];
      _dailyMode = 'all';
      _dailyBatch = 0;
      _shufflingDaily = false;
      _heroTint = null;
      _heroTint2 = null;
      _heroIdx = 0;
      _dailySeg = 0;
      _firstHeroId = -1;
      _heroInView = true;
      _heroAlpha = 1.0;
      _failedFanart.clear();
      _failedPoster.clear();
      _failedLiveUrl.clear();
      _cancelHeroTimer();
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
    WidgetsBinding.instance.removeObserver(this);
    _cancelHeroTimer();
    _previewDelay?.cancel();
    _heroCtrl.dispose();
    _scrollCtrl.dispose();
    super.dispose();
  }

  void _cancelHeroTimer() {
    _heroTimerKey = '';
    _heroTimer?.cancel();
    _heroTimer = null;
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
    final slideH = _lastHeroSlideH;
    if (slideH > 0) {
      final ratio = ((_lastHeroTopPad + slideH - cur) / slideH).clamp(0.0, 1.0);
      final nextInView = delta < 0 ? ratio > 0.0 : ratio >= 0.15;
      if (nextInView != _heroInView) {
        setState(() => _heroInView = nextInView);
        if (!nextInView) {
          _cancelHeroTimer();
        }
      }
    }
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    _loadedScopeKey = reqScope;
    if (!app.isLoggedIn) {
      _loadSeq++;
      _cancelHeroTimer();
      setState(() {
        _heroItems = const [];
        _continueItems = const [];
        _dailyFilms = const [];
        _dailyDecks = const [];
        _dailyScenes = const [];
        _heroTint = null;
        _heroTint2 = null;
        _firstHeroId = -1;
        _failedFanart.clear();
        _failedPoster.clear();
        _failedLiveUrl.clear();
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
      final rawCatRows = home['category_rows'];
      final pinnedGroups = <Map<String, dynamic>>[];
      if (rawCatRows is List) {
        for (final row in rawCatRows) {
          if (row is Map && row['kind'] == 'group' && '${row['group_key'] ?? ''}'.isNotEmpty) {
            final rowItems = _parseMediaList(row['items']);
            if (rowItems.isNotEmpty) {
              pinnedGroups.add({
                'group_key': '${row['group_key']}',
                'title': '${row['title'] ?? row['name'] ?? row['group_key']}',
                'count': (row['count'] as num?)?.toInt() ?? rowItems.length,
                'items': rowItems,
              });
            }
          }
        }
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

      // The server signs the single-play wide preview for hero. The daily
      // recommendation strip is a different pool, even on the same screen.
      final recommended = _parseMediaList(home['recommend']);
      final distinctHero = homeHero.isNotEmpty &&
          (recommended.isEmpty || homeHero.first.id != recommended.first.id ||
           homeHero.any((item) => item.liveCoverWide.isNotEmpty));
      final nextHero = distinctHero
          ? homeHero
          : (origBanners.isNotEmpty
              ? origBanners
              : (homeBanners.isNotEmpty
                  ? homeBanners
                  : (homeHero.isNotEmpty ? homeHero : recent.take(6).toList())));
      final nextDaily = dailyFilms.isNotEmpty ? dailyFilms : recent;
      final nextFirstId = nextHero.isNotEmpty ? nextHero.first.id : -1;
      final batchChanged = _firstHeroId != -1 && nextFirstId != _firstHeroId;
      final nextHeroIdx = nextHero.isEmpty
          ? 0
          : (batchChanged ? 0 : _heroIdx.clamp(0, nextHero.length - 1));
      final heroIdxChanged = nextHeroIdx != _heroIdx;
      final reducedMotion = MediaQuery.disableAnimationsOf(context);
      final liveUrlById = <int, String>{
        for (final item in nextHero) item.id: _liveCoverSrc(item, currentApp),
      };

      setState(() {
        _failedFanart.removeWhere((id, _) => !liveUrlById.containsKey(id));
        _failedPoster.removeWhere((id, _) => !liveUrlById.containsKey(id));
        _wideById.removeWhere((id, _) => !liveUrlById.containsKey(id));
        _attempted.removeWhere((id) => !liveUrlById.containsKey(id));
        _failedLiveUrl.removeWhere(
          (id, url) => !liveUrlById.containsKey(id) || liveUrlById[id] != url,
        );
        _heroItems = nextHero;
        _heroIdx = nextHeroIdx;
        _firstHeroId = nextFirstId;
        _continueItems = cont;
        _dailyFilms = nextDaily;
        _dailyDecks = _parseMapList(home['daily_decks']);
        _dailyScenes = dailyScenes;
        _pinnedGroupRows = pinnedGroups;
        if (_dailyScenes.isEmpty) {
          _dailySeg = 0;
        } else if (!_dailyFilms.any((item) => item.id > 0)) {
          _dailySeg = 1;
        }
        if (batchChanged && !reducedMotion) {
          _heroAlpha = 0.25;
        } else {
          _heroAlpha = 1.0;
        }
        _loading = false;
      });
      if (batchChanged && !reducedMotion) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted && _heroAlpha != 1.0) {
            setState(() => _heroAlpha = 1.0);
          }
        });
      }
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
    if (mounted && !_routeCovered) {
      setState(() => _routeCovered = true);
      _cancelHeroTimer();
    }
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
      if (!mounted) return;
      if (_routeCovered) {
        setState(() => _routeCovered = false);
      }
      _load();
    });
  }

  bool _computeHeroActive(BuildContext context) {
    if (!mounted || !_appResumed || _routeCovered || !_heroInView) {
      return false;
    }
    if (!TickerMode.valuesOf(context).enabled) {
      return false;
    }
    final route = ModalRoute.of(context);
    if (route != null && !route.isCurrent) {
      return false;
    }
    return true;
  }

  String _rawLiveWide(MediaItem item) => item.liveCoverWide.trim().isNotEmpty
      ? item.liveCoverWide.trim()
      : _wideById[item.id] ?? '';

  void _cancelPreview() {
    _previewDelay?.cancel();
    _previewDelay = null;
    _previewTarget = null;
  }

  void _preparePreview(AveraAppState app, bool enabled) {
    final item = enabled && app.isLoggedIn && _heroIdx < _heroItems.length
        ? _heroItems[_heroIdx]
        : null;
    if (item == null || item.id <= 0 || _rawLiveWide(item).isNotEmpty) {
      _cancelPreview();
      return;
    }
    if (_previewTarget == item.id) return;
    _cancelPreview();
    if (_attempted.contains(item.id)) return;
    _previewTarget = item.id;
    final scope = _scopeKey(app);
    _previewDelay = Timer(const Duration(milliseconds: 600), () async {
      if (!mounted || _previewTarget != item.id || _scopeKey(app) != scope ||
          !_appResumed || _routeCovered || !_heroInView || _preferStatic) {
        return;
      }
      _attempted.add(item.id);
      try {
        final r = await app.api.postJson(
          '/api/user/items/${item.id}/live-cover/ensure',
          body: {'variant': 'wide', 'once': true},
          timeout: const Duration(seconds: 35),
        );
        if (!mounted || _scopeKey(app) != scope ||
            !_heroItems.any((current) => current.id == item.id)) {
          return;
        }
        final url = r['url'];
        if (r['ok'] == true && url is String && url.startsWith('/api/')) {
          setState(() => _wideById[item.id] = url);
        } else if (r['busy'] == true) {
          _attempted.remove(item.id);
        }
      } catch (_) {
        // Leave the two static surfaces in place. A later visit can retry.
        if (mounted && _scopeKey(app) == scope) _attempted.remove(item.id);
      }
    });
  }

  String _liveCoverSrc(MediaItem item, AveraAppState app) {
    final raw = _rawLiveWide(item);
    if (raw.isEmpty) return '';
    return app.api.resolveUrl(raw);
  }

  String _primaryWideRaw(MediaItem item) {
    final f = item.fanart.trim();
    if (f.isNotEmpty) return f;
    if (item.coverHint != null) return '';
    final lg = item.urls.thumbLg.trim();
    if (lg.isNotEmpty) return lg;
    return '';
  }

  String _primaryPosterRaw(MediaItem item) {
    final p = item.poster.trim();
    if (p.isNotEmpty) return p;
    if (item.coverHint != null) return '';
    final md = item.urls.thumbMd.trim();
    if (md.isNotEmpty) return md;
    final sm = item.urls.thumbSm.trim();
    if (sm.isNotEmpty) return sm;
    return '';
  }

  ({String headline, String eyebrow, String detail}) _coverHintCopy(
    CoverHint h, {
    String number = '',
  }) {
    final numText = number.trim();
    final title = h.title.trim();
    final creator = h.creator.trim();
    final group = h.group.trim();
    final detail = h.detail.trim();
    final headline = title.isNotEmpty
        ? title
        : (creator.isNotEmpty ? creator : group);
    final eyebrowParts = <String>[
      if (numText.isNotEmpty && numText != headline) numText,
      if (creator.isNotEmpty && creator != headline && creator != numText)
        creator,
      if (group.isNotEmpty &&
          group != headline &&
          group != creator &&
          group != numText)
        group,
    ];
    final eyebrow = eyebrowParts.join(' · ');
    final safeDetail = (detail.isNotEmpty &&
            detail != headline &&
            detail != eyebrow &&
            !eyebrowParts.contains(detail))
        ? detail
        : '';
    return (headline: headline, eyebrow: eyebrow, detail: safeDetail);
  }

  // The title belongs to the information panel, even when both images are absent.
  String _stageCreator(MediaItem item) {
    final hint = item.coverHint;
    if (hint == null || item.number.trim().isNotEmpty) return '';
    final name = hint.creator.trim();
    return name == _coverHintCopy(hint).headline ? '' : name;
  }

  Widget _hintStage(MediaItem item, AveraPalette pal) {
    final hint = item.coverHint!;
    final creator = _stageCreator(item);
    final accent = hint.variant.isEven ? pal.accent : pal.accent2;
    return DecoratedBox(
      decoration: coverHintDecoration(hint, pal),
      child: Stack(
        fit: StackFit.expand,
        children: [
          Align(
            alignment: Alignment(0.68, hint.variant % 3 * 0.25 - 0.25),
            child: FractionallySizedBox(
              heightFactor: 0.86,
              child: AspectRatio(
                aspectRatio: 1,
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    gradient: RadialGradient(
                      colors: [
                        accent.withValues(alpha: 0.06),
                        accent.withValues(alpha: 0.24),
                        accent.withValues(alpha: 0.04),
                      ],
                      stops: const [0, 0.78, 1],
                    ),
                  ),
                  child: Center(
                    child: Icon(Icons.movie_filter_outlined,
                        size: 62, color: pal.ink.withValues(alpha: 0.25)),
                  ),
                ),
              ),
            ),
          ),
          if (creator.isNotEmpty)
            Align(
              alignment: const Alignment(-0.72, 0),
              child: FractionallySizedBox(
                widthFactor: 0.56,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    coverHintAccentBar(hint, pal),
                    const SizedBox(height: 8),
                    Flexible(
                      child: Text(
                        creator,
                        overflow: TextOverflow.ellipsis,
                        maxLines: 2,
                        style: const TextStyle(
                          color: AveraTokens.textPrimary,
                          fontSize: 23,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _hintPoster(CoverHint hint, AveraPalette pal) => DecoratedBox(
        decoration: coverHintDecoration(hint, pal),
        child: Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(hint.cloud ? Icons.cloud_outlined : Icons.theaters_outlined,
                  color: pal.ink, size: 23),
              if (hint.cloud)
                const Text('网盘',
                    style: TextStyle(fontSize: 11, color: AveraTokens.textDim)),
            ],
          ),
        ),
      );

  Widget _buildCoverHintSurface(
    CoverHint h,
    AveraPalette pal, {
    String number = '',
    Widget? topTrailing,
  }) {
    final copy = _coverHintCopy(h, number: number);
    final sub = copy.eyebrow;
    return MediaQuery.withClampedTextScaling(
      maxScaleFactor: 1.25,
      child: Container(
        padding: const EdgeInsets.all(12),
        decoration: coverHintDecoration(h, pal),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisAlignment: topTrailing != null
              ? MainAxisAlignment.spaceBetween
              : MainAxisAlignment.end,
          children: [
            if (topTrailing != null)
              Row(
                children: [
                  coverHintAccentBar(h, pal),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Align(
                      alignment: Alignment.centerRight,
                      child: topTrailing,
                    ),
                  ),
                ],
              ),
            Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                if (topTrailing == null)
                  coverHintAccentBar(h, pal),
                if (sub.isNotEmpty) ...[
                  const SizedBox(height: 6),
                  Text(
                    sub,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 11,
                      color: pal.ink,
                    ),
                  ),
                ],
                if (copy.headline.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(
                    copy.headline,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w700,
                      height: 1.25,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                ],
                if (copy.detail.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(
                    copy.detail,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 11,
                      color: AveraTokens.textDim,
                    ),
                  ),
                ],
              ],
            ),
          ],
        ),
      ),
    );
  }

  String _staticStageRaw(MediaItem item) {
    final wideRaw = _primaryWideRaw(item);
    final posterRaw = _primaryPosterRaw(item);
    final fanartFailed = _failedFanart[item.id] == true;
    final posterFailed = _failedPoster[item.id] == true;
    if (wideRaw.isNotEmpty && !fanartFailed) return wideRaw;
    if (posterRaw.isNotEmpty && !posterFailed) return posterRaw;
    return '';
  }

  String _posterThumbRaw(MediaItem item) {
    final posterRaw = _primaryPosterRaw(item);
    final wideRaw = _primaryWideRaw(item);
    final posterFailed = _failedPoster[item.id] == true;
    final fanartFailed = _failedFanart[item.id] == true;
    if (posterRaw.isNotEmpty && !posterFailed) return posterRaw;
    if (wideRaw.isNotEmpty && !fanartFailed) return wideRaw;
    return '';
  }

  void _markStaticImageFailed(MediaItem item, String failedRaw) {
    if (!mounted || failedRaw.isEmpty) return;
    final wideRaw = _primaryWideRaw(item);
    final posterRaw = _primaryPosterRaw(item);
    var changed = false;
    if (failedRaw == wideRaw && _failedFanart[item.id] != true) {
      _failedFanart[item.id] = true;
      changed = true;
    }
    if (failedRaw == posterRaw && _failedPoster[item.id] != true) {
      _failedPoster[item.id] = true;
      changed = true;
    }
    if (changed) {
      setState(() {});
    }
  }

  bool _isLiveFailed(MediaItem item, AveraAppState app) {
    final liveUrl = _liveCoverSrc(item, app);
    return liveUrl.isNotEmpty && _failedLiveUrl[item.id] == liveUrl;
  }

  bool _hasLiveCandidate(MediaItem item, bool reducedMotion) =>
      _rawLiveWide(item).isNotEmpty && !reducedMotion;

  bool _canShowLive(
    MediaItem item,
    int index, {
    required bool active,
    required bool reducedMotion,
    required AveraAppState app,
  }) {
    if (!mounted ||
        !active ||
        index != _heroIdx ||
        _preferStatic ||
        reducedMotion) {
      return false;
    }
    final liveUrl = _liveCoverSrc(item, app);
    if (liveUrl.isEmpty) return false;
    return _failedLiveUrl[item.id] != liveUrl;
  }

  void _markLiveFailed(MediaItem item, String liveUrl) {
    if (!mounted || liveUrl.isEmpty || _failedLiveUrl[item.id] == liveUrl) {
      return;
    }
    setState(() {
      _failedLiveUrl[item.id] = liveUrl;
    });
  }

  void _toggleStaticMode(MediaItem item, AveraAppState app) {
    setState(() {
      if (_preferStatic) {
        _preferStatic = false;
        _savedPreferStatic = false;
        _failedLiveUrl.remove(item.id);
      } else if (_isLiveFailed(item, app)) {
        _failedLiveUrl.remove(item.id);
      } else {
        _preferStatic = true;
        _savedPreferStatic = true;
      }
    });
  }

  void _syncHeroTimerState({
    required AveraAppState app,
    required bool active,
    required bool reducedMotion,
  }) {
    final shouldRun =
        active && !reducedMotion && !_userDraggingHero && _heroItems.length > 1;
    final curItem = (_heroIdx >= 0 && _heroIdx < _heroItems.length)
        ? _heroItems[_heroIdx]
        : null;
    final isLive = shouldRun &&
        curItem != null &&
        _canShowLive(
          curItem,
          _heroIdx,
          active: active,
          reducedMotion: reducedMotion,
          app: app,
        );
    final intervalMs =
        isLive ? _kHeroIntervalLiveMs : _kHeroIntervalStaticMs;
    final nextKey = shouldRun
        ? 'run|$_heroIdx|${_heroItems.length}|${curItem?.id ?? 0}|$intervalMs'
        : 'off';
    if (nextKey == _heroTimerKey) return;
    _heroTimerKey = nextKey;
    _heroTimer?.cancel();
    _heroTimer = null;
    if (!shouldRun) return;
    _heroTimer = Timer(Duration(milliseconds: intervalMs), () {
      if (!mounted || _heroItems.length <= 1 || !_heroCtrl.hasClients) return;
      if (_userDraggingHero) return;
      final next = (_heroIdx + 1) % _heroItems.length;
      _heroTimerKey = '';
      _heroCtrl.animateToPage(
        next,
        duration: const Duration(milliseconds: 520),
        curve: Curves.easeOutCubic,
      );
    });
  }

  String _heroDurationText(int seconds) {
    if (seconds <= 0) return '';
    if (seconds < 60) return '$seconds秒';
    return runtimeText(seconds);
  }

  String _heroMetaLine(MediaItem item) {
    final f = item.fileFact;
    final actualSec = (f != null && !f.missing) ? f.displaySeconds : null;
    final rt = (actualSec != null && actualSec > 0)
        ? '${f!.online ? (f.displayParts > 1 ? "分段合计" : "文件时长") : "离线记录"} ${_heroDurationText(actualSec)}'
        : (item.runtimeSec > 0
            ? '资料片长 ${_heroDurationText(item.runtimeSec)}'
            : '');
    final studio = item.studio.trim();
    if (rt.isNotEmpty && studio.isNotEmpty) return '$rt · $studio';
    if (rt.isNotEmpty) return rt;
    return studio;
  }

  double _phoneInfoHeight(double cardW, double textScale) {
    final s = textScale.clamp(1.0, 2.5);
    final narrow = cardW < 340;
    if (s <= 1.02 && !narrow) return _kHeroPhoneInfoBaseH;
    final topBarH = (narrow && s >= 1.25) ? 46.0 * s : 26.0 * s;
    final titleAndMetaH = (44.0 + 30.0 + 18.0) * s + 16.0;
    final btnH = (34.0 * s).ceilToDouble();
    final buttonsWrap = (narrow && s >= 1.15) || s >= 1.45;
    final buttonsH = buttonsWrap ? (btnH * 2 + 10.0) : btnH;
    final rightH = titleAndMetaH + 10.0 + buttonsH;
    final posterH = narrow ? 102.0 : 120.0;
    final bodyH = rightH > posterH ? rightH : posterH;
    final total = 22.0 + topBarH + 10.0 + bodyH;
    return total > _kHeroPhoneInfoBaseH
        ? total.ceilToDouble()
        : _kHeroPhoneInfoBaseH;
  }

  double _wideSlideHeight(
    double infoW,
    double mediaH,
    double containerW,
    double textScale,
  ) {
    final s = textScale.clamp(1.0, 2.5);
    if (s <= 1.02) return mediaH;
    final large = containerW >= 900;
    final posterH = large ? 129.0 : 108.0;
    final narrowInfo = infoW < 310;
    final topBarH = (narrowInfo && s >= 1.35) ? 48.0 * s : 26.0 * s;
    final titleAndMetaH = ((large ? 48.0 : 42.0) + 28.0 + 18.0) * s + 14.0;
    final midH = titleAndMetaH > posterH ? titleAndMetaH : posterH;
    final btnH = (36.0 * s).ceilToDouble();
    final buttonsWrap = narrowInfo && s >= 1.2;
    final buttonsH = buttonsWrap ? (btnH * 2 + 8.0) : btnH;
    final needed = 24.0 + topBarH + 12.0 + midH + 12.0 + buttonsH;
    return needed > mediaH ? needed.ceilToDouble() : mediaH;
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final top = MediaQuery.paddingOf(context).top;
    final textScaler = MediaQuery.textScalerOf(context);
    final headerScale = (textScaler.scale(20.0) / 20.0).clamp(1.0, 4.0);
    final compactHeader = MediaQuery.sizeOf(context).width / headerScale < 360;
    final reducedMotion = MediaQuery.disableAnimationsOf(context);
    final heroActive = !_loading &&
        !(_error.isNotEmpty && _heroItems.isEmpty && _dailyFilms.isEmpty) &&
        _computeHeroActive(context);
    _preparePreview(app, heroActive && !_preferStatic && !reducedMotion);
    _syncHeroTimerState(
      app: app,
      active: heroActive,
      reducedMotion: reducedMotion,
    );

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
                  // 1. Top Hero Carousel (1:1 HeroBanner.ets state machine & responsive layout)
                  SliverToBoxAdapter(
                    child: _buildHeroSection(
                      context,
                      app,
                      pal,
                      topInset: top,
                      active: heroActive,
                      reducedMotion: reducedMotion,
                    ),
                  ),

                  const SliverToBoxAdapter(child: SizedBox(height: 6)),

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
            left: compactHeader ? 10 : AveraTokens.pagePad,
            right: compactHeader ? 10 : AveraTokens.pagePad,
            height: 46,
            child: _buildTopHeader(
              context,
              pal: pal,
              compactHeader: compactHeader,
              textScaler: textScaler,
              headerScale: headerScale,
            ),
          ),
        ],
      ),
    ),
    );
  }

  double _measureBrandTextWidth(
    BuildContext context, {
    required double fontSize,
    required TextScaler textScaler,
  }) {
    final style = DefaultTextStyle.of(context).style.copyWith(
          fontSize: fontSize,
          fontWeight: FontWeight.w700,
        );
    final painter = TextPainter(
      text: TextSpan(text: 'AVera', style: style),
      maxLines: 1,
      textDirection: Directionality.of(context),
      textScaler: textScaler,
    )..layout();
    final width = painter.width;
    painter.dispose();
    return width;
  }

  Widget _buildTopHeader(
    BuildContext context, {
    required AveraPalette pal,
    required bool compactHeader,
    required TextScaler textScaler,
    required double headerScale,
  }) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final inset = compactHeader ? 10.0 : AveraTokens.pagePad;
        final availW = constraints.maxWidth.isFinite
            ? constraints.maxWidth
            : (MediaQuery.sizeOf(context).width - inset * 2)
                .clamp(0.0, double.infinity);
        final isCompact = compactHeader || availW < 320;
        final isTight = availW < 310;

        const searchSize = 44.0;
        final rightGap = availW < 280 ? 4.0 : (isCompact ? 6.0 : 8.0);
        final centerPadH = isCompact ? 4.0 : 6.0;
        // Keep room for the active transfer badge and the two-digit queue
        // maximum even when a late update fills a previously empty launcher.
        const transferReserve = 42.0;
        final centerReserve = 60.0 + centerPadH * 2 +
            textScaler.scale(12.5) * 2 + textScaler.scale(11) * 2;
        final brandBudget = (availW -
                searchSize -
                rightGap -
                transferReserve -
                centerReserve)
            .clamp(44.0, double.infinity);

        final maxVisualFs = isCompact ? 18.0 : 24.0;
        final baseFs = isCompact ? 18.0 : 20.0;
        final scaledBase = textScaler.scale(baseFs);
        double brandFs = scaledBase > maxVisualFs
            ? (baseFs * (maxVisualFs / scaledBase)).clamp(4.0, baseFs)
            : baseFs;

        final brandPadH = isTight ? 8.0 : (isCompact ? 10.0 : 14.0);
        final brandIconSize = isTight ? 20.0 : 22.0;
        final brandGap = isTight ? 5.0 : (isCompact ? 6.0 : 8.0);
        final brandChrome = brandPadH * 2 + 1.5 + brandIconSize + brandGap;
        final safeTextBudget = brandBudget - brandChrome - 1.0;

        bool iconOnlyBrand = safeTextBudget <= 0;
        if (!iconOnlyBrand) {
          final measured = _measureBrandTextWidth(
            context,
            fontSize: brandFs,
            textScaler: textScaler,
          );
          if (measured > safeTextBudget) {
            const minVisualFs = 14.0;
            final minFs = (minVisualFs / headerScale).clamp(4.0, brandFs);
            final minMeasured = _measureBrandTextWidth(
              context,
              fontSize: minFs,
              textScaler: textScaler,
            );
            if (minMeasured > safeTextBudget) {
              iconOnlyBrand = true;
            } else {
              final candidate =
                  (brandFs * (safeTextBudget / measured)).clamp(minFs, brandFs);
              final rechecked = _measureBrandTextWidth(
                context,
                fontSize: candidate,
                textScaler: textScaler,
              );
              brandFs = rechecked <= safeTextBudget ? candidate : minFs;
            }
          }
        }

        final effectiveIconSize = iconOnlyBrand ? 22.0 : brandIconSize;
        final brandIcon = ClipRRect(
          borderRadius: BorderRadius.circular(6),
          child: Image.asset(
            'assets/icon/avera-icon-1024.png',
            width: effectiveIconSize,
            height: effectiveIconSize,
            errorBuilder: (_, __, ___) => Icon(
              Icons.play_circle_filled_rounded,
              color: pal.accent,
              size: effectiveIconSize - 2,
            ),
          ),
        );

        final brandBadge = iconOnlyBrand
            ? Semantics(
                container: true,
                label: 'AVera',
                excludeSemantics: true,
                child: GlassBox(
                  radius: 23,
                  padH: 10,
                  padV: 9,
                  height: 46,
                  child: brandIcon,
                ),
              )
            : ConstrainedBox(
                constraints: BoxConstraints(maxWidth: brandBudget),
                child: GlassBox(
                  radius: 23,
                  padH: brandPadH,
                  padV: 9,
                  height: 46,
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      brandIcon,
                      SizedBox(width: brandGap),
                      Flexible(
                        child: PageTitle(text: 'AVera', fs: brandFs),
                      ),
                    ],
                  ),
                ),
              );

        return Row(
          children: [
            brandBadge,
            Expanded(
              child: Padding(
                padding: EdgeInsets.symmetric(horizontal: centerPadH),
                child: const Align(
                  alignment: Alignment.center,
                  child: TonightLauncher(),
                ),
              ),
            ),
            // Unified circular search sphere with >=44px tap width (1:1 HomeTab.ets:1059)
            Semantics(
              button: true,
              label: '搜索',
              child: GlassIconButton(
                icon: Icons.search_rounded,
                size: searchSize,
                iconSize: 18,
                radius: searchSize / 2,
                onTap: widget.onOpenSearch,
              ),
            ),
            SizedBox(width: rightGap),
            const TransferTrayButton(),
          ],
        );
      },
    );
  }

  /// 1:1 translation of Harmony HeroBanner.ets:
  /// - Phone (<720): unobstructed 16:9 MediaStage above, fixed left vertical poster + right meta/actions below;
  /// - Wide (>=720): left static poster & meta/actions, right unobstructed 16:9 MediaStage;
  /// - Signed single-play live_cover_wide overlays the bright static stage only on the current visible slide
  ///   when motion is not reduced and manual static mode is off; non-current/offscreen slides never decode live.
  Widget _buildHeroSection(
    BuildContext context,
    AveraAppState app,
    AveraPalette pal, {
    required double topInset,
    required bool active,
    required bool reducedMotion,
  }) {
    final topPad = topInset + 62.0;
    _lastHeroTopPad = topPad;

    if (_heroItems.isEmpty) {
      return Padding(
        padding: EdgeInsets.only(top: topPad, bottom: 12),
        child: SizedBox(
          height: 240,
          child: AveraEmptyState(
            icon: Icons.movie_filter_rounded,
            title: '片库暂无影片',
            subtitle: '请先在服务端扫描媒体目录后下拉刷新',
            actionLabel: '刷新',
            onAction: _load,
          ),
        ),
      );
    }

    final glow = _heroTint ?? pal.accent;
    final glow2 = _heroTint2 ?? pal.accent2;
    final currentHeroId = (_heroIdx >= 0 && _heroIdx < _heroItems.length)
        ? _heroItems[_heroIdx].id
        : 0;

    return ExperienceFocusItem(
      itemId: currentHeroId,
      priority: 0,
      api: app.api,
      loggedIn: app.isLoggedIn,
      child: LayoutBuilder(
        builder: (context, constraints) {
          final containerW = constraints.maxWidth > 0
              ? constraints.maxWidth
              : MediaQuery.sizeOf(context).width;
          final isWide = containerW >= _kHeroWideBreakpoint;
          final cardW = (containerW - AveraTokens.pagePad * 2)
              .clamp(240.0, double.infinity);
          final textScale =
              (MediaQuery.textScalerOf(context).scale(14.0) / 14.0)
                  .clamp(1.0, 2.5);
          final phoneMediaH = (cardW * 9 / 16).roundToDouble();
          final phoneInfoH = _phoneInfoHeight(cardW, textScale);
          final wideMediaW = (cardW * 0.58).roundToDouble().clamp(0.0, 640.0);
          final wideMediaH = (wideMediaW * 9 / 16).roundToDouble();
          final wideInfoW = (cardW - wideMediaW).clamp(0.0, double.infinity);
          final wideSlideH =
              _wideSlideHeight(wideInfoW, wideMediaH, containerW, textScale);
          final slideH = isWide ? wideSlideH : (phoneMediaH + phoneInfoH);
          final posterW = isWide
              ? (containerW >= 900 ? 86.0 : 72.0)
              : (cardW < 340 ? 68.0 : 80.0);
          final posterH = isWide
              ? (containerW >= 900 ? 129.0 : 108.0)
              : (cardW < 340 ? 102.0 : 120.0);

          _lastHeroSlideH = slideH;

          return AnimatedOpacity(
            opacity: _heroAlpha,
            duration: reducedMotion
                ? Duration.zero
                : const Duration(milliseconds: 260),
            curve: Curves.easeOut,
            child: Padding(
              padding: EdgeInsets.only(top: topPad, bottom: 12),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  SizedBox(
                    width: double.infinity,
                    height: slideH + 10,
                    child: NotificationListener<ScrollNotification>(
                      onNotification: (notification) {
                        if (notification is ScrollStartNotification &&
                            notification.dragDetails != null) {
                          if (!_userDraggingHero) {
                            _userDraggingHero = true;
                            _cancelHeroTimer();
                          }
                        } else if (notification is ScrollEndNotification) {
                          if (_userDraggingHero) {
                            _userDraggingHero = false;
                            _syncHeroTimerState(
                              app: app,
                              active: active,
                              reducedMotion: reducedMotion,
                            );
                          }
                        }
                        return false;
                      },
                      child: PageView.builder(
                        controller: _heroCtrl,
                        itemCount: _heroItems.length,
                        onPageChanged: (i) {
                          setState(() => _heroIdx = i);
                          _loadHeroPalette(i);
                        },
                        itemBuilder: (_, idx) {
                          final item = _heroItems[idx];
                          final showLive = _canShowLive(
                            item,
                            idx,
                            active: active,
                            reducedMotion: reducedMotion,
                            app: app,
                          );
                          final hasLive =
                              _hasLiveCandidate(item, reducedMotion);
                          final liveFailed = _isLiveFailed(item, app);
                          final cardDecoration = BoxDecoration(
                            color: const Color(0xFF0B0A10),
                            borderRadius:
                                BorderRadius.circular(AveraTokens.rCard),
                            border: Border.all(
                              color: AveraTokens.textPrimary
                                  .withValues(alpha: 0.14),
                              width: 0.75,
                            ),
                            boxShadow: [
                              BoxShadow(
                                color: AveraTokens.bgRoot
                                    .withValues(alpha: 0.55),
                                blurRadius: 22,
                                offset: const Offset(0, 8),
                              ),
                            ],
                          );

                          final mediaStage = _buildHeroMediaStage(
                            item: item,
                            app: app,
                            pal: pal,
                            showLive: showLive,
                            width: isWide ? wideMediaW : double.infinity,
                            height: isWide ? wideMediaH : phoneMediaH,
                          );

                          final infoPanel = _buildHeroInfoPanel(
                            item: item,
                            app: app,
                            pal: pal,
                            glow: glow,
                            glow2: glow2,
                            isWide: isWide,
                            containerW: containerW,
                            width: isWide ? wideInfoW : double.infinity,
                            height: isWide ? wideSlideH : phoneInfoH,
                            posterW: posterW,
                            posterH: posterH,
                            textScale: textScale,
                            showLive: showLive,
                            hasLiveCandidate: hasLive,
                            liveFailed: liveFailed,
                            reducedMotion: reducedMotion,
                          );

                          return Padding(
                            padding: const EdgeInsets.fromLTRB(
                              AveraTokens.pagePad,
                              0,
                              AveraTokens.pagePad,
                              10,
                            ),
                            child: GestureDetector(
                              onTap: () => _openDetail(item),
                              // The border belongs to the paint layer. Container would deduct
                              // both border widths from the fixed 16:9 preview and details.
                              child: DecoratedBox(
                                decoration: cardDecoration,
                                child: ClipRRect(
                                  borderRadius:
                                      BorderRadius.circular(AveraTokens.rCard),
                                  child: Stack(
                                    fit: StackFit.expand,
                                    children: [
                                      if (item.fanart.isNotEmpty || item.poster.isNotEmpty)
                                        Positioned.fill(
                                          child: Opacity(
                                            opacity: 0.42,
                                            child: ImageFiltered(
                                              imageFilter: ImageFilter.blur(sigmaX: 28, sigmaY: 28),
                                              child: AveraCachedImage(
                                                url: app.api.resolveUrl(
                                                  item.fanart.isNotEmpty ? item.fanart : item.poster,
                                                ),
                                                fit: BoxFit.cover,
                                              ),
                                            ),
                                          ),
                                        ),
                                      Positioned.fill(
                                        child: DecoratedBox(
                                          decoration: BoxDecoration(
                                            gradient: LinearGradient(
                                              begin: isWide ? Alignment.centerLeft : Alignment.topCenter,
                                              end: isWide ? Alignment.centerRight : Alignment.bottomCenter,
                                              colors: const [
                                                Color(0xC20B0A10),
                                                Color(0xE80B0A10),
                                              ],
                                            ),
                                          ),
                                        ),
                                      ),
                                      isWide
                                          ? Row(
                                              crossAxisAlignment:
                                                  CrossAxisAlignment.stretch,
                                              children: [
                                                infoPanel,
                                                SizedBox(
                                                  width: wideMediaW,
                                                  height: wideSlideH,
                                                  child: Stack(
                                                    fit: StackFit.expand,
                                                    children: [
                                                      mediaStage,
                                                      IgnorePointer(
                                                        child: DecoratedBox(
                                                          decoration: const BoxDecoration(
                                                            gradient: LinearGradient(
                                                              begin: Alignment.centerLeft,
                                                              end: Alignment.centerRight,
                                                              stops: [0.0, 0.22, 0.4],
                                                              colors: [
                                                                Color(0xCC0B0A10),
                                                                Color(0x400B0A10),
                                                                Color(0x000B0A10),
                                                              ],
                                                            ),
                                                          ),
                                                        ),
                                                      ),
                                                    ],
                                                  ),
                                                ),
                                              ],
                                            )
                                          : Column(
                                              children: [
                                                Stack(
                                                  children: [
                                                    mediaStage,
                                                    Positioned.fill(
                                                      child: IgnorePointer(
                                                        child: DecoratedBox(
                                                          decoration: const BoxDecoration(
                                                            gradient: LinearGradient(
                                                              begin: Alignment.topCenter,
                                                              end: Alignment.bottomCenter,
                                                              stops: [0.55, 0.85, 1.0],
                                                              colors: [
                                                                Color(0x000B0A10),
                                                                Color(0x880B0A10),
                                                                Color(0xE60B0A10),
                                                              ],
                                                            ),
                                                          ),
                                                        ),
                                                      ),
                                                    ),
                                                  ],
                                                ),
                                                infoPanel,
                                              ],
                                            ),
                                    ],
                                  ),
                                ),
                              ),
                            ),
                          );
                        },
                      ),
                    ),
                  ),
                  if (_heroItems.length > 1)
                    SizedBox(
                      height: 10,
                      child: Row(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: List.generate(_heroItems.length, (i) {
                          final isCurrent = i == _heroIdx;
                          return AnimatedContainer(
                            duration: reducedMotion
                                ? Duration.zero
                                : const Duration(milliseconds: 220),
                            curve: Curves.easeOutCubic,
                            width: isCurrent ? 18 : 5,
                            height: 4,
                            margin: EdgeInsets.only(left: i == 0 ? 0 : 5),
                            decoration: BoxDecoration(
                              color: AveraTokens.textPrimary.withValues(
                                alpha: isCurrent ? 0.92 : 0.28,
                              ),
                              borderRadius: BorderRadius.circular(2),
                            ),
                          );
                        }),
                      ),
                    ),
                ],
              ),
            ),
          );
        },
      ),
    );
  }

  Widget _buildHeroMediaStage({
    required MediaItem item,
    required AveraAppState app,
    required AveraPalette pal,
    required bool showLive,
    required double width,
    required double height,
  }) {
    final staticRaw = _staticStageRaw(item);
    final staticUrl =
        staticRaw.isNotEmpty ? app.api.resolveUrl(staticRaw) : '';
    final liveUrl = showLive ? _liveCoverSrc(item, app) : '';

    return SizedBox(
      width: width,
      height: height,
      child: ClipRect(
        child: Stack(
          fit: StackFit.expand,
          children: [
            ColoredBox(color: pal.cardHi),
            if (staticUrl.isNotEmpty)
              Image.network(
                staticUrl,
                key: ValueKey('hero-static-${item.id}-$staticUrl'),
                fit: BoxFit.cover,
                width: double.infinity,
                height: double.infinity,
                gaplessPlayback: true,
                errorBuilder: (_, __, ___) {
                  WidgetsBinding.instance.addPostFrameCallback(
                    (_) => _markStaticImageFailed(item, staticRaw),
                  );
                  return const SizedBox.shrink();
                },
              )
            else if (item.coverHint != null)
              _hintStage(item, pal)
            else
              Center(
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16),
                  child: Text(
                    item.number.isNotEmpty
                        ? item.number
                        : (item.displayTitle.isNotEmpty
                            ? item.displayTitle
                            : item.title),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w500,
                      color: AveraTokens.textFaint,
                    ),
                  ),
                ),
              ),
            if (showLive && liveUrl.isNotEmpty)
              _HeroLiveOverlay(
                key: ValueKey('hero-live-${item.id}-$liveUrl'),
                url: liveUrl,
                background: pal.cardHi,
                onError: () => _markLiveFailed(item, liveUrl),
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildHeroPosterThumb({
    required MediaItem item,
    required AveraAppState app,
    required AveraPalette pal,
    required double width,
    required double height,
  }) {
    final posterRaw = _posterThumbRaw(item);
    final posterUrl =
        posterRaw.isNotEmpty ? app.api.resolveUrl(posterRaw) : '';

    return Container(
      width: width,
      height: height,
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(
          color: AveraTokens.textPrimary.withValues(alpha: 0.18),
          width: 0.65,
        ),
        boxShadow: [
          BoxShadow(
            color: AveraTokens.bgRoot.withValues(alpha: 0.52),
            blurRadius: 12,
            offset: const Offset(0, 4),
          ),
        ],
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(8),
        child: posterUrl.isNotEmpty
            ? Image.network(
                posterUrl,
                key: ValueKey('hero-poster-${item.id}-$posterUrl'),
                fit: BoxFit.cover,
                width: width,
                height: height,
                gaplessPlayback: true,
                errorBuilder: (_, __, ___) {
                  WidgetsBinding.instance.addPostFrameCallback(
                    (_) => _markStaticImageFailed(item, posterRaw),
                  );
                  return const SizedBox.shrink();
                },
              )
            : item.coverHint != null
                ? _hintPoster(item.coverHint!, pal)
                : Center(
                    child: Padding(
                      padding: const EdgeInsets.all(4),
                      child: Text(
                        item.number.isNotEmpty
                            ? item.number
                            : (item.displayTitle.isNotEmpty
                                ? item.displayTitle
                                : item.title),
                        maxLines: 2,
                        textAlign: TextAlign.center,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 10,
                          color: AveraTokens.textFaint,
                        ),
                      ),
                    ),
                  ),
      ),
    );
  }

  Widget _buildHeroTopMetaBar({
    required MediaItem item,
    required AveraAppState app,
    required AveraPalette pal,
    required Color glow,
    required bool showLive,
    required bool hasLiveCandidate,
    required bool liveFailed,
  }) {
    final badgePill = ClipRRect(
      borderRadius: BorderRadius.circular(11),
      child: BackdropFilter(
        filter: ImageFilter.blur(sigmaX: 12, sigmaY: 12),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
          decoration: BoxDecoration(
            color: AveraTokens.bgRoot.withValues(alpha: 0.48),
            borderRadius: BorderRadius.circular(11),
            border: Border.all(
              color: AveraTokens.textPrimary.withValues(alpha: 0.18),
              width: 0.5,
            ),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(
                Icons.auto_awesome_rounded,
                size: 10,
                color: AveraTokens.gold,
              ),
              const SizedBox(width: 5),
              const Text(
                '翻牌子',
                style: TextStyle(
                  fontSize: 10,
                  fontWeight: FontWeight.w500,
                  color: AveraTokens.gold,
                ),
              ),
              const SizedBox(width: 5),
              Text(
                '|',
                style: TextStyle(
                  fontSize: 9,
                  color: AveraTokens.textPrimary.withValues(alpha: 0.30),
                ),
              ),
              const SizedBox(width: 5),
              const Flexible(
                child: Text(
                  '下拉换一批',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 9,
                    color: AveraTokens.textDim,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );

    if (!hasLiveCandidate) {
      return Align(
        alignment: Alignment.centerLeft,
        child: badgePill,
      );
    }

    final livePill = GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: () => _toggleStaticMode(item, app),
      child: Container(
        padding: const EdgeInsets.fromLTRB(8, 4, 9, 4),
        decoration: BoxDecoration(
          color: showLive
              ? glow.withValues(alpha: 0.24)
              : AveraTokens.bgRoot.withValues(alpha: 0.42),
          borderRadius: BorderRadius.circular(11),
          border: Border.all(
            color: showLive
                ? glow.withValues(alpha: 0.48)
                : AveraTokens.textPrimary.withValues(alpha: 0.18),
            width: 0.5,
          ),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 5,
              height: 5,
              decoration: BoxDecoration(
                color: showLive ? pal.ink : AveraTokens.textFaint,
                borderRadius: BorderRadius.circular(3),
              ),
            ),
            const SizedBox(width: 5),
            Text(
              (_preferStatic || liveFailed) ? '静态' : '动图',
              style: TextStyle(
                fontSize: 10,
                fontWeight: FontWeight.w500,
                color: showLive ? AveraTokens.textPrimary : AveraTokens.textDim,
              ),
            ),
          ],
        ),
      ),
    );

    return SizedBox(
      width: double.infinity,
      child: Wrap(
        spacing: 8,
        runSpacing: 6,
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          badgePill,
          livePill,
        ],
      ),
    );
  }

  Widget _buildHeroActionButtons({
    required MediaItem item,
    required bool isWide,
    required double textScale,
  }) {
    final baseBtnH = isWide ? 36.0 : 34.0;
    final btnH = (baseBtnH * textScale.clamp(1.0, 2.2)).roundToDouble();
    final playLabel =
        (!item.history.finished && item.history.position > 0)
            ? '继续播放'
            : '立即播放';

    return Wrap(
      spacing: 8,
      runSpacing: 8,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        FittedBox(
          fit: BoxFit.scaleDown,
          alignment: Alignment.centerLeft,
          child: GlassPrimaryButton(
            label: playLabel,
            icon: Icons.play_arrow_rounded,
            height: btnH,
            startColor: _heroTint,
            endColor: _heroTint2,
            onTap: () => _openDetail(item, autoPlay: true),
          ),
        ),
        FittedBox(
          fit: BoxFit.scaleDown,
          alignment: Alignment.centerLeft,
          child: GlassCapsule(
            label: '详情',
            fontSize: 13,
            padH: 14,
            padV: isWide ? 8 : 7,
            radius: AveraTokens.rPill,
            tint: AveraTokens.textPrimary.withValues(alpha: 0.14),
            onTap: () => _openDetail(item),
          ),
        ),
        TonightButton(itemId: item.id, compact: true),
      ],
    );
  }

  Widget _buildHeroMetaTextBlock({
    required MediaItem item,
    required Color glow,
    required bool isWide,
    required double containerW,
    required bool showLive,
  }) {
    final hint = item.coverHint;
    final hasNumber = item.number.trim().isNotEmpty;
    final useHintMeta = !hasNumber && hint != null;
    final hintCopy = useHintMeta ? _coverHintCopy(hint) : null;
    final headline = useHintMeta
        ? (hintCopy!.headline.isNotEmpty
            ? hintCopy.headline
            : (item.displayTitle.isNotEmpty ? item.displayTitle : item.title))
        : (item.title.isNotEmpty
            ? item.title
            : (hasNumber ? item.number : item.displayTitle));
    final stageCreator = !showLive && _staticStageRaw(item).isEmpty
        ? _stageCreator(item)
        : '';
    final badgeText = hasNumber
        ? item.number
        : (useHintMeta
            ? (hint.creator.trim().isNotEmpty &&
                    hint.creator.trim() != headline &&
                    hint.creator.trim() != stageCreator
                ? hint.creator.trim()
                : (hint.group.trim().isNotEmpty &&
                        hint.group.trim() != headline &&
                        hint.group.trim() != stageCreator
                    ? hint.group.trim()
                    : ''))
            : '');
    final metaLine = useHintMeta
        ? [
            if (hint.group.trim().isNotEmpty &&
                hint.group.trim() != headline &&
                hint.group.trim() != stageCreator &&
                hint.group.trim() != badgeText)
              hint.group.trim(),
            if (hintCopy!.detail.isNotEmpty &&
                hintCopy.detail != headline &&
                hintCopy.detail != badgeText)
              hintCopy.detail,
          ].join(' · ')
        : _heroMetaLine(item);
    final titleFontSize = isWide ? (containerW >= 900 ? 18.0 : 16.0) : 15.5;
    final titleLineHeight = isWide
        ? (containerW >= 900 ? 24.0 / 18.0 : 21.0 / 16.0)
        : 20.0 / 15.5;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(
          headline,
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            fontSize: titleFontSize,
            height: titleLineHeight,
            fontWeight: FontWeight.w700,
            color: AveraTokens.textPrimary,
          ),
        ),
        if (badgeText.isNotEmpty || item.marks.isNotEmpty) ...[
          const SizedBox(height: 5),
          Wrap(
            spacing: isWide ? 6 : 5,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              if (badgeText.isNotEmpty)
                Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                  decoration: BoxDecoration(
                    color: glow.withValues(alpha: 0.30),
                    borderRadius: BorderRadius.circular(4),
                  ),
                  child: Text(
                    badgeText,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 10.5,
                      height: 1.25,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                ),
              if (item.marks.isNotEmpty)
                MarkBadges(
                  marks: item.marks,
                  max: 3,
                  badgeSize: 9,
                  onDark: true,
                ),
            ],
          ),
        ],
        if (metaLine.isNotEmpty) ...[
          const SizedBox(height: 5),
          Text(
            metaLine,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 11,
              height: 1.25,
              color: AveraTokens.textFaint,
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildHeroInfoPanel({
    required MediaItem item,
    required AveraAppState app,
    required AveraPalette pal,
    required Color glow,
    required Color glow2,
    required bool isWide,
    required double containerW,
    required double width,
    required double height,
    required double posterW,
    required double posterH,
    required double textScale,
    required bool showLive,
    required bool hasLiveCandidate,
    required bool liveFailed,
    required bool reducedMotion,
  }) {
    final dividerColor = AveraTokens.textPrimary.withValues(alpha: 0.10);
    final infoBorder = isWide
        ? Border(right: BorderSide(color: dividerColor, width: 0.5))
        : Border(top: BorderSide(color: dividerColor, width: 0.5));

    final topMetaBar = _buildHeroTopMetaBar(
      item: item,
      app: app,
      pal: pal,
      glow: glow,
      showLive: showLive,
      hasLiveCandidate: hasLiveCandidate,
      liveFailed: liveFailed,
    );

    final posterThumb = _buildHeroPosterThumb(
      item: item,
      app: app,
      pal: pal,
      width: posterW,
      height: posterH,
    );

    final metaText = _buildHeroMetaTextBlock(
      item: item,
      showLive: showLive,
      glow: glow,
      isWide: isWide,
      containerW: containerW,
    );

    final actionButtons = _buildHeroActionButtons(
      item: item,
      isWide: isWide,
      textScale: textScale,
    );

    return Container(
      width: width,
      height: height,
      decoration: BoxDecoration(
        color: pal.card,
        border: infoBorder,
      ),
      child: ClipRect(
        child: Stack(
          children: [
            // Ambient glow & subtle particles stay strictly inside InfoPanel, never covering MediaStage
            Positioned(
              left: -72,
              bottom: -78,
              child: IgnorePointer(
                child: GlowOrb(
                  color: glow,
                  diameter: 260,
                  alpha: 0.34,
                  periodMs: 3400,
                ),
              ),
            ),
            Positioned(
              right: -56,
              top: -64,
              child: IgnorePointer(
                child: GlowOrb(
                  color: glow2,
                  diameter: 200,
                  alpha: 0.16,
                  periodMs: 4600,
                ),
              ),
            ),
            if (!reducedMotion)
              Positioned.fill(
                child: IgnorePointer(
                  child: ParticleField(
                    count: 12,
                    color: AveraTokens.textPrimary,
                    alpha: 0.26,
                    drift: 1.0,
                  ),
                ),
              ),
            if (isWide)
              Padding(
                padding:
                    const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    topMetaBar,
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.center,
                      children: [
                        posterThumb,
                        const SizedBox(width: 12),
                        Expanded(child: metaText),
                      ],
                    ),
                    actionButtons,
                  ],
                ),
              )
            else
              Padding(
                padding: const EdgeInsets.fromLTRB(12, 10, 12, 12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    topMetaBar,
                    const SizedBox(height: 10),
                    Expanded(
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          posterThumb,
                          SizedBox(width: posterW < 76 ? 10 : 12),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                metaText,
                                actionButtons,
                              ],
                            ),
                          ),
                        ],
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
        out.add(SliverToBoxAdapter(child: _buildShortDramaNavStrip(context, pal)));
      } else if (mod == 'libraries' && app.libraries.isNotEmpty) {
        out.add(SliverToBoxAdapter(child: _buildLibrariesRow(context, app, pal)));
        for (final grp in _pinnedGroupRows) {
          out.add(SliverToBoxAdapter(child: _buildPinnedGroupRow(context, app, pal, grp)));
        }
      }
    }
    if (!dailyAdded) {
      out.insert(1, SliverToBoxAdapter(child: _buildShortDramaNavStrip(context, pal)));
    }
    return out;
  }

  /// 1:1 from amane-hap HomeTab.ets `ShortDramaNavStrip()`: compact entry below daily/discovery,
  /// leaving horizontal space on the same row for future sibling entries without placeholders.
  Widget _buildShortDramaNavStrip(BuildContext context, AveraPalette pal) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 0, AveraTokens.pagePad, 14),
      child: Align(
        alignment: Alignment.centerLeft,
        child: Wrap(
          spacing: 8,
          runSpacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () {
                if (mounted && !_routeCovered) {
                  setState(() => _routeCovered = true);
                  _cancelHeroTimer();
                }
                Navigator.of(context)
                    .push(
                      MaterialPageRoute(builder: (_) => const MyDramasPage()),
                    )
                    .then((_) {
                  if (mounted && _routeCovered) {
                    setState(() => _routeCovered = false);
                  }
                });
              },
              child: Container(
                height: 32,
                padding: const EdgeInsets.symmetric(horizontal: 12),
                decoration: BoxDecoration(
                  color: pal.card,
                  borderRadius: BorderRadius.circular(AveraTokens.rPill),
                  border: Border.all(color: AveraTokens.stroke, width: 0.75),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Container(
                      width: 6,
                      height: 6,
                      decoration: BoxDecoration(
                        color: pal.ink,
                        borderRadius: BorderRadius.circular(3),
                      ),
                    ),
                    const SizedBox(width: 6),
                    const Text(
                      '我的短剧 ›',
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w500,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ],
                ),
              ),
            ),
            GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () {
                if (mounted && !_routeCovered) {
                  setState(() => _routeCovered = true);
                  _cancelHeroTimer();
                }
                Navigator.of(context)
                    .push(
                      MaterialPageRoute(builder: (_) => const CreatorsPage()),
                    )
                    .then((_) {
                  if (mounted && _routeCovered) {
                    setState(() => _routeCovered = false);
                  }
                });
              },
              child: Container(
                height: 32,
                padding: const EdgeInsets.symmetric(horizontal: 12),
                decoration: BoxDecoration(
                  color: pal.card,
                  borderRadius: BorderRadius.circular(AveraTokens.rPill),
                  border: Border.all(color: AveraTokens.stroke, width: 0.75),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Container(
                      width: 6,
                      height: 6,
                      decoration: BoxDecoration(
                        color: pal.ink,
                        borderRadius: BorderRadius.circular(3),
                      ),
                    ),
                    const SizedBox(width: 6),
                    const Text(
                      '国产/网黄 ›',
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w500,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ],
                ),
              ),
            ),
            GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () {
                if (mounted && !_routeCovered) {
                  setState(() => _routeCovered = true);
                  _cancelHeroTimer();
                }
                Navigator.of(context)
                    .push(
                      MaterialPageRoute(builder: (_) => const ArrivalsPage()),
                    )
                    .then((_) {
                  if (mounted && _routeCovered) {
                    setState(() => _routeCovered = false);
                  }
                });
              },
              child: Container(
                height: 32,
                padding: const EdgeInsets.symmetric(horizontal: 12),
                decoration: BoxDecoration(
                  color: pal.card,
                  borderRadius: BorderRadius.circular(AveraTokens.rPill),
                  border: Border.all(color: AveraTokens.stroke, width: 0.75),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Container(
                      width: 6,
                      height: 6,
                      decoration: BoxDecoration(
                        color: pal.ink,
                        borderRadius: BorderRadius.circular(3),
                      ),
                    ),
                    const SizedBox(width: 6),
                    const Text(
                      '离开期间 ›',
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w500,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ],
                ),
              ),
            ),
            GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () {
                if (mounted && !_routeCovered) {
                  setState(() => _routeCovered = true);
                  _cancelHeroTimer();
                }
                Navigator.of(context)
                    .push(
                      MaterialPageRoute(builder: (_) => const StoryBookshelfPage()),
                    )
                    .then((_) {
                  if (mounted && _routeCovered) {
                    setState(() => _routeCovered = false);
                  }
                });
              },
              child: Container(
                height: 32,
                padding: const EdgeInsets.symmetric(horizontal: 12),
                decoration: BoxDecoration(
                  color: pal.card,
                  borderRadius: BorderRadius.circular(AveraTokens.rPill),
                  border: Border.all(color: AveraTokens.stroke, width: 0.75),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Container(
                      width: 6,
                      height: 6,
                      decoration: BoxDecoration(
                        color: const Color(0xFFE6BC7B),
                        borderRadius: BorderRadius.circular(3),
                      ),
                    ),
                    const SizedBox(width: 6),
                    const Text(
                      '故事书架 ›',
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w500,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  /// 1:1 from amane-hap HomeTab.ets `CastEntry()` (lines 1112-1174).
  Widget _buildCastEntry(BuildContext context, AveraPalette pal) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 0, AveraTokens.pagePad, 16),
      child: GestureDetector(
        onTap: () {
          if (mounted && !_routeCovered) {
            setState(() => _routeCovered = true);
            _cancelHeroTimer();
          }
          Navigator.of(context)
              .push(
                MaterialPageRoute(builder: (_) => const AdvancedFilterPage()),
              )
              .then((_) {
            if (mounted && _routeCovered) {
              setState(() => _routeCovered = false);
            }
          });
        },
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
                    Wrap(
                      spacing: 6,
                      runSpacing: 2,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        const Text(
                          '甄选',
                          style: TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w700,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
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
    // Keep the normal 116vp poster and spacing. Only its two captions grow.
    final scaler = MediaQuery.textScalerOf(context);
    final captionGrowth = scaler.scale(12) + scaler.scale(10.5) - 22.5;
    final rowHeight = 214.0 + (captionGrowth > 0 ? (captionGrowth * 1.6).ceil() : 0);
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
            height: rowHeight,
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

  Future<void> _pickFromDaily() async {
    if (_quickPickOpen || !mounted || _dailySeg != 0) return;
    final app = AveraAppScope.of(context);
    final scope = _scopeKey(app);
    if (!app.isLoggedIn || scope != _loadedScopeKey) return;
    _quickPickOpen = true;
    try {
      await showDailyQuickPick(context, _dailyFilms, (item) {
        if (mounted && _scopeKey(AveraAppScope.of(context)) == scope) {
          _openDetail(item);
        }
      });
    } finally {
      _quickPickOpen = false;
    }
  }

  Future<void> _switchDaily(String nextMode, int nextBatch) async {
    if (_shufflingDaily || !mounted) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    setState(() => _shufflingDaily = true);
    try {
      final qp = <String, String>{};
      if (nextMode != 'all') qp['mode'] = nextMode;
      if (nextBatch > 0) qp['batch'] = '$nextBatch';
      final qs = qp.entries.map((e) => '${e.key}=${Uri.encodeQueryComponent(e.value)}').join('&');
      final res = await app.api.getJson('/api/v1/daily/decks${qs.isNotEmpty ? '?$qs' : ''}');
      if (!mounted) return;
      final nextRecs = _parseMediaList(res['recommend']);
      final nextDecks = _parseMapList(res['decks']);
      setState(() {
        _dailyMode = nextMode;
        _dailyBatch = nextBatch;
        if (nextRecs.isNotEmpty) _dailyFilms = nextRecs;
        _dailyDecks = nextDecks;
      });
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('切换推荐失败，请稍后重试')),
        );
      }
    } finally {
      if (mounted) setState(() => _shufflingDaily = false);
    }
  }

  void _openDailyDeckSheet(Map<String, dynamic> deck, AveraAppState app, AveraPalette pal) {
    final title = '${deck['title'] ?? '今日策划片单'}';
    final subtitle = '${deck['subtitle'] ?? ''}'.trim();
    final badge = '${deck['badge'] ?? '今日策划'}';
    final saveMode = '${deck['save_mode'] ?? 'auto'}';
    final saveRules = deck['save_rules'] is Map ? Map<String, dynamic>.from(deck['save_rules'] as Map) : <String, dynamic>{};
    final tags = ((deck['formula_tags'] as List?) ?? const []).map((e) => '$e').where((e) => e.isNotEmpty).toList();
    final items = _parseMediaList(deck['items']);
    final itemReasons = <int, String>{};
    if (deck['items'] is List) {
      for (final raw in (deck['items'] as List)) {
        if (raw is Map) {
          final id = (raw['id'] as num?)?.toInt() ?? 0;
          final r = '${raw['deck_reason'] ?? raw['reason_text'] ?? ''}'.trim();
          if (id > 0 && r.isNotEmpty) itemReasons[id] = r;
        }
      }
    }

    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (sheetCtx) {
        var saving = false;
        var saved = false;
        return StatefulBuilder(
          builder: (ctx, setSheetState) => DraggableScrollableSheet(
            initialChildSize: 0.78,
            maxChildSize: 0.94,
            minChildSize: 0.45,
            builder: (_, scrollCtrl) => Container(
              decoration: BoxDecoration(
                color: const Color(0xF5141019),
                borderRadius: const BorderRadius.vertical(top: Radius.circular(24)),
                border: Border.all(color: AveraTokens.stroke),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Center(
                    child: Container(
                      width: 36,
                      height: 4,
                      margin: const EdgeInsets.only(top: 10, bottom: 8),
                      decoration: BoxDecoration(
                        color: const Color(0x40FFFFFF),
                        borderRadius: BorderRadius.circular(2),
                      ),
                    ),
                  ),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 4, 16, 10),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                              decoration: BoxDecoration(
                                color: pal.accent.withValues(alpha: 0.22),
                                borderRadius: BorderRadius.circular(99),
                                border: Border.all(color: pal.ink.withValues(alpha: 0.4), width: 0.6),
                              ),
                              child: Text(badge, style: TextStyle(fontSize: 10.5, color: pal.ink, fontWeight: FontWeight.w600)),
                            ),
                            const SizedBox(width: 8),
                            Text('${items.length} 部', style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
                            if (saveMode == 'dynamic')
                              const Text(' · 收藏后可自动更新', style: TextStyle(fontSize: 11, color: Color(0xFF6EE7B7))),
                          ],
                        ),
                        const SizedBox(height: 6),
                        Text(
                          title,
                          style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: AveraTokens.textPrimary),
                        ),
                        if (subtitle.isNotEmpty) ...[
                          const SizedBox(height: 3),
                          Text(subtitle, style: const TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                        ],
                        if (tags.isNotEmpty) ...[
                          const SizedBox(height: 8),
                          Wrap(
                            spacing: 6,
                            runSpacing: 6,
                            children: tags
                                .map((t) => Container(
                                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                                      decoration: BoxDecoration(
                                        color: pal.cardHi,
                                        borderRadius: BorderRadius.circular(99),
                                        border: Border.all(color: AveraTokens.stroke, width: 0.5),
                                      ),
                                      child: Text(t, style: const TextStyle(fontSize: 10.5, color: AveraTokens.textDim)),
                                    ))
                                .toList(),
                          ),
                        ],
                        const SizedBox(height: 12),
                        Wrap(
                          spacing: 8,
                          runSpacing: 8,
                          children: [
                            if (items.isNotEmpty)
                              GlassPrimaryButton(
                                label: '随机挑一部开看',
                                height: 34,
                                onTap: () {
                                  final pick = items[math.Random().nextInt(items.length)];
                                  Navigator.of(sheetCtx).pop();
                                  _openDetail(pick);
                                },
                              ),
                            GlassCapsule(
                              label: saved ? '已存入我的片单' : (saving ? '保存中…' : '存为我的片单'),
                              active: saved,
                              onTap: saving
                                  ? null
                                  : () async {
                                      setSheetState(() => saving = true);
                                      try {
                                        final res = await app.api.postJson('/api/v1/daily/decks/save', body: {
                                          'title': title,
                                          'subtitle': subtitle,
                                          'save_mode': saveMode,
                                          'save_rules': saveRules,
                                          'item_ids': items.map((e) => e.id).where((id) => id > 0).toList(),
                                        });
                                        if (ctx.mounted) setSheetState(() => saved = true);
                                        if (mounted) {
                                          ScaffoldMessenger.of(context).showSnackBar(
                                            SnackBar(content: Text('${res['message'] ?? '已存入「我的片单」'}')),
                                          );
                                        }
                                      } catch (_) {
                                        if (mounted) {
                                          ScaffoldMessenger.of(context).showSnackBar(
                                            const SnackBar(content: Text('保存片单失败，请稍后重试')),
                                          );
                                        }
                                      } finally {
                                        if (ctx.mounted) setSheetState(() => saving = false);
                                      }
                                    },
                            ),
                          ],
                        ),
                      ],
                    ),
                  ),
                  const Divider(height: 1, color: AveraTokens.stroke),
                  Expanded(
                    child: ListView.separated(
                      controller: scrollCtrl,
                      padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
                      itemCount: items.length,
                      separatorBuilder: (_, __) => const SizedBox(height: 10),
                      itemBuilder: (_, idx) {
                        final item = items[idx];
                        final rawThumb = item.bestPoster.isNotEmpty ? item.bestPoster : item.bestBanner;
                        final thumbUrl = rawThumb.isNotEmpty ? app.api.resolveUrl(rawThumb) : '';
                        final reason = itemReasons[item.id] ?? '';
                        return GestureDetector(
                          behavior: HitTestBehavior.opaque,
                          onTap: () {
                            Navigator.of(sheetCtx).pop();
                            _openDetail(item);
                          },
                          child: Container(
                            padding: const EdgeInsets.all(8),
                            decoration: BoxDecoration(
                              color: pal.card,
                              borderRadius: BorderRadius.circular(14),
                              border: Border.all(color: AveraTokens.stroke, width: 0.6),
                            ),
                            child: Row(
                              children: [
                                ClipRRect(
                                  borderRadius: BorderRadius.circular(9),
                                  child: Container(
                                    width: 54,
                                    height: 76,
                                    color: pal.cardHi,
                                    child: thumbUrl.isNotEmpty
                                        ? Image.network(thumbUrl, fit: BoxFit.cover, errorBuilder: (_, __, ___) => const SizedBox.shrink())
                                        : null,
                                  ),
                                ),
                                const SizedBox(width: 10),
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        item.number.isNotEmpty ? item.number : item.displayTitle,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: pal.ink),
                                      ),
                                      const SizedBox(height: 2),
                                      Text(
                                        item.title.isNotEmpty ? item.title : item.displayTitle,
                                        maxLines: 2,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                                      ),
                                      if (reason.isNotEmpty) ...[
                                        const SizedBox(height: 3),
                                        Text(
                                          reason,
                                          maxLines: 1,
                                          overflow: TextOverflow.ellipsis,
                                          style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                                        ),
                                      ],
                                    ],
                                  ),
                                ),
                                const Icon(Icons.chevron_right_rounded, size: 18, color: AveraTokens.textFaint),
                              ],
                            ),
                          ),
                        );
                      },
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }

  Widget _buildDailyDeckStrip(AveraAppState app, AveraPalette pal) {
    if (_dailyDecks.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: SizedBox(
        height: 152,
        child: ListView.separated(
          scrollDirection: Axis.horizontal,
          padding: const EdgeInsets.symmetric(horizontal: AveraTokens.pagePad),
          itemCount: _dailyDecks.length,
          separatorBuilder: (_, __) => const SizedBox(width: 10),
          itemBuilder: (_, idx) {
            final deck = _dailyDecks[idx];
            final title = '${deck['title'] ?? '今日策划片单'}';
            final subtitle = '${deck['subtitle'] ?? ''}'.trim();
            final badge = '${deck['badge'] ?? '今日策划'}';
            final count = (deck['count'] as num?)?.toInt() ?? ((deck['items'] as List?)?.length ?? 0);
            final covers = ((deck['covers'] as List?) ?? const [])
                .map((e) => '$e'.trim())
                .where((e) => e.isNotEmpty)
                .map((e) => app.api.resolveUrl(e))
                .toList();
            return GestureDetector(
              onTap: () => _openDailyDeckSheet(deck, app, pal),
              child: Container(
                width: 248,
                decoration: BoxDecoration(
                  color: pal.card,
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: AveraTokens.stroke, width: 0.75),
                ),
                clipBehavior: Clip.antiAlias,
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    if (covers.length >= 3)
                      Row(
                        children: [
                          Expanded(
                            flex: 6,
                            child: Image.network(covers[0], fit: BoxFit.cover, height: double.infinity, errorBuilder: (_, __, ___) => Container(color: pal.cardHi)),
                          ),
                          const SizedBox(width: 1.5),
                          Expanded(
                            flex: 4,
                            child: Column(
                              children: [
                                Expanded(child: Image.network(covers[1], fit: BoxFit.cover, width: double.infinity, errorBuilder: (_, __, ___) => Container(color: pal.cardHi))),
                                const SizedBox(height: 1.5),
                                Expanded(child: Image.network(covers[2], fit: BoxFit.cover, width: double.infinity, errorBuilder: (_, __, ___) => Container(color: pal.cardHi))),
                              ],
                            ),
                          ),
                        ],
                      )
                    else if (covers.isNotEmpty)
                      Image.network(covers.first, fit: BoxFit.cover, errorBuilder: (_, __, ___) => Container(color: pal.cardHi))
                    else
                      Container(color: pal.cardHi),
                    const DecoratedBox(
                      decoration: BoxDecoration(
                        gradient: LinearGradient(
                          begin: Alignment.topCenter,
                          end: Alignment.bottomCenter,
                          colors: [Color(0x33000000), Color(0x66000000), Color(0xE60B0810)],
                        ),
                      ),
                    ),
                    Padding(
                      padding: const EdgeInsets.all(10),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          Row(
                            mainAxisAlignment: MainAxisAlignment.spaceBetween,
                            children: [
                              Container(
                                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                                decoration: BoxDecoration(
                                  color: const Color(0x9916101E),
                                  borderRadius: BorderRadius.circular(99),
                                  border: Border.all(color: const Color(0x40FFFFFF), width: 0.5),
                                ),
                                child: Text(badge, style: TextStyle(fontSize: 9.5, color: pal.ink, fontWeight: FontWeight.w600)),
                              ),
                              Container(
                                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                                decoration: BoxDecoration(
                                  color: const Color(0x99000000),
                                  borderRadius: BorderRadius.circular(99),
                                ),
                                child: Text('$count 部', style: const TextStyle(fontSize: 9.5, color: Colors.white)),
                              ),
                            ],
                          ),
                          Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                title,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700, color: Colors.white),
                              ),
                              if (subtitle.isNotEmpty) ...[
                                const SizedBox(height: 2),
                                Text(
                                  subtitle,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(fontSize: 10.5, color: Color(0xCCFFFFFF)),
                                ),
                              ],
                            ],
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
            );
          },
        ),
      ),
    );
  }

  /// 1:1 from amane-hap BannerRow.ets: 168vp landscape banner cards + 「今日策划片单」 + 4情景快切 + 「快选」 + 「影片 | 桥段」.
  Widget _buildDailyBannerRow(BuildContext context, AveraAppState app, AveraPalette pal) {
    final hasFilms = _dailyFilms.any((item) => item.id > 0);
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
                      Wrap(
                        crossAxisAlignment: WrapCrossAlignment.center,
                        spacing: 6,
                        children: [
                          const Text(
                            '每日推荐',
                            style: TextStyle(
                              fontSize: 17,
                              fontWeight: FontWeight.w700,
                              color: AveraTokens.textPrimary,
                            ),
                          ),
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
                if (hasFilms && _dailyScenes.isNotEmpty) ...[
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
                if (_dailySeg == 0 && hasFilms && app.isLoggedIn)
                  Semantics(
                    button: true,
                    label: '从今日影片快选',
                    child: GestureDetector(
                      behavior: HitTestBehavior.opaque,
                      onTap: _pickFromDaily,
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4.5),
                        decoration: BoxDecoration(
                          gradient: theme.ctaGradient(),
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: AveraTokens.strokeHi, width: 0.5),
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
                  ),
              ],
            ),
          ),

          if (_dailySeg == 0 && app.isLoggedIn) ...[
            Padding(
              padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 0, AveraTokens.pagePad, 10),
              child: SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  children: [
                    for (final entry in const [
                      ('all', '综合'),
                      ('plot', '剧情'),
                      ('visual', '视觉'),
                      ('explore', '破圈'),
                    ])
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: GlassCapsule(
                          label: entry.$2,
                          active: _dailyMode == entry.$1,
                          onTap: _shufflingDaily ? null : () => _switchDaily(entry.$1, 0),
                        ),
                      ),
                    GlassCapsule(
                      label: _shufflingDaily ? '切换中…' : '换一批',
                      onTap: _shufflingDaily ? null : () => _switchDaily(_dailyMode, (_dailyBatch + 1) % 1000),
                    ),
                  ],
                ),
              ),
            ),
            _buildDailyDeckStrip(app, pal),
          ],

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
                  final hint = item.coverHint;
                  final rawImg = hint != null
                      ? (item.fanart.trim().isNotEmpty
                          ? item.fanart.trim()
                          : item.poster.trim())
                      : (item.bestBanner.isNotEmpty
                          ? item.bestBanner
                          : item.bestPoster);
                  final imgUrl =
                      rawImg.isNotEmpty ? app.api.resolveUrl(rawImg) : '';
                  final useHintCard = hint != null && imgUrl.isEmpty;
                  final hasNumber = item.number.trim().isNotEmpty;
                  final hintCopy =
                      !useHintCard && !hasNumber && hint != null
                          ? _coverHintCopy(hint)
                          : null;
                  final fallbackTitle = item.displayTitle.trim().isNotEmpty
                      ? item.displayTitle.trim()
                      : item.title.trim();
                  final topLine = hasNumber
                      ? item.number
                      : (hintCopy != null
                          ? (hintCopy.headline.isNotEmpty
                              ? hintCopy.headline
                              : fallbackTitle)
                          : (fallbackTitle.isNotEmpty
                              ? fallbackTitle
                              : item.canonicalKey));
                  final rawSubLine = hasNumber
                      ? (item.title.isNotEmpty ? item.title : item.number)
                      : (hintCopy != null
                          ? [
                              if (hintCopy.eyebrow.isNotEmpty) hintCopy.eyebrow,
                              if (hintCopy.detail.isNotEmpty) hintCopy.detail,
                            ].join(' · ')
                          : (fallbackTitle.isNotEmpty
                              ? (item.actors.isNotEmpty
                                  ? item.actors.join(' / ')
                                  : item.studio.trim())
                              : ''));
                  final subLine =
                      hasNumber || rawSubLine != topLine ? rawSubLine : '';
                  return ExperienceFocusItem(
                    itemId: item.id,
                    priority: 1,
                    api: app.api,
                    loggedIn: app.isLoggedIn,
                    child: GestureDetector(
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
                            child: useHintCard
                                ? _buildCoverHintSurface(
                                    hint,
                                    pal,
                                    number: item.number,
                                    topTrailing:
                                        (item.marks.isNotEmpty || item.score > 0)
                                            ? Row(
                                                mainAxisSize: MainAxisSize.min,
                                                children: [
                                                  if (item.marks.isNotEmpty)
                                                    MarkBadges(
                                                      marks: item.marks,
                                                      max: 2,
                                                      badgeSize: 8,
                                                      onDark: true,
                                                    ),
                                                  if (item.score > 0) ...[
                                                    if (item.marks.isNotEmpty)
                                                      const SizedBox(width: 6),
                                                    Text(
                                                      scoreText(item.score),
                                                      style: const TextStyle(
                                                        fontSize: 10,
                                                        color: AveraTokens.gold,
                                                        fontFeatures: [
                                                          FontFeature.tabularFigures(),
                                                        ],
                                                      ),
                                                    ),
                                                  ],
                                                ],
                                              )
                                            : null,
                                  )
                                : Stack(
                                    fit: StackFit.expand,
                                    children: [
                                      AveraCachedImage(
                                        url: imgUrl,
                                        fit: BoxFit.cover,
                                        errorWidget: hint != null
                                            ? DecoratedBox(
                                                decoration: coverHintDecoration(
                                                  hint,
                                                  pal,
                                                ),
                                              )
                                            : null,
                                      ),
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
                                                    topLine,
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
                                            if (subLine.isNotEmpty) ...[
                                              const SizedBox(height: 4),
                                              Text(
                                                subLine,
                                                maxLines: 1,
                                                overflow: TextOverflow.ellipsis,
                                                style: const TextStyle(
                                                  fontSize: 11,
                                                  color: Color(0xE6FFFFFF),
                                                ),
                                              ),
                                            ],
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
                        : () {
                            if (mounted && !_routeCovered) {
                              setState(() => _routeCovered = true);
                              _cancelHeroTimer();
                            }
                            Navigator.of(context)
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
                                  if (!mounted) return;
                                  if (_routeCovered) {
                                    setState(() => _routeCovered = false);
                                  }
                                  _load();
                                });
                          },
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
  Widget _buildPinnedGroupRow(
    BuildContext context,
    AveraAppState app,
    AveraPalette pal,
    Map<String, dynamic> grp,
  ) {
    final gkey = '${grp['group_key'] ?? ''}';
    final title = '${grp['title'] ?? gkey}';
    final count = (grp['count'] as num?)?.toInt() ?? 0;
    final items = (grp['items'] as List<MediaItem>?) ?? const <MediaItem>[];
    if (items.isEmpty) return const SizedBox.shrink();

    return Padding(
      padding: const EdgeInsets.only(bottom: 18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: AveraTokens.pagePad),
            child: Row(
              children: [
                Text(title,
                    style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary)),
                const SizedBox(width: 8),
                Text('分组 · $count 部', style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
                const Spacer(),
                GestureDetector(
                  onTap: () {
                    Navigator.of(context).push(
                      MaterialPageRoute<void>(
                        builder: (_) => LibraryPage(initialGroupKey: gkey, initialGroupName: title),
                      ),
                    );
                  },
                  child: Text('全部 ›', style: TextStyle(fontSize: 12, color: pal.ink)),
                ),
              ],
            ),
          ),
          const SizedBox(height: 10),
          SizedBox(
            height: 196,
            child: ListView.separated(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: AveraTokens.pagePad),
              itemCount: items.length,
              separatorBuilder: (_, __) => const SizedBox(width: 10),
              itemBuilder: (_, idx) {
                final it = items[idx];
                final key = it.canonicalKey.isNotEmpty ? it.canonicalKey : it.number;
                final cover = it.poster.isNotEmpty ? it.poster : it.fanart;
                return GestureDetector(
                  onTap: key.isEmpty
                      ? null
                      : () => Navigator.of(context).push(
                            MaterialPageRoute<void>(
                              builder: (_) => DetailPage(canonicalKey: key, previewItem: it),
                            ),
                          ),
                  child: SizedBox(
                    width: 114,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Expanded(
                          child: ClipRRect(
                            borderRadius: BorderRadius.circular(10),
                            child: AveraCachedImage(
                              url: app.api.resolveUrl(cover),
                              fit: BoxFit.cover,
                            ),
                          ),
                        ),
                        const SizedBox(height: 5),
                        Text(
                          it.number.isNotEmpty ? it.number : it.title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 11.5, color: AveraTokens.textPrimary),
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

/// Overlay for signed single-play wide animated cover (`live_cover_wide`).
/// Keeps the permanent bright static stage visible while loading or on failure without flashing.
class _HeroLiveOverlay extends StatelessWidget {
  const _HeroLiveOverlay({
    super.key,
    required this.url,
    required this.background,
    required this.onError,
  });

  final String url;
  final Color background;
  final VoidCallback onError;

  @override
  Widget build(BuildContext context) {
    return Image.network(
      url,
      fit: BoxFit.contain,
      width: double.infinity,
      height: double.infinity,
      gaplessPlayback: false,
      filterQuality: FilterQuality.medium,
      frameBuilder: (context, child, frame, wasSynchronouslyLoaded) {
        final ready = ColoredBox(color: background, child: child);
        if (wasSynchronouslyLoaded) return ready;
        return AnimatedOpacity(
          opacity: frame == null ? 0.0 : 1.0,
          duration: const Duration(milliseconds: 160),
          curve: Curves.easeOut,
          child: ready,
        );
      },
      errorBuilder: (_, __, ___) {
        WidgetsBinding.instance.addPostFrameCallback((_) => onError());
        return const SizedBox.shrink();
      },
    );
  }
}
