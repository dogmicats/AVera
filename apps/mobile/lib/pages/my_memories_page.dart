import 'package:flutter/material.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/glass_kit.dart';
import 'detail_page.dart';

class _MemCol {
  const _MemCol(this.id, this.name);
  final int id;
  final String name;
}

class _MemComment {
  const _MemComment(this.id, this.body, this.at);
  final int id;
  final String body, at;
}

class _MemMoment {
  const _MemMoment(
    this.kind,
    this.id,
    this.sourceId,
    this.ms,
    this.recordKey,
    this.body,
    this.at,
    this.label,
    this.status, {
    this.endMs = 0,
    this.playlistId = 0,
    this.quickSave = false,
    this.matchedText = '',
    this.playlistCount = 0,
  });
  final String kind, recordKey, body, at, label, status, matchedText;
  final int id, sourceId, ms, endMs, playlistId, playlistCount;
  final bool quickSave;
}

class _WorkMem {
  const _WorkMem(
    this.itemId,
    this.canonicalKey,
    this.number,
    this.title,
    this.poster,
    this.favorite,
    this.score,
    this.collections,
    this.comments,
    this.moments,
    this.momentCount,
    this.commentCount,
    this.updatedAt,
    this.match, {
    this.matchKind = '',
    this.matchId = 0,
  });
  final int itemId, momentCount, commentCount, matchId;
  final String canonicalKey, number, title, poster, updatedAt, match, matchKind;
  final bool favorite;
  final double score;
  final List<_MemCol> collections;
  final List<_MemComment> comments;
  final List<_MemMoment> moments;
}

const int _kPageSize = 12;
final RegExp _kBadUrlRe = RegExp(r'[\r\n\s]');
final RegExp _kTokenParamRe = RegExp(r'[?&]token=', caseSensitive: false);
final RegExp _kTrailSlashRe = RegExp(r'/+$');

String _asStr(dynamic v) => v is String ? v.trim() : '';
int _asInt(dynamic v) {
  if (v is int) return v;
  if (v is num && v.isFinite) return v.toInt();
  if (v is String) {
    final n = num.tryParse(v);
    return n != null && n.isFinite ? n.toInt() : 0;
  }
  return 0;
}

double _asNum(dynamic v) {
  if (v is num && v.isFinite) return v.toDouble();
  if (v is String) {
    final n = num.tryParse(v);
    return n != null && n.isFinite ? n.toDouble() : 0;
  }
  return 0;
}

String _pad2(int n) => n < 10 ? '0$n' : '$n';
String _formatMs(int ms) {
  final s0 = ms > 0 ? ms ~/ 1000 : 0;
  final h = s0 ~/ 3600, m = (s0 % 3600) ~/ 60, s = s0 % 60;
  return h > 0 ? '$h:${_pad2(m)}:${_pad2(s)}' : '${_pad2(m)}:${_pad2(s)}';
}

String _formatDate(String at) {
  if (at.isEmpty) return '';
  final d = DateTime.tryParse(at)?.toLocal();
  return d == null ? '' : '${d.year}.${_pad2(d.month)}.${_pad2(d.day)}';
}

String _scoreText(double score) =>
    score == score.truncateToDouble() ? '${score.toInt()} / 5' : '$score / 5';
String _momentKey(_MemMoment m) =>
    '${m.kind}:${m.recordKey}:${m.sourceId}:${m.ms}:${m.endMs}:${m.id}';
String _momentKindLabel(String kind) {
  if (kind == 'pick') return '截帧';
  if (kind == 'chapter') return '章节';
  if (kind == 'segment') return '片段';
  return '批注';
}

String _momentRangeText(_MemMoment m) =>
    (m.kind == 'chapter' || m.kind == 'segment') && m.endMs > m.ms
        ? '${_formatMs(m.ms)} - ${_formatMs(m.endMs)}'
        : _formatMs(m.ms);
String _normMatchKind(String s) =>
    (s == 'comment' ||
            s == 'list' ||
            s == 'annotation' ||
            s == 'chapter' ||
            s == 'segment')
        ? s
        : '';
bool _isMomentMatchKind(String kind) =>
    kind == 'annotation' || kind == 'chapter' || kind == 'segment';
String _matchKindLabel(String kind) {
  if (kind == 'comment') return '作品评价';
  if (kind == 'list') return '作品清单';
  if (kind == 'annotation') return '时点批注';
  if (kind == 'chapter') return '章节';
  if (kind == 'segment') return '片段';
  return '';
}

String _playlistCountText(int count) => count > 1 ? '已入 $count 个片单' : '';
final RegExp _kEllipsisEdgeRe = RegExp(r'^[…\.]+|[…\.]+$');
bool _sameText(String a, String b) {
  final na = a.trim().toLowerCase(), nb = b.trim().toLowerCase();
  return na.isNotEmpty && na == nb;
}

bool _bodyContainsMatch(String body, String match) {
  final nb = body.trim().toLowerCase(), nm = match.trim().toLowerCase();
  if (nb.isEmpty || nm.isEmpty) return false;
  if (nb == nm || nb.contains(nm)) return true;
  final stripped = nm.replaceAll(_kEllipsisEdgeRe, '').trim();
  return stripped.isNotEmpty && nb.contains(stripped);
}

bool _sameMomentIdentity(_MemMoment a, _MemMoment b) {
  if (a.kind != b.kind) return false;
  if (a.kind == 'pick') {
    if (a.recordKey.isNotEmpty && b.recordKey.isNotEmpty) {
      if (a.recordKey != b.recordKey) return false;
      if (a.sourceId > 0 && b.sourceId > 0 && a.sourceId != b.sourceId) {
        return false;
      }
      return a.ms == b.ms;
    }
    return a.sourceId > 0 && a.sourceId == b.sourceId && a.ms == b.ms;
  }
  return a.id > 0 &&
      a.id == b.id &&
      a.recordKey == b.recordKey &&
      a.ms == b.ms &&
      a.endMs == b.endMs &&
      a.playlistId == b.playlistId;
}

List<_MemMoment> _dedupeMoments(List<_MemMoment> list) {
  final out = <_MemMoment>[];
  for (final m in list) {
    if (out.any((e) => _sameMomentIdentity(e, m))) continue;
    out.add(m);
  }
  return out;
}

bool _isCompactMomentHit(_MemMoment m) => m.matchedText.isNotEmpty;

bool _compactMomentCoversMatch(_MemMoment m, String match) {
  if (match.isEmpty) return false;
  final text = m.matchedText.isNotEmpty ? m.matchedText : m.body;
  return text.isNotEmpty && _bodyContainsMatch(text, match);
}

_MemMoment _mergeHitMeta(_MemMoment dm, _MemMoment cm) {
  final mt = dm.matchedText.isNotEmpty ? dm.matchedText : cm.matchedText;
  final pc =
      dm.playlistCount > 1
          ? dm.playlistCount
          : (cm.playlistCount > 1 ? cm.playlistCount : 0);
  final lbl = dm.label.isNotEmpty ? dm.label : cm.label;
  if (mt == dm.matchedText && pc == dm.playlistCount && lbl == dm.label) {
    return dm;
  }
  return _MemMoment(
    dm.kind,
    dm.id,
    dm.sourceId,
    dm.ms,
    dm.recordKey,
    dm.body,
    dm.at,
    lbl,
    dm.status,
    endMs: dm.endMs,
    playlistId: dm.playlistId,
    quickSave: dm.quickSave,
    matchedText: mt,
    playlistCount: pc,
  );
}

