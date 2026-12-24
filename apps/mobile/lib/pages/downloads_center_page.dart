import 'package:flutter/material.dart';
import '../core/app_state.dart';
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
  List<Map<String, dynamic>> _tasks = const [];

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
      final res = await app.api.getJson('/api/v1/downloads', query: {'tab': _tab});
      if (!mounted) return;
      final raw = (res['items'] as List?) ?? (res['tasks'] as List?) ?? const [];
      setState(() {
        _tasks = raw.whereType<Map>().map((e) => Map<String, dynamic>.from(e)).toList();
        _loading = false;
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _tasks = const [];
          _loading = false;
        });
      }
    }
  }

  Future<void> _runTaskAction(Map<String, dynamic> t, String action, String okMsg) async {
    final id = '${t['id'] ?? ''}';
    if (id.isEmpty || _busyId.isNotEmpty) return;
    final app = AveraAppScope.of(context);
    setState(() => _busyId = id);
    try {
      final rev = ((t['revision'] as num?)?.toInt() ?? 1).clamp(1, 1 << 50);
      await app.api.postJson('/api/v1/downloads/tasks/${Uri.encodeComponent(id)}',
          body: {'action': action, 'revision': rev});
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(okMsg)));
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

  Future<void> _runBatch(String action, String okMsg) async {
    if (_batchBusy) return;
    final app = AveraAppScope.of(context);
    setState(() => _batchBusy = true);
    try {
      await app.api.postJson('/api/v1/downloads/review-batch', body: {'action': action});
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(okMsg)));
      }
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('批量操作失败，请检查备用下载服务')));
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
                    onPressed: _batchBusy ? null : () => _runBatch('recheck_all', '已触发待核对任务全部重查'),
                  ),
                  ActionChip(
                    label: const Text('失败转备用', style: TextStyle(fontSize: 11.5, color: Color(0xFFE6BC7B))),
                    onPressed: _batchBusy ? null : () => _runBatch('move_to_backup', '已批量转入备用下载服务'),
                  ),
                  ActionChip(
                    label: const Text('批量确认入库', style: TextStyle(fontSize: 11.5, color: Color(0xFF9EF0C8))),
                    onPressed: _batchBusy ? null : () => _runBatch('confirm_arrivals', '已批量确认到位任务'),
                  ),
                  ActionChip(
                    label: const Text('清理失败', style: TextStyle(fontSize: 11.5, color: Color(0xFFFF8FA0))),
                    onPressed: _batchBusy ? null : () => _runBatch('dismiss_failed', '已清理失败记录'),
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
                          final numStr = '${t['number'] ?? ''}';
                          final title = numStr.isNotEmpty ? '$numStr · ${t['title'] ?? ''}' : '${t['title'] ?? t['id']}';
                          final err = '${t['error_text'] ?? ''}';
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
                                if (_tab != 'completed') ...[
                                  const SizedBox(height: 8),
                                  Row(
                                    children: [
                                      TextButton(
                                        onPressed: () => _runTaskAction(t, 'check', '已重新核对状态'),
                                        child: const Text('核对', style: TextStyle(fontSize: 12)),
                                      ),
                                      TextButton(
                                        onPressed: () => _runTaskAction(t, 'move_to_backup', '已转入备用下载服务'),
                                        child: const Text('转备用',
                                            style: TextStyle(fontSize: 12, color: Color(0xFFE6BC7B))),
                                      ),
                                      TextButton(
                                        onPressed: () => _runTaskAction(t, 'dismiss', '已移出列表'),
                                        child: const Text('移除',
                                            style: TextStyle(fontSize: 12, color: Color(0xFFFF8FA0))),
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
