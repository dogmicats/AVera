import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/candidate_lists.dart';
import '../widgets/contrast_flip_card.dart';
import '../widgets/glass_kit.dart';
import '../widgets/plot_wall.dart';
import '../widgets/poster_card.dart';
import '../widgets/radar_shelf.dart';
import '../widgets/download_center.dart';
import '../widgets/stills_wall.dart';
import '../widgets/visual_gallery.dart';
import '../widgets/stored_links.dart';
import '../widgets/transfer_tray.dart';
import 'detail_page.dart';
import 'library_page.dart';

part 'work_selection.dart';

/// Top-Level Tab #4: Discovery Hub (发现)
///
/// Covers all parity sections:
/// - 3D Smart Search (三维搜片: parsed drop_chips + Films with chapter jump + Stills wall)
/// - AI Plot Tags Wall (AI 剧情桥段墙)
/// - Visual Channels Gallery (视觉频道画廊 + custom channel)
/// - Contrast 3D Flip Card Blindbox (反差盲盒)
/// - Facets Directory (分类: 标签 / 系列 / 导演 / 片商)
/// - Multi-Source Subscription Pool + Swipe Triage + Actor Radar + Magnet/ED2K Copy
enum _SearchMode { none, keyword, local, ai }

class DiscoverPage extends StatefulWidget {
  const DiscoverPage({
    super.key,
    this.initialTab = 0,
    this.initialPoolState = '',
    this.standaloneSelection = false,
    this.focusSources = false,
  });
  final int initialTab;
  final String initialPoolState;
  final bool standaloneSelection;
  final bool focusSources;

  @override
  State<DiscoverPage> createState() => _DiscoverPageState();
}

class _DiscoverPageState extends State<DiscoverPage> with WidgetsBindingObserver {
  late int _seg; // 0:3D搜 1:桥段墙 2:视觉频道 3:反差盲盒 4:分类 5:新收录与挑选

  // 3D Search state
  final _searchCtrl = TextEditingController();
  final _searchFocus = FocusNode();
  bool _searching = false;
  int _searchSeq = 0, _capsSeq = 0, _searchTotal = 0;
  bool _searched = false, _anyWord = false, _aiUsed = false;
  bool _aiAvailable = false, _aiArmed = false;
  _SearchMode _resultMode = _SearchMode.none;
  String _submittedQuery = '', _lastInputText = '', _inFlightKey = '';
  String _searchNotice = '';
  List<Map<String, dynamic>> _parsedChips = const [];
  final Set<String> _droppedChips = <String>{};
  List<MediaItem> _searchFilms = const [];
  List<Map<String, dynamic>> _searchStills = const [];

  // Visual Channels
  List<Map<String, dynamic>> _channels = const [];
  String _selectedChannel = '';
  List<Map<String, dynamic>> _channelResults = const [];

  // Contrast Blindbox
  List<ContrastPair> _blindbox = const [];

