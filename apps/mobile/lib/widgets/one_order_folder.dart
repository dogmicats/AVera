import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart' show SchedulerPhase;

import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

AveraPalette _oneOrderPaletteOf(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<AveraThemeScope>()?.notifier?.palette ??
    AveraTokens.paletteOf(AveraTokens.defaultThemeKey);

String _oneOrderSessionKeyOf(AveraAppState app) {
  final authed = app.isLoggedIn && app.api.hasAuth;
  return '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${app.canDownload}|${authed ? 1 : 0}';
}

final RegExp _kOneOrderRawUriRe = RegExp(r'(https?|magnet|ed2k):', caseSensitive: false);

String safeDownloadText(String raw, {String fallback = ''}) {
  final s = raw.trim();
  if (s.isEmpty || _kOneOrderRawUriRe.hasMatch(s)) return fallback;
  return s;
}

String formatServiceFolderLine({
  required String service,
  required String folder,
  String destinationLabel = '',
}) {
  final s = safeDownloadText(service);
  final f = safeDownloadText(folder);
  final l = safeDownloadText(destinationLabel);
  final resolvedFolder = f.isNotEmpty ? f : (l.isNotEmpty ? l : '未选文件夹');
  if (s.isEmpty) return resolvedFolder;
  return '$s → $resolvedFolder';
}

class OneOrderFolderChoice {
  const OneOrderFolderChoice({
    required this.id,
    required this.name,
    required this.path,
  });

  final String id;
  final String name;
  final String path;
}

class _RemoteFolderNode {
  const _RemoteFolderNode({required this.id, required this.name});

  final String id;
  final String name;

  static _RemoteFolderNode? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = '${raw['id'] ?? ''}'.trim();
    if (id.isEmpty || id == '0') return null;
    final name = safeDownloadText('${raw['name'] ?? ''}', fallback: id);
    return _RemoteFolderNode(id: id, name: name);
  }
}

/// Interactive folder browser for a single order (preview or existing task).
/// Never guesses root ('0'), never auto-submits, and discards state on
/// account switch, logout, or background lifecycle transitions.
Future<OneOrderFolderChoice?> showOneOrderFolderPickerSheet(
  BuildContext context, {
  required String providerId,
  required String providerName,
  String title = '只为这次选文件夹',
  String subtitle = '仅对本次有效，不修改任何默认目录。',
  String confirmButtonLabel = '使用此文件夹',
  bool requireSecondConfirm = false,
  String secondConfirmTitle = '确认修改保存文件夹',
  String secondConfirmNote = '仅影响这一笔任务，不会修改默认目录或直接提交；暂停与授权额度限制保持不变。',
}) async {
  final cleanProvider = providerId.trim();
  if (cleanProvider.isEmpty) return null;
  final app = AveraAppScope.of(context);
  if (!app.isLoggedIn || !app.api.hasAuth) return null;
  final pal = _oneOrderPaletteOf(context);
  return showModalBottomSheet<OneOrderFolderChoice>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: pal.bgRaised,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
    ),
    builder: (_) => _OneOrderFolderSheet(
      providerId: cleanProvider,
      providerName: safeDownloadText(providerName, fallback: cleanProvider),
      title: title,
      subtitle: subtitle,
      confirmButtonLabel: confirmButtonLabel,
      requireSecondConfirm: requireSecondConfirm,
      secondConfirmTitle: secondConfirmTitle,
      secondConfirmNote: secondConfirmNote,
    ),
  );
}

class _OneOrderFolderSheet extends StatefulWidget {
  const _OneOrderFolderSheet({
    required this.providerId,
    required this.providerName,
    required this.title,
    required this.subtitle,
    required this.confirmButtonLabel,
    required this.requireSecondConfirm,
    required this.secondConfirmTitle,
    required this.secondConfirmNote,
  });

  final String providerId;
  final String providerName;
  final String title;
  final String subtitle;
  final String confirmButtonLabel;
  final bool requireSecondConfirm;
  final String secondConfirmTitle;
  final String secondConfirmNote;

  @override
  State<_OneOrderFolderSheet> createState() => _OneOrderFolderSheetState();
}