String _normStatus(String s) =>
    (s == 'matched' || s == 'offline' || s == 'changed' || s == 'unknown')
        ? s
        : 'unknown';
String _statusBadge(String s) =>
    s == 'matched'
        ? '回到这一幕'
        : (s == 'offline' ? '原文件离线' : (s == 'changed' ? '原版已变' : '版本不明'));
String _playReason(String r) {
  if (r == 'offline') return '原文件当前离线，已保留当时的记录。';
  if (r == 'changed') return '片源版本已变动，不自动跳转，已保留记录。';
  if (r == 'unknown') return '无法确认原版本位置，已保留当时的记录。';
  if (r == 'forbidden' || r == 'unauthorized') return '当前账号无权打开该片段。';
  return '找不到当时的片源或标记。请重新展开记录，或到作品详情查看其他版本。';
}

String _safePosterUrl(AveraApiClient api, String raw) {
  final s = raw.trim();
  final rawBase =
      api.activeBase.isNotEmpty
          ? api.activeBase
          : (api.lanUrl.isNotEmpty ? api.lanUrl : api.wanUrl);
  final base = rawBase.trim().replaceAll(_kTrailSlashRe, '');
  if (s.isEmpty || base.isEmpty) return '';
  if (!base.startsWith('http://') && !base.startsWith('https://')) return '';
  if (s.contains('..') ||
      s.contains('\\') ||
      _kBadUrlRe.hasMatch(s) ||
      _kTokenParamRe.hasMatch(s)) {
    return '';
  }
  if (s.startsWith('/api/')) return '$base$s';
  if (s.startsWith('$base/api/')) return s;
  return '';
}

_WorkMem? _parseWork(dynamic raw) {
  if (raw is! Map) return null;
  final r = Map<String, dynamic>.from(raw);
  final itemId = _asInt(r['item_id']);
  if (itemId <= 0) return null;
  final cols = <_MemCol>[];
  if (r['collections'] is List) {
    for (final e in r['collections'] as List) {
      if (e is! Map) continue;
      final name = _asStr(e['name']);
      if (name.isNotEmpty) cols.add(_MemCol(_asInt(e['id']), name));
    }
  }
  final comments = <_MemComment>[];
  if (r['comments'] is List) {
    for (final e in r['comments'] as List) {
      if (e is! Map) continue;
      final body = _asStr(e['body']);
      if (body.isNotEmpty) {
        comments.add(_MemComment(_asInt(e['id']), body, _asStr(e['at'])));
      }
    }
  }
  final moments = <_MemMoment>[];
  if (r['moments'] is List) {
    for (final e in r['moments'] as List) {
      if (e is! Map) continue;
      final rawKind = _asStr(e['kind']);
      final isRangeKind = rawKind == 'chapter' || rawKind == 'segment';
      // Picks are identified by (source_id, ms) and have record id zero.
      final validKind =
          e['id'] is int &&
          ((rawKind == 'pick' && e['id'] == 0) ||
              ((rawKind == 'annotation' || isRangeKind) &&
                  _asInt(e['id']) > 0));
      final validTarget =
          e['ms'] is int &&
          _asInt(e['ms']) >= 0 &&
          e['source_id'] is int &&
          _asInt(e['source_id']) > 0;
      final ms = _asInt(e['ms']);
      final safeMs = ms > 0 ? ms : 0;
      final rawEnd = e['end_ms'] is int ? e['end_ms'] as int : 0;
      final endMs = isRangeKind && rawEnd > safeMs ? rawEnd : 0;
      final playlistId =
          e['playlist_id'] is int && (e['playlist_id'] as int) > 0
              ? e['playlist_id'] as int
              : 0;
      final quickSave = e['quick_save'] == true;
      final matchedText = _asStr(e['matched_text']);
      final rawPlCount = _asInt(e['playlist_count']);
      final playlistCount = rawPlCount > 1 ? rawPlCount : 0;
      moments.add(
        _MemMoment(
          validKind ? rawKind : 'annotation',
          _asInt(e['id']),
          _asInt(e['source_id']),
          safeMs,
          _asStr(e['record_key']),
          _asStr(e['body']),
          _asStr(e['at']),
          _asStr(e['label']),
          validKind && (e['status'] != 'matched' || validTarget)
              ? _normStatus(_asStr(e['status']))
              : 'unknown',
          endMs: endMs,
          playlistId: playlistId,
          quickSave: quickSave,
          matchedText: matchedText,
          playlistCount: playlistCount,
        ),
      );
    }
  }
  final score = _asNum(r['score']);
  final mc = _asInt(r['moment_count']), cc = _asInt(r['comment_count']);
  return _WorkMem(
    itemId,
    _asStr(r['canonical_key']),
    _asStr(r['number']),
    _asStr(r['title']),
    _asStr(r['poster']),
    r['favorite'] == true,
    score > 0 ? score : 0,
    cols,
    comments,
    moments,
    mc > moments.length ? mc : moments.length,
    cc > comments.length ? cc : comments.length,
    _asStr(r['updated_at']),
    _asStr(r['match']),
    matchKind: _normMatchKind(_asStr(r['match_kind'])),
    matchId: _asInt(r['match_id']),
  );
}

String _mapError(Object err, String fallback, {bool isDetail = false}) {
  if (err is ApiException) {
    final c = err.statusCode;
    if (c == 401) return '登录状态已失效，请重新登录后再试。';
    if (c == 403) return '当前账号无权查看个人观影记录。';
    if (c == 404 || c == 405 || c == 501) {
      return isDetail ? '未找到该作品的观影记录。' : '当前服务端版本暂不支持观影记录，请升级后再试。';
    }
    if (c == 408 || c == 504) return '请求超时，请检查网络后重试。';
    if (c == 429) return '操作过于频繁，请稍后再试。';
    if (c >= 500) return '服务端暂时繁忙，请稍后重试。';
  }
  return fallback;
}

class MyMemoriesPage extends StatefulWidget {
  const MyMemoriesPage({super.key});
  @override
  State<MyMemoriesPage> createState() => _MyMemoriesPageState();
}

