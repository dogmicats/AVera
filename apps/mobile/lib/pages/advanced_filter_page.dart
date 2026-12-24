import 'dart:async';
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

class _VisualTermFacet {
  const _VisualTermFacet({required this.id, required this.name, required this.count});
  final String id;
  final String name;
  final int count;
}

class _PlotTagFacet {
  const _PlotTagFacet({required this.name, required this.count});
  final String name;
  final int count;
}

class _PickedActor {
  const _PickedActor({required this.id, required this.name});
  final int id;
  final String name;

  Map<String, dynamic> toJson() => {'id': id, 'name': name};
  static _PickedActor? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = raw['id'] is num ? (raw['id'] as num).toInt() : int.tryParse('${raw['id'] ?? ''}') ?? 0;
    final name = '${raw['name'] ?? ''}'.trim();
    if (id <= 0 || name.isEmpty) return null;
    return _PickedActor(id: id, name: name);
  }
}

class _QuickRecipe {
  const _QuickRecipe(this.name, this.apply);
  final String name;
  final void Function(_AdvancedFilterPageState s) apply;
}

const List<ChipOption> _kStockChoices = [
  ChipOption('', '全部片源'),
  ChipOption('no_local', '无本地片源（仅云端）'),
  ChipOption('local', '有本地片源'),
  ChipOption('mixed', '云端+本地双份'),
  ChipOption('offline', '仅离线'),
];

const List<ChipOption> _kDurationChoices = [
  ChipOption('', '不限'),
  ChipOption('short', '短片 <30分'),
  ChipOption('medium', '常规 30–90分'),
  ChipOption('long', '长片 90–150分'),
  ChipOption('epic', '超长 >150分'),
];

const List<ChipOption> _kAdvStateChoices = [
  ChipOption('', '不限'),
  ChipOption('unwatched', '未看'),
  ChipOption('watched', '已看'),
  ChipOption('fav', '收藏'),
];

const List<String> _kMarkChoices = ['中字', '无码', '破解', 'LTX', '流出'];

const List<({String key, String label})> _kVisualGroups = [
  (key: 'outfit', label: '穿搭'),
  (key: 'look', label: '外观'),
  (key: 'state', label: '状态'),
  (key: 'scene', label: '场景'),
];

const Set<String> _kPersonalQueryKeys = {
  'satisfied',
  'min_satisfaction',
  'has_picks',
  'watchlater',
};

/// Advanced Filter v2 (Web parity):
/// - 5-Tab Condition Builder: 基础与片源 / 视觉造型 / 剧情桥段 / 演员与阵容 / 标签与出处
/// - Stock `no_local` (cloud-only without local NAS copy)
/// - Visual terms (4 groups) & plot tags with AND/OR toggle + Include/Exclude
/// - AI depth flags (`has_story`, `has_chapters`, `has_visual`) & Personal (`satisfied`, `has_picks`, `watchlater`)
/// - Save shared combinations as live self-updating「我的片单」 (`filter.library_query`)
class AdvancedFilterPage extends StatefulWidget {
  const AdvancedFilterPage({super.key});

  @override
  State<AdvancedFilterPage> createState() => _AdvancedFilterPageState();
}

class _AdvancedFilterPageState extends State<AdvancedFilterPage> {
  static const int _pageSize = 48;

  final ScrollController _scrollCtrl = ScrollController();
  final _actorCtrl = TextEditingController();
  final _directorCtrl = TextEditingController();
  final _studioCtrl = TextEditingController();
  final _seriesCtrl = TextEditingController();
  final _keywordCtrl = TextEditingController();
  final _visualSearchCtrl = TextEditingController();
  final _plotSearchCtrl = TextEditingController();
  final _tagSearchCtrl = TextEditingController();
  Timer? _actorDebounce;

  // Base & source
  String _stock = '';
  String _sub = '';
  String _durationBucket = '';
  String _state = '';
  bool _watchLater = false;
  final List<String> _marks = [];
  String _myRating = '';
  bool _hasStory = false;
  bool _hasChapters = false;
  bool _hasVisual = false;
  bool _satisfied = false;
  int _minSatisfaction = 0;
  bool _hasPicks = false;

  // Visual terms
  final List<String> _visualTerms = [];
  final List<String> _excludeVisualTerms = [];
  String _visualMode = 'and';

  // Plot tags
  final List<String> _plotTags = [];
  final List<String> _excludePlotTags = [];
  String _plotMode = 'and';

  // Cast
  final List<_PickedActor> _pickedActors = [];
  final List<_PickedActor> _excludedActors = [];
  final List<int> _femaleN = [];
  final List<int> _maleN = [];
  int _femaleMin = 0;
  int _maleMin = 0;
  String _ageBand = '';

  // Tags & metadata
  final List<String> _pickedTags = [];
  final List<String> _excludedTags = [];
  final Set<String> _pickedLibs = {};
  String _director = '';
  bool _directorExclude = false;
  String _studio = '';
  String _series = '';
  String _keyword = '';
  String _year = '';
  String _sort = 'recent';
  String _order = 'desc';

  // Facets & suggestions
  Map<String, List<_VisualTermFacet>> _visualFacets = const {};
  List<_PlotTagFacet> _plotFacets = const [];
  Map<String, int> _facetCounts = const {};
  List<Map<String, dynamic>> _topTags = const [];
  List<_PickedActor> _actorSuggestions = const [];
  bool _searchingActors = false;

  // Results
  List<MediaItem> _results = const [];
  int _total = 0;
  bool _loading = false;
  bool _loadingMore = false;
  String _activeRecipe = '';

  late final List<_QuickRecipe> _recipes = [
    _QuickRecipe('仅云端高分 · 待存本地', (s) {
      s._clearAllState();
      s._stock = 'no_local';
      s._myRating = '4';
    }),
    _QuickRecipe('有视觉小说 · 未看', (s) {
      s._clearAllState();
      s._hasStory = true;
      s._state = 'unwatched';
    }),
    _QuickRecipe('单女中字精品', (s) {
      s._clearAllState();
      s._femaleN.add(1);
      s._marks.add('中字');
    }),
    _QuickRecipe('已打卡反复回味', (s) {
      s._clearAllState();
      s._minSatisfaction = 2;
    }),
    _QuickRecipe('近两年破解', (s) {
      s._clearAllState();
      s._marks.add('破解');
      s._year = '${DateTime.now().year - 1}';
    }),
  ];

