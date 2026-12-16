import 'package:flutter/material.dart';

import '../core/app_state.dart';
import '../theme/avera_tokens.dart';
import 'local_copies.dart';

const _pageSize = 24;
const _tabs = {'active': '进行中', 'review': '待核实', 'completed': '已入库', 'all': '全部'};
const _actions = {'prioritize': '优先', 'pause': '暂停', 'resume': '继续', 'check': '核对原单', 'normalize': '恢复顺序', 'cancel': '取消'};
const _states = {
  'queued': '排队中', 'waiting_login': '等待服务端登录', 'waiting_destination': '等待保存配置',
  'waiting_quota': '等待额度', 'waiting_space': '等待空间', 'waiting_resource': '等待资源',
  'sending': '正在提交', 'submitted': '已提交', 'running': '云端下载中', 'downloaded': '云端完成待入库',
  'needs_review': '待核实', 'failed': '未完成', 'completed': '已入库', 'cancelled': '已取消',
};
const _emptyCopy = {'active': '暂无进行中任务', 'review': '暂无待核实任务', 'completed': '暂无已入库记录', 'all': '服务器下载队列为空'};

enum _Err { unauth, forbidden, unsupported, offline, failed }

const _errCopy = {
  _Err.unauth: ['尚未登录服务器', '请先登录后查看服务器下载队列'], _Err.forbidden: ['暂无查看权限', '当前账号无法访问服务器下载中心'],
  _Err.unsupported: ['当前服务端暂不支持', '升级服务端后即可与手机同步查看队列'], _Err.offline: ['暂未连接到服务器', '请检查网络或服务状态后重试'],
  _Err.failed: ['暂时无法获取队列', '请稍后下拉或点击刷新重试'],
};

class _Task {
  const _Task(this.id, this.title, this.state, this.reason, this.paused, this.frozen, this.progress, this.revision, this.actions);
  final String id, title, state, reason;
  final bool paused, frozen;
  final double? progress;
  final int revision;
  final List<String> actions;
  factory _Task.fromJson(Map<String, dynamic> m) {
    final t = (m['title'] ?? '').toString().trim(), p = m['progress'], r = m['revision'], a = m['actions'];
    return _Task((m['task_id'] ?? '').toString(), t.isEmpty ? (m['canonical_key'] ?? '未命名任务').toString() : t, (m['state'] ?? '').toString(), (m['reason'] ?? '').toString(),
        m['paused'] == true, m['migration_hold'] == true, p is num ? p.toDouble() : null, r is num ? r.toInt() : 0,
        a is List ? a.map((e) => e.toString()).where(_actions.containsKey).toList(growable: false) : const <String>[]);
  }
}

class DownloadCenterPage extends StatefulWidget {
  const DownloadCenterPage({super.key});
  @override
  State<DownloadCenterPage> createState() => _DownloadCenterPageState();
}

