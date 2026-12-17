import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../pages/detail_page.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'ambient_backdrop.dart';
import 'glass_kit.dart';

const int _kShelfPageLimit = 30;
const int _kShelfMaxQueryLength = 120;

const List<({String key, String label})> _kShelfSections = [
  (key: 'missing', label: '待入库'),
  (key: 'wanted', label: '想看'),
  (key: 'folded', label: '合集'),
  (key: 'owned', label: '已有片源'),
];

String _shelfScopeKey(AveraAppState app) =>
    '${app.isLoggedIn ? 1 : 0}|${app.username}|${app.role}|${app.displayName}|${app.api.sessionKey}';

bool _isDemoOrGuest(AveraAppState app) =>
    !app.isLoggedIn ||
    !app.api.hasAuth ||
    app.role.trim().toLowerCase() == 'demo';

String _clampQuery(String raw) {
  final trimmed = raw.trim();
  if (trimmed.isEmpty) return '';
  if (trimmed.runes.length <= _kShelfMaxQueryLength) return trimmed;
  return String.fromCharCodes(trimmed.runes.take(_kShelfMaxQueryLength));
}

String _resolveSignedImageUrl(AveraApiClient api, String raw) {
  final s = raw.trim();
  if (s.isEmpty) return '';
  final resolved = api.resolveUrl(s).trim();
  if (resolved.startsWith('http://') || resolved.startsWith('https://')) {
    return resolved;
  }
  final fallbackBase = (api.lanUrl.isNotEmpty ? api.lanUrl : api.wanUrl)
      .trim()
      .replaceAll(RegExp(r'/+$'), '');
  if (fallbackBase.isNotEmpty) {
    return resolved.startsWith('/')
        ? '$fallbackBase$resolved'
        : '$fallbackBase/$resolved';
  }
  return '';
}

String _formatRuntimeSec(int runtimeSec) {
  if (runtimeSec <= 0) return '';
  final mins = (runtimeSec / 60).round();
  if (mins <= 0) return '$runtimeSec 秒';
  return '$mins 分钟';
}

String _matchKindLabel(String kind) => switch (kind.trim().toLowerCase()) {
  'actor' => '演员关注',
  'keyword' => '关键词关注',
  'series' => '系列关注',
  'studio' => '片商关注',
  'creator' => '创作者关注',
  'director' => '导演关注',
  'anime' => '动画关注',
  _ => '追更关注',
};

class _ShelfCounts {
  const _ShelfCounts({
    this.missing = 0,
    this.wanted = 0,
    this.folded = 0,
    this.owned = 0,
  });

  final int missing;
  final int wanted;
  final int folded;
  final int owned;

  factory _ShelfCounts.fromJson(dynamic raw) {
    if (raw is! Map) return const _ShelfCounts();
    int read(String key) {
      final v = raw[key];
      if (v is num) return v.toInt();
      if (v is String) return int.tryParse(v.trim()) ?? 0;
      return 0;
    }

    return _ShelfCounts(
      missing: read('missing'),
      wanted: read('wanted'),
      folded: read('folded'),
      owned: read('owned'),
    );
  }

  int countOf(String section) => switch (section) {
    'missing' => missing,
    'wanted' => wanted,
    'folded' => folded,
    'owned' => owned,
    _ => 0,
  };
}

class _RadarMatchReason {
  const _RadarMatchReason({required this.kind, required this.targetValue});

  final String kind;
  final String targetValue;

  static _RadarMatchReason? fromJson(dynamic raw) {
    if (raw is! Map) return null;
    final kind = '${raw['kind'] ?? ''}'.trim().toLowerCase();
    final targetValue = '${raw['target_value'] ?? ''}'.trim();
    if (kind.isEmpty && targetValue.isEmpty) return null;
    return _RadarMatchReason(kind: kind, targetValue: targetValue);
  }

  String get displayText {
    final label = _matchKindLabel(kind);
    if (targetValue.isEmpty) return label;
    return '$label · $targetValue';
  }
}

class _RadarShelfItem {
  const _RadarShelfItem({
    required this.number,
    this.title = '',
    this.originalTitle = '',
    this.plot = '',
    this.studio = '',
    this.publisher = '',
    this.series = '',
    this.director = '',
    this.releaseDate = '',
    this.cover = '',
    this.radarKey = '',
    this.canonicalKey = '',
    this.runtimeSec = 0,
    this.itemId = 0,
    this.actors = const [],
    this.tags = const [],
    this.matches = const [],
    this.stills = const [],
    this.sources = const [],
    this.owned = false,
    this.wanted = false,
    this.folded = false,
    this.enriched = false,
  });

  final String number;
  final String title;
  final String originalTitle;
  final String plot;
  final String studio;
  final String publisher;
  final String series;
  final String director;
  final String releaseDate;
  final String cover;
  final String radarKey;
  final String canonicalKey;
  final int runtimeSec;
  final int itemId;
  final List<String> actors;
  final List<String> tags;
  final List<_RadarMatchReason> matches;
  final List<String> stills;
  final List<String> sources;
  final bool owned;
  final bool wanted;
  final bool folded;
  final bool enriched;

  bool get hasLibraryEntry => itemId > 0 && canonicalKey.isNotEmpty;

  String get stableId =>
      number.isNotEmpty ? number.toUpperCase() : radarKey.toUpperCase();

  static String _readStr(Map raw, String key) => '${raw[key] ?? ''}'.trim();

  static int _readInt(Map raw, String key) {
    final v = raw[key];
    if (v is num) return v.round();
    if (v is String) return int.tryParse(v.trim()) ?? 0;
    return 0;
  }

  static List<String> _readStrList(Map raw, String key) {
    final v = raw[key];
    if (v is! List) return const [];
    final out = <String>[];
    final seen = <String>{};
    for (final e in v) {
      final s = '$e'.trim();
      if (s.isNotEmpty && seen.add(s)) out.add(s);
    }
    return out;
  }

  static List<_RadarMatchReason> _readMatches(Map raw) {
    final v = raw['matches'];
    if (v is! List) return const [];
    final out = <_RadarMatchReason>[];
    final seen = <String>{};
    for (final e in v) {
      final item = _RadarMatchReason.fromJson(e);
      if (item != null && seen.add('${item.kind}|${item.targetValue}')) {
        out.add(item);
      }
    }
    return out;
  }

  static _RadarShelfItem? fromJson(dynamic raw) {
    if (raw is! Map) return null;
    final number = _readStr(raw, 'number');
    final radarKey = _readStr(raw, 'radar_key');
    if (number.isEmpty && radarKey.isEmpty) return null;
    final itemId = _readInt(raw, 'item_id');
    return _RadarShelfItem(
      number: number,
      title: _readStr(raw, 'title'),
      originalTitle: _readStr(raw, 'original_title'),
      plot: _readStr(raw, 'plot'),
      studio: _readStr(raw, 'studio'),
      publisher: _readStr(raw, 'publisher'),
      series: _readStr(raw, 'series'),
      director: _readStr(raw, 'director'),
      releaseDate: _readStr(raw, 'release_date'),
      cover: _readStr(raw, 'cover'),
      radarKey: radarKey,
      canonicalKey: itemId > 0 ? _readStr(raw, 'canonical_key') : '',
      runtimeSec: _readInt(raw, 'runtime_sec'),
      itemId: itemId,
      actors: _readStrList(raw, 'actors'),
      tags: _readStrList(raw, 'tags'),
      matches: _readMatches(raw),
      stills: _readStrList(raw, 'stills'),
      sources: _readStrList(raw, 'sources'),
      owned: raw['owned'] == true,
      wanted: raw['wanted'] == true,
      folded: raw['folded'] == true,
      enriched: raw['enriched'] == true,
    );
  }

