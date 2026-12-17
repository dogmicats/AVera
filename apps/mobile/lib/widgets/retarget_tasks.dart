import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart' show SchedulerPhase;

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'one_order_folder.dart';

AveraPalette _retargetPaletteOf(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<AveraThemeScope>()?.notifier?.palette ??
    AveraTokens.paletteOf(AveraTokens.defaultThemeKey);

String _retargetSessionKeyOf(AveraAppState app) {
  final authed = app.isLoggedIn && app.api.hasAuth;
  return '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${app.canDownload}|$authed';
}

const Map<String, String> _kRetargetTaskStates = {
  'queued': '排队中',
  'waiting_login': '等待服务端登录',
  'waiting_destination': '等待保存配置',
  'waiting_quota': '等待额度',
  'waiting_space': '等待空间',
  'waiting_resource': '等待资源',
  'sending': '正在提交',
  'submitted': '已提交',
  'running': '云端下载中',
  'downloaded': '云端完成',
  'needs_review': '待核实',
  'failed': '未完成',
  'completed': '已入库',
  'cancelled': '已取消',
};

String _retargetTaskStateLabel(String raw) =>
    _kRetargetTaskStates[raw.trim().toLowerCase()] ?? '处理中';

String _retargetServiceStateLabel(String raw, {bool needsLogin = false}) {
  if (needsLogin) return '未连接账号';
  return switch (raw.trim().toLowerCase()) {
    'ready' => '已连接 · 就绪',
    'waiting_quota' => '额度不足（将等候）',
    'waiting_space' => '空间不足（将等候）',
    'waiting_destination' => '已连接（可浏览选本次目录）',
    'waiting_login' => '未连接账号',
    'unavailable' => '暂不可用',
    _ => '已连接',
  };
}

String _retargetQuotaLabel(int? left, int? total) {
  if (left == null) return '';
  if (total != null && total > 0) return '剩余额度 $left / $total';
  return '剩余额度 $left';
}

class RetargetTaskInput {
  const RetargetTaskInput({
    required this.taskId,
    required this.revision,
    required this.title,
    this.provider = '',
    this.service = '',
    this.folder = '',
    this.state = '',
    this.paused = false,
  });

  final String taskId;
  final int revision;
  final String title;
  final String provider;
  final String service;
  final String folder;
  final String state;
  final bool paused;
}

class RetargetSheetOutcome {
  const RetargetSheetOutcome({
    required this.refreshNeeded,
    required this.changedCount,
    required this.failedTaskIds,
    this.message = '',
  });

  final bool refreshNeeded;
  final int changedCount;
  final List<String> failedTaskIds;
  final String message;
}

enum _RetargetStep { pick, preview, result }

/// Bottom sheet to retarget one or more eligible cloud download tasks to a
/// user-browsed cloud folder (same provider or another connected provider).
Future<RetargetSheetOutcome?> showRetargetTasksSheet(
  BuildContext context, {
  required List<RetargetTaskInput> tasks,
  required List<RetargetProviderOption> providers,
  required String sessionKey,
  bool recover = false,
}) async {
  final dedup = <String>{};
  final cleanTasks = <RetargetTaskInput>[];
  for (final t in tasks) {
    final tid = t.taskId.trim();
    if (tid.isEmpty || !dedup.add(tid)) continue;
    cleanTasks.add(t);
    if (cleanTasks.length >= 50) break;
  }
  if (cleanTasks.isEmpty) return null;
  if (recover &&
      (cleanTasks.length != 1 ||
          cleanTasks.first.state.trim().toLowerCase() != 'needs_review')) {
    return null;
  }
  final app = AveraAppScope.of(context);
  if (!app.isLoggedIn || !app.api.hasAuth || app.role.trim().toLowerCase() == 'demo') {
    return null;
  }
  final pal = _retargetPaletteOf(context);
  return showModalBottomSheet<RetargetSheetOutcome>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: pal.bgRaised,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
    ),
    builder: (_) => _RetargetTasksSheet(
      tasks: List<RetargetTaskInput>.unmodifiable(cleanTasks),
      providers: List<RetargetProviderOption>.unmodifiable(providers),
      expectedSessionKey: sessionKey,
      recover: recover,
    ),
  );
}

class _RetargetTasksSheet extends StatefulWidget {
  const _RetargetTasksSheet({
    required this.tasks,
    required this.providers,
    required this.expectedSessionKey,
    this.recover = false,
  });

