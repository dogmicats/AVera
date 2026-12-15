import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/contrast_flip_card.dart';
import '../widgets/glass_kit.dart';
import '../widgets/plot_wall.dart';
import '../widgets/poster_card.dart';
import '../widgets/radar_shelf.dart';
import '../widgets/stills_wall.dart';
import 'detail_page.dart';
import 'library_page.dart';

/// Top-Level Tab #4: Discovery Hub (发现)
///
/// Covers all parity sections:
/// - 3D Smart Search (三维搜片: parsed drop_chips + Films with chapter jump + Stills wall)
/// - AI Plot Tags Wall (AI 剧情桥段墙)
/// - Visual Channels Gallery (视觉频道画廊 + custom channel)
/// - Contrast 3D Flip Card Blindbox (反差盲盒)
/// - Facets Directory (分类: 标签 / 系列 / 导演 / 片商)
/// - Multi-Source Subscription Pool + Swipe Triage + Actor Radar + Magnet/ED2K Copy
class DiscoverPage extends StatefulWidget {
  const DiscoverPage({super.key, this.initialTab = 0});
  final int initialTab;

  @override
  State<DiscoverPage> createState() => _DiscoverPageState();
}

class _DiscoverPageState extends State<DiscoverPage> {
  late int _seg; // 0:3D搜 1:桥段墙 2:视觉频道 3:反差盲盒 4:分类 5:订阅池&雷达

  // 3D Search state
  final _searchCtrl = TextEditingController();
  bool _searching = false;
  int _searchSeq = 0, _searchTotal = 0;
  bool _spoken = false, _searched = false, _anyWord = false, _aiUsed = false;
  bool _aiAvailable = false;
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
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  // Subscription Pool + Radar
  String _poolChannel = '';
  final _poolSearch = TextEditingController();
  String _poolQuery = '';
  int _poolOffset = 0;
  int _poolTotal = 0;
  int _poolSerial = 0;
  bool _poolSaving = false;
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