  @override
  void initState() {
    super.initState();
    _scrollCtrl.addListener(_onScroll);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _restoreLastFilter();
      _loadFacets();
      _loadTopTags();
      _search(reset: true);
    });
  }

  @override
  void dispose() {
    _actorDebounce?.cancel();
    _scrollCtrl.dispose();
    _actorCtrl.dispose();
    _directorCtrl.dispose();
    _studioCtrl.dispose();
    _seriesCtrl.dispose();
    _keywordCtrl.dispose();
    _visualSearchCtrl.dispose();
    _plotSearchCtrl.dispose();
    _tagSearchCtrl.dispose();
    super.dispose();
  }

  void _onScroll() {
    if (_loading || _loadingMore || _results.length >= _total) return;
    if (_scrollCtrl.position.pixels >= _scrollCtrl.position.maxScrollExtent - 360) {
      _search(reset: false);
    }
  }

  void _clearAllState() {
    _stock = '';
    _sub = '';
    _durationBucket = '';
    _state = '';
    _watchLater = false;
    _marks.clear();
    _myRating = '';
    _hasStory = false;
    _hasChapters = false;
    _hasVisual = false;
    _satisfied = false;
    _minSatisfaction = 0;
    _hasPicks = false;
    _visualTerms.clear();
    _excludeVisualTerms.clear();
    _visualMode = 'and';
    _plotTags.clear();
    _excludePlotTags.clear();
    _plotMode = 'and';
    _pickedActors.clear();
    _excludedActors.clear();
    _femaleN.clear();
    _maleN.clear();
    _femaleMin = 0;
    _maleMin = 0;
    _ageBand = '';
    _pickedTags.clear();
    _excludedTags.clear();
    _pickedLibs.clear();
    _director = '';
    _directorCtrl.clear();
    _directorExclude = false;
    _studio = '';
    _studioCtrl.clear();
    _series = '';
    _seriesCtrl.clear();
    _keyword = '';
    _keywordCtrl.clear();
    _year = '';
    _activeRecipe = '';
  }

  void _restoreLastFilter() {
    final app = AveraAppScope.of(context);
    final saved = app.storage.readLastCastFilter();
    if (saved == null) return;
    setState(() {
      _stock = '${saved['stock'] ?? ''}';
      _sub = '${saved['sub'] ?? ''}';
      _durationBucket = '${saved['duration_bucket'] ?? ''}';
      _state = '${saved['state'] ?? ''}';
      _watchLater = saved['watchlater'] == true;
      _marks
        ..clear()
        ..addAll(((saved['marks'] as List?) ?? const []).map((e) => '$e'));
      _myRating = '${saved['myrating'] ?? ''}';
      _hasStory = saved['has_story'] == true;
      _hasChapters = saved['has_chapters'] == true;
      _hasVisual = saved['has_visual'] == true;
      _satisfied = saved['satisfied'] == true;
      _minSatisfaction = saved['min_satisfaction'] is num ? (saved['min_satisfaction'] as num).toInt() : 0;
      _hasPicks = saved['has_picks'] == true;
      _visualTerms
        ..clear()
        ..addAll(((saved['visual_terms'] as List?) ?? const []).map((e) => '$e'));
      _excludeVisualTerms
        ..clear()
        ..addAll(((saved['exclude_visual_terms'] as List?) ?? const []).map((e) => '$e'));
      _visualMode = saved['visual_mode'] == 'or' ? 'or' : 'and';
      _plotTags
        ..clear()
        ..addAll(((saved['plot_tags'] as List?) ?? const []).map((e) => '$e'));
      _excludePlotTags
        ..clear()
        ..addAll(((saved['exclude_plot_tags'] as List?) ?? const []).map((e) => '$e'));
      _plotMode = saved['plot_mode'] == 'or' ? 'or' : 'and';
      _pickedActors
        ..clear()
        ..addAll(((saved['actor_objs'] as List?) ?? const [])
            .map(_PickedActor.fromJson)
            .whereType<_PickedActor>());
      _excludedActors
        ..clear()
        ..addAll(((saved['exclude_actor_objs'] as List?) ?? const [])
            .map(_PickedActor.fromJson)
            .whereType<_PickedActor>());
      _femaleN
        ..clear()
        ..addAll(((saved['female_n'] as List?) ?? const []).whereType<num>().map((e) => e.toInt()));
      _maleN
        ..clear()
        ..addAll(((saved['male_n'] as List?) ?? const []).whereType<num>().map((e) => e.toInt()));
      _femaleMin = saved['female_min'] is num ? (saved['female_min'] as num).toInt() : 0;
      _maleMin = saved['male_min'] is num ? (saved['male_min'] as num).toInt() : 0;
      _ageBand = '${saved['age_band'] ?? ''}';
      _pickedTags
        ..clear()
        ..addAll(((saved['tags'] as List?) ?? const []).map((e) => '$e'));
      _excludedTags
        ..clear()
        ..addAll(((saved['exclude_tags'] as List?) ?? const []).map((e) => '$e'));
      _pickedLibs
        ..clear()
        ..addAll(((saved['libs'] as List?) ?? const []).map((e) => '$e'));
      _director = '${saved['director'] ?? ''}';
      _directorCtrl.text = _director;
      _directorExclude = saved['director_exclude'] == true;
      _studio = '${saved['studio'] ?? ''}';
      _studioCtrl.text = _studio;
      _series = '${saved['series'] ?? ''}';
      _seriesCtrl.text = _series;
      _keyword = '${saved['q'] ?? ''}';
      _keywordCtrl.text = _keyword;
      _year = '${saved['year'] ?? ''}';
    });
  }

  Future<void> _loadFacets() async {
    final app = AveraAppScope.of(context);
    try {
      final res = await app.api.getJson('/api/v1/filter/facets');
      if (!mounted) return;
      final rawVisual = res['visual'] is Map ? Map<String, dynamic>.from(res['visual'] as Map) : const <String, dynamic>{};
      final visualMap = <String, List<_VisualTermFacet>>{};
      for (final g in _kVisualGroups) {
        final list = < _VisualTermFacet>[];
        final rawList = rawVisual[g.key];
        if (rawList is List) {
          for (final e in rawList) {
            if (e is! Map) continue;
            final id = '${e['id'] ?? ''}'.trim();
            final name = '${e['name'] ?? ''}'.trim();
            final count = e['count'] is num ? (e['count'] as num).toInt() : 0;
            if (id.isNotEmpty && name.isNotEmpty && count > 0) {
              list.add(_VisualTermFacet(id: id, name: name, count: count));
            }
          }
        }
        visualMap[g.key] = list;
      }
      final plotList = <_PlotTagFacet>[];
      if (res['plot_tags'] is List) {
        for (final e in res['plot_tags'] as List) {
          if (e is! Map) continue;
          final name = '${e['name'] ?? ''}'.trim();
          final count = e['count'] is num ? (e['count'] as num).toInt() : 0;
          if (name.isNotEmpty && count > 0) {
            plotList.add(_PlotTagFacet(name: name, count: count));
          }
        }
      }
      final counts = <String, int>{};
      if (res['counts'] is Map) {
        for (final entry in (res['counts'] as Map).entries) {
          counts['${entry.key}'] = entry.value is num ? (entry.value as num).toInt() : 0;
        }
      }
      setState(() {
        _visualFacets = visualMap;
        _plotFacets = plotList;
        _facetCounts = counts;
      });
    } catch (_) {}
  }

  Future<void> _loadTopTags() async {
    final app = AveraAppScope.of(context);
    try {
      final res = await app.api.getJson('/api/v1/facets/top', query: const {'kind': 'tag', 'limit': '80'});
      if (!mounted) return;
      setState(() {
        _topTags = ((res['items'] as List?) ?? const [])
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
      });
    } catch (_) {}
  }

  Future<void> _fetchActorSuggestions(String query, VoidCallback refreshModal) async {
    final kw = query.trim();
    if (kw.isEmpty) {
      _actorSuggestions = const [];
      _searchingActors = false;
      refreshModal();
      return;
    }
    _searchingActors = true;
    refreshModal();
    try {
      final app = AveraAppScope.of(context);
      final res = await app.api.getJson('/api/user/actors', query: {'q': kw, 'limit': '12'});
      final out = <_PickedActor>[];
      final raw = res['items'];
      if (raw is List) {
        for (final e in raw) {
          final a = _PickedActor.fromJson(e);
          if (a != null) out.add(a);
        }
      }
      _actorSuggestions = out;
    } catch (_) {
      _actorSuggestions = const [];
    } finally {
      _searchingActors = false;
      refreshModal();
    }
  }

  Map<String, String> _buildFilterParams() {
    final q = <String, String>{};
    if (_stock.isNotEmpty) q['stock'] = _stock;
    if (_sub.isNotEmpty) q['sub'] = _sub;
    if (_durationBucket.isNotEmpty) q['duration_bucket'] = _durationBucket;
    if (_state.isNotEmpty) q['state'] = _state;
    if (_watchLater) q['watchlater'] = '1';
    if (_marks.isNotEmpty) q['marks'] = _marks.join(',');
    if (_myRating.isNotEmpty) q['myrating'] = _myRating;
    if (_hasStory) q['has_story'] = '1';
    if (_hasChapters) q['has_chapters'] = '1';
    if (_hasVisual) q['has_visual'] = '1';
    if (_minSatisfaction >= 2) {
      q['min_satisfaction'] = '$_minSatisfaction';
    } else if (_satisfied) {
      q['satisfied'] = '1';
    }
    if (_hasPicks) q['has_picks'] = '1';
    if (_visualTerms.isNotEmpty) {
      q['visual_terms'] = _visualTerms.join(',');
      if (_visualMode == 'or') q['visual_mode'] = 'or';
    }
    if (_excludeVisualTerms.isNotEmpty) {
      q['exclude_visual_terms'] = _excludeVisualTerms.join(',');
    }
    if (_plotTags.isNotEmpty) {
      q['plot_tags'] = _plotTags.join(',');
      if (_plotMode == 'or') q['plot_mode'] = 'or';
    }
    if (_excludePlotTags.isNotEmpty) {
      q['exclude_plot_tags'] = _excludePlotTags.join(',');
    }
    if (_pickedActors.isNotEmpty) {
      q['actor_id'] = _pickedActors.map((a) => '${a.id}').join(',');
    }
    if (_excludedActors.isNotEmpty) {
      q['exclude_actor_id'] = _excludedActors.map((a) => '${a.id}').join(',');
    }
    if (_femaleMin > 0) {
      q['female_min'] = '$_femaleMin';
    } else if (_femaleN.isNotEmpty) {
      q['female_n'] = _femaleN.join(',');
    }
    if (_maleMin > 0) {
      q['male_min'] = '$_maleMin';
    } else if (_maleN.isNotEmpty) {
      q['male_n'] = _maleN.join(',');
    }
    if (_ageBand.isNotEmpty) {
      final parts = _ageBand.split('-');
      if (parts.length == 2) {
        q['cast_age_min'] = parts[0];
        q['cast_age_max'] = parts[1];
      }
    }
    if (_pickedTags.isNotEmpty) q['tag_names'] = _pickedTags.join(',');
    if (_excludedTags.isNotEmpty) q['exclude_tag_names'] = _excludedTags.join(',');
    if (_pickedLibs.isNotEmpty) q['libs'] = _pickedLibs.join(',');
    if (_director.trim().isNotEmpty) {
      q[_directorExclude ? 'exclude_director' : 'director'] = _director.trim();
    }
    if (_studio.trim().isNotEmpty) q['studio'] = _studio.trim();
    if (_series.trim().isNotEmpty) q['series'] = _series.trim();
    if (_keyword.trim().isNotEmpty) q['q'] = _keyword.trim();
    if (_year == 'old') {
      q['year_to'] = '2023';
    } else if (_year.isNotEmpty) {
      q['year_from'] = _year;
    }
    return q;
  }

  Future<void> _search({required bool reset}) async {
    final app = AveraAppScope.of(context);
    if (reset) {
      setState(() => _loading = true);
      app.storage.saveLastCastFilter({
        'stock': _stock,
        'sub': _sub,
        'duration_bucket': _durationBucket,
        'state': _state,
        'watchlater': _watchLater,
        'marks': _marks,
        'myrating': _myRating,
        'has_story': _hasStory,
        'has_chapters': _hasChapters,
        'has_visual': _hasVisual,
        'satisfied': _satisfied,
        'min_satisfaction': _minSatisfaction,
        'has_picks': _hasPicks,
        'visual_terms': _visualTerms,
        'exclude_visual_terms': _excludeVisualTerms,
        'visual_mode': _visualMode,
        'plot_tags': _plotTags,
        'exclude_plot_tags': _excludePlotTags,
        'plot_mode': _plotMode,
        'actor_objs': _pickedActors.map((a) => a.toJson()).toList(),
        'exclude_actor_objs': _excludedActors.map((a) => a.toJson()).toList(),
        'female_n': _femaleN,
        'male_n': _maleN,
        'female_min': _femaleMin,
        'male_min': _maleMin,
        'age_band': _ageBand,
        'tags': _pickedTags,
        'exclude_tags': _excludedTags,
        'libs': _pickedLibs.toList(),
        'director': _director,
        'director_exclude': _directorExclude,
        'studio': _studio,
        'series': _series,
        'q': _keyword,
        'year': _year,
      });
    } else {
      setState(() => _loadingMore = true);
    }

    final q = _buildFilterParams()
      ..['sort'] = _sort
      ..['order'] = _order
      ..['limit'] = '$_pageSize'
      ..['offset'] = reset ? '0' : '${_results.length}';

    try {
      final res = await app.api.listCatalogItems(q);
      if (!mounted) return;
      setState(() {
        _results = reset ? res.items : [..._results, ...res.items];
        _total = res.total;
        _loading = false;
        _loadingMore = false;
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _loading = false;
          _loadingMore = false;
        });
      }
    }
  }

  String _visualNameOf(String id) {
    for (final list in _visualFacets.values) {
      for (final item in list) {
        if (item.id == id) return item.name;
      }
    }
    return id;
  }

  List<({String label, bool exclude, VoidCallback onRemove})> _buildActiveChips(AveraAppState app) {
    final chips = <({String label, bool exclude, VoidCallback onRemove})>[];
    void add(String label, VoidCallback rm, {bool exclude = false}) {
      chips.add((
        label: label,
        exclude: exclude,
        onRemove: () {
          setState(() {
            _activeRecipe = '';
            rm();
          });
          _search(reset: true);
        },
      ));
    }

    if (_stock.isNotEmpty) {
      final opt = _kStockChoices.firstWhere((e) => e.key == _stock, orElse: () => ChipOption(_stock, _stock));
      add(opt.label, () => _stock = '');
    }
    if (_hasStory) add('有视觉小说', () => _hasStory = false);
    if (_hasChapters) add('已拆解剧情', () => _hasChapters = false);
    if (_hasVisual) add('有剧照索引', () => _hasVisual = false);
    if (_sub == 'zh') add('有中文字幕', () => _sub = '');
    if (_state.isNotEmpty) {
      final opt = _kAdvStateChoices.firstWhere((e) => e.key == _state, orElse: () => ChipOption(_state, _state));
      add(opt.label, () => _state = '');
    }
    if (_watchLater) add('稍后再看', () => _watchLater = false);
    if (_myRating.isNotEmpty) add('★$_myRating+', () => _myRating = '');
    if (_minSatisfaction >= 2) {
      add('打卡 ≥ $_minSatisfaction 次', () {
        _minSatisfaction = 0;
        _satisfied = false;
      });
    } else if (_satisfied) {
      add('已打卡', () => _satisfied = false);
    }
    if (_hasPicks) add('有高光瞬间', () => _hasPicks = false);
    for (final mk in List<String>.from(_marks)) {
      add(mk, () => _marks.remove(mk));
    }
    if (_durationBucket.isNotEmpty) {
      final opt = _kDurationChoices.firstWhere((e) => e.key == _durationBucket, orElse: () => ChipOption(_durationBucket, _durationBucket));
      add(opt.label, () => _durationBucket = '');
    }
    for (final vt in List<String>.from(_visualTerms)) {
      final suffix = _visualTerms.length > 1 && _visualMode == 'or' ? ' (或)' : '';
      add('造型: ${_visualNameOf(vt)}$suffix', () => _visualTerms.remove(vt));
    }
    for (final vt in List<String>.from(_excludeVisualTerms)) {
      add('排除造型: ${_visualNameOf(vt)}', () => _excludeVisualTerms.remove(vt), exclude: true);
    }
    for (final pt in List<String>.from(_plotTags)) {
      final suffix = _plotTags.length > 1 && _plotMode == 'or' ? ' (或)' : '';
      add('剧情: $pt$suffix', () => _plotTags.remove(pt));
    }
    for (final pt in List<String>.from(_excludePlotTags)) {
      add('排除剧情: $pt', () => _excludePlotTags.remove(pt), exclude: true);
    }
    for (final a in List<_PickedActor>.from(_pickedActors)) {
      add('演员: ${a.name}', () => _pickedActors.removeWhere((x) => x.id == a.id));
    }
    for (final a in List<_PickedActor>.from(_excludedActors)) {
      add('排除演员: ${a.name}', () => _excludedActors.removeWhere((x) => x.id == a.id), exclude: true);
    }
    for (final n in List<int>.from(_femaleN)) {
      add('女演员 $n人', () => _femaleN.remove(n));
    }
    if (_femaleMin > 0) add('女演员 $_femaleMin人+', () => _femaleMin = 0);
    for (final n in List<int>.from(_maleN)) {
      add('男演员 $n人', () => _maleN.remove(n));
    }
    if (_maleMin > 0) add('男演员 $_maleMin人+', () => _maleMin = 0);
    if (_ageBand.isNotEmpty) add('年龄 $_ageBand', () => _ageBand = '');
    for (final t in List<String>.from(_pickedTags)) {
      add('标签: $t', () => _pickedTags.remove(t));
    }
    for (final t in List<String>.from(_excludedTags)) {
      add('排除标签: $t', () => _excludedTags.remove(t), exclude: true);
    }
    if (_director.trim().isNotEmpty) {
      add('${_directorExclude ? '排除导演' : '导演'}: ${_director.trim()}', () {
        _director = '';
        _directorCtrl.clear();
        _directorExclude = false;
      }, exclude: _directorExclude);
    }
    if (_studio.trim().isNotEmpty) {
      add('厂牌: ${_studio.trim()}', () {
        _studio = '';
        _studioCtrl.clear();
      });
    }
    if (_series.trim().isNotEmpty) {
      add('系列: ${_series.trim()}', () {
        _series = '';
        _seriesCtrl.clear();
      });
    }
    if (_year.isNotEmpty) add('年份: ${_year == 'old' ? '≤2023' : '$_year+'}', () => _year = '');
    if (_keyword.trim().isNotEmpty) {
      add('片名/番号: ${_keyword.trim()}', () {
        _keyword = '';
        _keywordCtrl.clear();
      });
    }
    for (final lk in List<String>.from(_pickedLibs)) {
      final lib = app.libraries.where((e) => e.libraryKey == lk).firstOrNull;
      add('片库: ${lib?.name ?? lk}', () => _pickedLibs.remove(lk));
    }
    return chips;
  }

  Future<void> _openSavePlaylistDialog() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.isAdmin) return;
    final lq = _buildFilterParams();
    if (lq.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('请先选择至少一个筛选条件后再保存为我的片单')),
      );
      return;
    }
    final hasPersonal = lq.keys.any(_kPersonalQueryKeys.contains);
    final chips = _buildActiveChips(app);
    final defaultName = _activeRecipe.isNotEmpty
        ? _activeRecipe
        : chips.take(2).map((c) => c.label).join(' · ');
    final nameCtrl = TextEditingController(
      text: defaultName.length > 60 ? defaultName.substring(0, 60) : defaultName,
    );
    var isPrivate = hasPersonal;
    var pinned = !hasPersonal;
    var saving = false;

    await showDialog<void>(
      context: context,
      builder: (dctx) => StatefulBuilder(
        builder: (dctx, setDlg) => AlertDialog(
          backgroundColor: AveraThemeScope.paletteOf(context).bgRaised,
          title: const Text('保存为我的片单', style: TextStyle(fontSize: 16, color: AveraTokens.textPrimary)),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              TextField(
                controller: nameCtrl,
                style: const TextStyle(color: AveraTokens.textPrimary),
                decoration: const InputDecoration(labelText: '片单名称', hintText: '如：仅云端高分待存本地'),
              ),
              const SizedBox(height: 8),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('显示在首页', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                value: pinned && !isPrivate && !hasPersonal,
                onChanged: (isPrivate || hasPersonal) ? null : (v) => setDlg(() => pinned = v),
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('设为私密', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                subtitle: Text(
                  hasPersonal ? '包含个人打卡/高光/稍后再看记录，仅允许私密保存' : '隐藏于首页、搜索和推荐',
                  style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                ),
                value: isPrivate || hasPersonal,
                onChanged: hasPersonal ? null : (v) => setDlg(() => isPrivate = v),
              ),
              const SizedBox(height: 6),
              Text(
                hasPersonal
                    ? '将保存当前命中的 $_total 部影片为私密片单，不会暴露给其他成员。'
                    : '动态片单：后续新入库或新完成剧照/剧情分析的影片符合条件会自动加入。',
                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
              ),
            ],
          ),
          actions: [
            TextButton(onPressed: saving ? null : () => Navigator.of(dctx).pop(), child: const Text('取消')),
            FilledButton(
              onPressed: saving
                  ? null
                  : () async {
                      final name = nameCtrl.text.trim();
                      if (name.isEmpty) return;
                      setDlg(() => saving = true);
                      try {
                        final enforcePrivate = isPrivate || hasPersonal;
                        final body = <String, dynamic>{
                          'name': name,
                          'icon': '✨',
                          'pinned': !enforcePrivate && pinned,
                          'visibility_mode': enforcePrivate ? 'private' : 'normal',
                          'default_sort': _sort,
                          'filter': hasPersonal ? <String, dynamic>{} : <String, dynamic>{'library_query': lq},
                        };
                        if (hasPersonal) {
                          final keys = _results.map((m) => m.canonicalKey).where((k) => k.isNotEmpty).toList();
                          if (keys.isEmpty) {
                            setDlg(() => saving = false);
                            if (mounted) {
                              ScaffoldMessenger.of(context).showSnackBar(
                                const SnackBar(content: Text('当前没有命中影片，无法保存私密片单')),
                              );
                            }
                            return;
                          }
                          body['include_keys'] = keys;
                        }
                        await app.api.postJson('/api/v1/groups', body: body);
                        if (dctx.mounted) Navigator.of(dctx).pop();
                        if (mounted) {
                          ScaffoldMessenger.of(context).showSnackBar(
                            SnackBar(
                              content: Text(
                                hasPersonal
                                    ? '已保存为私密「我的片单」'
                                    : '已保存为动态「我的片单」（新入库自动更新）',
                              ),
                            ),
                          );
                        }
                      } catch (_) {
                        setDlg(() => saving = false);
                        if (mounted) {
                          ScaffoldMessenger.of(context).showSnackBar(
                            const SnackBar(content: Text('片单保存失败，请检查网络或权限')),
                          );
                        }
                      }
                    },
              child: Text(saving ? '保存中…' : '保存片单'),
            ),
          ],
        ),
      ),
    );
    nameCtrl.dispose();
  }

  Widget _buildDualChip({
    required BuildContext context,
    required String label,
    int? count,
    required bool included,
    required bool excluded,
    required VoidCallback onInclude,
    required VoidCallback onExclude,
  }) {
    final pal = AveraThemeScope.paletteOf(context);
    final bg = excluded
        ? const Color(0x28F43F5E)
        : included
            ? pal.accent.withValues(alpha: 0.22)
            : pal.card;
    final border = excluded
        ? const Color(0x88FB7185)
        : included
            ? pal.ink.withValues(alpha: 0.60)
            : AveraTokens.stroke;
    final textColor = excluded
        ? const Color(0xFFFECDD3)
        : included
            ? pal.ink
            : AveraTokens.textPrimary;

    return Container(
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: border, width: (included || excluded) ? 1 : 0.6),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          InkWell(
            borderRadius: const BorderRadius.horizontal(left: Radius.circular(16)),
            onTap: onInclude,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(10, 6, 6, 6),
              child: Text(
                count != null ? '$label $count' : label,
                style: TextStyle(
                  fontSize: 11.5,
                  color: textColor,
                  decoration: excluded ? TextDecoration.lineThrough : null,
                  fontWeight: included ? FontWeight.w600 : FontWeight.normal,
                ),
              ),
            ),
          ),
          Container(width: 0.6, height: 18, color: border),
          InkWell(
            borderRadius: const BorderRadius.horizontal(right: Radius.circular(16)),
            onTap: onExclude,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 6),
              child: Icon(
                Icons.remove_rounded,
                size: 13,
                color: excluded ? const Color(0xFFFDA4AF) : AveraTokens.textDim,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildModeSwitch(String mode, ValueChanged<String> onChanged) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        GlassCapsule(
          label: '同时满足 (且)',
          active: mode == 'and',
          fontSize: 11,
          padH: 9,
          padV: 4,
          onTap: () => onChanged('and'),
        ),
        const SizedBox(width: 6),
        GlassCapsule(
          label: '满足任一 (或)',
          active: mode == 'or',
          fontSize: 11,
          padH: 9,
          padV: 4,
          onTap: () => onChanged('or'),
        ),
      ],
    );
  }

  void _openConditionDrawer({int initialTab = 0}) {
    final app = AveraAppScope.of(context);
    var tabIndex = initialTab;
    var visualGroup = 'outfit';
    var visualKw = _visualSearchCtrl.text;
    var plotKw = _plotSearchCtrl.text;
    var tagKw = _tagSearchCtrl.text;

    showAveraFilterSheet(
      context,
      title: '多维组合高级筛选',
      confirmLabel: '应用筛选',
      onReset: () {
        setState(() => _clearAllState());
        Navigator.of(context).pop();
        _search(reset: true);
      },
      contentBuilder: (ctx) => StatefulBuilder(
        builder: (ctx, setModal) {
          final tabLabels = const ['基础与片源', '视觉造型', '剧情桥段', '演员与阵容', '标签与出处'];
          final noLocalCnt = _facetCounts['no_local'] ?? 0;
          final localCnt = _facetCounts['local'] ?? 0;
          final storyCnt = _facetCounts['has_story'] ?? 0;
          final chapCnt = _facetCounts['has_chapters'] ?? 0;
          final visCnt = _facetCounts['has_visual'] ?? 0;
          final satCnt = _facetCounts['satisfied'] ?? 0;
          final pickCnt = _facetCounts['has_picks'] ?? 0;

          return Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  children: [
                    for (var i = 0; i < tabLabels.length; i++) ...[
                      GlassCapsule(
                        label: tabLabels[i],
                        active: tabIndex == i,
                        fontSize: 11.5,
                        padH: 11,
                        padV: 6,
                        onTap: () => setModal(() => tabIndex = i),
                      ),
                      const SizedBox(width: 6),
                    ],
                  ],
                ),
              ),
              const SizedBox(height: 14),

              // TAB 0: 基础与片源
              if (tabIndex == 0) ...[
                ChipGroup(
                  title: '片源位置',
                  current: _stock,
                  options: [
                    const ChipOption('', '全部片源'),
                    ChipOption('no_local', noLocalCnt > 0 ? '无本地片源（仅云端 $noLocalCnt）' : '无本地片源（仅云端）'),
                    ChipOption('local', localCnt > 0 ? '有本地片源 ($localCnt)' : '有本地片源'),
                    const ChipOption('mixed', '云端+本地双份'),
                    const ChipOption('offline', '仅离线'),
                  ],
                  onPick: (k) => setModal(() {
                    _activeRecipe = '';
                    _stock = _stock == k ? '' : k;
                  }),
                ),
                const SizedBox(height: 14),
                const Text('AI 与内容加工', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    GlassCapsule(
                      label: storyCnt > 0 ? '有视觉小说 $storyCnt' : '有视觉小说',
                      active: _hasStory,
                      fontSize: 11.5,
                      onTap: () => setModal(() => _hasStory = !_hasStory),
                    ),
                    GlassCapsule(
                      label: chapCnt > 0 ? '已拆解剧情 $chapCnt' : '已拆解剧情',
                      active: _hasChapters,
                      fontSize: 11.5,
                      onTap: () => setModal(() => _hasChapters = !_hasChapters),
                    ),
                    GlassCapsule(
                      label: visCnt > 0 ? '有剧照索引 $visCnt' : '有剧照索引',
                      active: _hasVisual,
                      fontSize: 11.5,
                      onTap: () => setModal(() => _hasVisual = !_hasVisual),
                    ),
                    GlassCapsule(
                      label: '有中文字幕',
                      active: _sub == 'zh',
                      fontSize: 11.5,
                      onTap: () => setModal(() => _sub = _sub == 'zh' ? '' : 'zh'),
                    ),
                  ],
                ),
                const SizedBox(height: 14),
                ChipGroup(
                  title: '观看状态',
                  current: _state,
                  options: _kAdvStateChoices,
                  onPick: (k) => setModal(() => _state = _state == k ? '' : k),
                ),
                const SizedBox(height: 12),
                const Text('个人记录与评分', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    GlassCapsule(
                      label: '稍后再看',
                      active: _watchLater,
                      fontSize: 11.5,
                      onTap: () => setModal(() => _watchLater = !_watchLater),
                    ),
                    GlassCapsule(
                      label: '★4+',
                      active: _myRating == '4',
                      fontSize: 11.5,
                      onTap: () => setModal(() => _myRating = _myRating == '4' ? '' : '4'),
                    ),
                    GlassCapsule(
                      label: '★5',
                      active: _myRating == '5',
                      fontSize: 11.5,
                      onTap: () => setModal(() => _myRating = _myRating == '5' ? '' : '5'),
                    ),
                    GlassCapsule(
                      label: satCnt > 0 ? '已打卡 $satCnt' : '已打卡',
                      active: _satisfied && _minSatisfaction == 0,
                      fontSize: 11.5,
                      onTap: () => setModal(() {
                        _satisfied = !(_satisfied && _minSatisfaction == 0);
                        _minSatisfaction = 0;
                      }),
                    ),
                    GlassCapsule(
                      label: '打卡 ≥ 2 次',
                      active: _minSatisfaction == 2,
                      fontSize: 11.5,
                      onTap: () => setModal(() {
                        _minSatisfaction = _minSatisfaction == 2 ? 0 : 2;
                        _satisfied = false;
                      }),
                    ),
                    GlassCapsule(
                      label: pickCnt > 0 ? '有高光瞬间 $pickCnt' : '有高光瞬间',
                      active: _hasPicks,
                      fontSize: 11.5,
                      onTap: () => setModal(() => _hasPicks = !_hasPicks),
                    ),
                  ],
                ),
                const SizedBox(height: 14),
                const Text('版本标记', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: _kMarkChoices.map((mk) {
                    final on = _marks.contains(mk);
                    return GlassCapsule(
                      label: mk,
                      active: on,
                      fontSize: 11.5,
                      onTap: () => setModal(() {
                        if (on) {
                          _marks.remove(mk);
                        } else {
                          _marks.add(mk);
                        }
                      }),
                    );
                  }).toList(),
                ),
                const SizedBox(height: 14),
                ChipGroup(
                  title: '片长区间',
                  current: _durationBucket,
                  options: _kDurationChoices,
                  onPick: (k) => setModal(() => _durationBucket = _durationBucket == k ? '' : k),
                ),
              ],

              // TAB 1: 视觉造型
              if (tabIndex == 1) ...[
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: _kVisualGroups.map((g) {
                    final list = _visualFacets[g.key] ?? const [];
                    return GlassCapsule(
                      label: '${g.label} ${list.length}',
                      active: visualGroup == g.key,
                      fontSize: 11.5,
                      onTap: () => setModal(() => visualGroup = g.key),
                    );
                  }).toList(),
                ),
                const SizedBox(height: 10),
                Row(
                  children: [
                    _buildModeSwitch(_visualMode, (m) => setModal(() => _visualMode = m)),
                    const Spacer(),
                    const Text('点标签包含 · 点 − 排除', style: TextStyle(fontSize: 10.5, color: AveraTokens.textFaint)),
                  ],
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: _visualSearchCtrl,
                  style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                  decoration: const InputDecoration(hintText: '搜索造型词条…', isDense: true),
                  onChanged: (v) => setModal(() => visualKw = v),
                ),
                const SizedBox(height: 10),
                Builder(builder: (_) {
                  final list = (_visualFacets[visualGroup] ?? const []).where((it) {
                    final kw = visualKw.trim().toLowerCase();
                    return kw.isEmpty || it.name.toLowerCase().contains(kw) || it.id.toLowerCase().contains(kw);
                  }).toList();
                  if (list.isEmpty) {
                    return const Text('暂无匹配的视觉造型词条', style: TextStyle(fontSize: 12, color: AveraTokens.textDim));
                  }
                  return Wrap(
                    spacing: 7,
                    runSpacing: 7,
                    children: list.map((term) {
                      return _buildDualChip(
                        context: ctx,
                        label: term.name,
                        count: term.count,
                        included: _visualTerms.contains(term.id),
                        excluded: _excludeVisualTerms.contains(term.id),
                        onInclude: () => setModal(() {
                          if (_visualTerms.contains(term.id)) {
                            _visualTerms.remove(term.id);
                          } else if (_visualTerms.length < 12) {
                            _visualTerms.add(term.id);
                            _excludeVisualTerms.remove(term.id);
                          }
                        }),
                        onExclude: () => setModal(() {
                          if (_excludeVisualTerms.contains(term.id)) {
                            _excludeVisualTerms.remove(term.id);
                          } else if (_excludeVisualTerms.length < 12) {
                            _excludeVisualTerms.add(term.id);
                            _visualTerms.remove(term.id);
                          }
                        }),
                      );
                    }).toList(),
                  );
                }),
              ],

              // TAB 2: 剧情桥段
              if (tabIndex == 2) ...[
                Row(
                  children: [
                    _buildModeSwitch(_plotMode, (m) => setModal(() => _plotMode = m)),
                    const Spacer(),
                    const Text('点标签包含 · 点 − 排除', style: TextStyle(fontSize: 10.5, color: AveraTokens.textFaint)),
                  ],
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: _plotSearchCtrl,
                  style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                  decoration: const InputDecoration(hintText: '搜索已拆解剧情桥段…', isDense: true),
                  onChanged: (v) => setModal(() => plotKw = v),
                ),
                const SizedBox(height: 10),
                Builder(builder: (_) {
                  final list = _plotFacets.where((it) {
                    final kw = plotKw.trim().toLowerCase();
                    return kw.isEmpty || it.name.toLowerCase().contains(kw);
                  }).toList();
                  if (list.isEmpty) {
                    return const Text('暂无匹配的剧情桥段', style: TextStyle(fontSize: 12, color: AveraTokens.textDim));
                  }
                  return Wrap(
                    spacing: 7,
                    runSpacing: 7,
                    children: list.map((pt) {
                      return _buildDualChip(
                        context: ctx,
                        label: pt.name,
                        count: pt.count,
                        included: _plotTags.contains(pt.name),
                        excluded: _excludePlotTags.contains(pt.name),
                        onInclude: () => setModal(() {
                          if (_plotTags.contains(pt.name)) {
                            _plotTags.remove(pt.name);
                          } else if (_plotTags.length < 12) {
                            _plotTags.add(pt.name);
                            _excludePlotTags.remove(pt.name);
                          }
                        }),
                        onExclude: () => setModal(() {
                          if (_excludePlotTags.contains(pt.name)) {
                            _excludePlotTags.remove(pt.name);
                          } else if (_excludePlotTags.length < 12) {
                            _excludePlotTags.add(pt.name);
                            _plotTags.remove(pt.name);
                          }
                        }),
                      );
                    }).toList(),
                  );
                }),
              ],

              // TAB 3: 演员与阵容
              if (tabIndex == 3) ...[
                const Text('搜索演员（点名字包含 · 点 − 排除）', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                const SizedBox(height: 6),
                TextField(
                  controller: _actorCtrl,
                  style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                  decoration: const InputDecoration(hintText: '输入演员姓名即时搜索…', isDense: true),
                  onChanged: (v) {
                    _actorDebounce?.cancel();
                    _actorDebounce = Timer(const Duration(milliseconds: 250), () {
                      _fetchActorSuggestions(v, () => setModal(() {}));
                    });
                  },
                ),
                const SizedBox(height: 8),
                if (_searchingActors)
                  const Text('正在搜索演员…', style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim))
                else if (_actorSuggestions.isNotEmpty)
                  Wrap(
                    spacing: 7,
                    runSpacing: 7,
                    children: _actorSuggestions.map((a) {
                      return _buildDualChip(
                        context: ctx,
                        label: a.name,
                        included: _pickedActors.any((x) => x.id == a.id),
                        excluded: _excludedActors.any((x) => x.id == a.id),
                        onInclude: () => setModal(() {
                          if (_pickedActors.any((x) => x.id == a.id)) {
                            _pickedActors.removeWhere((x) => x.id == a.id);
                          } else if (_pickedActors.length < 20) {
                            _pickedActors.add(a);
                            _excludedActors.removeWhere((x) => x.id == a.id);
                          }
                        }),
                        onExclude: () => setModal(() {
                          if (_excludedActors.any((x) => x.id == a.id)) {
                            _excludedActors.removeWhere((x) => x.id == a.id);
                          } else if (_excludedActors.length < 20) {
                            _excludedActors.add(a);
                            _pickedActors.removeWhere((x) => x.id == a.id);
                          }
                        }),
                      );
                    }).toList(),
                  ),
                const SizedBox(height: 14),
                const Text('女演员数', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    for (final n in [1, 2, 3])
                      GlassCapsule(
                        label: '$n人',
                        active: _femaleN.contains(n),
                        fontSize: 11.5,
                        onTap: () => setModal(() {
                          _femaleMin = 0;
                          if (_femaleN.contains(n)) {
                            _femaleN.remove(n);
                          } else {
                            _femaleN.add(n);
                          }
                        }),
                      ),
                    GlassCapsule(
                      label: '4人+',
                      active: _femaleMin == 4,
                      fontSize: 11.5,
                      onTap: () => setModal(() {
                        _femaleN.clear();
                        _femaleMin = _femaleMin == 4 ? 0 : 4;
                      }),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                const Text('男演员数', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    for (final n in [1, 2])
                      GlassCapsule(
                        label: '$n人',
                        active: _maleN.contains(n),
                        fontSize: 11.5,
                        onTap: () => setModal(() {
                          _maleMin = 0;
                          if (_maleN.contains(n)) {
                            _maleN.remove(n);
                          } else {
                            _maleN.add(n);
                          }
                        }),
                      ),
                    GlassCapsule(
                      label: '3人+',
                      active: _maleMin == 3,
                      fontSize: 11.5,
                      onTap: () => setModal(() {
                        _maleN.clear();
                        _maleMin = _maleMin == 3 ? 0 : 3;
                      }),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                ChipGroup(
                  title: '出演年龄',
                  current: _ageBand,
                  options: kAgeBands,
                  onPick: (k) => setModal(() => _ageBand = _ageBand == k ? '' : k),
                ),
              ],

              // TAB 4: 标签与出处
              if (tabIndex == 4) ...[
                ChipGroup(
                  title: '发行年份',
                  current: _year,
                  options: kYearOptions,
                  onPick: (k) => setModal(() => _year = _year == k ? '' : k),
                ),
                const SizedBox(height: 12),
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _directorCtrl,
                        style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                        onChanged: (v) => _director = v,
                        decoration: const InputDecoration(hintText: '导演名', isDense: true),
                      ),
                    ),
                    const SizedBox(width: 8),
                    GlassCapsule(
                      label: _directorExclude ? '排除导演' : '包含导演',
                      active: _directorExclude,
                      fontSize: 11,
                      onTap: () => setModal(() => _directorExclude = !_directorExclude),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _studioCtrl,
                        style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                        onChanged: (v) => _studio = v,
                        decoration: const InputDecoration(hintText: '厂牌', isDense: true),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: TextField(
                        controller: _seriesCtrl,
                        style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                        onChanged: (v) => _series = v,
                        decoration: const InputDecoration(hintText: '系列', isDense: true),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: _keywordCtrl,
                  style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                  onChanged: (v) => _keyword = v,
                  decoration: const InputDecoration(hintText: '片名或番号包含（可选）', isDense: true),
                ),
                if (app.libraries.isNotEmpty) ...[
                  const SizedBox(height: 12),
                  const Text('指定片库（多选交集）', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                  const SizedBox(height: 6),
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
                const SizedBox(height: 12),
                Row(
                  children: const [
                    Text('多标签筛选', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                    Spacer(),
                    Text('点标签包含 · 点 − 排除', style: TextStyle(fontSize: 10.5, color: AveraTokens.textFaint)),
                  ],
                ),
                const SizedBox(height: 6),
                TextField(
                  controller: _tagSearchCtrl,
                  style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                  decoration: const InputDecoration(hintText: '筛选标签…', isDense: true),
                  onChanged: (v) => setModal(() => tagKw = v),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: _topTags.where((t) {
                    final n = '${t['name'] ?? ''}';
                    final kw = tagKw.trim().toLowerCase();
                    return n.isNotEmpty && (kw.isEmpty || n.toLowerCase().contains(kw));
                  }).map((t) {
                    final name = '${t['name'] ?? ''}';
                    final count = t['count'] is num ? (t['count'] as num).toInt() : null;
                    return _buildDualChip(
                      context: ctx,
                      label: name,
                      count: count,
                      included: _pickedTags.contains(name),
                      excluded: _excludedTags.contains(name),
                      onInclude: () => setModal(() {
                        if (_pickedTags.contains(name)) {
                          _pickedTags.remove(name);
                        } else if (_pickedTags.length < 12) {
                          _pickedTags.add(name);
                          _excludedTags.remove(name);
                        }
                      }),
                      onExclude: () => setModal(() {
                        if (_excludedTags.contains(name)) {
                          _excludedTags.remove(name);
                        } else if (_excludedTags.length < 12) {
                          _excludedTags.add(name);
                          _pickedTags.remove(name);
                        }
                      }),
                    );
                  }).toList(),
                ),
              ],
            ],
          );
        },
      ),
    ).whenComplete(() => _search(reset: true));
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final chips = _buildActiveChips(app);
    final condCount = chips.length;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(
              title: '高级筛选',
              subtitle: '造型 · 桥段 · 无本地片源 · 动态片单',
              trailing: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (condCount > 0 && app.isAdmin) ...[
                    GlassCapsule(
                      label: '存为片单',
                      icon: Icons.bookmark_add_outlined,
                      active: true,
                      fontSize: 11.5,
                      onTap: _openSavePlaylistDialog,
                    ),
                    const SizedBox(width: 6),
                  ],
                  GlassCapsule(
                    label: condCount > 0 ? '条件 $condCount' : '设置条件',
                    icon: Icons.tune_rounded,
                    active: condCount > 0,
                    fontSize: 11.5,
                    onTap: () => _openConditionDrawer(),
                  ),
                ],
              ),
            ),

            // Quick Recipes strip
            SizedBox(
              height: 36,
              child: ListView.separated(
                padding: const EdgeInsets.symmetric(horizontal: 16),
                scrollDirection: Axis.horizontal,
                itemCount: _recipes.length,
                separatorBuilder: (_, __) => const SizedBox(width: 8),
                itemBuilder: (_, i) {
                  final r = _recipes[i];
                  final on = _activeRecipe == r.name;
                  return GlassCapsule(
                    label: r.name,
                    active: on,
                    fontSize: 11.5,
                    padH: 11,
                    padV: 5,
                    onTap: () {
                      setState(() {
                        if (on) {
                          _clearAllState();
                        } else {
                          r.apply(this);
                          _activeRecipe = r.name;
                        }
                      });
                      _search(reset: true);
                    },
                  );
                },
              ),
            ),

            // Quick 5-tab entry strip
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 2),
              child: SizedBox(
                height: 32,
                child: ListView(
                  scrollDirection: Axis.horizontal,
                  children: [
                    GlassCapsule(
                      label: '片源/AI',
                      active: _stock.isNotEmpty || _hasStory || _hasChapters || _hasVisual || _satisfied || _minSatisfaction > 0 || _hasPicks,
                      fontSize: 11,
                      onTap: () => _openConditionDrawer(initialTab: 0),
                    ),
                    const SizedBox(width: 6),
                    GlassCapsule(
                      label: (_visualTerms.isNotEmpty || _excludeVisualTerms.isNotEmpty)
                          ? '视觉造型 ${_visualTerms.length + _excludeVisualTerms.length}'
                          : '视觉造型',
                      active: _visualTerms.isNotEmpty || _excludeVisualTerms.isNotEmpty,
                      fontSize: 11,
                      onTap: () => _openConditionDrawer(initialTab: 1),
                    ),
                    const SizedBox(width: 6),
                    GlassCapsule(
                      label: (_plotTags.isNotEmpty || _excludePlotTags.isNotEmpty)
                          ? '剧情桥段 ${_plotTags.length + _excludePlotTags.length}'
                          : '剧情桥段',
                      active: _plotTags.isNotEmpty || _excludePlotTags.isNotEmpty,
                      fontSize: 11,
                      onTap: () => _openConditionDrawer(initialTab: 2),
                    ),
                    const SizedBox(width: 6),
                    GlassCapsule(
                      label: '演员阵容',
                      active: _pickedActors.isNotEmpty || _excludedActors.isNotEmpty || _femaleN.isNotEmpty || _maleN.isNotEmpty,
                      fontSize: 11,
                      onTap: () => _openConditionDrawer(initialTab: 3),
                    ),
                    const SizedBox(width: 6),
                    GlassCapsule(
                      label: '标签出处',
                      active: _pickedTags.isNotEmpty || _excludedTags.isNotEmpty || _director.isNotEmpty || _year.isNotEmpty,
                      fontSize: 11,
                      onTap: () => _openConditionDrawer(initialTab: 4),
                    ),
                  ],
                ),
              ),
            ),

            // Active condition chips
            if (chips.isNotEmpty)
              SizedBox(
                height: 36,
                child: ListView.separated(
                  padding: const EdgeInsets.fromLTRB(16, 4, 16, 2),
                  scrollDirection: Axis.horizontal,
                  itemCount: chips.length + 1,
                  separatorBuilder: (_, __) => const SizedBox(width: 6),
                  itemBuilder: (_, i) {
                    if (i == chips.length) {
                      return GlassCapsule(
                        label: '清空',
                        fontSize: 11,
                        padH: 9,
                        padV: 4,
                        onTap: () {
                          setState(() => _clearAllState());
                          _search(reset: true);
                        },
                      );
                    }
                    final c = chips[i];
                    return GestureDetector(
                      onTap: c.onRemove,
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                        decoration: BoxDecoration(
                          color: c.exclude
                              ? const Color(0x28F43F5E)
                              : pal.accent.withValues(alpha: 0.22),
                          borderRadius: BorderRadius.circular(14),
                          border: Border.all(
                            color: c.exclude
                                ? const Color(0x88FB7185)
                                : pal.ink.withValues(alpha: 0.52),
                            width: 0.8,
                          ),
                        ),
                        child: Text(
                          '${c.label} ✕',
                          style: TextStyle(
                            fontSize: 11,
                            color: c.exclude ? const Color(0xFFFECDD3) : pal.ink,
                          ),
                        ),
                      ),
                    );
                  },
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
                  _search(reset: true);
                },
              ),
              onFilter: () => _openConditionDrawer(),
            ),
            Expanded(
              child: _loading
                  ? Center(child: CircularProgressIndicator(color: pal.accent))
                  : _results.isEmpty
                      ? AveraEmptyState(
                          icon: Icons.filter_list_off_rounded,
                          title: '暂无符合组合条件的影片',
                          actionLabel: '调整条件',
                          onAction: () => _openConditionDrawer(),
                        )
                      : GridView.builder(
                          controller: _scrollCtrl,
                          padding: const EdgeInsets.fromLTRB(16, 4, 16, 28),
                          itemCount: _results.length + (_loadingMore ? 1 : 0),
                          gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                            crossAxisCount: 3,
                            crossAxisSpacing: 10,
                            mainAxisSpacing: 12,
                            childAspectRatio: 0.49,
                          ),
                          itemBuilder: (_, i) {
                            if (i >= _results.length) {
                              return Center(child: CircularProgressIndicator(color: pal.accent, strokeWidth: 2));
                            }
                            return PosterCard(
                              item: _results[i],
                              onTap: () => Navigator.of(context).push(
                                MaterialPageRoute(
                                  builder: (_) => DetailPage(
                                    canonicalKey: _results[i].canonicalKey,
                                    previewItem: _results[i],
                                  ),
                                ),
                              ),
                            );
                          },
                        ),
            ),
          ],
        ),
      ),
    );
  }
}
