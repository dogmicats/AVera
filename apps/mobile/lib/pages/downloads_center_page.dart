import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

/// 移动端下载中心（同步 Web 端下载队列、失败转备用、批量核对）：
/// - GET /api/v1/downloads?tab=active|review|completed
/// - POST /api/v1/downloads/tasks/{id} ({ action: 'move_to_backup'|'check'|'dismiss', revision })
/// - POST /api/v1/downloads/review-batch ({ action: 'recheck_all'|'move_to_backup'|'confirm_arrivals'|'dismiss_failed' })
class DownloadsCenterPage extends StatefulWidget {
  const DownloadsCenterPage({super.key});

  @override
  State<DownloadsCenterPage> createState() => _DownloadsCenterPageState();
}

class _DownloadsCenterPageState extends State<DownloadsCenterPage> {
  String _tab = 'review';
  bool _loading = true;
  bool _batchBusy = false;
  String _busyId = '';
  int _totalCount = 0;
  List<Map<String, dynamic>> _tasks = const [];

  String _taskIdOf(Map<String, dynamic> t) {
    final a = '${t['task_id'] ?? ''}'.trim();
    return a.isNotEmpty ? a : '${t['id'] ?? ''}'.trim();
  }

  String _actionLabel(String act) {
    switch (act) {
      case 'check': return '核对';
      case 'move_to_backup': return '转备用';
      case 'dismiss': return '移除';
      case 'pause': return '暂停';
      case 'resume': return '继续';
      case 'cancel': return '取消';
      case 'prioritize': return '优先';
      case 'confirm_arrival': return '确认入库';
      default: return act;
    }
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    setState(() => _loading = true);
    try {
      final res = await app.api.getJson('/api/v1/downloads', query: {'tab': _tab, 'limit': '60'});
      if (!mounted) return;
      final raw = (res['items'] as List?) ?? (res['tasks'] as List?) ?? const [];
      final list = raw.whereType<Map>().map((e) => Map<String, dynamic>.from(e)).toList();
      final total = (res['total'] as num?)?.toInt() ?? list.length;
      setState(() {
        _tasks = list;
        _totalCount = total > list.length ? total : list.length;
        _loading = false;
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _tasks = const [];
          _totalCount = 0;
          _loading = false;
        });
      }
    }
  }

  Future<void> _runTaskAction(Map<String, dynamic> t, String action) async {
    final id = _taskIdOf(t);
    if (id.isEmpty || _busyId.isNotEmpty || _batchBusy) {
      if (id.isEmpty && mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('该任务缺少有效标识，无法执行操作')));
      }
      return;
    }
    final app = AveraAppScope.of(context);
    setState(() => _busyId = id);
    try {
      final rev = ((t['revision'] as num?)?.toInt() ?? 1).clamp(1, 1 << 50);
      final res = await app.api.postJson('/api/v1/downloads/tasks/${Uri.encodeComponent(id)}',
          body: {'action': action, 'revision': rev});
      if (mounted) {
        final msg = res['ok'] == false
            ? '${res['error'] ?? '操作未生效，请刷新查看最新状态'}'
            : '已执行「${_actionLabel(action)}」';
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
      }
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('操作未生效，请刷新后重试')));
      }
    } finally {
      if (mounted) {
        setState(() => _busyId = '');
        await _load();
      }
    }
  }

  Future<void> _runBatch(String action, String label) async {
    if (_batchBusy || _busyId.isNotEmpty) return;
    if (action == 'dismiss_failed' || action == 'move_to_backup') {
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: Text('确认$label'),
          content: Text('该操作将作用于全部符合条件的待核对记录（当前共 $_totalCount 条），确定继续？'),
          actions: [
            TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: const Text('取消')),
            FilledButton(onPressed: () => Navigator.of(ctx).pop(true), child: const Text('确认执行')),
          ],
        ),
      );
      if (ok != true || !mounted) return;
    }
    final app = AveraAppScope.of(context);
    setState(() => _batchBusy = true);
    try {
      final res = await app.api.postJson('/api/v1/downloads/review-batch', body: {'action': action});
      if (mounted) {
        final count = action == 'move_to_backup'
            ? ((res['moved'] as num?)?.toInt() ?? 0)
            : (action == 'confirm_arrivals'
                ? ((res['confirmed'] as num?)?.toInt() ?? 0)
                : (action == 'dismiss_failed'
                    ? ((res['dismissed'] as num?)?.toInt() ?? 0)
                    : ((res['rechecked'] as num?)?.toInt() ?? 0)));
        final skipped = (res['skipped'] as num?)?.toInt() ?? 0;
        final failed = (res['failed'] as num?)?.toInt() ?? 0;
        final msg = res['ok'] == false
            ? '${res['error'] ?? '$label失败'}'
            : (count == 0
                ? '$label：当前无可处理条目（跳过 $skipped 条）'
                : '$label完成：成功 $count 条${skipped > 0 ? '，跳过 $skipped 条' : ''}${failed > 0 ? '，失败 $failed 条' : ''}');
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
      }
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$label失败，请检查服务连接')));
      }
    } finally {
      if (mounted) {
        setState(() => _batchBusy = false);
        await _load();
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
        title: const Text('下载中心', style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold)),
        actions: [
          IconButton(icon: const Icon(Icons.refresh_rounded, size: 20), onPressed: _load),
        ],
      ),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 6, 14, 8),
            child: Row(
              children: [
                for (final t in const [('active', '进行中'), ('review', '待核对'), ('completed', '已完成')])
                  Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: ChoiceChip(
                      label: Text(t.$2, style: const TextStyle(fontSize: 12.5)),
                      selected: _tab == t.$1,
                      onSelected: (_) {
                        setState(() => _tab = t.$1);
                        _load();
                      },
                    ),
                  ),
              ],
            ),
          ),
          if (_tab == 'review' && _tasks.isNotEmpty)
            Padding(
              padding: const EdgeInsets.fromLTRB(14, 0, 14, 8),
              child: Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  ActionChip(
                    label: const Text('全部重查', style: TextStyle(fontSize: 11.5)),
                    onPressed: _batchBusy ? null : () => _runBatch('recheck_all', '全部重查'),
                  ),
                  ActionChip(
                    label: const Text('失败转备用', style: TextStyle(fontSize: 11.5, color: Color(0xFFE6BC7B))),
                    onPressed: _batchBusy ? null : () => _runBatch('move_to_backup', '失败转备用'),
                  ),
                  ActionChip(
                    label: const Text('批量确认入库', style: TextStyle(fontSize: 11.5, color: Color(0xFF9EF0C8))),
                    onPressed: _batchBusy ? null : () => _runBatch('confirm_arrivals', '批量确认入库'),
                  ),
                  ActionChip(
                    label: const Text('清理全部失败', style: TextStyle(fontSize: 11.5, color: Color(0xFFFF8FA0))),
                    onPressed: _batchBusy ? null : () => _runBatch('dismiss_failed', '清理失败记录'),
                  ),
                ],
              ),
            ),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : _tasks.isEmpty
                    ? Center(
                        child: Text(
                          _tab == 'active'
                              ? '当前没有进行中的下载任务'
                              : (_tab == 'review' ? '当前没有待核对任务' : '暂无已完成记录'),
                          style: const TextStyle(color: AveraTokens.textDim),
                        ),
                      )
                    : ListView.separated(
                        padding: const EdgeInsets.fromLTRB(14, 4, 14, 28),
                        itemCount: _tasks.length,
                        separatorBuilder: (_, __) => const SizedBox(height: 8),
                        itemBuilder: (_, i) {
                          final t = _tasks[i];
                          final code = '${t['canonical_key'] ?? t['number'] ?? ''}'.trim();
                          final rawTitle = '${t['title'] ?? ''}'.trim();
                          final title = code.isNotEmpty
                              ? (rawTitle.isNotEmpty && rawTitle != code ? '$code · $rawTitle' : code)
                              : (rawTitle.isNotEmpty ? rawTitle : _taskIdOf(t));
                          final err = '${t['reason'] ?? t['error_text'] ?? ''}'.trim();
                          final actions = ((t['actions'] as List?) ?? const [])
                              .map((e) => '$e')
                              .where((e) => e.isNotEmpty)
                              .toList();
                          return Container(
                            padding: const EdgeInsets.all(12),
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
                                    Expanded(
                                      child: Text(
                                        title,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(
                                          fontSize: 13,
                                          fontWeight: FontWeight.w600,
                                          color: AveraTokens.textPrimary,
                                        ),
                                      ),
                                    ),
                                    Text(
                                      '${t['status_label'] ?? t['state'] ?? ''}',
                                      style: TextStyle(fontSize: 11, color: pal.ink),
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 4),
                                Text(
                                  '${t['provider_label'] ?? t['provider'] ?? '下载服务'}${err.isNotEmpty ? ' · $err' : ''}',
                                  maxLines: 2,
                                  style: TextStyle(
                                    fontSize: 11.5,
                                    color: err.isNotEmpty ? const Color(0xFFFF8FA0) : AveraTokens.textDim,
                                  ),
                                ),
                                if (_tab != 'completed' && actions.isNotEmpty) ...[
                                  const SizedBox(height: 8),
                                  Wrap(
                                    spacing: 4,
                                    children: [
                                      for (final act in actions)
                                        TextButton(
                                          onPressed: (_busyId.isNotEmpty || _batchBusy)
                                              ? null
                                              : () => _runTaskAction(t, act),
                                          child: Text(
                                            _actionLabel(act),
                                            style: TextStyle(
                                              fontSize: 12,
                                              color: (act == 'dismiss' || act == 'cancel')
                                                  ? const Color(0xFFFF8FA0)
                                                  : (act == 'move_to_backup' ? const Color(0xFFE6BC7B) : null),
                                            ),
                                          ),
                                        ),
                                    ],
                                  ),
                                ],
                              ],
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