class _DownloadCenterPageState extends State<DownloadCenterPage> {
  String? _sessionKey;
  int _seq = 0, _offset = 0, _total = 0;
  String _tab = 'active';
  bool _dispatchEnabled = true, _canDownload = true, _loading = false;
  String _editionNotice = '';
  List<_Task> _items = const [];
  Map<String, int> _counts = const {};
  final Set<String> _busy = <String>{};
  _Err? _err;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final authed = app.isLoggedIn && app.api.hasAuth;
    final key = '${app.api.sessionKey}|${app.username}|${app.role}|$authed';
    if (key == _sessionKey) return;
    _sessionKey = key; _seq++; _tab = 'active'; _offset = 0; _total = 0;
    _dispatchEnabled = true; _editionNotice = ''; _canDownload = true; _items = const []; _counts = const {}; _busy.clear();
    _err = authed ? null : _Err.unauth; _loading = authed;
    if (authed) _load(fromLifecycle: true);
  }

  Future<void> _load({bool silent = false, bool fromLifecycle = false}) async {
    final app = AveraAppScope.of(context);
    final session = _sessionKey;
    final seq = ++_seq;
    if (!app.isLoggedIn || !app.api.hasAuth) {
      if (!fromLifecycle && mounted) setState(() { _items = const []; _counts = const {}; _total = 0; _loading = false; _err = _Err.unauth; });
      return;
    }
    if (!fromLifecycle && !silent && mounted) setState(() { _loading = true; _err = null; });
    try {
      final data = await app.api.getJson('/api/v1/downloads', query: {'tab': _tab, 'offset': _offset.toString(), 'limit': '$_pageSize'});
      if (!mounted || seq != _seq || session != _sessionKey) return;
      final rawItems = data['items'];
      if (rawItems is! List) { setState(() { _items = const []; _loading = false; _err = _Err.unsupported; }); return; }
      final parsed = rawItems.whereType<Map>().map((e) => _Task.fromJson(Map<String, dynamic>.from(e))).where((t) => t.id.isNotEmpty).toList(growable: false);
      final counts = <String, int>{};
      if (data['counts'] is Map) {
        for (final e in (data['counts'] as Map).entries) { if (e.value is num) counts[e.key.toString()] = (e.value as num).toInt(); }
      }
      final total = data['total'] is num ? (data['total'] as num).toInt() : parsed.length;
      if (parsed.isEmpty && _offset > 0 && total > 0 && _offset >= total) { _offset = ((total - 1) ~/ _pageSize) * _pageSize; await _load(silent: true); return; }
      setState(() {
        _items = parsed; _counts = counts; _total = total;
        _dispatchEnabled = data['dispatch_enabled'] is bool ? data['dispatch_enabled'] as bool : true;
        final upgrades = data['edition_dispatch'];
        _editionNotice = upgrades is List && upgrades.isNotEmpty
            ? (upgrades.whereType<Map>().any((e) => e['delayed'] == true)
                ? '版本来源暂时无法核实，已暂停送出，恢复后会自动核对。'
                : '只接收已授权的版本更新，普通任务不派发。')
            : '';
        _canDownload = data['can_download'] is bool ? data['can_download'] as bool : true;
        _loading = false; _err = null;
      });
    } catch (e) {
      if (!mounted || seq != _seq || session != _sessionKey) return;
      setState(() { _loading = false; _err = _classify(e); });
    }
  }

  Future<void> _act(_Task task, String action) async {
    final session = _sessionKey;
    if (session == null || _busy.contains(task.id)) return;
    setState(() => _busy.add(task.id));
    try {
      if (action == 'cancel') {
        final cs = Theme.of(context).colorScheme;
        final ok = await showDialog<bool>(context: context, builder: (ctx) => AlertDialog(
          title: const Text('确认取消任务？'), content: const Text('只撤回这条尚未提交的任务，不删除任何文件。'),
          actions: [
            TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: const Text('暂不')),
            FilledButton(style: FilledButton.styleFrom(backgroundColor: cs.error, foregroundColor: cs.onError),
                onPressed: () => Navigator.of(ctx).pop(true), child: const Text('确认取消')),
          ],
        ));
        if (ok != true || !mounted || session != _sessionKey) return;
      }
      final app = AveraAppScope.of(context);
      if (!app.isLoggedIn || !app.api.hasAuth) { _toast('请先登录服务器'); return; }
      await app.api.postJson('/api/v1/downloads/tasks/${Uri.encodeComponent(task.id)}', body: <String, dynamic>{'action': action, 'revision': task.revision});
      if (!mounted || session != _sessionKey) return;
      await _load(silent: true);
    } catch (e) {
      if (!mounted || session != _sessionKey) return;
      final k = _classify(e);
      _toast(k == _Err.unauth ? '登录状态已失效，请重新登录' : k == _Err.offline ? '网络暂不可用，正在刷新核实' : '操作未确认，正在刷新核实');
      await _load(silent: true);
    } finally {
      if (mounted && session == _sessionKey) setState(() => _busy.remove(task.id));
    }
  }

  void _toast(String msg) { if (mounted) ScaffoldMessenger.of(context)..hideCurrentSnackBar()..showSnackBar(SnackBar(content: Text(msg))); }

  _Err _classify(Object error) {
    if (error is FormatException) return _Err.unsupported;
    final s = error.toString().toLowerCase();
    if (RegExp(r'\b401\b').hasMatch(s) || s.contains('unauthorized')) return _Err.unauth;
    if (RegExp(r'\b403\b').hasMatch(s) || s.contains('forbidden')) return _Err.forbidden;
    if (RegExp(r'\b(404|405|501)\b').hasMatch(s) || s.contains('not found')) return _Err.unsupported;
    if (s.contains('socket') || s.contains('timeout') || s.contains('timed out') || s.contains('connection') ||
        s.contains('network') || s.contains('offline') || s.contains('failed host') || s.contains('handshake')) {
      return _Err.offline;
    }
    return _Err.failed;
  }

  double? _progressOf(_Task t) {
    final p = t.progress;
    if (p == null || p.isNaN || p.isInfinite || p < 0 || t.state == 'completed' || t.state == 'cancelled' || t.state == 'downloaded') return null;
    final v = (p / 100).clamp(0.0, 1.0);
    return (t.state == 'running' || v > 0) ? v : null;
  }

  void _go(int next) { if (!_loading && next >= 0 && next != _offset) { setState(() => _offset = next); _load(); } }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final cs = Theme.of(context).colorScheme;
    final hideTabs = _err == _Err.unauth || _err == _Err.forbidden || _err == _Err.unsupported;
    final showBanner = _err == null && ((!_dispatchEnabled && _canDownload) || (!_canDownload && _items.isNotEmpty));
    return Scaffold(
      appBar: AppBar(
        title: const Text('服务器下载', maxLines: 1, overflow: TextOverflow.ellipsis),
        actions: [
          if (app.isLoggedIn && app.isAdmin)
            TextButton(
              onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const LocalCopiesPage())),
              child: const Text('本地保存'),
            ),
          IconButton(tooltip: '刷新', onPressed: _loading ? null : () => _load(), icon: const Icon(Icons.refresh)),
        ],
      ),
      body: Column(children: [
        if (!hideTabs) SizedBox(
          width: double.infinity,
          child: SingleChildScrollView(
            scrollDirection: Axis.horizontal, padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            child: Row(children: _tabs.entries.map((e) {
              final c = _counts[e.key], sel = _tab == e.key;
              return Padding(padding: const EdgeInsets.only(right: 8), child: ChoiceChip(
                label: Text(c != null && c > 0 ? '${e.value} $c' : e.value), selected: sel, selectedColor: cs.primaryContainer,
                labelStyle: TextStyle(color: sel ? cs.onPrimaryContainer : AveraTokens.textPrimary),
                onSelected: (_) { if (_tab == e.key && _err == null) return; setState(() { _tab = e.key; _offset = 0; }); _load(); },
              ));
            }).toList(growable: false)),
          ),
        ),
        if (showBanner) Container(
          width: double.infinity, margin: const EdgeInsets.fromLTRB(12, 0, 12, 8), padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          decoration: BoxDecoration(color: cs.secondaryContainer, borderRadius: BorderRadius.circular(10)),
          child: Row(children: [
            Icon(Icons.info_outline, size: 16, color: cs.onSecondaryContainer), const SizedBox(width: 8),
            Expanded(child: Text(!_canDownload ? '当前账号仅可查看服务器队列状态' : (_editionNotice.isNotEmpty ? _editionNotice : '自动派发已关闭，新任务只排队。'),
                maxLines: 2, overflow: TextOverflow.ellipsis, style: TextStyle(color: cs.onSecondaryContainer, fontSize: 12))),
          ]),
        ),
        if (_loading && _items.isNotEmpty) const LinearProgressIndicator(minHeight: 2),
        Expanded(child: RefreshIndicator(onRefresh: () => _load(silent: true), child: _body(cs))),
        if (_err == null && (_total > _pageSize || _offset > 0)) _pager(cs),
      ]),
    );
  }

  Widget _body(ColorScheme cs) {
    if (_loading && _items.isEmpty) return const Center(child: CircularProgressIndicator());
    if (_err != null) return _notice(_errCopy[_err]![0], _errCopy[_err]![1], canRetry: _err != _Err.unauth);
    if (_items.isEmpty) {
      if (!_canDownload) return _notice('暂无使用权限', '当前账号未开通服务器下载管理', canRetry: false);
      return _notice(_emptyCopy[_tab] ?? '服务器下载队列为空', '与本机离线缓存分开，仅显示服务端队列');
    }
    return ListView.separated(
      physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.fromLTRB(12, 4, 12, 16),
      itemCount: _items.length, separatorBuilder: (_, __) => const SizedBox(height: 10), itemBuilder: (_, i) => _card(cs, _items[i]),
    );
  }

  Widget _notice(String title, String hint, {bool canRetry = true}) => ListView(
        physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.fromLTRB(24, 96, 24, 24),
        children: [
          Text(title, textAlign: TextAlign.center, style: TextStyle(color: AveraTokens.textPrimary, fontSize: 16, fontWeight: FontWeight.w600)),
          const SizedBox(height: 6), Text(hint, textAlign: TextAlign.center, style: TextStyle(color: AveraTokens.textDim, fontSize: 13)),
          if (canRetry) ...[const SizedBox(height: 14), Center(child: OutlinedButton(onPressed: _loading ? null : () => _load(), child: const Text('刷新')))],
        ],
      );

  Widget _card(ColorScheme cs, _Task task) {
    final busy = _busy.contains(task.id), progress = _progressOf(task);
    return Container(
      width: double.infinity, padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(color: cs.surface, borderRadius: BorderRadius.circular(12), border: Border.all(color: cs.outlineVariant)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(task.title, maxLines: 2, overflow: TextOverflow.ellipsis, style: TextStyle(color: AveraTokens.textPrimary, fontSize: 15, fontWeight: FontWeight.w600)),
        const SizedBox(height: 8),
        Wrap(spacing: 6, runSpacing: 6, children: [
          _statePill(cs, task.state),
          if (task.paused) _pill('已暂停', cs.surface, AveraTokens.textDim, border: cs.outlineVariant),
          if (task.frozen) _pill('已冻结', cs.secondaryContainer, cs.onSecondaryContainer),
        ]),
        if (task.reason.isNotEmpty && !task.frozen && task.state.startsWith('waiting_'))
          Padding(padding: const EdgeInsets.only(top: 6), child: Text(task.reason, style: const TextStyle(color: AveraTokens.textDim, fontSize: 12))),
        if (progress != null) ...[
          const SizedBox(height: 10),
          Row(children: [
            Expanded(child: ClipRRect(borderRadius: BorderRadius.circular(4), child: LinearProgressIndicator(value: progress, minHeight: 5))),
            const SizedBox(width: 8), Text('${(progress * 100).round()}%', style: TextStyle(color: AveraTokens.textDim, fontSize: 12)),
          ]),
        ],
        if (task.actions.isNotEmpty) ...[
          const SizedBox(height: 10),
          Wrap(spacing: 8, runSpacing: 6, children: task.actions.map((a) {
            final cancel = a == 'cancel';
            return OutlinedButton(
              style: OutlinedButton.styleFrom(visualDensity: VisualDensity.compact, foregroundColor: cancel ? cs.error : cs.primary, side: BorderSide(color: cancel ? cs.error : cs.outlineVariant)),
              onPressed: busy ? null : () => _act(task, a), child: Text(_actions[a]!),
            );
          }).toList(growable: false)),
        ],
      ]),
    );
  }

  Widget _statePill(ColorScheme cs, String s) {
    final label = _states[s] ?? '处理中';
    if (s == 'completed') return _pill(label, cs.primaryContainer, cs.onPrimaryContainer);
    if (s == 'downloaded') return _pill(label, cs.tertiaryContainer, cs.onTertiaryContainer);
    if (s == 'submitted' || s == 'running' || s == 'sending') return _pill(label, cs.secondaryContainer, cs.onSecondaryContainer);
    if (s == 'needs_review' || s == 'failed') return _pill(label, cs.errorContainer, cs.onErrorContainer);
    return _pill(label, cs.surface, s == 'cancelled' ? AveraTokens.textFaint : AveraTokens.textDim, border: cs.outlineVariant);
  }

  Widget _pill(String text, Color bg, Color fg, {Color? border}) => Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(6), border: border == null ? null : Border.all(color: border)),
      child: Text(text, maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(color: fg, fontSize: 12, fontWeight: FontWeight.w500)));

  Widget _pager(ColorScheme cs) {
    final pages = ((_total + _pageSize - 1) ~/ _pageSize).clamp(1, 999999), page = (_offset ~/ _pageSize) + 1;
    return SafeArea(top: false, child: Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(border: Border(top: BorderSide(color: cs.outlineVariant))),
      child: Row(children: [
        OutlinedButton(onPressed: _offset > 0 && !_loading ? () => _go((_offset - _pageSize).clamp(0, _total)) : null, child: const Text('上一页')),
        Expanded(child: Text('$page / $pages 页', textAlign: TextAlign.center, maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(color: AveraTokens.textDim, fontSize: 13))),
        OutlinedButton(onPressed: _offset + _pageSize < _total && !_loading ? () => _go(_offset + _pageSize) : null, child: const Text('下一页')),
      ]),
    ));
  }
}
