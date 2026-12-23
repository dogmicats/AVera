import 'package:flutter/material.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/glass_kit.dart';
import 'detail_page.dart';
import 'my_dramas.dart';

class _ArrivalRow {
  const _ArrivalRow(
    this.id,
    this.title,
    this.number,
    this.reason,
    this.status,
    this.at,
    this.read,
    this.itemId,
    this.sourceId,
    this.canonicalKey,
    this.canWant,
  );
  final int id, itemId, sourceId;
  final String title, number, reason, status, at, canonicalKey;
  final bool read, canWant;
}

class _ArrivalIncomplete {
  const _ArrivalIncomplete(this.target, this.reason);
  final String target, reason;
}

class _ArrivalsPayload {
  const _ArrivalsPayload(
    this.unread,
    this.dramaUnread,
    this.today,
    this.nextBefore,
    this.items,
    this.incomplete,
  );
  final int unread, dramaUnread, today, nextBefore;
  final List<_ArrivalRow> items;
  final List<_ArrivalIncomplete> incomplete;
}

final RegExp _kRawUriRe = RegExp(
  r'(?:https?|ftp|file)://\S+|(?:magnet:|ed2k:|thunder:|urn:btih:|xt=urn:btih:)\S*',
  caseSensitive: false,
);
final RegExp _kCredRe = RegExp(
  r'[a-z0-9._%+-]+:[^@\s]+@',
  caseSensitive: false,
);
final RegExp _kWinPathRe = RegExp(
  r'(?:[A-Za-z]:\\|\\\\[^\s\\]+\\)[^\s,，。;；)）]+',
);
final RegExp _kUnixPathRe = RegExp(
  r'(^|[\s(（:：])/(?:mnt|volume\d*|home|Users|root|var|etc|tmp|opt|srv|data|media|nas|share|storage)/[^\s,，。;；)）]+',
  caseSensitive: false,
);
final RegExp _kSpaceRe = RegExp(r'\s+');

String _sanitizeText(dynamic raw) {
  if (raw is! String) return '';
  return raw
      .replaceAll(_kRawUriRe, '')
      .replaceAll(_kCredRe, '')
      .replaceAll(_kWinPathRe, '')
      .replaceAllMapped(_kUnixPathRe, (m) => m.group(1) ?? '')
      .replaceAll(_kSpaceRe, ' ')
      .trim();
}

int _safeInt(dynamic raw) {
  if (raw is int) return raw > 0 ? raw : 0;
  if (raw is num && raw.isFinite) return raw > 0 ? raw.toInt() : 0;
  if (raw is String) {
    final n = num.tryParse(raw);
    return (n != null && n.isFinite && n > 0) ? n.toInt() : 0;
  }
  return 0;
}

String _pad2(int n) => n < 10 ? '0$n' : '$n';

String _formatArrivalTime(String iso) {
  if (iso.isEmpty) return '';
  final parsed = DateTime.tryParse(iso)?.toLocal();
  if (parsed == null) return '';
  final now = DateTime.now(), diffMin = now.difference(parsed).inMinutes;
  if (diffMin >= -2 && diffMin < 1) return '刚刚';
  if (diffMin >= 1 && diffMin < 60) return '$diffMin 分钟前';
  if (parsed.year == now.year &&
      parsed.month == now.month &&
      parsed.day == now.day) {
    return '今天 ${_pad2(parsed.hour)}:${_pad2(parsed.minute)}';
  }
  if (parsed.year == now.year) {
    return '${_pad2(parsed.month)}-${_pad2(parsed.day)} ${_pad2(parsed.hour)}:${_pad2(parsed.minute)}';
  }
  return '${parsed.year}-${_pad2(parsed.month)}-${_pad2(parsed.day)}';
}

