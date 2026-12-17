import 'dart:async';
import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/formatters.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/glass_kit.dart';
import 'detail_page.dart';

const int _kReviewPageSize = 30;
final RegExp _kReviewUriRe = RegExp(
  r'(https?|magnet|ed2k):',
  caseSensitive: false,
);
final RegExp _kReviewCtrlRe = RegExp(r'[\x00-\x1F\x7F]+');

const List<({String key, String label})> _kReviewGroups = [
  (key: 'pending', label: '待核对'),
  (key: 'missing', label: '原位置找不到'),
  (key: 'small', label: '不超过 16 MiB'),
  (key: 'kept', label: '已保留'),
  (key: 'ignored', label: '已忽略'),
];

String _cleanReviewText(Object? raw, {int maxLen = 140}) {
  if (raw is! String) return '';
  final s = raw.replaceAll(_kReviewCtrlRe, ' ').trim();
  if (s.isEmpty || _kReviewUriRe.hasMatch(s)) return '';
  return s.length > maxLen ? '${s.substring(0, maxLen)}…' : s;
}

int _posInt(Object? raw) {
  if (raw is int) return raw > 0 ? raw : 0;
  if (raw is num && raw.isFinite) {
    final v = raw.toInt();
    return v > 0 ? v : 0;
  }
  return 0;
}

int? _optNonNegInt(Object? raw) {
  if (raw is int) return raw >= 0 ? raw : null;
  if (raw is num && raw.isFinite && raw >= 0) return raw.toInt();
  return null;
}

double? _optNonNegSec(Object? raw) {
  if (raw is num && raw.isFinite && raw >= 0) return raw.toDouble();
  return null;
}

bool _isAdmin(AveraAppState app) => app.role.toLowerCase() == 'admin';

String _formatBytes(int bytes) {
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KiB';
  if (bytes < 1024 * 1024 * 1024) {
    return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MiB';
  }
  return '${(bytes / (1024 * 1024 * 1024)).toStringAsFixed(2)} GiB';
}

String _reviewScopeKeyOf(AveraAppState app) {
  final authed = app.isLoggedIn && app.api.hasAuth;
  return '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${authed ? 1 : 0}';
}

class _ReviewItem {
  const _ReviewItem({
    required this.itemId,
    required this.sourceId,
    required this.stamp,
    required this.canonicalKey,
    required this.title,
    required this.number,
    required this.filename,
    required this.library,
    required this.reason,
    required this.state,
    required this.online,
    required this.missing,
    required this.sizeBytes,
    required this.duration,
    required this.where,
  });

  final int itemId;
  final int sourceId;
  final String stamp;
  final String canonicalKey;
  final String title;
  final String number;
  final String filename;
  final String library;
  final String reason;
  final String state;
  final bool online;
  final bool missing;
  final int? sizeBytes;
  final double? duration;
  final String where;

  String get displayWork {
    final visibleNum =
        number.isNotEmpty && !number.toUpperCase().startsWith('NONSTD-')
            ? number
            : '';
    if (visibleNum.isNotEmpty &&
        title.isNotEmpty &&
        !title.contains(visibleNum)) {
      return '$visibleNum · $title';
    }
    if (title.isNotEmpty) return title;
    if (visibleNum.isNotEmpty) return visibleNum;
    return itemId > 0 ? '作品 #$itemId' : '';
  }

  String get displayFile => filename.isNotEmpty ? filename : '片源 #$sourceId';

