import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../theme/avera_tokens.dart';
import 'detail_page.dart';

/// 追更雷达全员目录页（同步 Web 端 RadarPage + /api/v1/radar/catalogue）：
/// - 展示全部追更演员的真实「已有 X · 缺 Y」进度条
/// - 点击任意演员可切「全部缺片 / 待发布新作 / 近期新作 / 旧作补全」或查看「全部作品目录」
class RadarCataloguePage extends StatefulWidget {
  const RadarCataloguePage({super.key, this.initialActorName});

  final String? initialActorName;

  @override
  State<RadarCataloguePage> createState() => _RadarCataloguePageState();
}

class _RadarCataloguePageState extends State<RadarCataloguePage> {
  bool _loading = true;
  bool _catLoading = false;
  List<Map<String, dynamic>> _follows = const [];
  List<Map<String, dynamic>> _items = const [];
  String _selectedActor = '';
  String _view = 'all'; // 'all' | 'missing' | 'owned'
  int _total = 0;

  @override
  void initState() {
    super.initState();
    _selectedActor = widget.initialActorName ?? '';
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadRadar();
    });
  }

  Future<void> _loadRadar() async {
    final app = AveraAppScope.of(context);
    setState(() => _loading = true);
    try {
      final res = await app.api.getJson('/api/user/radar');
      if (!mounted) return;
      final follows = ((res['follows'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      setState(() {
        _follows = follows;
        if (_selectedActor.isEmpty && follows.isNotEmpty) {
          _selectedActor = '${follows.first['actor_name'] ?? follows.first['name'] ?? ''}';
        }
        _loading = false;
      });
      if (_selectedActor.isNotEmpty) {
        await _loadCatalogue(_selectedActor, _view);
      }
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _loadCatalogue(String name, String view) async {
    if (name.isEmpty) return;
    final app = AveraAppScope.of(context);
    setState(() {
      _selectedActor = name;
      _view = view;
      _catLoading = true;
    });
    try {
      final res = await app.api.getJson(
        '/api/v1/radar/catalogue',
        query: {'name': name, 'view': view, 'offset': '0', 'limit': '50'},
      );
      if (!mounted) return;
      final list = ((res['items'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      setState(() {
        _items = list;
        _total = (res['total'] as num?)?.toInt() ?? list.length;
        _catLoading = false;
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _items = const [];
          _total = 0;
          _catLoading = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      appBar: AppBar(
        backgroundColor: AveraTokens.bgRoot,
        elevation: 0,
        title: const Text('追更雷达 · 全员目录', style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold)),
        actions: [
          IconButton(icon: const Icon(Icons.refresh_rounded, size: 20), onPressed: _loadRadar),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (_follows.isNotEmpty)
                  SizedBox(
                    height: 66,
                    child: ListView.separated(
                      scrollDirection: Axis.horizontal,
                      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
                      itemCount: _follows.length,
                      separatorBuilder: (_, __) => const SizedBox(width: 8),
                      itemBuilder: (_, i) {
                        final f = _follows[i];
                        final name = '${f['actor_name'] ?? f['name'] ?? ''}';
                        final owned = (f['owned_count'] as num?)?.toInt() ?? 0;
                        final missing = (f['missing_count'] as num?)?.toInt() ?? 0;
                        final active = name == _selectedActor;
                        return GestureDetector(
                          onTap: () => _loadCatalogue(name, _view),
                          child: Container(
                            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
                            decoration: BoxDecoration(
                              color: active ? pal.accent : pal.card,
                              borderRadius: BorderRadius.circular(12),
                              border: Border.all(
                                color: active ? pal.accent : AveraTokens.stroke,
                                width: 0.75,
                              ),
                            ),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                Text(
                                  name,
                                  style: TextStyle(
                                    fontSize: 12.5,
                                    fontWeight: FontWeight.w600,
                                    color: active ? Colors.white : AveraTokens.textPrimary,
                                  ),
                                ),
                                Text(
                                  '已有 $owned · 缺 $missing',
                                  style: TextStyle(
                                    fontSize: 10.5,
                                    color: active ? Colors.white70 : pal.ink,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        );
                      },
                    ),
                  ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(14, 6, 14, 8),
                  child: Row(
                    children: [
                      for (final v in const [('all', '全部作品'), ('missing', '缺片清单'), ('owned', '库内已有')])
                        Padding(
                          padding: const EdgeInsets.only(right: 8),
                          child: ChoiceChip(
                            label: Text(v.$2, style: const TextStyle(fontSize: 12)),
                            selected: _view == v.$1,
                            onSelected: (_) => _loadCatalogue(_selectedActor, v.$1),
                          ),
                        ),
                      const Spacer(),
                      Text('共 $_total 部', style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
                    ],
                  ),
                ),
                Expanded(
                  child: _catLoading
                      ? const Center(child: CircularProgressIndicator())
                      : _items.isEmpty
                          ? const Center(
                              child: Text('暂无作品目录记录', style: TextStyle(color: AveraTokens.textDim)),
                            )
                          : ListView.separated(
                              padding: const EdgeInsets.fromLTRB(14, 4, 14, 28),
                              itemCount: _items.length,
                              separatorBuilder: (_, __) => const SizedBox(height: 8),
                              itemBuilder: (_, i) {
                                final it = _items[i];
                                final owned = it['owned'] == true;
                                final mid = (it['metadata_id'] as num?)?.toInt() ?? 0;
                                return GestureDetector(
                                  onTap: mid <= 0
                                      ? null
                                      : () => Navigator.of(context).push(
                                            MaterialPageRoute<void>(
                                              builder: (_) => DetailPage(
                                                itemId: mid,
                                                seed: MediaItem(
                                                  id: mid,
                                                  canonicalKey: '${it['canonical_key'] ?? ''}',
                                                  number: '${it['number'] ?? ''}',
                                                  title: '${it['title'] ?? ''}',
                                                ),
                                              ),
                                            ),
                                          ),
                                  child: Container(
                                    padding: const EdgeInsets.all(11),
                                    decoration: BoxDecoration(
                                      color: pal.card,
                                      borderRadius: BorderRadius.circular(12),
                                      border: Border.all(color: AveraTokens.stroke, width: 0.75),
                                    ),
                                    child: Column(
                                      crossAxisAlignment: CrossAxisAlignment.start,
                                      children: [
                                        Row(
                                          children: [
                                            Text(
                                              '${it['number'] ?? '未知番号'}',
                                              style: TextStyle(fontSize: 13, fontWeight: FontWeight.bold, color: pal.ink),
                                            ),
                                            const SizedBox(width: 8),
                                            Container(
                                              padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                                              decoration: BoxDecoration(
                                                color: owned ? const Color(0x2234D399) : const Color(0x22F59E0B),
                                                borderRadius: BorderRadius.circular(6),
                                              ),
                                              child: Text(
                                                owned ? '已有' : '缺片',
                                                style: TextStyle(
                                                  fontSize: 10,
                                                  color: owned ? const Color(0xFF9EF0C8) : const Color(0xFFFCD34D),
                                                ),
                                              ),
                                            ),
                                            const Spacer(),
                                            Text(
                                              '${it['release_date'] ?? ''}',
                                              style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                                            ),
                                          ],
                                        ),
                                        const SizedBox(height: 4),
                                        Text(
                                          '${it['title'] ?? ''}',
                                          maxLines: 2,
                                          overflow: TextOverflow.ellipsis,
                                          style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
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