_ArrivalsPayload _parseArrivals(Map<String, dynamic> obj) {
  final items = <_ArrivalRow>[];
  final rawItems = obj['items'];
  if (rawItems is List) {
    for (final e in rawItems) {
      if (e is! Map) continue;
      final m = Map<String, dynamic>.from(e);
      final id = _safeInt(m['id']);
      if (id <= 0) continue;
      items.add(
        _ArrivalRow(
          id,
          _sanitizeText(m['title']),
          _sanitizeText(m['number']),
          _sanitizeText(m['reason']),
          _sanitizeText(m['status']),
          m['at'] is String ? (m['at'] as String).trim() : '',
          m['read'] == true,
          _safeInt(m['item_id']),
          _safeInt(m['source_id']),
          m['canonical_key'] is String
              ? (m['canonical_key'] as String).trim()
              : '',
          m['can_want'] == true,
        ),
      );
    }
  }
  final incomplete = <_ArrivalIncomplete>[];
  final rawInc = obj['incomplete'];
  if (rawInc is List) {
    for (final e in rawInc) {
      if (e is! Map) continue;
      final m = Map<String, dynamic>.from(e);
      final target = _sanitizeText(m['target']),
          reason = _sanitizeText(m['reason']);
      if (target.isEmpty && reason.isEmpty) continue;
      incomplete.add(
        _ArrivalIncomplete(
          target.isNotEmpty ? target : '未命名订阅',
          reason.isNotEmpty ? reason : '尚未完成检查',
        ),
      );
    }
  }
  return _ArrivalsPayload(
    _safeInt(obj['unread']),
    _safeInt(obj['drama_unread']),
    _safeInt(obj['today']),
    _safeInt(obj['next_before']),
    items,
    incomplete,
  );
}

String _safeError(Object err, String fallback) {
  if (err is ApiException) {
    final c = err.statusCode;
    if (c == 401) return '登录状态已失效，请重新登录后再试。';
    if (c == 403) return '当前账号无权查看或操作该动态，请联系管理员确认权限。';
    if (c == 404 || c == 405 || c == 501) {
      return '当前服务端版本暂不支持「离开期间」动态，请升级服务端后再试。';
    }
    if (c == 408 || c == 504) return '请求超时，请检查网络后重试。';
    if (c == 429) return '操作过于频繁，请稍后再试。';
    if (c >= 500) return '服务端暂时繁忙，请稍后重试。';
  }
  return fallback;
}

class ArrivalsPage extends StatefulWidget {
  const ArrivalsPage({super.key});
  @override
  State<ArrivalsPage> createState() => _ArrivalsPageState();
}

class _ArrivalsPageState extends State<ArrivalsPage> {
  final ScrollController _scrollCtrl = ScrollController();
  String _period = 'unread',
      _error = '',
      _feedbackText = '',
      _loadedScopeKey = '';
  List<int> _cursorStack = <int>[0];
  List<_ArrivalRow> _items = const <_ArrivalRow>[];
  List<_ArrivalIncomplete> _incomplete = const <_ArrivalIncomplete>[];
  int _dramaCount = 0;
  int _unreadCount = 0, _todayCount = 0, _nextBefore = 0, _wantingId = 0;
  int _epoch = 0, _tabEpoch = 0, _reqSeq = 0;
  bool _countsReady = false, _loaded = false, _loading = false;
  bool _markingSeen = false,
      _feedbackIsError = false,
      _seenInFlight = false,
      _wantInFlight = false;

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';
  bool _reqAlive(int e, String scope) {
    if (!mounted || e != _epoch) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && _scopeKey(app) == scope;
  }

  bool get _actionBusy =>
      _markingSeen || _wantingId > 0 || _seenInFlight || _wantInFlight;
  int get _currentBefore => _cursorStack.isNotEmpty ? _cursorStack.last : 0;
  int get _validNextBefore =>
      _nextBefore > 0 && _nextBefore != _currentBefore ? _nextBefore : 0;
  bool get _hasPrev => _cursorStack.length > 1;
  bool get _hasNext => _validNextBefore > 0;
  bool _canOpenDetail(_ArrivalRow row) =>
      row.itemId > 0 && row.canonicalKey.isNotEmpty;
  void _scrollTop() {
    if (_scrollCtrl.hasClients) _scrollCtrl.jumpTo(0);
  }

