import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/glass_kit.dart';

/// 服务端空间占用 & 数据库 180 张表中文明细页（同步 Web 端与鸿蒙 CachePage.ets）：
/// - GET /api/user/storage
/// - POST /api/user/storage/clean
class StorageUsagePage extends StatefulWidget {
  const StorageUsagePage({super.key});

  @override
  State<StorageUsagePage> createState() => _StorageUsagePageState();
}

class _StorageUsagePageState extends State<StorageUsagePage> {
  bool _loading = true;
  String _busyKey = '';
  String _error = '';
  double _totalMb = 0;
  double _freeMb = 0;
  List<Map<String, dynamic>> _kinds = const [];
  Map<String, dynamic> _dbBreakdown = const {};
  bool _showCatalogTables = false;
  bool _showUserTables = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  String _fmtMb(num mb) {
    final v = mb.toDouble();
    if (v >= 1024) return '${(v / 1024).toStringAsFixed(2)} GB';
    if (v >= 10) return '${v.toStringAsFixed(1)} MB';
    return '${v.toStringAsFixed(2)} MB';
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    setState(() {
      _loading = true;
      _error = '';
    });
    try {
      final res = await app.api.getJson('/api/user/storage');
      if (!mounted) return;
      final kinds = ((res['kinds'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      final db = res['db_breakdown'] is Map ? Map<String, dynamic>.from(res['db_breakdown'] as Map) : const <String, dynamic>{};
      setState(() {
        _kinds = kinds;
        _dbBreakdown = db;
        _totalMb = (res['total_mb'] as num?)?.toDouble() ?? 0;
        _freeMb = (res['free_mb'] as num?)?.toDouble() ?? 0;
        _loading = false;
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = '读取服务端空间占用失败，请检查管理员权限与连接';
        });
      }
    }
  }

  Future<void> _cleanKind(Map<String, dynamic> kind) async {
    final rawKey = '${kind['key'] ?? ''}';
    final label = '${kind['label'] ?? rawKey}';
    if (_busyKey.isNotEmpty || rawKey.isEmpty) return;
    final trimAction = '${kind['trim_action'] ?? ''}'.trim();
    final isBackup = rawKey == 'backup' || trimAction.startsWith('backup');
    final isRisky = isBackup || rawKey == 'legacy_backup' || kind['risk'] == 'high';
    final sendKey = isBackup ? (trimAction.isNotEmpty ? trimAction : 'backup_keep3') : rawKey;

    if (isRisky) {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: Text(isBackup ? '清理更早的历史备份' : '确认清理「$label」'),
          content: Text(
            isBackup
                ? '将保留最近 3 份自动备份，仅移除更早的历史备份文件。该操作不可撤销，确定继续？'
                : '清理「$label」属于不可逆操作，可能影响回退能力。确定继续？',
          ),
          actions: [
            TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: const Text('取消')),
            FilledButton(onPressed: () => Navigator.of(ctx).pop(true), child: const Text('确认清理')),
          ],
        ),
      );
      if (confirmed != true || !mounted) return;
    }

