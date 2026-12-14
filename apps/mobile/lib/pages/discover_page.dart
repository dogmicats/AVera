import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../core/app_state.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/contrast_flip_card.dart';
import '../widgets/glass_kit.dart';
import '../widgets/poster_card.dart';
import '../widgets/stills_wall.dart';
import 'detail_page.dart';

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
  List<Map<String, dynamic>> _parsedChips = const [];
  final Set<String> _droppedChips = <String>{};
  List<MediaItem> _searchFilms = const [];
  List<Map<String, dynamic>> _searchStills = const [];

  // AI Plot Tags
  List<Map<String, dynamic>> _plotTags = const [];
  String _selectedPlotTag = '';
  List<Map<String, dynamic>> _plotScenes = const [];

  // Visual Channels
  List<Map<String, dynamic>> _channels = const [];
  String _selectedChannel = '';
  List<Map<String, dynamic>> _channelResults = const [];

  // Contrast Blindbox
  List<ContrastPair> _blindbox = const [];

  // Facets
  String _facetKind = 'tag';
  List<FacetItem> _facets = const [];

  // Subscription Pool + Radar
  String _poolChannel = '';
  String _poolState = '';
  bool _swipeMode = false;
  bool _batchMode = false;
  final Set<int> _selectedPoolIds = <int>{};
  List<PoolChannelInfo> _poolChannels = const [];
  List<Map<String, dynamic>> _poolItems = const [];
  List<Map<String, dynamic>> _radarFollows = const [];

  @override
  void initState() {
    super.initState();
    _seg = widget.initialTab.clamp(0, 5);
    WidgetsBinding.instance.addPostFrameCallback((_) => _loadCurrentSegment());
  }

  @override
  void dispose() {
    _searchCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadCurrentSegment() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    switch (_seg) {
      case 1:
        await _loadPlotTags();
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

  Future<void> _runSmartSearch() async {
    final app = AveraAppScope.of(context);
    final q = _searchCtrl.text.trim();
    if (q.isEmpty) return;
    setState(() => _searching = true);
    try {
      final res = await app.api.smartSearch(q, dropChips: _droppedChips.toList());
      if (!mounted) return;
      setState(() {
        _parsedChips = ((res['parsed_chips'] as List?) ?? const [])
            .whereType<Map<String, dynamic>>()
            .toList();
        _searchFilms = ((res['films'] as List?) ?? const [])
            .whereType<Map<String, dynamic>>()
            .map(MediaItem.fromJson)
            .toList();
        _searchStills = ((res['stills'] as List?) ?? const [])
            .whereType<Map<String, dynamic>>()
            .toList();
        _searching = false;
      });
    } catch (_) {
      if (mounted) setState(() => _searching = false);
    }
  }

  Future<void> _loadPlotTags() async {
    final app = AveraAppScope.of(context);
    try {
      final res = await app.api.getJson('/api/v1/ai/plot-tags');
      final list = ((res['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
      if (!mounted) return;
      setState(() => _plotTags = list);
      if (list.isNotEmpty && _selectedPlotTag.isEmpty) {
        _selectPlotTag('${list.first['name'] ?? ''}');
      }
    } catch (_) {}
  }

  Future<void> _selectPlotTag(String tag) async {
    final app = AveraAppScope.of(context);
    setState(() => _selectedPlotTag = tag);
    try {
      final res = await app.api.getJson(
        '/api/v1/ai/plot-tags/${Uri.encodeComponent(tag)}/scenes',
        query: {'limit': '20'},
      );
      if (mounted) {
        setState(() {
          _plotScenes = ((res['items'] as List?) ?? const [])
              .whereType<Map<String, dynamic>>()
              .toList();
        });
      }
    } catch (_) {}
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
    try {
      final res = await app.api.getJson('/api/v1/facets/$_facetKind', query: {'limit': '48'});
      final raw = ((res['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
      if (mounted) {
        setState(() {
          _facets = raw.map((m) => FacetItem.fromJson(m, fallbackKind: _facetKind)).toList();
        });
      }
    } catch (_) {}
  }

  Future<void> _loadPoolAndRadar() async {
    final app = AveraAppScope.of(context);
    try {
      final results = await Future.wait([
        app.api.listPoolChannels().catchError((_) => <PoolChannelInfo>[]),
        app.api.getJson('/api/v1/pool/items', query: {
          if (_poolChannel.isNotEmpty) 'source_channel': _poolChannel,
          if (_poolState.isNotEmpty) 'state': _poolState,
          'limit': '60',
        }).catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/radar').catchError((_) => <String, dynamic>{}),
      ]);
      if (!mounted) return;
      final channels = results[0] as List<PoolChannelInfo>;
      final poolRes = results[1] as Map<String, dynamic>;
      final radarRes = results[2] as Map<String, dynamic>;
      final items = ((poolRes['items'] as List?) ?? const [])
          .whereType<Map<String, dynamic>>()
          .toList();
      final validIds = items.map((e) => (e['id'] as num?)?.toInt() ?? -1).toSet();
      setState(() {
        _poolChannels = channels;
        _poolItems = items;
        _selectedPoolIds.removeWhere((id) => !validIds.contains(id));
        _radarFollows = ((radarRes['follows'] as List?) ?? const [])
            .whereType<Map<String, dynamic>>()
            .toList();
      });
    } catch (_) {}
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
      final updated = (res['updated'] as num?)?.toInt() ?? ids.length;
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

  Future<void> _copyMagnetLinks(String ck) async {
    final app = AveraAppScope.of(context);
    try {
      final res = await app.api.getJson('/api/v1/ingest/sniff/${Uri.encodeComponent(ck)}');
      final links = ((res['items'] ?? res['links'] ?? const []) as List)
          .take(3)
          .map((e) => e is Map ? '${e['uri'] ?? e['url'] ?? ''}' : '$e')
          .where((s) => s.isNotEmpty)
          .toList();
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
    const tabs = ['三维搜', '桥段墙', '视觉频道', '反差盲盒', '分类墙', '订阅池&雷达'];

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
        Row(
          children: [
            Expanded(
              child: TextField(
                controller: _searchCtrl,
                style: const TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary),
                onSubmitted: (_) {
                  _droppedChips.clear();
                  _runSmartSearch();
                },
                decoration: InputDecoration(
                  hintText: '试试：2024年后 中字 暖光 未看过…',
                  hintStyle: const TextStyle(fontSize: 12.5, color: AveraTokens.textFaint),
                  prefixIcon: const Icon(Icons.auto_awesome_rounded, size: 18, color: AveraTokens.textDim),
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
              onTap: () {
                _droppedChips.clear();
                _runSmartSearch();
              },
            ),
          ],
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
                  _droppedChips.add(id);
                  _runSmartSearch();
                },
              );
            }).toList(),
          ),
        ],
        const SizedBox(height: 14),
        if (_searchFilms.isEmpty && _searchStills.isEmpty)
          const AveraEmptyState(
            icon: Icons.travel_explore_rounded,
            title: '三维智能检索（结构化 + 剧情 + 画面）',
            subtitle: '输入自然语言条件，支持点击移除任意解析条件胶囊，并可直接空降命中的剧情章节。',
          )
        else ...[
          if (_searchFilms.isNotEmpty) ...[
            SectionHead(title: '命中影片', count: '${_searchFilms.length} 部'),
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
    final pal = AveraThemeScope.paletteOf(context);
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, AveraTokens.bottomSafe),
      children: [
        if (_plotTags.isEmpty)
          const AveraEmptyState(
            icon: Icons.theaters_outlined,
            title: '暂无 AI 剧情桥段标签',
            subtitle: '完成字幕剧情章节分析后，受控剧情桥段标签会自动聚合在这里。',
          )
        else ...[
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: _plotTags.map((t) {
              final name = '${t['name'] ?? ''}';
              final cnt = (t['hit_count'] as num?)?.toInt() ?? 0;
              return GlassCapsule(
                label: '$name ($cnt)',
                active: name == _selectedPlotTag,
                fontSize: 11.5,
                onTap: () => _selectPlotTag(name),
              );
            }).toList(),
          ),
          const SizedBox(height: 14),
          for (final sc in _plotScenes)
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: Material(
                color: pal.card,
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(14),
                  side: const BorderSide(color: AveraTokens.stroke),
                ),
                clipBehavior: Clip.antiAlias,
                child: ListTile(
                title: Text(
                  '${sc['canonical_key'] ?? ''} · ${sc['title'] ?? ''}',
                  style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                ),
                subtitle: Text(
                  '${sc['quote_text'] ?? sc['detail'] ?? ''}',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                ),
                trailing: GlassCapsule(
                  label: clock(((sc['start_ms'] as num?)?.toInt() ?? 0) / 1000.0),
                  active: true,
                  fontSize: 11,
                  padH: 9,
                  padV: 4,
                  onTap: () {
                    final ck = '${sc['canonical_key'] ?? ''}';
                    final ms = (sc['start_ms'] as num?)?.toInt() ?? 0;
                    if (ck.isNotEmpty) {
                      Navigator.of(context).push(
                        MaterialPageRoute(
                          builder: (_) => DetailPage(
                            canonicalKey: ck,
                            initialStartSec: ms / 1000.0,
                            autoPlayOnEnter: true,
                          ),
                        ),
                      );
                    }
                  },
                ),
              ),
            ),
          ),
        ],
      ],
    );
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
    const kinds = [('tag', '标签'), ('series', '系列'), ('director', '导演'), ('studio', '片商')];
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, AveraTokens.bottomSafe),
      children: [
        Row(
          children: kinds.map((k) {
            return Padding(
              padding: const EdgeInsets.only(right: 8),
              child: GlassCapsule(
                label: k.$2,
                active: _facetKind == k.$1,
                fontSize: 12,
                onTap: () {
                  setState(() => _facetKind = k.$1);
                  _loadFacets();
                },
              ),
            );
          }).toList(),
        ),
        const SizedBox(height: 12),
        if (_facets.isEmpty)
          const AveraEmptyState(icon: Icons.category_outlined, title: '当前分类暂无条目')
        else
          GridView.builder(
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            itemCount: _facets.length,
            gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
              crossAxisCount: 3,
              crossAxisSpacing: 8,
              mainAxisSpacing: 8,
              childAspectRatio: 1.85,
            ),
            itemBuilder: (_, i) {
              final f = _facets[i];
              return Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                decoration: BoxDecoration(
                  color: pal.card,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: AveraTokens.stroke),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Text(
                      f.name,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                    ),
                    Text(
                      '${f.count} 部',
                      style: const TextStyle(fontSize: 10, color: AveraTokens.textFaint),
                    ),
                  ],
                ),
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
                    setState(() => _poolChannel = '');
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
                        setState(() => _poolChannel = ch.channel);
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
                      setState(() => _poolState = s.$1);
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
        if (activeBucket != null) ...[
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
        if (_radarFollows.isNotEmpty) ...[
          SectionHead(
            title: '追更雷达关注',
            count: '${_radarFollows.length} 位',
          ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: _radarFollows
                .map((r) => GlassCapsule(label: '${r['actor_key'] ?? ''}', fontSize: 11))
                .toList(),
          ),
          const SizedBox(height: 14),
        ],
        SectionHead(
          title: activeBucket == null ? '全部分来源订阅池' : '${activeBucket.name} · 候选条目',
          count: '${_poolItems.length} 条',
        ),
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

  Widget _buildPoolItemCard(AveraPalette pal, Map<String, dynamic> item) {
    final id = (item['id'] as num?)?.toInt() ?? 0;
    final ck = '${item['canonical_key'] ?? ''}';
    final title = '${item['title'] ?? ''}';
    final state = '${item['state'] ?? item['decision'] ?? 'new'}';
    final sourceChannel = '${item['source_channel'] ?? item['channel'] ?? ''}';
    final note = '${item['ingest_note'] ?? ''}';
    final selected = _selectedPoolIds.contains(id);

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
                            '${_stateDisplayName(state)} · ${_channelDisplayName(sourceChannel)}',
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
                  onTap: () => _copyMagnetLinks(ck),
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
