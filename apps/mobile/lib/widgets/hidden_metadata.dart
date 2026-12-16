import 'dart:async';

import 'package:flutter/material.dart';

import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

const _kPageSize = 30;
const _kDebounce = Duration(milliseconds: 240);

Future<bool> showHiddenMetadata(BuildContext context) async {
  final app = AveraAppScope.of(context);
  if (!app.isLoggedIn || !app.api.hasAuth) return false;
  final String sessionKey = app.api.sessionKey;
  var restoredAny = false;
  await showModalBottomSheet<void>(
    context: context,
    backgroundColor: Colors.transparent,
    isScrollControlled: true,
    builder: (_) => _HiddenMetadataSheet(
      sessionKey: sessionKey,
      onRestored: () {
        if (app.isLoggedIn && app.api.hasAuth && app.api.sessionKey == sessionKey) restoredAny = true;
      },
    ),
  );
  return restoredAny && app.isLoggedIn && app.api.hasAuth && app.api.sessionKey == sessionKey;
}

int? _toInt(dynamic v) => v is int ? v : int.tryParse('${v ?? ''}');

class _Row {
  const _Row(this.id, this.code, this.title);
  final int id;
  final String code, title;
  bool get showCode => code.isNotEmpty && title.isNotEmpty && title != code;
  String get main => title.isNotEmpty && title != code ? title : (code.isNotEmpty ? code : '#$id');
  factory _Row.from(Map<dynamic, dynamic> m) {
    final number = '${m['number'] ?? ''}'.trim();
    return _Row(
      _toInt(m['id']) ?? 0,
      number.isNotEmpty ? number : '${m['canonical_key'] ?? ''}'.trim(),
      '${m['title'] ?? ''}'.trim(),
    );
  }
}

class _HiddenMetadataSheet extends StatefulWidget {
  const _HiddenMetadataSheet({required this.sessionKey, required this.onRestored});
  final String sessionKey;
  final VoidCallback onRestored;
  @override
  State<_HiddenMetadataSheet> createState() => _HiddenMetadataSheetState();
}

class _HiddenMetadataSheetState extends State<_HiddenMetadataSheet> {
  final _searchCtrl = TextEditingController();
  final _scrollCtrl = ScrollController();
  final _busyIds = <int>{};
  Timer? _debounce;
  bool _inited = false, _closed = false, _loaded = false, _loading = true;
  int? _uid;
  int _seq = 0, _offset = 0, _total = 0;
  String _query = '', _error = '', _restoreErr = '';
  List<_Row> _items = const [];
  _Row? _retryRow;

  bool _sessionOk(AveraAppState app) =>
      app.isLoggedIn && app.api.hasAuth && app.api.sessionKey == widget.sessionKey;