    final app = AveraAppScope.of(context);
    setState(() => _busyKey = rawKey);
    try {
      final res = await app.api.postJson('/api/user/storage/clean', body: {'key': sendKey});
      if (!mounted) return;
      final ok = res['ok'] != false;
      final removed = (res['removed'] as num?)?.toInt() ?? 0;
      final failed = (res['failed'] as num?)?.toInt() ?? 0;
      final kept = (res['kept'] as num?)?.toInt();
      if (!ok || (failed > 0 && removed == 0)) {
        final msg = '${res['error'] ?? res['message'] ?? '未能完成清理（失败 $failed 项）'}';
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
      } else {
        final keptPart = kept != null ? '，保留 $kept 份' : '';
        final failPart = failed > 0 ? '，另有 $failed 项失败' : '';
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              removed > 0
                  ? '已清理「$label」$removed 项$keptPart$failPart'
                  : '「$label」暂无可清理项$keptPart',
            ),
          ),
        );
      }
      await _load();
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('清理「$label」失败，请稍后重试')));
      }
    } finally {
      if (mounted) setState(() => _busyKey = '');
    }
  }

  Widget _buildDbSection(String title, Map<String, dynamic>? part, bool expanded, VoidCallback onToggle, AveraPalette pal) {
    if (part == null) return const SizedBox.shrink();
    final totalMb = (part['total_mb'] as num?)?.toDouble() ?? 0;
    final tables = ((part['tables'] as List?) ?? const [])
        .whereType<Map>()
        .map((e) => Map<String, dynamic>.from(e))
        .toList();
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        children: [
          ListTile(
            title: Text(title, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary)),
            subtitle: Text('占用前 ${tables.length} 张表 · 合计 ${_fmtMb(totalMb)}',
                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
            trailing: Icon(expanded ? Icons.expand_less_rounded : Icons.expand_more_rounded, color: AveraTokens.textDim),
            onTap: onToggle,
          ),
          if (expanded) ...[
            const Divider(height: 1, color: Colors.white10),
            for (final tb in tables)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
                child: Row(
                  children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            '${tb['label'] ?? tb['name'] ?? ''}',
                            style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                          ),
                          if ('${tb['label'] ?? ''}'.isNotEmpty && '${tb['label']}' != '${tb['name']}')
                            Text('${tb['name']}', style: const TextStyle(fontSize: 10.5, color: AveraTokens.textFaint)),
                        ],
                      ),
                    ),
                    Text(
                      '${tb['rows'] ?? 0} 行 · ${_fmtMb((tb['used_mb'] as num?) ?? 0)}',
                      style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                    ),
                  ],
                ),
              ),
            const SizedBox(height: 6),
          ],
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final rawCat = _dbBreakdown['catalog'] ?? _dbBreakdown['catalog_db'];
    final rawUsr = _dbBreakdown['user'] ?? _dbBreakdown['user_db'];
    final catDb = rawCat is Map ? Map<String, dynamic>.from(rawCat) : null;
    final usrDb = rawUsr is Map ? Map<String, dynamic>.from(rawUsr) : null;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(
              title: '空间占用与数据表',
              subtitle: '缓存清理与数据库主要表占用明细',
              trailing: IconButton(
                icon: const Icon(Icons.refresh_rounded, size: 20, color: AveraTokens.textPrimary),
                onPressed: _load,
              ),
            ),
            Expanded(
              child: _loading
                  ? const Center(child: CircularProgressIndicator())
                  : _error.isNotEmpty
                      ? Center(child: Text(_error, style: const TextStyle(color: AveraTokens.textDim)))
                      : ListView(
                          padding: const EdgeInsets.fromLTRB(16, 6, 16, 40),
                          children: [
                            Container(
                              padding: const EdgeInsets.all(14),
                              decoration: BoxDecoration(
                                color: pal.card,
                                borderRadius: BorderRadius.circular(14),
                                border: Border.all(color: AveraTokens.stroke, width: 0.75),
                              ),
                              child: Row(
                                children: [
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment: CrossAxisAlignment.start,
                                      children: [
                                        const Text('服务端总占用', style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                                        const SizedBox(height: 3),
                                        Text(_fmtMb(_totalMb),
                                            style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold, color: pal.ink)),
                                      ],
                                    ),
                                  ),
                                  Column(
                                    crossAxisAlignment: CrossAxisAlignment.end,
                                    children: [
                                      const Text('磁盘剩余空间', style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                                      const SizedBox(height: 3),
                                      Text(_fmtMb(_freeMb),
                                          style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary)),
                                    ],
                                  ),
                                ],
                              ),
                            ),
                            const SizedBox(height: 14),
                            for (final k in _kinds)
                              Container(
                                margin: const EdgeInsets.only(bottom: 10),
                                padding: const EdgeInsets.all(12),
                                decoration: BoxDecoration(
                                  color: pal.card,
                                  borderRadius: BorderRadius.circular(14),
                                  border: Border.all(color: AveraTokens.stroke, width: 0.75),
                                ),
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Row(
                                      children: [
                                        Expanded(
                                          child: Text(
                                            '${k['label'] ?? k['key'] ?? ''}',
                                            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                                          ),
                                        ),
                                        Text(
                                          _fmtMb((k['used_mb'] as num?) ?? 0),
                                          style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.bold, color: pal.ink),
                                        ),
                                      ],
                                    ),
                                    if ('${k['desc'] ?? ''}'.isNotEmpty) ...[
                                      const SizedBox(height: 4),
                                      Text('${k['desc']}', style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
                                    ],
                                    if (k['cleanable'] == true) ...[
                                      const SizedBox(height: 8),
                                      OutlinedButton.icon(
                                        icon: const Icon(Icons.cleaning_services_outlined, size: 15),
                                        label: Text(
                                          _busyKey == '${k['key']}'
                                              ? '清理中…'
                                              : ('${k['key']}' == 'backup' ? '仅保留最近 3 份' : '安全清理'),
                                        ),
                                        onPressed: _busyKey.isNotEmpty
                                            ? null
                                            : () => _cleanKind(k),
                                      ),
                                    ],
                                  ],
                                ),
                              ),
                            if (catDb != null || usrDb != null) ...[
                              const SizedBox(height: 8),
                              const Text('数据库明细（按空间排序）',
                                  style: TextStyle(fontSize: 13, fontWeight: FontWeight.bold, color: AveraTokens.textDim)),
                              const SizedBox(height: 8),
                              _buildDbSection('片库主数据库 (catalog.db)', catDb, _showCatalogTables,
                                  () => setState(() => _showCatalogTables = !_showCatalogTables), pal),
                              _buildDbSection('用户与任务数据库 (user.db)', usrDb, _showUserTables,
                                  () => setState(() => _showUserTables = !_showUserTables), pal),
                            ],
                          ],
                        ),
            ),
          ],
        ),
      ),
    );
  }
}
