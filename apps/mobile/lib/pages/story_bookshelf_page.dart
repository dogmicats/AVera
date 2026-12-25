import 'dart:async';
import 'package:flutter/material.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/glass_kit.dart';
import 'detail_page.dart';

/// 故事书架 & 未成书选稿台（与 Web 端 Scheme B 暗金书腰画册对齐）：
/// - 「书架」：双列暗金书腰画册（书名与原片清晰区分、宽松间距、排序切换）
/// - 「未成书」：选稿台（女优名单、章数、剧情简介、情绪筛选、原地执笔不跳走）
/// - 内置阅读器入口与 3 档无声高清短动图策略偏好（静帧纯享 / 精选呼吸 / 每章主图）
class StoryBookshelfPage extends StatefulWidget {
  const StoryBookshelfPage({super.key});

  @override
  State<StoryBookshelfPage> createState() => _StoryBookshelfPageState();
}

class _StoryBookshelfPageState extends State<StoryBookshelfPage> {
  String _tab = 'books'; // 'books' | 'unwritten'
  String _sort = 'recent';
  String _mood = '';
  String _query = '';
  final TextEditingController _searchCtrl = TextEditingController();
  Timer? _debounce;

  List<Map<String, dynamic>> _items = const [];
  int _total = 0;
  int _storyTotal = 0;
  int _unwrittenTotal = 0;
  bool _loading = true;
  bool _loadingMore = false;
  bool _hasMore = false;
  String _error = '';
  int _reqSeq = 0;
  final Set<int> _writingIds = <int>{};
  String _clipMode = 'curated'; // 'off' | 'curated' | 'chapter'

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _reload();
    });
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _searchCtrl.dispose();
    super.dispose();
  }

  int _midOf(Map<String, dynamic> it) {
    final mid = (it['metadata_id'] as num?)?.toInt() ?? 0;
    if (mid > 0) return mid;
    return (it['id'] as num?)?.toInt() ?? 0;
  }

  String _bookTitleOf(Map<String, dynamic> it) {
    final st = '${it['story_title'] ?? ''}'.trim();
    if (st.isNotEmpty) return st;
    final t = '${it['title'] ?? ''}'.trim();
    if (t.isNotEmpty) return t;
    final n = '${it['number'] ?? ''}'.trim();
    return n.isNotEmpty ? n : '未命名故事';
  }

  String _originSubOf(Map<String, dynamic> it) {
    final bt = _bookTitleOf(it);
    final orig = '${it['title'] ?? ''}'.trim();
    final numStr = '${it['number'] ?? ''}'.trim();
    if (orig.isNotEmpty && orig != bt) {
      return numStr.isNotEmpty ? '$numStr · $orig' : orig;
    }
    return numStr;
  }

  String _actorsOf(Map<String, dynamic> it) {
    final raw = it['actors'];
    if (raw is List && raw.isNotEmpty) {
      return raw.take(3).map((e) => '$e').where((e) => e.trim().isNotEmpty).join(' / ');
    }
    return '';
  }

  Future<void> _reload() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) {
      setState(() => _loading = false);
      return;
    }
    final seq = ++_reqSeq;
    setState(() {
      _loading = true;
      _error = '';
    });
    try {
      final qp = <String, String>{
        'limit': '36',
        'offset': '0',
        'include_counts': '1',
        if (_query.trim().isNotEmpty) 'q': _query.trim(),
        if (_tab == 'books') 'story_only': '1',
        if (_tab == 'unwritten') 'exclude_story': '1',
        if (_tab == 'books' && _sort != 'recent') 'sort': _sort,
        if (_tab == 'unwritten' && _mood.isNotEmpty) 'mood': _mood,
      };
      final res = await app.api.getJson('/api/v1/ai/analyzed', query: qp);
      if (!mounted || seq != _reqSeq) return;
      final list = ((res['items'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      final total = (res['total'] as num?)?.toInt() ?? list.length;
      setState(() {
        _items = list;
        _total = total;
        if (res['story_total'] is num) {
          _storyTotal = (res['story_total'] as num).toInt();
        } else if (_tab == 'books') {
          _storyTotal = total;
        }
        if (res['unwritten_total'] is num) {
          _unwrittenTotal = (res['unwritten_total'] as num).toInt();
        } else if (_tab == 'unwritten') {
          _unwrittenTotal = total;
        }
        _hasMore = list.length < total;
        _loading = false;
        _error = '';
      });
    } catch (_) {
      if (mounted && seq == _reqSeq) {
        setState(() {
          _loading = false;
          _error = '加载故事书架失败，请检查网络连接后重试';
        });
      }
    }
  }

  Future<void> _loadMore() async {
    if (_loading || _loadingMore || !_hasMore) return;
    final app = AveraAppScope.of(context);
    final seq = _reqSeq;
    setState(() => _loadingMore = true);
    try {
      final qp = <String, String>{
        'limit': '36',
        'offset': '${_items.length}',
        'include_counts': '1',
        if (_query.trim().isNotEmpty) 'q': _query.trim(),
        if (_tab == 'books') 'story_only': '1',
        if (_tab == 'unwritten') 'exclude_story': '1',
        if (_tab == 'books' && _sort != 'recent') 'sort': _sort,
        if (_tab == 'unwritten' && _mood.isNotEmpty) 'mood': _mood,
      };
      final res = await app.api.getJson('/api/v1/ai/analyzed', query: qp);
      if (!mounted || seq != _reqSeq) return;
      final more = ((res['items'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      final total = (res['total'] as num?)?.toInt() ?? (_items.length + more.length);
      final seen = _items.map(_midOf).toSet();
      final dedup = more.where((m) => seen.add(_midOf(m))).toList();
      setState(() {
        _items = [..._items, ...dedup];
        _total = total;
        _hasMore = _items.length < total && more.isNotEmpty;
        _loadingMore = false;
      });
    } catch (_) {
      if (mounted && seq == _reqSeq) setState(() => _loadingMore = false);
    }
  }

  Future<void> _startWriteInPlace(Map<String, dynamic> it) async {
    final mid = _midOf(it);
    if (mid <= 0 || _writingIds.contains(mid)) return;
    final app = AveraAppScope.of(context);
    setState(() => _writingIds.add(mid));
    try {
      final res = await app.api.getJson(
        '/api/user/story/$mid',
        query: const {
          'style': 'ultimate',
          'regen': '0',
          'auto': '0',
          'voices': '1',
          'previous': '0',
          'read_only': '0',
          'deferred': '1',
        },
      );
      if (!mounted) return;
      final pending = res['pending'] == true;
      final ok = res['ok'] == true || pending;
      if (ok) {
        if (!pending) {
          setState(() => _writingIds.remove(mid));
        }
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              pending
                  ? '已开始执笔《${it['number'] ?? it['title'] ?? ''}》，写完后自动上架书架'
                  : '《${_bookTitleOf(it)}》已成书，可切到书架直接阅读',
            ),
          ),
        );
        if (!pending) {
          _reload();
        }
      } else {
        setState(() => _writingIds.remove(mid));
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('${res['error'] ?? '暂时无法启动执笔'}')),
        );
      }
    } catch (_) {
      if (!mounted) return;
      setState(() => _writingIds.remove(mid));
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('网络异常，暂时无法启动执笔')),
      );
    }
  }

  void _openReader(Map<String, dynamic> it) {
    final mid = _midOf(it);
    if (mid <= 0) return;
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => _BookshelfStoryReaderPage(
          metaId: mid,
          bookTitle: _bookTitleOf(it),
          number: '${it['number'] ?? ''}',
          initialClipMode: _clipMode,
          onClipModeChanged: (m) {
            if (mounted) setState(() => _clipMode = m);
          },
        ),
      ),
    );
  }

  void _openDetail(Map<String, dynamic> it) {
    final mid = _midOf(it);
    final ck = '${it['canonical_key'] ?? ''}'.trim();
    final numStr = '${it['number'] ?? ''}'.trim();
    final key = ck.isNotEmpty ? ck : numStr;
    if (mid <= 0 || key.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('缺少作品标识，暂无法打开详情')));
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => DetailPage(
          canonicalKey: key,
          previewItem: MediaItem(
            id: mid,
            canonicalKey: key,
            number: numStr.isNotEmpty ? numStr : key,
            title: '${it['title'] ?? ''}',
            poster: '${it['poster'] ?? ''}',
            fanart: '${it['fanart'] ?? ''}',
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    const gold = Color(0xFFE6BC7B);

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      appBar: AppBar(
        backgroundColor: AveraTokens.bgRoot,
        elevation: 0,
        title: const Text('故事书架', style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold)),
        actions: [
          Padding(
            padding: const EdgeInsets.only(right: 12),
            child: Center(
              child: Container(
                padding: const EdgeInsets.all(3),
                decoration: BoxDecoration(
                  color: pal.card,
                  borderRadius: BorderRadius.circular(11),
                  border: Border.all(color: AveraTokens.stroke, width: 0.75),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    _segBtn('书架${_storyTotal > 0 ? ' $_storyTotal' : ''}', _tab == 'books', gold, () {
                      if (_tab != 'books') {
                        setState(() => _tab = 'books');
                        _reload();
                      }
                    }),
                    _segBtn('未成书${_unwrittenTotal > 0 ? ' $_unwrittenTotal' : ''}', _tab == 'unwritten', gold, () {
                      if (_tab != 'unwritten') {
                        setState(() => _tab = 'unwritten');
                        _reload();
                      }
                    }),
                  ],
                ),
              ),
            ),
          ),
        ],
      ),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 4, 14, 8),
            child: TextField(
              controller: _searchCtrl,
              style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 13.5),
              decoration: InputDecoration(
                hintText: _tab == 'books' ? '搜书名、番号或剧情…' : '搜未成书影片、演员或简介…',
                hintStyle: const TextStyle(color: AveraTokens.textFaint, fontSize: 13),
                prefixIcon: const Icon(Icons.search_rounded, size: 18, color: AveraTokens.textDim),
                filled: true,
                fillColor: pal.card,
                isDense: true,
                contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                border: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(12),
                  borderSide: const BorderSide(color: AveraTokens.stroke, width: 0.75),
                ),
                enabledBorder: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(12),
                  borderSide: const BorderSide(color: AveraTokens.stroke, width: 0.75),
                ),
              ),
              onChanged: (v) {
                _query = v;
                _debounce?.cancel();
                _debounce = Timer(const Duration(milliseconds: 320), _reload);
              },
            ),
          ),
          SizedBox(
            height: 36,
            child: ListView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: 14),
              children: _tab == 'books'
                  ? [
                      _chip('最近更新', _sort == 'recent', gold, () {
                        setState(() => _sort = 'recent');
                        _reload();
                      }),
                      _chip('章节最多', _sort == 'chapters', gold, () {
                        setState(() => _sort = 'chapters');
                        _reload();
                      }),
                      _chip('随机漫步', _sort == 'random', gold, () {
                        setState(() => _sort = 'random');
                        _reload();
                      }),
                    ]
                  : [
                      _chip('全部', _mood.isEmpty, gold, () {
                        setState(() => _mood = '');
                        _reload();
                      }),
                      _chip('台词丰富', _mood == 'dialogue', gold, () {
                        setState(() => _mood = 'dialogue');
                        _reload();
                      }),
                      _chip('长篇剧情', _mood == 'long', gold, () {
                        setState(() => _mood = 'long');
                        _reload();
                      }),
                      _chip('最近拆解', _mood == 'recent', gold, () {
                        setState(() => _mood = 'recent');
                        _reload();
                      }),
                      _chip('我收藏的', _mood == 'favorite', gold, () {
                        setState(() => _mood = 'favorite');
                        _reload();
                      }),
                    ],
            ),
          ),
          const SizedBox(height: 6),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator(color: gold))
                : _error.isNotEmpty
                    ? Center(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(_error, style: const TextStyle(color: AveraTokens.textDim, fontSize: 13.5)),
                            const SizedBox(height: 10),
                            OutlinedButton(onPressed: _reload, child: const Text('重试')),
                          ],
                        ),
                      )
                    : _items.isEmpty
                    ? Center(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(
                              _tab == 'books' ? '书架上还没有已成书的轻小说' : '没有符合条件的未成书影片',
                              style: const TextStyle(color: AveraTokens.textDim, fontSize: 13.5),
                            ),
                            if (_tab == 'books' && _unwrittenTotal > 0) ...[
                              const SizedBox(height: 10),
                              TextButton(
                                onPressed: () {
                                  setState(() => _tab = 'unwritten');
                                  _reload();
                                },
                                child: Text('去「未成书」挑一本执笔 ($_unwrittenTotal 部可选) ›',
                                    style: const TextStyle(color: gold)),
                              ),
                            ],
                          ],
                        ),
                      )
                    : NotificationListener<ScrollNotification>(
                        onNotification: (n) {
                          if (n.metrics.pixels >= n.metrics.maxScrollExtent - 280) {
                            _loadMore();
                          }
                          return false;
                        },
                        child: _tab == 'books'
                            ? GridView.builder(
                                padding: const EdgeInsets.fromLTRB(16, 6, 16, 28),
                                gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                                  crossAxisCount: 2,
                                  crossAxisSpacing: 16,
                                  mainAxisSpacing: 20,
                                  childAspectRatio: 0.60,
                                ),
                                itemCount: _items.length,
                                itemBuilder: (_, i) => _buildBookCard(app, _items[i], gold),
                              )
                            : ListView.separated(
                                padding: const EdgeInsets.fromLTRB(14, 4, 14, 28),
                                itemCount: _items.length,
                                separatorBuilder: (_, __) => const SizedBox(height: 10),
                                itemBuilder: (_, i) => _buildUnwrittenCard(app, pal, _items[i], gold),
                              ),
                      ),
          ),
        ],
      ),
    );
  }

  Widget _segBtn(String label, bool active, Color gold, VoidCallback onTap) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: active ? gold : Colors.transparent,
          borderRadius: BorderRadius.circular(8),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 12,
            fontWeight: active ? FontWeight.bold : FontWeight.normal,
            color: active ? const Color(0xFF16111F) : AveraTokens.textDim,
          ),
        ),
      ),
    );
  }

  Widget _chip(String label, bool active, Color gold, VoidCallback onTap) {
    return Padding(
      padding: const EdgeInsets.only(right: 8),
      child: GestureDetector(
        onTap: onTap,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 6),
          decoration: BoxDecoration(
            color: active ? gold.withValues(alpha: 0.22) : AveraThemeScope.paletteOf(context).card,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(
              color: active ? gold.withValues(alpha: 0.55) : AveraTokens.stroke,
              width: 0.75,
            ),
          ),
          child: Text(
            label,
            style: TextStyle(
              fontSize: 12,
              fontWeight: active ? FontWeight.w600 : FontWeight.normal,
              color: active ? gold : AveraTokens.textDim,
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildBookCard(AveraAppState app, Map<String, dynamic> it, Color gold) {
    final poster = '${it['poster'] ?? ''}'.isNotEmpty ? '${it['poster']}' : '${it['fanart'] ?? ''}';
    final chapters = (it['chapter_count'] as num?)?.toInt() ?? 0;
    final numStr = '${it['number'] ?? ''}';
    final originSub = _originSubOf(it);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Expanded(
          child: GestureDetector(
            onTap: () => _openReader(it),
            child: Container(
              decoration: BoxDecoration(
                color: const Color(0xFF171320),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: gold.withValues(alpha: 0.22), width: 0.8),
                boxShadow: const [BoxShadow(color: Color(0x66000000), blurRadius: 12, offset: Offset(0, 6))],
              ),
              clipBehavior: Clip.antiAlias,
              child: Stack(
                fit: StackFit.expand,
                children: [
                  if (poster.isNotEmpty)
                    AveraCachedImage(url: app.api.resolveUrl(poster), fit: BoxFit.cover)
                  else
                    Center(
                      child: Text(
                        _bookTitleOf(it).substring(0, 1),
                        style: TextStyle(fontSize: 28, fontWeight: FontWeight.bold, color: gold.withValues(alpha: 0.4)),
                      ),
                    ),
                  // 原片小入口
                  Positioned(
                    top: 8,
                    right: 8,
                    child: GestureDetector(
                      onTap: () => _openDetail(it),
                      child: Container(
                        width: 24,
                        height: 24,
                        alignment: Alignment.center,
                        decoration: BoxDecoration(
                          color: const Color(0x99101018),
                          shape: BoxShape.circle,
                          border: Border.all(color: Colors.white24, width: 0.6),
                        ),
                        child: const Text('片', style: TextStyle(fontSize: 10, color: Colors.white)),
                      ),
                    ),
                  ),
                  // 方案 B 暗金书腰
                  Positioned(
                    left: 0,
                    right: 0,
                    bottom: 10,
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
                      decoration: BoxDecoration(
                        color: const Color(0xE816111F),
                        border: Border.symmetric(
                          horizontal: BorderSide(color: gold.withValues(alpha: 0.45), width: 0.8),
                        ),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Row(
                            children: [
                              Text(
                                chapters > 0 ? '$chapters 幕' : '图文小说',
                                style: TextStyle(fontSize: 9.5, color: gold, fontWeight: FontWeight.w600),
                              ),
                              const Spacer(),
                              if (numStr.isNotEmpty)
                                Text(numStr, style: const TextStyle(fontSize: 9, color: Colors.white60)),
                            ],
                          ),
                          const SizedBox(height: 3),
                          Text(
                            _bookTitleOf(it),
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 13,
                              fontWeight: FontWeight.bold,
                              color: Color(0xFFFAF6EE),
                              height: 1.32,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
        if (originSub.isNotEmpty) ...[
          const SizedBox(height: 5),
          Text(
            originSub,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
          ),
        ],
      ],
    );
  }

  Widget _buildUnwrittenCard(AveraAppState app, AveraPalette pal, Map<String, dynamic> it, Color gold) {
    final mid = _midOf(it);
    final writing = _writingIds.contains(mid);
    final poster = '${it['poster'] ?? ''}'.isNotEmpty ? '${it['poster']}' : '${it['fanart'] ?? ''}';
    final chapters = (it['chapter_count'] as num?)?.toInt() ?? 0;
    final numStr = '${it['number'] ?? ''}';
    final title = '${it['title'] ?? ''}'.trim();
    final actors = _actorsOf(it);
    final summary = '${it['summary'] ?? ''}'.trim();

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          ClipRRect(
            borderRadius: BorderRadius.circular(10),
            child: SizedBox(
              width: 66,
              height: 96,
              child: poster.isNotEmpty
                  ? AveraCachedImage(url: app.api.resolveUrl(poster), fit: BoxFit.cover)
                  : Container(color: pal.bgRaised),
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Text(numStr.isNotEmpty ? numStr : '影片',
                        style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.bold, color: gold)),
                    const SizedBox(width: 8),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                      decoration: BoxDecoration(
                        color: const Color(0x2234D399),
                        borderRadius: BorderRadius.circular(6),
                      ),
                      child: Text('$chapters 章已拆解', style: const TextStyle(fontSize: 10.5, color: Color(0xFF9EF0C8))),
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                Text(
                  title.isNotEmpty ? title : numStr,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                ),
                if (actors.isNotEmpty) ...[
                  const SizedBox(height: 3),
                  Text('主演：$actors',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 11.5, color: pal.ink)),
                ],
                if (summary.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(summary,
                      maxLines: 3,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim, height: 1.42)),
                ],
                const SizedBox(height: 8),
                Row(
                  children: [
                    GestureDetector(
                      onTap: () => _startWriteInPlace(it),
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                        decoration: BoxDecoration(
                          color: writing ? gold.withValues(alpha: 0.22) : gold,
                          borderRadius: BorderRadius.circular(10),
                        ),
                        child: Text(
                          writing ? '执笔写作中…' : '执笔成书',
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: writing ? gold : const Color(0xFF16111F),
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 10),
                    GestureDetector(
                      onTap: () => _openDetail(it),
                      child: const Padding(
                        padding: EdgeInsets.symmetric(horizontal: 6, vertical: 6),
                        child: Text('看原片 ›', style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// 书架直达阅读器（支持 3 档无声短动图策略 + 正文字号调节）
class _BookshelfStoryReaderPage extends StatefulWidget {
  const _BookshelfStoryReaderPage({
    required this.metaId,
    required this.bookTitle,
    required this.number,
    required this.initialClipMode,
    required this.onClipModeChanged,
  });

  final int metaId;
  final String bookTitle;
  final String number;
  final String initialClipMode;
  final ValueChanged<String> onClipModeChanged;

  @override
  State<_BookshelfStoryReaderPage> createState() => _BookshelfStoryReaderPageState();
}

class _BookshelfStoryReaderPageState extends State<_BookshelfStoryReaderPage> {
  bool _loading = true;
  String _error = '';
  String _title = '';
  String _epigraph = '';
  List<Map<String, dynamic>> _pages = const [];
  late String _clipMode;
  double _fontSize = 15.5;

  @override
  void initState() {
    super.initState();
    _clipMode = widget.initialClipMode;
    _title = widget.bookTitle;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    setState(() {
      _loading = true;
      _error = '';
    });
    try {
      final res = await app.api.getJson(
        '/api/user/story/${widget.metaId}',
        query: const {
          'style': 'ultimate',
          'auto': '1',
          'read_only': '1',
          'voices': '1',
        },
      );
      if (!mounted) return;
      final pages = ((res['pages'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      setState(() {
        _pages = pages;
        final st = '${res['story_title'] ?? ''}'.trim();
        if (st.isNotEmpty) _title = st;
        _epigraph = '${res['epigraph'] ?? ''}'.trim();
        _loading = false;
        if (pages.isEmpty) _error = '${res['error'] ?? '这部作品暂时还没有已成书的正文'}';
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = '读取轻小说失败，请稍后再试';
        });
      }
    }
  }

  void _openAaSheet() {
    const gold = Color(0xFFE6BC7B);
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: const Color(0xFF16131E),
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(18))),
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setModal) => Padding(
          padding: const EdgeInsets.fromLTRB(18, 16, 18, 28),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text('阅读排版与高清短动图',
                  style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: Color(0xFFFAF6EE))),
              const SizedBox(height: 14),
              const Text('短动图策略（无声 MP4）', style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
              const SizedBox(height: 8),
              Row(
                children: [
                  for (final m in const [('off', '静帧纯享'), ('curated', '精选呼吸'), ('chapter', '每章主图')])
                    Expanded(
                      child: Padding(
                        padding: const EdgeInsets.symmetric(horizontal: 3),
                        child: GestureDetector(
                          onTap: () {
                            setModal(() => _clipMode = m.$1);
                            setState(() => _clipMode = m.$1);
                            widget.onClipModeChanged(m.$1);
                          },
                          child: Container(
                            padding: const EdgeInsets.symmetric(vertical: 9),
                            alignment: Alignment.center,
                            decoration: BoxDecoration(
                              color: _clipMode == m.$1 ? gold : Colors.white10,
                              borderRadius: BorderRadius.circular(10),
                            ),
                            child: Text(
                              m.$2,
                              style: TextStyle(
                                fontSize: 12,
                                fontWeight: _clipMode == m.$1 ? FontWeight.bold : FontWeight.normal,
                                color: _clipMode == m.$1 ? const Color(0xFF16111F) : Colors.white70,
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 16),
              Row(
                children: [
                  const Text('正文字号', style: TextStyle(fontSize: 13, color: Colors.white70)),
                  const Spacer(),
                  IconButton(
                    icon: const Icon(Icons.remove_circle_outline_rounded, color: Colors.white70),
                    onPressed: () {
                      final next = (_fontSize - 1).clamp(13.5, 20.5);
                      setModal(() => _fontSize = next);
                      setState(() => _fontSize = next);
                    },
                  ),
                  Text('${_fontSize.round()}', style: const TextStyle(color: gold, fontWeight: FontWeight.bold)),
                  IconButton(
                    icon: const Icon(Icons.add_circle_outline_rounded, color: Colors.white70),
                    onPressed: () {
                      final next = (_fontSize + 1).clamp(13.5, 20.5);
                      setModal(() => _fontSize = next);
                      setState(() => _fontSize = next);
                    },
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    const gold = Color(0xFFE6BC7B);

    return Scaffold(
      backgroundColor: const Color(0xFF0C0B10),
      appBar: AppBar(
        backgroundColor: const Color(0xFF0C0B10),
        elevation: 0,
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(_title, maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 15)),
            if (widget.number.isNotEmpty)
              Text(widget.number, style: const TextStyle(fontSize: 11, color: AveraTokens.textDim)),
          ],
        ),
        actions: [
          TextButton(
            onPressed: _openAaSheet,
            child: const Text('Aa', style: TextStyle(color: gold, fontWeight: FontWeight.bold, fontSize: 15)),
          ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator(color: gold))
          : _pages.isEmpty
              ? Center(child: Text(_error, style: const TextStyle(color: AveraTokens.textDim)))
              : ListView.builder(
                  padding: const EdgeInsets.fromLTRB(18, 8, 18, 40),
                  itemCount: _pages.length + (_epigraph.isNotEmpty ? 1 : 0),
                  itemBuilder: (_, idx) {
                    if (_epigraph.isNotEmpty && idx == 0) {
                      return Container(
                        margin: const EdgeInsets.only(bottom: 20),
                        padding: const EdgeInsets.all(14),
                        decoration: BoxDecoration(
                          color: gold.withValues(alpha: 0.08),
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: gold.withValues(alpha: 0.28), width: 0.75),
                        ),
                        child: Text(
                          '“$_epigraph”',
                          style: const TextStyle(color: Color(0xFFF3E6CE), fontSize: 13.5, height: 1.6),
                        ),
                      );
                    }
                    final pIdx = _epigraph.isNotEmpty ? idx - 1 : idx;
                    final pg = _pages[pIdx];
                    final frames = ((pg['frames'] as List?) ?? const []).map((e) => '$e').where((e) => e.isNotEmpty).toList();
                    final heroFrame = frames.isNotEmpty ? frames.first : '${pg['thumb'] ?? ''}';
                    final frameClips = ((pg['frame_clips'] as List?) ?? const []).map((e) => '$e').where((e) => e.isNotEmpty).toList();
                    final rawClipUrl = _clipMode == 'off'
                        ? ''
                        : (_clipMode == 'curated'
                            ? '${pg['clip'] ?? ''}'.trim()
                            : (frameClips.isNotEmpty ? frameClips.first : '${pg['clip'] ?? ''}'.trim()));
                    return Padding(
                      padding: const EdgeInsets.only(bottom: 28),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            '第 ${pIdx + 1} 幕 · ${pg['title'] ?? ''}',
                            style: const TextStyle(
                              fontSize: 18,
                              fontWeight: FontWeight.bold,
                              color: Color(0xFFFAF6EE),
                              height: 1.4,
                            ),
                          ),
                          if (heroFrame.isNotEmpty) ...[
                            const SizedBox(height: 12),
                            ClipRRect(
                              borderRadius: BorderRadius.circular(12),
                              child: AspectRatio(
                                aspectRatio: 16 / 9,
                                child: _SilentClipPreview(
                                  posterUrl: app.api.resolveUrl(heroFrame),
                                  clipUrl: rawClipUrl.isNotEmpty ? app.api.resolveUrl(rawClipUrl) : '',
                                  modeLabel: _clipMode == 'curated' ? '精选呼吸' : '每章主图',
                                ),
                              ),
                            ),
                          ],
                          const SizedBox(height: 14),
                          Text(
                            '${pg['narration'] ?? ''}',
                            style: TextStyle(
                              fontSize: _fontSize,
                              color: const Color(0xFFECE7DF),
                              height: 1.82,
                              letterSpacing: 0.3,
                            ),
                          ),
                        ],
                      ),
                    );
                  },
                ),
    );
  }
}

/// 无声循环短动图（H.264 MP4）预览组件：
/// - clipUrl 为空时仅渲染静态高清封面（0 视频请求）；
/// - 开启时使用 media_kit 静音循环播放并保留单章静帧切换，加载失败或离屏时自动回退静帧并释放解码器。
class _SilentClipPreview extends StatefulWidget {
  const _SilentClipPreview({
    required this.posterUrl,
    required this.clipUrl,
    required this.modeLabel,
  });

  final String posterUrl;
  final String clipUrl;
  final String modeLabel;

  @override
  State<_SilentClipPreview> createState() => _SilentClipPreviewState();
}

class _SilentClipPreviewState extends State<_SilentClipPreview> {
  Player? _player;
  VideoController? _controller;
  bool _playing = true;
  bool _failed = false;

  @override
  void initState() {
    super.initState();
    _syncPlayer();
  }

  @override
  void didUpdateWidget(covariant _SilentClipPreview oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.clipUrl != widget.clipUrl) {
      _disposePlayer();
      _failed = false;
      _playing = true;
      _syncPlayer();
    }
  }

  StreamSubscription<String>? _errSub;

  void _syncPlayer() {
    if (widget.clipUrl.isEmpty || !_playing || _failed) return;
    try {
      final p = Player(configuration: const PlayerConfiguration(muted: true));
      final c = VideoController(p);
      p.setVolume(0);
      p.setPlaylistMode(PlaylistMode.single);
      _errSub?.cancel();
      _errSub = p.stream.error.listen((_) {
        if (mounted) {
          _disposePlayer();
          setState(() => _failed = true);
        }
      });
      p.open(Media(widget.clipUrl), play: true);
      _player = p;
      _controller = c;
    } catch (_) {
      _failed = true;
    }
  }

  void _disposePlayer() {
    final sub = _errSub;
    _errSub = null;
    if (sub != null) {
      unawaited(sub.cancel());
    }
    final p = _player;
    _player = null;
    _controller = null;
    if (p != null) {
      unawaited(p.dispose());
    }
  }

  @override
  void dispose() {
    _disposePlayer();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    const gold = Color(0xFFE6BC7B);
    final hasClip = widget.clipUrl.isNotEmpty && !_failed;
    return Stack(
      fit: StackFit.expand,
      children: [
        AveraCachedImage(url: widget.posterUrl, fit: BoxFit.cover),
        if (hasClip && _playing && _controller != null)
          Video(
            controller: _controller!,
            controls: NoVideoControls,
            fit: BoxFit.cover,
            fill: Colors.transparent,
          ),
        if (hasClip)
          Positioned(
            right: 8,
            bottom: 8,
            child: GestureDetector(
              onTap: () {
                setState(() {
                  _playing = !_playing;
                  if (_playing) {
                    _syncPlayer();
                  } else {
                    _disposePlayer();
                  }
                });
              },
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: const Color(0xB30B0B12),
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: gold.withValues(alpha: 0.5), width: 0.6),
                ),
                child: Text(
                  _playing ? '${widget.modeLabel} · 动图' : '静帧',
                  style: const TextStyle(fontSize: 10, color: gold),
                ),
              ),
            ),
          ),
      ],
    );
  }
}
