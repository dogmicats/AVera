import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'download_services.dart';
import 'local_copies.dart';

AveraPalette _centerPaletteOf(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<AveraThemeScope>()?.notifier?.palette ??
    AveraTokens.paletteOf(AveraTokens.defaultThemeKey);

const _pageSize = 24;
const _tabs = {'active': '队列', 'review': '待核实', 'completed': '已入库', 'all': '全部'};
const _actions = {'prioritize': '优先', 'pause': '暂停', 'resume': '继续', 'check': '核对原单', 'normalize': '恢复顺序', 'cancel': '取消'};
const _states = {
  'queued': '排队中', 'waiting_login': '等待服务端登录', 'waiting_destination': '等待保存配置',
  'waiting_quota': '等待额度', 'waiting_space': '等待空间', 'waiting_resource': '等待资源',
  'sending': '正在提交', 'submitted': '已提交', 'running': '云端下载中', 'downloaded': '云端完成待入库',
  'needs_review': '待核实', 'failed': '未完成', 'completed': '已入库', 'cancelled': '已取消',
};
const _emptyCopy = {'active': '暂无队列任务', 'review': '暂无待核实任务', 'completed': '暂无已入库记录', 'all': '下载队列为空'};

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
  bool _dispatchEnabled = true, _canDownload = true, _loading = false, _restricted = false, _hasSelection = false;
  String _editionNotice = '';
  List<_Task> _items = const [];
  List<DownloadProviderInfo> _providers = const [];
  Map<String, int> _counts = const {};
  final Set<String> _busy = <String>{};
  _Err? _err;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final authed = app.isLoggedIn && app.api.hasAuth;
    final key = '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${app.canDownload}|$authed';
    if (key == _sessionKey) return;
    _sessionKey = key; _seq++; _tab = 'active'; _offset = 0; _total = 0;
    _dispatchEnabled = true; _restricted = false; _hasSelection = false; _editionNotice = ''; _canDownload = true; _items = const []; _providers = const []; _counts = const {}; _busy.clear();
    _err = authed ? null : _Err.unauth; _loading = authed;
    if (authed) _load(fromLifecycle: true);
  }

  Future<void> _load({bool silent = false, bool fromLifecycle = false}) async {
    final app = AveraAppScope.of(context);
    final session = _sessionKey;
    final seq = ++_seq;
    if (!app.isLoggedIn || !app.api.hasAuth) {
      if (!fromLifecycle && mounted) setState(() { _items = const []; _providers = const []; _counts = const {}; _total = 0; _restricted = false; _hasSelection = false; _editionNotice = ''; _loading = false; _err = _Err.unauth; });
      return;
    }
    if (!fromLifecycle && !silent && mounted) setState(() { _loading = true; _err = null; });
    try {
      final data = await app.api.getJson('/api/v1/downloads', query: {'tab': _tab, 'offset': _offset.toString(), 'limit': '$_pageSize'});
      if (!mounted || seq != _seq || session != _sessionKey) return;
      final rawItems = data['items'];
      if (rawItems is! List) { setState(() { _items = const []; _providers = const []; _loading = false; _err = _Err.unsupported; }); return; }
      final parsed = rawItems.whereType<Map>().map((e) => _Task.fromJson(Map<String, dynamic>.from(e))).where((t) => t.id.isNotEmpty).toList(growable: false);
      final counts = <String, int>{};
      if (data['counts'] is Map) {
        for (final e in (data['counts'] as Map).entries) { if (e.value is num) counts[e.key.toString()] = (e.value as num).toInt(); }
      }
      final total = data['total'] is num ? (data['total'] as num).toInt() : parsed.length;
      if (parsed.isEmpty && _offset > 0 && total > 0 && _offset >= total) { _offset = ((total - 1) ~/ _pageSize) * _pageSize; await _load(silent: true); return; }
      final restricted = data['restricted'] == true;
      final selection = restricted ? DownloadSelectionPolicy.fromJson(data['selection']) : null;
      final providers = parseDownloadProviders(data['providers']);
      setState(() {
        _items = parsed; _providers = providers; _counts = counts; _total = total;
        _dispatchEnabled = data['dispatch_enabled'] is bool ? data['dispatch_enabled'] as bool : true;
        _restricted = restricted;
        _hasSelection = selection != null && selection.hasAvailableRule;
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
      final err = _classify(e);
      setState(() {
        if (err == _Err.unauth || err == _Err.forbidden) {
          _items = const []; _providers = const []; _counts = const {}; _total = 0;
          _restricted = false; _hasSelection = false; _editionNotice = '';
        }
        _loading = false; _err = err;
      });
    }
  }

  Future<void> _act(_Task task, String action) async {
    final session = _sessionKey;
    if (session == null || _busy.contains(task.id)) return;
    setState(() => _busy.add(task.id));
    try {
      if (action == 'cancel') {
        final pal = _centerPaletteOf(context);
        final ok = await showDialog<bool>(context: context, builder: (ctx) => AlertDialog(
          backgroundColor: pal.bgRaised,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AveraTokens.rCard),
            side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
          ),
          title: const Text('确认取消任务？'), content: const Text('只撤回这条尚未提交的任务，不删除任何文件。'),
          actions: [
            TextButton(style: TextButton.styleFrom(foregroundColor: AveraTokens.textDim), onPressed: () => Navigator.of(ctx).pop(false), child: const Text('暂不')),
            FilledButton(style: FilledButton.styleFrom(backgroundColor: AveraTokens.danger, foregroundColor: AveraTokens.textPrimary),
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

  Future<void> _openServices() async {
    final session = _sessionKey;
    if (session == null || !_canDownload || _providers.isEmpty) return;
    var changed = false;
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => DownloadServicesPage(
          initialProviders: _providers,
          onChanged: (updated) {
            changed = true;
            if (!mounted || session != _sessionKey) return;
            if (updated != null) {
              final idx = _providers.indexWhere((p) => p.id == updated.id);
              if (idx >= 0) {
                final next = List<DownloadProviderInfo>.from(_providers);
                next[idx] = updated;
                setState(() => _providers = next);
              }
            }
          },
        ),
      ),
    );
    if (changed && mounted && session == _sessionKey) {
      await _load(silent: true);
    }
  }

  String _bannerText() {
    if (!_canDownload) return '当前账号仅可查看队列状态';
    if (_restricted) {
      if (_hasSelection) {
        return _editionNotice.isNotEmpty
            ? '普通派发已关闭，仅支持版本更新或订阅池逐条确认。'
            : (_providers.isNotEmpty
                ? '普通派发已关闭，可在订阅池逐条确认并在下方管理服务。'
                : '普通派发已关闭，仅支持在订阅池按规则逐条确认。');
      }
      return _editionNotice.isNotEmpty
          ? _editionNotice
          : (_providers.isNotEmpty
              ? '普通派发已关闭，可在下方管理下载服务与目录。'
              : '普通派发已关闭，当前仅可查看与管理队列。');
    }
    return _editionNotice.isNotEmpty ? _editionNotice : '自动派发已关闭，新任务仅排队。';
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = _centerPaletteOf(context);
    final screenW = MediaQuery.sizeOf(context).width;
    final textScale = MediaQuery.textScalerOf(context).scale(1.0);
    final compactLocalAction = screenW < 340 || textScale >= 1.25 || (screenW / textScale.clamp(1.0, 2.5)) < 320;
    final hideTabs = _err == _Err.unauth || _err == _Err.forbidden || _err == _Err.unsupported;
    final showBanner = _err == null && ((!_canDownload && _items.isNotEmpty) || (_canDownload && (_restricted || !_dispatchEnabled || _editionNotice.isNotEmpty)));
    final localTheme = Theme.of(context).copyWith(
      scaffoldBackgroundColor: AveraTokens.bgRoot,
      dividerColor: AveraTokens.stroke,
      colorScheme: Theme.of(context).colorScheme.copyWith(
        primary: pal.accent,
        onPrimary: pal.onAccent,
        surface: pal.card,
        onSurface: AveraTokens.textPrimary,
        outline: AveraTokens.strokeHi,
        outlineVariant: AveraTokens.stroke,
      ),
    );
    return Theme(
      data: localTheme,
      child: Scaffold(
        backgroundColor: AveraTokens.bgRoot,
        appBar: AppBar(
          backgroundColor: AveraTokens.bgRoot,
          surfaceTintColor: Colors.transparent,
          titleSpacing: compactLocalAction ? 4 : null,
          title: const Text('下载中心', maxLines: 1, overflow: TextOverflow.ellipsis),
          actions: [
            if (app.isLoggedIn && app.isAdmin)
              compactLocalAction
                  ? IconButton(
                      tooltip: '本地保存',
                      color: pal.ink,
                      onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const LocalCopiesPage())),
                      icon: const Icon(Icons.storage_rounded),
                    )
                  : TextButton(
                      style: TextButton.styleFrom(foregroundColor: pal.ink),
                      onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const LocalCopiesPage())),
                      child: const Text('本地保存'),
                    ),
            IconButton(tooltip: '刷新', color: AveraTokens.textDim, onPressed: _loading ? null : () => _load(), icon: const Icon(Icons.refresh)),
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
                  showCheckmark: false,
                  label: Text(c != null && c > 0 ? '${e.value} $c' : e.value),
                  selected: sel,
                  backgroundColor: pal.card,
                  selectedColor: pal.soft,
                  side: BorderSide(color: sel ? pal.ink.withValues(alpha: 0.4) : AveraTokens.stroke, width: 0.75),
                  labelStyle: TextStyle(color: sel ? pal.ink : AveraTokens.textDim, fontWeight: sel ? FontWeight.w600 : FontWeight.w500),
                  onSelected: (_) { if (_tab == e.key && _err == null) return; setState(() { _tab = e.key; _offset = 0; }); _load(); },
                ));
              }).toList(growable: false)),
            ),
          ),
          if (showBanner) Container(
            width: double.infinity, margin: const EdgeInsets.fromLTRB(12, 0, 12, 8), padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AveraTokens.stroke, width: 0.75),
            ),
            child: Row(children: [
              const Icon(Icons.info_outline, size: 15, color: AveraTokens.textDim), const SizedBox(width: 8),
              Expanded(child: Text(_bannerText(),
                  maxLines: 3, overflow: TextOverflow.ellipsis, style: const TextStyle(color: AveraTokens.textDim, fontSize: 12))),
            ]),
          ),
          if (_err == null && _canDownload && _providers.isNotEmpty) _servicesEntry(pal),
          if (_loading && _items.isNotEmpty)
            LinearProgressIndicator(minHeight: 2, backgroundColor: pal.cardHi, valueColor: AlwaysStoppedAnimation<Color>(pal.accent)),
          Expanded(child: RefreshIndicator(color: pal.accent, onRefresh: () => _load(silent: true), child: _body(pal))),
          if (_err == null && (_total > _pageSize || _offset > 0)) _pager(pal),
        ]),
      ),
    );
  }

  Widget _servicesEntry(AveraPalette pal) {
    final attention = _providers.where((p) => p.needsAttention).length;
    final needLogin = _providers.any((p) => p.isWaitingLogin);
    final needDest = _providers.any((p) => p.isWaitingDestination);
    final badge = attention > 0 ? '待处理 $attention' : '${_providers.length} 项就绪';
    final subtitle = needLogin
        ? '查看服务状态、完成授权或选目录'
        : (needDest ? '选择保存目录后，等候任务可继续' : '查看服务状态、授权与保存目录');
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
      child: InkWell(
        onTap: _openServices,
        borderRadius: BorderRadius.circular(12),
        child: Container(
          width: double.infinity,
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(
              color: attention > 0 ? AveraTokens.gold.withValues(alpha: 0.35) : AveraTokens.stroke,
              width: 0.75,
            ),
          ),
          child: Row(
            children: [
              Icon(
                Icons.cloud_outlined,
                size: 18,
                color: attention > 0 ? AveraTokens.gold : pal.ink,
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        const Text(
                          '下载服务',
                          style: TextStyle(
                            color: AveraTokens.textPrimary,
                            fontSize: 14,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        _pill(
                          badge,
                          attention > 0 ? AveraTokens.gold.withValues(alpha: 0.14) : pal.cardHi,
                          attention > 0 ? AveraTokens.gold : AveraTokens.textDim,
                          border: attention > 0 ? AveraTokens.gold.withValues(alpha: 0.34) : AveraTokens.stroke,
                        ),
                      ],
                    ),
                    const SizedBox(height: 3),
                    Text(
                      subtitle,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(color: AveraTokens.textDim, fontSize: 12),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 6),
              const Icon(Icons.chevron_right, size: 18, color: AveraTokens.textDim),
            ],
          ),
        ),
      ),
    );
  }

  Widget _body(AveraPalette pal) {
    if (_loading && _items.isEmpty) return Center(child: CircularProgressIndicator(color: pal.accent));
    if (_err != null) return _notice(pal, _errCopy[_err]![0], _errCopy[_err]![1], canRetry: _err != _Err.unauth);
    if (_items.isEmpty) {
      if (!_canDownload) return _notice(pal, '暂无使用权限', '当前账号未开通服务器下载管理', canRetry: false);
      return _notice(pal, _emptyCopy[_tab] ?? '下载队列为空', '与本机离线分开，仅显示服务端队列');
    }
    return ListView.separated(
      physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.fromLTRB(12, 4, 12, 16),
      itemCount: _items.length, separatorBuilder: (_, __) => const SizedBox(height: 8), itemBuilder: (_, i) => _card(pal, _items[i]),
    );
  }

  Widget _notice(AveraPalette pal, String title, String hint, {bool canRetry = true}) => ListView(
        physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.fromLTRB(24, 96, 24, 24),
        children: [
          Text(title, textAlign: TextAlign.center, style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 16, fontWeight: FontWeight.w600)),
          const SizedBox(height: 6), Text(hint, textAlign: TextAlign.center, style: const TextStyle(color: AveraTokens.textDim, fontSize: 13)),
          if (canRetry) ...[
            const SizedBox(height: 14),
            Center(
              child: OutlinedButton(
                style: OutlinedButton.styleFrom(
                  backgroundColor: pal.cardHi,
                  foregroundColor: AveraTokens.textPrimary,
                  side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                ),
                onPressed: _loading ? null : () => _load(),
                child: const Text('刷新'),
              ),
            ),
          ],
        ],
      );

  Widget _card(AveraPalette pal, _Task task) {
    final busy = _busy.contains(task.id), progress = _progressOf(task);
    return Container(
      width: double.infinity, padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(task.title, maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 14.5, fontWeight: FontWeight.w600)),
        const SizedBox(height: 8),
        Wrap(spacing: 6, runSpacing: 6, children: [
          _statePill(pal, task.state),
          if (task.paused) _pill('已暂停', pal.cardHi, AveraTokens.textDim, border: AveraTokens.stroke),
          if (task.frozen) _pill('已冻结', AveraTokens.gold.withValues(alpha: 0.14), AveraTokens.gold, border: AveraTokens.gold.withValues(alpha: 0.34)),
        ]),
        if (task.reason.isNotEmpty && !task.frozen && task.state.startsWith('waiting_'))
          Padding(padding: const EdgeInsets.only(top: 6), child: Text(task.reason, style: const TextStyle(color: AveraTokens.textDim, fontSize: 12))),
        if (progress != null) ...[
          const SizedBox(height: 10),
          Row(children: [
            Expanded(
              child: ClipRRect(
                borderRadius: BorderRadius.circular(4),
                child: LinearProgressIndicator(
                  value: progress,
                  minHeight: 5,
                  backgroundColor: pal.cardHi,
                  valueColor: AlwaysStoppedAnimation<Color>(pal.accent),
                ),
              ),
            ),
            const SizedBox(width: 8),
            Text('${(progress * 100).round()}%', style: const TextStyle(color: AveraTokens.textDim, fontSize: 12)),
          ]),
        ],
        if (task.actions.isNotEmpty) ...[
          const SizedBox(height: 10),
          Wrap(spacing: 8, runSpacing: 6, children: task.actions.map((a) {
            final cancel = a == 'cancel';
            return OutlinedButton(
              style: OutlinedButton.styleFrom(
                visualDensity: VisualDensity.compact,
                backgroundColor: cancel ? AveraTokens.danger.withValues(alpha: 0.08) : pal.cardHi,
                foregroundColor: cancel ? AveraTokens.danger : AveraTokens.textPrimary,
                side: BorderSide(
                  color: cancel ? AveraTokens.danger.withValues(alpha: 0.4) : AveraTokens.strokeHi,
                  width: 0.75,
                ),
              ),
              onPressed: busy ? null : () => _act(task, a), child: Text(_actions[a]!),
            );
          }).toList(growable: false)),
        ],
      ]),
    );
  }

  Widget _statePill(AveraPalette pal, String s) {
    final label = _states[s] ?? '处理中';
    if (s == 'completed') return _pill(label, pal.soft, pal.ink, border: pal.ink.withValues(alpha: 0.3));
    if (s == 'downloaded') return _pill(label, pal.cardHi, pal.accent2, border: AveraTokens.strokeHi);
    if (s == 'submitted' || s == 'running' || s == 'sending') return _pill(label, pal.soft, pal.ink, border: pal.ink.withValues(alpha: 0.28));
    if (s.startsWith('waiting_')) return _pill(label, AveraTokens.gold.withValues(alpha: 0.14), AveraTokens.gold, border: AveraTokens.gold.withValues(alpha: 0.34));
    if (s == 'needs_review' || s == 'failed') return _pill(label, AveraTokens.danger.withValues(alpha: 0.14), AveraTokens.danger, border: AveraTokens.danger.withValues(alpha: 0.34));
    return _pill(label, pal.cardHi, s == 'cancelled' ? AveraTokens.textFaint : AveraTokens.textDim, border: AveraTokens.stroke);
  }

  Widget _pill(String text, Color bg, Color fg, {Color? border}) => Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(6), border: border == null ? null : Border.all(color: border, width: 0.75)),
      child: Text(text, maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(color: fg, fontSize: 12, fontWeight: FontWeight.w500)));

  Widget _pager(AveraPalette pal) {
    final pages = ((_total + _pageSize - 1) ~/ _pageSize).clamp(1, 999999), page = (_offset ~/ _pageSize) + 1;
    final btnStyle = OutlinedButton.styleFrom(
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );
    return SafeArea(top: false, child: Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: const BoxDecoration(border: Border(top: BorderSide(color: AveraTokens.stroke, width: 0.75))),
      child: Row(children: [
        OutlinedButton(style: btnStyle, onPressed: _offset > 0 && !_loading ? () => _go((_offset - _pageSize).clamp(0, _total)) : null, child: const Text('上一页')),
        Expanded(child: Text('$page / $pages 页', textAlign: TextAlign.center, maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(color: AveraTokens.textDim, fontSize: 13))),
        OutlinedButton(style: btnStyle, onPressed: _offset + _pageSize < _total && !_loading ? () => _go(_offset + _pageSize) : null, child: const Text('下一页')),
      ]),
    ));
  }
}
