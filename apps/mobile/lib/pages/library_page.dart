import 'dart:async';
import 'dart:ui';
import 'package:flutter/material.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../widgets/tonight.dart';
import '../core/browse_options.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/fx.dart';
import '../widgets/glass_kit.dart';
import '../widgets/file_filter.dart';
import '../widgets/list_sheets.dart';
import '../widgets/hidden_metadata.dart';
import '../widgets/poster_card.dart';
import '../widgets/stills_wall.dart';
import '../widgets/transfer_tray.dart';
import 'detail_page.dart';
import 'discover_page.dart';
import 'my_dramas.dart';
import 'source_review.dart';

/// Core Page #2: Library Tab (pixel-for-pixel 1:1 from amane-hap LibraryTab.ets + BrowseGrid.ets).
///
/// Exact amane-hap 60th-revision visual baseline:
/// - Floating single-row 46px glass top bar (`BarStyle.STACK`):
///   Left glass pill (`媒体库` + unboxed `‹` + unboxed library name + unboxed `›`)
///   + right 42x42 search sphere + 3 independent glass pills (`排序` / `筛选` / fixed 58px `抽卡`/`抽卡中`)
/// - Floating `SearchLayer` sliding directly beneath header with ZERO grid layout jump
/// - Full-bleed virtualized `GridView` passing under the floating glass bar + two-finger pinch zoom (2–4 cols)
/// - Bottom-right floating 46x46 glass orb (`SwipeOrb`) + quick advanced filter / playlists launcher
class LibraryPage extends StatefulWidget {
  const LibraryPage({
    super.key,
    this.initialLibraryKey,
    this.initialGroupKey,
    this.initialGroupName,
    this.userTagId,
    this.userTagName,
    this.onOpenAdvancedFilter,
    this.onOpenPlaylists,
    this.onScrollDelta,
  });

  final String? initialLibraryKey;
  final String? initialGroupKey;
  final String? initialGroupName;
  final int? userTagId;
  final String? userTagName;
  final VoidCallback? onOpenAdvancedFilter;
  final VoidCallback? onOpenPlaylists;
  final ValueChanged<double>? onScrollDelta;

  @override
  State<LibraryPage> createState() => _LibraryPageState();
}

class _LibraryPageState extends State<LibraryPage> {
  final ScrollController _scrollCtrl = ScrollController();
  Timer? _searchDebounce;

  String _libraryKey = '';
  String _groupKey = '';
  String _groupName = '';
  List<Map<String, dynamic>> _smartGroups = const [];
  String _keyword = '';
  bool _searchOpen = false;
  bool _gachaMode = false;
  double _lastOffset = 0;

  // Unified sort & filters
  String _sort = 'recent';
  String _order = 'desc';
  String _stock = '';
  String _fState = '';
  String _fSub = '';
  String _fMosaic = '';
  String _fMulti = '';
  String _fMyRating = '';
  String _fScore = '';
  String _fYear = '';
  String _fAge = '';
  FileFilterState _fileFilter = const FileFilterState();

  List<MediaItem> _items = const [];
  List<Map<String, dynamic>> _gachaStills = const [];
  String? _gachaLibrary;
  int _gachaRevision = 0;
  int _pickSeq = 0;
  int _total = 0;
  bool _loading = true;
  bool _loadingMore = false;
  bool _userTagUnavailable = false;
  String _error = '';
  int _loadSeq = 0;
  int _poolSummarySeq = 0;
  int _poolSummaryReview = 0;
  int _poolSummaryRecent = 0;
  int _poolSummaryWanted = 0;
  int _poolSummaryIssues = 0;
  String _loadedScopeKey = '';

