import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'batch_destination.dart';
import 'download_arrivals.dart';
import 'download_connect.dart';
import 'download_services.dart';
import 'local_copies.dart';
import 'one_order_folder.dart';
import 'retarget_tasks.dart';
import 'stored_links.dart';

final _kCenterRawUriRe = RegExp(r'(https?|magnet|ed2k):', caseSensitive: false);

String _safeCenterText(String raw) {
  final s = raw.trim();
  if (s.isEmpty || _kCenterRawUriRe.hasMatch(s)) return '';
  return s;
}

AveraPalette _centerPaletteOf(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<AveraThemeScope>()?.notifier?.palette ??
    AveraTokens.paletteOf(AveraTokens.defaultThemeKey);

const _pageSize = 24;
const _tabs = {'active': '队列', 'review': '待核实', 'completed': '已入库', 'all': '全部'};
const _actions = {'prioritize': '优先', 'pause': '暂停', 'resume': '继续', 'check': '核对原单', 'normalize': '恢复顺序', 'cancel': '取消'};
const _states = {
  'queued': '排队中', 'waiting_login': '等待服务端登录', 'waiting_destination': '等待保存配置',
  'waiting_quota': '等待额度', 'waiting_space': '等待空间', 'waiting_resource': '等待资源',
  'sending': '正在提交', 'submitted': '已提交', 'running': '云端下载中', 'downloaded': '云端完成',
  'needs_review': '待核实', 'failed': '未完成', 'completed': '已入库', 'cancelled': '已取消',
};
const _emptyCopy = {'active': '暂无云端下载任务', 'review': '暂无待核实任务', 'completed': '暂无已入库记录', 'all': '云端下载队列为空'};

enum _Err { unauth, forbidden, unsupported, offline, failed }

const _errCopy = {
  _Err.unauth: ['尚未登录服务器', '请先登录后查看服务器下载队列'], _Err.forbidden: ['暂无查看权限', '当前账号无法访问服务器下载中心'],
  _Err.unsupported: ['当前服务端暂不支持', '升级服务端后即可与手机同步查看队列'], _Err.offline: ['暂未连接到服务器', '请检查网络或服务状态后重试'],
  _Err.failed: ['暂时无法获取队列', '请稍后下拉或点击刷新重试'],
};

class _Task {
  const _Task(
    this.id,
    this.title,
    this.provider,
    this.state,
    this.reason,
    this.matchState,
    this.matchLibrary,
    this.checkHint,
    this.paused,
    this.frozen,
    this.progress,
    this.revision,
    this.actions,
    this.intent,
    this.number,
    this.matchedSourceId,
    this.canChooseFolder,
    this.canRetarget,
    this.canRecover,
    this.retargetReason,
    this.canPairArrival,
  );
  final String id, title, provider, state, reason, matchState, matchLibrary, checkHint, number, retargetReason;
  final int? matchedSourceId;
  final bool paused, frozen, canChooseFolder, canRetarget, canRecover, canPairArrival;
  final double? progress;
  final int revision;
  final List<String> actions;
  final DownloadIntentInfo? intent;

  static const Set<String> _kBlockedRetargetStates = {
    'sending',
    'submitted',
    'running',
    'downloaded',
    'completed',
    'cancelled',
    'needs_review',
  };

  bool get isRetargetable =>
      canRetarget && !frozen && !_kBlockedRetargetStates.contains(state);

  bool get isRecoverable =>
      state == 'needs_review' && canRecover && !frozen;

  factory _Task.fromJson(Map<String, dynamic> m) {
    final t = (m['title'] ?? '').toString().trim(), p = m['progress'], r = m['revision'], a = m['actions'];
    final intent = DownloadIntentInfo.fromJson(m['intent']);
    return _Task(
      (m['task_id'] ?? '').toString(),
      t.isEmpty ? (m['canonical_key'] ?? '未命名任务').toString() : t,
      '${m['provider'] ?? ''}'.trim(),
      (m['state'] ?? '').toString(),
      _safeCenterText('${m['reason'] ?? ''}'),
      '${m['match_state'] ?? ''}'.trim().toLowerCase(),
      _safeCenterText('${m['match_library'] ?? ''}'),
      _safeCenterText('${m['check_hint'] ?? ''}'),
      m['paused'] == true,
      m['migration_hold'] == true,
      p is num ? p.toDouble() : null,
      r is num ? r.toInt() : 0,
      a is List ? a.map((e) => e.toString()).where(_actions.containsKey).toList(growable: false) : const <String>[],
      intent,
      _safeCenterText('${m['canonical_key'] ?? ''}'),
      m['matched_item_id'] is int && m['matched_source_id'] is int ? m['matched_source_id'] as int : null,
      m['can_choose_folder'] == true,
      m['can_retarget'] == true,
      m['can_recover'] == true,
      _safeCenterText('${m['retarget_reason'] ?? ''}'),
      m['can_pair_arrival'] == true,
    );
  }
}

class DownloadCenterPage extends StatefulWidget {
  const DownloadCenterPage({super.key});
  @override
  State<DownloadCenterPage> createState() => _DownloadCenterPageState();
}

class _DownloadCenterPageState extends State<DownloadCenterPage>
    with WidgetsBindingObserver {
  String? _sessionKey;
  int _seq = 0, _offset = 0, _total = 0, _savedCount = 0;
  String _tab = 'active';
  bool _dispatchEnabled = true,
      _canDownload = true,
      _loading = false,
      _restricted = false,
      _hasSelection = false,
      _linkShelf = false,
      _intentPreview = false,
      _completedView = false,
      _editionDelayed = false,
      _retargetEnabled = false,
      _selectMode = false,
      _retargetSheetOpen = false,
      _appResumed = true;
  String _editionNotice = '';
  List<_Task> _items = const [];
  List<DownloadProviderInfo> _providers = const [];
  List<RetargetProviderOption> _retargetProviders = const [];
  List<BatchChoiceInfo> _batchChoices = const [];
  List<DownloadInstallableReceiver> _installable = const [];
  String? _enablingReceiverId;
  Map<String, int> _counts = const {};
  Map<String, String> _routes = const {};
  DownloadSelectionPolicy? _selection;
  final Set<String> _busy = <String>{};
  final Set<String> _selectedRetargetIds = <String>{};
  _Err? _err;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    if (!resumed) {
      if (mounted) {
        setState(() {
          _appResumed = false;
          _selectMode = false;
          _selectedRetargetIds.clear();
        });
      } else {
        _appResumed = false;
        _selectMode = false;
        _selectedRetargetIds.clear();
      }
    } else if (!_appResumed) {
      if (mounted) {
        setState(() => _appResumed = true);
      } else {
        _appResumed = true;
      }
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _seq++;
    super.dispose();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final authed = app.isLoggedIn && app.api.hasAuth;
    final key = '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${app.canDownload}|$authed';
    if (key == _sessionKey) return;
    _sessionKey = key; _seq++; _tab = 'active'; _offset = 0; _total = 0; _savedCount = 0;
    _dispatchEnabled = true; _restricted = false; _hasSelection = false; _linkShelf = false; _intentPreview = false; _completedView = false; _editionDelayed = false;
    _retargetEnabled = false; _selectMode = false; _selectedRetargetIds.clear();
    _editionNotice = ''; _canDownload = true; _items = const []; _providers = const []; _retargetProviders = const []; _batchChoices = const []; _installable = const []; _enablingReceiverId = null; _counts = const {};
    _routes = const {}; _selection = null; _busy.clear();
    _err = authed ? null : _Err.unauth; _loading = authed;
    if (authed) _load(fromLifecycle: true);
  }

  Future<void> _load({bool silent = false, bool fromLifecycle = false}) async {
    final app = AveraAppScope.of(context);
    final session = _sessionKey;
    final seq = ++_seq;
    if (!app.isLoggedIn || !app.api.hasAuth) {
      if (!fromLifecycle && mounted) {
        setState(() {
          _items = const []; _providers = const []; _retargetProviders = const []; _batchChoices = const []; _installable = const []; _enablingReceiverId = null; _counts = const {}; _routes = const {};
          _selection = null; _total = 0; _savedCount = 0; _restricted = false; _hasSelection = false;
          _retargetEnabled = false; _selectMode = false; _selectedRetargetIds.clear();
          _linkShelf = false; _intentPreview = false; _completedView = false; _editionDelayed = false; _editionNotice = ''; _loading = false; _err = _Err.unauth;
        });
      }
      return;
    }
    if (!fromLifecycle && !silent && mounted) setState(() { _loading = true; _err = null; });
    try {
      final data = await app.api.getJson('/api/v1/downloads', query: {'tab': _tab, 'offset': _offset.toString(), 'limit': '$_pageSize'});
      if (!mounted || seq != _seq || session != _sessionKey) return;
      final rawItems = data['items'];
      if (rawItems is! List) {
        setState(() {
          _items = const []; _providers = const []; _retargetProviders = const []; _batchChoices = const []; _installable = const []; _enablingReceiverId = null; _routes = const {}; _selection = null;
          _retargetEnabled = false; _selectMode = false; _selectedRetargetIds.clear();
          _savedCount = 0; _linkShelf = false; _intentPreview = false; _completedView = false; _editionDelayed = false; _loading = false; _err = _Err.unsupported;
        });
        return;
      }
      final parsed = rawItems.whereType<Map>().map((e) => _Task.fromJson(Map<String, dynamic>.from(e))).where((t) => t.id.isNotEmpty).toList(growable: false);
      final counts = <String, int>{};
      if (data['counts'] is Map) {
        for (final e in (data['counts'] as Map).entries) { if (e.value is num) counts[e.key.toString()] = (e.value as num).toInt(); }
      }
      final routes = <String, String>{};
      if (data['routes'] is Map) {
        for (final e in (data['routes'] as Map).entries) {
          final k = e.key.toString().trim();
          final v = (e.value ?? '').toString().trim();
          if (k.isNotEmpty && v.isNotEmpty) routes[k] = v;
        }
      }
      final total = data['total'] is num ? (data['total'] as num).toInt() : parsed.length;
      if (parsed.isEmpty && _offset > 0 && total > 0 && _offset >= total) { _offset = ((total - 1) ~/ _pageSize) * _pageSize; await _load(silent: true); return; }
      final restricted = data['restricted'] == true;
      final selection = restricted ? DownloadSelectionPolicy.fromJson(data['selection']) : null;
      final providers = parseDownloadProviders(data['providers']);
      final providerById = <String, DownloadProviderInfo>{
        for (final p in providers) p.id: p,
      };
      final rawRetargetProviders = parseRetargetProviders(data['providers']);
      final retargetProviders = rawRetargetProviders
          .map((rp) {
            final match = providerById[rp.id];
            if (match == null) return rp;
            return RetargetProviderOption(
              id: rp.id,
              name: match.displayName.isNotEmpty ? match.displayName : rp.name,
              state: rp.state.isNotEmpty
                  ? rp.state
                  : (match.isWaitingLogin
                      ? 'waiting_login'
                      : (match.isWaitingDestination ? 'waiting_destination' : 'ready')),
              reason: rp.reason,
              quotaLeft: rp.quotaLeft,
              quotaTotal: rp.quotaTotal,
              needsLogin: rp.needsLogin || match.isWaitingLogin,
            );
          })
          .toList(growable: false);
      final retargetEnabled = data['retarget'] == true;
      final batchChoices = parseBatchChoices(data['batch_choices']);
      final installable = parseInstallableReceivers(data['installable']);
      final linkShelf = data['link_shelf'] == true;
      final intentPreview = data['intent_preview'] == true;
      final completedView = data['completed_view'] == true;
      final rawSaved = data['saved_count'];
      final savedCount = rawSaved is num && rawSaved > 0 ? rawSaved.toInt() : 0;
      final retargetableIds = parsed.where((t) => t.isRetargetable).map((t) => t.id).toSet();
      setState(() {
        _items = parsed; _providers = providers; _retargetProviders = retargetProviders; _batchChoices = batchChoices; _installable = installable; _counts = counts; _routes = routes; _total = total;
        _dispatchEnabled = data['dispatch_enabled'] is bool ? data['dispatch_enabled'] as bool : true;
        _restricted = restricted;
        _selection = selection;
        _hasSelection = selection != null && selection.hasAvailableRule;
        _retargetEnabled = retargetEnabled;
        if (!retargetEnabled) {
          _selectMode = false;
          _selectedRetargetIds.clear();
        } else {
          _selectedRetargetIds.removeWhere((id) => !retargetableIds.contains(id));
          if (retargetableIds.isEmpty) _selectMode = false;
        }
        _linkShelf = linkShelf;
        _intentPreview = intentPreview;
        _completedView = completedView;
        _savedCount = savedCount;
        final upgrades = data['edition_dispatch'];
        final delayed = upgrades is List && upgrades.whereType<Map>().any((e) => e['delayed'] == true);
        _editionDelayed = delayed;
        _editionNotice = upgrades is List && upgrades.isNotEmpty
            ? (delayed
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
          _items = const []; _providers = const []; _retargetProviders = const []; _batchChoices = const []; _installable = const []; _enablingReceiverId = null; _counts = const {}; _routes = const {};
          _selection = null; _total = 0; _savedCount = 0; _restricted = false; _hasSelection = false;
          _retargetEnabled = false; _selectMode = false; _selectedRetargetIds.clear();
          _linkShelf = false; _intentPreview = false; _completedView = false; _editionDelayed = false; _editionNotice = '';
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
      final res = await app.api.postJson('/api/v1/downloads/tasks/${Uri.encodeComponent(task.id)}', body: <String, dynamic>{'action': action, 'revision': task.revision});
      if (!mounted || session != _sessionKey) return;
      if (action == 'check') {
        final taskObj = res['task'] is Map ? res['task'] as Map : res;
        final hint = _safeCenterText('${taskObj['check_hint'] ?? res['check_hint'] ?? ''}');
        final reason = _safeCenterText('${taskObj['reason'] ?? res['reason'] ?? ''}');
        final state = '${taskObj['state'] ?? res['state'] ?? ''}'.trim().toLowerCase();
        if (hint.isNotEmpty) {
          _toast(hint);
        } else if (state == 'completed') {
          _toast('已确认入库');
        } else if (reason.isNotEmpty) {
          _toast(reason);
        } else {
          _toast('已核对原单，未重新发送');
        }
      }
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

  String _providerNameOf(String providerId) {
    final clean = providerId.trim();
    if (clean.isEmpty) return '';
    for (final p in _providers) {
      if (p.id == clean) return p.displayName;
    }
    return clean;
  }

  Future<void> _chooseTaskFolder(_Task task) async {
    final session = _sessionKey;
    if (!task.canChooseFolder || task.provider.isEmpty || session == null || _busy.contains(task.id)) {
      return;
    }
    final serviceName = _safeCenterText(task.intent?.service ?? '').isNotEmpty
        ? _safeCenterText(task.intent!.service)
        : _providerNameOf(task.provider);
    final picked = await showOneOrderFolderPickerSheet(
      context,
      providerId: task.provider,
      providerName: serviceName,
      title: '只为这笔选文件夹',
      subtitle: task.title,
      confirmButtonLabel: '下一步确认',
      requireSecondConfirm: true,
      secondConfirmTitle: '确认更改这一笔的文件夹',
      secondConfirmNote: '仅修改这一笔任务的保存文件夹，不会改动默认目录或直接提交；已暂停状态与服务授权、额度限制均保持不变。',
    );
    if (picked == null || !mounted || session != _sessionKey || _busy.contains(task.id)) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth) {
      _toast('请先登录服务器');
      return;
    }
    setState(() => _busy.add(task.id));
    try {
      await app.api.chooseDownloadTaskFolder(
        taskId: task.id,
        revision: task.revision,
        folderId: picked.id,
      );
      if (!mounted || session != _sessionKey) return;
      _toast('已更新这一笔任务的保存文件夹');
      await _load(silent: true);
    } catch (e) {
      if (!mounted || session != _sessionKey) return;
      final conflict = e is ApiException && e.statusCode == 409;
      final k = _classify(e);
      _toast(conflict
          ? '任务状态已变化，正在刷新核实'
          : (k == _Err.unauth
              ? '登录状态已失效，请重新登录'
              : (k == _Err.offline ? '网络暂不可用，正在刷新核实' : '未确认修改结果，正在刷新核实')));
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

  void _toggleRetargetSelect(_Task task) {
    if (!_retargetEnabled || !_canDownload || !task.isRetargetable) {
      if (task.retargetReason.isNotEmpty) _toast(task.retargetReason);
      return;
    }
    setState(() {
      if (_selectedRetargetIds.contains(task.id)) {
        _selectedRetargetIds.remove(task.id);
      } else if (_selectedRetargetIds.length >= 50) {
        _toast('单次最多选择 50 笔任务');
      } else {
        _selectedRetargetIds.add(task.id);
      }
    });
  }

  Future<void> _openRetargetForTasks(
    List<_Task> rawTasks, {
    bool fromMultiSelect = false,
  }) async {
    final session = _sessionKey;
    if (!_retargetEnabled ||
        !_canDownload ||
        session == null ||
        _retargetSheetOpen) {
      return;
    }
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn ||
        !app.api.hasAuth ||
        app.role.trim().toLowerCase() == 'demo') {
      return;
    }
    final dedup = <String>{};
    final inputs = <RetargetTaskInput>[];
    for (final t in rawTasks) {
      if (!t.isRetargetable || !dedup.add(t.id)) continue;
      final svc = _safeCenterText(t.intent?.service ?? '').isNotEmpty
          ? _safeCenterText(t.intent!.service)
          : _providerNameOf(t.provider);
      final folder = _safeCenterText(t.intent?.folder ?? '').isNotEmpty
          ? _safeCenterText(t.intent!.folder)
          : _safeCenterText(t.intent?.destinationLabel ?? '');
      inputs.add(
        RetargetTaskInput(
          taskId: t.id,
          revision: t.revision,
          title: t.title,
          provider: t.provider,
          service: svc,
          folder: folder,
          state: t.state,
          paused: t.paused,
        ),
      );
      if (inputs.length >= 50) break;
    }
    if (inputs.isEmpty) return;

    _retargetSheetOpen = true;
    RetargetSheetOutcome? outcome;
    try {
      outcome = await showRetargetTasksSheet(
        context,
        tasks: inputs,
        providers: _retargetProviders,
        sessionKey: session,
      );
    } finally {
      _retargetSheetOpen = false;
    }
    if (!mounted || session != _sessionKey || outcome == null) return;
    if (outcome.message.isNotEmpty) _toast(outcome.message);
    if (outcome.refreshNeeded) {
      if (fromMultiSelect) {
        setState(() {
          if (outcome!.failedTaskIds.isNotEmpty) {
            _selectedRetargetIds
              ..clear()
              ..addAll(outcome.failedTaskIds);
          } else if (outcome.changedCount > 0) {
            _selectedRetargetIds.clear();
            _selectMode = false;
          }
        });
      }
      await _load(silent: true);
    }
  }

  Future<void> _openRecoverForTask(_Task task) async {
    final session = _sessionKey;
    if (!_canDownload ||
        !_appResumed ||
        session == null ||
        _retargetSheetOpen ||
        _busy.contains(task.id) ||
        !task.isRecoverable) {
      return;
    }
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn ||
        !app.api.hasAuth ||
        app.role.trim().toLowerCase() == 'demo') {
      return;
    }
    final svc = _safeCenterText(task.intent?.service ?? '').isNotEmpty
        ? _safeCenterText(task.intent!.service)
        : _providerNameOf(task.provider);
    final folder = _safeCenterText(task.intent?.folder ?? '').isNotEmpty
        ? _safeCenterText(task.intent!.folder)
        : _safeCenterText(task.intent?.destinationLabel ?? '');
    final input = RetargetTaskInput(
      taskId: task.id,
      revision: task.revision,
      title: task.title,
      provider: task.provider,
      service: svc,
      folder: folder,
      state: task.state,
      paused: task.paused,
    );
    _retargetSheetOpen = true;
    RetargetSheetOutcome? outcome;
    try {
      outcome = await showRetargetTasksSheet(
        context,
        tasks: [input],
        providers: _retargetProviders,
        sessionKey: session,
        recover: true,
      );
    } finally {
      _retargetSheetOpen = false;
    }
    if (!mounted || session != _sessionKey || outcome == null) return;
    if (outcome.message.isNotEmpty) _toast(outcome.message);
    if (outcome.refreshNeeded) {
      await _load(silent: true);
    }
  }

  void _go(int next) {
    if (!_loading && next >= 0 && next != _offset) {
      setState(() {
        _offset = next;
        _selectMode = false;
        _selectedRetargetIds.clear();
      });
      _load();
    }
  }

  DownloadChoices _buildCurrentChoices() => DownloadChoices(
        routes: _routes,
        services: _providers
            .map((p) => DownloadServiceChoice(id: p.id, name: p.displayName))
            .toList(growable: false),
        dispatchEnabled: _dispatchEnabled,
        restricted: _restricted,
        selection: _selection,
        linkShelf: _linkShelf,
        intentPreview: _intentPreview,
      );

  Future<void> _openLocalCopies() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth || !app.isAdmin) return;
    await Navigator.of(context).push(
      MaterialPageRoute<void>(builder: (_) => const LocalCopiesPage()),
    );
  }

  Future<void> _openCompletedArrivals() async {
    final session = _sessionKey;
    if (session == null || !_completedView) return;
    await Navigator.of(context).push(
      MaterialPageRoute<void>(builder: (_) => const CompletedArrivalsPage()),
    );
    if (mounted && session == _sessionKey) {
      await _load(silent: true);
    }
  }

  Future<void> _openStoredLinks({bool openPaste = false}) async {
    final session = _sessionKey;
    if (session == null || !_canDownload || !_linkShelf) return;
    var changed = false;
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => StoredLinksPage(
          initialChoices: _buildCurrentChoices(),
          openPasteOnStart: openPaste,
          onChanged: () => changed = true,
        ),
      ),
    );
    if (changed && mounted && session == _sessionKey) {
      await _load(silent: true);
    }
  }

  void _goPickResources() {
    if (Navigator.of(context).canPop()) {
      Navigator.of(context).pop();
      return;
    }
    _toast('可在「发现」订阅池挑选并保存链接');
  }

  Future<void> _showConnectToolGuide(AveraPalette pal) async {
    final app = AveraAppScope.of(context);
    if (_providers.isNotEmpty || (app.isAdmin && _installable.isNotEmpty)) {
      await _openServices();
      return;
    }
    final session = _sessionKey;
    final goSave = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: pal.bgRaised,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AveraTokens.rCard),
          side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
        ),
        title: const Text('连接云下载服务'),
        content: const SingleChildScrollView(
          child: Text(
            '当前未附网盘下载器。如需接入云端自动下载，可向可信开发者取得兼容插件，交由管理员从 MCP 安装；配置完成后会显示在「下载服务」中。\n\n脚本属于高级自建方式，日常可先在「链接收藏」保存并随时复制链接。',
            style: TextStyle(fontSize: 13, height: 1.45, color: AveraTokens.textDim),
          ),
        ),
        actions: [
          TextButton(
            style: TextButton.styleFrom(foregroundColor: AveraTokens.textDim),
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('知道了'),
          ),
          if (_linkShelf)
            FilledButton(
              style: FilledButton.styleFrom(backgroundColor: pal.accent, foregroundColor: pal.onAccent),
              onPressed: () => Navigator.of(ctx).pop(true),
              child: const Text('先收集链接'),
            ),
        ],
      ),
    );
    if (goSave == true && mounted && session == _sessionKey) {
      await _openStoredLinks(openPaste: true);
    }
  }

  Future<void> _enableReceiver(DownloadInstallableReceiver receiver) async {
    final app = AveraAppScope.of(context);
    final session = _sessionKey;
    if (session == null ||
        !app.isLoggedIn ||
        !app.api.hasAuth ||
        !app.isAdmin ||
        _enablingReceiverId != null) {
      return;
    }
    try {
      final outcome = await confirmAndEnableReceiver(
        context: context,
        receiver: receiver,
        beforeSend: () {
          if (!mounted || session != _sessionKey || _enablingReceiverId != null) return false;
          setState(() => _enablingReceiverId = receiver.id);
          return true;
        },
      );
      if (!mounted || session != _sessionKey) return;
      if (outcome.enabled) {
        _toast('已启用「${receiver.displayName}」，请进入下载服务连接账号并选择目录');
        await _load(silent: true);
      } else if (outcome.error != null) {
        _toast(outcome.error!);
      }
    } finally {
      if (mounted && session == _sessionKey) {
        setState(() => _enablingReceiverId = null);
      }
    }
  }

  Future<void> _openServices() async {
    final app = AveraAppScope.of(context);
    final session = _sessionKey;
    final canOpen =
        _providers.isNotEmpty || (app.isAdmin && _installable.isNotEmpty);
    if (session == null || !_canDownload || !canOpen) return;
    var changed = false;
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => DownloadServicesPage(
          initialProviders: _providers,
          initialInstallable: app.isAdmin ? _installable : const [],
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
    if (_editionDelayed) return _editionNotice;
    if (_restricted) return '普通派发已关闭，当前仅可查看与管理队列。';
    return '自动派发已关闭，新任务仅排队。';
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = _centerPaletteOf(context);
    final screenW = MediaQuery.sizeOf(context).width;
    final textScale = MediaQuery.textScalerOf(context).scale(1.0);
    final compactLocalAction = screenW < 340 || textScale >= 1.25 || (screenW / textScale.clamp(1.0, 2.5)) < 320;
    final hideTabs = _err == _Err.unauth || _err == _Err.forbidden || _err == _Err.unsupported;
    final showBanner = _err == null &&
        ((!_canDownload && _items.isNotEmpty) ||
            (_canDownload &&
                (_editionDelayed ||
                    (!_restricted && !_dispatchEnabled) ||
                    (_restricted && _providers.isEmpty && _batchChoices.isEmpty && !_hasSelection))));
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
            if (app.isLoggedIn && app.isAdmin && (hideTabs || !_linkShelf))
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
          if (!hideTabs) _areaBar(pal, app),
          if (!hideTabs) SizedBox(
            width: double.infinity,
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal, padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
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
                  onSelected: (_) {
                    if (_tab == e.key && _err == null) return;
                    setState(() {
                      _tab = e.key;
                      _offset = 0;
                      _selectMode = false;
                      _selectedRetargetIds.clear();
                    });
                    _load();
                  },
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
          if (_err == null && _canDownload && _providers.isEmpty && _items.isNotEmpty) _noServiceEntry(pal, app),
          if (_err == null && _canDownload && _batchChoices.isNotEmpty && _sessionKey != null)
            BatchDestinationSection(
              choices: _batchChoices,
              sessionKey: _sessionKey!,
              disabled: _loading,
              onChanged: () => _load(silent: true),
            ),
          if (_err == null && _canDownload && _retargetEnabled && _items.any((t) => t.isRetargetable))
            _retargetBar(pal),
          if (_loading && _items.isNotEmpty)
            LinearProgressIndicator(minHeight: 2, backgroundColor: pal.cardHi, valueColor: AlwaysStoppedAnimation<Color>(pal.accent)),
          Expanded(child: RefreshIndicator(color: pal.accent, onRefresh: () => _load(silent: true), child: _body(pal, app))),
          if (_err == null && (_total > _pageSize || _offset > 0)) _pager(pal),
        ]),
      ),
    );
  }

  Widget _retargetBar(AveraPalette pal) {
    final eligible = _items.where((t) => t.isRetargetable).toList(growable: false);
    final secBtn = OutlinedButton.styleFrom(
      visualDensity: VisualDensity.compact,
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );
    if (!_selectMode) {
      return Padding(
        padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
        child: Align(
          alignment: Alignment.centerLeft,
          child: OutlinedButton.icon(
            style: secBtn,
            onPressed: _loading
                ? null
                : () => setState(() {
                      _selectMode = true;
                      _selectedRetargetIds.clear();
                    }),
            icon: const Icon(Icons.checklist_rounded, size: 16),
            label: const Text('多选更换网盘或目录'),
          ),
        ),
      );
    }
    final pickedTasks = eligible
        .where((t) => _selectedRetargetIds.contains(t.id))
        .toList(growable: false);
    final maxCap = eligible.length > 50 ? 50 : eligible.length;
    final allPicked = maxCap > 0 && _selectedRetargetIds.length >= maxCap;
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.fromLTRB(12, 0, 12, 8),
      padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 8),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: pal.ink.withValues(alpha: 0.35), width: 0.75),
      ),
      child: Wrap(
        spacing: 8,
        runSpacing: 6,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(
            '已选 ${_selectedRetargetIds.length} 笔（本页最多 50）',
            style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
          ),
          OutlinedButton(
            style: secBtn,
            onPressed: _loading
                ? null
                : () => setState(() {
                      if (allPicked) {
                        _selectedRetargetIds.clear();
                      } else {
                        _selectedRetargetIds
                          ..clear()
                          ..addAll(eligible.take(50).map((t) => t.id));
                      }
                    }),
            child: Text(allPicked ? '清空勾选' : '全选本页可改 ($maxCap)'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              visualDensity: VisualDensity.compact,
              backgroundColor: pal.accent,
              foregroundColor: pal.onAccent,
              disabledBackgroundColor: pal.cardHi,
              disabledForegroundColor: AveraTokens.textFaint,
            ),
            onPressed: (!_loading && pickedTasks.isNotEmpty)
                ? () => _openRetargetForTasks(pickedTasks, fromMultiSelect: true)
                : null,
            child: const Text('更换网盘或目录'),
          ),
          TextButton(
            style: TextButton.styleFrom(
              visualDensity: VisualDensity.compact,
              foregroundColor: AveraTokens.textDim,
            ),
            onPressed: () => setState(() {
              _selectMode = false;
              _selectedRetargetIds.clear();
            }),
            child: const Text('退出多选'),
          ),
        ],
      ),
    );
  }

  Widget _areaBar(AveraPalette pal, AveraAppState app) {
    final showSaved = _err == null && _canDownload && _linkShelf;
    final showLocal = app.isLoggedIn && app.api.hasAuth && app.isAdmin;
    final showCompleted = _err == null && _completedView;
    Widget chip(String label, {bool active = false, VoidCallback? onTap}) => ChoiceChip(
          showCheckmark: false,
          label: Text(label, maxLines: 1, overflow: TextOverflow.ellipsis),
          selected: active,
          backgroundColor: pal.card,
          selectedColor: pal.soft,
          side: BorderSide(
            color: active ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
            width: 0.75,
          ),
          labelStyle: TextStyle(
            color: active ? pal.ink : AveraTokens.textPrimary,
            fontSize: 12.5,
            fontWeight: active ? FontWeight.w600 : FontWeight.w500,
          ),
          onSelected: onTap == null ? null : (_) => onTap(),
        );

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.fromLTRB(12, 6, 12, 8),
      child: Wrap(
        spacing: 8,
        runSpacing: 6,
        children: [
          if (showSaved)
            chip(_savedCount > 0 ? '链接收藏 $_savedCount' : '链接收藏', onTap: () => _openStoredLinks()),
          chip('云端下载', active: true, onTap: () => _go(0)),
          if (showLocal) chip('保存到本地', onTap: _openLocalCopies),
          if (showCompleted) chip('已完成', onTap: _openCompletedArrivals),
        ],
      ),
    );
  }

  Widget _noServiceEntry(AveraPalette pal, AveraAppState app) {
    final hasInstallable = app.isAdmin && _installable.isNotEmpty;
    return Padding(
        padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
        child: InkWell(
          onTap: () => _showConnectToolGuide(pal),
          borderRadius: BorderRadius.circular(12),
          child: Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: AveraTokens.stroke, width: 0.75),
            ),
            child: Row(
              children: [
                const Icon(Icons.extension_outlined, size: 18, color: AveraTokens.textDim),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const Text(
                        '连接云下载服务',
                        style: TextStyle(
                          color: AveraTokens.textPrimary,
                          fontSize: 14,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      const SizedBox(height: 3),
                      Text(
                        hasInstallable
                            ? '当前有可选接收插件，可进入启用并连接本人账号'
                            : '当前未附网盘下载器，可由管理员通过 MCP 安装兼容插件',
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

  Widget _servicesEntry(AveraPalette pal) {
    final readyCount = _providers.where((p) => !p.needsAttention).length;
    final usedIds = <String>{
      ..._routes.values.where((v) => v.isNotEmpty),
      if (_selection != null)
        for (final r in _selection!.routes.values)
          if (r.provider.isNotEmpty) r.provider,
      for (final t in _items)
        if (t.provider.isNotEmpty && t.state.startsWith('waiting_')) t.provider,
      for (final b in _batchChoices)
        if (b.selected.isNotEmpty) b.selected,
    };
    final activeAttention = _providers
        .where((p) => p.needsAttention && (readyCount == 0 || usedIds.contains(p.id)))
        .toList(growable: false);
    final attention = activeAttention.length;
    final needLogin = activeAttention.any((p) => p.isWaitingLogin);
    final needDest = activeAttention.any((p) => p.isWaitingDestination);
    final badge = attention > 0
        ? '待处理 $attention'
        : (readyCount == _providers.length ? '$readyCount 项就绪' : '已就绪 $readyCount / ${_providers.length}');
    final subtitle = attention > 0
        ? (needLogin ? '已用服务待授权或登录' : (needDest ? '选择保存目录后，等候任务可继续' : '查看服务状态与保存目录'))
        : '管理已连接服务与保存目录';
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

  Widget _body(AveraPalette pal, AveraAppState app) {
    if (_loading && _items.isEmpty) return Center(child: CircularProgressIndicator(color: pal.accent));
    if (_err != null) return _notice(pal, _errCopy[_err]![0], _errCopy[_err]![1], canRetry: _err != _Err.unauth);
    if (_items.isEmpty) {
      if (!_canDownload) return _notice(pal, '暂无使用权限', '当前账号未开通服务器下载管理', canRetry: false);
      if (_providers.isEmpty || _tab == 'active' || _tab == 'all') {
        return _emptyGuide(pal, app);
      }
      return _notice(pal, _emptyCopy[_tab] ?? '云端下载队列为空', '离线到此手机是独立功能，这里仅显示服务端队列');
    }
    return ListView.separated(
      physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.fromLTRB(12, 4, 12, 16),
      itemCount: _items.length, separatorBuilder: (_, __) => const SizedBox(height: 8), itemBuilder: (_, i) => _card(pal, _items[i]),
    );
  }

  Widget _emptyGuide(AveraPalette pal, AveraAppState app) {
    final noService = _providers.isEmpty;
    final isAdmin = app.isLoggedIn && app.api.hasAuth && app.isAdmin;
    final hint = noService
        ? '当前未连接云下载服务。保存到本地指存到运行 AVera 的电脑或 NAS，离线到此手机是独立功能。'
        : '云端队列暂无任务。保存到本地指存到运行 AVera 的电脑或 NAS，离线到此手机是独立功能。';
    final outlineStyle = OutlinedButton.styleFrom(
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );
    return ListView(
      physics: const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(20, 32, 20, 24),
      children: [
        Text(
          _emptyCopy[_tab] ?? '暂无云端下载任务',
          textAlign: TextAlign.center,
          style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 16, fontWeight: FontWeight.w600),
        ),
        const SizedBox(height: 8),
        Text(
          hint,
          textAlign: TextAlign.center,
          style: const TextStyle(color: AveraTokens.textDim, fontSize: 12.5, height: 1.45),
        ),
        const SizedBox(height: 16),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          alignment: WrapAlignment.center,
          children: [
            FilledButton(
              style: FilledButton.styleFrom(backgroundColor: pal.accent, foregroundColor: pal.onAccent),
              onPressed: _linkShelf ? () => _openStoredLinks(openPaste: true) : _goPickResources,
              child: const Text('先收集链接'),
            ),
            if (noService)
              OutlinedButton(
                style: outlineStyle,
                onPressed: () => _showConnectToolGuide(pal),
                child: const Text('连接云下载服务'),
              ),
            if (isAdmin)
              OutlinedButton(
                style: outlineStyle,
                onPressed: _openLocalCopies,
                child: const Text('把已有云盘影片存到本地'),
              ),
            OutlinedButton(
              style: outlineStyle,
              onPressed: _loading ? null : () => _load(),
              child: const Text('刷新'),
            ),
          ],
        ),
        if (noService && isAdmin && _installable.isNotEmpty) ...[
          const SizedBox(height: 20),
          InstallableReceiversSection(
            receivers: _installable,
            busyId: _enablingReceiverId,
            disabled: _loading,
            onEnable: _enableReceiver,
          ),
        ],
      ],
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
    final app = AveraAppScope.of(context);
    final busy = _busy.contains(task.id), progress = _progressOf(task);
    final intent = task.intent;
    final intentPurpose = intent == null ? '' : _safeCenterText(intent.purpose);
    final intentDecision = intent == null ? '' : _safeCenterText(intent.decision);
    final intentService = intent == null ? '' : _safeCenterText(intent.service);
    final resolvedService = intentService.isNotEmpty ? intentService : _providerNameOf(task.provider);
    final intentFolder = intent == null ? '' : _safeCenterText(intent.folder);
    final intentDestLabel = intent == null ? '' : _safeCenterText(intent.destinationLabel);
    final intentExplanation = intent == null ? '' : _safeCenterText(intent.explanation);
    final intentFallback = intent == null ? '' : _safeCenterText(intent.fallback);
    final intentSource = intent == null ? '' : _safeCenterText(intent.source);
    final intentRule = intent == null ? '' : _safeCenterText(intent.rule);
    final intentMarks = intent == null
        ? const <String>[]
        : intent.marks.map(_safeCenterText).where((s) => s.isNotEmpty).toList(growable: false);
    final hasDestinationSummary = resolvedService.isNotEmpty || intent != null;
    final missingFolder = intentFolder.isEmpty && intentDestLabel.isEmpty;
    final destinationLine = formatServiceFolderLine(
      service: resolvedService,
      folder: intentFolder,
      destinationLabel: intentDestLabel,
    );
    final effectiveLibrary = task.matchLibrary;
    final secondaryMeta = <String>[
      if (intentSource.isNotEmpty) '来源：$intentSource',
      if (intentDecision.isNotEmpty) '决定：$intentDecision',
      if (intentPurpose.isNotEmpty && intentPurpose != intentDecision) '用途：$intentPurpose',
      if (effectiveLibrary.isNotEmpty) '片库：$effectiveLibrary',
      if (intentRule.isNotEmpty) '规则：$intentRule',
    ].join(' · ');
    final showReason = task.reason.isNotEmpty &&
        !task.frozen &&
        (task.state.startsWith('waiting_') ||
            task.state == 'downloaded' ||
            task.state == 'needs_review' ||
            task.state == 'failed' ||
            task.matchState.isNotEmpty);
    final canPickFolder = task.canChooseFolder && task.provider.isNotEmpty;
    final canRetarget = _retargetEnabled && _canDownload && task.isRetargetable;
    final canRecover = !_selectMode &&
        _canDownload &&
        task.isRecoverable &&
        _appResumed &&
        TickerMode.of(context) &&
        app.isLoggedIn &&
        app.api.hasAuth &&
        app.role.trim().toLowerCase() != 'demo' &&
        _sessionKey != null;
    final canPairArrival = !_selectMode &&
        task.canPairArrival &&
        task.matchState != 'indexed' &&
        _appResumed &&
        TickerMode.of(context) &&
        app.isLoggedIn &&
        app.api.hasAuth &&
        app.isAdmin &&
        app.role.trim().toLowerCase() != 'demo' &&
        _sessionKey != null;
    final secondaryCheckOnly = task.state == 'downloaded' && task.matchState == 'indexed';
    final selectedForRetarget = _selectMode && canRetarget && _selectedRetargetIds.contains(task.id);
    return Container(
      width: double.infinity, padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: selectedForRetarget ? pal.soft : pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: selectedForRetarget ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (_selectMode)
          InkWell(
            borderRadius: BorderRadius.circular(8),
            onTap: () => _toggleRetargetSelect(task),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Padding(
                  padding: const EdgeInsets.only(top: 1, right: 8),
                  child: Icon(
                    canRetarget
                        ? (selectedForRetarget
                            ? Icons.check_box_rounded
                            : Icons.check_box_outline_blank_rounded)
                        : Icons.indeterminate_check_box_outlined,
                    size: 20,
                    color: canRetarget
                        ? (selectedForRetarget ? pal.ink : AveraTokens.textDim)
                        : AveraTokens.textFaint,
                  ),
                ),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        task.title,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          color: AveraTokens.textPrimary,
                          fontSize: 14.5,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      if (!canRetarget && task.retargetReason.isNotEmpty) ...[
                        const SizedBox(height: 2),
                        Text(
                          task.retargetReason,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(color: AveraTokens.textFaint, fontSize: 11.5),
                        ),
                      ],
                    ],
                  ),
                ),
              ],
            ),
          )
        else
          Text(task.title, maxLines: 2, overflow: TextOverflow.ellipsis, style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 14.5, fontWeight: FontWeight.w600)),
        const SizedBox(height: 8),
        Wrap(spacing: 6, runSpacing: 6, children: [
          _statePill(pal, task.state),
          if (task.matchState == 'mapping')
            _pill('待关联片库', AveraTokens.gold.withValues(alpha: 0.14), AveraTokens.gold, border: AveraTokens.gold.withValues(alpha: 0.34))
          else if (task.matchState == 'indexed' && task.state != 'completed')
            _pill('等片库识别文件', pal.soft, pal.ink, border: pal.ink.withValues(alpha: 0.3)),
          if (task.paused) _pill('已暂停', pal.cardHi, AveraTokens.textDim, border: AveraTokens.stroke),
          if (task.frozen) _pill('已冻结', AveraTokens.gold.withValues(alpha: 0.14), AveraTokens.gold, border: AveraTokens.gold.withValues(alpha: 0.34)),
        ]),
        if (hasDestinationSummary)
          Padding(
            padding: const EdgeInsets.only(top: 7),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(
                  Icons.folder_outlined,
                  size: 15,
                  color: missingFolder ? AveraTokens.gold : pal.ink,
                ),
                const SizedBox(width: 5),
                Expanded(
                  child: Text(
                    destinationLine,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      color: missingFolder ? AveraTokens.gold : AveraTokens.textPrimary,
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
          ),
        if (showReason)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(
              task.reason,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(color: AveraTokens.textDim, fontSize: 12),
            ),
          ),
        if (intentExplanation.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 5),
            child: Text(
              intentExplanation,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(color: AveraTokens.textDim, fontSize: 12, height: 1.35),
            ),
          ),
        if (intentFallback.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(
              intentFallback,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(color: AveraTokens.gold, fontSize: 12, height: 1.35),
            ),
          ),
        if (task.checkHint.isNotEmpty && task.checkHint != task.reason)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(
              task.checkHint,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(color: AveraTokens.textFaint, fontSize: 11.5),
            ),
          ),
        if (secondaryMeta.isNotEmpty || intentMarks.isNotEmpty) ...[
          const SizedBox(height: 6),
          if (secondaryMeta.isNotEmpty)
            Text(
              secondaryMeta,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(color: AveraTokens.textFaint, fontSize: 11.5),
            ),
          if (intentMarks.isNotEmpty) ...[
            if (secondaryMeta.isNotEmpty) const SizedBox(height: 4),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                for (final mark in intentMarks)
                  _pill(mark, pal.cardHi, AveraTokens.textDim, border: AveraTokens.stroke),
              ],
            ),
          ],
        ],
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
        if (task.state == 'completed' && task.matchedSourceId != null)
          ArrivalFileButton(task.number, task.matchedSourceId, '查看文件 / 存到本地'),
        if (canPairArrival)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: TaskArrivalPairBox(
              key: ValueKey('pair-${task.id}'),
              taskId: task.id,
              sessionKey: _sessionKey!,
              disabled: busy || _loading,
              onPaired: () => _load(silent: true),
            ),
          ),
        if (!_selectMode && (task.actions.isNotEmpty || canPickFolder || canRetarget || canRecover)) ...[
          const SizedBox(height: 10),
          Wrap(spacing: 8, runSpacing: 6, children: [
            if (canRetarget)
              OutlinedButton.icon(
                style: OutlinedButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  backgroundColor: pal.soft,
                  foregroundColor: pal.ink,
                  side: BorderSide(color: pal.ink.withValues(alpha: 0.4), width: 0.75),
                ),
                onPressed: busy ? null : () => _openRetargetForTasks([task]),
                icon: const Icon(Icons.swap_horiz_rounded, size: 15),
                label: const Text('更换网盘或目录'),
              ),
            if (canRecover)
              OutlinedButton.icon(
                style: OutlinedButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  backgroundColor: pal.soft,
                  foregroundColor: pal.ink,
                  side: BorderSide(color: pal.ink.withValues(alpha: 0.4), width: 0.75),
                ),
                onPressed: busy ? null : () => _openRecoverForTask(task),
                icon: const Icon(Icons.edit_outlined, size: 15),
                label: const Text('修改任务'),
              ),
            if (canPickFolder)
              OutlinedButton.icon(
                style: OutlinedButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  backgroundColor: pal.soft,
                  foregroundColor: pal.ink,
                  side: BorderSide(color: pal.ink.withValues(alpha: 0.4), width: 0.75),
                ),
                onPressed: busy ? null : () => _chooseTaskFolder(task),
                icon: const Icon(Icons.folder_open_outlined, size: 15),
                label: const Text('只为这笔选文件夹'),
              ),
            for (final a in task.actions)
              if (secondaryCheckOnly && a == 'check')
                TextButton(
                  style: TextButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    foregroundColor: AveraTokens.textDim,
                  ),
                  onPressed: busy ? null : () => _act(task, a),
                  child: Text(_actions[a]!),
                )
              else
                OutlinedButton(
                  style: OutlinedButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    backgroundColor: a == 'cancel' ? AveraTokens.danger.withValues(alpha: 0.08) : pal.cardHi,
                    foregroundColor: a == 'cancel' ? AveraTokens.danger : AveraTokens.textPrimary,
                    side: BorderSide(
                      color: a == 'cancel' ? AveraTokens.danger.withValues(alpha: 0.4) : AveraTokens.strokeHi,
                      width: 0.75,
                    ),
                  ),
                  onPressed: busy ? null : () => _act(task, a),
                  child: Text(_actions[a]!),
                ),
          ]),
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