  static _ReviewItem? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final sourceId = _posInt(raw['source_id']);
    if (sourceId <= 0) return null;
    final rawState = _cleanReviewText(raw['state'], maxLen: 24).toLowerCase();
    final state = switch (rawState) {
      'pending' || 'kept' || 'ignored' || 'missing' || 'small' => rawState,
      _ => 'pending',
    };
    return _ReviewItem(
      itemId: _posInt(raw['item_id']),
      sourceId: sourceId,
      stamp: raw['stamp'] is String ? (raw['stamp'] as String).trim() : '',
      canonicalKey:
          raw['canonical_key'] is String
              ? (raw['canonical_key'] as String).trim()
              : '',
      title: _cleanReviewText(raw['title'], maxLen: 96),
      number: _cleanReviewText(raw['number'], maxLen: 48),
      filename: _cleanReviewText(raw['filename'], maxLen: 140),
      library: _cleanReviewText(raw['library'], maxLen: 64),
      reason: _cleanReviewText(raw['reason'], maxLen: 140),
      state: state,
      online: raw['online'] == true,
      missing: raw['missing'] == true || state == 'missing',
      sizeBytes: _optNonNegInt(raw['size_bytes']),
      duration: _optNonNegSec(raw['duration']),
      where: _cleanReviewText(raw['where'], maxLen: 96),
    );
  }
}

class MySourceReviewPage extends StatefulWidget {
  const MySourceReviewPage({super.key});

  @override
  State<MySourceReviewPage> createState() => _MySourceReviewPageState();
}