  bool get _isUserTagMode => (widget.userTagId ?? 0) > 0;

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.api.hasAuth ? 1 : 0}|${app.displayName}|${app.api.sessionKey}|${app.role}';

  bool _canUseSelectionHub(AveraAppState app) =>
      !_isUserTagMode &&
      app.isLoggedIn &&
      app.api.hasAuth &&
      app.role.trim().toLowerCase() != 'demo';

  @override
  void initState() {
    super.initState();
    _libraryKey = widget.initialLibraryKey ?? '';
    _groupKey = widget.initialGroupKey ?? '';
    _groupName = widget.initialGroupName ?? '';
    _scrollCtrl.addListener(_onScroll);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _load(reset: true);
      _loadPoolSummary();
      _loadSmartGroups();
    });
  }

  Future<void> _loadSmartGroups() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    try {
      final res = await app.api.getJson('/api/v1/groups', query: const {'include_previews': 'true'});
      if (!mounted) return;
      final list = ((res['items'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      setState(() => _smartGroups = list);
    } catch (_) {}
  }

  Future<void> _openSaveGroupDialog() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final hasAny = _filterCount > 0 || _libraryKey.isNotEmpty || _keyword.trim().isNotEmpty;
    if (!hasAny) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('请先选择媒体库或至少一个筛选条件后再保存分组')),
      );
      return;
    }
    final nameCtrl = TextEditingController(
      text: _keyword.trim().isNotEmpty
          ? _keyword.trim()
          : (_fMosaic == 'CRACKED'
              ? '破解精选'
              : (_fSub == '1' ? '中字精选' : (_libraryKey.isNotEmpty ? _currentLibName(app) : '我的分组'))),
    );
    var pinned = true;
    var saving = false;
    await showDialog<void>(
      context: context,
      builder: (dctx) => StatefulBuilder(
        builder: (dctx, setDlg) => AlertDialog(
          backgroundColor: AveraThemeScope.paletteOf(context).bgRaised,
          title: const Text('将当前筛选存为我的片单', style: TextStyle(fontSize: 16, color: AveraTokens.textPrimary)),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextField(
                controller: nameCtrl,
                style: const TextStyle(color: AveraTokens.textPrimary),
                decoration: const InputDecoration(
                  labelText: '片单名称',
                  hintText: '如：仅云端高分、本地破解',
                ),
              ),
              const SizedBox(height: 8),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('固定到首页展示', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                value: pinned,
                onChanged: (v) => setDlg(() => pinned = v),
              ),
            ],
          ),
          actions: [
            TextButton(onPressed: () => Navigator.of(dctx).pop(), child: const Text('取消')),
            FilledButton(
              onPressed: saving
                  ? null
                  : () async {
                      if (_groupKey.isNotEmpty) {
                        ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(content: Text('当前已在分组视图中，请先切回全库再新建分组')),
                        );
                        return;
                      }
                      if (_fMosaic.isNotEmpty || _fAge.isNotEmpty) {
                        ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(content: Text('马赛克或年龄筛选项暂不支持写入共享分组，请先清除后再保存')),
                        );
                        return;
                      }
                      final name = nameCtrl.text.trim();
                      if (name.isEmpty) return;
                      setDlg(() => saving = true);
                      try {
                        final lq = <String, String>{
                          if (_libraryKey.isNotEmpty) 'libs': _libraryKey,
                          if (_keyword.trim().isNotEmpty) 'q': _keyword.trim(),
                          if (_stock.isNotEmpty) 'stock': _stock,
                          if (_fState.isNotEmpty) 'state': _fState,
                          if (_fSub.isNotEmpty) 'sub': _fSub,
                          if (_fMulti.isNotEmpty) 'multi': _fMulti,
                          if (_fMyRating.isNotEmpty) 'myrating': _fMyRating,
                          if (_fScore.isNotEmpty) 'min_score': _fScore,
                          if (_fYear.isNotEmpty) 'year_from': _fYear,
                          if (_stock != 'missing') ..._fileFilter.toQueryParams(),
                        };
                        final filter = <String, dynamic>{
                          'library_query': lq,
                          if (_libraryKey.isNotEmpty) 'libraries': [_libraryKey],
                          if (_keyword.trim().isNotEmpty) 'q': _keyword.trim(),
                          if (_fState.isNotEmpty) 'state': _fState,
                          if (_fScore.isNotEmpty) 'min_score': double.tryParse(_fScore),
                          if (_fMulti == '1') 'multi_version': true,
                        };
                        await app.api.postJson('/api/v1/groups', body: {
                          'name': name,
                          'icon': '📁',
                          'pinned': pinned,
                          'visibility_mode': 'normal',
                          'default_sort': _sort,
                          'filter': filter,
                        });
                        if (dctx.mounted) Navigator.of(dctx).pop();
                        if (mounted) {
                          unawaited(_loadSmartGroups());
                          ScaffoldMessenger.of(context).showSnackBar(
                            SnackBar(content: Text(pinned ? '已保存分组「$name」并固定到首页' : '已保存分组「$name」')),
                          );
                        }
                      } catch (_) {
                        setDlg(() => saving = false);
                        if (mounted) {
                          ScaffoldMessenger.of(context).showSnackBar(
                            const SnackBar(content: Text('保存分组失败，请检查网络或权限')),
                          );
                        }
                      }
                    },
              child: Text(saving ? '保存中…' : '保存'),
            ),
          ],
        ),
      ),
    );
    nameCtrl.dispose();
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
      _stock = '';
      _fileFilter = const FileFilterState();
      _loadSeq++;
      _poolSummarySeq++;
      _poolSummaryReview = _poolSummaryRecent = _poolSummaryWanted = _poolSummaryIssues = 0;
      _gachaStills = const [];
      _items = const [];
      _total = 0;
      _error = '';
      _loadingMore = false;
      if (_isUserTagMode) {
        _loading = false;
        _userTagUnavailable = true;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted && Navigator.of(context).canPop()) {
            Navigator.of(context).pop();
          }
        });
      } else {
        _userTagUnavailable = false;
        _loading = app.isLoggedIn;
        if (app.isLoggedIn) {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (!mounted) return;
            _load(reset: true);
            _loadPoolSummary();
          });
        }
      }
    }
  }

  @override
  void didUpdateWidget(covariant LibraryPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.userTagId != oldWidget.userTagId) {
      _items = const [];
      _total = 0;
      _error = '';
      _userTagUnavailable = false;
      _load(reset: true);
      return;
    }
    if (widget.initialLibraryKey != oldWidget.initialLibraryKey &&
        widget.initialLibraryKey != null) {
      _pickLibrary(widget.initialLibraryKey!);
      _load(reset: true);
    }
  }

  @override
  void dispose() {
    _loadSeq++;
    _poolSummarySeq++;
    _searchDebounce?.cancel();
    _scrollCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadPoolSummary() async {
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    if (!_canUseSelectionHub(app)) {
      if (_poolSummaryReview != 0 ||
          _poolSummaryRecent != 0 ||
          _poolSummaryWanted != 0 ||
          _poolSummaryIssues != 0) {
        setState(() {
          _poolSummaryReview = _poolSummaryRecent = _poolSummaryWanted = _poolSummaryIssues = 0;
        });
      }
      return;
    }
    final seq = ++_poolSummarySeq;
    final scope = _scopeKey(app);
    try {
      final res = await app.api.getJson('/api/v1/pool/summary');
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (seq != _poolSummarySeq || scope != _scopeKey(curApp) || !_canUseSelectionHub(curApp)) {
        return;
      }
      int readInt(String key) => res[key] is num ? (res[key] as num).toInt() : 0;
      setState(() {
        _poolSummaryReview = readInt('review');
        _poolSummaryRecent = readInt('recent');
        _poolSummaryWanted = readInt('wanted');
        _poolSummaryIssues = readInt('issues');
      });
    } catch (_) {}
  }

  void _openSelectionView({String initialState = 'review'}) {
    final app = AveraAppScope.of(context);
    if (!_canUseSelectionHub(app)) return;
    Navigator.of(context)
        .push(
          MaterialPageRoute<void>(
            builder: (_) => DiscoverPage(
              initialTab: 5,
              initialPoolState: initialState,
              standaloneSelection: true,
            ),
          ),
        )
        .then((_) {
      if (mounted) _loadPoolSummary();
    });
  }

  void _openSourceManager() {
    final app = AveraAppScope.of(context);
    if (!_canUseSelectionHub(app)) return;
    Navigator.of(context)
        .push(MaterialPageRoute<void>(builder: (_) => const DiscoverPage(
          initialTab: 5, standaloneSelection: true, focusSources: true,
        )))
        .then((_) {
      if (mounted) _loadPoolSummary();
    });
  }

  void _onScroll() {
    FxBudget.markScroll();
    final cur = _scrollCtrl.offset;
    final delta = cur - _lastOffset;
    _lastOffset = cur;
    if (cur <= 28) {
      widget.onScrollDelta?.call(-999);
    } else if (delta.abs() > 2) {
      widget.onScrollDelta?.call(delta);
    }
    if (_gachaMode || _loadingMore || _items.length >= _total) return;
    if (_scrollCtrl.position.pixels >= _scrollCtrl.position.maxScrollExtent - 420) {
      _load(reset: false);
    }
  }

  int get _filterCount {
    var n = 0;
    for (final v in [
      if (!_isUserTagMode) _stock,
      _fState,
      _fSub,
      _fMosaic,
      _fMulti,
      _fMyRating,
      _fScore,
      _fYear,
      _fAge,
    ]) {
      if (v.isNotEmpty) n++;
    }
    if (_stock != 'missing') n += _fileFilter.activeCount;
    return n;
  }

  bool get _sortCustom => _sort != 'recent' || _order != 'desc';

  String _sortLabel() {
    for (final o in kLibrarySortOptions) {
      if (o.key == _sort) return o.label;
    }
    return '排序';
  }

  String _currentLibName(AveraAppState app) {
    if (_groupKey.isNotEmpty) return _groupName.isNotEmpty ? _groupName : _groupKey;
    if (_libraryKey.isEmpty) return '全部';
    for (final lib in app.libraries) {
      if (lib.libraryKey == _libraryKey) return lib.name;
    }
    return _libraryKey;
  }

  void _pickLibrary(String key) {
    _libraryKey = key;
    _groupKey = '';
    _groupName = '';
    if (key.isNotEmpty && _stock == 'missing') _stock = '';
  }

  void _cycleLibrary(AveraAppState app, int dir) {
    final keys = ['', ...app.libraries.map((l) => l.libraryKey)];
    if (keys.length <= 1) return;
    final cur = _groupKey.isNotEmpty ? 0 : keys.indexOf(_libraryKey);
    final next = (cur + dir).clamp(0, keys.length - 1);
    if (_groupKey.isEmpty && next == cur) return;
    setState(() => _pickLibrary(keys[next]));
    _load(reset: true);
  }

  bool _canSwipeLib(AveraAppState app, int dir) {
    final keys = ['', ...app.libraries.map((l) => l.libraryKey)];
    if (keys.length <= 1) return false;
    final cur = keys.indexOf(_libraryKey);
    if (dir < 0) return cur > 0;
    return cur >= 0 && cur < keys.length - 1;
  }

  Future<void> _load({required bool reset}) async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    _loadedScopeKey = reqScope;
    if (!app.isLoggedIn || (_isUserTagMode && !app.api.hasAuth)) {
      _loadSeq++;
      setState(() {
        _loading = false;
        _loadingMore = false;
        _items = const [];
        _gachaStills = const [];
        _total = 0;
        _userTagUnavailable = _isUserTagMode;
      });
      return;
    }
    if (_gachaMode && !_isUserTagMode) {
      await _loadGacha(app, reqScope);
      return;
    }
    _gachaStills = const [];
    if (!reset && _loadingMore) return;
    final reqSeq = ++_loadSeq;
    if (reset) {
      setState(() {
        _loading = _items.isEmpty;
        _loadingMore = false;
        _userTagUnavailable = false;
        _error = '';
      });
    } else {
      setState(() => _loadingMore = true);
    }

    try {
      final offset = reset ? 0 : _items.length;
      final params = <String, String>{
        'sort': _sort,
        'order': _order,
        'offset': '$offset',
        'limit': '36',
        if (_isUserTagMode) 'facet_kind': 'user_tag_id',
        if (_isUserTagMode) 'facet_name': '${widget.userTagId}',
        if (!_isUserTagMode && _groupKey.isNotEmpty) 'group_key': _groupKey,
        if (!_isUserTagMode && _groupKey.isEmpty && _libraryKey.isNotEmpty) 'library_key': _libraryKey,
        if (_keyword.isNotEmpty) 'q': _keyword,
        if (!_isUserTagMode && _stock.isNotEmpty) 'stock': _stock,
        if (_fState.isNotEmpty) 'state': _fState,
        if (_fSub.isNotEmpty) 'sub': _fSub,
        if (_fMosaic.isNotEmpty) 'mosaic': _fMosaic,
        if (_fMulti.isNotEmpty) 'multi': _fMulti,
        if (_fMyRating.isNotEmpty) 'myrating': _fMyRating,
        if (_fScore.isNotEmpty) 'score': _fScore,
        if (_fYear.isNotEmpty) 'year': _fYear,
        if (_fAge.isNotEmpty) 'age': _fAge,
        if (_stock != 'missing') ..._fileFilter.toQueryParams(),
      };
      final page = await app.api.listCatalogItems(params);
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (reqSeq != _loadSeq ||
          _scopeKey(curApp) != reqScope ||
          !curApp.isLoggedIn) {
        return;
      }
      setState(() {
        _items = reset ? page.items : [..._items, ...page.items];
        _total = page.total;
        _loading = false;
        _loadingMore = false;
        _userTagUnavailable = false;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (reqSeq != _loadSeq || _scopeKey(curApp) != reqScope) return;
      if (_isUserTagMode &&
          (e.statusCode == 401 || e.statusCode == 403 || e.statusCode == 404)) {
        setState(() {
          _items = const [];
          _total = 0;
          _error = '';
          _userTagUnavailable = true;
          _loading = false;
          _loadingMore = false;
        });
        return;
      }
      setState(() {
        _error = '请检查网络连接后重试';
        _loading = false;
        _loadingMore = false;
      });
    } catch (e) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (reqSeq != _loadSeq || _scopeKey(curApp) != reqScope) return;
      setState(() {
        _error = '$e';
        _loading = false;
        _loadingMore = false;
      });
    }
  }

  Future<void> _loadGacha(AveraAppState app, String scope) async {
    final seq = ++_loadSeq;
    final library = _libraryKey;
    bool current() => mounted && seq == _loadSeq && _gachaMode &&
        library == _libraryKey && _scopeKey(app) == scope && app.isLoggedIn;
    setState(() {
      if (_gachaLibrary != library) _gachaStills = const [];
      _gachaLibrary = library;
      _loading = _gachaStills.isEmpty;
      _loadingMore = false;
      _error = '';
    });
    try {
      final data = await app.api.getJson('/api/v1/stills', query: {
        'scope': library.isEmpty ? 'all' : 'library',
        if (library.isNotEmpty) 'name': library,
        'limit': '30',
      });
      if (!current()) return;
      final rawItems = data['items'];
      final rows = (rawItems is List ? rawItems : const [])
          .whereType<Map<String, dynamic>>()
          .where((row) => (row['url'] as String?)?.trim().isNotEmpty ?? false)
          .toList();
      setState(() {
        _gachaStills = rows;
        _gachaRevision++;
        _loading = false;
      });
    } catch (e) {
      if (!current()) return;
      final denied = e is ApiException && (e.statusCode == 401 || e.statusCode == 403);
      setState(() {
        if (denied) _gachaStills = const [];
        _error = denied ? '请确认当前账号可以访问这个媒体库' : '暂时连不上剧照库，请稍后再试';
        _loading = false;
      });
      if (_gachaStills.isNotEmpty && mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('暂时没能换一批，已保留原来的剧照。下拉可重试。')),
        );
      }
    }
  }

  Future<void> _openStill(AveraAppState app, Map<String, dynamic> row) async {
    final pick = ++_pickSeq;
    final seq = _loadSeq;
    final scope = _scopeKey(app);
    var ck = (row['canonical_key'] as String?)?.trim() ?? '';
    final id = row['id'];
    // Older servers only returned the item ID. Resolve it on tap, never by number.
    if (ck.isEmpty && id is int && id > 0) {
      try {
        final item = await app.api.getJson('/api/user/item/$id');
        if (item['id'] == id) ck = (item['canonical_key'] as String?)?.trim() ?? '';
      } on Exception {
        // Keep the wall available and let the user retry this one item.
      }
    }
    if (!mounted || pick != _pickSeq || seq != _loadSeq || scope != _scopeKey(app) ||
        !_gachaStills.contains(row)) {
      return;
    }
    if (ck.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('这张剧照的影片暂时打不开，点图可重试。')),
      );
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => DetailPage(canonicalKey: ck)),
    );
  }

  void _openLibPicker(AveraAppState app) {
    final pal = AveraThemeScope.paletteOf(context);
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      useSafeArea: true,
      isScrollControlled: true,
      builder: (ctx) => DecoratedBox(
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
          border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
        ),
        child: SafeArea(
          top: false,
          minimum: const EdgeInsets.only(bottom: 12),
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(16),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  '按库浏览',
                  style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    VelvetChip(
                      label: '全部',
                      active: _libraryKey.isEmpty && _groupKey.isEmpty,
                      onTap: () {
                        Navigator.of(ctx).pop();
                        setState(() {
                          _libraryKey = '';
                          _groupKey = '';
                          _groupName = '';
                        });
                        _load(reset: true);
                      },
                    ),
                    for (final lib in app.libraries)
                      VelvetChip(
                        label: '${lib.name} (${lib.count})',
                        active: _groupKey.isEmpty && _libraryKey == lib.libraryKey,
                        onTap: () {
                          Navigator.of(ctx).pop();
                          setState(() {
                            _groupKey = '';
                            _groupName = '';
                            _pickLibrary(lib.libraryKey);
                          });
                          _load(reset: true);
                        },
                      ),
                    if (app.isLoggedIn)
                      VelvetChip(
                        label: '我的短剧',
                        onTap: () {
                          Navigator.of(ctx).pop();
                          Navigator.of(context).push(
                            MaterialPageRoute<void>(builder: (_) => const MyDramasPage()),
                          );
                        },
                      ),
                  ],
                ),
                if (_smartGroups.isNotEmpty) ...[
                  const SizedBox(height: 16),
                  const Text(
                    '我的片单（动态筛选）',
                    style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                  ),
                  const SizedBox(height: 8),
                  for (final g in _smartGroups)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 6),
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                        decoration: BoxDecoration(
                          color: _groupKey == '${g['group_key']}' ? pal.accent.withValues(alpha: 0.2) : pal.card,
                          borderRadius: BorderRadius.circular(10),
                          border: Border.all(
                            color: _groupKey == '${g['group_key']}' ? pal.accent : AveraTokens.stroke,
                            width: 0.75,
                          ),
                        ),
                        child: Row(
                          children: [
                            Expanded(
                              child: GestureDetector(
                                onTap: () {
                                  Navigator.of(ctx).pop();
                                  setState(() {
                                    _libraryKey = '';
                                    _groupKey = '${g['group_key']}';
                                    _groupName = '${g['name'] ?? g['group_key']}';
                                  });
                                  _load(reset: true);
                                },
                                child: Text(
                                  '${g['name'] ?? g['group_key']} (${g['item_count'] ?? 0})',
                                  style: TextStyle(
                                    fontSize: 13,
                                    color: _groupKey == '${g['group_key']}' ? pal.ink : AveraTokens.textPrimary,
                                  ),
                                ),
                              ),
                            ),
                            if (app.isAdmin) ...[
                              TextButton(
                                style: TextButton.styleFrom(
                                  visualDensity: VisualDensity.compact,
                                  padding: const EdgeInsets.symmetric(horizontal: 8),
                                ),
                                onPressed: () async {
                                  final gkey = '${g['group_key']}';
                                  final nextPinned = g['pinned'] == false;
                                  try {
                                    await app.api.putJson('/api/v1/groups/${Uri.encodeComponent(gkey)}',
                                        body: {'pinned': nextPinned});
                                    await _loadSmartGroups();
                                    if (ctx.mounted) Navigator.of(ctx).pop();
                                  } catch (_) {
                                    if (mounted) {
                                      ScaffoldMessenger.of(context).showSnackBar(
                                        const SnackBar(content: Text('更新分组固定状态失败，请检查权限')),
                                      );
                                    }
                                  }
                                },
                                child: Text(
                                  g['pinned'] != false ? '已固首页' : '固到首页',
                                  style: TextStyle(
                                    fontSize: 11.5,
                                    color: g['pinned'] != false ? pal.ink : AveraTokens.textDim,
                                  ),
                                ),
                              ),
                              IconButton(
                                icon: const Icon(Icons.delete_outline_rounded, size: 17, color: Color(0xFFFF7A7A)),
                                visualDensity: VisualDensity.compact,
                                onPressed: () async {
                                  final gkey = '${g['group_key']}';
                                  final gname = '${g['name'] ?? gkey}';
                                  final confirmed = await showDialog<bool>(
                                    context: ctx,
                                    builder: (dctx) => AlertDialog(
                                      title: Text('删除共享分组「$gname」'),
                                      content: const Text('删除后仅移除该分组规则，不会删除片库中的影片。确定删除？'),
                                      actions: [
                                        TextButton(onPressed: () => Navigator.of(dctx).pop(false), child: const Text('取消')),
                                        FilledButton(onPressed: () => Navigator.of(dctx).pop(true), child: const Text('确认删除')),
                                      ],
                                    ),
                                  );
                                  if (confirmed != true) return;
                                  try {
                                    await app.api.deleteJson('/api/v1/groups/${Uri.encodeComponent(gkey)}');
                                    if (_groupKey == gkey && mounted) {
                                      setState(() {
                                        _groupKey = '';
                                        _groupName = '';
                                      });
                                      _load(reset: true);
                                    }
                                    await _loadSmartGroups();
                                    if (ctx.mounted) Navigator.of(ctx).pop();
                                  } catch (_) {
                                    if (mounted) {
                                      ScaffoldMessenger.of(context).showSnackBar(
                                        const SnackBar(content: Text('删除分组失败，请检查管理员权限')),
                                      );
                                    }
                                  }
                                },
                              ),
                            ],
                          ],
                        ),
                      ),
                    ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }

  void _openSortSheet() {
    showAveraSortSheet(
      context,
      options: kLibrarySortOptions,
      current: _sort,
      order: _order,
      onChanged: (k, o) {
        setState(() {
          _sort = k;
          _order = o;
        });
        _load(reset: true);
      },
    );
  }

  void _openFilterSheet() {
    final app = AveraAppScope.of(context);
    final scope = _scopeKey(app);
    final fileFilterKey = GlobalKey<FileFilterSectionState>();
    Future<int>? hiddenCount;
    Future<int> countHidden() async {
      try {
        final config = await app.api.getJson('/api/user/config');
        if (!mounted || scope != _scopeKey(app)) return 0;
        return (config['hidden_metadata_count'] as num?)?.toInt() ?? 0;
      } catch (_) {
        return 0;
      }
    }

    showAveraFilterSheet(
      context,
      title: '片库筛选',
      onReset: () {
        setState(() {
          _stock = _fState = _fSub = _fMosaic = _fMulti = _fMyRating = _fScore = _fYear = _fAge = '';
          _fileFilter = const FileFilterState();
        });
        Navigator.of(context).pop();
        _load(reset: true);
      },
      onConfirm: () => _stock == 'missing'
          ? true
          : (fileFilterKey.currentState?.applyIfPending() ?? true),
      contentBuilder: (ctx) => StatefulBuilder(
        builder: (ctx, setModal) => Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (!_isUserTagMode) ...[
              ChipGroup(
                title: '片源位置',
                current: _stock,
                options: const [
                  ChipOption('', '全部条目'),
                  ChipOption('no_local', '无本地片源（仅云端）'),
                  ChipOption('local', '有本地片源'),
                  ChipOption('mixed', '云端+本地双份'),
                  ChipOption('owned', '全部有片源'),
                  ChipOption('missing', '仅资料'),
                ],
                onPick: (value) {
                  setModal(() {
                    _stock = value;
                    if (value == 'missing') {
                      _libraryKey = _fSub = _fMosaic = _fMulti = '';
                      _fileFilter = const FileFilterState();
                      if (_fState == 'online' || _fState == 'offline') _fState = '';
                    }
                  });
                  setState(() {});
                  _load(reset: true);
                },
              ),
              if (_stock == 'missing')
                FutureBuilder<int>(
                  future: hiddenCount ??= countHidden(),
                  builder: (context, result) {
                    final total = result.data ?? 0;
                    if (total == 0 || scope != _scopeKey(app)) return const SizedBox.shrink();
                    return TextButton.icon(
                      icon: const Icon(Icons.visibility_off_outlined, size: 17),
                      label: Text('已隐藏 $total'),
                      onPressed: () async {
                        if (!mounted || scope != _scopeKey(app)) return;
                        Navigator.of(ctx).pop();
                        final changed = await showHiddenMetadata(this.context);
                        if (changed && mounted && scope == _scopeKey(app)) _load(reset: true);
                      },
                    );
                  },
                ),
              const SizedBox(height: 14),
            ],
            ChipGroup(
              title: '播放状态',
              current: _fState,
              options: _stock == 'missing'
                  ? kStateOptions.where((o) => o.key != 'online' && o.key != 'offline').toList()
                  : kStateOptions,
              onPick: (k) {
                setModal(() => _fState = k);
                setState(() {});
                _load(reset: true);
              },
            ),
            const SizedBox(height: 14),
            if (_stock != 'missing') ...[
              ChipGroup(
                title: '字幕',
                current: _fSub,
                options: kSubOptions,
                onPick: (k) {
                  setModal(() => _fSub = k);
                  setState(() {});
                  _load(reset: true);
                },
              ),
              const SizedBox(height: 14),
              ChipGroup(
                title: '清晰度 / 类型',
                current: _fMosaic,
                options: kMosaicOptions,
                onPick: (k) {
                  setModal(() => _fMosaic = k);
                  setState(() {});
                  _load(reset: true);
                },
              ),
              const SizedBox(height: 14),
              ChipGroup(
                title: '版本数',
                current: _fMulti,
                options: kVersionOptions,
                onPick: (k) {
                  setModal(() => _fMulti = k);
                  setState(() {});
                  _load(reset: true);
                },
              ),
              const SizedBox(height: 14),
              FileFilterSection(
                key: fileFilterKey,
                initial: _fileFilter,
                onApply: (next) {
                  setState(() => _fileFilter = next);
                  _load(reset: true);
                },
              ),
              const SizedBox(height: 14),
            ],
            ChipGroup(
              title: '我的评分',
              current: _fMyRating,
              options: kMyRatingOptions,
              onPick: (k) {
                setModal(() => _fMyRating = k);
                setState(() {});
                _load(reset: true);
              },
            ),
            const SizedBox(height: 14),
            ChipGroup(
              title: '综合评分',
              current: _fScore,
              options: kScoreOptions,
              onPick: (k) {
                setModal(() => _fScore = k);
                setState(() {});
                _load(reset: true);
              },
            ),
            const SizedBox(height: 14),
            ChipGroup(
              title: '年份',
              current: _fYear,
              options: kYearOptions,
              onPick: (k) {
                setModal(() => _fYear = k);
                setState(() {});
                _load(reset: true);
              },
            ),
            const SizedBox(height: 14),
            ChipGroup(
              title: '出演年龄段',
              current: _fAge,
              options: kAgeBands,
              onPick: (k) {
                setModal(() => _fAge = k);
                setState(() {});
                _load(reset: true);
              },
            ),
            if (!_isUserTagMode) ...[
              const SizedBox(height: 16),
              SizedBox(
                width: double.infinity,
                child: OutlinedButton.icon(
                  icon: const Icon(Icons.bookmark_add_outlined, size: 17),
                  label: Text('将当前筛选存为我的片单（匹配 $_total 部）'),
                  onPressed: () {
                    Navigator.of(ctx).pop();
                    _openSaveGroupDialog();
                  },
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  void _openQuickHubSheet() {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final canSelection = _canUseSelectionHub(app);
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      useSafeArea: true,
      isScrollControlled: true,
      builder: (ctx) => DecoratedBox(
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
          border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
        ),
        child: SafeArea(
          top: false,
          minimum: const EdgeInsets.only(bottom: 12),
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(16),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (canSelection) ...[
                  Row(
                    children: [
                      const Text(
                        '新收录与挑选',
                        style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                      ),
                      if (_poolSummaryIssues > 0) ...[
                        const SizedBox(width: 8),
                        Text(
                          '$_poolSummaryIssues 项来源待留意',
                          style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
                        ),
                      ],
                    ],
                  ),
                  const SizedBox(height: 10),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      VelvetChip(
                        label: _poolSummaryReview > 0 ? '待挑选 ($_poolSummaryReview)' : '待挑选',
                        active: _poolSummaryReview > 0,
                        onTap: () {
                          Navigator.of(ctx).pop();
                          _openSelectionView(initialState: 'review');
                        },
                      ),
                      VelvetChip(
                        label: _poolSummaryRecent > 0 ? '新收录 ($_poolSummaryRecent)' : '新收录',
                        onTap: () {
                          Navigator.of(ctx).pop();
                          _openSelectionView(initialState: 'recent');
                        },
                      ),
                      VelvetChip(
                        label: _poolSummaryWanted > 0 ? '想看 ($_poolSummaryWanted)' : '想看',
                        onTap: () {
                          Navigator.of(ctx).pop();
                          _openSelectionView(initialState: 'wanted');
                        },
                      ),
                      VelvetChip(
                        label: '来源管理',
                        onTap: () {
                          Navigator.of(ctx).pop();
                          _openSourceManager();
                        },
                      ),
                    ],
                  ),
                  const SizedBox(height: 16),
                ],
                const Text(
                  '片库工具箱',
                  style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    if (widget.onOpenAdvancedFilter != null)
                      VelvetChip(
                        label: '高级筛选 / 甄选',
                        active: true,
                        onTap: () {
                          Navigator.of(ctx).pop();
                          widget.onOpenAdvancedFilter?.call();
                        },
                      ),
                    if (widget.onOpenPlaylists != null)
                      VelvetChip(
                        label: '我的片单 & 片段精选',
                        onTap: () {
                          Navigator.of(ctx).pop();
                          widget.onOpenPlaylists?.call();
                        },
                      ),
                    if (app.isLoggedIn)
                      VelvetChip(
                        label: '我的短剧',
                        onTap: () {
                          Navigator.of(ctx).pop();
                          Navigator.of(context).push(
                            MaterialPageRoute<void>(builder: (_) => const MyDramasPage()),
                          );
                        },
                      ),
                    if (app.isLoggedIn && app.api.hasAuth && app.role.toLowerCase() == 'admin')
                      VelvetChip(
                        label: '片源核对',
                        onTap: () {
                          Navigator.of(ctx).pop();
                          Navigator.of(context).push(
                            MaterialPageRoute<void>(builder: (_) => const MySourceReviewPage()),
                          );
                        },
                      ),
                    for (final c in const [2, 3, 4])
                      VelvetChip(
                        label: '$c 列海报',
                        active: app.preferences.gridColumns == c,
                        onTap: () {
                          Navigator.of(ctx).pop();
                          app.setGridColumns(c);
                        },
                      ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final top = MediaQuery.paddingOf(context).top;
    final screenW = MediaQuery.sizeOf(context).width;
    final headerScale = MediaQuery.textScalerOf(context).scale(1.0).clamp(1.0, 2.0);
    final twoRowHeader = !_isUserTagMode && (screenW / headerScale) < 480;
    final barTopPad = top + (twoRowHeader ? 96 : 54);
    final cols = app.preferences.gridColumns;
    final pinchScale = <double>[1.0];

    final libPill = GlassBox(
      height: 46,
      radius: 23,
      padH: 10,
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          const PageTitle(text: '媒体库', fs: 19),
          const SizedBox(width: 2),
          GestureDetector(
            onTap: _canSwipeLib(app, -1) ? () => _cycleLibrary(app, -1) : null,
            behavior: HitTestBehavior.opaque,
            child: SizedBox(
              width: 14,
              height: 30,
              child: Transform.translate(
                offset: const Offset(0, -2.5),
                child: Center(
                  child: Text(
                    '‹',
                    style: TextStyle(
                      fontSize: 19,
                      color: _canSwipeLib(app, -1)
                          ? const Color(0xD9FFFFFF)
                          : const Color(0x3DFFFFFF),
                      shadows: const [
                        Shadow(color: Color(0x59000000), blurRadius: 3, offset: Offset(0, 1)),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
          Flexible(
            child: GestureDetector(
              onTap: () => _openLibPicker(app),
              behavior: HitTestBehavior.opaque,
              child: ConstrainedBox(
                constraints: BoxConstraints(minWidth: 28, maxWidth: twoRowHeader ? 120 : 82),
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 2, vertical: 6),
                  child: Text(
                    _currentLibName(app),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    textAlign: TextAlign.center,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w500,
                      color: Colors.white,
                      shadows: kPillTextShadows,
                    ),
                  ),
                ),
              ),
            ),
          ),
          GestureDetector(
            onTap: _canSwipeLib(app, 1) ? () => _cycleLibrary(app, 1) : null,
            behavior: HitTestBehavior.opaque,
            child: SizedBox(
              width: 28,
              height: 36,
              child: Transform.translate(
                offset: const Offset(0, -2.5),
                child: Center(
                  child: Text(
                    '›',
                    style: TextStyle(
                      fontSize: 19,
                      color: _canSwipeLib(app, 1)
                          ? const Color(0xD9FFFFFF)
                          : const Color(0x3DFFFFFF),
                      shadows: const [
                        Shadow(color: Color(0x59000000), blurRadius: 3, offset: Offset(0, 1)),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );

    final searchBtn = GlassIconButton(
      icon: Icons.search_rounded,
      size: 40,
      iconSize: 18,
      radius: 20,
      active: _searchOpen,
      onTap: () => setState(() => _searchOpen = !_searchOpen),
    );

    final sortPill = GlassCapsule(
      label: _sortCustom ? _sortLabel() : '排序',
      active: _sortCustom,
      fontSize: 13,
      padH: 8,
      padV: 7,
      radius: 16,
      maxWidth: 74,
      onTap: _openSortSheet,
    );

    final filterPill = GlassCapsule(
      label: '筛选',
      active: _filterCount > 0,
      badgeCount: _filterCount,
      fontSize: 13,
      padH: 8,
      padV: 7,
      radius: 16,
      onTap: _openFilterSheet,
    );

    // Fixed width 56px so `抽卡` <-> `抽卡中` NEVER jumps layout! (1:1 LibraryTab.ets:807-829)
    final gachaPill = GlassCapsule(
      label: _gachaMode ? '抽卡中' : '抽卡',
      active: _gachaMode,
      width: 56,
      fontSize: 13,
      padH: 4,
      padV: 7,
      radius: 16,
      onTap: () {
        setState(() => _gachaMode = !_gachaMode);
        _load(reset: true);
      },
    );

    final canSelection = _canUseSelectionHub(app);
    final selectionPill = GlassCapsule(
      label: '待挑选',
      active: _poolSummaryReview > 0,
      badgeCount: _poolSummaryReview,
      fontSize: 13,
      padH: 8,
      padV: 7,
      radius: 16,
      onTap: () => _openSelectionView(initialState: 'review'),
    );

    final content = DynamicAmbientBackdrop(
      child: Stack(
        children: [
          // 1. Full-bleed Grid / Gacha Wall scrolling UNDER floating glass top bar (1:1 LibraryTab.ets)
          GestureDetector(
            onScaleStart: (_) => pinchScale[0] = 1.0,
            onScaleUpdate: (d) => pinchScale[0] = d.scale,
            onScaleEnd: (_) {
              if (_gachaMode && !_isUserTagMode) {
                app.zoomStillColumns(pinchScale[0]);
              } else {
                app.zoomGridColumns(pinchScale[0]);
              }
            },
            child: (_gachaMode && !_isUserTagMode)
                ? _buildGachaBody(app, pal, barTopPad)
                : _buildFilmGridBody(app, pal, cols, barTopPad),
          ),

          // 2. Floating SearchLayer directly beneath header — ZERO grid jump! (1:1 LibraryTab.ets:484-527)
          if (!_isUserTagMode)
            Positioned(
              top: top + (twoRowHeader ? 94 : 50),
              left: 10,
              right: 12,
              child: IgnorePointer(
                ignoring: !_searchOpen,
                child: AnimatedOpacity(
                  duration: Duration(milliseconds: _searchOpen ? 240 : 180),
                  opacity: _searchOpen ? 1 : 0,
                  child: AnimatedSlide(
                    duration: Duration(milliseconds: _searchOpen ? 260 : 200),
                    curve: Curves.easeOutCubic,
                    offset: _searchOpen ? Offset.zero : const Offset(0, -0.25),
                    child: GlassSearchBar(
                      placeholder: '搜索番号 / 标题 / 演员 / 系列',
                      boxH: 42,
                      radius: 21,
                      iconSize: 18,
                      forceOpen: _searchOpen,
                      onCommit: (kw) {
                        _searchDebounce?.cancel();
                        _searchDebounce = Timer(const Duration(milliseconds: 240), () {
                          if (!mounted) return;
                          _keyword = kw;
                          _load(reset: true);
                        });
                      },
                      onClosed: () {
                        setState(() {
                          _searchOpen = false;
                          if (_keyword.isNotEmpty) {
                            _keyword = '';
                            _load(reset: true);
                          }
                        });
                      },
                    ),
                  ),
                ),
              ),
            ),

          // 3. Floating Glass Top Bar (single-row on wide screens, two-row on narrow phones)
          Positioned(
            top: top + 4,
            left: 10,
            right: 10,
            height: twoRowHeader ? null : 46,
            child: _isUserTagMode
                ? _buildUserTagTopBar(pal)
                : twoRowHeader
                    ? Column(
                        mainAxisSize: MainAxisSize.min,
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          SizedBox(
                            height: 46,
                            child: Row(
                              children: [
                                Expanded(
                                  child: Align(
                                    alignment: Alignment.centerLeft,
                                    child: libPill,
                                  ),
                                ),
                                const SizedBox(width: 6),
                                searchBtn,
                                const SizedBox(width: 6),
                                const TransferTrayButton(),
                              ],
                            ),
                          ),
                          const SizedBox(height: 6),
                          SingleChildScrollView(
                            scrollDirection: Axis.horizontal,
                            child: Row(
                              children: [
                                sortPill,
                                const SizedBox(width: 6),
                                filterPill,
                                const SizedBox(width: 6),
                                gachaPill,
                                if (canSelection) ...[
                                  const SizedBox(width: 6),
                                  selectionPill,
                                ],
                              ],
                            ),
                          ),
                        ],
                      )
                    : Row(
                        children: [
                          Expanded(
                            child: Align(
                              alignment: Alignment.centerLeft,
                              child: libPill,
                            ),
                          ),
                          const SizedBox(width: 5),
                          searchBtn,
                          const SizedBox(width: 5),
                          sortPill,
                          const SizedBox(width: 5),
                          filterPill,
                          const SizedBox(width: 5),
                          gachaPill,
                          if (canSelection) ...[
                            const SizedBox(width: 5),
                            selectionPill,
                          ],
                          const SizedBox(width: 5),
                          const TransferTrayButton(),
                        ],
                      ),
          ),

          if (!_searchOpen)
            Positioned(
              right: 72,
              bottom: AveraTokens.bottomSafe + 12,
              child: const TonightLauncher(),
            ),

          // 4. Bottom-right floating 46x46 glass SwipeOrb (1:1 LibraryTab.ets:415-435 & 944-977)
          if (!_isUserTagMode && !_gachaMode && !_searchOpen)
            Positioned(
              right: 16,
              bottom: AveraTokens.bottomSafe + 6,
              child: GestureDetector(
                onTap: _openQuickHubSheet,
                child: Container(
                  width: 46,
                  height: 46,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    boxShadow: const [
                      BoxShadow(color: Color(0x80000000), blurRadius: 16, offset: Offset(0, 6)),
                    ],
                  ),
                  child: ClipOval(
                    child: BackdropFilter(
                      filter: ImageFilter.blur(sigmaX: 18, sigmaY: 18),
                      child: Container(
                        alignment: Alignment.center,
                        decoration: BoxDecoration(
                          color: const Color(0x2E1A161C),
                          shape: BoxShape.circle,
                          border: Border.all(color: const Color(0x38FFFFFF), width: 0.75),
                        ),
                        child: const Icon(Icons.style_rounded, size: 19, color: Colors.white),
                      ),
                    ),
                  ),
                ),
              ),
            ),
        ],
      ),
    );

    if (_isUserTagMode) {
      return Scaffold(
        backgroundColor: AveraTokens.bgRoot,
        body: content,
      );
    }
    return Material(
      color: AveraTokens.bgRoot,
      child: content,
    );
  }

  Widget _buildUserTagTopBar(AveraPalette pal) {
    final tagLabel = (widget.userTagName ?? '').trim();
    final title = tagLabel.isNotEmpty ? tagLabel : '我的标签';
    return Row(
      children: [
        const GlassBack(scrim: false),
        const SizedBox(width: 6),
        Expanded(
          child: GlassBox(
            height: 46,
            radius: 23,
            padH: 12,
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.label_outline_rounded, size: 15, color: pal.ink),
                const SizedBox(width: 6),
                Flexible(
                  child: Text(
                    title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textPrimary,
                      shadows: kPillTextShadows,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(width: 6),
        GlassCapsule(
          label: _sortCustom ? _sortLabel() : '排序',
          active: _sortCustom,
          fontSize: 12.5,
          padH: 8,
          padV: 7,
          radius: 16,
          maxWidth: 74,
          onTap: _openSortSheet,
        ),
        const SizedBox(width: 5),
        GlassCapsule(
          label: '筛选',
          active: _filterCount > 0,
          badgeCount: _filterCount,
          fontSize: 12.5,
          padH: 8,
          padV: 7,
          radius: 16,
          onTap: _openFilterSheet,
        ),
      ],
    );
  }

  Widget _buildFilmGridBody(AveraAppState app, AveraPalette pal, int cols, double topPad) {
    if (_loading) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_isUserTagMode && _userTagUnavailable) {
      return const AveraEmptyState(
        icon: Icons.lock_outline_rounded,
        title: '当前账号暂不可查看该标签',
        subtitle: '请确认已登录对应账号，或确认服务端已支持个人标签。',
      );
    }
    if (_error.isNotEmpty && _items.isEmpty) {
      return AveraEmptyState(
        icon: Icons.error_outline_rounded,
        title: '加载失败',
        subtitle: _error,
        actionLabel: '重试',
        onAction: () => _load(reset: true),
      );
    }
    if (_items.isEmpty) {
      return AveraEmptyState(
        icon: _isUserTagMode ? Icons.bookmark_border_rounded : Icons.filter_alt_off_rounded,
        title: _isUserTagMode
            ? (_filterCount > 0 ? '暂无符合条件的影片' : '该标签下暂无影片')
            : (_keyword.isNotEmpty ? '没有找到「$_keyword」' : '暂无符合条件的影片'),
        subtitle: _filterCount > 0
            ? '尝试清除部分筛选条件'
            : (_isUserTagMode ? '可能已从影片移除了这个私有标签' : '请在服务端扫描媒体目录后下拉刷新'),
        actionLabel: _filterCount > 0 ? '重置筛选' : '刷新',
        onAction: () {
          if (_filterCount > 0) {
            setState(() {
              _stock = _fState = _fSub = _fMosaic = _fMulti = _fMyRating = _fScore = _fYear = _fAge = '';
              _fileFilter = const FileFilterState();
            });
          }
          _load(reset: true);
        },
      );
    }

    return RefreshIndicator(
      color: pal.accent,
      backgroundColor: pal.card,
      edgeOffset: topPad,
      onRefresh: () async {
        _loadPoolSummary();
        await _load(reset: true);
      },
      child: GridView.builder(
        controller: _scrollCtrl,
        physics: const AlwaysScrollableScrollPhysics(parent: BouncingScrollPhysics()),
        padding: EdgeInsets.fromLTRB(
          AveraTokens.pagePad,
          topPad + 6,
          AveraTokens.pagePad,
          AveraTokens.bottomSafe + 12,
        ),
        gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
          crossAxisCount: cols,
          mainAxisSpacing: 14,
          crossAxisSpacing: 10,
          childAspectRatio: _items.any((e) => e.fileFact != null && !e.fileFact!.missing)
              ? (cols == 2 ? 0.52 : (cols == 3 ? 0.46 : 0.42))
              : (cols == 2 ? 0.55 : (cols == 3 ? 0.50 : 0.46)),
        ),
        itemCount: _items.length + (_loadingMore ? 1 : 0),
        itemBuilder: (_, idx) {
          if (idx >= _items.length) {
            return const Center(child: CircularProgressIndicator(strokeWidth: 2));
          }
          final item = _items[idx];
          return PosterCard(
            item: item,
            showDate: true,
            showFileFact: true,
            sortKey: _sort,
            onTap: () => Navigator.of(context)
                .push(
                  MaterialPageRoute(
                    builder: (_) => DetailPage(canonicalKey: item.canonicalKey, previewItem: item),
                  ),
                )
                .then((_) {
              if (mounted && _isUserTagMode) {
                _load(reset: true);
              }
            }),
          );
        },
      ),
    );
  }

  Widget _buildGachaBody(AveraAppState app, AveraPalette pal, double topPad) {
    if (_loading) return const Center(child: CircularProgressIndicator());
    if (_gachaStills.isEmpty) {
      return AveraEmptyState(
        icon: Icons.photo_library_outlined,
        title: _error.isEmpty ? '暂无可抽取的剧照' : '暂时看不到这批剧照',
        subtitle: _error.isEmpty ? '确保影片已刮削剧照或截帧' : _error,
        actionLabel: '重新抽取',
        onAction: () => _load(reset: true),
      );
    }
    final rows = _gachaStills;
    final revision = _gachaRevision;
    final urls = rows.map((m) => (m['url'] as String).trim()).toList();
    final ratios = rows.map((m) {
      final ratio = m['ratio'];
      return ratio is num && ratio > 0 ? ratio.toDouble() : 1.5;
    }).toList();
    return RefreshIndicator(
      color: pal.accent,
      backgroundColor: pal.card,
      edgeOffset: topPad,
      onRefresh: () async {
        _loadPoolSummary();
        await _load(reset: true);
      },
      child: SingleChildScrollView(
        physics: const AlwaysScrollableScrollPhysics(parent: BouncingScrollPhysics()),
        padding: EdgeInsets.fromLTRB(
          AveraTokens.pagePad,
          topPad + 6,
          AveraTokens.pagePad,
          AveraTokens.bottomSafe + 12,
        ),
        child: StillsWall(
          key: ValueKey(revision),
          urls: urls,
          ratios: ratios,
          onPick: (i) => _openStill(app, rows[i]),
          onImageError: (_, url) {
            if (!mounted || revision != _gachaRevision || !_gachaMode) return;
            setState(() {
              _gachaStills = _gachaStills
                  .where((row) => (row['url'] as String).trim() != url.trim())
                  .toList();
              if (_gachaStills.isEmpty) _error = '这批图片暂时打不开，换一批试试';
            });
          },
        ),
      ),
    );
  }
}