  void _exitSession() {
    if (_closed) return;
    _closed = true;
    _debounce?.cancel();
    _seq++;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && ModalRoute.of(context)?.isCurrent == true) Navigator.of(context).pop();
    });
  }

  bool _guard(AveraAppState app, [int? seq]) {
    if (!mounted || _closed || (seq != null && seq != _seq)) return false;
    if (!_sessionOk(app)) {
      _exitSession();
      return false;
    }
    return true;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_sessionOk(AveraAppScope.of(context))) {
      _exitSession();
      return;
    }
    if (!_inited) {
      _inited = true;
      _load();
    }
  }

  @override
  void dispose() {
    _closed = true;
    _debounce?.cancel();
    _seq++;
    _searchCtrl.dispose();
    _scrollCtrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    if (!_guard(app)) return;
    final seq = ++_seq, reqQ = _query, reqOff = _offset;
    setState(() {
      _loading = true;
      _error = '';
    });
    try {
      var uid = _uid;
      if (uid == null) {
        final me = await app.api.me();
        if (!_guard(app, seq)) return;
        uid = _toInt(me['user_id']);
        if (uid == null || uid <= 0) throw StateError('uid');
        _uid = uid;
      }
      final res = await app.api.postJson(
        '/api/v1/hidden-metadata/list',
        body: {'expected_user_id': uid, 'q': reqQ, 'offset': reqOff},
      );
      if (!_guard(app, seq)) return;
      final items = (res['items'] as List).whereType<Map>().map(_Row.from).where((e) => e.id > 0).toList();
      final total = (_toInt(res['total']) ?? items.length).clamp(0, 1 << 30);
      if (items.isEmpty && reqOff > 0 && total > 0) {
        final prevOff = (reqOff - _kPageSize).clamp(0, ((total - 1) ~/ _kPageSize) * _kPageSize);
        if (prevOff < reqOff) {
          setState(() => _offset = prevOff);
          unawaited(_load());
          return;
        }
      }
      setState(() {
        _items = items;
        _total = total;
        _loaded = true;
        _loading = false;
      });
      if (_scrollCtrl.hasClients) _scrollCtrl.jumpTo(0);
    } catch (_) {
      if (!_guard(app, seq)) return;
      setState(() {
        _loading = false;
        _error = '未能加载已隐藏名单，请重试。';
      });
    }
  }

  Future<void> _restore(_Row row) async {
    if (_closed || _busyIds.isNotEmpty || _uid == null || _loading || _searchCtrl.text.trim() != _query) {
      return;
    }
    final app = AveraAppScope.of(context);
    if (!_guard(app)) return;
    setState(() {
      _busyIds.add(row.id);
      if (_retryRow?.id == row.id) {
        _retryRow = null;
        _restoreErr = '';
      }
    });
    try {
      final result = await app.api.postJson(
        '/api/v1/hidden-metadata/restore',
        body: {'expected_user_id': _uid!, 'item_id': row.id},
      );
      if (!_guard(app)) return;
      if (result['ok'] != true) throw StateError('restore');
      widget.onRestored();
      final hit = _items.any((e) => e.id == row.id);
      final rest = hit ? _items.where((e) => e.id != row.id).toList() : _items;
      setState(() {
        if (hit) {
          _items = rest;
          _total = (_total - 1).clamp(0, 1 << 30);
        }
        if (hit && rest.isEmpty && _offset > 0) _offset = (_offset - _kPageSize).clamp(0, _offset);
      });
      if (!(_debounce?.isActive ?? false)) unawaited(_load());
    } catch (_) {
      if (!_guard(app)) return;
      setState(() {
        _retryRow = row;
        _restoreErr = '未能恢复「${row.code.isNotEmpty ? row.code : row.main}」，请重试。';
      });
    } finally {
      _busyIds.remove(row.id);
      if (mounted) setState(() {});
    }
  }

  void _go({String? q, int? offset}) {
    _debounce?.cancel();
    setState(() {
      if (q != null) _query = q.trim();
      if (offset != null) _offset = offset;
      _restoreErr = '';
      _retryRow = null;
    });
    _load();
  }

  void _onSearch(String raw) {
    _debounce?.cancel();
    final t = raw.trim();
    if (t == _query) {
      if (!_loaded || _loading) {
        unawaited(_load());
      } else {
        setState(() {});
      }
      return;
    }
    _seq++;
    setState(() {
      _restoreErr = '';
      _retryRow = null;
    });
    _debounce = Timer(_kDebounce, () {
      if (mounted && !_closed) _go(q: t, offset: 0);
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_closed || !_sessionOk(AveraAppScope.of(context))) return const SizedBox.shrink();
    final pal = AveraThemeScope.paletteOf(context);
    final mq = MediaQuery.of(context);
    final bottom = mq.viewInsets.bottom;
    final maxH = ((mq.size.height - bottom) * 0.86).clamp(0.0, mq.size.height * 0.88);
    final pending = _loading || _searchCtrl.text.trim() != _query;
    final pages = (_total / _kPageSize).ceil().clamp(1, 1 << 20);
    final curPage = ((_offset ~/ _kPageSize) + 1).clamp(1, pages);
    final showPager = _total > _kPageSize || (_offset > 0 && _total > 0);
    final banner = _restoreErr.isNotEmpty
        ? _restoreErr
        : (_error.isNotEmpty && _items.isNotEmpty ? _error : '');
    final border = OutlineInputBorder(
      borderRadius: BorderRadius.circular(12),
      borderSide: const BorderSide(color: AveraTokens.stroke),
    );

    return Padding(
      padding: EdgeInsets.only(bottom: bottom),
      child: Container(
        constraints: BoxConstraints(maxHeight: maxH),
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
          border: const Border(top: BorderSide(color: AveraTokens.strokeHi, width: 0.75)),
        ),
        child: SafeArea(
          top: false,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 16, AveraTokens.pagePad, 10),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        const Text(
                          '已隐藏资料',
                          style: TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w600,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                        if (_loaded)
                          Container(
                            margin: const EdgeInsets.only(left: 8),
                            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                            decoration: BoxDecoration(
                              color: pal.accent.withValues(alpha: 0.18),
                              borderRadius: BorderRadius.circular(10),
                            ),
                            child: Text(
                              '$_total',
                              style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.w600, color: pal.ink),
                            ),
                          ),
                        const Spacer(),
                        GestureDetector(
                          onTap: () => Navigator.of(context).pop(),
                          child: const Padding(
                            padding: EdgeInsets.symmetric(horizontal: 4, vertical: 2),
                            child: Text('关闭', style: TextStyle(fontSize: 13, color: AveraTokens.textDim)),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 6),
                    const Text(
                      '只对我隐藏。有片源会自动回到片库。恢复显示不改变订阅决定。',
                      style: TextStyle(fontSize: 12, height: 1.4, color: AveraTokens.textDim),
                    ),
                    const SizedBox(height: 10),
                    TextField(
                      controller: _searchCtrl,
                      maxLength: 160,
                      onChanged: _onSearch,
                      onSubmitted: (v) => _go(q: v, offset: 0),
                      textInputAction: TextInputAction.search,
                      style: const TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary),
                      decoration: InputDecoration(
                        isDense: true,
                        counterText: '',
                        hintText: '搜番号或片名…',
                        filled: true,
                        fillColor: AveraTokens.bgRoot,
                        hintStyle: const TextStyle(fontSize: 13, color: AveraTokens.textFaint),
                        prefixIcon: const Icon(Icons.search_rounded, size: 18, color: AveraTokens.textDim),
                        suffixIcon: _searchCtrl.text.isNotEmpty
                            ? IconButton(
                                onPressed: () {
                                  _searchCtrl.clear();
                                  _go(q: '', offset: 0);
                                },
                                icon: const Icon(Icons.close_rounded, size: 16, color: AveraTokens.textDim),
                              )
                            : null,
                        contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                        border: border,
                        enabledBorder: border,
                        focusedBorder: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(12),
                          borderSide: BorderSide(color: pal.ink),
                        ),
                      ),
                    ),
                    if (banner.isNotEmpty)
                      Container(
                        margin: const EdgeInsets.only(top: 8),
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
                        decoration: BoxDecoration(
                          color: pal.card,
                          borderRadius: BorderRadius.circular(10),
                          border: Border.all(color: AveraTokens.danger, width: 0.75),
                        ),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                banner,
                                style: const TextStyle(fontSize: 12, color: AveraTokens.danger),
                              ),
                            ),
                            const SizedBox(width: 8),
                            GestureDetector(
                              onTap: _retryRow != null ? () => _restore(_retryRow!) : _load,
                              child: Text(
                                '重试',
                                style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: pal.ink),
                              ),
                            ),
                          ],
                        ),
                      ),
                  ],
                ),
              ),
              const Divider(height: 1, thickness: 0.5, color: AveraTokens.stroke),
              Flexible(child: _buildBody(pal, pending)),
              if (_loaded && (_total > 0 || showPager))
                Container(
                  padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 8, AveraTokens.pagePad, 12),
                  decoration: const BoxDecoration(
                    border: Border(top: BorderSide(color: AveraTokens.stroke, width: 0.5)),
                  ),
                  child: Row(
                    children: [
                      Expanded(
                        child: Text(
                          '${_query.isNotEmpty ? '匹配' : '共'} $_total 条${showPager ? ' · 第 $curPage / $pages 页' : ''}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                        ),
                      ),
                      if (showPager) ...[
                        _pill(
                          pal,
                          '上一页',
                          !pending && _offset > 0
                              ? () => _go(offset: (_offset - _kPageSize).clamp(0, _offset))
                              : null,
                        ),
                        const SizedBox(width: 8),
                        _pill(
                          pal,
                          '下一页',
                          !pending && _offset + _kPageSize < _total
                              ? () => _go(offset: _offset + _kPageSize)
                              : null,
                        ),
                      ],
                    ],
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildBody(AveraPalette pal, bool pending) {
    if (pending && _items.isEmpty) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: 36),
        child: Center(
          child: SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2)),
        ),
      );
    }
    if (_items.isEmpty && (_error.isNotEmpty || _loaded)) {
      final hasErr = _error.isNotEmpty;
      return Padding(
        padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              hasErr ? _error : (_query.isNotEmpty ? '没有匹配的已隐藏资料' : '当前没有已隐藏资料'),
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 13, color: AveraTokens.textDim),
            ),
            if (hasErr || _query.isNotEmpty) ...[
              const SizedBox(height: 12),
              _pill(
                pal,
                hasErr ? '重试' : '清空搜索',
                hasErr
                    ? _load
                    : () {
                        _searchCtrl.clear();
                        _go(q: '', offset: 0);
                      },
              ),
            ],
          ],
        ),
      );
    }
    return Opacity(
      opacity: pending ? 0.6 : 1,
      child: ListView.separated(
        controller: _scrollCtrl,
        shrinkWrap: true,
        keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
        padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 10, AveraTokens.pagePad, 12),
        itemCount: _items.length,
        separatorBuilder: (_, __) => const SizedBox(height: 8),
        itemBuilder: (_, i) {
          final row = _items[i], busy = _busyIds.contains(row.id);
          return Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: AveraTokens.stroke, width: 0.5),
            ),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      if (row.showCode)
                        Text(
                          row.code,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.w600, color: pal.ink),
                        ),
                      Text(
                        row.main,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 13.5, height: 1.3, color: AveraTokens.textPrimary),
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 10),
                _pill(
                  pal,
                  busy ? '恢复中…' : '恢复显示',
                  pending || _busyIds.isNotEmpty || _error.isNotEmpty ? null : () => _restore(row),
                ),
              ],
            ),
          );
        },
      ),
    );
  }

  Widget _pill(AveraPalette pal, String label, VoidCallback? onTap) => Opacity(
    opacity: onTap == null ? 0.45 : 1,
    child: GestureDetector(
      onTap: onTap,
      child: Container(
        constraints: const BoxConstraints(minHeight: 34),
        alignment: Alignment.center,
        padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 6),
        decoration: BoxDecoration(
          color: pal.cardHi,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: AveraTokens.stroke, width: 0.6),
        ),
        child: Text(
          label,
          style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w500, color: AveraTokens.textPrimary),
        ),
      ),
    ),
  );
}