  List<int> get _pageUnreadIds {
    final out = <int>[];
    for (final row in _items) {
      if (!row.read && row.id > 0 && !out.contains(row.id)) out.add(row.id);
    }
    return out;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context), nextScope = _scopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _loadPage('unread', 0, clearList: true);
        });
      }
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _resetState();
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _loadPage('unread', 0, clearList: true);
        });
      }
    }
  }

  @override
  void dispose() {
    _epoch++;
    _scrollCtrl.dispose();
    super.dispose();
  }

  bool _allPending = false;
  void _resetState() {
    _allPending = false;
    _epoch++;
    _tabEpoch++;
    _reqSeq++;
    _seenInFlight = false;
    _wantInFlight = false;
    _period = 'unread';
    _cursorStack = <int>[0];
    _items = const <_ArrivalRow>[];
    _incomplete = const <_ArrivalIncomplete>[];
    _unreadCount = 0;
    _dramaCount = 0;
    _todayCount = 0;
    _nextBefore = 0;
    _countsReady = false;
    _loaded = false;
    _loading = false;
    _error = '';
    _markingSeen = false;
    _wantingId = 0;
    _feedbackText = '';
    _feedbackIsError = false;
  }

  void _switchPeriod(String next) {
    if (_period == next || _actionBusy) return;
    setState(() {
      _period = next;
      _tabEpoch++;
      _reqSeq++;
      _cursorStack = <int>[0];
      _nextBefore = 0;
      _items = const <_ArrivalRow>[];
      _incomplete = const <_ArrivalIncomplete>[];
      _loaded = false;
      _loading = false;
      _error = '';
      _feedbackText = '';
      _feedbackIsError = false;
    });
    _scrollTop();
    _loadPage(next, 0, clearList: true);
  }

  void _handleRefresh() {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || _loading || _actionBusy) return;
    final onFirst = _cursorStack.length == 1 && _currentBefore == 0;
    setState(() {
      _cursorStack = <int>[0];
      _feedbackText = '';
      _feedbackIsError = false;
    });
    _scrollTop();
    _loadPage(_period, 0, clearList: !onFirst);
  }

  void _goPrevPage() {
    if (!_hasPrev || _loading || _actionBusy) return;
    final nextStack = _cursorStack.sublist(0, _cursorStack.length - 1);
    setState(() {
      _cursorStack = nextStack.isNotEmpty ? nextStack : <int>[0];
      _feedbackText = '';
      _feedbackIsError = false;
    });
    _scrollTop();
    _loadPage(_period, _currentBefore, clearList: true);
  }

  void _goNextPage() {
    final nb = _validNextBefore;
    if (nb <= 0 || _loading || _actionBusy) return;
    setState(() {
      _cursorStack = <int>[..._cursorStack, nb];
      _feedbackText = '';
      _feedbackIsError = false;
    });
    _scrollTop();
    _loadPage(_period, nb, clearList: true);
  }

  Future<void> _loadPage(
    String targetPeriod,
    int before, {
    required bool clearList,
  }) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final e = _epoch, t = _tabEpoch, scope = _scopeKey(app), seq = ++_reqSeq;
    setState(() {
      if (clearList) {
        _items = const <_ArrivalRow>[];
        _nextBefore = 0;
        _loaded = false;
      }
      _loading = true;
      _error = '';
    });
    final offsetMin = DateTime.now().timeZoneOffset.inMinutes;
    final safeBefore = before > 0 ? before : 0;
    try {
      final res = await app.api.getJson(
        '/api/v1/discovery/updates',
        query: {
          'period': targetPeriod,
          'offset_min': '$offsetMin',
          'before': '$safeBefore',
        },
      );
      if (!_reqAlive(e, scope) || t != _tabEpoch || seq != _reqSeq) return;
      if (res.containsKey('raw') &&
          !res.containsKey('items') &&
          !res.containsKey('unread')) {
        throw const FormatException('invalid arrivals payload');
      }
      final data = _parseArrivals(res);
      setState(() {
        _dramaCount = data.dramaUnread;
        _unreadCount = data.unread + _dramaCount;
        _todayCount = data.today;
        _nextBefore = data.nextBefore;
        _items = data.items;
        _incomplete = data.incomplete;
        _countsReady = true;
        _loaded = true;
        _error = '';
        _loading = false;
      });
    } catch (err) {
      if (!_reqAlive(e, scope) || t != _tabEpoch || seq != _reqSeq) return;
      setState(() {
        _error = _safeError(err, '动态暂时读取失败，请检查与服务器的连接后重试。');
        _loading = false;
      });
    }
  }

  Future<void> _markPageSeen() async {
    final app = AveraAppScope.of(context), ids = _pageUnreadIds;
    if (!app.isLoggedIn ||
        ids.isEmpty ||
        _loading ||
        _error.isNotEmpty ||
        _actionBusy) {
      return;
    }
    final e = _epoch,
        t = _tabEpoch,
        scope = _scopeKey(app),
        reqPeriod = _period;
    _seenInFlight = true;
    setState(() {
      _markingSeen = true;
      _feedbackText = '';
      _feedbackIsError = false;
    });
    try {
      final res = await app.api.postJson(
        '/api/v1/discovery/updates/seen',
        body: {'ids': ids},
      );
      if (!_reqAlive(e, scope) || t != _tabEpoch) return;
      final confirmed = _safeInt(res['confirmed']);
      _seenInFlight = false;
      setState(() {
        _markingSeen = false;
        _feedbackIsError = false;
        _feedbackText =
            confirmed == ids.length
                ? '已确认本页 $confirmed 条已读'
                : '已确认 $confirmed 条已读，动态已刷新';
        if (reqPeriod == 'unread') _cursorStack = <int>[0];
      });
      if (reqPeriod == 'unread') {
        _scrollTop();
        _loadPage('unread', 0, clearList: false);
      } else {
        _loadPage(reqPeriod, _currentBefore, clearList: false);
      }
    } catch (err) {
      if (_reqAlive(e, scope) && t == _tabEpoch) {
        _seenInFlight = false;
        setState(() {
          _markingSeen = false;
          _feedbackIsError = true;
          _feedbackText = _safeError(err, '标记已读失败，请稍后重试。');
        });
      }
    } finally {
      if (_reqAlive(e, scope) &&
          t == _tabEpoch &&
          (_seenInFlight || _markingSeen)) {
        _seenInFlight = false;
        setState(() => _markingSeen = false);
      }
    }
  }

  Future<void> _wantItem(_ArrivalRow row) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn ||
        !row.canWant ||
        row.id <= 0 ||
        _loading ||
        _actionBusy) {
      return;
    }
    final e = _epoch, t = _tabEpoch, scope = _scopeKey(app);
    _wantInFlight = true;
    setState(() {
      _wantingId = row.id;
      _feedbackText = '';
      _feedbackIsError = false;
    });
    try {
      await app.api.postJson(
        '/api/v1/discovery/updates/${Uri.encodeComponent('${row.id}')}/want',
        body: const <String, dynamic>{},
      );
      if (!_reqAlive(e, scope) || t != _tabEpoch) return;
      final label =
          row.number.isNotEmpty
              ? row.number
              : (row.title.isNotEmpty ? row.title : '该作品');
      _wantInFlight = false;
      setState(() {
        _wantingId = 0;
        _feedbackIsError = false;
        _feedbackText = '「$label」已加入想看';
      });
      _loadPage(_period, _currentBefore, clearList: false);
    } catch (err) {
      if (_reqAlive(e, scope) && t == _tabEpoch) {
        _wantInFlight = false;
        setState(() {
          _wantingId = 0;
          _feedbackIsError = true;
          _feedbackText = _safeError(err, '加入想看失败，请稍后重试。');
        });
      }
    } finally {
      if (_reqAlive(e, scope) &&
          t == _tabEpoch &&
          (_wantInFlight || _wantingId != 0)) {
        _wantInFlight = false;
        setState(() => _wantingId = 0);
      }
    }
  }

  void _openDetail(_ArrivalRow row) {
    if (!_canOpenDetail(row) || _actionBusy) return;
    Navigator.of(context).push(
      MaterialPageRoute(
        builder:
            (_) => DetailPage(
              canonicalKey: row.canonicalKey,
              focusSourceId: row.sourceId > 0 ? row.sourceId : 0,
            ),
      ),
    );
  }

  String _subtitleText() =>
      _period == 'unread' ? '打开动态不会自动标为已读' : '今天收到的动态，包括已读';

  Widget _tabPill(String label, String key, int count, AveraPalette pal) {
    final active = _period == key;
    return Opacity(
      opacity: _actionBusy ? 0.6 : 1.0,
      child: GestureDetector(
        onTap: () => _switchPeriod(key),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
          decoration: BoxDecoration(
            color: active ? pal.accent.withValues(alpha: 0.22) : pal.card,
            borderRadius: BorderRadius.circular(AveraTokens.rPill),
            border: Border.all(
              color:
                  active ? pal.ink.withValues(alpha: 0.48) : AveraTokens.stroke,
              width: 0.75,
            ),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                label,
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: active ? FontWeight.w700 : FontWeight.w500,
                  color: active ? pal.ink : AveraTokens.textDim,
                ),
              ),
              if (_countsReady) ...[
                const SizedBox(width: 6),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 6,
                    vertical: 1,
                  ),
                  decoration: BoxDecoration(
                    color: AveraTokens.bgRoot.withValues(alpha: 0.45),
                    borderRadius: BorderRadius.circular(AveraTokens.rPill),
                  ),
                  child: Text(
                    '$count',
                    style: TextStyle(
                      fontSize: 11,
                      color: active ? pal.ink : AveraTokens.textFaint,
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _pillBtn(
    String label,
    AveraPalette pal, {
    bool active = false,
    bool enabled = true,
    VoidCallback? onTap,
  }) => Opacity(
    opacity: enabled ? 1.0 : 0.45,
    child: GestureDetector(
      onTap: enabled ? onTap : null,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 6),
        decoration: BoxDecoration(
          color: active ? pal.accent.withValues(alpha: 0.20) : pal.card,
          borderRadius: BorderRadius.circular(AveraTokens.rPill),
          border: Border.all(
            color:
                active ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
            width: 0.75,
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w500,
            color:
                active
                    ? pal.ink
                    : (enabled
                        ? AveraTokens.textPrimary
                        : AveraTokens.textFaint),
          ),
        ),
      ),
    ),
  );

  Widget _buildIncompleteSection() => Container(
    padding: const EdgeInsets.all(12),
    decoration: BoxDecoration(
      color: AveraTokens.gold.withValues(alpha: 0.10),
      borderRadius: BorderRadius.circular(AveraTokens.rCard),
      border: Border.all(
        color: AveraTokens.gold.withValues(alpha: 0.34),
        width: 0.75,
      ),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          '未查完（${_incomplete.length} 项 · 不计入新片）',
          style: const TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w700,
            color: AveraTokens.gold,
          ),
        ),
        const SizedBox(height: 8),
        for (
          var i = 0;
          i < _incomplete.length && (_allPending || i < 2);
          i++
        ) ...[
          if (i > 0) const SizedBox(height: 6),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
            decoration: BoxDecoration(
              color: AveraTokens.bgRoot.withValues(alpha: 0.48),
              borderRadius: BorderRadius.circular(AveraTokens.rImg),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  _incomplete[i].target,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  _incomplete[i].reason,
                  style: const TextStyle(
                    fontSize: 11.5,
                    color: AveraTokens.textDim,
                    height: 1.35,
                  ),
                ),
              ],
            ),
          ),
        ],
        if (_incomplete.length > 2)
          TextButton(
            onPressed: () => setState(() => _allPending = !_allPending),
            child: Text(
              _allPending ? '收起' : '查看其余 ${_incomplete.length - 2} 项',
              style: const TextStyle(color: AveraTokens.gold, fontSize: 12),
            ),
          ),
      ],
    ),
  );

  Widget _buildArrivalCard(
    _ArrivalRow row,
    LinearGradient ctaGradient,
    AveraPalette pal,
  ) {
    final timeStr = _formatArrivalTime(row.at);
    final displayTitle =
        row.title.isNotEmpty
            ? row.title
            : (row.number.isNotEmpty ? row.number : '未命名条目');
    final showNumber = row.number.isNotEmpty && row.number != displayTitle;
    final canOpen = _canOpenDetail(row);
    return Container(
      padding: const EdgeInsets.all(13),
      decoration: BoxDecoration(
        color: row.read ? pal.card.withValues(alpha: 0.72) : pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(
          color:
              row.read ? AveraTokens.stroke : pal.ink.withValues(alpha: 0.34),
          width: 0.75,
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
                    if (!row.read) ...[
                      Container(
                        width: 7,
                        height: 7,
                        decoration: BoxDecoration(
                          color: pal.accent,
                          borderRadius: BorderRadius.circular(4),
                        ),
                      ),
                      const SizedBox(width: 6),
                    ],
                    if (row.status.isNotEmpty)
                      Flexible(
                        child: Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 2.5,
                          ),
                          decoration: BoxDecoration(
                            color: pal.cardHi,
                            borderRadius: BorderRadius.circular(
                              AveraTokens.rPill,
                            ),
                            border: Border.all(
                              color: AveraTokens.stroke,
                              width: 0.5,
                            ),
                          ),
                          child: Text(
                            row.status,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w500,
                              color: AveraTokens.textPrimary,
                            ),
                          ),
                        ),
                      ),
                    if (row.read) ...[
                      if (row.status.isNotEmpty) const SizedBox(width: 6),
                      Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 7,
                          vertical: 2,
                        ),
                        decoration: BoxDecoration(
                          color: AveraTokens.bgRoot.withValues(alpha: 0.45),
                          borderRadius: BorderRadius.circular(
                            AveraTokens.rPill,
                          ),
                        ),
                        child: const Text(
                          '已读',
                          style: TextStyle(
                            fontSize: 10.5,
                            color: AveraTokens.textFaint,
                          ),
                        ),
                      ),
                    ],
                  ],
                ),
              ),
              if (timeStr.isNotEmpty) ...[
                const SizedBox(width: 8),
                Text(
                  timeStr,
                  style: const TextStyle(
                    fontSize: 11,
                    color: AveraTokens.textFaint,
                  ),
                ),
              ],
            ],
          ),
          const SizedBox(height: 8),
          if (showNumber) ...[
            Text(
              row.number,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w700,
                color: pal.ink,
              ),
            ),
            const SizedBox(height: 3),
          ],
          Text(
            displayTitle,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.w700,
              color: AveraTokens.textPrimary,
              height: 1.4,
            ),
          ),
          if (row.reason.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              row.reason,
              style: const TextStyle(
                fontSize: 12,
                color: AveraTokens.textDim,
                height: 1.4,
              ),
            ),
          ],
          if (canOpen || row.canWant) ...[
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                if (canOpen)
                  Opacity(
                    opacity: _actionBusy ? 0.55 : 1.0,
                    child: GestureDetector(
                      onTap: () => _openDetail(row),
                      child: Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 12,
                          vertical: 6,
                        ),
                        decoration: BoxDecoration(
                          gradient: ctaGradient,
                          borderRadius: BorderRadius.circular(
                            AveraTokens.rPill,
                          ),
                        ),
                        child: Text(
                          row.sourceId > 0 ? '查看版本' : '查看详情',
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: pal.onAccent,
                          ),
                        ),
                      ),
                    ),
                  ),
                if (row.canWant)
                  Opacity(
                    opacity: (_actionBusy || _loading) ? 0.55 : 1.0,
                    child: GestureDetector(
                      onTap: () => _wantItem(row),
                      child: Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 12,
                          vertical: 6,
                        ),
                        decoration: BoxDecoration(
                          color:
                              canOpen
                                  ? pal.accent.withValues(alpha: 0.18)
                                  : pal.accent,
                          borderRadius: BorderRadius.circular(
                            AveraTokens.rPill,
                          ),
                          border: Border.all(
                            color:
                                canOpen
                                    ? pal.ink.withValues(alpha: 0.45)
                                    : AveraTokens.stroke,
                            width: 0.75,
                          ),
                        ),
                        child: Text(
                          _wantingId == row.id ? '提交中…' : '想看',
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: canOpen ? pal.ink : pal.onAccent,
                          ),
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context),
        theme = AveraThemeScope.of(context),
        pal = theme.palette;
    final danger = Theme.of(context).colorScheme.error,
        bottomInset = MediaQuery.paddingOf(context).bottom;
    final unreadOnPage = _pageUnreadIds.length;

    Widget body;
    if (!app.isLoggedIn) {
      body = const AveraEmptyState(
        icon: Icons.lock_outline_rounded,
        title: '请先登录账号',
        subtitle: '登录有效账号后可查看离开期间与今天的个人动态。',
      );
    } else if (_loading && !_loaded && _items.isEmpty) {
      body = const Center(
        child: Text(
          '正在加载动态…',
          style: TextStyle(fontSize: 13, color: AveraTokens.textDim),
        ),
      );
    } else if (_error.isNotEmpty && !_loaded && _items.isEmpty) {
      body = AveraEmptyState(
        icon: Icons.cloud_off_rounded,
        title: '动态读取失败',
        subtitle: _error,
        actionLabel: '重新加载',
        onAction: () => _loadPage(_period, _currentBefore, clearList: true),
      );
    } else {
      final emptyWidget =
          _cursorStack.length > 1
              ? AveraEmptyState(
                icon: Icons.notifications_none_rounded,
                title: '当前页已无更多记录',
                subtitle: '动态位置可能已更新，可回到第一页继续查看。',
                actionLabel: '回到第一页',
                onAction: _handleRefresh,
              )
              : (_period == 'unread'
                  ? AveraEmptyState(
                    icon: Icons.done_all_rounded,
                    title: '离开期间暂无未读动态',
                    subtitle:
                        _incomplete.isNotEmpty
                            ? '还有部分来源没查完。'
                            : (_todayCount > 0
                                ? '今天共有 $_todayCount 条动态，可切到「今天」回看。'
                                : '有新动态时会按账号汇总在此。'),
                    actionLabel: _todayCount > 0 ? '查看今天 ($_todayCount)' : null,
                    onAction:
                        _todayCount > 0 ? () => _switchPeriod('today') : null,
                  )
                  : AveraEmptyState(
                    icon: Icons.notifications_none_rounded,
                    title: '今天暂无动态',
                    subtitle:
                        _unreadCount > 0
                            ? '离开期间还有 $_unreadCount 条未读动态。'
                            : '有新动态时会显示在这里。',
                    actionLabel:
                        _unreadCount > 0 ? '查看离开期间 ($_unreadCount)' : null,
                    onAction:
                        _unreadCount > 0 ? () => _switchPeriod('unread') : null,
                  ));
      final ctaGrad = theme.ctaGradient();
      final showDrama = _period == 'unread' && !_hasPrev && _dramaCount > 0;
      final entries = <Widget>[
        if (showDrama)
          Card(
            color: pal.soft,
            child: ListTile(
              title: Text('$_dramaCount 部短剧有新集'),
              subtitle: Text('查看追更', style: TextStyle(color: pal.ink)),
              trailing: Icon(Icons.chevron_right_rounded, color: pal.ink),
              onTap: _actionBusy || _loading ? null : () async {
                await Navigator.of(context).push(
                  MaterialPageRoute<void>(
                    builder: (_) => const MyDramasPage(initialFollowingOnly: true),
                  ),
                );
                if (mounted) _handleRefresh();
              },
            ),
          ),
        if (_incomplete.isNotEmpty) _buildIncompleteSection(),
        if (_items.isEmpty && !showDrama)
          emptyWidget
        else
          ..._items.map((r) => _buildArrivalCard(r, ctaGrad, pal)),
      ];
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
          itemCount: entries.length,
          separatorBuilder: (_, __) => const SizedBox(height: 10),
          itemBuilder: (_, idx) => entries[idx],
        ),
      );
    }

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: Column(
        children: [
          NavHeader(title: '离开期间', subtitle: _subtitleText()),
          Padding(
            padding: const EdgeInsets.fromLTRB(
              AveraTokens.pagePad,
              0,
              AveraTokens.pagePad,
              10,
            ),
            child: SizedBox(
              width: double.infinity,
              child: Wrap(
                spacing: 8,
                runSpacing: 6,
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    children: [
                      _tabPill('离开期间', 'unread', _unreadCount, pal),
                      _tabPill('今天', 'today', _todayCount, pal),
                    ],
                  ),
                  _pillBtn(
                    _loading ? '刷新中…' : '刷新',
                    pal,
                    enabled: !_loading && !_actionBusy,
                    onTap: _handleRefresh,
                  ),
                ],
              ),
            ),
          ),
          if (_feedbackText.isNotEmpty)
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
                      _feedbackText,
                      style: TextStyle(
                        fontSize: 12,
                        color: _feedbackIsError ? danger : pal.ink,
                      ),
                    ),
                  ),
                  GestureDetector(
                    onTap: () => setState(() => _feedbackText = ''),
                    child: const Text(
                      '✕',
                      style: TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textFaint,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          if (_error.isNotEmpty && (_loaded || _items.isNotEmpty))
            Padding(
              padding: const EdgeInsets.fromLTRB(
                AveraTokens.pagePad,
                0,
                AveraTokens.pagePad,
                8,
              ),
              child: Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
                decoration: BoxDecoration(
                  color: danger.withValues(alpha: 0.12),
                  borderRadius: BorderRadius.circular(AveraTokens.rImg),
                  border: Border.all(
                    color: danger.withValues(alpha: 0.35),
                    width: 0.6,
                  ),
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
                      onTap:
                          () => _loadPage(
                            _period,
                            _currentBefore,
                            clearList: false,
                          ),
                    ),
                  ],
                ),
              ),
            ),
          Expanded(child: body),
          if (app.isLoggedIn && (unreadOnPage > 0 || _hasNext || _hasPrev))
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
              child: Wrap(
                spacing: 8,
                runSpacing: 8,
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  _pillBtn(
                    _markingSeen
                        ? '标记中…'
                        : (unreadOnPage > 0 ? '这页已读 ($unreadOnPage)' : '这页已读'),
                    pal,
                    active: unreadOnPage > 0 && _error.isEmpty,
                    enabled:
                        unreadOnPage > 0 &&
                        !_loading &&
                        _error.isEmpty &&
                        !_actionBusy,
                    onTap: _markPageSeen,
                  ),
                  if (_hasPrev || _hasNext)
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        _pillBtn(
                          '上一页',
                          pal,
                          enabled: _hasPrev && !_loading && !_actionBusy,
                          onTap: _goPrevPage,
                        ),
                        Text(
                          '${_cursorStack.length}',
                          semanticsLabel: '第 ${_cursorStack.length} 页',
                          style: const TextStyle(
                            fontSize: 11.5,
                            color: AveraTokens.textDim,
                          ),
                        ),
                        _pillBtn(
                          '下一页',
                          pal,
                          enabled: _hasNext && !_loading && !_actionBusy,
                          onTap: _goNextPage,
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