class _MyMemoriesPageState extends State<MyMemoriesPage>
    with WidgetsBindingObserver {
  final ScrollController _scrollCtrl = ScrollController();
  final FocusNode _inputFocus = FocusNode();
  final TextEditingController _searchCtrl = TextEditingController();
  String _loadedScopeKey = '',
      _activeQuery = '',
      _error = '',
      _detailError = '',
      _playingKey = '',
      _playNotice = '';
  int _offset = 0, _total = 0, _expandedItemId = 0, _playNoticeItemId = 0;
  int? _nextOffset;
  List<int> _offsetHistory = const <int>[];
  List<_WorkMem> _items = const <_WorkMem>[];
  _WorkMem? _expandedItem;
  _MemMoment? _playNoticeMoment;
  final Set<int> _failedPosters = <int>{};
  bool _loaded = false,
      _loading = false,
      _detailLoading = false,
      _inForeground = true,
      _playNoticeFromCompact = false;
  int _epoch = 0, _listSeq = 0, _detailSeq = 0, _playSeq = 0;

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';
  bool _reqAlive(int e, String scope) {
    if (!mounted || !_inForeground || e != _epoch) return false;
    final route = ModalRoute.of(context);
    if (route != null && !route.isCurrent) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && _scopeKey(app) == scope;
  }

  void _scrollTop() {
    if (_scrollCtrl.hasClients) _scrollCtrl.jumpTo(0);
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context), nextScope = _scopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _loadList('', 0);
        });
      }
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _resetState();
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _loadList('', 0);
        });
      }
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) {
      _inForeground = false;
      _listSeq++;
      _detailSeq++;
      _playSeq++;
      if (mounted && (_loading || _detailLoading || _playingKey.isNotEmpty)) {
        setState(() {
          _loading = false;
          _playingKey = '';
          if (_detailLoading) {
            _detailLoading = false;
            _expandedItemId = 0;
            _expandedItem = null;
          }
        });
      }
    } else {
      _inForeground = true;
      if (!mounted) return;
      final app = AveraAppScope.of(context), nextScope = _scopeKey(app);
      if (_loadedScopeKey != nextScope) {
        setState(() {
          _loadedScopeKey = nextScope;
          _resetState();
        });
        if (app.isLoggedIn) _loadList('', 0);
      } else if (app.isLoggedIn && !_loaded && !_loading && _error.isEmpty) {
        _loadList(_activeQuery, _offset);
      }
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _epoch++;
    _listSeq++;
    _detailSeq++;
    _playSeq++;
    _scrollCtrl.dispose();
    _inputFocus.dispose();
    _searchCtrl.dispose();
    super.dispose();
  }

  void _resetState() {
    _epoch++;
    _listSeq++;
    _detailSeq++;
    _playSeq++;
    _searchCtrl.clear();
    _activeQuery = '';
    _offset = 0;
    _offsetHistory = const <int>[];
    _nextOffset = null;
    _total = 0;
    _items = const <_WorkMem>[];
    _loaded = false;
    _loading = false;
    _error = '';
    _expandedItemId = 0;
    _expandedItem = null;
    _detailLoading = false;
    _detailError = '';
    _playingKey = '';
    _resetPlayNotice();
    _failedPosters.clear();
  }

  void _resetPlayNotice() {
    _playNotice = '';
    _playNoticeItemId = 0;
    _playNoticeMoment = null;
    _playNoticeFromCompact = false;
  }

  void _clearPlayNotice() => setState(_resetPlayNotice);

  void _clearExpand() {
    _detailSeq++;
    _playSeq++;
    setState(() {
      _expandedItemId = 0;
      _expandedItem = null;
      _detailLoading = false;
      _detailError = '';
      _playingKey = '';
      _resetPlayNotice();
    });
  }

  void _submitSearch() {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    _inputFocus.unfocus();
    final q = _searchCtrl.text.trim();
    _detailSeq++;
    _playSeq++;
    setState(() {
      _activeQuery = q;
      _offset = 0;
      _offsetHistory = const <int>[];
      _nextOffset = null;
      _expandedItemId = 0;
      _expandedItem = null;
      _detailLoading = false;
      _detailError = '';
      _playingKey = '';
      _resetPlayNotice();
    });
    _scrollTop();
    _loadList(q, 0);
  }

  void _clearSearch() {
    _inputFocus.unfocus();
    _searchCtrl.clear();
    if (_activeQuery.isNotEmpty || _offset > 0) {
      _detailSeq++;
      _playSeq++;
      setState(() {
        _activeQuery = '';
        _offset = 0;
        _offsetHistory = const <int>[];
        _nextOffset = null;
        _expandedItemId = 0;
        _expandedItem = null;
        _detailLoading = false;
        _detailError = '';
        _playingKey = '';
        _resetPlayNotice();
      });
      _scrollTop();
      _loadList('', 0);
    } else {
      setState(() {});
    }
  }

  void _goPrev() {
    if (_loading || _offset <= 0) return;
    final prev =
        _offsetHistory.isNotEmpty
            ? _offsetHistory.last
            : (_offset - _kPageSize).clamp(0, _offset).toInt();
    final nextHist =
        _offsetHistory.isNotEmpty
            ? _offsetHistory.sublist(0, _offsetHistory.length - 1)
            : const <int>[];
    _detailSeq++;
    _playSeq++;
    setState(() {
      _offsetHistory = nextHist;
      _offset = prev;
      _expandedItemId = 0;
      _expandedItem = null;
      _detailLoading = false;
      _detailError = '';
      _playingKey = '';
      _resetPlayNotice();
    });
    _scrollTop();
    _loadList(_activeQuery, prev);
  }

  void _goNext() {
    final next = _nextOffset;
    if (_loading || next == null) return;
    _detailSeq++;
    _playSeq++;
    setState(() {
      _offsetHistory = <int>[..._offsetHistory, _offset];
      _offset = next;
      _expandedItemId = 0;
      _expandedItem = null;
      _detailLoading = false;
      _detailError = '';
      _playingKey = '';
      _resetPlayNotice();
    });
    _scrollTop();
    _loadList(_activeQuery, next);
  }

  Future<void> _loadList(String q, int targetOffset) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final e = _epoch, scope = _scopeKey(app), seq = ++_listSeq;
    _playSeq++;
    final safeOff = targetOffset > 0 ? targetOffset : 0;
    setState(() {
      _loading = true;
      _error = '';
      _items = const [];
      _loaded = false;
      _nextOffset = null;
      _playingKey = '';
      _resetPlayNotice();
    });
    try {
      final res =
          q.isEmpty
              ? await app.api.getJson(
                '/api/v1/memories',
                query: {'offset': '$safeOff'},
              )
              : await app.api.postJson(
                '/api/v1/memories/search',
                body: {'q': q, 'offset': safeOff},
              );
      if (!_reqAlive(e, scope) || seq != _listSeq) return;
      if (res.containsKey('raw') &&
          !res.containsKey('items') &&
          !res.containsKey('total')) {
        throw const FormatException('invalid payload');
      }
      final parsed = <_WorkMem>[];
      if (res['items'] is List) {
        for (final row in res['items'] as List) {
          final w = _parseWork(row);
          if (w != null) parsed.add(w);
        }
      }
      int? nextOff;
      final rn = res['next_offset'];
      if (rn is num && rn.isFinite && rn.toInt() > 0 && rn.toInt() != safeOff) {
        nextOff = rn.toInt();
      }
      final tot = _asInt(res['total']);
      setState(() {
        _items = parsed;
        _total = tot > parsed.length ? tot : parsed.length;
        _nextOffset = nextOff;
        _loaded = true;
        _loading = false;
        _error = '';
      });
    } catch (err) {
      if (!_reqAlive(e, scope) || seq != _listSeq) return;
      setState(() {
        _error = _mapError(err, '记录暂时读取失败，请检查网络后重试。');
        _loading = false;
      });
    }
  }

  void _toggleExpand(int itemId) {
    _inputFocus.unfocus();
    if (_expandedItemId == itemId) {
      _clearExpand();
      return;
    }
    _playSeq++;
    setState(() {
      _expandedItemId = itemId;
      _expandedItem = null;
      _detailError = '';
      _playingKey = '';
      _resetPlayNotice();
    });
    _loadItemDetail(itemId);
  }

  Future<void> _loadItemDetail(int itemId) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || itemId <= 0) return;
    final e = _epoch, scope = _scopeKey(app), seq = ++_detailSeq;
    setState(() {
      _detailLoading = true;
      _detailError = '';
    });
    try {
      final res = await app.api.getJson('/api/v1/memories/$itemId');
      if (!_reqAlive(e, scope) ||
          seq != _detailSeq ||
          _expandedItemId != itemId) {
        return;
      }
      final result = _parseWork(res['item']);
      final parsed = result?.itemId == itemId ? result : null;
      setState(() {
        _expandedItem = parsed;
        _detailError = parsed == null ? '暂无这条作品的完整记录。' : '';
        _detailLoading = false;
      });
    } catch (err) {
      if (!_reqAlive(e, scope) ||
          seq != _detailSeq ||
          _expandedItemId != itemId) {
        return;
      }
      setState(() {
        _detailError = _mapError(err, '完整记录读取失败，请稍后重试。', isDetail: true);
        _detailLoading = false;
      });
    }
  }

  _WorkMem? _findWorkById(int itemId) {
    for (final w in _items) {
      if (w.itemId == itemId) return w;
    }
    return null;
  }

  bool _isValidMomentForPlay(_MemMoment m) {
    if (m.status != 'matched' || m.sourceId <= 0 || m.id < 0 || m.ms < 0) {
      return false;
    }
    if (m.kind == 'pick') return m.id == 0;
    return (m.kind == 'annotation' ||
            m.kind == 'chapter' ||
            m.kind == 'segment') &&
        m.id > 0;
  }

  bool _isExplicitCompactHitMoment(_WorkMem work, _MemMoment m) {
    if (_activeQuery.isEmpty) return false;
    if (_isCompactMomentHit(m)) return true;
    return _isMomentMatchKind(work.matchKind) &&
        work.matchId > 0 &&
        m.kind == work.matchKind &&
        m.id == work.matchId;
  }

  bool _canCompactDirectPlay(_WorkMem work, _MemMoment m) =>
      work.itemId > 0 &&
      work.canonicalKey.isNotEmpty &&
      _isExplicitCompactHitMoment(work, m) &&
      _isValidMomentForPlay(m);

  Future<void> _playMoment(
    _WorkMem work,
    _MemMoment m, {
    bool fromCompact = false,
  }) async {
    _inputFocus.unfocus();
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || _playingKey.isNotEmpty) {
      return;
    }
    if (fromCompact) {
      if (_expandedItemId == work.itemId || !_canCompactDirectPlay(work, m)) {
        return;
      }
    } else {
      if (_expandedItemId != work.itemId ||
          work.itemId <= 0 ||
          !_isValidMomentForPlay(m)) {
        return;
      }
    }
    if (_findWorkById(work.itemId) == null) return;
    final e = _epoch,
        scope = _scopeKey(app),
        listSeq = _listSeq,
        detailSeq = _detailSeq,
        query = _activeQuery,
        offset = _offset,
        seq = ++_playSeq;
    final key = '${work.itemId}:${_momentKey(m)}';

    bool stillCurrent() {
      if (!_reqAlive(e, scope)) return false;
      if (seq != _playSeq ||
          listSeq != _listSeq ||
          _activeQuery != query ||
          _offset != offset ||
          _playingKey != key) {
        return false;
      }
      final liveWork = _findWorkById(work.itemId);
      if (liveWork == null) return false;
      if (fromCompact) {
        if (_expandedItemId == work.itemId) return false;
        if (liveWork.canonicalKey != work.canonicalKey ||
            liveWork.canonicalKey.isEmpty ||
            liveWork.matchKind != work.matchKind ||
            liveWork.matchId != work.matchId) {
          return false;
        }
        return liveWork.moments.any(
          (cur) =>
              _sameMomentIdentity(cur, m) &&
              cur.sourceId == m.sourceId &&
              cur.ms == m.ms &&
              cur.endMs == m.endMs &&
              cur.status == 'matched' &&
              cur.matchedText == m.matchedText &&
              _canCompactDirectPlay(liveWork, cur),
        );
      }
      if (detailSeq != _detailSeq || _expandedItemId != work.itemId) {
        return false;
      }
      final detail = _expandedItem;
      if (detail == null || detail.itemId != work.itemId) return false;
      return detail.moments.any(
        (cur) =>
            _sameMomentIdentity(cur, m) &&
            cur.sourceId == m.sourceId &&
            cur.ms == m.ms &&
            cur.endMs == m.endMs &&
            cur.status == 'matched',
      );
    }

    setState(() {
      _playingKey = key;
      _resetPlayNotice();
    });
    try {
      final res = await app.api.postJson(
        '/api/v1/memories/${work.itemId}/play',
        body: {'kind': m.kind, 'id': m.id, 'source_id': m.sourceId, 'ms': m.ms},
      );
      if (!stillCurrent()) return;
      final sid = res['source_id'], rms = res['ms'];
      final ok =
          res['ok'] == true &&
          sid is num &&
          sid.isFinite &&
          sid.toInt() == sid &&
          sid.toInt() == m.sourceId &&
          rms is num &&
          rms.isFinite &&
          rms.toInt() == rms &&
          rms.toInt() == m.ms;
      final ck =
          (!fromCompact &&
                  _expandedItem != null &&
                  _expandedItem!.itemId == work.itemId &&
                  _expandedItem!.canonicalKey.isNotEmpty)
              ? _expandedItem!.canonicalKey
              : work.canonicalKey;
      if (mounted && ok && ck.isNotEmpty) {
        _playSeq++;
        setState(() {
          _playingKey = '';
          _resetPlayNotice();
        });
        Navigator.of(context).push(
          MaterialPageRoute(
            builder:
                (_) => DetailPage(
                  canonicalKey: ck,
                  initialFileKey: 'f${m.sourceId}',
                  initialStartSec: m.ms / 1000,
                  autoPlayOnEnter: true,
                ),
          ),
        );
      } else {
        setState(() {
          _playingKey = '';
          _playNotice = _playReason(_asStr(res['reason']));
          _playNoticeItemId = work.itemId;
          _playNoticeMoment = m;
          _playNoticeFromCompact = fromCompact;
        });
      }
    } catch (err) {
      if (!stillCurrent()) return;
      String msg;
      if (err is ApiException) {
        final c = err.statusCode;
        if (c == 401) {
          msg = '登录状态已失效，请重新登录后再试。';
        } else if (c == 403) {
          msg = '当前账号无权打开该片段。';
        } else if (c == 409) {
          msg = '片源版本已变动，请刷新并核对后再试。';
        } else if (c == 408 || c == 504) {
          msg = '请求超时，请检查网络后重试。';
        } else if (c == 429) {
          msg = '操作过于频繁，请稍后再试。';
        } else if (c >= 500) {
          msg = '服务端暂时繁忙，请稍后重试。';
        } else {
          msg = _playReason('');
        }
      } else {
        msg = _playReason('');
      }
      setState(() {
        _playingKey = '';
        _playNotice = msg;
        _playNoticeItemId = work.itemId;
        _playNoticeMoment = m;
        _playNoticeFromCompact = fromCompact;
      });
    } finally {
      if (mounted && seq == _playSeq && _playingKey == key) {
        setState(() => _playingKey = '');
      }
    }
  }

  void _openDetail(_WorkMem w) {
    _inputFocus.unfocus();
    final ck =
        (_expandedItem != null &&
                _expandedItem!.itemId == w.itemId &&
                _expandedItem!.canonicalKey.isNotEmpty)
            ? _expandedItem!.canonicalKey
            : w.canonicalKey;
    if (ck.isEmpty) return;
    _playSeq++;
    if (_playingKey.isNotEmpty) setState(() => _playingKey = '');
    if (_detailLoading) _clearExpand();
    Navigator.of(
      context,
    ).push(MaterialPageRoute(builder: (_) => DetailPage(canonicalKey: ck)));
  }

  String _summaryMeta(_WorkMem w) {
    final p = <String>[];
    if (w.commentCount > 0) p.add('${w.commentCount} 条笔记');
    if (w.momentCount > 0) p.add('${w.momentCount} 处片段');
    return p.join(' · ');
  }

  Widget _kindPill(String kind, AveraPalette pal) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
    decoration: BoxDecoration(
      color:
          kind == 'chapter'
              ? AveraTokens.gold.withValues(alpha: 0.2)
              : (kind == 'segment'
                  ? pal.accent.withValues(alpha: 0.2)
                  : pal.cardHi),
      borderRadius: BorderRadius.circular(AveraTokens.rPill),
      border: Border.all(
        color:
            kind == 'chapter'
                ? AveraTokens.gold.withValues(alpha: 0.45)
                : (kind == 'segment'
                    ? pal.ink.withValues(alpha: 0.42)
                    : AveraTokens.stroke),
        width: 0.5,
      ),
    ),
    child: Text(
      _momentKindLabel(kind),
      style: TextStyle(
        fontSize: 10.5,
        fontWeight: FontWeight.w600,
        color:
            kind == 'chapter'
                ? AveraTokens.gold
                : (kind == 'segment' ? pal.ink : AveraTokens.textDim),
      ),
    ),
  );

  Widget _statusPill(String status, AveraPalette pal) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2.5),
    decoration: BoxDecoration(
      color: pal.card,
      borderRadius: BorderRadius.circular(AveraTokens.rPill),
      border: Border.all(color: AveraTokens.stroke, width: 0.5),
    ),
    child: Text(
      _statusBadge(status),
      style: const TextStyle(fontSize: 10.5, color: AveraTokens.textFaint),
    ),
  );

  Widget _matchBanner(
    String kind,
    String text,
    AveraPalette pal, {
    int? maxLines = 3,
  }) {
    final kindLabel = _matchKindLabel(kind);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
      decoration: BoxDecoration(
        color: AveraTokens.bgRoot.withValues(alpha: 0.45),
        borderRadius: BorderRadius.circular(AveraTokens.rImg),
        border: Border.all(color: pal.ink.withValues(alpha: 0.35), width: 0.5),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              _chip(kindLabel.isNotEmpty ? kindLabel : '命中', pal, accent: true),
              if (kindLabel.isNotEmpty)
                const Text(
                  '命中',
                  style: TextStyle(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textDim,
                  ),
                ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            text,
            maxLines: maxLines,
            overflow: maxLines == null ? null : TextOverflow.ellipsis,
            style: TextStyle(fontSize: 12, color: pal.ink, height: 1.4),
          ),
        ],
      ),
    );
  }

  Widget _playNoticeBanner(
    _WorkMem work,
    AveraPalette pal, {
    bool allowRetry = false,
  }) {
    final retryMoment =
        allowRetry &&
                _playNoticeFromCompact &&
                _playNoticeMoment != null &&
                _canCompactDirectPlay(work, _playNoticeMoment!)
            ? _playNoticeMoment
            : null;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(AveraTokens.rImg),
        border: Border.all(color: AveraTokens.stroke, width: 0.5),
      ),
      child: Row(
        children: [
          Expanded(
            child: Text(
              _playNotice,
              style: const TextStyle(
                fontSize: 11.5,
                color: AveraTokens.textDim,
              ),
            ),
          ),
          if (retryMoment != null) ...[
            const SizedBox(width: 8),
            Opacity(
              opacity: _playingKey.isNotEmpty ? 0.55 : 1.0,
              child: GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: () {
                  if (_playingKey.isEmpty) {
                    _playMoment(work, retryMoment, fromCompact: true);
                  }
                },
                child: Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 4,
                    vertical: 2,
                  ),
                  child: Text(
                    '重试',
                    style: TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w600,
                      color: pal.ink,
                    ),
                  ),
                ),
              ),
            ),
          ],
          const SizedBox(width: 8),
          GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: _clearPlayNotice,
            child: const Padding(
              padding: EdgeInsets.symmetric(horizontal: 2, vertical: 2),
              child: Text(
                '✕',
                style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _compactMomentRow(
    _WorkMem work,
    _MemMoment m,
    AveraPalette pal,
    LinearGradient ctaGrad, {
    required bool isHit,
    required bool canDirectPlay,
    String suppressText = '',
  }) {
    final pending = _playingKey == '${work.itemId}:${_momentKey(m)}';
    final rawText = m.matchedText.isNotEmpty ? m.matchedText : m.body;
    final showText =
        rawText.isNotEmpty &&
                !(suppressText.isNotEmpty &&
                    _bodyContainsMatch(suppressText, rawText))
            ? rawText
            : '';
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 7),
      decoration: BoxDecoration(
        color: AveraTokens.bgRoot.withValues(alpha: 0.45),
        borderRadius: BorderRadius.circular(AveraTokens.rImg),
        border: Border.all(
          color: isHit ? pal.ink.withValues(alpha: 0.38) : AveraTokens.stroke,
          width: 0.5,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              _kindPill(m.kind, pal),
              Text(
                _momentRangeText(m),
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w700,
                  color: isHit ? pal.ink : AveraTokens.textPrimary,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
              if (isHit) _chip('命中', pal, accent: true),
              if (m.playlistCount > 1)
                _chip(_playlistCountText(m.playlistCount), pal),
              if (m.quickSave) _chip('速存', pal),
              if (canDirectPlay)
                Opacity(
                  opacity: _playingKey.isNotEmpty ? 0.55 : 1.0,
                  child: GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onTap: () {
                      if (_playingKey.isEmpty) {
                        _playMoment(work, m, fromCompact: true);
                      }
                    },
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 4,
                      ),
                      decoration: BoxDecoration(
                        gradient: ctaGrad,
                        borderRadius: BorderRadius.circular(AveraTokens.rPill),
                      ),
                      child: Text(
                        pending ? '定位中…' : '回到这一幕',
                        maxLines: 1,
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                          color: pal.onAccent,
                        ),
                      ),
                    ),
                  ),
                )
              else if (m.status != 'matched')
                _statusPill(m.status, pal),
            ],
          ),
          if (m.label.isNotEmpty) ...[
            const SizedBox(height: 3),
            Text(
              m.label,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 11,
                color: AveraTokens.textDim,
                height: 1.35,
              ),
            ),
          ],
          if (showText.isNotEmpty) ...[
            const SizedBox(height: 3),
            Text(
              showText,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12,
                color: isHit ? pal.ink : AveraTokens.textPrimary,
                height: 1.4,
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _commentCard(_MemComment c, AveraPalette pal, {bool isHit = false}) =>
      Container(
        width: double.infinity,
        margin: const EdgeInsets.only(bottom: 6),
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(
          color: AveraTokens.bgRoot.withValues(alpha: 0.45),
          borderRadius: BorderRadius.circular(AveraTokens.rImg),
          border: Border.all(
            color: isHit ? pal.ink.withValues(alpha: 0.42) : AveraTokens.stroke,
            width: isHit ? 0.65 : 0.5,
          ),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (isHit) ...[
              Wrap(
                spacing: 6,
                runSpacing: 4,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  _chip('作品评价', pal, accent: true),
                  const Text(
                    '命中',
                    style: TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textDim,
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 5),
            ],
            Text(
              c.body,
              style: TextStyle(
                fontSize: 12,
                color: isHit ? pal.ink : AveraTokens.textPrimary,
                height: 1.45,
              ),
            ),
            if (_formatDate(c.at).isNotEmpty) ...[
              const SizedBox(height: 3),
              Text(
                _formatDate(c.at),
                style: const TextStyle(
                  fontSize: 10.5,
                  color: AveraTokens.textFaint,
                ),
              ),
            ],
          ],
        ),
      );

  Widget _chip(
    String text,
    AveraPalette pal, {
    bool accent = false,
    double? maxWidth = 140,
  }) => Container(
    constraints: maxWidth == null ? null : BoxConstraints(maxWidth: maxWidth),
    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2.5),
    decoration: BoxDecoration(
      color: accent ? pal.accent.withValues(alpha: 0.18) : pal.cardHi,
      borderRadius: BorderRadius.circular(AveraTokens.rPill),
      border: Border.all(
        color: accent ? pal.ink.withValues(alpha: 0.42) : AveraTokens.stroke,
        width: 0.5,
      ),
    ),
    child: Text(
      text,
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
      style: TextStyle(
        fontSize: 11,
        color: accent ? pal.ink : AveraTokens.textDim,
      ),
    ),
  );

  Widget _pillBtn(
    String label,
    AveraPalette pal, {
    bool accent = false,
    bool enabled = true,
    VoidCallback? onTap,
  }) => Opacity(
    opacity: enabled ? 1.0 : 0.45,
    child: GestureDetector(
      onTap: enabled ? onTap : null,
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

  Widget _momentRow(
    _WorkMem work,
    _MemMoment m,
    AveraPalette pal,
    LinearGradient ctaGrad, {
    bool isHit = false,
  }) {
    final matched = m.status == 'matched', date = _formatDate(m.at);
    final pending = _playingKey == '${work.itemId}:${_momentKey(m)}';
    final hasMatchedText = m.matchedText.isNotEmpty;
    final hasBody = m.body.isNotEmpty;
    final bodyCoversMatched =
        hasMatchedText && hasBody && _bodyContainsMatch(m.body, m.matchedText);
    final sameBodyAndMatched =
        hasMatchedText && hasBody && _sameText(m.body, m.matchedText);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: AveraTokens.bgRoot.withValues(alpha: 0.45),
        borderRadius: BorderRadius.circular(AveraTokens.rImg),
        border: Border.all(
          color: isHit ? pal.ink.withValues(alpha: 0.42) : AveraTokens.stroke,
          width: isHit ? 0.65 : 0.5,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              _kindPill(m.kind, pal),
              Text(
                _momentRangeText(m),
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                  color: pal.ink,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
              if (isHit) _chip('命中', pal, accent: true),
              if (m.playlistCount > 1)
                _chip(_playlistCountText(m.playlistCount), pal),
              if (m.quickSave) _chip('速存', pal),
              if (matched)
                Opacity(
                  opacity: _playingKey.isNotEmpty ? 0.55 : 1.0,
                  child: GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onTap: () {
                      if (_playingKey.isEmpty) _playMoment(work, m);
                    },
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 4,
                      ),
                      decoration: BoxDecoration(
                        gradient: ctaGrad,
                        borderRadius: BorderRadius.circular(AveraTokens.rPill),
                      ),
                      child: Text(
                        pending ? '定位中…' : '回到这一幕',
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                          color: pal.onAccent,
                        ),
                      ),
                    ),
                  ),
                )
              else
                _statusPill(m.status, pal),
            ],
          ),
          if (m.label.isNotEmpty || date.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                [
                  if (m.label.isNotEmpty) m.label,
                  if (date.isNotEmpty) date,
                ].join(' · '),
                style: const TextStyle(
                  fontSize: 11,
                  color: AveraTokens.textDim,
                ),
              ),
            ),
          if (hasMatchedText && !bodyCoversMatched) ...[
            const SizedBox(height: 5),
            Text(
              m.matchedText,
              style: TextStyle(fontSize: 12, color: pal.ink, height: 1.4),
            ),
          ],
          if (hasBody) ...[
            SizedBox(height: hasMatchedText && !bodyCoversMatched ? 4 : 5),
            Text(
              m.body,
              style: TextStyle(
                fontSize: 12,
                color:
                    (isHit && sameBodyAndMatched)
                        ? pal.ink
                        : AveraTokens.textPrimary,
                height: 1.4,
              ),
            ),
          ],
          if (!matched) ...[
            const SizedBox(height: 4),
            Text(
              _playReason(m.status),
              style: const TextStyle(
                fontSize: 11,
                color: AveraTokens.textFaint,
                height: 1.35,
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _expandedPanel(
    _WorkMem w,
    AveraPalette pal,
    LinearGradient ctaGrad,
    Color danger,
  ) {
    final detail = _expandedItem;
    final hasCommentHit = w.matchKind == 'comment' && w.match.isNotEmpty;
    final hasListHit = w.matchKind == 'list' && w.match.isNotEmpty;
    final compactMomentHits = _dedupeMoments([
      for (final m in w.moments)
        if (_isCompactMomentHit(m)) m,
    ]);

    final matchedCols = <_MemCol>[];
    final otherCols = <_MemCol>[];
    final matchedComments = <_MemComment>[];
    final otherComments = <_MemComment>[];
    final matchedMoments = <_MemMoment>[];
    final otherMoments = <_MemMoment>[];

    if (detail != null) {
      // Full records may have changed since the search. Never attach the clue to
      // another record just because the two share a time or a word.
      for (final c in detail.collections) {
        final hit =
            hasListHit &&
            (w.matchId <= 0 || w.matchId == c.id) &&
            _bodyContainsMatch(c.name, w.match);
        (hit ? matchedCols : otherCols).add(c);
      }
      for (final c in detail.comments) {
        final hit =
            hasCommentHit &&
            (w.matchId <= 0 || w.matchId == c.id) &&
            _bodyContainsMatch(c.body, w.match);
        (hit ? matchedComments : otherComments).add(c);
      }
      final remaining = detail.moments.toList();
      for (final compact in compactMomentHits) {
        final index = remaining.indexWhere(
          (m) =>
              _sameMomentIdentity(compact, m) &&
              (m.kind != 'annotation' ||
                  _bodyContainsMatch(m.body, compact.matchedText)),
        );
        if (index >= 0) {
          matchedMoments.add(_mergeHitMeta(remaining.removeAt(index), compact));
        }
      }
      otherMoments.addAll(remaining);
    }
    final changed =
        hasCommentHit && matchedComments.isEmpty ||
        hasListHit && matchedCols.isEmpty ||
        compactMomentHits.length > matchedMoments.length;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const SizedBox(height: 10),
        const Divider(height: 1, thickness: 0.5, color: AveraTokens.stroke),
        const SizedBox(height: 10),
        if (_detailLoading)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 6),
            child: Text(
              '正在读取完整记录…',
              style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          )
        else if (_detailError.isNotEmpty)
          Row(
            children: [
              Expanded(
                child: Text(
                  _detailError,
                  style: TextStyle(fontSize: 12, color: danger),
                ),
              ),
              const SizedBox(width: 8),
              _pillBtn('重试', pal, onTap: () => _loadItemDetail(w.itemId)),
            ],
          )
        else if (detail != null) ...[
          if (changed) ...[
            const Text(
              '记录已变化，可重新搜索。',
              style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
            const SizedBox(height: 8),
          ],
          if (hasListHit && matchedCols.isNotEmpty) ...[
            const Text(
              '作品清单 · 命中',
              style: TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w600,
                color: AveraTokens.textDim,
              ),
            ),
            const SizedBox(height: 5),
            Wrap(
              spacing: 6,
              runSpacing: 5,
              children: [
                for (final c in matchedCols)
                  _chip(c.name, pal, accent: true, maxWidth: null),
                for (final c in otherCols) _chip(c.name, pal),
              ],
            ),
            const SizedBox(height: 8),
          ] else if (detail.collections.length > 2) ...[
            Wrap(
              spacing: 6,
              runSpacing: 5,
              children:
                  detail.collections.map((c) => _chip(c.name, pal)).toList(),
            ),
            const SizedBox(height: 8),
          ],
          if (detail.comments.isNotEmpty) ...[
            Text(
              '全部笔记（${detail.comments.length}）',
              style: const TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w600,
                color: AveraTokens.textDim,
              ),
            ),
            const SizedBox(height: 6),
            for (final c in matchedComments) _commentCard(c, pal, isHit: true),
            for (final c in otherComments) _commentCard(c, pal),
          ],
          if (matchedMoments.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              '本次命中（${matchedMoments.length}）',
              style: TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w600,
                color: pal.ink,
              ),
            ),
            const SizedBox(height: 6),
            for (final m in matchedMoments) ...[
              _momentRow(w, m, pal, ctaGrad, isHit: true),
              const SizedBox(height: 6),
            ],
            if (otherMoments.isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(
                '其余标记与片段（${otherMoments.length}）',
                style: const TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w600,
                  color: AveraTokens.textDim,
                ),
              ),
              const SizedBox(height: 6),
              for (final m in otherMoments) ...[
                _momentRow(w, m, pal, ctaGrad),
                const SizedBox(height: 6),
              ],
            ],
          ] else if (detail.moments.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              '全部标记与片段（${detail.moments.length}）',
              style: const TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w600,
                color: AveraTokens.textDim,
              ),
            ),
            const SizedBox(height: 6),
            for (final m in detail.moments) ...[
              _momentRow(w, m, pal, ctaGrad),
              const SizedBox(height: 6),
            ],
          ],
          if (detail.comments.isEmpty && detail.moments.isEmpty)
            const Text(
              '仅保留收藏、评分或清单归类，暂无文字笔记与片段。',
              style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
            ),
        ],
        if (_playNotice.isNotEmpty && _playNoticeItemId == w.itemId) ...[
          const SizedBox(height: 6),
          _playNoticeBanner(w, pal),
        ],
        const SizedBox(height: 8),
        Row(
          children: [
            const Spacer(),
            GestureDetector(
              onTap: _clearExpand,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 4),
                child: Text(
                  '收起',
                  style: TextStyle(fontSize: 12, color: pal.ink),
                ),
              ),
            ),
          ],
        ),
      ],
    );
  }

  Widget _workCard(
    _WorkMem w,
    AveraAppState app,
    AveraPalette pal,
    LinearGradient ctaGrad,
    Color danger,
  ) {
    final expanded = _expandedItemId == w.itemId;
    final currentDetail =
        expanded &&
                !_detailLoading &&
                _detailError.isEmpty &&
                _expandedItem != null &&
                _expandedItem!.itemId == w.itemId
            ? _expandedItem
            : null;
    final header = currentDetail ?? w;
    final posterUrl =
        _failedPosters.contains(w.itemId)
            ? ''
            : _safePosterUrl(app.api, w.poster);
    final title =
        w.title.isNotEmpty
            ? w.title
            : (w.number.isNotEmpty ? w.number : '未命名作品');
    final meta = _summaryMeta(header);
    final compactMoments = _dedupeMoments(w.moments).take(2).toList();
    final hasAnyCompactMomentHit = compactMoments.any(
      (m) => _isExplicitCompactHitMoment(w, m),
    );
    final showTopMatch =
        w.match.isNotEmpty &&
        (!_isMomentMatchKind(w.matchKind) ||
            compactMoments.isEmpty ||
            !compactMoments.any((m) => _compactMomentCoversMatch(m, w.match)));
    final suppressMomentText =
        showTopMatch && (_isMomentMatchKind(w.matchKind) || w.matchKind.isEmpty)
            ? w.match
            : '';
    final showRecentMomentsLabel =
        compactMoments.isNotEmpty &&
        !hasAnyCompactMomentHit &&
        (w.matchKind == 'comment' || w.matchKind == 'list');
    final canOpen =
        w.canonicalKey.isNotEmpty ||
        (expanded && (_expandedItem?.canonicalKey.isNotEmpty ?? false));
    return Container(
      padding: const EdgeInsets.all(13),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(
          color:
              expanded ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          GestureDetector(
            onTap: canOpen ? () => _openDetail(w) : null,
            behavior: HitTestBehavior.opaque,
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (posterUrl.isNotEmpty) ...[
                  ClipRRect(
                    borderRadius: BorderRadius.circular(AveraTokens.rImg),
                    child: Image.network(
                      posterUrl,
                      width: 46,
                      height: 62,
                      fit: BoxFit.cover,
                      errorBuilder: (_, __, ___) {
                        if (!_failedPosters.contains(w.itemId)) {
                          WidgetsBinding.instance.addPostFrameCallback((_) {
                            if (mounted) {
                              setState(() => _failedPosters.add(w.itemId));
                            }
                          });
                        }
                        return const SizedBox.shrink();
                      },
                    ),
                  ),
                  const SizedBox(width: 10),
                ],
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        title,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 14,
                          fontWeight: FontWeight.w700,
                          color: AveraTokens.textPrimary,
                          height: 1.35,
                        ),
                      ),
                      if (w.number.isNotEmpty && w.number != title) ...[
                        const SizedBox(height: 3),
                        Text(
                          w.number,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 11.5,
                            fontWeight: FontWeight.w600,
                            color: pal.ink,
                          ),
                        ),
                      ],
                      if (header.favorite ||
                          header.score > 0 ||
                          header.collections.isNotEmpty) ...[
                        const SizedBox(height: 5),
                        Wrap(
                          spacing: 6,
                          runSpacing: 5,
                          children: [
                            if (header.favorite)
                              _chip('已收藏', pal, accent: true),
                            if (header.score > 0)
                              _chip(
                                _scoreText(header.score),
                                pal,
                                accent: true,
                              ),
                            for (final c in header.collections.take(2))
                              _chip(c.name, pal),
                            if (header.collections.length > 2)
                              _chip('+${header.collections.length - 2}', pal),
                          ],
                        ),
                      ],
                    ],
                  ),
                ),
                if (canOpen)
                  const Padding(
                    padding: EdgeInsets.only(left: 4),
                    child: Icon(
                      Icons.chevron_right_rounded,
                      size: 18,
                      color: AveraTokens.textFaint,
                    ),
                  ),
              ],
            ),
          ),
          if (!expanded && showTopMatch) ...[
            const SizedBox(height: 7),
            _matchBanner(w.matchKind, w.match, pal),
          ],
          if (!expanded && w.match.isEmpty && w.comments.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              w.comments.first.body,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 12,
                color: AveraTokens.textDim,
                height: 1.4,
              ),
            ),
          ],
          if (!expanded && showRecentMomentsLabel) ...[
            const SizedBox(height: 7),
            const Text(
              '近期记录',
              style: TextStyle(
                fontSize: 10.5,
                fontWeight: FontWeight.w600,
                color: AveraTokens.textFaint,
              ),
            ),
          ],
          if (!expanded && compactMoments.isNotEmpty) ...[
            SizedBox(height: showRecentMomentsLabel ? 4 : 6),
            for (var i = 0; i < compactMoments.length; i++) ...[
              _compactMomentRow(
                w,
                compactMoments[i],
                pal,
                ctaGrad,
                isHit: _isExplicitCompactHitMoment(w, compactMoments[i]),
                canDirectPlay: _canCompactDirectPlay(w, compactMoments[i]),
                suppressText: suppressMomentText,
              ),
              if (i < compactMoments.length - 1) const SizedBox(height: 5),
            ],
          ],
          if (!expanded &&
              _playNotice.isNotEmpty &&
              _playNoticeItemId == w.itemId) ...[
            const SizedBox(height: 6),
            _playNoticeBanner(w, pal, allowRetry: true),
          ],
          const SizedBox(height: 8),
          if (meta.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Text(
                meta,
                style: const TextStyle(
                  fontSize: 11,
                  color: AveraTokens.textFaint,
                ),
              ),
            ),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              if (canOpen) _pillBtn('作品详情', pal, onTap: () => _openDetail(w)),
              _pillBtn(
                expanded ? '收起记录' : '完整记录',
                pal,
                accent: true,
                onTap: () => _toggleExpand(w.itemId),
              ),
            ],
          ),
          if (expanded) _expandedPanel(w, pal, ctaGrad, danger),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context),
        theme = AveraThemeScope.of(context),
        pal = theme.palette;
    final ctaGrad = theme.ctaGradient(),
        danger = Theme.of(context).colorScheme.error;
    final bottomInset = MediaQuery.paddingOf(context).bottom;

    Widget body;
    if (!app.isLoggedIn) {
      body = const AveraEmptyState(
        icon: Icons.lock_outline_rounded,
        title: '请先登录账号',
        subtitle: '登录有效账号后可查看并检索你的观影记录。',
      );
    } else if (_loading && !_loaded && _items.isEmpty) {
      body = const Center(
        child: Text(
          '正在查找记录…',
          style: TextStyle(fontSize: 13, color: AveraTokens.textDim),
        ),
      );
    } else if (_error.isNotEmpty && _items.isEmpty) {
      body = AveraEmptyState(
        icon: Icons.cloud_off_rounded,
        title: '记录读取失败',
        subtitle: _error,
        actionLabel: '重试',
        onAction: () => _loadList(_activeQuery, _offset),
      );
    } else if (_items.isEmpty) {
      body =
          _activeQuery.isNotEmpty
              ? AveraEmptyState(
                icon: Icons.search_off_rounded,
                title: '未找到与「$_activeQuery」相关的记录',
                subtitle: '试试换一个词，或清空搜索查看全部。',
                actionLabel: '查看全部记录',
                onAction: _clearSearch,
              )
              : (_offset > 0
                  ? AveraEmptyState(
                    icon: Icons.bookmarks_outlined,
                    title: '当前页已无更多记录',
                    subtitle: '记录可能已更新，可回到第一页查看。',
                    actionLabel: '回到第一页',
                    onAction: _clearSearch,
                  )
                  : const AveraEmptyState(
                    icon: Icons.bookmarks_outlined,
                    title: '还没有观影记录',
                    subtitle: '收藏、评分、加入清单、写下评价或标记片段后，都能在这里找回原片。',
                  ));
    } else {
      body = Opacity(
        opacity: _loading ? 0.72 : 1.0,
        child: ListView.separated(
          controller: _scrollCtrl,
          padding: EdgeInsets.fromLTRB(
            AveraTokens.pagePad,
            2,
            AveraTokens.pagePad,
            16 + bottomInset,
          ),
          itemCount: _items.length,
          separatorBuilder: (_, __) => const SizedBox(height: 10),
          itemBuilder:
              (_, i) => _workCard(_items[i], app, pal, ctaGrad, danger),
        ),
      );
    }

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: Column(
        children: [
          NavHeader(
            title: '我的观影记录',
            subtitle: _loaded ? '共 $_total 部 · 搜清单、笔记、片段或台词' : '搜清单、笔记、片段或台词',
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
                    child: Container(
                      height: 38,
                      decoration: BoxDecoration(
                        color: pal.card,
                        borderRadius: BorderRadius.circular(AveraTokens.rPill),
                        border: Border.all(
                          color: AveraTokens.stroke,
                          width: 0.75,
                        ),
                      ),
                      child: Row(
                        children: [
                          const SizedBox(width: 12),
                          Expanded(
                            child: TextField(
                              controller: _searchCtrl,
                              focusNode: _inputFocus,
                              maxLength: 140,
                              buildCounter:
                                  (
                                    _, {
                                    required currentLength,
                                    required isFocused,
                                    required maxLength,
                                  }) => null,
                              textInputAction: TextInputAction.search,
                              autocorrect: false,
                              enableSuggestions: false,
                              enableIMEPersonalizedLearning: false,
                              onChanged: (_) => setState(() {}),
                              onSubmitted: (_) => _submitSearch(),
                              style: const TextStyle(
                                fontSize: 12.5,
                                color: AveraTokens.textPrimary,
                              ),
                              decoration: const InputDecoration(
                                isDense: true,
                                border: InputBorder.none,
                                hintText: '片名 / 清单 / 存过的片段或台词',
                                hintStyle: TextStyle(
                                  fontSize: 12,
                                  color: AveraTokens.textFaint,
                                ),
                                contentPadding: EdgeInsets.symmetric(
                                  vertical: 9,
                                ),
                              ),
                            ),
                          ),
                          if (_searchCtrl.text.isNotEmpty ||
                              _activeQuery.isNotEmpty)
                            GestureDetector(
                              onTap: _clearSearch,
                              child: const Padding(
                                padding: EdgeInsets.symmetric(
                                  horizontal: 10,
                                  vertical: 8,
                                ),
                                child: Icon(
                                  Icons.close_rounded,
                                  size: 15,
                                  color: AveraTokens.textFaint,
                                ),
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Opacity(
                    opacity: _loading ? 0.6 : 1.0,
                    child: GestureDetector(
                      onTap: _submitSearch,
                      child: Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 14,
                          vertical: 9,
                        ),
                        decoration: BoxDecoration(
                          gradient: ctaGrad,
                          borderRadius: BorderRadius.circular(
                            AveraTokens.rPill,
                          ),
                        ),
                        child: Text(
                          '搜索',
                          style: TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w600,
                            color: pal.onAccent,
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          if (_error.isNotEmpty && _items.isNotEmpty)
            Padding(
              padding: const EdgeInsets.fromLTRB(
                AveraTokens.pagePad,
                0,
                AveraTokens.pagePad,
                8,
              ),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      _error,
                      style: TextStyle(fontSize: 12, color: danger),
                    ),
                  ),
                  const SizedBox(width: 8),
                  _pillBtn(
                    '重试',
                    pal,
                    onTap: () => _loadList(_activeQuery, _offset),
                  ),
                ],
              ),
            ),
          Expanded(child: body),
          if (app.isLoggedIn && (_offset > 0 || _nextOffset != null))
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
                  _pillBtn(
                    '上一页',
                    pal,
                    enabled: _offset > 0 && !_loading,
                    onTap: _goPrev,
                  ),
                  Expanded(
                    child: Text(
                      '第 ${_offsetHistory.length + 1} 页',
                      textAlign: TextAlign.center,
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: AveraTokens.textDim,
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                  ),
                  _pillBtn(
                    '下一页',
                    pal,
                    enabled: _nextOffset != null && !_loading,
                    onTap: _goNext,
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}
