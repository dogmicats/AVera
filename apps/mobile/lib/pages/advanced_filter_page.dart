import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../core/browse_options.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/glass_kit.dart';
import '../widgets/list_sheets.dart';
import '../widgets/poster_card.dart';
import 'detail_page.dart';

/// Single-entry Advanced Filter Page (1:1 convergence from amane-hap CastFinderPage.ets).
///
/// Supports multi-actor intersection, female/male cast counts, director include/exclude,
/// multi-library AND selection, Top-20 facet suggestions, rating/subtitle/mosaic/year,
/// and automatically restores the last saved filter snapshot.
class AdvancedFilterPage extends StatefulWidget {
  const AdvancedFilterPage({super.key});

  @override
  State<AdvancedFilterPage> createState() => _AdvancedFilterPageState();
}

class _AdvancedFilterPageState extends State<AdvancedFilterPage> {
  final _actorCtrl = TextEditingController();
  final _directorCtrl = TextEditingController();

  final List<String> _pickedActors = [];
  final Set<String> _pickedLibs = {};
  final List<String> _pickedTags = [];
  String _director = '';
  bool _directorExclude = false;
  String _fSub = '';
  String _fMosaic = '';
  String _fMyRating = '';
  String _fScore = '';
  String _fYear = '';
  String _sort = 'release';
  String _order = 'desc';