  _RadarShelfItem mergeWith(
    _RadarShelfItem incoming, {
    bool keepExistingFlags = false,
  }) {
    final nextItemId = incoming.itemId > 0 ? incoming.itemId : itemId;
    final nextCanonicalKey =
        nextItemId > 0
            ? (incoming.canonicalKey.isNotEmpty
                ? incoming.canonicalKey
                : canonicalKey)
            : '';
    return _RadarShelfItem(
      number: incoming.number.isNotEmpty ? incoming.number : number,
      title: incoming.title.isNotEmpty ? incoming.title : title,
      originalTitle:
          incoming.originalTitle.isNotEmpty
              ? incoming.originalTitle
              : originalTitle,
      plot: incoming.plot.isNotEmpty ? incoming.plot : plot,
      studio: incoming.studio.isNotEmpty ? incoming.studio : studio,
      publisher: incoming.publisher.isNotEmpty ? incoming.publisher : publisher,
      series: incoming.series.isNotEmpty ? incoming.series : series,
      director: incoming.director.isNotEmpty ? incoming.director : director,
      releaseDate:
          incoming.releaseDate.isNotEmpty ? incoming.releaseDate : releaseDate,
      cover: incoming.cover.isNotEmpty ? incoming.cover : cover,
      radarKey: incoming.radarKey.isNotEmpty ? incoming.radarKey : radarKey,
      canonicalKey: nextCanonicalKey,
      runtimeSec: incoming.runtimeSec > 0 ? incoming.runtimeSec : runtimeSec,
      itemId: nextItemId,
      actors: incoming.actors.isNotEmpty ? incoming.actors : actors,
      tags: incoming.tags.isNotEmpty ? incoming.tags : tags,
      matches: incoming.matches.isNotEmpty ? incoming.matches : matches,
      stills: incoming.stills.isNotEmpty ? incoming.stills : stills,
      sources: incoming.sources.isNotEmpty ? incoming.sources : sources,
      owned: keepExistingFlags ? (owned || incoming.owned) : incoming.owned,
      wanted: keepExistingFlags ? (wanted || incoming.wanted) : incoming.wanted,
      folded: keepExistingFlags ? (folded || incoming.folded) : incoming.folded,
      enriched: enriched || incoming.enriched,
    );
  }
}

enum _ShelfViewStatus {
  idle,
  ready,
  demoOrGuest,
  unauthorized,
  forbidden,
  error,
}

/// Independent work-centered shelf for browsing JAV subscription metadata before ingestion.
class RadarShelfPage extends StatefulWidget {
  const RadarShelfPage({super.key});

  @override
  State<RadarShelfPage> createState() => _RadarShelfPageState();
}

class _RadarShelfPageState extends State<RadarShelfPage> {
  final TextEditingController _searchCtrl = TextEditingController();

  String _section = 'missing';
  String _query = '';
  String _loadedScopeKey = '';

  int _listSeq = 0;
  bool _loading = false;
  bool _loadingMore = false;
  bool _countsLoaded = false;
  bool _hasMore = false;
  int _total = 0;
  int _nextOffset = 0;