class _OneOrderFolderSheetState extends State<_OneOrderFolderSheet> with WidgetsBindingObserver {
  String _sessionKey = '';
  int _seq = 0;
  bool _loading = true;
  bool _confirming = false;
  String? _error;
  final List<_RemoteFolderNode> _stack = <_RemoteFolderNode>[];
  List<_RemoteFolderNode> _items = const [];
  _RemoteFolderNode? _selected;
  BuildContext? _confirmDialogCtx;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) unawaited(_loadLevel('', const []));
    });
  }

  void _removeRouteSafe(BuildContext? ctx) {
    if (ctx == null || !ctx.mounted) return;
    final route = ModalRoute.of(ctx);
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

  void _closeAll() {
    _seq++;
    _removeRouteSafe(_confirmDialogCtx);
    _confirmDialogCtx = null;
    if (mounted) _removeRouteSafe(context);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final key = _oneOrderSessionKeyOf(app);
    final authed = app.isLoggedIn && app.api.hasAuth;
    if (_sessionKey.isEmpty) {
      _sessionKey = key;
      if (!authed) _closeAll();
      return;
    }
    if (key != _sessionKey || !authed) {
      _sessionKey = key;
      _closeAll();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _closeAll();
    }
  }

  @override
  void dispose() {
    _seq++;
    _confirmDialogCtx = null;
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  bool _sameSession(String captured) {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && app.api.hasAuth && _oneOrderSessionKeyOf(app) == captured;
  }

  Future<void> _loadLevel(String parentId, List<_RemoteFolderNode> nextStack) async {
    final app = AveraAppScope.of(context);
    final captured = _sessionKey;
    if (!app.isLoggedIn || !app.api.hasAuth || captured.isEmpty) {
      _closeAll();
      return;
    }
    final seq = ++_seq;
    setState(() {
      _stack
        ..clear()
        ..addAll(nextStack);
      _items = const [];
      _selected = null;
      _loading = true;
      _error = null;
    });
    try {
      final path = '/api/v1/downloads/providers/${Uri.encodeComponent(widget.providerId)}/folders';
      final res = await app.api.postJson(
        path,
        body: <String, dynamic>{'parent_id': parentId.isEmpty ? '0' : parentId},
      );
      if (!mounted || seq != _seq) return;
      if (!_sameSession(captured)) {
        _closeAll();
        return;
      }
      final parsed = <_RemoteFolderNode>[];
      if (res['items'] is List) {
        for (final entry in res['items'] as List) {
          final node = _RemoteFolderNode.fromJson(entry);
          if (node != null) parsed.add(node);
        }
      }
      setState(() {
        _items = List<_RemoteFolderNode>.unmodifiable(parsed);
        _loading = false;
        _error = null;
      });
    } catch (_) {
      if (!mounted || seq != _seq || !_sameSession(captured)) return;
      setState(() {
        _loading = false;
        _error = '读取文件夹失败，请确认服务已连接后重试。';
      });
    }
  }

  String _pathOf(_RemoteFolderNode target) => [
        for (final f in _stack) f.name,
        if (_stack.isEmpty || _stack.last.id != target.id) target.name,
      ].join(' / ');

  Future<void> _handleConfirm() async {
    final target = _selected;
    final captured = _sessionKey;
    if (target == null ||
        target.id.isEmpty ||
        target.id == '0' ||
        _loading ||
        _confirming ||
        _error != null ||
        !_sameSession(captured)) {
      return;
    }
    final pathText = _pathOf(target);
    if (widget.requireSecondConfirm) {
      setState(() => _confirming = true);
      final pal = _oneOrderPaletteOf(context);
      final ok = await showDialog<bool>(
        context: context,
        builder: (dialogCtx) {
          _confirmDialogCtx = dialogCtx;
          return AlertDialog(
            backgroundColor: pal.bgRaised,
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(AveraTokens.rCard),
              side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
            ),
            title: Text(
              widget.secondConfirmTitle,
              style: const TextStyle(color: AveraTokens.textPrimary),
            ),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('服务：${widget.providerName}', style: const TextStyle(color: AveraTokens.textPrimary)),
                  const SizedBox(height: 6),
                  Text('文件夹：$pathText', style: const TextStyle(color: AveraTokens.textPrimary)),
                  const SizedBox(height: 10),
                  Text(
                    widget.secondConfirmNote,
                    style: const TextStyle(fontSize: 12, color: AveraTokens.textDim, height: 1.4),
                  ),
                ],
              ),
            ),
            actions: [
              TextButton(
                style: TextButton.styleFrom(foregroundColor: AveraTokens.textDim),
                onPressed: () => Navigator.of(dialogCtx).pop(false),
                child: const Text('返回修改'),
              ),
              FilledButton(
                style: FilledButton.styleFrom(
                  backgroundColor: pal.accent,
                  foregroundColor: pal.onAccent,
                ),
                onPressed: () => Navigator.of(dialogCtx).pop(true),
                child: const Text('确认修改'),
              ),
            ],
          );
        },
      );
      _confirmDialogCtx = null;
      if (mounted) setState(() => _confirming = false);
      if (ok != true || !mounted || !_sameSession(captured)) return;
    }
    Navigator.of(context).pop(
      OneOrderFolderChoice(id: target.id, name: target.name, path: pathText),
    );
  }

  @override
  Widget build(BuildContext context) {
    final pal = _oneOrderPaletteOf(context);
    final maxH = MediaQuery.sizeOf(context).height * 0.85;
    final currentParent = _stack.isNotEmpty ? _stack.last : null;
    final canConfirm = _selected != null &&
        _selected!.id.isNotEmpty &&
        _selected!.id != '0' &&
        !_loading &&
        !_confirming &&
        _error == null;
    final secondaryBtn = OutlinedButton.styleFrom(
      visualDensity: VisualDensity.compact,
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );

    return ConstrainedBox(
      constraints: BoxConstraints(maxHeight: maxH),
      child: Container(
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
          border: const Border(top: BorderSide(color: AveraTokens.strokeHi, width: 0.75)),
        ),
        child: Padding(
          padding: EdgeInsets.only(bottom: MediaQuery.viewPaddingOf(context).bottom),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 14, 8, 10),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            '${widget.title} · ${widget.providerName}',
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 15,
                              fontWeight: FontWeight.w600,
                              color: AveraTokens.textPrimary,
                            ),
                          ),
                          if (widget.subtitle.isNotEmpty) ...[
                            const SizedBox(height: 2),
                            Text(
                              widget.subtitle,
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                            ),
                          ],
                        ],
                      ),
                    ),
                    IconButton(
                      tooltip: '关闭',
                      color: AveraTokens.textDim,
                      onPressed: _confirming ? null : () => Navigator.of(context).pop(),
                      icon: const Icon(Icons.close),
                    ),
                  ],
                ),
              ),
              const Divider(height: 1, color: AveraTokens.stroke),
              Container(
                color: pal.card,
                padding: const EdgeInsets.all(12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Wrap(
                      spacing: 4,
                      runSpacing: 4,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        InkWell(
                          onTap: (_loading || _confirming) ? null : () => _loadLevel('', const []),
                          borderRadius: BorderRadius.circular(6),
                          child: Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
                            child: Text(
                              '全部目录',
                              style: TextStyle(fontSize: 12, fontWeight: FontWeight.w500, color: pal.ink),
                            ),
                          ),
                        ),
                        for (var i = 0; i < _stack.length; i++) ...[
                          const Icon(Icons.chevron_right, size: 14, color: AveraTokens.textDim),
                          InkWell(
                            onTap: (_loading || _confirming)
                                ? null
                                : () => _loadLevel(_stack[i].id, _stack.sublist(0, i + 1)),
                            borderRadius: BorderRadius.circular(6),
                            child: ConstrainedBox(
                              constraints: const BoxConstraints(maxWidth: 160),
                              child: Padding(
                                padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
                                child: Text(
                                  _stack[i].name,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 12,
                                    fontWeight: FontWeight.w500,
                                    color: AveraTokens.textPrimary,
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ],
                      ],
                    ),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      children: [
                        if (_stack.isNotEmpty)
                          OutlinedButton.icon(
                            style: secondaryBtn,
                            onPressed: (_loading || _confirming)
                                ? null
                                : () {
                                    final up = _stack.sublist(0, _stack.length - 1);
                                    unawaited(_loadLevel(up.isEmpty ? '' : up.last.id, up));
                                  },
                            icon: const Icon(Icons.arrow_upward, size: 14),
                            label: const Text('上一级'),
                          ),
                        if (currentParent != null)
                          OutlinedButton(
                            style: secondaryBtn,
                            onPressed: (_loading || _confirming)
                                ? null
                                : () => setState(() => _selected = currentParent),
                            child: const Text('选当前目录'),
                          ),
                      ],
                    ),
                  ],
                ),
              ),
              const Divider(height: 1, color: AveraTokens.stroke),
              Flexible(
                child: _loading
                    ? Padding(
                        padding: const EdgeInsets.symmetric(vertical: 28),
                        child: Center(child: CircularProgressIndicator(strokeWidth: 2, color: pal.accent)),
                      )
                    : _error != null
                        ? SingleChildScrollView(
                            padding: const EdgeInsets.all(16),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(_error!, style: const TextStyle(fontSize: 12.5, color: AveraTokens.danger)),
                                const SizedBox(height: 10),
                                OutlinedButton(
                                  style: secondaryBtn,
                                  onPressed: () => _loadLevel(
                                    currentParent?.id ?? '',
                                    List<_RemoteFolderNode>.from(_stack),
                                  ),
                                  child: const Text('重试'),
                                ),
                              ],
                            ),
                          )
                        : _items.isEmpty
                            ? const Padding(
                                padding: EdgeInsets.all(20),
                                child: Text(
                                  '当前目录下暂无子文件夹（不能选择根目录）。',
                                  style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim),
                                ),
                              )
                            : ListView.separated(
                                shrinkWrap: true,
                                padding: const EdgeInsets.all(12),
                                itemCount: _items.length,
                                separatorBuilder: (_, __) => const SizedBox(height: 6),
                                itemBuilder: (_, idx) {
                                  final node = _items[idx];
                                  final picked = _selected?.id == node.id;
                                  return Container(
                                    decoration: BoxDecoration(
                                      color: picked ? pal.soft : pal.card,
                                      borderRadius: BorderRadius.circular(10),
                                      border: Border.all(
                                        color: picked ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
                                        width: 0.75,
                                      ),
                                    ),
                                    child: Row(
                                      children: [
                                        Expanded(
                                          child: InkWell(
                                            borderRadius: BorderRadius.circular(10),
                                            onTap: _confirming
                                                ? null
                                                : () => setState(() => _selected = node),
                                            child: Padding(
                                              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
                                              child: Row(
                                                children: [
                                                  Icon(
                                                    picked ? Icons.check_circle : Icons.folder_outlined,
                                                    size: 18,
                                                    color: picked ? pal.ink : AveraTokens.textDim,
                                                  ),
                                                  const SizedBox(width: 8),
                                                  Expanded(
                                                    child: Text(
                                                      node.name,
                                                      maxLines: 2,
                                                      overflow: TextOverflow.ellipsis,
                                                      style: TextStyle(
                                                        fontSize: 13,
                                                        fontWeight: picked ? FontWeight.w600 : FontWeight.w400,
                                                        color: AveraTokens.textPrimary,
                                                      ),
                                                    ),
                                                  ),
                                                ],
                                              ),
                                            ),
                                          ),
                                        ),
                                        TextButton(
                                          style: TextButton.styleFrom(
                                            foregroundColor: AveraTokens.textDim,
                                            visualDensity: VisualDensity.compact,
                                          ),
                                          onPressed: _confirming
                                              ? null
                                              : () => _loadLevel(node.id, [..._stack, node]),
                                          child: const Text('进入', style: TextStyle(fontSize: 12)),
                                        ),
                                      ],
                                    ),
                                  );
                                },
                              ),
              ),
              const Divider(height: 1, color: AveraTokens.stroke),
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 10, 16, 12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      _selected != null
                          ? '已选：${_pathOf(_selected!)}'
                          : '请点选具体文件夹（不可选根目录）',
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 12,
                        color: _selected != null ? pal.ink : AveraTokens.textDim,
                      ),
                    ),
                    const SizedBox(height: 8),
                    Wrap(
                      alignment: WrapAlignment.end,
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        OutlinedButton(
                          style: secondaryBtn,
                          onPressed: _confirming ? null : () => Navigator.of(context).pop(),
                          child: const Text('取消'),
                        ),
                        FilledButton(
                          style: FilledButton.styleFrom(
                            backgroundColor: pal.accent,
                            foregroundColor: pal.onAccent,
                            disabledBackgroundColor: pal.cardHi,
                            disabledForegroundColor: AveraTokens.textFaint,
                          ),
                          onPressed: canConfirm ? _handleConfirm : null,
                          child: Text(widget.confirmButtonLabel),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