  @override
  void initState() {
    super.initState();
    _seg = widget.initialTab.clamp(0, 5);
    WidgetsBinding.instance.addPostFrameCallback((_) => _loadCurrentSegment());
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
      _poolSearch.clear();
      _poolOffset = _poolTotal = 0;
      _poolQuery = _poolChannel = _poolState = '';
      _poolItems = _poolTools = _radarFollows = const [];
      _radarLoaded = _radarUnavailable = false;
      _radarLimit = 3;
      _poolChannels = const [];
      _selectedPoolIds.clear();
      _resetSearch();
      _aiAvailable = false;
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
    _facetSeq++;
    _poolSerial++;
    _poolSearch.dispose();
    _searchCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadCurrentSegment() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    switch (_seg) {
      case 0:
        final scope = _loadedScopeKey;
        final caps = await app.api.getJson('/api/v1/experience/capabilities')
            .catchError((_) => <String, dynamic>{});
        if (mounted && scope == _loadedScopeKey) {
          setState(() => _aiAvailable = caps['search'] == true);
        }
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
    _searchFilms = const [];
    _searchStills = const [];
    _parsedChips = const [];
    _droppedChips.clear();
    _searchNotice = '';
    _searchTotal = 0;
    _searched = _searching = _anyWord = _aiUsed = false;
  }

  Future<void> _search({bool any = false, bool more = false, bool ai = false, String? drop}) async {
    final app = AveraAppScope.of(context);
    final q = _searchCtrl.text.trim();
    if (q.isEmpty) return;
    final seq = ++_searchSeq;
    final priorDrops = {..._droppedChips};
    if (drop == null) {
      _droppedChips.clear();
    } else {
      _droppedChips.add(drop);
    }
    setState(() {
      _searchNotice = '';
      _searching = true;
    });
    try {
      if (!_spoken) {
        final page = await app.api.listCatalogItems({
          'q': q, 'qmode': any ? 'or' : 'and', 'limit': '36',
          'offset': more ? '${_searchFilms.length}' : '0',
        });
        if (!mounted || seq != _searchSeq) return;
        _searchFilms = more ? [..._searchFilms, ...page.items] : page.items;
        _searchTotal = page.total;
        _anyWord = any;
      } else {
        final res = await app.api.smartSearch(q, dropChips: _droppedChips.toList(), interpret: ai);
        if (!mounted || seq != _searchSeq) return;
        List<Map<String, dynamic>> readList(String key) =>
            ((res[key] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
        _parsedChips = readList('parsed_chips');
        _searchFilms = readList('films').map(MediaItem.fromJson).toList();
        _searchStills = readList('stills');
        _searchTotal = (res['total'] as num?)?.toInt() ?? _searchFilms.length;
        _searchNotice = res['notice']?.toString() ?? '';
        _aiUsed = res['parsed']?['llm_decomposed'] == true;
      }
      _searched = true;
    } catch (_) {
      if (mounted && seq == _searchSeq) {
        _droppedChips..clear()..addAll(priorDrops);
        _searchNotice = '这次没能查完，请检查连接后再试。';
      }
    } finally {
      if (mounted && seq == _searchSeq) setState(() => _searching = false);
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

  Future<void> _loadPoolAndRadar() async {
    final app = AveraAppScope.of(context);
    final serial = ++_poolSerial;
    final owner = _scopeKey(app);
    if (!app.isLoggedIn || !app.api.hasAuth) {
      if (mounted) setState(() { _radarFollows = const []; _radarLoaded = _radarUnavailable = false; _radarLimit = 3; });
      return;
    }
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
      final validIds = items.map((e) => (e['id'] as num?)?.toInt() ?? -1).toSet();
      setState(() {
        _poolChannels = channels;
        _poolItems = items;
        _poolTotal = total;
        _poolTools = ((tools['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
        _selectedPoolIds.removeWhere((id) => !validIds.contains(id));
        _applyRadarState(radarRes);
      });
    } catch (_) {
      final radarRes = await radarFuture;
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (owner == _scopeKey(curApp) && serial == _poolSerial && curApp.isLoggedIn) {
        setState(() => _applyRadarState(radarRes));
        if (_seg == 5) _poolNote('订阅池暂时加载失败，保留上一次结果');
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

  void _poolNote(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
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
          padding: const EdgeInsets.all(20),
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

  List<String> _candidateLinks(Map<String, dynamic> item) {
    final payload = item['payload'];
    if (payload is! Map || payload['links'] is! List) return const [];
    return (payload['links'] as List).whereType<String>().where((s) =>
        s.toLowerCase().startsWith('magnet:?') || s.toLowerCase().startsWith('ed2k://|file|')).toSet().toList();
  }

  String _resourceName(String link) {
    final ed = link.toLowerCase().startsWith('ed2k:');
    try {
      final name = ed ? Uri.decodeComponent(link.split('|')[2]) : Uri.parse(link).queryParameters['dn'];
      if (name != null && name.isNotEmpty && !RegExp(r'(https?|magnet|ed2k):', caseSensitive: false).hasMatch(name)) return name;
    } catch (_) {}
    return ed ? 'ED2K' : '磁力链接';
  }

  Future<void> _deliver(int id, List<String> links, {bool retry = false}) async {
    if (_poolSaving) return;
    final app = AveraAppScope.of(context);
    final owner = _scopeKey(app);
    String? uri;
    String? tool;
    final tools = _poolTools;
    final confirmed = await showModalBottomSheet<bool>(
      context: context,
      useSafeArea: true,
      isScrollControlled: true,
      builder: (sheet) => StatefulBuilder(builder: (sheet, change) => SingleChildScrollView(
        padding: const EdgeInsets.all(20),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(retry ? '重试交付' : '交给下载工具', style: Theme.of(sheet).textTheme.titleLarge),
          const SizedBox(height: 12),
          if (retry) const Text('把上次选择的链接重新发给原接收工具。')
          else ...[
            const Text('从以下链接里选一条'),
            for (final (i, link) in links.indexed)
              ListTile(contentPadding: EdgeInsets.zero,
                leading: Icon(uri == link ? Icons.check_circle : Icons.radio_button_unchecked),
                title: Text('${i + 1}. ${_resourceName(link)}', maxLines: 3, overflow: TextOverflow.ellipsis),
                onTap: () => change(() => uri = link)),
            const Text('接收工具'),
            Wrap(spacing: 8, children: [
              for (final t in tools)
                ChoiceChip(label: Text('${t["label"]}'), selected: tool == '${t["plugin_id"]}:${t["id"]}',
                    onSelected: (_) => change(() => tool = '${t["plugin_id"]}:${t["id"]}')),
            ]),
          ],
          const Padding(padding: EdgeInsets.symmetric(vertical: 14), child: Text('工具接收后会继续等待文件入库。')),
          FilledButton(onPressed: retry || (tool != null && uri != null) ? () => Navigator.pop(sheet, true) : null,
              child: Text(retry ? '确认重试' : '确认交给工具')),
        ]),
      )),
    );
    if (!mounted || confirmed != true || owner != _scopeKey(app) || _poolSaving) return;
    _poolSaving = true;
    try {
      final response = retry
          ? await app.api.postJson('/api/v1/pool/items/$id/retry-delivery', body: {})
          : await app.api.postJson('/api/v1/pool/items/batch-decide', body: {
            'item_ids': [id], 'decision': 'want', 'trigger_action': tool, 'selected_uri': uri,
          });
      if (mounted && owner == _scopeKey(app) && !retry && response['succeeded'] != 1) {
        _poolNote('未能提交，请刷新后重新选择');
      }
    } catch (_) {
      if (owner == _scopeKey(app)) _poolNote('未收到回执，请先在工具里核对，避免重复提交');
    } finally {
      _poolSaving = false;
      if (mounted && owner == _scopeKey(app)) await _loadPoolAndRadar();
    }
  }

  void _queryPool({int offset = 0}) {
    setState(() {
      _poolOffset = offset;
      _poolQuery = _poolSearch.text.trim();
      _selectedPoolIds.clear();
    });
    _loadPoolAndRadar();
  }

  Future<void> _decidePoolItem(int itemId, String decision) async {
    final app = AveraAppScope.of(context);
    try {
      await app.api.postJson('/api/v1/pool/items/$itemId/decide', body: {'decision': decision});
      await _loadPoolAndRadar();
    } catch (_) {}
  }

  Future<void> _batchDecidePool(String decision) async {
    if (_selectedPoolIds.isEmpty) return;
    final app = AveraAppScope.of(context);
    final ids = _selectedPoolIds.toList();
    try {
      final res = await app.api.postJson('/api/v1/pool/items/batch-decide', body: {
        'item_ids': ids,
        'decision': decision,
        'reason': '',
      });
      if (!mounted) return;
      final updated = ((res['succeeded'] ?? res['updated']) as num?)?.toInt() ?? 0;
      setState(() {
        _selectedPoolIds.clear();
        _batchMode = false;
      });
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            decision == 'tombstone'
                ? '已批量移入永久墓碑（$updated 条）'
                : '已批量标记想看（$updated 条）',
          ),
        ),
      );
      await _loadPoolAndRadar();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('批量操作失败：$e')));
      }
    }
  }

  Future<void> _openTombstonesSheet() async {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    List<Map<String, dynamic>> items = const [];
    try {
      final res = await app.api.getJson('/api/v1/pool/tombstones', query: {'limit': '100'});
      items = ((res['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
    } catch (_) {}
    if (!mounted) return;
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
                        title: '墓碑台账为空',
                        subtitle: '在订阅池左滑或标记“永久跳过”的条目会记入此处，避免重复推送。',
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
                        label: '自动推送下载',
                        icon: Icons.bolt_rounded,
                        active: mode == 'auto_push',
                        fontSize: 12,
                        onTap: () => setSheetState(() => mode = 'auto_push'),
                      ),
                    ),
                  ],
                ),
                if (mode == 'auto_push') ...[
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
                          title: const Text('必须命中磁力/ED2K 才推送', style: TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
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
                            labelText: '单次推送上限',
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

  String _channelDisplayName(String slug) {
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
        'new' => '待审',
        'upgrade_available' => '可洗版',
        'wanted' => '想看',
        'fulfilled' => '已入库',
        'tombstone' => '墓碑',
        _ => state.isEmpty ? '待审' : state,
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
    const tabs = ['搜索', '桥段墙', '视觉频道', '反差盲盒', '分类墙', '订阅池&雷达'];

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
                  const GlassBox(
                    height: 46,
                    radius: 23,
                    padH: 15,
                    child: PageTitle(text: '发现', fs: 20),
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
                              setState(() => _seg = i);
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
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, AveraTokens.bottomSafe),
      children: [
        Wrap(spacing: 8, runSpacing: 8, children: [
          for (final spoken in [false, true])
            GlassCapsule(
              label: spoken ? '按描述找' : '关键词',
              active: _spoken == spoken,
              onTap: () {
                if (_spoken == spoken) return;
                setState(() {
                  _resetSearch();
                  _spoken = spoken;
                });
              },
            ),
        ]),
        const SizedBox(height: 12),
        Row(
          children: [
            Expanded(
              child: TextField(
                controller: _searchCtrl,
                style: const TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary),
                onChanged: (_) => setState(_resetSearch),
                onSubmitted: (_) => _search(),
                decoration: InputDecoration(
                  hintText: _spoken ? '想看2023 年后有中字的，不要合集' : '番号、演员、片名，空格分词',
                  hintStyle: const TextStyle(fontSize: 12.5, color: AveraTokens.textFaint),
                  prefixIcon: Icon(_spoken ? Icons.auto_awesome_rounded : Icons.search_rounded, size: 18, color: AveraTokens.textDim),
                  filled: true,
                  fillColor: pal.card,
                  isDense: true,
                  border: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(14),
                    borderSide: const BorderSide(color: AveraTokens.stroke),
                  ),
                ),
              ),
            ),
            const SizedBox(width: 8),
            GlassPrimaryButton(
              label: '搜',
              height: 44,
              busy: _searching,
              onTap: () => _search(),
            ),
          ],
        ),
        if (_searched && !_spoken)
          Wrap(crossAxisAlignment: WrapCrossAlignment.center, children: [
            Text('${_anyWord ? "任一词符合" : "全部词符合"} · $_searchTotal 部',
                style: const TextStyle(fontSize: 12, color: AveraTokens.textDim)),
            if (RegExp(r'\s').hasMatch(_searchCtrl.text.trim()))
              TextButton(onPressed: _searching ? null : () => _search(any: !_anyWord),
                child: Text(_anyWord ? '改回全部符合' : '放宽为任一词符合')),
          ]),
        if (_searched && _spoken && _aiAvailable && !_aiUsed && _droppedChips.isEmpty)
          Align(alignment: Alignment.centerLeft, child: TextButton(
            onPressed: _searching ? null : () => _search(ai: true),
            child: const Text('用 AI 细读 · 仅发送搜索词'),
          )),
        if (_searchNotice.isNotEmpty)
          Text(_searchNotice, style: const TextStyle(color: AveraTokens.textDim, fontSize: 13)),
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
                onTap: () { if (!_searching) _search(drop: id); },
              );
            }).toList(),
          ),
        ],
        const SizedBox(height: 14),
        if (_searchFilms.isEmpty && _searchStills.isEmpty)
          AveraEmptyState(
            icon: Icons.travel_explore_rounded,
            title: _searching ? '正在查找…' : _searched ? '没有同时符合的影片' : _spoken ? '说说你想看的情节或画面' : '在片库里查找',
            subtitle: _spoken ? '先在本地识别条件，点条件可以移除。' : '输入演员和片名片段，默认需要每个词都符合。',
          )
        else ...[
          if (_searchFilms.isNotEmpty) ...[
            SectionHead(title: _aiUsed ? 'AI 细读' : '命中影片', count: _spoken && _searchTotal > _searchFilms.length
                ? '前 ${_searchFilms.length} / $_searchTotal 部' : '${_searchFilms.length} 部'),
            const SizedBox(height: 8),
            GridView.builder(
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              itemCount: _searchFilms.length,
              gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                crossAxisCount: 3,
                crossAxisSpacing: 10,
                mainAxisSpacing: 12,
                childAspectRatio: 0.49,
              ),
              itemBuilder: (_, i) {
                final it = _searchFilms[i];
                return PosterCard(
                  item: it,
                  onTap: () => Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => DetailPage(
                        canonicalKey: it.canonicalKey,
                        previewItem: it,
                        initialStartSec: it.matchedChapterMs / 1000.0,
                      ),
                    ),
                  ),
                );
              },
            ),
          ],
          if (!_spoken && _searchFilms.length < _searchTotal)
            TextButton(onPressed: _searching ? null : () => _search(more: true, any: _anyWord),
                child: const Text('加载更多')),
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
      ],
    );
  }

  Widget _buildPlotTagsWall() {
    return const PlotWall();
  }

  Widget _buildVisualChannels() {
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
    final channels = _poolChannels.isNotEmpty
        ? _poolChannels
        : const [
            PoolChannelInfo(channel: 'actor_radar', name: '演员雷达'),
            PoolChannelInfo(channel: 'userscript_import', name: '油猴导入'),
            PoolChannelInfo(channel: 'rss_forum', name: 'RSS/社区'),
            PoolChannelInfo(channel: 'quality_upgrade', name: '洗版推荐'),
            PoolChannelInfo(channel: 'manual_mcp', name: '手动/MCP'),
          ];
    final totalPending = channels.fold<int>(0, (sum, c) => sum + c.pendingCount);
    PoolChannelInfo? activeBucket;
    for (final c in channels) {
      if (c.channel == _poolChannel) {
        activeBucket = c;
        break;
      }
    }
    const states = [
      ('', '全部状态'),
      ('new', '待审'),
      ('upgrade_available', '可洗版'),
      ('wanted', '想看'),
      ('fulfilled', '已入库'),
    ];

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, AveraTokens.bottomSafe),
      children: [
        // Horizontal dynamic subscription pool bucket tabs
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: Row(
            children: [
              Padding(
                padding: const EdgeInsets.only(right: 6),
                child: GlassCapsule(
                  label: totalPending > 0 ? '全部来源 ($totalPending)' : '全部来源',
                  active: _poolChannel.isEmpty,
                  fontSize: 11.5,
                  padH: 10,
                  padV: 6,
                  onTap: () {
                    setState(() { _poolChannel = ''; _poolOffset = 0; _selectedPoolIds.clear(); });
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
                      fontSize: 11.5,
                      padH: 10,
                      padV: 6,
                      onTap: () {
                        setState(() { _poolChannel = ch.channel; _poolOffset = 0; _selectedPoolIds.clear(); });
                        _loadPoolAndRadar();
                      },
                    ),
                  ),
                ),
            ],
          ),
        ),
        const SizedBox(height: 8),
        // State filters + mode actions (swipe / batch / tombstones / admin bucket strategy)
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: Row(
            children: [
              for (final s in states)
                Padding(
                  padding: const EdgeInsets.only(right: 6),
                  child: GlassCapsule(
                    label: s.$2,
                    active: _poolState == s.$1,
                    fontSize: 11,
                    padH: 9,
                    padV: 5,
                    onTap: () {
                      setState(() { _poolState = s.$1; _poolOffset = 0; _selectedPoolIds.clear(); });
                      _loadPoolAndRadar();
                    },
                  ),
                ),
              const SizedBox(width: 4),
              GlassCapsule(
                label: _swipeMode ? '卡片墙' : '滑卡审片',
                active: _swipeMode,
                fontSize: 11,
                padH: 9,
                padV: 5,
                onTap: () => setState(() {
                  _swipeMode = !_swipeMode;
                  if (_swipeMode) {
                    _batchMode = false;
                    _selectedPoolIds.clear();
                  }
                }),
              ),
              const SizedBox(width: 6),
              GlassCapsule(
                label: _batchMode ? '退出多选' : '批量审片',
                active: _batchMode,
                fontSize: 11,
                padH: 9,
                padV: 5,
                onTap: () => setState(() {
                  _batchMode = !_batchMode;
                  _swipeMode = false;
                  if (!_batchMode) _selectedPoolIds.clear();
                }),
              ),
              const SizedBox(width: 6),
              GlassCapsule(
                label: '墓碑台账',
                icon: Icons.block_rounded,
                fontSize: 11,
                padH: 9,
                padV: 5,
                onTap: _openTombstonesSheet,
              ),
            ],
          ),
        ),
        // Active bucket status bar + admin strategy trigger
        if (activeBucket?.readOnly == true)
          const Padding(padding: EdgeInsets.symmetric(vertical: 12), child: Text(
            '历史批量导入。没有足够的记录确定来源，条目和选择都保留。', style: TextStyle(color: AveraTokens.textDim)))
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
                        '${activeBucket.name} · ${activeBucket.isAutoPush ? "自动推送模式" : "人工审核模式"}',
                        style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                      ),
                      Text(
                        '待审 ${activeBucket.pendingCount} · 想看 ${activeBucket.wantedCount}${activeBucket.enabled ? "" : " · 已停用"}',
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
            child: Row(
              children: [
                GestureDetector(
                  onTap: () {
                    setState(() {
                      if (_selectedPoolIds.length == _poolItems.length) {
                        _selectedPoolIds.clear();
                      } else {
                        _selectedPoolIds
                          ..clear()
                          ..addAll(_poolItems.map((e) => (e['id'] as num?)?.toInt() ?? 0).where((id) => id > 0));
                      }
                    });
                  },
                  child: Text(
                    _selectedPoolIds.length == _poolItems.length ? '取消全选' : '全选 (${_poolItems.length})',
                    style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: pal.ink),
                  ),
                ),
                const Spacer(),
                GlassCapsule(
                  label: '批量想看 (${_selectedPoolIds.length})',
                  active: _selectedPoolIds.isNotEmpty,
                  fontSize: 11,
                  padH: 10,
                  padV: 5,
                  onTap: () => _batchDecidePool('want'),
                ),
                const SizedBox(width: 6),
                GlassCapsule(
                  label: '批量墓碑',
                  fontSize: 11,
                  padH: 10,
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
        SectionHead(
          title: activeBucket == null ? '全部分来源订阅池' : '${activeBucket.name} · 候选条目',
          count: '$_poolTotal 条',
        ),
        TextField(
          controller: _poolSearch,
          maxLength: 96,
          textInputAction: TextInputAction.search,
          onSubmitted: (_) => _queryPool(),
          decoration: InputDecoration(hintText: '搜番号或片名', counterText: '',
            prefixIcon: IconButton(icon: const Icon(Icons.search), tooltip: '搜索', onPressed: () => _queryPool()),
            suffixIcon: _poolQuery.isEmpty ? null : IconButton(icon: const Icon(Icons.close), tooltip: '清空',
               onPressed: () { _poolSearch.clear(); _queryPool(); })),
        ),
        if (_poolTotal > 36 || _poolOffset > 0)
          Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
            TextButton(onPressed: _poolOffset > 0 ? () => _queryPool(offset: _poolOffset - 36) : null, child: const Text('上一页')),
            Text('第 ${_poolOffset ~/ 36 + 1} 页'),
            TextButton(onPressed: _poolOffset + 36 < _poolTotal ? () => _queryPool(offset: _poolOffset + 36) : null,
                child: const Text('下一页')),
          ]),
        const SizedBox(height: 8),
        if (_poolItems.isEmpty)
          const AveraEmptyState(
            icon: Icons.inbox_outlined,
            title: '当前分池暂无候选条目',
            subtitle: '可通过油猴伴侣一键导入、演员追更雷达、RSS 源或 MCP 推送候选，与正式库存严格分离。',
          )
        else if (_swipeMode)
          _buildSwipeTriageDeck(pal)
        else
          for (final item in _poolItems) _buildPoolItemCard(pal, item),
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
    Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => const RadarShelfPage()),
    );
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
                    label: '订阅资料',
                    icon: Icons.collections_bookmark_outlined,
                    fontSize: 11,
                    padH: 9,
                    padV: 4,
                    onTap: _openRadarShelf,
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

  Widget _buildPoolItemCard(AveraPalette pal, Map<String, dynamic> item) {
    final id = (item['id'] as num?)?.toInt() ?? 0;
    final ck = '${item['canonical_key'] ?? ''}';
    final title = '${item['title'] ?? ''}';
    final state = '${item['state'] ?? item['decision'] ?? 'new'}';
    final sourceChannel = '${item['source_channel'] ?? item['channel'] ?? ''}';
    final note = '${item['ingest_note'] ?? ''}';
    final selected = _selectedPoolIds.contains(id);
    final target = item['wait_target'] as Map?;
    final delivery = item['delivery'] as Map?;
    final links = _candidateLinks(item);
    final origin = '${item['source_label'] ?? ''}'.trim();

    return GestureDetector(
      onTap: _batchMode && id > 0
          ? () {
              setState(() {
                if (selected) {
                  _selectedPoolIds.remove(id);
                } else {
                  _selectedPoolIds.add(id);
                }
              });
            }
          : null,
      child: Container(
        margin: const EdgeInsets.only(bottom: 10),
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: selected ? pal.accent.withValues(alpha: 0.14) : pal.card,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(
            color: selected ? pal.ink.withValues(alpha: 0.65) : AveraTokens.stroke,
            width: selected ? 1.1 : 0.75,
          ),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Row(
                    children: [
                      if (_batchMode) ...[
                        Icon(
                          selected ? Icons.check_circle_rounded : Icons.radio_button_unchecked_rounded,
                          size: 18,
                          color: selected ? pal.ink : AveraTokens.textFaint,
                        ),
                        const SizedBox(width: 8),
                      ],
                      Text(
                        ck,
                        style: TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.bold,
                          color: pal.ink,
                          fontFeatures: const [FontFeature.tabularFigures()],
                        ),
                      ),
                      const SizedBox(width: 8),
                      Flexible(
                        child: Container(
                          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                          decoration: BoxDecoration(
                            color: pal.cardHi,
                            borderRadius: BorderRadius.circular(6),
                          ),
                          child: Text(
                            '${_stateDisplayName(state)} · ${origin.isEmpty ? _channelDisplayName(sourceChannel) : origin}',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(fontSize: 10, color: AveraTokens.textDim),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 8),
                GestureDetector(
                  onTap: () => _copyMagnetLinks(ck, links),
                  child: Text(
                    '复制磁力/ED2K',
                    style: TextStyle(fontSize: 11, color: pal.ink),
                  ),
                ),
              ],
            ),
            if (title.isNotEmpty) ...[
              const SizedBox(height: 5),
              Text(
                title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w500, color: AveraTokens.textPrimary),
              ),
            ],
            if (note.isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(
                note,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
              ),
            ],
            if (delivery != null)
              Text('${delivery["message"] ?? ""}', style: const TextStyle(color: AveraTokens.textDim, fontSize: 12)),
            if (!_batchMode && state != 'fulfilled') ...[
              const SizedBox(height: 8),
              Wrap(spacing: 8, runSpacing: 8, children: [
                GlassCapsule(label: _targetLabel(target, item['target_met'] == true), active: target != null,
                  fontSize: 11, padH: 10, padV: 5, onTap: () => _waitForEdition(id, target)),
                if (delivery?['can_retry'] == true)
                  GlassCapsule(label: '重试交付', onTap: () => _deliver(id, links, retry: true))
                else if (delivery == null && _poolTools.isNotEmpty && links.isNotEmpty)
                  GlassCapsule(label: '交给下载工具', onTap: () => _deliver(id, links)),
              ]),
            ],
            if (!_batchMode) ...[
              const SizedBox(height: 8),
              Row(
                children: [
                  GlassCapsule(
                    label: '想看 / 想要',
                    active: state == 'wanted',
                    fontSize: 11,
                    padH: 10,
                    padV: 5,
                    onTap: () => _decidePoolItem(id, 'want'),
                  ),
                  const SizedBox(width: 8),
                  GlassCapsule(
                    label: '墓碑永不出现',
                    fontSize: 11,
                    padH: 10,
                    padV: 5,
                    onTap: () => _decidePoolItem(id, 'tombstone'),
                  ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildSwipeTriageDeck(AveraPalette pal) {
    final top = _poolItems.first;
    final id = (top['id'] as num).toInt();
    final ck = '${top['canonical_key'] ?? ''}';
    return Dismissible(
      key: ValueKey('swipe-$id'),
      onDismissed: (dir) {
        _decidePoolItem(id, dir == DismissDirection.startToEnd ? 'want' : 'tombstone');
      },
      background: Container(
        alignment: Alignment.centerLeft,
        padding: const EdgeInsets.only(left: 24),
        decoration: BoxDecoration(
          color: const Color(0x334ADE80),
          borderRadius: BorderRadius.circular(18),
        ),
        child: const Text('右滑 · 想看', style: TextStyle(color: Color(0xFF4ADE80), fontWeight: FontWeight.bold)),
      ),
      secondaryBackground: Container(
        alignment: Alignment.centerRight,
        padding: const EdgeInsets.only(right: 24),
        decoration: BoxDecoration(
          color: const Color(0x33FF5A5A),
          borderRadius: BorderRadius.circular(18),
        ),
        child: const Text('左滑 · 墓碑', style: TextStyle(color: AveraTokens.danger, fontWeight: FontWeight.bold)),
      ),
      child: Container(
        padding: const EdgeInsets.all(20),
        decoration: BoxDecoration(
          color: pal.card,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: AveraTokens.strokeHi),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(ck, style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold, color: pal.ink)),
            const SizedBox(height: 8),
            Text(
              '${top['ingest_note'] ?? '左滑进永久墓碑，右滑加入想看清单'}',
              style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary, height: 1.5),
            ),
            const SizedBox(height: 16),
            Row(
              children: [
                Expanded(
                  child: GlassCapsule(
                    label: '✕ 永久跳过',
                    onTap: () => _decidePoolItem(id, 'tombstone'),
                  ),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: GlassPrimaryButton(
                    label: '♥ 想看',
                    height: 38,
                    onTap: () => _decidePoolItem(id, 'want'),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