  final List<RetargetTaskInput> tasks;
  final List<RetargetProviderOption> providers;
  final String expectedSessionKey;
  final bool recover;

  @override
  State<_RetargetTasksSheet> createState() => _RetargetTasksSheetState();
}

class _RetargetTasksSheetState extends State<_RetargetTasksSheet>
    with WidgetsBindingObserver {
  int _seq = 0;
  _RetargetStep _step = _RetargetStep.pick;
  String _selectedProviderId = '';
  OneOrderFolderChoice? _pickedFolder;
  RetargetPreviewResponse? _preview;
  RetargetConfirmResponse? _confirmResult;
  bool _busy = false;
  bool _confirmUncertain = false;
  bool _failureConfirmed = false;
  String? _inlineErr;
  int _sentCount = 0;
  final Map<String, String> _titlesByTaskId = <String, String>{};

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    for (final t in widget.tasks) {
      _titlesByTaskId[t.taskId] = safeDownloadText(t.title, fallback: '未命名任务');
    }
    final browseable = widget.providers.where((p) => p.canBrowseFolders).toList(growable: false);
    if (browseable.length == 1) {
      _selectedProviderId = browseable.first.id;
    } else if (browseable.isNotEmpty) {
      final taskProviders = widget.tasks
          .map((t) => t.provider.trim())
          .where((id) => id.isNotEmpty)
          .toSet();
      if (taskProviders.length == 1) {
        final shared = taskProviders.first;
        if (browseable.any((p) => p.id == shared)) {
          _selectedProviderId = shared;
        }
      }
    }
  }

  void _removeRouteSafe() {
    if (!mounted) return;
    final route = ModalRoute.of(context);
    if (route == null || !route.isActive) return;
    void remove() {
      if (route.isActive) route.navigator?.removeRoute(route);
    }

    if (WidgetsBinding.instance.schedulerPhase == SchedulerPhase.persistentCallbacks) {
      WidgetsBinding.instance.addPostFrameCallback((_) => remove());
    } else {
      remove();
    }
  }

  void _resetAndClose() {
    _seq++;
    _pickedFolder = null;
    _preview = null;
    _confirmResult = null;
    _failureConfirmed = false;
    _inlineErr = null;
    _removeRouteSafe();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final key = _retargetSessionKeyOf(app);
    final valid = app.isLoggedIn &&
        app.api.hasAuth &&
        app.role.trim().toLowerCase() != 'demo' &&
        key == widget.expectedSessionKey;
    if (!valid) {
      _resetAndClose();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) {
      _resetAndClose();
    }
  }

  @override
  void dispose() {
    _seq++;
    _failureConfirmed = false;
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  bool _sameSession() {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn &&
        app.api.hasAuth &&
        app.role.trim().toLowerCase() != 'demo' &&
        _retargetSessionKeyOf(app) == widget.expectedSessionKey;
  }

  RetargetProviderOption? get _selectedProvider {
    if (_selectedProviderId.isEmpty) return null;
    for (final p in widget.providers) {
      if (p.id == _selectedProviderId) return p;
    }
    return null;
  }

  Future<void> _browseFolder() async {
    final prov = _selectedProvider;
    if (prov == null || !prov.canBrowseFolders || _busy || !_sameSession()) return;
    final seq = ++_seq;
    final picked = await showOneOrderFolderPickerSheet(
      context,
      providerId: prov.id,
      providerName: safeDownloadText(prov.name, fallback: prov.id),
      title: '选择接收网盘文件夹',
      subtitle: '仅用于本次选中的云端任务（非取回本地，不修改默认目录或下一批）。',
      confirmButtonLabel: '选定此文件夹',
      requireSecondConfirm: false,
    );
    if (!mounted || seq != _seq || !_sameSession() || picked == null) return;
    if (picked.id.trim().isEmpty || picked.id.trim() == '0') return;
    setState(() {
      _pickedFolder = picked;
      _preview = null;
      _confirmResult = null;
      _confirmUncertain = false;
      _failureConfirmed = false;
      _inlineErr = null;
    });
  }

  Future<void> _loadPreview() async {
    final prov = _selectedProvider;
    final folder = _pickedFolder;
    if (prov == null ||
        !prov.canBrowseFolders ||
        folder == null ||
        folder.id.trim().isEmpty ||
        folder.id.trim() == '0' ||
        _busy ||
        !_sameSession()) {
      return;
    }
    final seq = ++_seq;
    setState(() {
      _busy = true;
      _inlineErr = null;
      _confirmUncertain = false;
      _failureConfirmed = false;
    });
    try {
      final app = AveraAppScope.of(context);
      final res = await app.api.previewRetargetDownloads(
        provider: prov.id,
        folderId: folder.id,
        items: [
          for (final t in widget.tasks) (taskId: t.taskId, revision: t.revision),
        ],
        recover: widget.recover,
      );
      if (!mounted || seq != _seq || !_sameSession()) return;
      if (widget.recover && !res.recovery) {
        setState(() {
          _preview = null;
          _failureConfirmed = false;
          _busy = false;
          _inlineErr = '当前服务端暂不支持修改待核实任务，请先刷新并核对原单状态。';
        });
        return;
      }
      for (final item in res.items) {
        final clean = safeDownloadText(
          item.title,
          fallback: safeDownloadText(item.canonicalKey),
        );
        if (clean.isNotEmpty) _titlesByTaskId[item.taskId] = clean;
      }
      setState(() {
        _preview = res;
        _step = _RetargetStep.preview;
        _failureConfirmed = false;
        _busy = false;
        _inlineErr = null;
      });
    } catch (e) {
      if (!mounted || seq != _seq || !_sameSession()) return;
      final code = e is ApiException ? e.statusCode : 0;
      setState(() {
        _busy = false;
        _failureConfirmed = false;
        _inlineErr = switch (code) {
          401 => '登录状态已失效，请重新登录。',
          403 => '当前账号无权更改这些任务的目标网盘或目录。',
          404 || 405 || 501 => widget.recover
              ? '当前服务端暂不支持修改待核实任务。'
              : '当前服务端暂不支持更改网盘或目录。',
          409 => '任务或服务状态已变化，请返回刷新原单后再试。',
          _ => widget.recover
              ? '预览超时或暂时无法获取结果，请先刷新核对原单状态后再试。'
              : '暂时无法获取变更预览，请确认网络和服务状态后重试。',
        };
      });
    }
  }

  Future<void> _confirmChange() async {
    final prov = _selectedProvider;
    final folder = _pickedFolder;
    final preview = _preview;
    if (prov == null ||
        folder == null ||
        preview == null ||
        _busy ||
        _confirmUncertain ||
        !_sameSession()) {
      return;
    }
    final submittable = preview.submittableItems;
    if (submittable.isEmpty) return;
    if (widget.recover &&
        (!preview.recovery || !_failureConfirmed || submittable.length != 1)) {
      return;
    }
    final seq = ++_seq;
    setState(() {
      _busy = true;
      _inlineErr = null;
      _sentCount = submittable.length;
    });
    try {
      final app = AveraAppScope.of(context);
      final res = await app.api.confirmRetargetDownloads(
        provider: prov.id,
        folderId: folder.id,
        items: [
          for (final item in submittable)
            (taskId: item.taskId, revision: item.revision, proof: item.proof),
        ],
        recover: widget.recover,
        failureConfirmed: widget.recover && _failureConfirmed,
      );
      if (!mounted || seq != _seq || !_sameSession()) return;
      final allOk = res.changed == preview.items.length && res.changed > 0;
      if (allOk) {
        _failureConfirmed = false;
        Navigator.of(context).pop(
          RetargetSheetOutcome(
            refreshNeeded: true,
            changedCount: res.changed,
            failedTaskIds: const [],
            message: widget.recover
                ? '已保留原回执并重新排队。目录和额度就绪后按原授权继续。'
                : '已更改 ${res.changed} 笔任务的接收网盘或文件夹',
          ),
        );
        return;
      }
      setState(() {
        _confirmResult = RetargetConfirmResponse(
          changed: res.changed,
          items: [
            ...res.items,
            for (final row in preview.items)
              if (!row.canSubmit)
                RetargetConfirmItem(taskId: row.taskId, changed: false, reason: row.reason),
          ],
        );
        _step = _RetargetStep.result;
        _failureConfirmed = false;
        _busy = false;
        _inlineErr = null;
      });
    } catch (e) {
      if (!mounted || seq != _seq || !_sameSession()) return;
      final code = e is ApiException ? e.statusCode : 0;
      setState(() {
        _busy = false;
        _confirmUncertain = true;
        _failureConfirmed = false;
        _inlineErr = switch (code) {
          401 => '登录状态已失效，请重新登录后核对原单状态。',
          403 => '当前账号无权执行此项更改，请刷新核对原单。',
          409 => widget.recover
              ? '任务状态已变化，请先刷新核对原单状态再重新预览。'
              : '部分任务状态已变化，请先刷新核对原单再重新预览。',
          _ => widget.recover
              ? '请求超时或未确认结果，请先刷新队列并核对原单状态，切勿重复提交。'
              : '未确认更改结果（可能网络超时或中断），请先刷新核对原单再重新预览，切勿重复提交。',
        };
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final pal = _retargetPaletteOf(context);
    final maxH = MediaQuery.sizeOf(context).height * 0.88;
    final secBtn = OutlinedButton.styleFrom(
      visualDensity: VisualDensity.compact,
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );
    final primaryBtn = FilledButton.styleFrom(
      backgroundColor: pal.accent,
      foregroundColor: pal.onAccent,
      disabledBackgroundColor: pal.cardHi,
      disabledForegroundColor: AveraTokens.textFaint,
    );

    final titleText = switch (_step) {
      _RetargetStep.pick => widget.recover ? '修改任务去向' : '更换网盘或目录',
      _RetargetStep.preview => widget.recover ? '核对并确认修改任务' : '核对目标并确认更改',
      _RetargetStep.result => widget.recover ? '修改结果核对' : '更改结果核对',
    };

    return ConstrainedBox(
      constraints: BoxConstraints(maxHeight: maxH),
      child: Container(
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
          border: const Border(top: BorderSide(color: AveraTokens.strokeHi, width: 0.75)),
        ),
        child: Padding(
          padding: EdgeInsets.fromLTRB(
            16,
            14,
            16,
            14 + MediaQuery.viewPaddingOf(context).bottom,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          titleText,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 15.5,
                            fontWeight: FontWeight.w700,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          widget.recover
                              ? '保留原回执，为这条待核实任务更换网盘或目录（非取回本地）'
                              : '已选 ${widget.tasks.length} 笔云端任务 · 更改接收链接的网盘文件夹（非取回本地）',
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                        ),
                      ],
                    ),
                  ),
                  IconButton(
                    tooltip: '关闭',
                    color: AveraTokens.textDim,
                    onPressed: _busy ? null : _handleClose,
                    icon: const Icon(Icons.close, size: 20),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Flexible(
                child: SingleChildScrollView(
                  child: switch (_step) {
                    _RetargetStep.pick => _buildPickStep(pal, secBtn),
                    _RetargetStep.preview => _buildPreviewStep(pal),
                    _RetargetStep.result => _buildResultStep(pal),
                  },
                ),
              ),
              if (_inlineErr != null) ...[
                const SizedBox(height: 8),
                Text(
                  _inlineErr!,
                  style: const TextStyle(fontSize: 12, color: AveraTokens.danger, height: 1.4),
                ),
              ],
              const SizedBox(height: 12),
              _buildFooter(secBtn, primaryBtn),
            ],
          ),
        ),
      ),
    );
  }

  void _handleClose() {
    _failureConfirmed = false;
    if (_step == _RetargetStep.result || _confirmUncertain) {
      final res = _confirmResult;
      final failedIds = res == null
          ? const <String>[]
          : res.items.where((e) => !e.changed).map((e) => e.taskId).toList(growable: false);
      Navigator.of(context).pop(
        RetargetSheetOutcome(
          refreshNeeded: true,
          changedCount: res?.changed ?? 0,
          failedTaskIds: failedIds,
          message: _confirmUncertain ? '请核对原任务的最新状态，再决定是否重新选择' : '',
        ),
      );
      return;
    }
    Navigator.of(context).pop();
  }

  Widget _buildPickStep(AveraPalette pal, ButtonStyle secBtn) {
    final prov = _selectedProvider;
    final browseableCount = widget.providers.where((p) => p.canBrowseFolders).length;
    final recoverTask = widget.recover && widget.tasks.isNotEmpty ? widget.tasks.first : null;
    final origLine = recoverTask == null
        ? ''
        : formatServiceFolderLine(
            service: recoverTask.service.isNotEmpty ? recoverTask.service : recoverTask.provider,
            folder: recoverTask.folder,
          );
    final pickedNewLine = prov != null && _pickedFolder != null
        ? formatServiceFolderLine(service: prov.name, folder: _pickedFolder!.path)
        : '';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          width: double.infinity,
          padding: const EdgeInsets.all(10),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: AveraTokens.stroke, width: 0.75),
          ),
          child: Text(
            widget.recover
                ? '可更换为其他有权限网盘，或仅更换当前网盘的接收文件夹。不改动默认目录与下一批，也不会自动提交。'
                : '只更换所选任务在云端的接收位置。默认目录、下一批和本地保存不变。',
            style: const TextStyle(fontSize: 12, color: AveraTokens.textDim, height: 1.4),
          ),
        ),
        if (recoverTask != null) ...[
          const SizedBox(height: 10),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AveraTokens.stroke, width: 0.75),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  _titlesByTaskId[recoverTask.taskId] ?? safeDownloadText(recoverTask.title, fallback: '未命名任务'),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  pickedNewLine.isNotEmpty
                      ? '原 → 新：$origLine → $pickedNewLine'
                      : '原去向：$origLine',
                  maxLines: 3,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 12,
                    color: pickedNewLine.isNotEmpty ? pal.ink : AveraTokens.textDim,
                    fontWeight: pickedNewLine.isNotEmpty ? FontWeight.w500 : FontWeight.w400,
                  ),
                ),
              ],
            ),
          ),
        ],
        const SizedBox(height: 12),
        const Text(
          '1. 选择接收网盘',
          style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
        ),
        const SizedBox(height: 6),
        if (widget.providers.isEmpty || browseableCount == 0)
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AveraTokens.gold.withValues(alpha: 0.36), width: 0.75),
            ),
            child: Text(
              widget.providers.isEmpty
                  ? '当前没有可用的接收网盘服务。'
                  : '当前没有已连接账号的接收网盘，请返回后在「下载服务」中先连接本人账号。',
              style: const TextStyle(fontSize: 12, color: AveraTokens.gold, height: 1.4),
            ),
          ),
        for (final p in widget.providers) ...[
          const SizedBox(height: 6),
          _buildProviderTile(pal, p),
        ],
        const SizedBox(height: 14),
        const Text(
          '2. 浏览并选择目标文件夹',
          style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
        ),
        const SizedBox(height: 6),
        Container(
          width: double.infinity,
          padding: const EdgeInsets.all(11),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(
              color: _pickedFolder != null ? pal.ink.withValues(alpha: 0.42) : AveraTokens.stroke,
              width: 0.75,
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                prov == null
                    ? '请先选择上方已连接的接收网盘'
                    : (_pickedFolder != null
                        ? formatServiceFolderLine(service: prov.name, folder: _pickedFolder!.path)
                        : '尚未选择「${safeDownloadText(prov.name, fallback: prov.id)}」下的具体文件夹'),
                maxLines: 3,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: _pickedFolder != null ? FontWeight.w600 : FontWeight.w400,
                  color: _pickedFolder != null ? AveraTokens.textPrimary : AveraTokens.textDim,
                ),
              ),
              const SizedBox(height: 4),
              const Text(
                '请选择网盘内的子文件夹。',
                style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
              ),
              const SizedBox(height: 8),
              OutlinedButton.icon(
                style: secBtn,
                onPressed: (prov != null && prov.canBrowseFolders && !_busy) ? _browseFolder : null,
                icon: const Icon(Icons.folder_open_outlined, size: 16),
                label: Text(_pickedFolder == null ? '浏览网盘文件夹' : '重新选择文件夹'),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildProviderTile(AveraPalette pal, RetargetProviderOption p) {
    final selected = _selectedProviderId == p.id;
    final enabled = p.canBrowseFolders && !_busy;
    final statusLabel = _retargetServiceStateLabel(p.state, needsLogin: p.needsLogin);
    final quotaLabel = _retargetQuotaLabel(p.quotaLeft, p.quotaTotal);
    final reasonText = safeDownloadText(p.reason);
    final subtitle = <String>[
      statusLabel,
      if (quotaLabel.isNotEmpty) quotaLabel,
      if (p.needsLogin) '请先在「下载服务」连接账号',
      if (!p.needsLogin && reasonText.isNotEmpty) reasonText,
    ].join(' · ');

    return Container(
      decoration: BoxDecoration(
        color: selected ? pal.soft : pal.card,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: selected ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(10),
        onTap: enabled
            ? () {
                if (_selectedProviderId == p.id) return;
                setState(() {
                  _selectedProviderId = p.id;
                  _pickedFolder = null;
                  _preview = null;
                  _confirmResult = null;
                  _confirmUncertain = false;
                  _failureConfirmed = false;
                  _inlineErr = null;
                });
              }
            : null,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Padding(
                padding: const EdgeInsets.only(top: 1),
                child: Icon(
                  selected ? Icons.radio_button_checked : Icons.radio_button_unchecked,
                  size: 18,
                  color: selected
                      ? pal.ink
                      : (p.canBrowseFolders ? AveraTokens.textDim : AveraTokens.textFaint),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      safeDownloadText(p.name, fallback: p.id),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                        color: p.canBrowseFolders ? AveraTokens.textPrimary : AveraTokens.textFaint,
                      ),
                    ),
                    if (subtitle.isNotEmpty) ...[
                      const SizedBox(height: 2),
                      Text(
                        subtitle,
                        maxLines: 3,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 11.5,
                          color: (p.needsLogin || p.state == 'waiting_quota' || p.state == 'waiting_space')
                              ? AveraTokens.gold
                              : AveraTokens.textDim,
                        ),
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

  Widget _buildPreviewStep(AveraPalette pal) {
    final preview = _preview;
    if (preview == null) return const SizedBox.shrink();
    final targetLine = formatServiceFolderLine(
      service: preview.service.isNotEmpty ? preview.service : (_selectedProvider?.name ?? ''),
      folder: preview.folder.isNotEmpty ? preview.folder : (_pickedFolder?.path ?? ''),
    );
    final stateLabel = _retargetServiceStateLabel(preview.state);
    final quotaLabel = _retargetQuotaLabel(preview.quotaLeft, preview.quotaTotal);
    final submittable = preview.submittableItems;
    final ineligibleCount = preview.items.length - submittable.length;
    final warnTarget = preview.state == 'waiting_quota' || preview.state == 'waiting_space';

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          width: double.infinity,
          padding: const EdgeInsets.all(11),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(
              color: warnTarget ? AveraTokens.gold.withValues(alpha: 0.4) : pal.ink.withValues(alpha: 0.35),
              width: 0.75,
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                '目标：$targetLine',
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w600,
                  color: AveraTokens.textPrimary,
                ),
              ),
              const SizedBox(height: 5),
              Wrap(
                spacing: 6,
                runSpacing: 4,
                children: [
                  _badge(
                    stateLabel,
                    warnTarget ? AveraTokens.gold.withValues(alpha: 0.14) : pal.soft,
                    warnTarget ? AveraTokens.gold : pal.ink,
                  ),
                  if (quotaLabel.isNotEmpty)
                    _badge(quotaLabel, pal.cardHi, AveraTokens.textDim),
                  _badge(
                    ineligibleCount > 0
                        ? '可更改 ${submittable.length} 笔 · 跳过 $ineligibleCount 笔'
                        : '将更改 ${submittable.length} 笔',
                    pal.cardHi,
                    AveraTokens.textPrimary,
                  ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: 8),
        if (widget.recover)
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(11),
            decoration: BoxDecoration(
              color: AveraTokens.gold.withValues(alpha: 0.12),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AveraTokens.gold.withValues(alpha: 0.45), width: 0.75),
            ),
            child: const Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Padding(
                  padding: EdgeInsets.only(top: 1),
                  child: Icon(Icons.warning_amber_rounded, size: 17, color: AveraTokens.gold),
                ),
                SizedBox(width: 8),
                Expanded(
                  child: Text(
                    '原网盘可能仍在处理，重复提交会占用额度。若不确定，请先核对状态。',
                    style: TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.gold,
                      height: 1.4,
                    ),
                  ),
                ),
              ],
            ),
          )
        else
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: pal.cardHi,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AveraTokens.stroke, width: 0.75),
            ),
            child: const Text(
              '未暂停且条件已满足的任务可能按原授权继续，额度不足会在所选网盘等待。本次只改这些任务，不改变默认或下一批，任务不会自动换网盘。已暂停任务将保持暂停。',
              style: TextStyle(fontSize: 12, color: AveraTokens.textDim, height: 1.4),
            ),
          ),
        const SizedBox(height: 10),
        for (final item in preview.items) ...[
          _buildPreviewItemCard(pal, item, targetLine),
          const SizedBox(height: 6),
        ],
        if (widget.recover) ...[
          const SizedBox(height: 4),
          Container(
            width: double.infinity,
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(
                color: _failureConfirmed ? pal.ink.withValues(alpha: 0.45) : AveraTokens.strokeHi,
                width: 0.75,
              ),
            ),
            child: InkWell(
              borderRadius: BorderRadius.circular(10),
              onTap: (!_busy && !_confirmUncertain && submittable.isNotEmpty)
                  ? () => setState(() => _failureConfirmed = !_failureConfirmed)
                  : null,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 6),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.center,
                  children: [
                    Checkbox(
                      value: _failureConfirmed,
                      activeColor: pal.accent,
                      checkColor: pal.onAccent,
                      side: const BorderSide(color: AveraTokens.strokeHi, width: 1.2),
                      visualDensity: VisualDensity.compact,
                      onChanged: (!_busy && !_confirmUncertain && submittable.isNotEmpty)
                          ? (v) => setState(() => _failureConfirmed = v == true)
                          : null,
                    ),
                    const SizedBox(width: 4),
                    Expanded(
                      child: Text(
                        '我已在原网盘确认任务添加失败或已取消',
                        style: TextStyle(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w500,
                          color: (!_busy && !_confirmUncertain && submittable.isNotEmpty)
                              ? AveraTokens.textPrimary
                              : AveraTokens.textFaint,
                          height: 1.35,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildPreviewItemCard(AveraPalette pal, RetargetPreviewItem item, String targetLine) {
    final title = safeDownloadText(
      item.title,
      fallback: safeDownloadText(
        item.canonicalKey,
        fallback: _titlesByTaskId[item.taskId] ?? '未命名任务',
      ),
    );
    final fallbackTask = widget.recover && widget.tasks.isNotEmpty ? widget.tasks.first : null;
    final oldService = item.service.isNotEmpty
        ? item.service
        : (fallbackTask != null
            ? (fallbackTask.service.isNotEmpty ? fallbackTask.service : fallbackTask.provider)
            : '');
    final oldFolder = item.folder.isNotEmpty ? item.folder : (fallbackTask?.folder ?? '');
    final oldLine = formatServiceFolderLine(service: oldService, folder: oldFolder);
    final proto = item.protocol.isNotEmpty ? item.protocol.toUpperCase() : '';
    final reason = safeDownloadText(item.reason);
    final ok = item.canSubmit;

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: ok ? AveraTokens.stroke : AveraTokens.gold.withValues(alpha: 0.4),
          width: 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            title,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w600,
              color: AveraTokens.textPrimary,
            ),
          ),
          const SizedBox(height: 5),
          Wrap(
            spacing: 5,
            runSpacing: 4,
            children: [
              _badge(
                ok ? (widget.recover ? '可修改' : '可更改') : '本次跳过',
                ok ? pal.soft : AveraTokens.gold.withValues(alpha: 0.14),
                ok ? pal.ink : AveraTokens.gold,
              ),
              _badge(_retargetTaskStateLabel(item.state), pal.cardHi, AveraTokens.textDim),
              if (proto.isNotEmpty) _badge(proto, pal.cardHi, AveraTokens.textDim),
              if (item.paused) _badge('保持暂停', pal.cardHi, AveraTokens.textDim),
            ],
          ),
          const SizedBox(height: 6),
          if (widget.recover)
            Text(
              ok ? '原 → 新：$oldLine → $targetLine' : '原去向：$oldLine',
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11.5,
                color: ok ? pal.ink : AveraTokens.textDim,
                fontWeight: ok ? FontWeight.w500 : FontWeight.w400,
              ),
            )
          else ...[
            Text(
              '原去向：$oldLine',
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
            ),
            if (ok) ...[
              const SizedBox(height: 2),
              Text(
                '改到：$targetLine',
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 11.5, color: pal.ink, fontWeight: FontWeight.w500),
              ),
            ],
          ],
          if (!ok || reason.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              reason.isNotEmpty ? reason : '当前任务不符合更改条件，已自动排除。',
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11.5,
                color: ok ? AveraTokens.textDim : AveraTokens.gold,
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildResultStep(AveraPalette pal) {
    final res = _confirmResult;
    if (res == null) return const SizedBox.shrink();
    final failed = res.items.where((e) => !e.changed).toList(growable: false);
    final unchangedCount = failed.isNotEmpty ? failed.length : (_sentCount - res.changed).clamp(0, _sentCount);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          width: double.infinity,
          padding: const EdgeInsets.all(11),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: AveraTokens.gold.withValues(alpha: 0.4), width: 0.75),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                widget.recover
                    ? (res.changed > 0 ? '已修改并重新排队' : '未修改任务（未通过核验）')
                    : (res.changed > 0
                        ? '已更改 ${res.changed} 笔，另有 $unchangedCount 笔未更改'
                        : '未更改任何任务（$unchangedCount 笔未通过核验）'),
                style: const TextStyle(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w600,
                  color: AveraTokens.textPrimary,
                ),
              ),
              const SizedBox(height: 4),
              Text(
                widget.recover
                    ? '原任务与原回执仍保留在原队列中，未重新发送。请先刷新核对最新状态，确认后再决定是否重新修改。'
                    : '未修改与失败的任务仍保留在原队列中，不会消失。请刷新核对最新状态，如需调整请重新预览。',
                style: const TextStyle(fontSize: 12, color: AveraTokens.textDim, height: 1.4),
              ),
            ],
          ),
        ),
        if (failed.isNotEmpty) ...[
          const SizedBox(height: 10),
          for (final item in failed) ...[
            Container(
              width: double.infinity,
              margin: const EdgeInsets.only(bottom: 6),
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: pal.card,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: AveraTokens.stroke, width: 0.75),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    _titlesByTaskId[item.taskId] ?? '未命名任务',
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                  const SizedBox(height: 3),
                  Text(
                    safeDownloadText(item.reason, fallback: '状态已变化，未更改'),
                    maxLines: 3,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 11.5, color: AveraTokens.gold),
                  ),
                ],
              ),
            ),
          ],
        ],
      ],
    );
  }

  Widget _buildFooter(ButtonStyle secBtn, ButtonStyle primaryBtn) {
    if (_step == _RetargetStep.pick) {
      final canPreview = !_busy &&
          _selectedProvider != null &&
          _selectedProvider!.canBrowseFolders &&
          _pickedFolder != null &&
          _pickedFolder!.id.trim().isNotEmpty &&
          _pickedFolder!.id.trim() != '0';
      return Wrap(
        alignment: WrapAlignment.end,
        spacing: 8,
        runSpacing: 8,
        children: [
          OutlinedButton(
            style: secBtn,
            onPressed: _busy ? null : _handleClose,
            child: const Text('取消'),
          ),
          FilledButton(
            style: primaryBtn,
            onPressed: canPreview ? _loadPreview : null,
            child: Text(_busy ? '预览中…' : '预览变更'),
          ),
        ],
      );
    }
    if (_step == _RetargetStep.preview) {
      final submittableCount = _preview?.submittableItems.length ?? 0;
      final recoveryReady = !widget.recover ||
          (_preview != null &&
              _preview!.recovery &&
              _failureConfirmed &&
              submittableCount == 1);
      if (_confirmUncertain) {
        return Wrap(
          alignment: WrapAlignment.end,
          spacing: 8,
          runSpacing: 8,
          children: [
            FilledButton(
              style: primaryBtn,
              onPressed: _handleClose,
              child: const Text('刷新原单并关闭'),
            ),
          ],
        );
      }
      return Wrap(
        alignment: WrapAlignment.end,
        spacing: 8,
        runSpacing: 8,
        children: [
          OutlinedButton(
            style: secBtn,
            onPressed: _busy
                ? null
                : () => setState(() {
                      _step = _RetargetStep.pick;
                      _preview = null;
                      _failureConfirmed = false;
                      _inlineErr = null;
                    }),
            child: const Text('返回重选'),
          ),
          OutlinedButton(
            style: secBtn,
            onPressed: _busy ? null : _handleClose,
            child: const Text('取消'),
          ),
          FilledButton(
            style: primaryBtn,
            onPressed: (!_busy && submittableCount > 0 && recoveryReady) ? _confirmChange : null,
            child: Text(
              widget.recover
                  ? (_busy ? '提交中…' : '确认修改并重新排队')
                  : (_busy ? '提交中…' : '确认更改 ($submittableCount)'),
            ),
          ),
        ],
      );
    }
    return Wrap(
      alignment: WrapAlignment.end,
      spacing: 8,
      runSpacing: 8,
      children: [
        FilledButton(
          style: primaryBtn,
          onPressed: _handleClose,
          child: const Text('刷新核对'),
        ),
      ],
    );
  }

  Widget _badge(String text, Color bg, Color fg) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2.5),
        decoration: BoxDecoration(
          color: bg,
          borderRadius: BorderRadius.circular(6),
          border: Border.all(color: AveraTokens.stroke, width: 0.6),
        ),
        child: Text(
          text,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(fontSize: 11, color: fg, fontWeight: FontWeight.w500),
        ),
      );
}
