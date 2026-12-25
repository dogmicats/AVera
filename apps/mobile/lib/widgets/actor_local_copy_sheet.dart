import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

/// 演员页一键「网盘转存本地」批量弹窗（同步 Web ActorLocalCopyModal）
Future<void> showActorLocalCopySheet(
  BuildContext context, {
  required int actorId,
  required String actorName,
}) async {
  await showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: Colors.transparent,
    builder: (_) => _ActorLocalCopyBody(actorId: actorId, actorName: actorName),
  );
}

class _ActorLocalCopyBody extends StatefulWidget {
  const _ActorLocalCopyBody({required this.actorId, required this.actorName});

  final int actorId;
  final String actorName;

  @override
  State<_ActorLocalCopyBody> createState() => _ActorLocalCopyBodyState();
}

class _ActorLocalCopyBodyState extends State<_ActorLocalCopyBody> {
  bool _loading = true;
  bool _submitting = false;
  String _error = '';
  String _result = '';
  String _targetLibName = '';
  List<Map<String, dynamic>> _items = const [];
  final Set<int> _selected = <int>{};

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadPlan();
    });
  }

  bool _canSelect(Map<String, dynamic> it) {
    if (it['selectable'] == false) return false;
    final sid = (it['source_id'] as num?)?.toInt() ?? 0;
    final iid = (it['item_id'] as num?)?.toInt() ?? 0;
    final tkey = '${it['target_library_key'] ?? ''}';
    final ch = '${it['choice'] ?? ''}';
    return sid > 0 && iid > 0 && tkey.isNotEmpty && ch.isNotEmpty;
  }

  String _fmtSize(int bytes) {
    if (bytes <= 0) return '';
    final gb = bytes / (1024 * 1024 * 1024);
    if (gb >= 1) return '${gb.toStringAsFixed(2)} GB';
    final mb = bytes / (1024 * 1024);
    return '${mb.clamp(1, 99999).round()} MB';
  }

  Future<void> _loadPlan() async {
    final app = AveraAppScope.of(context);
    setState(() {
      _loading = true;
      _error = '';
    });
    try {
      final res = await app.api.getJson(
        '/api/v1/local-copies/batch',
        query: widget.actorId > 0 ? {'actor_id': '${widget.actorId}'} : {'q': widget.actorName},
      );
      if (!mounted) return;
      final targets = ((res['targets'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      final defaultTargetKey = targets.isNotEmpty ? '${targets.first['key'] ?? ''}' : '';
      final defaultTargetName = targets.isNotEmpty
          ? '${targets.first['name'] ?? targets.first['key'] ?? ''}'
          : '${res['target_library_name'] ?? ''}';
      final rawItems = ((res['items'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      final flattened = <Map<String, dynamic>>[];
      final def = <int>{};
      for (final it in rawItems) {
        final rawSources = it['sources'];
        if (rawSources is List && rawSources.isNotEmpty) {
          var pickedOneForItem = false;
          for (final s in rawSources.whereType<Map>()) {
            final sm = Map<String, dynamic>.from(s);
            final tkeys = ((sm['target_keys'] as List?) ?? const []).map((e) => '$e').where((e) => e.isNotEmpty).toList();
            final tkey = tkeys.isNotEmpty
                ? (tkeys.contains(defaultTargetKey) ? defaultTargetKey : tkeys.first)
                : '${sm['target_library_key'] ?? defaultTargetKey}';
            final row = <String, dynamic>{
              ...it,
              ...sm,
              'item_id': (it['item_id'] ?? it['id'] ?? sm['item_id'] ?? 0),
              'number': '${it['number'] ?? it['canonical_key'] ?? ''}',
              'title': '${it['title'] ?? ''}',
              'target_library_key': tkey,
              'choice': '${sm['choice'] ?? it['choice'] ?? ''}',
              'selectable': sm['selectable'] ?? it['selectable'] ?? true,
            };
            flattened.add(row);
            if (!pickedOneForItem && _canSelect(row)) {
              def.add((row['source_id'] as num).toInt());
              pickedOneForItem = true;
            }
          }
        } else {
          final row = <String, dynamic>{
            ...it,
            'target_library_key': '${it['target_library_key'] ?? defaultTargetKey}',
          };
          flattened.add(row);
          if (_canSelect(row)) {
            def.add((row['source_id'] as num).toInt());
          }
        }
      }
      setState(() {
        _items = flattened;
        _targetLibName = defaultTargetName;
        _selected
          ..clear()
          ..addAll(def);
        _loading = false;
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = '无法读取该演员的网盘可转存列表（需要管理员权限）';
        });
      }
    }
  }

  Future<void> _submit() async {
    if (_submitting || _selected.isEmpty) return;
    final app = AveraAppScope.of(context);
    final payload = <Map<String, dynamic>>[];
    for (final it in _items) {
      final sid = (it['source_id'] as num?)?.toInt() ?? 0;
      if (_selected.contains(sid) && _canSelect(it)) {
        payload.add({
          'source_id': sid,
          'item_id': (it['item_id'] as num).toInt(),
          'target_library_key': '${it['target_library_key']}',
          'choice': '${it['choice']}',
        });
      }
    }
    if (payload.isEmpty) return;
    setState(() {
      _submitting = true;
      _error = '';
    });
    try {
      final res = await app.api.postJson('/api/v1/local-copies/batch', body: {'items': payload});
      if (!mounted) return;
      final submitted = (res['submitted'] as num?)?.toInt() ??
          (res['accepted'] as List?)?.length ??
          (res['queued'] as num?)?.toInt() ??
          0;
      final existing = (res['existing'] as num?)?.toInt() ?? 0;
      final rej = (res['rejected'] is List)
          ? (res['rejected'] as List).length
          : ((res['rejected'] as num?)?.toInt() ?? 0);
      setState(() {
        _submitting = false;
        if (submitted == 0 && existing == 0 && rej > 0) {
          _error = '本次提交全部未通过（拒绝 $rej 项），请检查目标片库与片源状态';
          _result = '';
        } else {
          final parts = <String>['新增 $submitted 项'];
          if (existing > 0) parts.add('已在队列 $existing 项');
          if (rej > 0) parts.add('跳过/拒绝 $rej 项');
          _result = '提交完成：${parts.join(' · ')}';
        }
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _submitting = false;
          _error = '批量提交失败，请检查目标片库空间或稍后重试';
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    var totalBytes = 0;
    for (final it in _items) {
      final sid = (it['source_id'] as num?)?.toInt() ?? 0;
      if (_selected.contains(sid)) totalBytes += (it['file_size'] as num?)?.toInt() ?? 0;
    }

    return Container(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      decoration: BoxDecoration(
        color: pal.bgRaised,
        borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
        border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('${widget.actorName} · 网盘转存本地',
                        style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary)),
                    Text(
                      _targetLibName.isNotEmpty ? '目标片库：$_targetLibName' : '将所选网盘片源复制到本地片库',
                      style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                    ),
                  ],
                ),
              ),
              TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('关闭')),
            ],
          ),
          const SizedBox(height: 10),
          if (_loading)
            const SizedBox(height: 120, child: Center(child: CircularProgressIndicator()))
          else if (_result.isNotEmpty) ...[
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(color: pal.card, borderRadius: BorderRadius.circular(12)),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(_result, style: const TextStyle(color: Color(0xFF6EE7B7), fontSize: 13.5)),
                  const SizedBox(height: 12),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton(
                      onPressed: () => Navigator.of(context).pop(),
                      child: const Text('完成'),
                    ),
                  ),
                ],
              ),
            ),
          ] else ...[
            Row(
              children: [
                TextButton(
                  onPressed: () {
                    setState(() {
                      _selected.clear();
                      for (final it in _items) {
                        if (_canSelect(it)) _selected.add((it['source_id'] as num).toInt());
                      }
                    });
                  },
                  child: const Text('全选可选'),
                ),
                TextButton(
                  onPressed: () => setState(() => _selected.clear()),
                  child: const Text('清空'),
                ),
                const Spacer(),
                Text(
                  '已选 ${_selected.length} 部${totalBytes > 0 ? ' · ${_fmtSize(totalBytes)}' : ''}',
                  style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                ),
              ],
            ),
            if (_error.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: Text(_error, style: const TextStyle(color: Color(0xFFFF8FA0), fontSize: 12)),
              ),
            if (_items.isEmpty)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 24),
                child: Center(
                  child: Text('该演员当前没有待转存的网盘片源', style: TextStyle(color: AveraTokens.textDim, fontSize: 13)),
                ),
              )
            else
              ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 280),
                child: ListView.separated(
                  shrinkWrap: true,
                  itemCount: _items.length,
                  separatorBuilder: (_, __) => const SizedBox(height: 6),
                  itemBuilder: (_, i) {
                    final it = _items[i];
                    final sid = (it['source_id'] as num?)?.toInt() ?? 0;
                    final ok = _canSelect(it);
                    final sel = _selected.contains(sid);
                    final bytes = (it['file_size'] as num?)?.toInt() ?? 0;
                    return GestureDetector(
                      onTap: !ok
                          ? null
                          : () => setState(() {
                                if (sel) {
                                  _selected.remove(sid);
                                } else {
                                  _selected.add(sid);
                                }
                              }),
                      child: Container(
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(
                          color: sel ? pal.accent.withValues(alpha: 0.16) : pal.card,
                          borderRadius: BorderRadius.circular(10),
                        ),
                        child: Row(
                          children: [
                            Icon(
                              sel ? Icons.check_box_rounded : (ok ? Icons.check_box_outline_blank_rounded : Icons.remove),
                              size: 18,
                              color: sel ? pal.ink : AveraTokens.textFaint,
                            ),
                            const SizedBox(width: 8),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    '${it['number'] ?? ''}'.isNotEmpty
                                        ? '${it['number']} · ${it['title'] ?? ''}'
                                        : '${it['title'] ?? ''}',
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontSize: 12.5,
                                      color: ok ? AveraTokens.textPrimary : AveraTokens.textFaint,
                                    ),
                                  ),
                                  Text(
                                    '${it['label'] ?? (ok ? '网盘可转存' : (it['status'] ?? '不可转存'))}',
                                    style: TextStyle(
                                      fontSize: 10.5,
                                      color: ok ? const Color(0xFF9EF0C8) : AveraTokens.textFaint,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                            if (bytes > 0)
                              Text(_fmtSize(bytes), style: const TextStyle(fontSize: 11, color: AveraTokens.textDim)),
                          ],
                        ),
                      ),
                    );
                  },
                ),
              ),
            const SizedBox(height: 12),
            SizedBox(
              width: double.infinity,
              child: FilledButton(
                onPressed: (_selected.isEmpty || _submitting) ? null : _submit,
                child: Text(_submitting
                    ? '正在提交…'
                    : (_selected.isNotEmpty ? '加入本地保存（${_selected.length} 部）' : '请先勾选影片')),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