class _MySourceReviewPageState extends State<MySourceReviewPage>
    with WidgetsBindingObserver {
  final TextEditingController _searchCtrl = TextEditingController();
  final Set<int> _busyIds = <int>{};

  String _scopeKey = '';
  int _seq = 0;
  String _group = 'pending';
  String _query = '';
  int _offset = 0;
  int _total = 0;
  bool _loading = true;
  bool _canManage = false;
  bool _unsupported = false;
  String? _error;
  List<_ReviewItem> _items = const [];
  Map<String, int> _counts = const {};

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final next = _reviewScopeKeyOf(app);
    final authed = app.isLoggedIn && app.api.hasAuth;
    if (_scopeKey == next) return;
    _scopeKey = next;
    _seq++;
    _group = 'pending';
    _query = '';
    _searchCtrl.clear();
    _offset = 0;
    _total = 0;
    _items = const [];
    _counts = const {};
    _busyIds.clear();
    _canManage = false;
    _unsupported = false;
    if (!authed) {
      _loading = false;
      _error = '请先登录后查看片源核对';
      return;
    }
    if (!_isAdmin(app)) {
      _loading = false;
      _error = '仅管理员可查看与核对片源';
      return;
    }
    _error = null;
    _loading = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) unawaited(_load());
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _seq++;
      if (mounted && _loading) setState(() => _loading = false);
    }
  }

  @override
  void dispose() {
    _seq++;
    _searchCtrl.dispose();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  bool _sameAdminScope(String captured) {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn &&
        app.api.hasAuth &&
        _isAdmin(app) &&
        _reviewScopeKeyOf(app) == captured;
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(msg)));
  }

  Future<void> _load({bool silent = false}) async {
    final app = AveraAppScope.of(context);
    final captured = _scopeKey;
    final seq = ++_seq;
    if (!app.isLoggedIn || !app.api.hasAuth || !_isAdmin(app)) {
      if (mounted) {
        setState(() {
          _items = const [];
          _counts = const {};
          _total = 0;
          _canManage = false;
          _loading = false;
          _error = !app.isLoggedIn ? '请先登录后查看片源核对' : '仅管理员可查看与核对片源';
        });
      }
      return;
    }
    if (!silent && mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final raw = await app.api.getJson(
        '/api/v1/source-review',
        query: <String, String>{
          'group': _group,
          'offset': '$_offset',
          if (_query.isNotEmpty) 'q': _query,
        },
      );
      if (!mounted || seq != _seq || !_sameAdminScope(captured)) return;
      final rawItems = raw['items'];
      if (rawItems is! List) {
        setState(() {
          _items = const [];
          _total = 0;
          _loading = false;
          _unsupported = true;
          _error = '当前服务端暂不支持片源核对';
        });
        return;
      }
      final parsed = rawItems
          .map(_ReviewItem.fromJson)
          .whereType<_ReviewItem>()
          .toList(growable: false);
      final total = _optNonNegInt(raw['total']) ?? parsed.length;
      final serverOffset = _optNonNegInt(raw['offset']) ?? _offset;
      if (parsed.isEmpty && _offset > 0 && total > 0 && _offset >= total) {
        _offset = ((total - 1) ~/ _kReviewPageSize) * _kReviewPageSize;
        await _load(silent: true);
        return;
      }
      final counts = <String, int>{};
      if (raw['counts'] is Map) {
        for (final e in (raw['counts'] as Map).entries) {
          final v = _optNonNegInt(e.value);
          if (v != null) counts[e.key.toString()] = v;
        }
      }
      setState(() {
        _items = parsed;
        _total = total;
        _offset = serverOffset;
        _counts = counts;
        _canManage = raw['can_manage'] == true;
        _unsupported = false;
        _loading = false;
        _error = null;
      });
    } catch (err) {
      if (!mounted || seq != _seq || !_sameAdminScope(captured)) return;
      final code = err is ApiException ? err.statusCode : 0;
      setState(() {
        if (code == 401 || code == 403) {
          _items = const [];
          _counts = const {};
          _total = 0;
          _canManage = false;
        }
        _unsupported = code == 404 || code == 405 || code == 501;
        _loading = false;
        _error =
            code == 401
                ? '登录状态已失效，请重新登录'
                : (code == 403
                    ? '仅管理员可查看与核对片源'
                    : (_unsupported ? '当前服务端暂不支持片源核对' : '暂时无法读取片源核对列表，请刷新重试'));
      });
    }
  }

  Future<void> _submitAction(_ReviewItem item, String action) async {
    final captured = _scopeKey;
    if (!_canManage ||
        item.stamp.isEmpty ||
        _busyIds.contains(item.sourceId) ||
        !_sameAdminScope(captured)) {
      return;
    }
    setState(() => _busyIds.add(item.sourceId));
    try {
      final app = AveraAppScope.of(context);
      final res = await app.api.postJson(
        '/api/v1/source-review/${item.sourceId}',
        body: <String, dynamic>{'stamp': item.stamp, 'action': action},
      );
      if (!mounted || !_sameAdminScope(captured)) return;
      if (res['ok'] == true) {
        final msg = switch (action) {
          'keep' => '已保留为正常片源，以后不再提示',
          'ignore' => '已忽略该条提示，片源与文件均保留',
          'reset' => '已恢复核对',
          _ => '已更新状态',
        };
        _toast(msg);
        await _load(silent: true);
      } else {
        _toast('未确认操作结果，正在刷新核对');
        await _load(silent: true);
      }
    } catch (err) {
      if (!mounted || !_sameAdminScope(captured)) return;
      final code = err is ApiException ? err.statusCode : 0;
      if (code == 409) {
        _toast('该文件状态已变更，正在刷新列表');
        await _load(silent: true);
      } else if (code == 401) {
        _toast('登录状态已失效，请重新登录');
      } else if (code == 403) {
        _toast('当前账号无管理权限');
      } else {
        _toast('操作未完成，请刷新后重试');
      }
    } finally {
      if (mounted && _sameAdminScope(captured)) {
        setState(() => _busyIds.remove(item.sourceId));
      }
    }
  }

  Future<void> _openFileDetail(_ReviewItem item) async {
    final captured = _scopeKey;
    if (_busyIds.contains(item.sourceId) || !_sameAdminScope(captured)) return;
    final ck = item.canonicalKey;
    if (ck.isEmpty) {
      _toast('暂时无法定位该作品详情，请刷新后重试');
      return;
    }
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder:
            (_) => DetailPage(
              canonicalKey: ck,
              initialFileKey: 'f${item.sourceId}',
              focusSourceId: item.sourceId,
              fromSourceReview: true,
              autoPlayOnEnter: false,
            ),
      ),
    );
    if (mounted && _sameAdminScope(captured)) {
      unawaited(_load(silent: true));
    }
  }

  void _selectGroup(String key) {
    if (_group == key && _error == null) return;
    setState(() {
      _group = key;
      _offset = 0;
    });
    unawaited(_load());
  }

  void _commitSearch() {
    final next = _searchCtrl.text.trim();
    setState(() {
      _query = next;
      _offset = 0;
    });
    unawaited(_load());
  }

  void _goPage(int next) {
    if (_loading || next < 0 || next == _offset) return;
    setState(() => _offset = next);
    unawaited(_load());
  }

  Widget _pill(String text, Color bg, Color fg, {Color? border}) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
    decoration: BoxDecoration(
      color: bg,
      borderRadius: BorderRadius.circular(6),
      border: border == null ? null : Border.all(color: border, width: 0.75),
    ),
    child: Text(
      text,
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
      style: TextStyle(fontSize: 11, fontWeight: FontWeight.w500, color: fg),
    ),
  );

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final hideControls = !app.isLoggedIn || !_isAdmin(app) || _unsupported;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      appBar: AppBar(
        backgroundColor: AveraTokens.bgRoot,
        surfaceTintColor: Colors.transparent,
        title: const Text('片源核对', maxLines: 1, overflow: TextOverflow.ellipsis),
        actions: [
          IconButton(
            tooltip: '刷新',
            color: AveraTokens.textDim,
            onPressed: _loading ? null : () => _load(),
            icon: const Icon(Icons.refresh_rounded),
          ),
        ],
      ),
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            if (!hideControls) ...[
              _buildNotice(pal),
              _buildGroupBar(pal),
              _buildSearchBar(pal),
            ],
            if (_loading && _items.isNotEmpty)
              LinearProgressIndicator(
                minHeight: 2,
                backgroundColor: pal.cardHi,
                valueColor: AlwaysStoppedAnimation<Color>(pal.accent),
              ),
            Expanded(
              child: RefreshIndicator(
                color: pal.accent,
                onRefresh: () => _load(silent: true),
                child: _buildBody(pal, app),
              ),
            ),
            if (!hideControls &&
                _error == null &&
                (_total > _kReviewPageSize || _offset > 0))
              _buildPager(pal),
          ],
        ),
      ),
    );
  }

  Widget _buildNotice(AveraPalette pal) {
    final text =
        _group == 'missing'
            ? '原位置找不到，片库记录仍在。检查磁盘后可去网页版「管理片源」重扫。'
            : '小文件也可能是正常短片。核对只影响自己的提示，不删除文件。';
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.fromLTRB(12, 4, 12, 8),
      padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 8),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Text(
        text,
        style: const TextStyle(
          fontSize: 11.5,
          height: 1.4,
          color: AveraTokens.textDim,
        ),
      ),
    );
  }

  Widget _buildGroupBar(AveraPalette pal) => SizedBox(
    width: double.infinity,
    child: SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
      child: Row(
        children: [
          for (final g in _kReviewGroups)
            Padding(
              padding: const EdgeInsets.only(right: 8),
              child: ChoiceChip(
                showCheckmark: false,
                label: Text(
                  (_counts[g.key] ?? 0) > 0
                      ? '${g.label} ${_counts[g.key]}'
                      : g.label,
                ),
                selected: _group == g.key,
                backgroundColor: pal.card,
                selectedColor: pal.soft,
                side: BorderSide(
                  color:
                      _group == g.key
                          ? pal.ink.withValues(alpha: 0.45)
                          : AveraTokens.stroke,
                  width: 0.75,
                ),
                labelStyle: TextStyle(
                  fontSize: 12,
                  color: _group == g.key ? pal.ink : AveraTokens.textDim,
                  fontWeight:
                      _group == g.key ? FontWeight.w600 : FontWeight.w500,
                ),
                onSelected: (_) => _selectGroup(g.key),
              ),
            ),
        ],
      ),
    ),
  );

  Widget _buildSearchBar(AveraPalette pal) => Padding(
    padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
    child: Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 2),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Row(
        children: [
          const Icon(
            Icons.search_rounded,
            size: 18,
            color: AveraTokens.textFaint,
          ),
          const SizedBox(width: 6),
          Expanded(
            child: TextField(
              controller: _searchCtrl,
              textInputAction: TextInputAction.search,
              style: const TextStyle(
                fontSize: 13,
                color: AveraTokens.textPrimary,
              ),
              decoration: const InputDecoration(
                isDense: true,
                border: InputBorder.none,
                hintText: '搜文件名、番号、片名或位置',
                hintStyle: TextStyle(
                  fontSize: 12,
                  color: AveraTokens.textFaint,
                ),
              ),
              onChanged: (_) => setState(() {}),
              onSubmitted: (_) => _commitSearch(),
            ),
          ),
          if (_searchCtrl.text.isNotEmpty || _query.isNotEmpty)
            IconButton(
              tooltip: '清空',
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 30, minHeight: 30),
              icon: const Icon(
                Icons.close_rounded,
                size: 17,
                color: AveraTokens.textFaint,
              ),
              onPressed: () {
                _searchCtrl.clear();
                setState(() {
                  _query = '';
                  _offset = 0;
                });
                unawaited(_load());
              },
            ),
          TextButton(
            style: TextButton.styleFrom(
              foregroundColor: pal.ink,
              visualDensity: VisualDensity.compact,
            ),
            onPressed: _loading ? null : _commitSearch,
            child: const Text('搜索', style: TextStyle(fontSize: 12)),
          ),
        ],
      ),
    ),
  );

  Widget _buildBody(AveraPalette pal, AveraAppState app) {
    if (_loading && _items.isEmpty) {
      return Center(child: CircularProgressIndicator(color: pal.accent));
    }
    if (_error != null && _items.isEmpty) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 56, 24, 24),
        children: [
          AveraEmptyState(
            icon: Icons.fact_check_outlined,
            title: _unsupported ? '暂不支持片源核对' : '无法读取片源核对',
            subtitle: _error!,
            actionLabel:
                (app.isLoggedIn && _isAdmin(app) && !_unsupported)
                    ? '刷新'
                    : null,
            onAction:
                (app.isLoggedIn && _isAdmin(app) && !_unsupported)
                    ? () => _load()
                    : null,
          ),
        ],
      );
    }
    if (_items.isEmpty) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 56, 24, 24),
        children: [
          AveraEmptyState(
            icon: Icons.check_circle_outline_rounded,
            title: _query.isNotEmpty ? '没有匹配的片源记录' : '当前分组暂无记录',
            subtitle:
                _query.isNotEmpty ? '可清空搜索词或切换其他分组查看' : '各分组仅展示对应核对状态的具体文件',
            actionLabel: _query.isNotEmpty ? '清空搜索' : null,
            onAction:
                _query.isNotEmpty
                    ? () {
                      _searchCtrl.clear();
                      setState(() {
                        _query = '';
                        _offset = 0;
                      });
                      unawaited(_load());
                    }
                    : null,
          ),
        ],
      );
    }
    return ListView.separated(
      physics: const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(12, 2, 12, 16),
      itemCount: _items.length,
      separatorBuilder: (_, __) => const SizedBox(height: 8),
      itemBuilder: (_, idx) => _buildCard(pal, app, _items[idx]),
    );
  }

  Widget _buildCard(AveraPalette pal, AveraAppState app, _ReviewItem item) {
    final busy = _busyIds.contains(item.sourceId);
    final canAct = _isAdmin(app) && _canManage && item.stamp.isNotEmpty;
    final sizeStr =
        item.sizeBytes != null ? _formatBytes(item.sizeBytes!) : '大小未知';
    final durStr =
        item.duration != null && item.duration! > 0
            ? clock(item.duration!)
            : '时长未知';
    final workMeta = <String>[
      if (item.displayWork.isNotEmpty) item.displayWork,
      if (item.library.isNotEmpty) item.library,
      if (item.where.isNotEmpty) item.where,
    ].join(' · ');
    final factMeta = <String>[
      sizeStr,
      durStr,
      if (!item.online && !item.missing) '离线',
    ].join(' · ');

    final secBtn = OutlinedButton.styleFrom(
      visualDensity: VisualDensity.compact,
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );

    return Container(
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color:
              item.missing
                  ? AveraTokens.gold.withValues(alpha: 0.36)
                  : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  item.displayFile,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
              ),
              if (item.missing || !item.online) ...[
                const SizedBox(width: 6),
                _pill(
                  item.missing ? '原位置找不到' : '离线',
                  item.missing
                      ? AveraTokens.gold.withValues(alpha: 0.14)
                      : pal.cardHi,
                  item.missing ? AveraTokens.gold : AveraTokens.textDim,
                  border:
                      item.missing
                          ? AveraTokens.gold.withValues(alpha: 0.38)
                          : AveraTokens.stroke,
                ),
              ],
            ],
          ),
          if (workMeta.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              workMeta,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          ],
          const SizedBox(height: 3),
          Text(
            item.reason.isNotEmpty ? '$factMeta · ${item.reason}' : factMeta,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 11.5,
              color: item.missing ? AveraTokens.gold : AveraTokens.textFaint,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              OutlinedButton(
                style: secBtn,
                onPressed: busy ? null : () => _openFileDetail(item),
                child: const Text('查看文件'),
              ),
              if (canAct && (item.state == 'pending' || item.state == 'small'))
                OutlinedButton(
                  style: OutlinedButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    backgroundColor: pal.soft,
                    foregroundColor: pal.ink,
                    side: BorderSide(
                      color: pal.ink.withValues(alpha: 0.4),
                      width: 0.75,
                    ),
                  ),
                  onPressed: busy ? null : () => _submitAction(item, 'keep'),
                  child: const Text('保留'),
                ),
              if (canAct &&
                  (item.state == 'pending' ||
                      item.state == 'small' ||
                      item.state == 'missing'))
                TextButton(
                  style: TextButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    foregroundColor: AveraTokens.textDim,
                  ),
                  onPressed: busy ? null : () => _submitAction(item, 'ignore'),
                  child: const Text('忽略提醒'),
                ),
              if (canAct && (item.state == 'kept' || item.state == 'ignored'))
                OutlinedButton(
                  style: secBtn,
                  onPressed: busy ? null : () => _submitAction(item, 'reset'),
                  child: const Text('恢复核对'),
                ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildPager(AveraPalette pal) {
    final pages = ((_total + _kReviewPageSize - 1) ~/ _kReviewPageSize).clamp(
      1,
      999999,
    );
    final page = (_offset ~/ _kReviewPageSize) + 1;
    final btnStyle = OutlinedButton.styleFrom(
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );
    return SafeArea(
      top: false,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
        decoration: const BoxDecoration(
          border: Border(
            top: BorderSide(color: AveraTokens.stroke, width: 0.75),
          ),
        ),
        child: Row(
          children: [
            OutlinedButton(
              style: btnStyle,
              onPressed:
                  _offset > 0 && !_loading
                      ? () =>
                          _goPage((_offset - _kReviewPageSize).clamp(0, _total))
                      : null,
              child: const Text('上一页'),
            ),
            Expanded(
              child: Text(
                '$page / $pages 页',
                textAlign: TextAlign.center,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  color: AveraTokens.textDim,
                  fontSize: 13,
                ),
              ),
            ),
            OutlinedButton(
              style: btnStyle,
              onPressed:
                  _offset + _kReviewPageSize < _total && !_loading
                      ? () => _goPage(_offset + _kReviewPageSize)
                      : null,
              child: const Text('下一页'),
            ),
          ],
        ),
      ),
    );
  }
}
