import 'package:flutter/material.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/glass_kit.dart';
import '../widgets/poster_card.dart';
import 'detail_page.dart';
import 'my_memories_page.dart';

const int _kRatingsPageSize = 48;

enum _RatingSort {
  recent('rated_at', '最近评分'),
  highest('myrating', '高分在前');

  const _RatingSort(this.apiValue, this.label);
  final String apiValue;
  final String label;
}

String _mapRatingsError(Object err) {
  if (err is ApiException) {
    final c = err.statusCode;
    if (c == 401) return '登录状态已失效，请重新登录后再试。';
    if (c == 403) return '当前账号无权查看个人评分。';
    if (c == 408 || c == 504) return '请求超时，请检查网络后重试。';
    if (c == 422) return '未能核对影片的评分，请检查服务端版本后重试。';
    if (c == 429) return '操作过于频繁，请稍后再试。';
    if (c >= 500) return '服务端暂时繁忙，请稍后重试。';
  }
  return '请检查网络连接后重试。';
}

/// Dedicated page showing all media items rated by the current logged-in account.
class MyRatingsPage extends StatefulWidget {
  const MyRatingsPage({super.key});

  @override
  State<MyRatingsPage> createState() => _MyRatingsPageState();
}

class _MyRatingsPageState extends State<MyRatingsPage>
    with WidgetsBindingObserver {
  final ScrollController _scrollCtrl = ScrollController();

  List<MediaItem> _items = const [];
  int _total = 0;
  int _offset = 0;
  _RatingSort _sort = _RatingSort.recent;
  _RatingSort? _pendingSort;

  bool _loaded = false;
  bool _loading = false;
  String _error = '';

  _RatingSort _retrySort = _RatingSort.recent;
  int _retryOffset = 0;
  bool _retryAllowFallback = false;

  int _loadSeq = 0;
  String _loadedScopeKey = '';

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _syncSession();
  }

  // Clear before any frame can display the previous user's ratings.
  void _syncSession() {
    final app = AveraAppScope.of(context);
    final key = _scopeKey(app);
    if (_loadedScopeKey == key) return;
    _loadedScopeKey = key;
    _resetForScopeChange(isLoggedIn: app.isLoggedIn);
    if (!app.isLoggedIn) return;
    final seq = _loadSeq;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_current(seq, key)) {
        _loadPage(sort: _RatingSort.recent, offset: 0);
      }
    });
  }

  bool _current(int seq, String key) {
    if (!mounted || seq != _loadSeq || key != _loadedScopeKey) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && _scopeKey(app) == key;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (!mounted || state != AppLifecycleState.resumed) return;
    final app = AveraAppScope.of(context);
    if (_loadedScopeKey != _scopeKey(app)) {
      setState(_syncSession);
    } else if (app.isLoggedIn &&
        !_loading &&
        ModalRoute.of(context)?.isCurrent == true) {
      _refreshCurrentPage();
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _loadSeq++;
    _scrollCtrl.dispose();
    super.dispose();
  }

  void _resetForScopeChange({required bool isLoggedIn}) {
    _loadSeq++;
    _items = const [];
    _total = 0;
    _offset = 0;
    _sort = _RatingSort.recent;
    _pendingSort = null;
    _loaded = false;
    _loading = isLoggedIn;
    _error = '';
    _retrySort = _RatingSort.recent;
    _retryOffset = 0;
    _retryAllowFallback = false;
  }

  void _scrollTop() {
    if (_scrollCtrl.hasClients) {
      _scrollCtrl.jumpTo(0);
    }
  }

  Future<void> _loadPage({
    required _RatingSort sort,
    required int offset,
    bool allowFallback = false,
    bool scrollToTop = false,
  }) async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    if (_loadedScopeKey != reqScope || !app.isLoggedIn) {
      setState(_syncSession);
      return;
    }
    var target = offset > 0 ? offset : 0;
    final seq = ++_loadSeq;
    setState(() {
      _loading = true;
      _error = '';
      _pendingSort = sort;
      _retrySort = sort;
      _retryOffset = target;
      _retryAllowFallback = allowFallback;
    });

    Future<({List<MediaItem> items, int total})> fetch(int start) =>
        app.api.listCatalogItems({
          'myrating': '1',
          'sort': sort.apiValue,
          'order': 'desc',
          'offset': '$start',
          'limit': '$_kRatingsPageSize',
        });

    try {
      var page = await fetch(target);
      if (!_current(seq, reqScope)) return;
      // The last score on the current page may have been cleared in detail.
      if (target > 0 && page.items.isEmpty && allowFallback) {
        if (page.total > 0) {
          final end = (page.total - 1) ~/ _kRatingsPageSize * _kRatingsPageSize;
          target = end < target ? end : target - _kRatingsPageSize;
          _retryOffset = target;
          _retryAllowFallback = false;
          page = await fetch(target);
          if (!_current(seq, reqScope)) return;
        } else {
          target = 0;
        }
      }
      // An older server may ignore the filter. Never label its full catalog as personal ratings.
      if (page.items.any((item) => item.myRating < 1 || item.myRating > 5)) {
        throw ApiException(422, 'Invalid rating page');
      }
      final last = target + page.items.length;
      setState(() {
        _items = page.items;
        _offset = target;
        _total = page.total < last ? last : page.total;
        _sort = sort;
        _pendingSort = null;
        _loaded = true;
        _loading = false;
      });
      if (scrollToTop || target != offset) _scrollTop();
    } catch (err) {
      if (!_current(seq, reqScope)) return;
      setState(() {
        // A transient network failure keeps the old page. Revoked access never does.
        if (err is ApiException &&
            (err.statusCode == 401 || err.statusCode == 403)) {
          _items = const [];
          _total = _offset = 0;
          _loaded = false;
        }
        _pendingSort = null;
        _error = _mapRatingsError(err);
        _loading = false;
      });
    }
  }

  void _selectSort(_RatingSort next) {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    if (next == _sort && !_loading && _error.isEmpty) return;
    if (_loading && next == _pendingSort) return;
    _loadPage(sort: next, offset: 0, scrollToTop: true);
  }

  void _goPrev() {
    if (_loading || _offset <= 0) return;
    final prev = _offset > _kRatingsPageSize ? _offset - _kRatingsPageSize : 0;
    _loadPage(
      sort: _sort,
      offset: prev,
      allowFallback: true,
      scrollToTop: true,
    );
  }

  void _goNext(bool hasNext) {
    if (_loading || !hasNext) return;
    _loadPage(
      sort: _sort,
      offset: _offset + _kRatingsPageSize,
      allowFallback: true,
      scrollToTop: true,
    );
  }

  void _goFirstPage() {
    _loadPage(sort: _sort, offset: 0, scrollToTop: true);
  }

  Future<void> _refreshCurrentPage() => _loadPage(
    sort: _sort,
    offset: _offset,
    allowFallback: true,
    scrollToTop: false,
  );

  void _retry() {
    if (_loading) return;
    _loadPage(
      sort: _retrySort,
      offset: _retryOffset,
      allowFallback: _retryAllowFallback,
      scrollToTop: _retrySort != _sort || _retryOffset != _offset,
    );
  }

  Future<void> _visit(Widget page) async {
    final key = _loadedScopeKey;
    if (!_current(_loadSeq, key)) return;
    await Navigator.of(
      context,
    ).push(MaterialPageRoute<void>(builder: (_) => page));
    if (!mounted) return;
    if (key != _scopeKey(AveraAppScope.of(context))) {
      setState(_syncSession);
    } else if (!_loading) {
      await _refreshCurrentPage();
    }
  }

  void _openMemories() => _visit(const MyMemoriesPage());

  void _openDetail(MediaItem item) {
    if (item.canonicalKey.isEmpty) return;
    _visit(DetailPage(canonicalKey: item.canonicalKey, previewItem: item));
  }

  Widget _actionPill(
    String label,
    AveraPalette pal, {
    bool accent = false,
    bool enabled = true,
    VoidCallback? onTap,
  }) => Opacity(
    opacity: enabled ? 1.0 : 0.45,
    child: GestureDetector(
      onTap: enabled ? onTap : null,
      behavior: HitTestBehavior.opaque,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 5.5),
        decoration: BoxDecoration(
          color: accent ? pal.accent.withValues(alpha: 0.18) : pal.cardHi,
          borderRadius: BorderRadius.circular(AveraTokens.rPill),
          border: Border.all(
            color:
                accent ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
            width: 0.6,
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 11.5,
            fontWeight: FontWeight.w500,
            color:
                accent
                    ? pal.ink
                    : (enabled
                        ? AveraTokens.textPrimary
                        : AveraTokens.textFaint),
          ),
        ),
      ),
    ),
  );

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final bottomInset = MediaQuery.paddingOf(context).bottom;

    final currentScope = _scopeKey(app);
    final scopeMatches = app.isLoggedIn && _loadedScopeKey == currentScope;
    final visibleItems = scopeMatches ? _items : const <MediaItem>[];
    final visibleTotal = scopeMatches ? _total : 0;
    final visibleLoaded = scopeMatches && _loaded;
    final visibleOffset = scopeMatches ? _offset : 0;
    final visibleError = scopeMatches ? _error : '';

    final columns = app.preferences.gridColumns.clamp(2, 4);
    final labelHeight = MediaQuery.textScalerOf(context).scale(36) + 12;
    final currentPage = (visibleOffset ~/ _kRatingsPageSize) + 1;
    final computedPages =
        visibleTotal > 0
            ? ((visibleTotal + _kRatingsPageSize - 1) ~/ _kRatingsPageSize)
            : 1;
    final totalPages =
        computedPages >= currentPage ? computedPages : currentPage;
    final hasPrev = visibleOffset > 0;
    final hasNext =
        visibleItems.isNotEmpty &&
        (visibleOffset + visibleItems.length < visibleTotal);
    final showPager = app.isLoggedIn && (hasPrev || hasNext);

    final subtitle =
        !app.isLoggedIn
            ? '请先登录账号'
            : (visibleLoaded ? '共 $visibleTotal 部' : '已评分影片');

    Widget body;
    if (!app.isLoggedIn) {
      body = const AveraEmptyState(
        icon: Icons.lock_outline_rounded,
        title: '请先登录账号',
        subtitle: '登录有效账号后可查看你的全部已评分影片。',
      );
    } else if (_loading && visibleItems.isEmpty) {
      body = Center(child: CircularProgressIndicator(color: pal.accent));
    } else if (visibleError.isNotEmpty && visibleItems.isEmpty) {
      body = AveraEmptyState(
        icon: Icons.cloud_off_rounded,
        title: '评分列表读取失败',
        subtitle: visibleError,
        actionLabel: '重试',
        onAction: _retry,
      );
    } else if (visibleItems.isEmpty) {
      body =
          visibleOffset > 0
              ? AveraEmptyState(
                icon: Icons.star_outline_rounded,
                title: '当前页已无评分记录',
                subtitle: '评分列表可能已更新，可回到第一页查看。',
                actionLabel: '回到第一页',
                onAction: _goFirstPage,
              )
              : AveraEmptyState(
                icon: Icons.star_outline_rounded,
                title: '还没有已评分影片',
                subtitle: '给看过的影片打分后，会在这里按时间或星级汇总。',
                actionLabel: '刷新',
                onAction: _refreshCurrentPage,
              );
    } else {
      body = RefreshIndicator(
        color: pal.accent,
        onRefresh: _refreshCurrentPage,
        child: Opacity(
          opacity: _loading ? 0.72 : 1.0,
          child: GridView.builder(
            controller: _scrollCtrl,
            physics: const AlwaysScrollableScrollPhysics(),
            padding: EdgeInsets.fromLTRB(
              AveraTokens.pagePad,
              4,
              AveraTokens.pagePad,
              showPager ? 16 : 24 + bottomInset,
            ),
            itemCount: visibleItems.length,
            gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
              crossAxisCount: columns,
              crossAxisSpacing: 10,
              mainAxisSpacing: 12,
              mainAxisExtent:
                  (MediaQuery.sizeOf(context).width -
                          AveraTokens.pagePad * 2 -
                          (columns - 1) * 10) /
                      columns /
                      0.704 +
                  labelHeight,
            ),
            itemBuilder: (_, i) {
              final item = visibleItems[i];
              return PosterCard(
                item: item,
                showMyStars: true,
                onTap: () => _openDetail(item),
              );
            },
          ),
        ),
      );
    }

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(
              title: '我的评分',
              subtitle: subtitle,
              trailing: GlassCapsule(
                label: '搜观影记录',
                icon: Icons.search_rounded,
                fontSize: 11.5,
                padH: 9,
                padV: 5.5,
                onTap: _openMemories,
              ),
            ),
            if (app.isLoggedIn)
              Padding(
                padding: const EdgeInsets.fromLTRB(
                  AveraTokens.pagePad,
                  0,
                  AveraTokens.pagePad,
                  10,
                ),
                child: Row(
                  children: [
                    Expanded(
                      child: DiscretePillSelector<_RatingSort>(
                        options: _RatingSort.values,
                        current: _pendingSort ?? _sort,
                        labelBuilder: (s) => s.label,
                        onSelected: _selectSort,
                      ),
                    ),
                    if (_loading && visibleItems.isNotEmpty) ...[
                      const SizedBox(width: 8),
                      SizedBox(
                        width: 15,
                        height: 15,
                        child: CircularProgressIndicator(
                          strokeWidth: 2,
                          color: pal.accent,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            if (app.isLoggedIn &&
                visibleError.isNotEmpty &&
                visibleItems.isNotEmpty)
              Padding(
                padding: const EdgeInsets.fromLTRB(
                  AveraTokens.pagePad,
                  0,
                  AveraTokens.pagePad,
                  8,
                ),
                child: Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 8,
                  ),
                  decoration: BoxDecoration(
                    color: pal.card,
                    borderRadius: BorderRadius.circular(AveraTokens.rImg),
                    border: Border.all(
                      color: AveraTokens.danger.withValues(alpha: 0.45),
                      width: 0.75,
                    ),
                  ),
                  child: Row(
                    children: [
                      const Icon(
                        Icons.error_outline_rounded,
                        size: 16,
                        color: AveraTokens.danger,
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          visibleError,
                          style: const TextStyle(
                            fontSize: 12,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      _actionPill(
                        '重试',
                        pal,
                        accent: true,
                        enabled: !_loading,
                        onTap: _retry,
                      ),
                    ],
                  ),
                ),
              ),
            Expanded(child: body),
            if (showPager)
              Container(
                width: double.infinity,
                padding: EdgeInsets.fromLTRB(
                  AveraTokens.pagePad,
                  10,
                  AveraTokens.pagePad,
                  10 + bottomInset,
                ),
                decoration: BoxDecoration(
                  color: pal.card,
                  border: const Border(
                    top: BorderSide(color: AveraTokens.stroke, width: 0.6),
                  ),
                ),
                child: Row(
                  children: [
                    _actionPill(
                      '上一页',
                      pal,
                      enabled: hasPrev && !_loading,
                      onTap: _goPrev,
                    ),
                    Expanded(
                      child: Text(
                        '第 $currentPage / $totalPages 页',
                        textAlign: TextAlign.center,
                        style: const TextStyle(
                          fontSize: 11.5,
                          color: AveraTokens.textDim,
                          fontFeatures: [FontFeature.tabularFigures()],
                        ),
                      ),
                    ),
                    _actionPill(
                      '下一页',
                      pal,
                      enabled: hasNext && !_loading,
                      onTap: () => _goNext(hasNext),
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