  _ShelfCounts _counts = const _ShelfCounts();
  List<_RadarShelfItem> _items = const [];
  _ShelfViewStatus _status = _ShelfViewStatus.idle;
  String _errorMessage = '';
  String _refreshError = '';
  String _loadMoreError = '';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadList(reset: true);
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _shelfScopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      if (_isDemoOrGuest(app)) {
        _status = _ShelfViewStatus.demoOrGuest;
      }
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _listSeq++;
      _searchCtrl.clear();
      _query = '';
      _items = const [];
      _counts = const _ShelfCounts();
      _countsLoaded = false;
      _total = 0;
      _nextOffset = 0;
      _hasMore = false;
      _loading = false;
      _loadingMore = false;
      _errorMessage = '';
      _refreshError = '';
      _loadMoreError = '';
      if (_isDemoOrGuest(app)) {
        _status = _ShelfViewStatus.demoOrGuest;
      } else {
        _status = _ShelfViewStatus.idle;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _loadList(reset: true);
        });
      }
    }
  }

  @override
  void dispose() {
    _listSeq++;
    _searchCtrl.dispose();
    super.dispose();
  }

  bool _isSameRequestContext(
    int seq,
    String reqScope,
    String reqSection,
    String reqQuery,
  ) {
    if (!mounted) return false;
    final curApp = AveraAppScope.of(context);
    return seq == _listSeq &&
        _shelfScopeKey(curApp) == reqScope &&
        !_isDemoOrGuest(curApp) &&
        _section == reqSection &&
        _query == reqQuery;
  }

  Future<void> _loadList({
    required bool reset,
    bool preserveExistingOnError = false,
  }) async {
    final app = AveraAppScope.of(context);
    final reqScope = _shelfScopeKey(app);
    _loadedScopeKey = reqScope;
    final reqSection = _section;
    final reqQuery = _query;

    if (_isDemoOrGuest(app)) {
      _listSeq++;
      if (!mounted) return;
      setState(() {
        _items = const [];
        _counts = const _ShelfCounts();
        _countsLoaded = false;
        _total = 0;
        _nextOffset = 0;
        _hasMore = false;
        _loading = false;
        _loadingMore = false;
        _errorMessage = '';
        _refreshError = '';
        _loadMoreError = '';
        _status = _ShelfViewStatus.demoOrGuest;
      });
      return;
    }

    if (!reset && (_loading || _loadingMore || !_hasMore)) {
      return;
    }

    final seq = ++_listSeq;
    final reqOffset = reset ? 0 : _nextOffset;

    if (mounted) {
      setState(() {
        if (reset) {
          _loading = true;
          _loadingMore = false;
          _loadMoreError = '';
          _refreshError = '';
          if (!preserveExistingOnError) {
            _items = const [];
            _total = 0;
            _nextOffset = 0;
            _hasMore = false;
            _errorMessage = '';
          }
        } else {
          _loadingMore = true;
          _loadMoreError = '';
        }
      });
    }

    try {
      final res = await app.api.getJson(
        '/api/v1/radar/shelf',
        query: {
          'section': reqSection,
          if (reqQuery.isNotEmpty) 'q': reqQuery,
          'offset': '$reqOffset',
          'limit': '$_kShelfPageLimit',
        },
      );
      if (!_isSameRequestContext(seq, reqScope, reqSection, reqQuery)) return;

      final rawItems = (res['items'] as List?) ?? const [];
      final parsed =
          rawItems
              .map(_RadarShelfItem.fromJson)
              .whereType<_RadarShelfItem>()
              .toList();
      final resOffset = (res['offset'] as num?)?.toInt() ?? reqOffset;
      final nextOffset = resOffset + parsed.length;
      final total =
          (res['total'] as num?)?.toInt() ??
          (reset ? parsed.length : (_items.length + parsed.length));
      final hasMoreRaw = res['has_more'];
      final hasMore =
          parsed.isEmpty
              ? false
              : (hasMoreRaw is bool ? hasMoreRaw : nextOffset < total);
      final hasCounts = res['counts'] is Map;
      final counts = hasCounts ? _ShelfCounts.fromJson(res['counts']) : _counts;

      List<_RadarShelfItem> merged;
      if (reset) {
        merged = parsed;
      } else {
        final seen = _items.map((e) => e.stableId).toSet();
        merged = [
          ..._items,
          for (final item in parsed)
            if (seen.add(item.stableId)) item,
        ];
      }

      setState(() {
        _items = merged;
        _counts = counts;
        if (hasCounts) _countsLoaded = true;
        _total = total;
        _nextOffset = nextOffset;
        _hasMore = hasMore;
        _loading = false;
        _loadingMore = false;
        _status = _ShelfViewStatus.ready;
        _errorMessage = '';
        _refreshError = '';
        _loadMoreError = '';
      });
    } on ApiException catch (e) {
      if (!_isSameRequestContext(seq, reqScope, reqSection, reqQuery)) return;
      if (e.statusCode == 401) {
        setState(() {
          _items = const [];
          _counts = const _ShelfCounts();
          _countsLoaded = false;
          _total = 0;
          _nextOffset = 0;
          _hasMore = false;
          _loading = false;
          _loadingMore = false;
          _status = _ShelfViewStatus.unauthorized;
          _errorMessage = '登录状态已过期，请重新登录后再查看关注查缺。';
          _refreshError = '';
          _loadMoreError = '';
        });
        return;
      }
      if (e.statusCode == 403) {
        setState(() {
          _items = const [];
          _counts = const _ShelfCounts();
          _countsLoaded = false;
          _total = 0;
          _nextOffset = 0;
          _hasMore = false;
          _loading = false;
          _loadingMore = false;
          _status = _ShelfViewStatus.forbidden;
          _errorMessage = '当前账号暂无查看关注查缺的权限。';
          _refreshError = '';
          _loadMoreError = '';
        });
        return;
      }
      _handleLoadFailure(
        reset: reset,
        preserveExistingOnError: preserveExistingOnError,
        message: '关注查缺暂时加载失败，请稍后重试。',
      );
    } catch (_) {
      if (!_isSameRequestContext(seq, reqScope, reqSection, reqQuery)) return;
      _handleLoadFailure(
        reset: reset,
        preserveExistingOnError: preserveExistingOnError,
        message: '网络连接异常或请求超时，请稍后重试。',
      );
    }
  }

  void _handleLoadFailure({
    required bool reset,
    required bool preserveExistingOnError,
    required String message,
  }) {
    setState(() {
      _loading = false;
      _loadingMore = false;
      if (!reset && _items.isNotEmpty) {
        _loadMoreError = message;
      } else if (preserveExistingOnError && _items.isNotEmpty) {
        _refreshError = '$message（已保留当前列表）';
        _status = _ShelfViewStatus.ready;
      } else {
        _items = const [];
        _total = 0;
        _nextOffset = 0;
        _hasMore = false;
        _status = _ShelfViewStatus.error;
        _errorMessage = message;
      }
    });
  }

  void _switchSection(String nextSection) {
    if (_section == nextSection &&
        _status == _ShelfViewStatus.ready &&
        !_loading) {
      return;
    }
    setState(() {
      _section = nextSection;
      _errorMessage = '';
      _refreshError = '';
      _loadMoreError = '';
    });
    _loadList(reset: true);
  }

  void _commitSearch() {
    FocusScope.of(context).unfocus();
    final nextQuery = _clampQuery(_searchCtrl.text);
    if (_searchCtrl.text != nextQuery) {
      _searchCtrl.value = TextEditingValue(
        text: nextQuery,
        selection: TextSelection.collapsed(offset: nextQuery.length),
      );
    }
    setState(() {
      _query = nextQuery;
      _errorMessage = '';
      _refreshError = '';
      _loadMoreError = '';
    });
    _loadList(reset: true);
  }

  void _clearSearch() {
    _searchCtrl.clear();
    if (_query.isEmpty) {
      setState(() {});
      return;
    }
    setState(() {
      _query = '';
      _errorMessage = '';
      _refreshError = '';
      _loadMoreError = '';
    });
    _loadList(reset: true);
  }

  Future<void> _copyNumber(String number) async {
    final clean = number.trim();
    if (clean.isEmpty) return;
    await Clipboard.setData(ClipboardData(text: clean));
    if (!mounted) return;
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text('已复制番号 $clean')));
  }

  void _openLibraryDetail(_RadarShelfItem item) {
    if (!item.hasLibraryEntry) return;
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => DetailPage(canonicalKey: item.canonicalKey),
      ),
    );
  }

  void _openShelfDetail(_RadarShelfItem item) {
    final app = AveraAppScope.of(context);
    if (_isDemoOrGuest(app)) return;
    final openScope = _shelfScopeKey(app);
    Navigator.of(context).push(
      MaterialPageRoute(
        builder:
            (_) => _RadarShelfDetailPage(
              initialItem: item,
              onUnavailable: () {
                if (!mounted || _loadedScopeKey != openScope) return;
                setState(
                  () =>
                      _items =
                          _items
                              .where((e) => e.stableId != item.stableId)
                              .toList(),
                );
                _loadList(reset: true);
              },
              onItemUpdated: (updated) {
                if (!mounted) return;
                final curApp = AveraAppScope.of(context);
                if (_shelfScopeKey(curApp) != openScope) return;
                final idx = _items.indexWhere(
                  (e) => e.stableId == updated.stableId,
                );
                if (idx < 0) return;
                if (_items[idx].owned != updated.owned ||
                    _items[idx].folded != updated.folded ||
                    _items[idx].wanted != updated.wanted) {
                  _loadList(reset: true);
                  return;
                }
                setState(() {
                  final next = List<_RadarShelfItem>.from(_items);
                  next[idx] = updated;
                  _items = next;
                });
              },
            ),
      ),
    );
  }

  String _sectionLabel(String key) {
    for (final s in _kShelfSections) {
      if (s.key == key) return s.label;
    }
    return '待入库';
  }

  ({String title, String subtitle}) _emptyCopy() {
    if (_query.isNotEmpty) {
      return (title: '未找到匹配的订阅作品', subtitle: '换个番号、演员或关键词试试。');
    }
    return switch (_section) {
      'wanted' => (title: '暂无想看作品', subtitle: '已标记想看且尚未入库的订阅作品会汇总在这里。'),
      'folded' => (title: '暂无合集作品', subtitle: '归类为合集的订阅作品会统一收拢在此。'),
      'owned' => (title: '暂无已有片源作品', subtitle: '已存在本地或网盘来源的订阅作品会展示在这里（不保证在线）。'),
      _ => (title: '暂无待入库作品', subtitle: '追更命中的待入库订阅作品会展示在这里。'),
    };
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final blocked =
        _status == _ShelfViewStatus.demoOrGuest ||
        _status == _ShelfViewStatus.unauthorized ||
        _status == _ShelfViewStatus.forbidden;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        intensity: 0.72,
        child: Column(
          children: [
            NavHeader(
              title: '关注查缺',
              subtitle:
                  !blocked && _status == _ShelfViewStatus.ready
                      ? '${_sectionLabel(_section)} · $_total 部'
                      : '按关注条件查缺浏览',
              trailing:
                  blocked
                      ? null
                      : GlassIconButton(
                        icon: Icons.refresh_rounded,
                        size: 34,
                        iconSize: 17,
                        radius: 17,
                        onTap:
                            _loading
                                ? null
                                : () => _loadList(
                                  reset: true,
                                  preserveExistingOnError: _items.isNotEmpty,
                                ),
                      ),
            ),
            if (!blocked) ...[
              Padding(
                padding: const EdgeInsets.fromLTRB(
                  AveraTokens.pagePad,
                  0,
                  AveraTokens.pagePad,
                  10,
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    SingleChildScrollView(
                      scrollDirection: Axis.horizontal,
                      child: Row(
                        children: [
                          for (final sec in _kShelfSections)
                            Padding(
                              padding: const EdgeInsets.only(right: 8),
                              child: GlassCapsule(
                                label:
                                    _countsLoaded
                                        ? '${sec.label} (${_counts.countOf(sec.key)})'
                                        : sec.label,
                                active: _section == sec.key,
                                fontSize: 12,
                                padH: 11,
                                padV: 6,
                                onTap: () => _switchSection(sec.key),
                              ),
                            ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 10),
                    Row(
                      children: [
                        Expanded(
                          child: TextField(
                            controller: _searchCtrl,
                            maxLength: _kShelfMaxQueryLength,
                            textInputAction: TextInputAction.search,
                            onChanged: (_) => setState(() {}),
                            onSubmitted: (_) => _commitSearch(),
                            style: const TextStyle(
                              fontSize: 13,
                              color: AveraTokens.textPrimary,
                            ),
                            decoration: InputDecoration(
                              hintText: '搜番号、片名、演员或片商',
                              hintStyle: const TextStyle(
                                fontSize: 12.5,
                                color: AveraTokens.textFaint,
                              ),
                              counterText: '',
                              isDense: true,
                              filled: true,
                              fillColor: pal.card,
                              prefixIcon: const Icon(
                                Icons.search_rounded,
                                size: 18,
                                color: AveraTokens.textDim,
                              ),
                              suffixIcon:
                                  _searchCtrl.text.isEmpty && _query.isEmpty
                                      ? null
                                      : IconButton(
                                        tooltip: '清空',
                                        icon: const Icon(
                                          Icons.close_rounded,
                                          size: 16,
                                          color: AveraTokens.textDim,
                                        ),
                                        onPressed: _clearSearch,
                                      ),
                              contentPadding: const EdgeInsets.symmetric(
                                horizontal: 12,
                                vertical: 10,
                              ),
                              border: OutlineInputBorder(
                                borderRadius: BorderRadius.circular(14),
                                borderSide: const BorderSide(
                                  color: AveraTokens.stroke,
                                ),
                              ),
                              enabledBorder: OutlineInputBorder(
                                borderRadius: BorderRadius.circular(14),
                                borderSide: const BorderSide(
                                  color: AveraTokens.stroke,
                                ),
                              ),
                              focusedBorder: OutlineInputBorder(
                                borderRadius: BorderRadius.circular(14),
                                borderSide: BorderSide(
                                  color: pal.ink.withValues(alpha: 0.6),
                                ),
                              ),
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        GlassCapsule(
                          label: '查找',
                          active: true,
                          fontSize: 12.5,
                          padH: 12,
                          padV: 10,
                          radius: 14,
                          onTap: _commitSearch,
                        ),
                      ],
                    ),
                    if (_query.isNotEmpty) ...[
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 6,
                        runSpacing: 6,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          GlassCapsule(
                            label: '关键词：$_query ✕',
                            active: true,
                            fontSize: 11,
                            padH: 9,
                            padV: 4,
                            onTap: _clearSearch,
                          ),
                        ],
                      ),
                    ],
                  ],
                ),
              ),
            ],
            Expanded(child: _buildBody(app, pal)),
          ],
        ),
      ),
    );
  }

  Widget _buildBody(AveraAppState app, AveraPalette pal) {
    if (_status == _ShelfViewStatus.demoOrGuest) {
      return const SingleChildScrollView(
        padding: EdgeInsets.only(bottom: AveraTokens.bottomSafe),
        child: AveraEmptyState(
          icon: Icons.lock_outline_rounded,
          title: '当前不可查看关注查缺',
          subtitle: '请使用正式账号登录后查看，演示模式下不展示私密订阅内容。',
        ),
      );
    }

    if (_status == _ShelfViewStatus.unauthorized) {
      return SingleChildScrollView(
        padding: const EdgeInsets.only(bottom: AveraTokens.bottomSafe),
        child: AveraEmptyState(
          icon: Icons.lock_clock_outlined,
          title: '登录状态已过期',
          subtitle: _errorMessage,
          actionLabel: '重新检查',
          onAction: () => _loadList(reset: true),
        ),
      );
    }

    if (_status == _ShelfViewStatus.forbidden) {
      return SingleChildScrollView(
        padding: const EdgeInsets.only(bottom: AveraTokens.bottomSafe),
        child: AveraEmptyState(
          icon: Icons.no_accounts_outlined,
          title: '无权查看关注查缺',
          subtitle: _errorMessage,
        ),
      );
    }

    if (_loading && _items.isEmpty) {
      return Center(child: CircularProgressIndicator(color: pal.accent));
    }

    if (_status == _ShelfViewStatus.error && _items.isEmpty) {
      return SingleChildScrollView(
        padding: const EdgeInsets.only(bottom: AveraTokens.bottomSafe),
        child: AveraEmptyState(
          icon: Icons.cloud_off_rounded,
          title: '关注查缺加载失败',
          subtitle: _errorMessage,
          actionLabel: '稍后重试',
          onAction: () => _loadList(reset: true),
        ),
      );
    }

    if (_items.isEmpty) {
      final empty = _emptyCopy();
      return RefreshIndicator(
        color: pal.accent,
        backgroundColor: pal.cardHi,
        onRefresh: () => _loadList(reset: true),
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(
            AveraTokens.pagePad,
            8,
            AveraTokens.pagePad,
            AveraTokens.bottomSafe,
          ),
          children: [
            AveraEmptyState(
              icon:
                  _query.isNotEmpty
                      ? Icons.search_off_rounded
                      : Icons.collections_bookmark_outlined,
              title: empty.title,
              subtitle: empty.subtitle,
              actionLabel: _query.isNotEmpty ? '清空搜索' : '刷新',
              onAction:
                  _query.isNotEmpty
                      ? _clearSearch
                      : () => _loadList(reset: true),
            ),
          ],
        ),
      );
    }

    return RefreshIndicator(
      color: pal.accent,
      backgroundColor: pal.cardHi,
      onRefresh: () => _loadList(reset: true, preserveExistingOnError: true),
      child: ListView.builder(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(
          AveraTokens.pagePad,
          2,
          AveraTokens.pagePad,
          AveraTokens.bottomSafe,
        ),
        itemCount: _items.length + (_refreshError.isNotEmpty ? 2 : 1),
        itemBuilder: (context, index) {
          var itemIndex = index;
          if (_refreshError.isNotEmpty) {
            if (index == 0) {
              return _buildNoticeBanner(
                pal: pal,
                text: _refreshError,
                actionLabel: '重试',
                onAction:
                    () => _loadList(reset: true, preserveExistingOnError: true),
              );
            }
            itemIndex = index - 1;
          }

          if (itemIndex < _items.length) {
            return _buildWorkCard(app, pal, _items[itemIndex]);
          }

          return _buildPaginationFooter(pal);
        },
      ),
    );
  }

  Widget _buildNoticeBanner({
    required AveraPalette pal,
    required String text,
    String? actionLabel,
    VoidCallback? onAction,
  }) {
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
      ),
      child: Wrap(
        spacing: 8,
        runSpacing: 8,
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(
            text,
            style: const TextStyle(
              fontSize: 12,
              color: AveraTokens.textDim,
              height: 1.4,
            ),
          ),
          if (actionLabel != null && onAction != null)
            GlassCapsule(
              label: actionLabel,
              active: true,
              fontSize: 11,
              padH: 10,
              padV: 5,
              onTap: onAction,
            ),
        ],
      ),
    );
  }

  Widget _buildWorkCard(
    AveraAppState app,
    AveraPalette pal,
    _RadarShelfItem item,
  ) {
    final coverUrl = _resolveSignedImageUrl(app.api, item.cover);
    final runtime = _formatRuntimeSec(item.runtimeSec);
    final metaParts = [
      if (item.releaseDate.isNotEmpty) item.releaseDate,
      if (item.studio.isNotEmpty) item.studio,
      if (runtime.isNotEmpty) runtime,
    ];
    final textScale = MediaQuery.textScalerOf(context).scale(1.0);

    Widget badge(String text, {bool highlight = false}) => Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      decoration: BoxDecoration(
        color: highlight ? pal.accent.withValues(alpha: 0.2) : pal.cardHi,
        borderRadius: BorderRadius.circular(6),
        border:
            highlight
                ? Border.all(color: pal.ink.withValues(alpha: 0.4), width: 0.6)
                : null,
      ),
      child: Text(
        text,
        style: TextStyle(
          fontSize: 10.5,
          fontWeight: FontWeight.w500,
          color: highlight ? pal.ink : AveraTokens.textDim,
        ),
      ),
    );

    Widget buildContent() => Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Wrap(
          spacing: 6,
          runSpacing: 4,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            if (item.number.isNotEmpty)
              Text(
                item.number,
                style: TextStyle(
                  fontSize: 13.5,
                  fontWeight: FontWeight.bold,
                  color: pal.ink,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
            if (item.owned) badge('已有片源', highlight: true),
            if (item.wanted) badge('想看'),
            if (item.folded) badge('合集'),
          ],
        ),
        if (item.title.isNotEmpty) ...[
          const SizedBox(height: 5),
          Text(
            item.title,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w600,
              color: AveraTokens.textPrimary,
              height: 1.35,
            ),
          ),
        ],
        if (metaParts.isNotEmpty) ...[
          const SizedBox(height: 5),
          Text(
            metaParts.join(' · '),
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 11.5,
              color: AveraTokens.textFaint,
              fontFeatures: [FontFeature.tabularFigures()],
            ),
          ),
        ],
        if (item.actors.isNotEmpty) ...[
          const SizedBox(height: 5),
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Padding(
                padding: EdgeInsets.only(top: 2),
                child: Icon(
                  Icons.person_outline_rounded,
                  size: 13,
                  color: AveraTokens.textDim,
                ),
              ),
              const SizedBox(width: 4),
              Expanded(
                child: Text(
                  item.actors.length > 3
                      ? '${item.actors.take(3).join(' · ')} +${item.actors.length - 3}'
                      : item.actors.join(' · '),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 11.5,
                    color: AveraTokens.textDim,
                    height: 1.35,
                  ),
                ),
              ),
            ],
          ),
        ],
        if (item.tags.isNotEmpty) ...[
          const SizedBox(height: 6),
          Wrap(
            spacing: 5,
            runSpacing: 5,
            children: [
              for (final tag in item.tags.take(3)) badge(tag),
              if (item.tags.length > 3) badge('+${item.tags.length - 3}'),
            ],
          ),
        ],
        if (item.matches.isNotEmpty) ...[
          const SizedBox(height: 6),
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Padding(
                padding: EdgeInsets.only(top: 2),
                child: Icon(
                  Icons.radar_rounded,
                  size: 13,
                  color: AveraTokens.textFaint,
                ),
              ),
              const SizedBox(width: 4),
              Expanded(
                child: Text(
                  '命中：${item.matches.take(2).map((m) => m.displayText).join('；')}${item.matches.length > 2 ? ' 等 ${item.matches.length} 项' : ''}',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 11,
                    color: AveraTokens.textFaint,
                    height: 1.35,
                  ),
                ),
              ),
            ],
          ),
        ],
        if (item.number.isNotEmpty || item.hasLibraryEntry) ...[
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              if (item.number.isNotEmpty)
                GlassCapsule(
                  label: '复制番号',
                  icon: Icons.copy_rounded,
                  fontSize: 11,
                  padH: 9,
                  padV: 4,
                  onTap: () => _copyNumber(item.number),
                ),
              if (item.hasLibraryEntry)
                GlassCapsule(
                  label: '片库详情',
                  icon: Icons.open_in_new_rounded,
                  active: true,
                  fontSize: 11,
                  padH: 9,
                  padV: 4,
                  onTap: () => _openLibraryDetail(item),
                ),
            ],
          ),
        ],
      ],
    );

    return GestureDetector(
      onTap: () => _openShelfDetail(item),
      behavior: HitTestBehavior.opaque,
      child: Container(
        margin: const EdgeInsets.only(bottom: 10),
        padding: const EdgeInsets.all(11),
        decoration: BoxDecoration(
          color: pal.card,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: AveraTokens.stroke, width: 0.75),
        ),
        child: LayoutBuilder(
          builder: (_, constraints) {
            final stackCover =
                coverUrl.isNotEmpty &&
                (constraints.maxWidth < 330 || textScale >= 1.35);
            if (coverUrl.isEmpty) {
              return buildContent();
            }
            if (stackCover) {
              return Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  AspectRatio(
                    aspectRatio: 16 / 10,
                    child: AveraCachedImage(
                      url: coverUrl,
                      fit: BoxFit.cover,
                      borderRadius: BorderRadius.circular(10),
                    ),
                  ),
                  const SizedBox(height: 10),
                  buildContent(),
                ],
              );
            }
            return Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                AveraCachedImage(
                  url: coverUrl,
                  width: 112,
                  height: 82,
                  fit: BoxFit.cover,
                  borderRadius: BorderRadius.circular(10),
                ),
                const SizedBox(width: 11),
                Expanded(child: buildContent()),
              ],
            );
          },
        ),
      ),
    );
  }

  Widget _buildPaginationFooter(AveraPalette pal) {
    return Padding(
      padding: const EdgeInsets.only(top: 6, bottom: 8),
      child: Column(
        children: [
          if (_loadMoreError.isNotEmpty) ...[
            _buildNoticeBanner(
              pal: pal,
              text: _loadMoreError,
              actionLabel: '重试',
              onAction: () => _loadList(reset: false),
            ),
          ] else if (_loadingMore) ...[
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 14),
              child: Center(
                child: SizedBox(
                  width: 22,
                  height: 22,
                  child: CircularProgressIndicator(
                    strokeWidth: 2.2,
                    color: pal.accent,
                  ),
                ),
              ),
            ),
          ] else if (_hasMore) ...[
            Center(
              child: GlassCapsule(
                label: '加载更多（已显示 ${_items.length} / $_total）',
                active: true,
                fontSize: 12,
                padH: 14,
                padV: 8,
                onTap: () => _loadList(reset: false),
              ),
            ),
          ] else ...[
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 10),
              child: Text(
                '已显示全部 ${_items.length} 部',
                style: const TextStyle(
                  fontSize: 11.5,
                  color: AveraTokens.textFaint,
                  fontFeatures: [FontFeature.tabularFigures()],
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _RadarShelfDetailPage extends StatefulWidget {
  const _RadarShelfDetailPage({
    required this.initialItem,
    required this.onUnavailable,
    this.onItemUpdated,
  });

  final _RadarShelfItem initialItem;
  final VoidCallback onUnavailable;
  final ValueChanged<_RadarShelfItem>? onItemUpdated;

  @override
  State<_RadarShelfDetailPage> createState() => _RadarShelfDetailPageState();
}

class _RadarShelfDetailPageState extends State<_RadarShelfDetailPage> {
  _RadarShelfItem? _item;
  String _loadedScopeKey = '';
  void _removeStaleItem() {
    setState(() {
      _detailSeq++;
      _refreshSeq++;
      _item = null;
      _loadingDetail = false;
      _refreshing = false;
    });
    widget.onUnavailable();
  }

  int _detailSeq = 0;
  int _refreshSeq = 0;

  bool _loadingDetail = false;
  bool _detailLoaded = false;
  bool _refreshing = false;
  bool _blockedByScopeChange = false;
  _ShelfViewStatus _status = _ShelfViewStatus.ready;

  String _detailNotice = '';
  bool _detailCanRetry = false;
  String _refreshNotice = '';
  bool _refreshIsError = false;

  @override
  void initState() {
    super.initState();
    _item = widget.initialItem;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadDetail();
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _shelfScopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      if (_isDemoOrGuest(app)) {
        _item = null;
        _status = _ShelfViewStatus.demoOrGuest;
      }
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _detailSeq++;
      _refreshSeq++;
      _item = null;
      _loadingDetail = false;
      _refreshing = false;
      _blockedByScopeChange = true;
      _detailNotice = '';
      _detailCanRetry = false;
      _refreshNotice = '';
      _status =
          _isDemoOrGuest(app)
              ? _ShelfViewStatus.demoOrGuest
              : _ShelfViewStatus.unauthorized;
    }
  }

  @override
  void dispose() {
    _detailSeq++;
    _refreshSeq++;
    super.dispose();
  }

  bool _isSameScope(String reqScope) {
    if (!mounted) return false;
    final curApp = AveraAppScope.of(context);
    return _shelfScopeKey(curApp) == reqScope && !_isDemoOrGuest(curApp);
  }

  Future<void> _loadDetail() async {
    final app = AveraAppScope.of(context);
    final reqScope = _shelfScopeKey(app);
    _loadedScopeKey = reqScope;
    final current = _item;

    if (_isDemoOrGuest(app)) {
      _detailSeq++;
      if (!mounted) return;
      setState(() {
        _item = null;
        _loadingDetail = false;
        _status = _ShelfViewStatus.demoOrGuest;
      });
      return;
    }

    if (current == null || current.number.isEmpty) return;
    final seq = ++_detailSeq;
    setState(() {
      _loadingDetail = true;
      _detailNotice = '';
      _detailCanRetry = false;
    });

    try {
      final res = await app.api.getJson(
        '/api/v1/radar/shelf/${Uri.encodeComponent(current.number)}',
      );
      if (!mounted || seq != _detailSeq || !_isSameScope(reqScope)) return;
      final payload = res['item'] is Map ? res['item'] : res;
      final parsed = _RadarShelfItem.fromJson(payload);
      if (parsed == null || parsed.stableId != current.stableId) {
        setState(() {
          _loadingDetail = false;
          _detailLoaded = true;
          _detailNotice = '暂未获取到更多详情，已保留当前资料。';
          _detailCanRetry = true;
        });
        return;
      }
      final merged = parsed;
      setState(() {
        _item = merged;
        _loadingDetail = false;
        _detailLoaded = true;
        _detailNotice = '';
        _detailCanRetry = false;
        _status = _ShelfViewStatus.ready;
      });
      widget.onItemUpdated?.call(merged);
    } on ApiException catch (e) {
      if (!mounted || seq != _detailSeq || !_isSameScope(reqScope)) return;
      if (e.statusCode == 404) {
        _removeStaleItem();
        return;
      }
      if (e.statusCode == 401) {
        setState(() {
          _item = null;
          _loadingDetail = false;
          _status = _ShelfViewStatus.unauthorized;
        });
        return;
      }
      if (e.statusCode == 403) {
        setState(() {
          _item = null;
          _loadingDetail = false;
          _status = _ShelfViewStatus.forbidden;
        });
        return;
      }
      setState(() {
        _loadingDetail = false;
        _detailLoaded = true;
        _detailNotice = '详情加载失败，当前展示已有资料。';
        _detailCanRetry = true;
      });
    } catch (_) {
      if (!mounted || seq != _detailSeq || !_isSameScope(reqScope)) return;
      setState(() {
        _loadingDetail = false;
        _detailLoaded = true;
        _detailNotice = '网络异常，当前展示已有资料。';
        _detailCanRetry = true;
      });
    }
  }

  Future<void> _confirmAndRefresh() async {
    final app = AveraAppScope.of(context);
    final current = _item;
    if (_refreshing ||
        current == null ||
        current.number.isEmpty ||
        _isDemoOrGuest(app) ||
        !app.isAdmin) {
      return;
    }

    final reqScope = _shelfScopeKey(app);
    final pal = AveraThemeScope.paletteOf(context);
    final confirmed = await showDialog<bool>(
      context: context,
      builder:
          (ctx) => AlertDialog(
            backgroundColor: pal.card,
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(18),
              side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
            ),
            title: const Text(
              '按番号补全资料',
              style: TextStyle(
                fontSize: 16,
                fontWeight: FontWeight.bold,
                color: AveraTokens.textPrimary,
              ),
            ),
            content: SingleChildScrollView(
              child: Text(
                '将按番号 ${current.number} 向已配置的资料站查询封面与作品详情，仅更新该条关注查缺资料，不会创建片库条目、写入本地文件或修改关注。',
                style: const TextStyle(
                  fontSize: 13,
                  color: AveraTokens.textDim,
                  height: 1.5,
                ),
              ),
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.of(ctx).pop(false),
                child: const Text('取消'),
              ),
              FilledButton(
                onPressed: () => Navigator.of(ctx).pop(true),
                child: const Text('开始查询'),
              ),
            ],
          ),
    );

    if (!mounted || confirmed != true) return;
    final curApp = AveraAppScope.of(context);
    if (_shelfScopeKey(curApp) != reqScope ||
        _isDemoOrGuest(curApp) ||
        !curApp.isAdmin ||
        _refreshing) {
      return;
    }

    final seq = ++_refreshSeq;
    setState(() {
      _refreshing = true;
      _refreshNotice = '';
      _refreshIsError = false;
    });

    try {
      final res = await curApp.api.postJson(
        '/api/v1/radar/shelf/${Uri.encodeComponent(current.number)}/refresh',
        body: const {},
        timeout: const Duration(seconds: 30),
      );
      if (!mounted || seq != _refreshSeq || !_isSameScope(reqScope)) return;

      final status = '${res['status'] ?? ''}'.trim().toLowerCase();
      final incoming = _RadarShelfItem.fromJson(res['item']);
      if (incoming != null && incoming.stableId != current.stableId) {
        throw const FormatException();
      }
      final keepFlags =
          status == 'empty' || status == 'offline' || status == 'partial';
      final merged =
          incoming != null
              ? (_item ?? current).mergeWith(
                incoming,
                keepExistingFlags: keepFlags,
              )
              : (_item ?? current);

      final (notice, isErr) = switch (status) {
        'ok' => ('已按番号补全资料。', false),
        'arrived' => ('该作品已在片库中，资料已同步。', false),
        'partial' => ('已补充部分资料，原有信息已保留。', false),
        'empty' => ('已配置资料站暂未查到新资料，原有信息已保留。', false),
        'offline' => ('资料站暂时不可达，原有信息已保留，可稍后重试。', true),
        _ => ('资料查询已完成，原有信息已保留。', false),
      };

      setState(() {
        _item = merged;
        _refreshing = false;
        _refreshNotice = notice;
        _refreshIsError = isErr;
      });
      widget.onItemUpdated?.call(merged);
    } on ApiException catch (e) {
      if (!mounted || seq != _refreshSeq || !_isSameScope(reqScope)) return;
      if (e.statusCode == 404) {
        _removeStaleItem();
        return;
      }
      if (e.statusCode == 401) {
        setState(() {
          _item = null;
          _refreshing = false;
          _status = _ShelfViewStatus.unauthorized;
        });
        return;
      }
      setState(() {
        _refreshing = false;
        _refreshNotice =
            e.statusCode == 403
                ? '仅管理员可补全资料，原有信息已保留。'
                : '补全资料失败，原有信息已保留，可稍后重试。';
        _refreshIsError = true;
      });
    } catch (_) {
      if (!mounted || seq != _refreshSeq || !_isSameScope(reqScope)) return;
      setState(() {
        _refreshing = false;
        _refreshNotice = '补全资料超时或网络异常，原有信息已保留，可稍后重试。';
        _refreshIsError = true;
      });
    }
  }

  Future<void> _copyNumber(String number) async {
    final clean = number.trim();
    if (clean.isEmpty) return;
    await Clipboard.setData(ClipboardData(text: clean));
    if (!mounted) return;
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text('已复制番号 $clean')));
  }

  void _openLibraryDetail(_RadarShelfItem item) {
    if (!item.hasLibraryEntry) return;
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => DetailPage(canonicalKey: item.canonicalKey),
      ),
    );
  }

  void _openStillPreview(String url) {
    final pal = AveraThemeScope.paletteOf(context);
    showDialog<void>(
      context: context,
      builder:
          (ctx) => Dialog(
            backgroundColor: pal.card,
            insetPadding: const EdgeInsets.all(14),
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(16),
              side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
            ),
            child: Stack(
              children: [
                ClipRRect(
                  borderRadius: BorderRadius.circular(16),
                  child: InteractiveViewer(
                    minScale: 1.0,
                    maxScale: 3.0,
                    child: AspectRatio(
                      aspectRatio: 16 / 10,
                      child: AveraCachedImage(url: url, fit: BoxFit.contain),
                    ),
                  ),
                ),
                Positioned(
                  top: 8,
                  right: 8,
                  child: GlassIconButton(
                    icon: Icons.close_rounded,
                    size: 32,
                    iconSize: 16,
                    radius: 16,
                    scrim: true,
                    onTap: () => Navigator.of(ctx).pop(),
                  ),
                ),
              ],
            ),
          ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final item = _item;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        intensity: 0.72,
        child: Column(
          children: [
            NavHeader(
              title:
                  item != null && item.number.isNotEmpty ? item.number : '作品资料',
              subtitle: item != null ? item.releaseDate : '',
              trailing:
                  _loadingDetail
                      ? SizedBox(
                        width: 18,
                        height: 18,
                        child: CircularProgressIndicator(
                          strokeWidth: 2,
                          color: pal.accent,
                        ),
                      )
                      : null,
            ),
            Expanded(child: _buildDetailBody(app, pal)),
          ],
        ),
      ),
    );
  }

  Widget _buildDetailBody(AveraAppState app, AveraPalette pal) {
    if (_blockedByScopeChange) {
      return SingleChildScrollView(
        padding: const EdgeInsets.only(bottom: AveraTokens.bottomSafe),
        child: AveraEmptyState(
          icon: Icons.sync_lock_rounded,
          title: '账号或服务连接已变更',
          subtitle: '为避免显示错位资料，请返回列表后重新进入。',
          actionLabel: '返回列表',
          onAction: () => Navigator.of(context).maybePop(),
        ),
      );
    }

    if (_status == _ShelfViewStatus.demoOrGuest) {
      return const SingleChildScrollView(
        padding: EdgeInsets.only(bottom: AveraTokens.bottomSafe),
        child: AveraEmptyState(
          icon: Icons.lock_outline_rounded,
          title: '当前不可查看关注查缺',
          subtitle: '请使用正式账号登录后查看，演示模式下不展示私密订阅内容。',
        ),
      );
    }

    if (_status == _ShelfViewStatus.unauthorized) {
      return SingleChildScrollView(
        padding: const EdgeInsets.only(bottom: AveraTokens.bottomSafe),
        child: AveraEmptyState(
          icon: Icons.lock_clock_outlined,
          title: '登录状态已过期',
          subtitle: '请重新登录后再查看作品资料。',
          actionLabel: '返回列表',
          onAction: () => Navigator.of(context).maybePop(),
        ),
      );
    }

    if (_status == _ShelfViewStatus.forbidden) {
      return SingleChildScrollView(
        padding: const EdgeInsets.only(bottom: AveraTokens.bottomSafe),
        child: AveraEmptyState(
          icon: Icons.no_accounts_outlined,
          title: '无权查看该作品资料',
          subtitle: '当前账号暂无访问关注查缺的权限。',
          actionLabel: '返回列表',
          onAction: () => Navigator.of(context).maybePop(),
        ),
      );
    }

    final item = _item;
    if (item == null) {
      return SingleChildScrollView(
        padding: EdgeInsets.only(bottom: AveraTokens.bottomSafe),
        child: AveraEmptyState(
          icon: Icons.info_outline_rounded,
          title: '这部作品已不在关注查缺中',
          actionLabel: '返回列表',
          onAction: () => Navigator.of(context).maybePop(),
        ),
      );
    }

    final coverUrl = _resolveSignedImageUrl(app.api, item.cover);
    final resolvedStills =
        item.stills
            .map((s) => _resolveSignedImageUrl(app.api, s))
            .where((s) => s.isNotEmpty)
            .toList();
    final runtime = _formatRuntimeSec(item.runtimeSec);
    final metaRows = <(String, String)>[
      if (item.releaseDate.isNotEmpty) ('发行日期', item.releaseDate),
      if (runtime.isNotEmpty) ('片长', runtime),
      if (item.studio.isNotEmpty) ('制作商', item.studio),
      if (item.publisher.isNotEmpty) ('发行商', item.publisher),
      if (item.series.isNotEmpty) ('系列', item.series),
      if (item.director.isNotEmpty) ('导演', item.director),
      if (item.sources.isNotEmpty) ('来源', item.sources.join(' · ')),
    ];
    final hasAnyDetails =
        coverUrl.isNotEmpty ||
        item.title.isNotEmpty ||
        item.plot.isNotEmpty ||
        metaRows.isNotEmpty ||
        item.actors.isNotEmpty ||
        item.tags.isNotEmpty ||
        item.matches.isNotEmpty ||
        resolvedStills.isNotEmpty;
    final canAdminRefresh =
        app.isAdmin &&
        !_loadingDetail &&
        !_isDemoOrGuest(app) &&
        item.number.isNotEmpty;
    final textScale = MediaQuery.textScalerOf(context).scale(1.0);

    Widget statusBadge(String text, {bool highlight = false}) => Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: highlight ? pal.accent.withValues(alpha: 0.22) : pal.cardHi,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(
          color:
              highlight ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
          width: 0.7,
        ),
      ),
      child: Text(
        text,
        style: TextStyle(
          fontSize: 11,
          fontWeight: FontWeight.w600,
          color: highlight ? pal.ink : AveraTokens.textDim,
        ),
      ),
    );

    return ListView(
      padding: const EdgeInsets.fromLTRB(
        AveraTokens.pagePad,
        4,
        AveraTokens.pagePad,
        AveraTokens.bottomSafe,
      ),
      children: [
        if (_detailNotice.isNotEmpty)
          _buildStatusBox(
            pal: pal,
            message: _detailNotice,
            isError: true,
            actionLabel: _detailCanRetry ? '重试' : null,
            onAction: _detailCanRetry ? _loadDetail : null,
          ),
        if (coverUrl.isNotEmpty) ...[
          ClipRRect(
            borderRadius: BorderRadius.circular(16),
            child: AspectRatio(
              aspectRatio: 16 / 10,
              child: AveraCachedImage(url: coverUrl, fit: BoxFit.cover),
            ),
          ),
          const SizedBox(height: 14),
        ],
        Wrap(
          spacing: 6,
          runSpacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            if (item.number.isNotEmpty)
              Text(
                item.number,
                style: TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.bold,
                  color: pal.ink,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
            if (item.owned) statusBadge('已有片源（含离线）', highlight: true),
            if (item.wanted) statusBadge('想看'),
            if (item.folded) statusBadge('合集'),
          ],
        ),
        if (item.title.isNotEmpty) ...[
          const SizedBox(height: 8),
          Text(
            item.title,
            style: const TextStyle(
              fontSize: 17,
              fontWeight: FontWeight.bold,
              color: AveraTokens.textPrimary,
              height: 1.38,
            ),
          ),
        ],
        if (item.originalTitle.isNotEmpty &&
            item.originalTitle != item.title) ...[
          const SizedBox(height: 5),
          Text(
            item.originalTitle,
            style: const TextStyle(
              fontSize: 12.5,
              color: AveraTokens.textDim,
              height: 1.4,
            ),
          ),
        ],
        const SizedBox(height: 14),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            if (item.hasLibraryEntry)
              GlassPrimaryButton(
                label: '查看片库详情',
                icon: Icons.open_in_new_rounded,
                height: 40,
                onTap: () => _openLibraryDetail(item),
              ),
            if (item.number.isNotEmpty)
              GlassCapsule(
                label: '复制番号',
                icon: Icons.copy_rounded,
                fontSize: 12.5,
                padH: 12,
                padV: 8,
                onTap: () => _copyNumber(item.number),
              ),
            if (canAdminRefresh)
              GlassCapsule(
                label: _refreshing ? '补全中…' : '补全资料',
                icon: Icons.manage_search_rounded,
                active: !_refreshing,
                dim: _refreshing,
                fontSize: 12.5,
                padH: 12,
                padV: 8,
                onTap: _refreshing ? null : _confirmAndRefresh,
              ),
          ],
        ),
        if (_refreshNotice.isNotEmpty)
          _buildStatusBox(
            pal: pal,
            message: _refreshNotice,
            isError: _refreshIsError,
            actionLabel: _refreshIsError && canAdminRefresh ? '重试' : null,
            onAction:
                _refreshIsError && canAdminRefresh ? _confirmAndRefresh : null,
          ),
        if (metaRows.isNotEmpty) ...[
          const SizedBox(height: 16),
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: AveraTokens.stroke, width: 0.75),
            ),
            child: LayoutBuilder(
              builder: (_, constraints) {
                final stacked = constraints.maxWidth < 300 || textScale >= 1.4;
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    for (var i = 0; i < metaRows.length; i++) ...[
                      if (i > 0)
                        const Divider(color: AveraTokens.stroke, height: 14),
                      if (stacked)
                        Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              metaRows[i].$1,
                              style: const TextStyle(
                                fontSize: 11.5,
                                color: AveraTokens.textFaint,
                              ),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              metaRows[i].$2,
                              style: const TextStyle(
                                fontSize: 13,
                                color: AveraTokens.textPrimary,
                                height: 1.35,
                              ),
                            ),
                          ],
                        )
                      else
                        Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            SizedBox(
                              width: 72,
                              child: Text(
                                metaRows[i].$1,
                                style: const TextStyle(
                                  fontSize: 12,
                                  color: AveraTokens.textFaint,
                                ),
                              ),
                            ),
                            const SizedBox(width: 8),
                            Expanded(
                              child: Text(
                                metaRows[i].$2,
                                style: const TextStyle(
                                  fontSize: 12.5,
                                  color: AveraTokens.textPrimary,
                                  height: 1.35,
                                ),
                              ),
                            ),
                          ],
                        ),
                    ],
                  ],
                );
              },
            ),
          ),
        ],
        if (item.actors.isNotEmpty) ...[
          const SizedBox(height: 16),
          SectionHead(title: '演员', count: '${item.actors.length} 位'),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final actor in item.actors)
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 6,
                  ),
                  decoration: BoxDecoration(
                    color: pal.card,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AveraTokens.stroke, width: 0.75),
                  ),
                  child: Text(
                    actor,
                    style: const TextStyle(
                      fontSize: 12.5,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                ),
            ],
          ),
        ],
        if (item.matches.isNotEmpty) ...[
          const SizedBox(height: 16),
          SectionHead(title: '追更命中', count: '${item.matches.length} 项'),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final match in item.matches)
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 6,
                  ),
                  decoration: BoxDecoration(
                    color: pal.cardHi,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(
                      color: pal.ink.withValues(alpha: 0.3),
                      width: 0.75,
                    ),
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(Icons.radar_rounded, size: 13, color: pal.ink),
                      const SizedBox(width: 5),
                      Flexible(
                        child: Text(
                          match.displayText,
                          style: const TextStyle(
                            fontSize: 12,
                            color: AveraTokens.textDim,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
            ],
          ),
        ],
        if (item.plot.isNotEmpty) ...[
          const SizedBox(height: 16),
          const SectionHead(title: '剧情简介'),
          const SizedBox(height: 8),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: AveraTokens.stroke, width: 0.75),
            ),
            child: Text(
              item.plot,
              style: const TextStyle(
                fontSize: 13,
                color: AveraTokens.textPrimary,
                height: 1.55,
              ),
            ),
          ),
        ],
        if (item.tags.isNotEmpty) ...[
          const SizedBox(height: 16),
          SectionHead(title: '标签', count: '${item.tags.length} 个'),
          const SizedBox(height: 8),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (final tag in item.tags)
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 9,
                    vertical: 5,
                  ),
                  decoration: BoxDecoration(
                    color: pal.card,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: AveraTokens.stroke, width: 0.75),
                  ),
                  child: Text(
                    tag,
                    style: const TextStyle(
                      fontSize: 12,
                      color: AveraTokens.textDim,
                    ),
                  ),
                ),
            ],
          ),
        ],
        if (resolvedStills.isNotEmpty) ...[
          const SizedBox(height: 16),
          SectionHead(title: '剧照', count: '${resolvedStills.length} 张'),
          const SizedBox(height: 8),
          LayoutBuilder(
            builder: (_, constraints) {
              final cols = constraints.maxWidth < 340 ? 2 : 3;
              return GridView.builder(
                shrinkWrap: true,
                physics: const NeverScrollableScrollPhysics(),
                itemCount: resolvedStills.length,
                gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                  crossAxisCount: cols,
                  crossAxisSpacing: 8,
                  mainAxisSpacing: 8,
                  childAspectRatio: 1.48,
                ),
                itemBuilder: (_, i) {
                  final url = resolvedStills[i];
                  return GestureDetector(
                    onTap: () => _openStillPreview(url),
                    child: AveraCachedImage(
                      url: url,
                      fit: BoxFit.cover,
                      borderRadius: BorderRadius.circular(10),
                    ),
                  );
                },
              );
            },
          ),
        ],
        if (!hasAnyDetails && _detailLoaded && !_loadingDetail) ...[
          const SizedBox(height: 20),
          Text(
            canAdminRefresh ? '暂无更多作品资料，可点击上方“补全资料”按番号查询已配置资料站。' : '暂无更多作品资料。',
            style: const TextStyle(
              fontSize: 12.5,
              color: AveraTokens.textDim,
              height: 1.45,
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildStatusBox({
    required AveraPalette pal,
    required String message,
    required bool isError,
    String? actionLabel,
    VoidCallback? onAction,
  }) {
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color:
              isError
                  ? AveraTokens.danger.withValues(alpha: 0.45)
                  : pal.ink.withValues(alpha: 0.35),
          width: 0.75,
        ),
      ),
      child: Wrap(
        spacing: 8,
        runSpacing: 8,
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(
            message,
            style: TextStyle(
              fontSize: 12,
              color: isError ? AveraTokens.textPrimary : AveraTokens.textDim,
              height: 1.4,
            ),
          ),
          if (actionLabel != null && onAction != null)
            GlassCapsule(
              label: actionLabel,
              active: true,
              fontSize: 11,
              padH: 10,
              padV: 5,
              onTap: onAction,
            ),
        ],
      ),
    );
  }
}