  // Facets
  String _facetKind = 'tag';
  List<FacetItem> _facets = const [];
  int _facetSeq = 0;
  bool _facetLoading = false;
  bool _facetHidden = false;
  String _facetError = '';
  String _loadedScopeKey = '';

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.api.hasAuth ? 1 : 0}|${app.displayName}|${app.api.sessionKey}|${app.role}';

  // Work Selection + Radar
  String _poolChannel = '';
  String _selectedSourceLabel = '';
  String _selectedSourceFromServer = '';
  final _poolSearch = TextEditingController();
  String _poolQuery = '';
  int _poolOffset = 0;
  int _poolTotal = 0;
  int _poolSerial = 0;
  int _poolSaveSeq = 0;
  bool _poolSaving = false;
  bool _appBackgrounded = false;
  bool _reviewAutoEnabled = false;
  bool _pendingFocusSources = false;
  Timer? _reviewPollTimer;
  int _reviewPollSeq = 0;
  int? _activeDetailItemId;
  void Function(_SelectionCardData updated)? _onActiveDetailUpdated;
  int? _lastSwipeAutoItemId;
  _PoolCounts _poolCounts = const _PoolCounts();
  _PoolSummary _poolSummary = const _PoolSummary();
  final Set<int> _autoCheckedIds = <int>{};
  final Set<int> _reviewBusyIds = <int>{};
  final Set<int> _resourceFetchingIds = <int>{};
  final Map<int, List<({String uri, String label, String sizeText})>> _resourceCache =
      <int, List<({String uri, String label, String sizeText})>>{};
  DownloadChoices? _downloadChoices;
  bool _downloadChoicesAttempted = false;
  bool _downloadChoicesLoading = false;
  bool _downloadChoicesFailed = false;
  Future<DownloadChoices?>? _downloadChoicesFuture;
  int _downloadChoicesSeq = 0;
  List<Map<String, dynamic>> _poolTools = const [];
  String _poolState = '';
  bool _swipeMode = false;
  bool _batchMode = false;
  final Set<int> _selectedPoolIds = <int>{};
  List<PoolChannelInfo> _poolChannels = const [];
  List<Map<String, dynamic>> _poolItems = const [];
  List<Map<String, dynamic>> _radarFollows = const [];
  bool _radarLoaded = false, _radarUnavailable = false;
  int _radarLimit = 3;

  void _updateSelectionState(VoidCallback fn) {
    if (mounted) setState(fn);
  }

  void _stopReviewPoll() {
    _reviewPollSeq++;
    _reviewPollTimer?.cancel();
    _reviewPollTimer = null;
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _seg = (widget.standaloneSelection || widget.focusSources) ? 5 : widget.initialTab.clamp(0, 5);
    _poolState = widget.initialPoolState.isNotEmpty
        ? widget.initialPoolState
        : (_seg == 5 ? 'review' : '');
    _pendingFocusSources = widget.focusSources;
    WidgetsBinding.instance.addPostFrameCallback((_) => _loadCurrentSegment());
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final hidden = state != AppLifecycleState.resumed;
    if (hidden == _appBackgrounded) return;
    if (hidden) {
      _stopReviewPoll();
      _resourceCache.clear();
    }
    if (mounted) {
      setState(() => _appBackgrounded = hidden);
    } else {
      _appBackgrounded = hidden;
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
      _poolSerial++;
      _poolSaveSeq++;
      _poolSaving = false;
      _downloadChoicesSeq++;
      _downloadChoices = null;
      _downloadChoicesAttempted = false;
      _downloadChoicesLoading = false;
      _downloadChoicesFailed = false;
      _downloadChoicesFuture = null;
      _poolSearch.clear();
      _poolOffset = _poolTotal = 0;
      _poolQuery = _poolChannel = '';
      _selectedSourceLabel = _selectedSourceFromServer = '';
      _poolState = widget.initialPoolState.isNotEmpty
          ? widget.initialPoolState
          : (_seg == 5 ? 'review' : '');
      _poolCounts = const _PoolCounts();
      _poolSummary = const _PoolSummary();
      _reviewAutoEnabled = false;
      _pendingFocusSources = false;
      _stopReviewPoll();
      _activeDetailItemId = null;
      _onActiveDetailUpdated = null;
      _lastSwipeAutoItemId = null;
      _autoCheckedIds.clear();
      _reviewBusyIds.clear();
      _resourceFetchingIds.clear();
      _resourceCache.clear();
      _poolItems = _poolTools = _radarFollows = const [];
      _radarLoaded = _radarUnavailable = false;
      _radarLimit = 3;
      _poolChannels = const [];
      _selectedPoolIds.clear();
      if (mounted) ScaffoldMessenger.maybeOf(context)?.hideCurrentSnackBar();
      _resetSearch();
      ++_capsSeq;
      _aiAvailable = false;
      _aiArmed = false;
      _lastInputText = '';
      _searchCtrl.clear();
      _facetSeq++;
      _facets = const [];
      _facetLoading = false;
      _facetHidden = false;
      _facetError = '';
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _loadCurrentSegment();
        });
      }
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _stopReviewPoll();
    _activeDetailItemId = null;
    _onActiveDetailUpdated = null;
    ++_searchSeq;
    ++_capsSeq;
    _facetSeq++;
    _poolSerial++;
    _poolSaveSeq++;
    _downloadChoicesSeq++;
    _resourceCache.clear();
    _poolSearch.dispose();
    _searchFocus.dispose();
    _searchCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadCurrentSegment() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    switch (_seg) {
      case 0:
        final capsSeq = ++_capsSeq;
        final scope = _scopeKey(app);
        _loadedScopeKey = scope;
        final caps = await app.api.getJson('/api/v1/experience/capabilities')
            .catchError((_) => <String, dynamic>{});
        if (!mounted) return;
        final curApp = AveraAppScope.of(context);
        if (capsSeq != _capsSeq || scope != _scopeKey(curApp) || !curApp.isLoggedIn) return;
        final avail = caps['search'] == true;
        setState(() {
          _aiAvailable = avail;
          if (!avail) _aiArmed = false;
        });
        break;
      case 1:
        break;
      case 2:
        await _loadVisualChannels();
        break;
      case 3:
        final pairs = await app.api.getContrastBlindbox(limit: 16).catchError((_) => <ContrastPair>[]);
        if (mounted) setState(() => _blindbox = pairs);
        break;
      case 4:
        await _loadFacets();
        break;
      case 5:
        await _loadPoolAndRadar();
        break;
    }
  }

  void _resetSearch() {
    ++_searchSeq;
    _inFlightKey = '';
    _submittedQuery = '';
    _resultMode = _SearchMode.none;
    _searchFilms = const [];
    _searchStills = const [];
    _parsedChips = const [];
    _droppedChips.clear();
    _searchNotice = '';
    _searchTotal = 0;
    _searched = _searching = _anyWord = _aiUsed = false;
  }

  void _onSearchChanged(String value) {
    if (value == _lastInputText) return;
    _lastInputText = value;
    setState(_resetSearch);
  }

  void _toggleAiArmed() {
    if (!_aiAvailable) return;
    setState(() => _aiArmed = !_aiArmed);
  }

  void _triggerLocalSmartSearch() {
    if (_searching) return;
    final q = _searchCtrl.text.trim();
    if (q.isEmpty) {
      _searchFocus.requestFocus();
      setState(() => _searchNotice = '请先输入想看的条件或画面，例如“2023 年后有中字的，不要合集”。');
      return;
    }
    _search(mode: _SearchMode.local);
  }

  bool get _canRetryWithAi =>
      _aiAvailable &&
      _searched &&
      !_searching &&
      _resultMode == _SearchMode.keyword &&
      !_anyWord &&
      _searchTotal >= 0 &&
      _searchTotal <= 3;

  Future<void> _search({
    _SearchMode? mode,
    bool any = false,
    bool more = false,
    String? drop,
  }) async {
    final app = AveraAppScope.of(context);
    final useSubmitted = (more || drop != null || any || mode == _SearchMode.ai) &&
        _searched &&
        _submittedQuery.isNotEmpty;
    final q = useSubmitted ? _submittedQuery : _searchCtrl.text.trim();
    if (q.isEmpty) return;

    final resolvedMode = mode ??
        (_aiAvailable && _aiArmed ? _SearchMode.ai : _SearchMode.keyword);
    if (resolvedMode == _SearchMode.ai && !_aiAvailable) return;
    if (more && _resultMode != _SearchMode.keyword) return;
    if (drop != null && (drop.isEmpty || _droppedChips.contains(drop))) return;

    final nextDrops = drop == null ? <String>{} : {..._droppedChips, drop};
    final dropKey = (nextDrops.toList()..sort()).join(',');
    final reqKey =
        '${resolvedMode.name}|$any|$more|${more ? _searchFilms.length : 0}|$q|$dropKey';
    if (_searching && _inFlightKey == reqKey) return;

    final seq = ++_searchSeq;
    final scope = _scopeKey(app);
    final preserveOnError = _searched && _submittedQuery == q;
    _inFlightKey = reqKey;

    setState(() {
      _searchNotice = '';
      _searching = true;
    });
    try {
      if (resolvedMode == _SearchMode.keyword) {
        final page = await app.api.listCatalogItems({
          'q': q,
          'qmode': any ? 'or' : 'and',
          'limit': '36',
          'offset': more ? '${_searchFilms.length}' : '0',
        });
        if (!mounted) return;
        final curApp = AveraAppScope.of(context);
        if (seq != _searchSeq || scope != _scopeKey(curApp)) return;
        _searchFilms = more ? [..._searchFilms, ...page.items] : page.items;
        _searchStills = const [];
        _parsedChips = const [];
        _droppedChips.clear();
        _searchTotal = page.total;
        _anyWord = any;
        _aiUsed = false;
        _resultMode = _SearchMode.keyword;
        _submittedQuery = q;
        _searched = true;
      } else {
        final interpret = resolvedMode == _SearchMode.ai && drop == null;
        final res = await app.api.smartSearch(
          q,
          dropChips: nextDrops.toList(),
          interpret: interpret,
        );
        if (!mounted) return;
        final curApp = AveraAppScope.of(context);
        if (seq != _searchSeq || scope != _scopeKey(curApp)) return;
        List<Map<String, dynamic>> readList(String key) =>
            ((res[key] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
        _parsedChips = readList('parsed_chips');
        _droppedChips
          ..clear()
          ..addAll(nextDrops);
        _searchFilms = readList('films').map(MediaItem.fromJson).toList();
        _searchStills = readList('stills');
        _searchTotal = (res['total'] as num?)?.toInt() ?? _searchFilms.length;
        _searchNotice = res['notice']?.toString() ?? '';
        final parsed = res['parsed'];
        _aiUsed = parsed is Map && parsed['llm_decomposed'] == true;
        _anyWord = false;
        _resultMode = _aiUsed ? _SearchMode.ai : _SearchMode.local;
        _submittedQuery = q;
        _searched = true;
      }
    } catch (_) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (seq != _searchSeq || scope != _scopeKey(curApp)) return;
      _searchNotice = preserveOnError
          ? (resolvedMode == _SearchMode.ai
              ? 'AI 再搜失败，已保留原结果，请稍后再试。'
              : '这次没能查完，已保留原结果，请检查连接后再试。')
          : '这次没能查完，请检查连接后再试。';
    } finally {
      if (mounted) {
        final curApp = AveraAppScope.of(context);
        if (seq == _searchSeq && scope == _scopeKey(curApp)) {
          setState(() {
            _searching = false;
            _inFlightKey = '';
          });
        }
      }
    }
  }

  Future<void> _loadVisualChannels() async {
    final app = AveraAppScope.of(context);
    try {
      final res = await app.api.getJson('/api/v1/ai/visual-channels');
      final list = ((res['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
      if (!mounted) return;
      setState(() => _channels = list);
      if (list.isNotEmpty && _selectedChannel.isEmpty) {
        _queryChannel('${list.first['name'] ?? ''}');
      }
    } catch (_) {}
  }

  Future<void> _queryChannel(String name) async {
    final app = AveraAppScope.of(context);
    setState(() => _selectedChannel = name);
    try {
      final res = await app.api.getJson('/api/v1/ai/visual-channels/query', query: {'q': name, 'limit': '24'});
      if (mounted) {
        setState(() {
          _channelResults = ((res['items'] as List?) ?? const [])
              .whereType<Map<String, dynamic>>()
              .toList();
        });
      }
    } catch (_) {}
  }

  Future<void> _loadFacets() async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    _loadedScopeKey = reqScope;
    final reqKind = _facetKind;
    final reqSeq = ++_facetSeq;

    if (!app.isLoggedIn || (reqKind == 'user_tag' && !app.api.hasAuth)) {
      if (mounted) {
        setState(() {
          _facets = const [];
          _facetLoading = false;
          _facetHidden = reqKind == 'user_tag';
          _facetError = '';
        });
      }
      return;
    }

    if (mounted) {
      setState(() {
        _facetLoading = true;
        _facetHidden = false;
        _facetError = '';
      });
    }

    try {
      final res = await app.api.getJson('/api/v1/facets/$reqKind', query: {'limit': '48'});
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (reqSeq != _facetSeq ||
          _facetKind != reqKind ||
          _scopeKey(curApp) != reqScope ||
          !curApp.isLoggedIn) {
        return;
      }
      final raw = ((res['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
      final parsed = <FacetItem>[];
      final seenIds = <int>{};
      for (final m in raw) {
        final item = FacetItem.fromJson(m, fallbackKind: reqKind);
        if (reqKind == 'user_tag') {
          if (item.id <= 0 || item.name.trim().isEmpty || !seenIds.add(item.id)) {
            continue;
          }
        }
        parsed.add(item);
      }
      setState(() {
        _facets = parsed;
        _facetLoading = false;
        _facetHidden = false;
        _facetError = '';
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (reqSeq != _facetSeq ||
          _facetKind != reqKind ||
          _scopeKey(curApp) != reqScope) {
        return;
      }
      if (reqKind == 'user_tag' &&
          (e.statusCode == 401 || e.statusCode == 403 || e.statusCode == 404)) {
        setState(() {
          _facets = const [];
          _facetLoading = false;
          _facetHidden = true;
          _facetError = '';
        });
        return;
      }
      setState(() {
        _facets = const [];
        _facetLoading = false;
        _facetHidden = false;
        _facetError = '加载失败，请稍后重试';
      });
    } catch (_) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (reqSeq != _facetSeq ||
          _facetKind != reqKind ||
          _scopeKey(curApp) != reqScope) {
        return;
      }
      setState(() {
        _facets = const [];
        _facetLoading = false;
        _facetHidden = false;
        _facetError = '请检查网络连接后重试';
      });
    }
  }

  void _openUserTagLibrary(FacetItem facet) {
    if (facet.id <= 0) return;
    Navigator.of(context)
        .push(
          MaterialPageRoute(
            builder: (_) => LibraryPage(
              userTagId: facet.id,
              userTagName: facet.name,
            ),
          ),
        )
        .then((_) {
      if (mounted && _seg == 4 && _facetKind == 'user_tag') {
        _loadFacets();
      }
    });
  }

  Map<String, dynamic>? _parseRadarItem(dynamic raw, {bool legacy = false}) {
    if (raw is String) {
      final val = raw.trim();
      return val.isEmpty ? null : {'kind': 'actor', 'target_value': val};
    }
    if (raw is! Map) return null;
    final val = ['target_value', 'actor_key', 'name']
        .map((k) => '${raw[k] ?? ''}'.trim())
        .firstWhere((s) => s.isNotEmpty, orElse: () => '');
    if (val.isEmpty) return null;
    final rk = '${raw['kind'] ?? ''}'.trim().toLowerCase();
    return {
      'id': int.tryParse('${raw['id']}') ?? 0,
      'kind': rk.isNotEmpty ? rk : (legacy ? 'actor' : ''),
      'target_value': val,
      'mode': '${raw['mode'] ?? ''}'.trim().toLowerCase(),
      'last_status': '${raw['last_status'] ?? ''}'.trim().toLowerCase(),
      'last_fetched': int.tryParse('${raw['last_fetched']}') ?? 0,
      'last_added': int.tryParse('${raw['last_added']}') ?? 0,
      'last_attempt': raw['last_attempt'],
      'last_sync': raw['last_sync'],
    };
  }

  Future<({List<Map<String, dynamic>> items, bool unavailable})> _fetchRadarFollows(AveraAppState app) async {
    const fail = (items: <Map<String, dynamic>>[], unavailable: true);
    try {
      final raw = (await app.api.getJson('/api/v1/radar/subscriptions'))['items'];
      return raw is List ? (items: raw.map((x) => _parseRadarItem(x)).whereType<Map<String, dynamic>>().toList(), unavailable: false) : fail;
    } on ApiException catch (e) {
      if (e.statusCode != 404 && e.statusCode != 405 && e.statusCode != 501) return fail;
      try {
        final legacyRes = await app.api.getJson('/api/v1/radar');
        final raw = legacyRes['follows'];
        return raw is List
            ? (items: raw.map((x) => _parseRadarItem(x, legacy: true)).whereType<Map<String, dynamic>>().toList(), unavailable: false)
            : fail;
      } catch (_) {
        return fail;
      }
    } catch (_) {
      return fail;
    }
  }

  void _applyRadarState(({List<Map<String, dynamic>> items, bool unavailable}) radarRes) {
    _radarFollows = radarRes.items;
    _radarLoaded = true;
    _radarUnavailable = radarRes.unavailable;
    if (_radarFollows.length <= 3) _radarLimit = 3;
  }

  Future<DownloadChoices?> _loadDownloadChoices(
    AveraAppState app, {
    bool force = false,
    bool clearOnFail = false,
  }) {
    if (!app.isLoggedIn || !app.api.hasAuth) return Future<DownloadChoices?>.value(null);
    if (!force && _downloadChoicesAttempted) {
      return _downloadChoicesFuture ?? Future<DownloadChoices?>.value(_downloadChoices);
    }
    _downloadChoicesAttempted = true;
    final seq = ++_downloadChoicesSeq;
    final owner = _scopeKey(app);
    if (mounted) {
      setState(() {
        _downloadChoicesLoading = true;
        _downloadChoicesFailed = false;
      });
    } else {
      _downloadChoicesLoading = true;
      _downloadChoicesFailed = false;
    }
    final future = () async {
      try {
        final choices = await app.api.getDownloadChoices();
        if (!mounted) return null;
        final curApp = AveraAppScope.of(context);
        if (seq != _downloadChoicesSeq ||
            owner != _scopeKey(curApp) ||
            !curApp.isLoggedIn ||
            !curApp.api.hasAuth) {
          return null;
        }
        setState(() {
          _downloadChoices = choices;
          _downloadChoicesLoading = false;
          _downloadChoicesFailed = false;
        });
        return choices;
      } catch (_) {
        if (!mounted) return null;
        final curApp = AveraAppScope.of(context);
        if (seq != _downloadChoicesSeq ||
            owner != _scopeKey(curApp) ||
            !curApp.isLoggedIn ||
            !curApp.api.hasAuth) {
          return null;
        }
        setState(() {
          if (clearOnFail) _downloadChoices = null;
          _downloadChoicesLoading = false;
          _downloadChoicesFailed = _downloadChoices == null;
        });
        return _downloadChoices;
      } finally {
        if (seq == _downloadChoicesSeq) {
          _downloadChoicesFuture = null;
        }
      }
    }();
    _downloadChoicesFuture = future;
    return future;
  }

  Future<void> _loadPoolAndRadar() async {
    final app = AveraAppScope.of(context);
    final serial = ++_poolSerial;
    final owner = _scopeKey(app);
    if (!app.isLoggedIn || !app.api.hasAuth || app.role.trim().toLowerCase() == 'demo') {
      if (mounted) {
        setState(() {
          _poolItems = const [];
          _poolTotal = 0;
          _poolCounts = const _PoolCounts();
          _poolSummary = const _PoolSummary();
          _reviewAutoEnabled = false;
          _selectedSourceLabel = '';
          _selectedSourceFromServer = '';
          _radarFollows = const [];
          _radarLoaded = _radarUnavailable = false;
          _radarLimit = 3;
          _selectedPoolIds.clear();
          _resourceCache.clear();
        });
      }
      return;
    }
    _loadDownloadChoices(app);
    final radarFuture = _fetchRadarFollows(app);
    try {
      final results = await Future.wait([
        app.api.listPoolChannels().catchError((_) => <PoolChannelInfo>[]),
        app.api.getJson('/api/v1/pool/items', query: {
          if (_poolChannel.isNotEmpty) 'source_channel': _poolChannel,
          if (_poolState.isNotEmpty) 'state': _poolState,
          'limit': '36',
          'offset': '$_poolOffset',
          if (_poolQuery.isNotEmpty) 'search': _poolQuery,
        }),
        radarFuture,
        app.api.getJson('/api/v1/pool/tools').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/pool/summary').catchError((_) => <String, dynamic>{}),
      ]);
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (serial != _poolSerial || owner != _scopeKey(curApp) || !curApp.isLoggedIn) return;
      final channels = results[0] as List<PoolChannelInfo>;
      final poolRes = results[1] as Map<String, dynamic>;
      final radarRes = results[2] as ({List<Map<String, dynamic>> items, bool unavailable});
      final items = ((poolRes['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
      final total = (poolRes['total'] as num?)?.toInt() ?? items.length;
      if (_poolOffset > 0 && items.isEmpty && total <= _poolOffset) {
        _poolOffset = total > 0 ? ((total - 1) ~/ 36) * 36 : 0;
        await _loadPoolAndRadar();
        return;
      }
      final tools = results[3] as Map<String, dynamic>;
      final summaryRaw = results[4] as Map<String, dynamic>;
      final nextCounts = _PoolCounts.fromJson(poolRes['counts']);
      final nextSummary = summaryRaw.isNotEmpty ? _PoolSummary.fromJson(summaryRaw) : _poolSummary;
      final reviewSettings = poolRes['review_settings'];
      final reviewAutoEnabled = reviewSettings is Map && reviewSettings['enabled'] == true;
      final selectedSourceRaw = '${poolRes['selected_source'] ?? ''}'.trim();
      final selectedSourceFromServer =
          selectedSourceRaw.startsWith('@') ? '' : selectedSourceRaw;
      final validIds = items.map((e) => (e['id'] as num?)?.toInt() ?? -1).toSet();
      _resourceCache.removeWhere((id, _) => !validIds.contains(id));
      setState(() {
        _poolChannels = channels;
        _poolItems = items;
        _poolTotal = total;
        _poolCounts = nextCounts;
        _poolSummary = nextSummary;
        _reviewAutoEnabled = reviewAutoEnabled;
        _selectedSourceFromServer = _poolChannel.isEmpty ? '' : selectedSourceFromServer;
        _poolTools = ((tools['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
        _selectedPoolIds.removeWhere((id) => !validIds.contains(id));
        _applyRadarState(radarRes);
      });
      if (_pendingFocusSources) {
        _pendingFocusSources = false;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted && owner == _scopeKey(AveraAppScope.of(context))) {
            _openSourcesSheet();
          }
        });
      }
    } catch (_) {
      final radarRes = await radarFuture;
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (owner == _scopeKey(curApp) && serial == _poolSerial && curApp.isLoggedIn) {
        setState(() => _applyRadarState(radarRes));
        if (_seg == 5) _poolNote('新收录与挑选暂时加载失败，保留上一次结果');
      }
    }
  }

  String _targetLabel(Map? target, bool met) {
    if (target == null) return '等特定版本';
    final quality = target['min_resolution'] as num? ?? 0;
    final parts = [
      if (target['require_local'] == true) '本地',
      if (quality > 0) quality == 2160 ? '4K' : '${quality}p 以上',
      if (target['subtitled'] == true) '中字',
    ];
    return '${met ? "已找到" : "等"} ${parts.join(" · ")}';
  }

  void _poolNote(String text, {SnackBarAction? action}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(text), action: action));
  }

  Future<void> _waitForEdition(int id, Map? target) async {
    if (_poolSaving) return;
    final app = AveraAppScope.of(context);
    final owner = _scopeKey(app);
    var local = target?['require_local'] == true;
    var sub = target?['subtitled'] == true;
    var quality = target?['min_resolution'] as num? ?? 0;
    final choice = await showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (sheet) => StatefulBuilder(builder: (sheet, change) {
        return SingleChildScrollView(
          // Modal sheets leave the lower edge to the child on three-key navigation.
          padding: EdgeInsets.fromLTRB(20, 20, 20, 20 + MediaQuery.viewPaddingOf(sheet).bottom),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('等特定版本', style: Theme.of(sheet).textTheme.titleLarge),
            const Padding(padding: EdgeInsets.symmetric(vertical: 12), child: Text(
                '加入想看后，等同一份文件满足全部条件才算找到。只等本地会排除网盘和 STRM。这里不会发起下载。')),
            Wrap(spacing: 8, children: [
              FilterChip(label: const Text('只等本地'), selected: local, onSelected: (v) => change(() => local = v)),
              FilterChip(label: const Text('中文字幕'), selected: sub, onSelected: (v) => change(() => sub = v)),
            ]),
            Wrap(spacing: 8, children: [
              for (final q in [0, 720, 1080, 2160])
                ChoiceChip(label: Text(q == 0 ? '不限' : q == 2160 ? '4K' : '${q}p+'),
                  selected: quality == q, onSelected: (_) => change(() => quality = q)),
            ]),
            const SizedBox(height: 14),
            Wrap(spacing: 12, children: [
              FilledButton(onPressed: local || sub || quality > 0 ? () => Navigator.pop(sheet, 'save') : null,
                child: const Text('加入想看并等待')),
              if (target != null)
                TextButton(onPressed: () => Navigator.pop(sheet, 'clear'), child: const Text('改等任意版本')),
            ]),
          ]),
        );
      }),
    );
    if (!mounted || owner != _scopeKey(app) || choice == null || _poolSaving) return;
    _poolSaving = true;
    try {
      final response = await app.api.putJson('/api/v1/pool/items/$id/target', body: {
        'target': choice == 'clear' ? null : {'require_local': local, 'subtitled': sub, 'min_resolution': quality},
      });
      if (!mounted || owner != _scopeKey(app)) return;
      _poolNote(response['target_met'] == true ? '已找到符合条件的文件' : choice == 'clear' ? '继续等任意版本' : '已加入想看，等符合条件的文件入库');
      await _loadPoolAndRadar();
    } catch (_) {
      if (owner == _scopeKey(app)) _poolNote('没有保存等待条件，请刷新后再试');
    } finally {
      _poolSaving = false;
    }
  }

  static final _rawSchemeRe = RegExp(r'(https?|magnet|ed2k):', caseSensitive: false);

  List<({String uri, String label, String sizeText})> _candidateLinkEntries(Map<String, dynamic> item) {
    final seen = <String>{};
    final out = <({String uri, String label, String sizeText})>[];
    bool isValidUri(String s) {
      final lower = s.toLowerCase();
      return lower.startsWith('magnet:?') || lower.startsWith('ed2k://|file|');
    }

    void addEntry(String rawUri, {String label = '', String sizeText = ''}) {
      final uri = rawUri.trim();
      if (!isValidUri(uri) || !seen.add(uri)) return;
      out.add((uri: uri, label: label.trim(), sizeText: sizeText.trim()));
    }

    final rawLinks = item['links'];
    if (rawLinks is List) {
      for (final e in rawLinks) {
        if (e is Map) {
          addEntry(
            '${e['uri'] ?? ''}',
            label: '${e['label'] ?? ''}',
            sizeText: '${e['size_text'] ?? ''}',
          );
        } else if (e is String) {
          addEntry(e);
        }
      }
      if (out.isNotEmpty) return out;
    }
    final payload = item['payload'];
    if (payload is Map && payload['links'] is List) {
      for (final e in (payload['links'] as List)) {
        if (e is String) addEntry(e);
      }
    }
    return out;
  }

  bool _hasDownloadChoiceForLinks(List<({String uri, String label, String sizeText})> entries) {
    final choices = _downloadChoices;
    if (choices == null || entries.isEmpty) return false;
    if (choices.restricted) {
      final selection = choices.selection;
      if (selection == null) return false;
      return entries.any((e) => selection.ruleForUri(e.uri) != null);
    }
    if (choices.hasServices) return true;
    return entries.any((e) => choices.routeForUri(e.uri) != null);
  }

  String? _defaultDownloadSpec(DownloadChoices? choices, String uri) {
    if (choices == null) return null;
    if (choices.restricted) {
      final rule = choices.selectionRuleForUri(uri);
      return (rule != null && rule.available) ? 'selection' : null;
    }
    if (choices.routeForUri(uri) != null) return 'preferred';
    if (choices.services.length == 1) return 'service/${choices.services.first.id}';
    return null;
  }

  String _resourceName(String link, {String label = '', String sizeText = ''}) {
    final ed = link.toLowerCase().startsWith('ed2k:');
    var baseName = '';
    final cleanLabel = label.trim();
    if (cleanLabel.isNotEmpty && !_rawSchemeRe.hasMatch(cleanLabel)) {
      baseName = cleanLabel;
    }
    if (baseName.isEmpty) {
      try {
        final name = ed ? Uri.decodeComponent(link.split('|')[2]) : Uri.parse(link).queryParameters['dn'];
        if (name != null && name.isNotEmpty && !_rawSchemeRe.hasMatch(name)) {
          baseName = name;
        }
      } catch (_) {}
    }
    if (baseName.isEmpty) baseName = ed ? 'ED2K' : '磁力链接';
    if (baseName.length > 180) baseName = baseName.substring(0, 180);
    final cleanSize = sizeText.trim();
    if (cleanSize.isNotEmpty && !_rawSchemeRe.hasMatch(cleanSize)) {
      return '$baseName · $cleanSize';
    }
    return baseName;
  }

  Future<void> _deliver(
    int id,
    List<({String uri, String label, String sizeText})> entries, {
    bool retry = false,
  }) async {
    if (_poolSaving) return;
    final app = AveraAppScope.of(context);
    final owner = _scopeKey(app);
    bool sameOwner() {
      if (!mounted) return false;
      final cur = AveraAppScope.of(context);
      return cur.isLoggedIn && cur.api.hasAuth && owner == _scopeKey(cur);
    }

    String? uri;
    String? spec;
    var showMoreWays = false;
    var sheetClosed = false;
    final tools = _poolTools;
    var choices = _downloadChoices;
    var choicesLoading = _downloadChoicesLoading;
    var choicesFailed = _downloadChoicesFailed;
    StateSetter? activeSheetChange;
    final initialInFlight = !retry ? _downloadChoicesFuture : null;
    if (initialInFlight != null) {
      initialInFlight.whenComplete(() {
        if (sheetClosed || !sameOwner()) return;
        void sync() {
          choices = _downloadChoices;
          choicesLoading = _downloadChoicesLoading;
          choicesFailed = _downloadChoicesFailed;
          if (uri != null && (spec == null || !spec!.startsWith('tool:'))) {
            spec = _defaultDownloadSpec(choices, uri!);
          }
        }
        if (activeSheetChange != null) {
          activeSheetChange!(sync);
        } else {
          sync();
        }
      });
    }

    ({String? provider, bool useRoute, String? selectionRevision, String? legacyTool}) resolveSelection() {
      if (uri == null) {
        return (provider: null, useRoute: false, selectionRevision: null, legacyTool: null);
      }
      if (choices != null && choices!.restricted) {
        final selection = choices!.selection;
        final rule = selection?.ruleForUri(uri!);
        if (spec == 'selection' && selection != null && rule != null && rule.available) {
          return (
            provider: rule.provider,
            useRoute: false,
            selectionRevision: selection.revision,
            legacyTool: null,
          );
        }
      } else if (choices != null) {
        final route = choices!.routeForUri(uri!);
        if (spec == 'preferred' && route != null) {
          return (provider: route, useRoute: true, selectionRevision: null, legacyTool: null);
        }
        if (spec != null && spec!.startsWith('service/')) {
          final sid = spec!.substring('service/'.length);
          final match = choices!.serviceById(sid);
          if (match != null) {
            return (provider: match.id, useRoute: false, selectionRevision: null, legacyTool: null);
          }
        }
      }
      if (showMoreWays && spec != null && spec!.startsWith('tool:')) {
        final tid = spec!.substring('tool:'.length);
        if (tools.any((t) => '${t["plugin_id"]}:${t["id"]}' == tid)) {
          return (provider: null, useRoute: false, selectionRevision: null, legacyTool: tid);
        }
      }
      return (provider: null, useRoute: false, selectionRevision: null, legacyTool: null);
    }

    Future<void> reloadChoices(StateSetter change) async {
      if (choicesLoading || !sameOwner()) return;
      change(() {
        choicesLoading = true;
        choicesFailed = false;
      });
      final curApp = AveraAppScope.of(context);
      final next = await _loadDownloadChoices(curApp, force: true, clearOnFail: true);
      if (sheetClosed || !sameOwner()) return;
      change(() {
        choices = next;
        choicesLoading = false;
        choicesFailed = next == null;
        if (spec == null || !spec!.startsWith('tool:')) {
          spec = uri == null ? null : _defaultDownloadSpec(choices, uri!);
        }
      });
    }

    final confirmed = await showModalBottomSheet<bool>(
      context: context,
      useSafeArea: true,
      isScrollControlled: true,
      builder: (sheet) => StatefulBuilder(builder: (sheet, change) {
        activeSheetChange = change;
        final sheetApp = AveraAppScope.of(sheet);
        if (!mounted ||
            !sheetApp.isLoggedIn ||
            !sheetApp.api.hasAuth ||
            owner != _scopeKey(sheetApp)) {
          return Padding(
            padding: EdgeInsets.fromLTRB(20, 20, 20, 20 + MediaQuery.viewPaddingOf(sheet).bottom),
            child: TextButton(
              onPressed: () => Navigator.pop(sheet, false),
              child: const Text('账号已切换，返回订阅池'),
            ),
          );
        }
        final isRestricted = choices?.restricted == true;
        final selection = isRestricted ? choices?.selection : null;
        final selectionRule = (isRestricted && uri != null) ? selection?.ruleForUri(uri!) : null;
        final route = (!isRestricted && uri != null) ? choices?.routeForUri(uri!) : null;
        final assigned = (!isRestricted && route != null) ? choices?.serviceById(route) : null;
        final hasAnyRoute = choices != null && !isRestricted && choices!.routes.isNotEmpty;
        final services = (!isRestricted
                ? (choices?.services ?? const <DownloadServiceChoice>[])
                : const <DownloadServiceChoice>[])
            .where((s) => s.id != route)
            .toList(growable: false);
        final resolved = resolveSelection();
        final isService = resolved.provider != null;
        final isSelection = resolved.selectionRevision != null;
        final isLegacy = resolved.legacyTool != null;
        final dispatchEnabled = choices?.dispatchEnabled == true;
        final canConfirm = retry || (uri != null && (isService || isLegacy));

        void selectLink(String nextUri) {
          change(() {
            if (uri == nextUri) return;
            uri = nextUri;
            showMoreWays = false;
            // A selection belongs to one resource only; switching links abandons legacy tool selection.
            spec = _defaultDownloadSpec(choices, nextUri);
          });
        }

        void toggleMoreWays() {
          change(() {
            showMoreWays = !showMoreWays;
            if (!showMoreWays && spec != null && spec!.startsWith('tool:')) {
              spec = uri == null ? null : _defaultDownloadSpec(choices, uri!);
            }
          });
        }

        final preferredLabel = assigned?.name ?? '$route（等服务恢复）';
        final noNormalReceiverForUri =
            uri != null && choices != null && !isRestricted && route == null && services.isEmpty;

        final sheetTitle = retry
            ? '重试交付'
            : (isLegacy
                ? '交给接收工具'
                : (isRestricted && selection == null ? '下载' : '加入下载中心'));

        final String hintText;
        if (retry) {
          hintText = '工具接收后会继续等待文件入库。';
        } else if (isLegacy) {
          hintText = '已选择旧接收工具，工具接收后会继续等待文件入库。';
        } else if (isSelection) {
          hintText = '同时加入想看。确认后留出一分钟撤回；若未连账号或未设置保存目录，将在原单等候，不会自动改投。';
        } else if (isService) {
          hintText = dispatchEnabled
              ? (resolved.useRoute && assigned == null
                  ? '同时加入想看。所选偏好服务暂未就绪，确认后将保留偏好等待恢复。'
                  : '同时加入想看。确认后留出一分钟撤回，准备好后只交给所选服务。')
              : '同时加入想看。自动派发未启用，确认后仅排队，暂不自动发送。';
        } else if (choicesLoading && choices == null) {
          hintText = '正在获取下载选项，请稍候。';
        } else if (choicesFailed && choices == null) {
          hintText = '暂时无法获取下载选项，请重试加载后再确认。';
        } else if (isRestricted) {
          if (selection == null) {
            hintText = '普通下载尚未开启，已授权的版本更新仍可在卡片设置。';
          } else if (uri == null) {
            hintText = '先选择一条链接，即可核对本人已授权的下载规则。';
          } else if (selectionRule == null) {
            hintText = '该链接协议暂无本人已授权规则，无法提交，不会自动改投。';
          } else if (!selectionRule.available) {
            hintText = '该链接对应规则当前不可用，无法提交，不会自动改投。';
          } else {
            hintText = '请选择本人已授权规则后确认加入下载中心。';
          }
        } else {
          if (uri == null) {
            hintText = '先选择一条链接，再选择下载中心接收方式。';
          } else if (noNormalReceiverForUri) {
            hintText = '该链接协议暂无可用的下载中心服务或已存偏好。';
          } else {
            hintText = '请选择下载中心接收方式后确认。';
          }
        }

        final confirmLabel = retry
            ? '确认重试'
            : (isLegacy
                ? '确认交给工具'
                : (isSelection
                    ? '加入下载中心'
                    : (isRestricted && selection == null
                        ? '普通下载已关闭'
                        : (choices != null && !isRestricted && !dispatchEnabled
                            ? '加入下载中心（仅排队）'
                            : '加入下载中心'))));

        return SingleChildScrollView(
          // Modal sheets leave the lower edge to the child on three-key navigation.
          padding: EdgeInsets.fromLTRB(20, 20, 20, 20 + MediaQuery.viewPaddingOf(sheet).bottom),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(sheetTitle, style: Theme.of(sheet).textTheme.titleLarge),
            const SizedBox(height: 12),
            if (retry)
              const Text('把上次选择的链接重新发给原接收工具。')
            else ...[
              const Text('从以下链接里选一条'),
              for (final (i, entry) in entries.indexed)
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  leading: Icon(uri == entry.uri ? Icons.check_circle : Icons.radio_button_unchecked),
                  title: Text(
                    '${i + 1}. ${_resourceName(entry.uri, label: entry.label, sizeText: entry.sizeText)}',
                    maxLines: 3,
                    overflow: TextOverflow.ellipsis,
                  ),
                  onTap: () => selectLink(entry.uri),
                ),
              const SizedBox(height: 8),
              if (choicesLoading && choices == null)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 6),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      SizedBox(
                        width: 14,
                        height: 14,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      ),
                      SizedBox(width: 8),
                      Text(
                        '正在获取下载选项…',
                        style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                      ),
                    ],
                  ),
                )
              else if (choices == null)
                Wrap(
                  spacing: 8,
                  runSpacing: 4,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    const Text(
                      '暂时无法获取下载中心选项',
                      style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                    ),
                    TextButton(
                      onPressed: choicesLoading ? null : () => reloadChoices(change),
                      child: const Text('重试加载'),
                    ),
                  ],
                )
              else if (isRestricted) ...[
                if (selection != null) ...[
                  const Text('下载中心（本人已授权规则）'),
                  if (uri == null)
                    const Padding(
                      padding: EdgeInsets.only(top: 4),
                      child: Text(
                        '先选择一条链接，查看对应服务与用途。',
                        style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                      ),
                    )
                  else if (selectionRule == null)
                    const Padding(
                      padding: EdgeInsets.only(top: 4),
                      child: Text(
                        '该链接协议暂无可用规则，禁止提交。',
                        style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                      ),
                    )
                  else if (!selectionRule.available)
                    Padding(
                      padding: const EdgeInsets.only(top: 4),
                      child: Text(
                        '${selectionRule.name}${selectionRule.label.isNotEmpty ? ' · ${selectionRule.label}' : ''}（当前不可用，禁止提交）',
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                      ),
                    )
                  else ...[
                    const SizedBox(height: 6),
                    Wrap(spacing: 8, runSpacing: 6, children: [
                      ChoiceChip(
                        label: Text(
                          '下载中心 · ${selectionRule.name}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                        selected: spec == 'selection',
                        onSelected: (_) => change(() => spec = 'selection'),
                      ),
                    ]),
                    if (selectionRule.label.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(top: 6),
                        child: Text(
                          selectionRule.folder.isEmpty
                              ? '${selectionRule.label} · 在下载中心选择保存目录'
                              : '${selectionRule.label} → ${selectionRule.folder}',
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                        ),
                      ),
                  ],
                ],
              ] else ...[
                const Text('下载中心'),
                if (uri == null && hasAnyRoute)
                  const Padding(
                    padding: EdgeInsets.only(top: 4),
                    child: Text(
                      '先选择一条链接，即可按协议使用我的偏好。',
                      style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                    ),
                  ),
                if (noNormalReceiverForUri)
                  const Padding(
                    padding: EdgeInsets.only(top: 4),
                    child: Text(
                      '该链接协议暂无可用服务或已存偏好，请改选其他链接。',
                      style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                    ),
                  ),
                const SizedBox(height: 6),
                Wrap(spacing: 8, runSpacing: 6, children: [
                  if (route != null)
                    ChoiceChip(
                      label: Text(
                        '我的偏好 · $preferredLabel',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      selected: spec == 'preferred',
                      onSelected: (_) => change(() => spec = 'preferred'),
                    ),
                  for (final s in services)
                    ChoiceChip(
                      label: Text(
                        '下载中心 · ${s.name}',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      selected: spec == 'service/${s.id}',
                      onSelected: (_) => change(() => spec = 'service/${s.id}'),
                    ),
                ]),
              ],
              if (tools.isNotEmpty) ...[
                const SizedBox(height: 10),
                InkWell(
                  onTap: toggleMoreWays,
                  borderRadius: BorderRadius.circular(8),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(vertical: 6),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        const Text(
                          '更多方式',
                          style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                        ),
                        const SizedBox(width: 4),
                        Icon(
                          showMoreWays ? Icons.expand_less : Icons.expand_more,
                          size: 16,
                          color: AveraTokens.textDim,
                        ),
                      ],
                    ),
                  ),
                ),
                if (showMoreWays) ...[
                  Padding(
                    padding: const EdgeInsets.only(bottom: 6),
                    child: Text(
                      uri == null ? '选定链接后可手动选择接收工具' : '选择接收工具',
                      style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                    ),
                  ),
                  Wrap(spacing: 8, runSpacing: 6, children: [
                    for (final t in tools)
                      ChoiceChip(
                        label: Text(
                          '${t["label"]}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                        selected: uri != null && spec == 'tool:${t["plugin_id"]}:${t["id"]}',
                        onSelected: uri == null
                            ? null
                            : (picked) => change(
                                  () => spec = picked ? 'tool:${t["plugin_id"]}:${t["id"]}' : null,
                                ),
                      ),
                  ]),
                ],
              ],
            ],
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 14),
              child: Text(hintText),
            ),
            FilledButton(
              onPressed: canConfirm ? () => Navigator.pop(sheet, true) : null,
              child: Text(confirmLabel),
            ),
          ]),
        );
      }),
    );
    sheetClosed = true;
    activeSheetChange = null;
    if (confirmed != true || !sameOwner() || _poolSaving) return;
    final resolved = resolveSelection();
    if (!retry && (uri == null || (resolved.provider == null && resolved.legacyTool == null))) return;

    String? planRevision;
    String? folderKey;
    String? onceFolderId;
    if (!mounted || !sameOwner()) return;
    if (!retry && resolved.provider != null && choices?.intentPreview == true) {
      final previewRes = await showSingleDownloadPreviewWithOnceFolderSheet(
        context,
        initialDraft: SelectionDraft(
          itemId: id,
          selectedUri: uri!,
          provider: resolved.provider!,
          useRoute: resolved.useRoute,
          selectionRevision: resolved.selectionRevision,
        ),
        confirmLabel: (resolved.selectionRevision == null && choices?.dispatchEnabled != true)
            ? '确认加入下载中心（仅排队）'
            : '确认加入下载中心',
        footerHint: (resolved.selectionRevision == null && choices?.dispatchEnabled != true)
            ? '同时加入想看。自动派发未启用，确认后仅排队并留出一分钟撤回。'
            : '同时加入想看。确认后留出一分钟撤回；若未连账号或未设目录将在原单等候，不会自动改投。',
      );
      if (previewRes == null || !sameOwner() || _poolSaving) return;
      planRevision = previewRes.planRevision;
      folderKey = previewRes.onceFolderId.isEmpty ? previewRes.folderKey : null;
      onceFolderId = previewRes.onceFolderId.isNotEmpty ? previewRes.onceFolderId : null;
    }

    if (!mounted || !sameOwner()) return;
    _poolSaving = true;
    final saveSeq = ++_poolSaveSeq;
    final activeApp = AveraAppScope.of(context);
    final canOpenCenter = activeApp.role.trim().toLowerCase() != 'demo';
    SnackBarAction? centerAction() =>
        canOpenCenter ? SnackBarAction(label: '下载中心', onPressed: _openDownloadCenter) : null;

    try {
      if (!retry && resolved.provider != null) {
        final result = (onceFolderId != null && onceFolderId.isNotEmpty && planRevision != null && planRevision.isNotEmpty)
            ? await activeApp.api.selectDownloadWithOnceFolder(
                itemId: id,
                selectedUri: uri!,
                provider: resolved.provider!,
                useRoute: resolved.useRoute,
                selectionRevision: resolved.selectionRevision,
                planRevision: planRevision,
                onceFolderId: onceFolderId,
              )
            : await activeApp.api.selectDownload(
                itemId: id,
                selectedUri: uri!,
                provider: resolved.provider!,
                useRoute: resolved.useRoute,
                selectionRevision: resolved.selectionRevision,
                planRevision: planRevision,
                folderKey: folderKey,
              );
        if (!sameOwner()) return;
        final safeTitle = result.taskTitle.isNotEmpty && !_rawSchemeRe.hasMatch(result.taskTitle)
            ? '「${result.taskTitle}」'
            : '';
        if (!result.created) {
          _poolNote('$safeTitle下载中心已有记录，保留原选择和排位，未重复提交', action: centerAction());
        } else if (result.taskState == 'needs_review') {
          _poolNote('$safeTitle发现原交付记录，已留待核实，不会重发', action: centerAction());
        } else if (result.taskState == 'waiting_login' || result.taskState == 'waiting_destination') {
          _poolNote('$safeTitle已加入下载中心，未连账号或未设目录将在原单等候', action: centerAction());
        } else if (resolved.selectionRevision == null && choices?.dispatchEnabled != true) {
          _poolNote('$safeTitle已加入下载中心（仅排队），可在下载中心查看或撤回', action: centerAction());
        } else {
          _poolNote('$safeTitle已加入下载中心，可在下载中心查看或撤回', action: centerAction());
        }
        return;
      }

      final response = retry
          ? await activeApp.api.postJson('/api/v1/pool/items/$id/retry-delivery', body: {})
          : await activeApp.api.postJson('/api/v1/pool/items/batch-decide', body: {
              'item_ids': [id],
              'decision': 'want',
              'trigger_action': resolved.legacyTool,
              'selected_uri': uri,
            });
      if (sameOwner() && !retry && response['succeeded'] != 1) {
        _poolNote('未能提交，请刷新后重新选择');
      }
    } catch (e) {
      if (sameOwner()) {
        if (!retry && resolved.provider != null) {
          if (e is ApiException &&
              (e.statusCode == 400 || e.statusCode == 403 || e.statusCode == 409 || e.statusCode == 422)) {
            if (!mounted) return;
            await _loadDownloadChoices(AveraAppScope.of(context), force: true, clearOnFail: true);
            if (sameOwner()) {
              _poolNote('下载规则或状态已更新，请核对后重新选择', action: centerAction());
            }
          } else {
            _poolNote('未确认加入结果，请先在下载中心核对原任务，避免重复提交', action: centerAction());
          }
        } else {
          _poolNote('未收到回执，请先在工具里核对，避免重复提交');
        }
      }
    } finally {
      if (saveSeq == _poolSaveSeq) _poolSaving = false;
      if (sameOwner()) await _loadPoolAndRadar();
    }
  }

  void _queryPool({int offset = 0}) {
    _lastSwipeAutoItemId = null;
    _stopReviewPoll();
    setState(() {
      _poolOffset = offset;
      _poolQuery = _poolSearch.text.trim();
      _selectedPoolIds.clear();
    });
    _loadPoolAndRadar();
  }

  Future<void> _decidePoolItem(int itemId, String decision, {String revision = ''}) async {
    if (_poolSaving || itemId <= 0) return;
    final cleanRev = revision.trim();
    if (decision == 'revert' && cleanRev.isEmpty) {
      _poolNote('记录版本已过期，请刷新核对后再试');
      return;
    }
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth || app.role.trim().toLowerCase() == 'demo') return;
    final owner = _scopeKey(app);
    _poolSaving = true;
    final saveSeq = ++_poolSaveSeq;
    try {
      final res = await app.api.postJson('/api/v1/pool/items/$itemId/decide', body: {
        'decision': decision,
        if (cleanRev.isNotEmpty) 'revision': cleanRev,
      });
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (owner != _scopeKey(curApp) || !curApp.isLoggedIn) return;
      if (res['ok'] == false) {
        _poolNote('操作暂未完成，请刷新后重试');
        await _loadPoolAndRadar();
        return;
      }
      final nextRev = res['revision'] is String
          ? (res['revision'] as String).trim()
          : (res['work'] is Map ? '${(res['work'] as Map)['revision'] ?? ''}'.trim() : '');
      final noteText = switch (decision) {
        'want' => '已加入想看',
        'cancel' => '已取消想看',
        'defer' => '已设为稍后决定',
        'tombstone' => '已跳过该条目',
        'undo' => '已回到待挑选',
        'revert' => '已撤销上次决定',
        _ => '已更新选择',
      };
      final canOfferRevert = decision != 'undo' && decision != 'revert' && nextRev.isNotEmpty;
      _poolNote(
        noteText,
        action: canOfferRevert
            ? SnackBarAction(
                label: '撤销',
                onPressed: () {
                  if (!mounted || owner != _scopeKey(AveraAppScope.of(context))) return;
                  _decidePoolItem(itemId, 'revert', revision: nextRev);
                },
              )
            : null,
      );
      await _loadPoolAndRadar();
    } catch (e) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (owner != _scopeKey(curApp) || !curApp.isLoggedIn) return;
      if (e is ApiException && (e.statusCode == 400 || e.statusCode == 409)) {
        _poolNote(
          decision == 'revert'
              ? '该条目状态或版本已变化，无法撤销刚才的选择，正在刷新'
              : '该条目状态或版本已变化，正在刷新最新记录',
        );
        await _loadPoolAndRadar();
      } else {
        _poolNote('操作暂未完成，请刷新后重试');
      }
    } finally {
      if (saveSeq == _poolSaveSeq) _poolSaving = false;
    }
  }

  Future<void> _batchDecidePool(String decision) async {
    if (_selectedPoolIds.isEmpty || _poolSaving) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth || app.role.trim().toLowerCase() == 'demo') return;
    final owner = _scopeKey(app);
    final ids = _selectedPoolIds.toList();
    final revisions = <String, String>{};
    for (final raw in _poolItems) {
      final id = (raw['id'] as num?)?.toInt() ?? 0;
      if (!_selectedPoolIds.contains(id)) continue;
      final work = raw['work'];
      final rev = work is Map ? '${work['revision'] ?? ''}'.trim() : '';
      if (rev.isNotEmpty) revisions['$id'] = rev;
    }
    _poolSaving = true;
    final saveSeq = ++_poolSaveSeq;
    try {
      final res = await app.api.postJson('/api/v1/pool/items/batch-decide', body: {
        'item_ids': ids,
        'decision': decision,
        'reason': '',
        if (revisions.isNotEmpty) 'revisions': revisions,
      });
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (owner != _scopeKey(curApp) || !curApp.isLoggedIn) return;
      final updated = ((res['succeeded'] ?? res['updated']) as num?)?.toInt() ?? 0;
      final failedIds = <int>{};
      final rawFailedIds = res['failed_ids'];
      if (rawFailedIds is List) {
        for (final e in rawFailedIds) {
          final fid = (e as num?)?.toInt() ?? 0;
          if (fid > 0) failedIds.add(fid);
        }
      }
      final rawReceipts = res['receipts'];
      if (rawReceipts is List) {
        for (final r in rawReceipts) {
          if (r is Map && r['ok'] != true) {
            final fid = ((r['item_id'] ?? r['id']) as num?)?.toInt() ?? 0;
            if (fid > 0) failedIds.add(fid);
          }
        }
      }
      final rawFailed = res['failed'];
      if (rawFailed is List) {
        for (final e in rawFailed) {
          if (e is num && e.toInt() > 0) {
            failedIds.add(e.toInt());
          } else if (e is Map) {
            final fid = ((e['id'] ?? e['item_id']) as num?)?.toInt() ?? 0;
            if (fid > 0) failedIds.add(fid);
          }
        }
      }
      final failedCount = failedIds.isNotEmpty
          ? failedIds.length
          : (rawFailed is num ? rawFailed.toInt() : 0);
      setState(() {
        if (failedIds.isNotEmpty) {
          _selectedPoolIds
            ..clear()
            ..addAll(failedIds);
        } else if (failedCount > 0) {
          // Keep remaining selections when failed count > 0 without explicit IDs
        } else {
          _selectedPoolIds.clear();
          _batchMode = false;
        }
      });
      final actionName = switch (decision) {
        'tombstone' => '跳过',
        'defer' => '稍后决定',
        _ => '加入想看',
      };
      if (failedCount > 0) {
        _poolNote('已$actionName $updated 条，另有 $failedCount 条未更新，已保留勾选');
      } else {
        _poolNote('已批量$actionName（$updated 条）');
      }
      await _loadPoolAndRadar();
    } catch (e) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (owner != _scopeKey(curApp) || !curApp.isLoggedIn) return;
      if (e is ApiException && (e.statusCode == 400 || e.statusCode == 409)) {
        _poolNote('部分条目状态或版本已变化，请刷新核对后再操作');
        await _loadPoolAndRadar();
      } else {
        _poolNote('批量操作暂未完成，请刷新后重试');
      }
    } finally {
      if (saveSeq == _poolSaveSeq) _poolSaving = false;
    }
  }

  Future<void> _openTombstonesSheet() async {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final scope = _scopeKey(app);
    List<Map<String, dynamic>> items = const [];
    var ok = false;
    try {
      final res = await app.api.getJson('/api/v1/pool/tombstones', query: {'limit': '100'});
      final raw = res['items'];
      if (raw is List) {
        items = raw.whereType<Map<String, dynamic>>().toList();
        ok = true;
      }
    } catch (_) {}
    if (!mounted || _scopeKey(AveraAppScope.of(context)) != scope) return;
    if (!ok) {
      _poolNote('读取失败，请重试');
      return;
    }
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: pal.card,
      isScrollControlled: true,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(22)),
      ),
      builder: (ctx) => DraggableScrollableSheet(
        expand: false,
        initialChildSize: 0.62,
        maxChildSize: 0.88,
        builder: (_, sc) => Padding(
          padding: const EdgeInsets.fromLTRB(18, 12, 18, 18),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Center(
                child: Container(
                  width: 36,
                  height: 4,
                  decoration: BoxDecoration(
                    color: AveraTokens.strokeHi,
                    borderRadius: BorderRadius.circular(2),
                  ),
                ),
              ),
              const SizedBox(height: 12),
              Row(
                children: [
                  const Text(
                    '永久墓碑台账',
                    style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                  ),
                  const SizedBox(width: 8),
                  Text(
                    '${items.length} 条',
                    style: const TextStyle(
                      fontSize: 12,
                      color: AveraTokens.textFaint,
                      fontFeatures: [FontFeature.tabularFigures()],
                    ),
                  ),
                  const Spacer(),
                  const Text(
                    '跨来源永久拦截',
                    style: TextStyle(fontSize: 11, color: AveraTokens.textDim),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              Expanded(
                child: items.isEmpty
                    ? const AveraEmptyState(
                        icon: Icons.verified_outlined,
                        title: '已跳过记录为空',
                        subtitle: '在待挑选列表左滑或标记“跳过”的条目会记入此处，避免重复推送。',
                      )
                    : ListView.separated(
                        controller: sc,
                        itemCount: items.length,
                        separatorBuilder: (_, __) => const Divider(color: AveraTokens.stroke, height: 1),
                        itemBuilder: (_, i) {
                          final t = items[i];
                          final ck = '${t['canonical_key'] ?? ''}';
                          final reason = '${t['reason'] ?? ''}';
                          final ch = '${t['source_channel'] ?? ''}';
                          return Padding(
                            padding: const EdgeInsets.symmetric(vertical: 10),
                            child: Row(
                              children: [
                                Icon(Icons.block_rounded, size: 16, color: AveraTokens.danger.withValues(alpha: 0.85)),
                                const SizedBox(width: 10),
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        ck,
                                        style: TextStyle(
                                          fontSize: 13,
                                          fontWeight: FontWeight.w600,
                                          color: pal.ink,
                                          fontFeatures: const [FontFeature.tabularFigures()],
                                        ),
                                      ),
                                      if (reason.isNotEmpty || ch.isNotEmpty)
                                        Text(
                                          [if (ch.isNotEmpty) _channelDisplayName(ch), if (reason.isNotEmpty) reason]
                                              .join(' · '),
                                          style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                                        ),
                                    ],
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
      ),
    );
  }

  Future<void> _openChannelStrategySheet(PoolChannelInfo ch) async {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    bool enabled = ch.enabled;
    String mode = ch.dispatchMode;
    bool skipComp = ch.autoPushFilters['skip_compilations'] == true;
    bool reqLinks = ch.autoPushFilters['require_links'] == true;
    final maxPerRunCtrl = TextEditingController(
      text: '${ch.autoPushFilters['max_per_run'] ?? 20}',
    );
    final blockedKwCtrl = TextEditingController(
      text: ((ch.autoPushFilters['blocked_keywords'] as List?) ?? const []).join(', '),
    );
    bool saving = false;

    await showModalBottomSheet<void>(
      context: context,
      backgroundColor: pal.card,
      isScrollControlled: true,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(22)),
      ),
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setSheetState) => Padding(
          padding: EdgeInsets.fromLTRB(18, 12, 18, MediaQuery.viewInsetsOf(ctx).bottom + 20),
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Center(
                  child: Container(
                    width: 36,
                    height: 4,
                    decoration: BoxDecoration(
                      color: AveraTokens.strokeHi,
                      borderRadius: BorderRadius.circular(2),
                    ),
                  ),
                ),
                const SizedBox(height: 12),
                Text(
                  '分池策略 · ${ch.name}',
                  style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                ),
                const SizedBox(height: 4),
                Text(
                  '标识 ${ch.channel} · 仅管理员可配置自动流转与过滤规则',
                  style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
                ),
                const SizedBox(height: 12),
                Material(
                  color: pal.cardHi,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(14),
                    side: const BorderSide(color: AveraTokens.stroke),
                  ),
                  clipBehavior: Clip.antiAlias,
                  child: SwitchListTile(
                    dense: true,
                    activeThumbColor: pal.accent,
                    title: const Text('启用该订阅分池', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                    subtitle: const Text('关闭后暂停从该来源接收新候选', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                    value: enabled,
                    onChanged: (v) => setSheetState(() => enabled = v),
                  ),
                ),
                const SizedBox(height: 12),
                const Text('流转模式', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: AveraTokens.textDim)),
                const SizedBox(height: 8),
                Row(
                  children: [
                    Expanded(
                      child: GlassCapsule(
                        label: '人工审核（推荐）',
                        active: mode == 'manual_review',
                        fontSize: 12,
                        onTap: () => setSheetState(() => mode = 'manual_review'),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: GlassCapsule(
                        label: '自动加入想看',
                        icon: Icons.bolt_rounded,
                        active: mode == 'auto_push',
                        fontSize: 12,
                        onTap: () => setSheetState(() => mode = 'auto_push'),
                      ),
                    ),
                  ],
                ),
                if (mode == 'auto_push') ...[
                  const SizedBox(height: 8),
                  const Text('符合规则的新条目会自动加入想看，并通知已启用的插件。下载中心仍按你的授权处理。',
                      style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                  const SizedBox(height: 12),
                  Material(
                    color: pal.cardHi,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(14),
                      side: const BorderSide(color: AveraTokens.stroke),
                    ),
                    clipBehavior: Clip.antiAlias,
                    child: Column(
                      children: [
                        SwitchListTile(
                          dense: true,
                          activeThumbColor: pal.accent,
                          title: const Text('自动跳过合集/精选', style: TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
                          value: skipComp,
                          onChanged: (v) => setSheetState(() => skipComp = v),
                        ),
                        const Divider(color: AveraTokens.stroke, height: 1),
                        SwitchListTile(
                          dense: true,
                          activeThumbColor: pal.accent,
                          title: const Text('只加入有磁力或 ED2K 链接的作品', style: TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
                          value: reqLinks,
                          onChanged: (v) => setSheetState(() => reqLinks = v),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      Expanded(
                        child: TextField(
                          controller: maxPerRunCtrl,
                          keyboardType: TextInputType.number,
                          style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                          decoration: InputDecoration(
                            labelText: '单次自动加入上限',
                            labelStyle: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
                            filled: true,
                            fillColor: AveraTokens.bgRoot,
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(12),
                              borderSide: const BorderSide(color: AveraTokens.stroke),
                            ),
                            isDense: true,
                          ),
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        flex: 2,
                        child: TextField(
                          controller: blockedKwCtrl,
                          style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                          decoration: InputDecoration(
                            labelText: '屏蔽关键词（逗号分隔）',
                            labelStyle: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
                            filled: true,
                            fillColor: AveraTokens.bgRoot,
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(12),
                              borderSide: const BorderSide(color: AveraTokens.stroke),
                            ),
                            isDense: true,
                          ),
                        ),
                      ),
                    ],
                  ),
                ],
                const SizedBox(height: 16),
                GlassPrimaryButton(
                  label: saving ? '保存中…' : '保存分池策略',
                  onTap: saving
                      ? null
                      : () async {
                          setSheetState(() => saving = true);
                          final keywords = blockedKwCtrl.text
                              .split(RegExp(r'[,，\n]'))
                              .map((s) => s.trim())
                              .where((s) => s.isNotEmpty)
                              .toList();
                          try {
                            await app.api.updatePoolChannel(ch.channel, {
                              'enabled': enabled,
                              'dispatch_mode': mode,
                              'auto_push_filters': {
                                'skip_compilations': skipComp,
                                'require_links': reqLinks,
                                'max_per_run': int.tryParse(maxPerRunCtrl.text.trim()) ?? 20,
                                'blocked_keywords': keywords,
                              },
                            });
                            if (!ctx.mounted) return;
                            Navigator.of(ctx).pop();
                            await _loadPoolAndRadar();
                          } catch (e) {
                            setSheetState(() => saving = false);
                            if (mounted) {
                              ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('保存失败：$e')));
                            }
                          }
                        },
                ),
              ],
            ),
          ),
        ),
      ),
    );
    maxPerRunCtrl.dispose();
    blockedKwCtrl.dispose();
  }

  String get _activeFeedDisplayLabel {
    if (_selectedSourceFromServer.isNotEmpty) return _selectedSourceFromServer;
    if (_selectedSourceLabel.isNotEmpty) return _selectedSourceLabel;
    return '已选订阅源';
  }

  String _channelDisplayName(String slug) {
    if (slug.startsWith('@')) {
      return slug == _poolChannel ? _activeFeedDisplayLabel : '个人订阅源';
    }
    for (final c in _poolChannels) {
      if (c.channel == slug) return c.name;
    }
    const defaults = {
      'actor_radar': '演员雷达',
      'userscript_import': '油猴导入',
      'rss_forum': 'RSS/社区',
      'quality_upgrade': '洗版推荐',
      'manual_mcp': '手动/MCP',
    };
    return defaults[slug] ?? slug;
  }

  String _stateDisplayName(String state) => switch (state) {
        'new' || 'review' => '待挑选',
        'recent' => '新收录',
        'upgrade_available' => '可洗版',
        'wanted' => '想看',
        'deferred' => '稍后决定',
        'fulfilled' => '已入库',
        'needs_review' => '冲突待核对',
        'tombstone' => '已跳过',
        'history' => '历史',
        _ => state.isEmpty ? '待挑选' : state,
      };

  Future<void> _copyMagnetLinks(String ck, List<String> local) async {
    final app = AveraAppScope.of(context);
    final owner = _scopeKey(app);
    try {
      final res = local.isEmpty
          ? await app.api.getJson('/api/v1/ingest/sniff/${Uri.encodeComponent(ck)}')
          : <String, dynamic>{};
      if (!mounted || owner != _scopeKey(app)) return;
      final links = <String>{
        ...local,
        for (final e in (res['items'] ?? res['links'] ?? const []) as List)
          e is Map ? '${e['uri'] ?? e['url'] ?? ''}' : '$e',
      }.where((s) => s.isNotEmpty).take(3).toList();
      if (links.isEmpty) {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(content: Text('$ck 暂无嗅探到的磁力/ED2K 链接')),
          );
        }
        return;
      }
      await Clipboard.setData(ClipboardData(text: links.join('\n')));
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('已复制 $ck Top-${links.length} 磁力/ED2K 链接')),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('获取链接失败：$e')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final top = MediaQuery.paddingOf(context).top;
    const tabs = ['搜索', '桥段墙', '视觉频道', '反差盲盒', '分类墙', '新收录与挑选'];

    if (widget.standaloneSelection) {
      return Scaffold(
        backgroundColor: AveraTokens.bgRoot,
        body: DynamicAmbientBackdrop(
          intensity: 0.72,
          child: Column(
            children: [
              Padding(
                padding: EdgeInsets.fromLTRB(14, top + 4, 14, 8),
                child: Row(
                  children: [
                    GlassIconButton(
                      icon: Icons.arrow_back_ios_new_rounded,
                      size: 40,
                      iconSize: 17,
                      radius: 20,
                      onTap: () => Navigator.of(context).maybePop(),
                    ),
                    const SizedBox(width: 8),
                    const Expanded(
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: GlassBox(
                          height: 44,
                          radius: 22,
                          padH: 14,
                          child: PageTitle(text: '新收录与挑选', fs: 18),
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    const TransferTrayButton(),
                  ],
                ),
              ),
              Expanded(child: _buildPoolAndRadar()),
            ],
          ),
        ),
      );
    }

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        intensity: 0.72,
        child: Column(
          children: [
            Padding(
              padding: EdgeInsets.fromLTRB(16, top + 4, 16, 8),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Row(
                    children: [
                      GlassBox(
                        height: 46,
                        radius: 23,
                        padH: 15,
                        child: PageTitle(text: '发现', fs: 20),
                      ),
                      Spacer(),
                      TransferTrayButton(),
                    ],
                  ),
                  const SizedBox(height: 10),
                  SingleChildScrollView(
                    scrollDirection: Axis.horizontal,
                    child: Row(
                      children: List.generate(tabs.length, (i) {
                        return Padding(
                          padding: const EdgeInsets.only(right: 8),
                          child: GlassCapsule(
                            label: tabs[i],
                            active: _seg == i,
                            fontSize: 12,
                            padH: 12,
                            padV: 7,
                            onTap: () {
                              if (_seg == 5 && i != 5) {
                                _lastSwipeAutoItemId = null;
                                _stopReviewPoll();
                              }
                              setState(() {
                                _seg = i;
                                if (i == 5 && _poolState.isEmpty) _poolState = 'review';
                              });
                              _loadCurrentSegment();
                            },
                          ),
                        );
                      }),
                    ),
                  ),
                ],
              ),
            ),
            Expanded(
              child: switch (_seg) {
                0 => _buildSmartSearch(),
                1 => _buildPlotTagsWall(),
                2 => _buildVisualChannels(),
                3 => _buildBlindbox(),
                4 => _buildFacets(),
                _ => _buildPoolAndRadar(),
              },
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildSmartSearch() {
    final pal = AveraThemeScope.paletteOf(context);
    final aiOn = _aiAvailable && _aiArmed;
    final inputBorder = OutlineInputBorder(
      borderRadius: BorderRadius.circular(14),
      borderSide: BorderSide(
        color: aiOn ? pal.ink.withValues(alpha: 0.55) : AveraTokens.stroke,
      ),
    );
    return CustomScrollView(
      slivers: [
        SliverPadding(
          padding: const EdgeInsets.fromLTRB(16, 4, 16, 0),
          sliver: SliverToBoxAdapter(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
          children: [
            Expanded(
              child: TextField(
                controller: _searchCtrl,
                focusNode: _searchFocus,
                textInputAction: TextInputAction.search,
                style: const TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary),
                onChanged: _onSearchChanged,
                onSubmitted: (_) => _search(),
                decoration: InputDecoration(
                  hintText: aiOn ? '描述想看的情节、画面或条件（提交时由 AI 细读）' : '番号、演员、片名，空格分词',
                  hintStyle: const TextStyle(fontSize: 12.5, color: AveraTokens.textFaint),
                  prefixIcon: const Icon(Icons.search_rounded, size: 18, color: AveraTokens.textDim),
                  suffixIcon: _aiAvailable
                      ? Semantics(
                          toggled: _aiArmed,
                          label: _aiArmed ? 'AI 细读已开启' : 'AI 细读已关闭',
                          child: IconButton(
                            visualDensity: VisualDensity.compact,
                            tooltip: _aiArmed
                                ? 'AI 细读已开启（仅提交时生效，点按关闭）'
                                : '开启 AI 细读（仅提交时生效）',
                            onPressed: _toggleAiArmed,
                            icon: AnimatedContainer(
                              duration: const Duration(milliseconds: 160),
                              padding: const EdgeInsets.all(5),
                              decoration: BoxDecoration(
                                color: _aiArmed
                                    ? pal.accent.withValues(alpha: 0.22)
                                    : Colors.transparent,
                                borderRadius: BorderRadius.circular(9),
                                border: Border.all(
                                  color: _aiArmed
                                      ? pal.ink.withValues(alpha: 0.55)
                                      : Colors.transparent,
                                ),
                              ),
                              child: Icon(
                                Icons.auto_fix_high_rounded,
                                size: 18,
                                color: _aiArmed ? pal.ink : AveraTokens.textDim,
                              ),
                            ),
                          ),
                        )
                      : null,
                  filled: true,
                  fillColor: pal.card,
                  isDense: true,
                  border: inputBorder,
                  enabledBorder: inputBorder,
                ),
              ),
            ),
            const SizedBox(width: 8),
            GlassPrimaryButton(
              label: '搜',
              height: 44,
              busy: _searching,
              onTap: _searching ? null : () => _search(),
            ),
          ],
        ),
        const SizedBox(height: 6),
        Wrap(
          spacing: 8,
          runSpacing: 4,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            if (aiOn)
              Text(
                'AI 细读已开启 · 提交时仅发送搜索词',
                style: TextStyle(fontSize: 11.5, color: pal.ink),
              ),
            TextButton.icon(
              style: TextButton.styleFrom(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                minimumSize: Size.zero,
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
              ),
              onPressed: _searching ? null : _triggerLocalSmartSearch,
              icon: const Icon(Icons.tune_rounded, size: 15),
              label: Text(_aiAvailable ? '本地按描述找' : '本地按描述找（仅本地解析）'),
            ),
          ],
        ),
        if (_searched && _resultMode == _SearchMode.keyword)
          Wrap(
            spacing: 8,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                '${_anyWord ? "任一词符合" : "全部词符合"} · $_searchTotal 部',
                style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
              ),
              if (RegExp(r'\s').hasMatch(_submittedQuery))
                TextButton(
                  onPressed: _searching
                      ? null
                      : () => _search(mode: _SearchMode.keyword, any: !_anyWord),
                  child: Text(_anyWord ? '改回全部符合' : '放宽为任一词符合'),
                ),
              if (_canRetryWithAi)
                TextButton.icon(
                  onPressed: () => _search(mode: _SearchMode.ai),
                  icon: const Icon(Icons.auto_fix_high_rounded, size: 15),
                  label: const Text('用 AI 再搜一次'),
                ),
            ],
          ),
        if (_searchNotice.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(_searchNotice, style: const TextStyle(color: AveraTokens.textDim, fontSize: 13)),
          ),
        if (_parsedChips.isNotEmpty) ...[
          const SizedBox(height: 10),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: _parsedChips.map((ch) {
              final id = '${ch['id'] ?? ''}';
              return GlassCapsule(
                label: '${ch['label'] ?? id} ✕',
                active: true,
                fontSize: 11,
                padH: 9,
                padV: 4,
                onTap: () {
                  if (!_searching && id.isNotEmpty) {
                    _search(mode: _SearchMode.local, drop: id);
                  }
                },
              );
            }).toList(),
          ),
        ],
        const SizedBox(height: 14),
        if (_searchFilms.isEmpty && _searchStills.isEmpty)
          AveraEmptyState(
            icon: Icons.travel_explore_rounded,
            title: _searching
                ? '正在查找…'
                : _searched
                    ? (_resultMode == _SearchMode.keyword
                        ? (_anyWord ? '没有符合任一词的影片' : '没有同时符合的影片')
                        : '没有找到符合条件的影片')
                    : aiOn
                        ? '说说你想看的情节或画面'
                        : '在片库里查找',
            subtitle: _searching
                ? (aiOn ? '正在按描述细读片库…' : '正在检索片库…')
                : _searched
                    ? (_resultMode == _SearchMode.keyword
                        ? (_canRetryWithAi
                            ? '可调整关键词、放宽条件，或点上方「用 AI 再搜一次」/「本地按描述找」。'
                            : '可调整关键词、放宽条件，或点上方「本地按描述找」在本地识别条件。')
                        : '点上方条件可移除部分限制，或换个说法再试。')
                    : aiOn
                        ? '已开启 AI 细读，提交搜索时生效，点条件可移除筛选。'
                        : _aiAvailable
                            ? '输入演员和片名片段，默认全部词符合；也可点魔法棒开启 AI 细读，或用本地按描述找。'
                            : '输入演员和片名片段，默认全部词符合；也可点「本地按描述找」在本地识别条件与剧照。',
          ),
        if (_searchFilms.isNotEmpty) ...[
          SectionHead(
            title: _aiUsed ? 'AI 细读' : '命中影片',
            count: _resultMode != _SearchMode.keyword && _searchTotal > _searchFilms.length
                ? '前 ${_searchFilms.length} / $_searchTotal 部'
                : '${_searchFilms.length} 部',
          ),
          const SizedBox(height: 8),
        ],
              ],
            ),
          ),
        ),
        if (_searchFilms.isNotEmpty)
          SliverPadding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            sliver: SliverGrid(
              gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                crossAxisCount: AveraAppScope.of(context).preferences.gridColumns.clamp(2, 4),
                crossAxisSpacing: 10,
                mainAxisSpacing: 12,
                childAspectRatio: 0.49,
              ),
              delegate: SliverChildBuilderDelegate(
                (_, i) {
                  final it = _searchFilms[i];
                  return PosterCard(
                    item: it,
                    onTap: () => Navigator.of(context).push(
                      MaterialPageRoute(
                        builder: (_) => DetailPage(
                          canonicalKey: it.canonicalKey,
                          previewItem: it,
                          initialStartSec: it.matchedChapterMs > 0 ? it.matchedChapterMs / 1000.0 : -1,
                        ),
                      ),
                    ),
                  );
                },
                childCount: _searchFilms.length,
              ),
            ),
          ),
        SliverPadding(
          padding: const EdgeInsets.fromLTRB(16, 0, 16, AveraTokens.bottomSafe),
          sliver: SliverToBoxAdapter(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (_resultMode == _SearchMode.keyword && _searchFilms.length < _searchTotal)
                  TextButton(
                    onPressed: _searching
                        ? null
                        : () => _search(mode: _SearchMode.keyword, more: true, any: _anyWord),
                    child: const Text('加载更多'),
                  ),
                if (_searchStills.isNotEmpty) ...[
                  const SizedBox(height: 18),
                  SectionHead(title: '命中剧照瀑布流', count: '${_searchStills.length} 张'),
                  const SizedBox(height: 8),
                  StillsWall(
                    urls: _searchStills.map((e) => '${e['url'] ?? ''}').toList(),
                    onPick: (i) {
                      final ck = '${_searchStills[i]['canonical_key'] ?? ''}';
                      if (ck.isNotEmpty) {
                        Navigator.of(context).push(
                          MaterialPageRoute(builder: (_) => DetailPage(canonicalKey: ck)),
                        );
                      }
                    },
                  ),
                ],
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildPlotTagsWall() {
    return const PlotWall();
  }

  Widget _buildVisualChannels() {
    return VisualGallery(legacy: _buildLegacyVisualChannels);
  }

  Widget _buildLegacyVisualChannels() {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, AveraTokens.bottomSafe),
      children: [
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: _channels.map((ch) {
            final name = '${ch['name'] ?? ''}';
            return GlassCapsule(
              label: name,
              active: name == _selectedChannel,
              fontSize: 12,
              onTap: () => _queryChannel(name),
            );
          }).toList(),
        ),
        const SizedBox(height: 14),
        if (_channelResults.isEmpty)
          const AveraEmptyState(
            icon: Icons.palette_outlined,
            title: '选择上方视觉频道以探索氛围匹配影片',
          )
        else
          GridView.builder(
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            itemCount: _channelResults.length,
            gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
              crossAxisCount: 2,
              crossAxisSpacing: 10,
              mainAxisSpacing: 10,
              childAspectRatio: 1.25,
            ),
            itemBuilder: (_, i) {
              final r = _channelResults[i];
              final ck = '${r['canonical_key'] ?? ''}';
              return GestureDetector(
                onTap: () => Navigator.of(context).push(
                  MaterialPageRoute(builder: (_) => DetailPage(canonicalKey: ck)),
                ),
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(12),
                  child: Stack(
                    fit: StackFit.expand,
                    children: [
                      AveraCachedImage(url: app.api.resolveUrl('${r['still_preview'] ?? ''}')),
                      Container(
                        decoration: const BoxDecoration(
                          gradient: LinearGradient(
                            begin: Alignment.topCenter,
                            end: Alignment.bottomCenter,
                            colors: [Colors.transparent, Color(0xD90B0B0F)],
                          ),
                        ),
                      ),
                      Positioned(
                        left: 8,
                        right: 8,
                        bottom: 8,
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              '${r['number'] ?? ck}',
                              style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: pal.ink),
                            ),
                            Text(
                              '${r['title'] ?? ''}',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(fontSize: 11.5, color: AveraTokens.textPrimary),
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
      ],
    );
  }

  Widget _buildBlindbox() {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, AveraTokens.bottomSafe),
      children: [
        ContrastFlipWall(
          pairs: _blindbox,
          onOpenDetail: (pair) => Navigator.of(context).push(
            MaterialPageRoute(builder: (_) => DetailPage(canonicalKey: pair.canonicalKey)),
          ),
        ),
      ],
    );
  }

  Widget _buildFacets() {
    final pal = AveraThemeScope.paletteOf(context);
    const kinds = [
      ('tag', '标签'),
      ('user_tag', '我的标签'),
      ('series', '系列'),
      ('director', '导演'),
      ('studio', '片商'),
    ];
    final isUserTag = _facetKind == 'user_tag';
    final textScale = MediaQuery.textScalerOf(context).scale(1.0).clamp(1.0, 2.0);
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, AveraTokens.bottomSafe),
      children: [
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: Row(
            children: kinds.map((k) {
              return Padding(
                padding: const EdgeInsets.only(right: 8),
                child: GlassCapsule(
                  label: k.$2,
                  active: _facetKind == k.$1,
                  fontSize: 12,
                  onTap: () {
                    if (_facetKind == k.$1 && !_facetLoading && _facetError.isEmpty) {
                      return;
                    }
                    setState(() {
                      _facetKind = k.$1;
                      _facets = const [];
                      _facetError = '';
                      _facetHidden = false;
                      _facetLoading = true;
                    });
                    _loadFacets();
                  },
                ),
              );
            }).toList(),
          ),
        ),
        const SizedBox(height: 12),
        if (_facetLoading)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 42),
            child: Center(child: CircularProgressIndicator(color: pal.accent)),
          )
        else if (_facetError.isNotEmpty)
          AveraEmptyState(
            icon: Icons.error_outline_rounded,
            title: isUserTag ? '我的标签加载失败' : '分类加载失败',
            subtitle: _facetError,
            actionLabel: '重试',
            onAction: _loadFacets,
          )
        else if (isUserTag && _facetHidden)
          const AveraEmptyState(
            icon: Icons.lock_outline_rounded,
            title: '当前账号暂不可用我的标签',
            subtitle: '请使用正式账号登录，或确认服务端已支持个人标签。',
          )
        else if (_facets.isEmpty)
          isUserTag
              ? const AveraEmptyState(
                  icon: Icons.bookmark_border_rounded,
                  title: '还没有我的标签',
                  subtitle: '在影片详情页点「我的标签 ＋」即可添加仅自己可见的私有标签。',
                )
              : const AveraEmptyState(icon: Icons.category_outlined, title: '当前分类暂无条目')
        else
          LayoutBuilder(
            builder: (_, constraints) {
              final cols = (constraints.maxWidth < 360 || textScale >= 1.35) ? 2 : 3;
              final tileH = (58 * textScale).clamp(58.0, 98.0);
              return GridView.builder(
                shrinkWrap: true,
                physics: const NeverScrollableScrollPhysics(),
                itemCount: _facets.length,
                gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                  crossAxisCount: cols,
                  crossAxisSpacing: 8,
                  mainAxisSpacing: 8,
                  mainAxisExtent: tileH,
                ),
                itemBuilder: (_, i) {
                  final f = _facets[i];
                  final canOpenUserTag = isUserTag && f.id > 0;
                  final card = Container(
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                    decoration: BoxDecoration(
                      color: pal.card,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(
                        color: canOpenUserTag
                            ? pal.ink.withValues(alpha: 0.34)
                            : AveraTokens.stroke,
                      ),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Text(
                          f.name,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          '${f.count} 部',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 10, color: AveraTokens.textFaint),
                        ),
                      ],
                    ),
                  );
                  if (!canOpenUserTag) return card;
                  return GestureDetector(
                    onTap: () => _openUserTagLibrary(f),
                    behavior: HitTestBehavior.opaque,
                    child: card,
                  );
                },
              );
            },
          ),
      ],
    );
  }

  Widget _buildPoolAndRadar() {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    if (!app.isLoggedIn || !app.api.hasAuth || app.role.trim().toLowerCase() == 'demo') {
      return const Padding(
        padding: EdgeInsets.all(24),
        child: AveraEmptyState(
          icon: Icons.lock_outline_rounded,
          title: '登录后查看新收录与挑选',
          subtitle: '作品计数、预览图、来源与个人挑选状态仅对登录账号本人可见。',
        ),
      );
    }
    final channels = _poolChannels.isNotEmpty
        ? _poolChannels
        : const [
            PoolChannelInfo(channel: 'actor_radar', name: '演员雷达'),
            PoolChannelInfo(channel: 'userscript_import', name: '油猴导入'),
            PoolChannelInfo(channel: 'rss_forum', name: 'RSS/社区'),
            PoolChannelInfo(channel: 'quality_upgrade', name: '洗版推荐'),
            PoolChannelInfo(channel: 'manual_mcp', name: '手动/MCP'),
          ];
    final reviewPendingCount = _poolCounts.present
        ? _poolCounts.review
        : (_poolSummary.available ? _poolSummary.review : 0);
    PoolChannelInfo? activeBucket;
    for (final c in channels) {
      if (c.channel == _poolChannel) {
        activeBucket = c;
        break;
      }
    }
    int stateBadge(String key) {
      if (_poolCounts.present) return _poolCounts.countForState(key);
      if (_poolSummary.available) {
        return switch (key) {
          'review' => _poolSummary.review,
          'recent' => _poolSummary.recent,
          'wanted' => _poolSummary.wanted,
          'history' => _poolSummary.history,
          _ => 0,
        };
      }
      return 0;
    }

    final isFeedFilter = _poolChannel.isNotEmpty && activeBucket == null;
    const states = [
      ('review', '待挑选'),
      ('recent', '新收录'),
      ('wanted', '想看'),
      ('deferred', '稍后决定'),
      ('fulfilled', '已入库'),
      ('history', '历史'),
    ];
    final emptyTitle = switch (_poolState) {
      'recent' => '暂无新收录条目',
      'wanted' => '暂无想看条目',
      'deferred' => '暂无稍后决定的条目',
      'fulfilled' => '暂无已入库条目',
      'needs_review' => '暂无冲突待核对记录',
      'history' => '暂无历史记录',
      _ => '暂无待挑选条目',
    };

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, AveraTokens.bottomSafe),
      children: [
        // State tabs (new converged selection states)
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: Row(
            children: [
              for (final s in states)
                Padding(
                  padding: const EdgeInsets.only(right: 6),
                  child: GlassCapsule(
                    label: () {
                      final n = stateBadge(s.$1);
                      return n > 0 ? '${s.$2} ($n)' : s.$2;
                    }(),
                    active: _poolState == s.$1 || (_poolState.isEmpty && s.$1 == 'review'),
                    fontSize: 11.5,
                    padH: 10,
                    padV: 6,
                    onTap: () {
                      _lastSwipeAutoItemId = null;
                      _stopReviewPoll();
                      setState(() {
                        _poolState = s.$1;
                        _poolOffset = 0;
                        _selectedPoolIds.clear();
                      });
                      _loadPoolAndRadar();
                    },
                  ),
                ),
              if (_poolState == 'needs_review')
                Padding(
                  padding: const EdgeInsets.only(right: 6),
                  child: GlassCapsule(
                    label: '冲突待核对',
                    active: true,
                    fontSize: 11.5,
                    padH: 10,
                    padV: 6,
                    onTap: () {
                      _lastSwipeAutoItemId = null;
                      _stopReviewPoll();
                      setState(() {
                        _poolState = 'review';
                        _poolOffset = 0;
                        _selectedPoolIds.clear();
                      });
                      _loadPoolAndRadar();
                    },
                  ),
                ),
            ],
          ),
        ),
        const SizedBox(height: 8),
        // Source filters
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: Row(
            children: [
              Padding(
                padding: const EdgeInsets.only(right: 6),
                child: GlassCapsule(
                  label: reviewPendingCount > 0 ? '全部来源 ($reviewPendingCount)' : '全部来源',
                  active: _poolChannel.isEmpty,
                  fontSize: 11,
                  padH: 9,
                  padV: 5,
                  onTap: () {
                    _lastSwipeAutoItemId = null;
                    _stopReviewPoll();
                    setState(() {
                      _poolChannel = '';
                      _selectedSourceLabel = '';
                      _selectedSourceFromServer = '';
                      _poolOffset = 0;
                      _selectedPoolIds.clear();
                    });
                    _loadPoolAndRadar();
                  },
                ),
              ),
              for (final ch in channels)
                Padding(
                  padding: const EdgeInsets.only(right: 6),
                  child: Opacity(
                    opacity: ch.enabled ? 1.0 : 0.45,
                    child: GlassCapsule(
                      label: '${ch.name}${ch.pendingCount > 0 ? " (${ch.pendingCount})" : ""}',
                      icon: ch.isAutoPush ? Icons.bolt_rounded : null,
                      active: _poolChannel == ch.channel,
                      fontSize: 11,
                      padH: 9,
                      padV: 5,
                      onTap: () {
                        _lastSwipeAutoItemId = null;
                        _stopReviewPoll();
                        setState(() {
                          _poolChannel = ch.channel;
                          _selectedSourceLabel = '';
                          _selectedSourceFromServer = '';
                          _poolOffset = 0;
                          _selectedPoolIds.clear();
                        });
                        _loadPoolAndRadar();
                      },
                    ),
                  ),
                ),
            ],
          ),
        ),
        const SizedBox(height: 8),
        // View & management actions (swipe / batch / tombstones / source management)
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: Row(
            children: [
              GlassCapsule(
                label: _swipeMode ? '卡片列表' : '滑卡挑选',
                active: _swipeMode,
                fontSize: 11,
                padH: 9,
                padV: 5,
                onTap: () => setState(() {
                  _swipeMode = !_swipeMode;
                  if (_swipeMode) {
                    _batchMode = false;
                    _selectedPoolIds.clear();
                    _lastSwipeAutoItemId = null;
                  } else {
                    _lastSwipeAutoItemId = null;
                    _stopReviewPoll();
                  }
                }),
              ),
              const SizedBox(width: 6),
              GlassCapsule(
                label: _batchMode ? '退出多选' : '批量挑选',
                active: _batchMode,
                fontSize: 11,
                padH: 9,
                padV: 5,
                onTap: () => setState(() {
                  _batchMode = !_batchMode;
                  _swipeMode = false;
                  _lastSwipeAutoItemId = null;
                  _stopReviewPoll();
                  if (!_batchMode) _selectedPoolIds.clear();
                }),
              ),
              const SizedBox(width: 6),
              GlassCapsule(
                label: '已跳过记录',
                icon: Icons.block_rounded,
                fontSize: 11,
                padH: 9,
                padV: 5,
                onTap: _openTombstonesSheet,
              ),
              const SizedBox(width: 6),
              GlassCapsule(
                label: '关注查缺',
                icon: Icons.collections_bookmark_outlined,
                fontSize: 11,
                padH: 9,
                padV: 5,
                onTap: _openRadarShelf,
              ),
              const SizedBox(width: 6),
              GlassCapsule(
                label: '追更来源',
                icon: Icons.tune_rounded,
                fontSize: 11,
                padH: 9,
                padV: 5,
                onTap: _openSourcesSheet,
              ),
            ],
          ),
        ),
        // Active real-feed filter bar (never exposes raw feed key or strategy controls)
        if (isFeedFilter) ...[
          const SizedBox(height: 10),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: pal.ink.withValues(alpha: 0.35), width: 0.75),
            ),
            child: Wrap(
              spacing: 8,
              runSpacing: 6,
              alignment: WrapAlignment.spaceBetween,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text(
                  '当前订阅源：$_activeFeedDisplayLabel',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                GlassCapsule(
                  label: '清除筛选',
                  icon: Icons.close_rounded,
                  fontSize: 11,
                  padH: 9,
                  padV: 5,
                  onTap: () {
                    _lastSwipeAutoItemId = null;
                    _stopReviewPoll();
                    setState(() {
                      _poolChannel = '';
                      _selectedSourceLabel = '';
                      _selectedSourceFromServer = '';
                      _poolOffset = 0;
                      _selectedPoolIds.clear();
                    });
                    _loadPoolAndRadar();
                  },
                ),
              ],
            ),
          ),
        ]
        // Active bucket status bar + admin strategy trigger
        else if (activeBucket?.readOnly == true)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 12),
            child: Text(
              '历史批量导入。没有足够的记录确定来源，条目和选择都保留。',
              style: TextStyle(color: AveraTokens.textDim),
            ),
          )
        else if (activeBucket != null) ...[
          const SizedBox(height: 10),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: pal.ink.withValues(alpha: 0.28), width: 0.75),
            ),
            child: Row(
              children: [
                Icon(
                  activeBucket.isAutoPush ? Icons.bolt_rounded : Icons.fact_check_outlined,
                  size: 16,
                  color: pal.ink,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '${activeBucket.name} · ${activeBucket.isAutoPush ? "自动加入想看" : "人工挑选模式"}',
                        style: const TextStyle(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w600,
                          color: AveraTokens.textPrimary,
                        ),
                      ),
                      Text(
                        '待挑选 ${activeBucket.pendingCount} · 想看 ${activeBucket.wantedCount}${activeBucket.enabled ? "" : " · 已停用"}',
                        style: const TextStyle(
                          fontSize: 11,
                          color: AveraTokens.textFaint,
                          fontFeatures: [FontFeature.tabularFigures()],
                        ),
                      ),
                    ],
                  ),
                ),
                if (app.isAdmin)
                  GlassCapsule(
                    label: '策略设置',
                    icon: Icons.tune_rounded,
                    fontSize: 11,
                    padH: 10,
                    padV: 5,
                    onTap: () => _openChannelStrategySheet(activeBucket!),
                  ),
              ],
            ),
          ),
        ],
        // Batch action bar when multi-select mode is active
        if (_batchMode && _poolItems.isNotEmpty) ...[
          const SizedBox(height: 10),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
            decoration: BoxDecoration(
              color: pal.cardHi,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: pal.ink.withValues(alpha: 0.4)),
            ),
            child: Wrap(
              spacing: 6,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                GestureDetector(
                  onTap: () {
                    final selectableIds = _poolItems
                        .map(_parseSelectionCard)
                        .where((d) => d.id > 0 && !d.isHistoricalLocked)
                        .map((d) => d.id)
                        .toList();
                    setState(() {
                      if (selectableIds.isNotEmpty &&
                          selectableIds.every(_selectedPoolIds.contains)) {
                        _selectedPoolIds.clear();
                      } else {
                        _selectedPoolIds
                          ..clear()
                          ..addAll(selectableIds);
                      }
                    });
                  },
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 4),
                    child: Builder(
                      builder: (_) {
                        final selectableCount = _poolItems
                            .map(_parseSelectionCard)
                            .where((d) => d.id > 0 && !d.isHistoricalLocked)
                            .length;
                        final allPicked = selectableCount > 0 && _selectedPoolIds.length == selectableCount;
                        return Text(
                          allPicked ? '取消全选' : '全选 ($selectableCount)',
                          style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: pal.ink),
                        );
                      },
                    ),
                  ),
                ),
                GlassCapsule(
                  label: '批量想看 (${_selectedPoolIds.length})',
                  active: _selectedPoolIds.isNotEmpty,
                  fontSize: 11,
                  padH: 9,
                  padV: 5,
                  onTap: () => _batchDecidePool('want'),
                ),
                GlassCapsule(
                  label: '批量稍后',
                  fontSize: 11,
                  padH: 9,
                  padV: 5,
                  onTap: () => _batchDecidePool('defer'),
                ),
                GlassCapsule(
                  label: '批量跳过',
                  fontSize: 11,
                  padH: 9,
                  padV: 5,
                  onTap: () => _batchDecidePool('tombstone'),
                ),
              ],
            ),
          ),
        ],
        const SizedBox(height: 12),
        if (app.isLoggedIn && (_radarLoaded || _radarUnavailable)) ...[
          _buildRadarFollowsSection(pal),
          const SizedBox(height: 14),
        ],
        CandidateLists(onOpenDownloads: _openDownloadCenter),
        SectionHead(
          title: activeBucket != null
              ? '${activeBucket.name} · ${_stateDisplayName(_poolState)}'
              : (isFeedFilter
                  ? '$_activeFeedDisplayLabel · ${_stateDisplayName(_poolState)}'
                  : '${_stateDisplayName(_poolState)} · 全部来源'),
          count: '$_poolTotal 条',
        ),
        TextField(
          controller: _poolSearch,
          maxLength: 96,
          textInputAction: TextInputAction.search,
          onSubmitted: (_) => _queryPool(),
          decoration: InputDecoration(
            hintText: '搜番号、片名或演员',
            counterText: '',
            prefixIcon: IconButton(icon: const Icon(Icons.search), tooltip: '搜索', onPressed: () => _queryPool()),
            suffixIcon: _poolQuery.isEmpty
                ? null
                : IconButton(
                    icon: const Icon(Icons.close),
                    tooltip: '清空',
                    onPressed: () {
                      _poolSearch.clear();
                      _queryPool();
                    },
                  ),
          ),
        ),
        if (_poolTotal > 36 || _poolOffset > 0)
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              TextButton(
                onPressed: _poolOffset > 0 ? () => _queryPool(offset: _poolOffset - 36) : null,
                child: const Text('上一页'),
              ),
              Text('第 ${_poolOffset ~/ 36 + 1} 页'),
              TextButton(
                onPressed: _poolOffset + 36 < _poolTotal ? () => _queryPool(offset: _poolOffset + 36) : null,
                child: const Text('下一页'),
              ),
            ],
          ),
        const SizedBox(height: 8),
        if (_poolItems.isEmpty)
          AveraEmptyState(
            icon: Icons.inbox_outlined,
            title: emptyTitle,
            subtitle: '可信订阅命中会先收录作品档案，再在此处查看资料并决定想看、稍后决定或跳过。',
          )
        else if (_swipeMode)
          _buildSelectionSwipeDeck(pal)
        else
          for (final item in _poolItems) _buildSelectionItemCard(pal, item),
      ],
    );
  }

  String _fmtRadarTime(dynamic raw) {
    final dt = raw is num && raw > 0
        ? DateTime.fromMillisecondsSinceEpoch(raw > 1e11 ? raw.toInt() : (raw * 1000).round())
        : (raw is String && raw.trim().isNotEmpty ? DateTime.tryParse(raw.trim())?.toLocal() : null);
    if (dt == null) return '';
    String p(int n) => n.toString().padLeft(2, '0');
    final md = '${p(dt.month)}-${p(dt.day)} ${p(dt.hour)}:${p(dt.minute)}';
    return dt.year == DateTime.now().year ? md : '${dt.year}-$md';
  }

  void _openRadarShelf() {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth || app.role.trim().toLowerCase() == 'demo') {
      return;
    }
    Navigator.of(context)
        .push(MaterialPageRoute(builder: (_) => const RadarShelfPage()))
        .then((_) {
      if (mounted && _seg == 5) {
        _loadPoolAndRadar();
      }
    });
  }

  void _openDownloadCenter() {
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth || app.role.trim().toLowerCase() == 'demo') {
      return;
    }
    Navigator.of(context)
        .push(MaterialPageRoute(builder: (_) => const DownloadCenterPage()))
        .then((_) {
      if (mounted && _seg == 5) {
        _downloadChoicesAttempted = false;
        _loadPoolAndRadar();
      }
    });
  }

  void _openStoredLinks() {
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn ||
        !app.api.hasAuth ||
        !app.canDownload ||
        app.role.trim().toLowerCase() == 'demo' ||
        _downloadChoices?.linkShelf != true) {
      return;
    }
    Navigator.of(context)
        .push(MaterialPageRoute(builder: (_) => StoredLinksPage(initialChoices: _downloadChoices)))
        .then((_) {
      if (mounted && _seg == 5) {
        _downloadChoicesAttempted = false;
        _loadPoolAndRadar();
      }
    });
  }

  Future<void> _savePoolLink(
    int id,
    String ck,
    String title,
    List<({String uri, String label, String sizeText})> entries,
  ) async {
    if (_poolSaving || entries.isEmpty) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn ||
        !app.api.hasAuth ||
        !app.canDownload ||
        app.role.trim().toLowerCase() == 'demo' ||
        _downloadChoices?.linkShelf != true) {
      return;
    }
    final owner = _scopeKey(app);
    bool sameOwner() {
      if (!mounted) return false;
      final cur = AveraAppScope.of(context);
      return cur.isLoggedIn &&
          cur.api.hasAuth &&
          cur.canDownload &&
          owner == _scopeKey(cur) &&
          _downloadChoices?.linkShelf == true;
    }

    String? selectedUri;
    if (entries.length == 1) {
      selectedUri = entries.first.uri;
    } else {
      final pal = AveraThemeScope.paletteOf(context);
      String? picked = entries.first.uri;
      selectedUri = await showModalBottomSheet<String>(
        context: context,
        useSafeArea: true,
        isScrollControlled: true,
        backgroundColor: pal.bgRaised,
        shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
        ),
        builder: (sheet) => StatefulBuilder(
          builder: (sheet, change) {
            final sheetApp = AveraAppScope.of(sheet);
            if (!mounted ||
                !sheetApp.isLoggedIn ||
                !sheetApp.api.hasAuth ||
                !sheetApp.canDownload ||
                owner != _scopeKey(sheetApp)) {
              return Padding(
                padding: EdgeInsets.fromLTRB(20, 20, 20, 20 + MediaQuery.viewPaddingOf(sheet).bottom),
                child: TextButton(
                  onPressed: () => Navigator.pop(sheet),
                  child: const Text('账号已切换，返回列表'),
                ),
              );
            }
            return SingleChildScrollView(
              padding: EdgeInsets.fromLTRB(20, 18, 20, 20 + MediaQuery.viewPaddingOf(sheet).bottom),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const Text(
                    '保存链接到下载中心',
                    style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: AveraTokens.textPrimary),
                  ),
                  const SizedBox(height: 6),
                  const Text(
                    '仅保存所选链接到「已存链接」，尚未下载，也不会改动当前条目的挑选状态。',
                    style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim, height: 1.4),
                  ),
                  const SizedBox(height: 10),
                  for (final (i, entry) in entries.indexed)
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      leading: Icon(
                        picked == entry.uri ? Icons.check_circle : Icons.radio_button_unchecked,
                        color: picked == entry.uri ? pal.ink : AveraTokens.textFaint,
                      ),
                      title: Text(
                        '${i + 1}. ${_resourceName(entry.uri, label: entry.label, sizeText: entry.sizeText)}',
                        maxLines: 3,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary),
                      ),
                      onTap: () => change(() => picked = entry.uri),
                    ),
                  const SizedBox(height: 12),
                  FilledButton(
                    style: FilledButton.styleFrom(backgroundColor: pal.accent, foregroundColor: pal.onAccent),
                    onPressed: picked == null ? null : () => Navigator.pop(sheet, picked),
                    child: const Text('保存这条链接'),
                  ),
                ],
              ),
            );
          },
        ),
      );
    }

    if (selectedUri == null || selectedUri.isEmpty || !mounted || !sameOwner() || _poolSaving) return;
    _poolSaving = true;
    final saveSeq = ++_poolSaveSeq;
    try {
      final activeApp = AveraAppScope.of(context);
      await activeApp.api.saveDownloadLink(
        selectedUri: selectedUri,
        itemId: id > 0 ? id : null,
        canonicalKey: ck,
        title: title,
        origin: 'discovery',
      );
      if (!sameOwner()) return;
      _poolNote(
        '链接已保存，尚未下载',
        action: SnackBarAction(label: '去查看', onPressed: _openStoredLinks),
      );
    } catch (_) {
      if (sameOwner()) {
        _poolNote('保存链接失败，请稍后重试');
      }
    } finally {
      if (saveSeq == _poolSaveSeq) _poolSaving = false;
    }
  }

  Widget _buildRadarFollowsSection(AveraPalette pal) {
    final app = AveraAppScope.of(context);
    final canOpenShelf =
        app.isLoggedIn && app.api.hasAuth && app.role.trim().toLowerCase() != 'demo';
    const kinds = {'actor': '演员', 'keyword': '关键词', 'series': '系列', 'studio': '片商', 'creator': '创作者', 'director': '导演', 'anime': '动画'};
    final total = _radarFollows.length;
    final canFold = !_radarUnavailable && total > 3;
    final visible = _radarFollows.take(_radarLimit);
    final hidden = total - visible.length;
    Widget badge(String text, Color color) => Container(
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
          decoration: BoxDecoration(color: pal.cardHi, borderRadius: BorderRadius.circular(6)),
          child: Text(text, style: TextStyle(fontSize: 10.5, fontWeight: FontWeight.w500, color: color)),
        );
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      SizedBox(
        width: double.infinity,
        child: Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          spacing: 8,
          runSpacing: 6,
          children: [
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Text(
                  '追更关注',
                  style: TextStyle(
                    fontSize: AveraTokens.tTitle - 1,
                    fontWeight: FontWeight.bold,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                if (!_radarUnavailable) ...[
                  const SizedBox(width: 6),
                  Text(
                    '$total 项',
                    style: const TextStyle(
                      fontSize: 11,
                      color: AveraTokens.textFaint,
                    ),
                  ),
                ],
              ],
            ),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                if (canOpenShelf)
                  GlassCapsule(
                    label: '下载中心',
                    icon: Icons.downloading_outlined,
                    fontSize: 11,
                    padH: 9,
                    padV: 4,
                    onTap: _openDownloadCenter,
                  ),
                if (_radarUnavailable)
                  GlassCapsule(label: '刷新', fontSize: 11, padH: 9, padV: 4, onTap: _loadPoolAndRadar)
                else if (canFold)
                  GlassCapsule(
                    label: _radarLimit > 3 ? '收起' : '展开',
                    fontSize: 11,
                    padH: 9,
                    padV: 4,
                    onTap: () => setState(() => _radarLimit = _radarLimit > 3 ? 3 : 15),
                  ),
              ],
            ),
          ],
        ),
      ),
      const SizedBox(height: 6),
      if (_radarUnavailable)
        Container(
          width: double.infinity,
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          decoration: BoxDecoration(color: pal.card, borderRadius: BorderRadius.circular(12), border: Border.all(color: AveraTokens.stroke)),
          child: const Text('已关注暂不可用，请稍后刷新', style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
        )
      else if (total == 0)
        const Padding(
          padding: EdgeInsets.symmetric(vertical: 4),
          child: Text('暂未保存追更关注', style: TextStyle(fontSize: 12, color: AveraTokens.textFaint)),
        )
      else ...[
        ...visible.map((item) {
          final k = '${item['kind'] ?? ''}';
          final kind = kinds[k] ?? (k.isEmpty ? '' : '关注');
          final mode = switch ('${item['mode'] ?? ''}') { 'new_only' => '仅追新', 'full_backfill' => '含往期', _ => '' };
          final status = '${item['last_status'] ?? ''}';
          final fetched = (item['last_fetched'] as num?)?.toInt() ?? 0;
          final added = (item['last_added'] as num?)?.toInt() ?? 0;
          final attempt = _fmtRadarTime(item['last_attempt']);
          final sync = _fmtRadarTime(item['last_sync']);
          final counts = fetched > 0 ? '拉取 $fetched 条，新增 $added 条' : '新增 $added 条';
          final (resultText, resultColor) = switch (status) {
            'never' => ('未检查 · 可定时或手动更新', AveraTokens.textFaint),
            'ok' => (fetched <= 0 && added <= 0 ? '上次完成 · 0 条' : '上次完成 · $counts', AveraTokens.textDim),
            'error' when fetched > 0 || added > 0 => ('上次部分结果 · $counts', pal.ink),
            'error' => ('上次检查失败', AveraTokens.danger),
            _ => ('', AveraTokens.textDim),
          };
          final timeText = [
            if (status != 'never' && attempt.isNotEmpty && (status == 'error' || sync.isEmpty || attempt != sync)) '最近尝试 $attempt',
            if (status != 'never' && sync.isNotEmpty) '上次完整成功 $sync',
          ].join(' · ');
          return Container(
            width: double.infinity,
            margin: const EdgeInsets.only(bottom: 6),
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
            decoration: BoxDecoration(color: pal.card, borderRadius: BorderRadius.circular(12), border: Border.all(color: AveraTokens.stroke, width: 0.75)),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Wrap(spacing: 6, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
                if (kind.isNotEmpty) badge(kind, pal.ink),
                Text('${item['target_value'] ?? ''}', maxLines: 2, overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary)),
                if (mode.isNotEmpty) badge(mode, AveraTokens.textDim),
              ]),
              if (resultText.isNotEmpty) Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(resultText, style: TextStyle(fontSize: 11.5, color: resultColor, fontFeatures: const [FontFeature.tabularFigures()])),
              ),
              if (timeText.isNotEmpty) Padding(
                padding: const EdgeInsets.only(top: 2),
                child: Text(timeText, style: const TextStyle(fontSize: 10.5, color: AveraTokens.textFaint, fontFeatures: [FontFeature.tabularFigures()])),
              ),
            ]),
          );
        }),
        if (hidden > 0)
          GestureDetector(
            onTap: () => setState(() => _radarLimit += 12),
            behavior: HitTestBehavior.opaque,
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: 6),
              child: Text('再看 ${hidden > 12 ? 12 : hidden} 项关注', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w500, color: pal.ink)),
            ),
          ),
      ],
    ]);
  }
}