  List<Map<String, dynamic>> _topTags = const [];
  List<MediaItem> _results = const [];
  int _total = 0;
  bool _loading = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _restoreLastFilter();
      _loadTopTags();
      _search();
    });
  }

  @override
  void dispose() {
    _actorCtrl.dispose();
    _directorCtrl.dispose();
    super.dispose();
  }

  void _restoreLastFilter() {
    final app = AveraAppScope.of(context);
    final saved = app.storage.readLastCastFilter();
    if (saved == null) return;
    setState(() {
      _pickedActors
        ..clear()
        ..addAll(((saved['actors'] as List?) ?? const []).map((e) => '$e'));
      _pickedTags
        ..clear()
        ..addAll(((saved['tags'] as List?) ?? const []).map((e) => '$e'));
      _pickedLibs
        ..clear()
        ..addAll(((saved['libs'] as List?) ?? const []).map((e) => '$e'));
      _director = '${saved['director'] ?? ''}';
      _directorCtrl.text = _director;
      _directorExclude = saved['director_exclude'] == true;
      _fSub = '${saved['sub'] ?? ''}';
      _fMosaic = '${saved['mosaic'] ?? ''}';
      _fMyRating = '${saved['myrating'] ?? ''}';
      _fScore = '${saved['min_score'] ?? ''}';
      _fYear = '${saved['year'] ?? ''}';
    });
  }

  Future<void> _loadTopTags() async {
    final app = AveraAppScope.of(context);
    try {
      final res = await app.api.getJson('/api/v1/facets/top', query: {'kind': 'tag', 'limit': '20'});
      if (mounted) {
        setState(() {
          _topTags = ((res['items'] as List?) ?? const [])
              .whereType<Map<String, dynamic>>()
              .toList();
        });
      }
    } catch (_) {}
  }

  Future<void> _search() async {
    final app = AveraAppScope.of(context);
    setState(() => _loading = true);
    app.storage.saveLastCastFilter({
      'actors': _pickedActors,
      'tags': _pickedTags,
      'libs': _pickedLibs.toList(),
      'director': _director,
      'director_exclude': _directorExclude,
      'sub': _fSub,
      'mosaic': _fMosaic,
      'myrating': _fMyRating,
      'min_score': _fScore,
      'year': _fYear,
    });

    final q = <String, String>{
      'sort': _sort,
      'order': _order,
      'limit': '48',
    };
    if (_pickedActors.isNotEmpty) q['actors'] = _pickedActors.join(',');
    if (_pickedTags.isNotEmpty) q['tags'] = _pickedTags.join(',');
    if (_pickedLibs.isNotEmpty) q['libs'] = _pickedLibs.join(',');
    if (_director.trim().isNotEmpty) {
      q[_directorExclude ? 'exclude_director' : 'director'] = _director.trim();
    }
    if (_fSub.isNotEmpty) q['sub'] = _fSub;
    if (_fMosaic.isNotEmpty) q['mosaic'] = _fMosaic;
    if (_fMyRating.isNotEmpty) q['myrating'] = _fMyRating;
    if (_fScore.isNotEmpty) q['min_score'] = _fScore;
    if (_fYear == 'old') {
      q['year_to'] = '2023';
    } else if (_fYear.isNotEmpty) {
      q['year_from'] = _fYear;
    }

    try {
      final res = await app.api.listCatalogItems(q);
      if (!mounted) return;
      setState(() {
        _results = res.items;
        _total = res.total;
        _loading = false;
      });
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _openConditionDrawer() {
    final app = AveraAppScope.of(context);
    showAveraFilterSheet(
      context,
      title: '多维组合高级筛选',
      confirmLabel: '应用筛选',
      onReset: () {
        setState(() {
          _pickedActors.clear();
          _pickedTags.clear();
          _pickedLibs.clear();
          _director = '';
          _directorCtrl.clear();
          _directorExclude = false;
          _fSub = '';
          _fMosaic = '';
          _fMyRating = '';
          _fScore = '';
          _fYear = '';
        });
        Navigator.of(context).pop();
        _search();
      },
      contentBuilder: (ctx) => StatefulBuilder(
        builder: (ctx, setModal) => Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text('01 · 指定多名共演演员', style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: _actorCtrl,
                    style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                    decoration: const InputDecoration(
                      hintText: '输入演员姓名后点添加',
                      hintStyle: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                      isDense: true,
                    ),
                  ),
                ),
                GlassCapsule(
                  label: '+ 添加',
                  active: true,
                  fontSize: 11.5,
                  onTap: () {
                    final v = _actorCtrl.text.trim();
                    if (v.isNotEmpty && !_pickedActors.contains(v)) {
                      setModal(() => _pickedActors.add(v));
                      _actorCtrl.clear();
                    }
                  },
                ),
              ],
            ),
            if (_pickedActors.isNotEmpty) ...[
              const SizedBox(height: 8),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: _pickedActors
                    .map((a) => GlassCapsule(
                          label: '$a ✕',
                          active: true,
                          fontSize: 11,
                          onTap: () => setModal(() => _pickedActors.remove(a)),
                        ))
                    .toList(),
              ),
            ],
            const SizedBox(height: 14),
            const Text('02 · 导演包含 / 排除', style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
            const SizedBox(height: 6),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: _directorCtrl,
                    style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                    onChanged: (v) => _director = v,
                    decoration: const InputDecoration(
                      hintText: '输入导演名',
                      hintStyle: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                      isDense: true,
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                GlassCapsule(
                  label: _directorExclude ? '排除此导演' : '包含此导演',
                  active: _directorExclude,
                  fontSize: 11,
                  onTap: () => setModal(() => _directorExclude = !_directorExclude),
                ),
              ],
            ),
            if (app.libraries.isNotEmpty) ...[
              const SizedBox(height: 14),
              const Text('03 · 多库交集筛选（AND）', style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
              const SizedBox(height: 8),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: app.libraries.map((lib) {
                  final picked = _pickedLibs.contains(lib.libraryKey);
                  return GlassCapsule(
                    label: lib.name,
                    active: picked,
                    fontSize: 11.5,
                    onTap: () => setModal(() {
                      if (picked) {
                        _pickedLibs.remove(lib.libraryKey);
                      } else {
                        _pickedLibs.add(lib.libraryKey);
                      }
                    }),
                  );
                }).toList(),
              ),
            ],
            if (_topTags.isNotEmpty) ...[
              const SizedBox(height: 14),
              const Text('04 · 高频 Top-20 分类标签', style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
              const SizedBox(height: 8),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: _topTags.map((t) {
                  final name = '${t['name'] ?? ''}';
                  final picked = _pickedTags.contains(name);
                  return GlassCapsule(
                    label: name,
                    active: picked,
                    fontSize: 11,
                    padH: 9,
                    padV: 4,
                    onTap: () => setModal(() {
                      if (picked) {
                        _pickedTags.remove(name);
                      } else {
                        _pickedTags.add(name);
                      }
                    }),
                  );
                }).toList(),
              ),
            ],
            const SizedBox(height: 14),
            ChipGroup(
              title: '字幕',
              options: kSubOptions,
              current: _fSub,
              onPick: (k) => setModal(() => _fSub = k),
            ),
            const SizedBox(height: 12),
            ChipGroup(
              title: '版本标记',
              options: kMosaicOptions,
              current: _fMosaic,
              onPick: (k) => setModal(() => _fMosaic = k),
            ),
            const SizedBox(height: 12),
            ChipGroup(
              title: '我的评分',
              options: kMyRatingOptions,
              current: _fMyRating,
              onPick: (k) => setModal(() => _fMyRating = k),
            ),
            const SizedBox(height: 12),
            ChipGroup(
              title: '发行年份',
              options: kYearOptions,
              current: _fYear,
              onPick: (k) => setModal(() => _fYear = k),
            ),
          ],
        ),
      ),
    ).whenComplete(_search);
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final condCount = _pickedActors.length +
        _pickedTags.length +
        _pickedLibs.length +
        (_director.isNotEmpty ? 1 : 0) +
        (_fSub.isNotEmpty ? 1 : 0) +
        (_fMosaic.isNotEmpty ? 1 : 0) +
        (_fMyRating.isNotEmpty ? 1 : 0) +
        (_fYear.isNotEmpty ? 1 : 0);

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(
              title: '高级组合筛选',
              subtitle: '共演交集 · 导演包含/排除 · 多库与高频标签',
              trailing: GlassCapsule(
                label: condCount > 0 ? '条件 $condCount' : '设置条件',
                active: condCount > 0,
                fontSize: 11.5,
                onTap: _openConditionDrawer,
              ),
            ),
            ListToolbar(
              label: '命中 $_total 部',
              sortLabel: sortLabelOf(_sort),
              filterCount: condCount,
              onSort: () => showAveraSortSheet(
                context,
                options: kSortOptions,
                current: _sort,
                order: _order,
                onChanged: (k, o) {
                  setState(() {
                    _sort = k;
                    _order = o;
                  });
                  _search();
                },
              ),
              onFilter: _openConditionDrawer,
            ),
            Expanded(
              child: _loading
                  ? Center(child: CircularProgressIndicator(color: pal.accent))
                  : _results.isEmpty
                      ? AveraEmptyState(
                          icon: Icons.filter_list_off_rounded,
                          title: '暂无符合组合条件的影片',
                          actionLabel: '调整条件',
                          onAction: _openConditionDrawer,
                        )
                      : GridView.builder(
                          padding: const EdgeInsets.fromLTRB(16, 4, 16, 28),
                          itemCount: _results.length,
                          gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                            crossAxisCount: 3,
                            crossAxisSpacing: 10,
                            mainAxisSpacing: 12,
                            childAspectRatio: 0.49,
                          ),
                          itemBuilder: (_, i) => PosterCard(
                            item: _results[i],
                            onTap: () => Navigator.of(context).push(
                              MaterialPageRoute(
                                builder: (_) => DetailPage(
                                  canonicalKey: _results[i].canonicalKey,
                                  previewItem: _results[i],
                                ),
                              ),
                            ),
                          ),
                        ),
            ),
          ],
        ),
      ),
    );
  }
}
