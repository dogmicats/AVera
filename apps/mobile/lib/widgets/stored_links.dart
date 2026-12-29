import 'dart:async';
import 'package:url_launcher/url_launcher_string.dart';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart' show SchedulerPhase;
import 'package:flutter/services.dart';

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'one_order_folder.dart';

const int _kLinksPageSize = 30;
const int _kMaxSelectLinks = 50;
final RegExp _kRawUriRe = RegExp(r'(https?|magnet|ed2k):', caseSensitive: false);

AveraPalette _linksPaletteOf(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<AveraThemeScope>()?.notifier?.palette ??
    AveraTokens.paletteOf(AveraTokens.defaultThemeKey);

String _linksSessionKeyOf(AveraAppState app) {
  final authed = app.isLoggedIn && app.api.hasAuth;
  return '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${app.canDownload}|${authed ? 1 : 0}';
}

bool _isValidSingleDownloadUri(String raw) {
  final s = raw.trim();
  if (s.isEmpty || s.contains('\n') || s.contains('\r')) return false;
  final lower = s.toLowerCase();
  return lower.startsWith('magnet:?') || lower.startsWith('ed2k://|file|');
}

String _safeText(String raw, {String fallback = ''}) {
  final s = raw.trim();
  if (s.isEmpty || _kRawUriRe.hasMatch(s)) return fallback;
  return s;
}

String _fmtSavedTime(String raw) {
  final dt = DateTime.tryParse(raw.trim())?.toLocal();
  if (dt == null) return '';
  String p(int n) => n.toString().padLeft(2, '0');
  final md = '${p(dt.month)}-${p(dt.day)} ${p(dt.hour)}:${p(dt.minute)}';
  return dt.year == DateTime.now().year ? md : '${dt.year}-$md';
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

Widget _linkPill(String text, Color bg, Color fg, {Color? border}) => Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2.5),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(6),
        border: border == null ? null : Border.all(color: border, width: 0.75),
      ),
      child: Text(
        text,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(color: fg, fontSize: 11.5, fontWeight: FontWeight.w500),
      ),
    );

String _previewStatusLine(SelectionPreviewItem item, String folder) {
  switch (item.serviceState) {
    case 'waiting_login':
      return '等待服务登录完成后才能提交';
    case 'waiting_destination':
      return '尚未选定保存文件夹，确认后会在原单等候';
    case 'waiting_quota':
      return '当前等待服务配额恢复';
    case 'waiting_space':
      return '当前等待目标可用空间';
    case 'unavailable':
      return '当前服务暂不可用';
  }
  if (folder.isEmpty) return '尚未选定保存文件夹，确认后会在原单等候';
  if (item.autoSubmit == true) return '确认后留出一分钟撤回，随后按规则自动提交';
  if (item.autoSubmit == false) return '确认后先加入队列等候，不会立即自动提交';
  return '';
}

Widget _intentFactsView(
  AveraPalette pal,
  SelectionPreviewItem item, {
  bool showHeader = true,
}) {
  final intent = item.intent;
  final title = _safeText(item.title, fallback: _safeText(item.number, fallback: '待确认资源'));
  final number = _safeText(item.number);
  final service = _safeText(intent.service, fallback: _safeText(item.provider));
  final folder = _safeText(intent.folder);
  final destLabel = _safeText(intent.destinationLabel);
  final explanation = _safeText(intent.explanation);
  final fallback = _safeText(intent.fallback);
  final library = _safeText(intent.library);
  final source = _safeText(intent.source);
  final decision = _safeText(intent.decision);
  final purpose = _safeText(intent.purpose);
  final rule = _safeText(intent.rule);
  final note = _safeText(item.note);
  final routeLine = formatServiceFolderLine(
    service: service,
    folder: folder,
    destinationLabel: destLabel,
  );
  final missingFolder = folder.isEmpty && destLabel.isEmpty;
  final statusLine = _previewStatusLine(item, folder.isNotEmpty ? folder : destLabel);
  final secondaryMeta = <String>[
    if (source.isNotEmpty) '来源：$source',
    if (decision.isNotEmpty) '决定：$decision',
    if (purpose.isNotEmpty && purpose != decision) '用途：$purpose',
    if (library.isNotEmpty) '片库：$library',
    if (rule.isNotEmpty) '规则：$rule',
  ].join(' · ');

  return Container(
    width: double.infinity,
    padding: const EdgeInsets.all(11),
    decoration: BoxDecoration(
      color: pal.card,
      borderRadius: BorderRadius.circular(10),
      border: Border.all(color: AveraTokens.stroke, width: 0.75),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (showHeader) ...[
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  title,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                ),
              ),
              if (item.existing) ...[
                const SizedBox(width: 6),
                _linkPill('已有记录', AveraTokens.gold.withValues(alpha: 0.14), AveraTokens.gold,
                    border: AveraTokens.gold.withValues(alpha: 0.34)),
              ],
            ],
          ),
          const SizedBox(height: 6),
        ],
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(
              Icons.folder_outlined,
              size: 16,
              color: missingFolder ? AveraTokens.gold : pal.ink,
            ),
            const SizedBox(width: 6),
            Expanded(
              child: Text(
                routeLine,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w600,
                  color: missingFolder ? AveraTokens.gold : AveraTokens.textPrimary,
                ),
              ),
            ),
          ],
        ),
        if (statusLine.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 5),
            child: Text(
              statusLine,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12,
                color: (item.serviceState.startsWith('waiting_') || missingFolder)
                    ? AveraTokens.gold
                    : pal.ink,
              ),
            ),
          ),
        if (explanation.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 5),
            child: Text(
              explanation,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim, height: 1.35),
            ),
          ),
        if (fallback.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 5),
            child: Text(
              fallback,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 12, color: AveraTokens.gold, height: 1.35),
            ),
          ),
        if (note.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 5),
            child: Text(
              note,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12,
                color: item.canConfirm ? AveraTokens.textDim : AveraTokens.gold,
              ),
            ),
          ),
        if (secondaryMeta.isNotEmpty ||
            (number.isNotEmpty && number != title) ||
            intent.marks.any((m) => _safeText(m).isNotEmpty)) ...[
          const SizedBox(height: 8),
          const Divider(height: 1, color: AveraTokens.stroke),
          const SizedBox(height: 6),
          if (secondaryMeta.isNotEmpty)
            Text(
              secondaryMeta,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint, height: 1.35),
            ),
          if ((number.isNotEmpty && number != title) ||
              intent.marks.any((m) => _safeText(m).isNotEmpty)) ...[
            if (secondaryMeta.isNotEmpty) const SizedBox(height: 5),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                if (number.isNotEmpty && number != title)
                  _linkPill(number, pal.cardHi, AveraTokens.textDim, border: AveraTokens.stroke),
                for (final m in intent.marks)
                  if (_safeText(m).isNotEmpty)
                    _linkPill(_safeText(m), pal.cardHi, AveraTokens.textDim, border: AveraTokens.stroke),
              ],
            ),
          ],
        ],
      ],
    ),
  );
}

/// Single-item intent preview & explicit confirmation modal sheet.
/// Returns `(planRevision, folderKey)` ONLY when user explicitly confirms a `can_confirm` preview.
Future<({String planRevision, String folderKey})?> showSingleDownloadPreviewSheet(
  BuildContext context, {
  required SelectionDraft initialDraft,
  String confirmLabel = '确认加入下载中心',
  String footerHint = '确认后将加入下载队列并留出一分钟撤回；若未连账号或未设目录将在原单等候。',
}) async {
  final res = await showSingleDownloadPreviewWithOnceFolderSheet(
    context,
    initialDraft: initialDraft,
    confirmLabel: confirmLabel,
    footerHint: footerHint,
  );
  if (res == null) return null;
  return (planRevision: res.planRevision, folderKey: res.folderKey);
}

/// Companion single-item preview sheet supporting one-order folder choice (`once_folder_id`).
Future<({String planRevision, String folderKey, String onceFolderId})?>
    showSingleDownloadPreviewWithOnceFolderSheet(
  BuildContext context, {
  required SelectionDraft initialDraft,
  String confirmLabel = '确认加入下载中心',
  String footerHint = '确认后将加入下载队列并留出一分钟撤回；若未连账号或未设目录将在原单等候。',
}) async {
  final pal = _linksPaletteOf(context);
  return showModalBottomSheet<({String planRevision, String folderKey, String onceFolderId})>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: pal.bgRaised,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
    ),
    builder: (_) => _SinglePreviewSheet(
      initialDraft: initialDraft,
      confirmLabel: confirmLabel,
      footerHint: footerHint,
    ),
  );
}

class _SinglePreviewSheet extends StatefulWidget {
  const _SinglePreviewSheet({
    required this.initialDraft,
    required this.confirmLabel,
    required this.footerHint,
  });

  final SelectionDraft initialDraft;
  final String confirmLabel;
  final String footerHint;

  @override
  State<_SinglePreviewSheet> createState() => _SinglePreviewSheetState();
}

class _SinglePreviewSheetState extends State<_SinglePreviewSheet> with WidgetsBindingObserver {
  String _sessionKey = '';
  int _seq = 0;
  bool _loading = true;
  String? _error;
  late SelectionDraft _draft;
  SelectionPreviewItem? _preview;
  String _onceFolderLabel = '';

  @override
  void initState() {
    super.initState();
    _draft = widget.initialDraft;
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) unawaited(_fetchPreview());
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final key = _linksSessionKeyOf(app);
    final authed = app.isLoggedIn && app.api.hasAuth;
    if (_sessionKey.isEmpty) {
      _sessionKey = key;
      if (!authed) _removeRouteSafe(context);
      return;
    }
    if (key != _sessionKey || !authed) {
      _sessionKey = key;
      _seq++;
      _preview = null;
      _removeRouteSafe(context);
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _seq++;
      _preview = null;
      _removeRouteSafe(context);
    }
  }

  @override
  void dispose() {
    _seq++;
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  Future<void> _fetchPreview({
    String? folderKey,
    String? onceFolderId,
    String? onceFolderLabel,
    bool clearOverride = false,
  }) async {
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth) {
      _removeRouteSafe(context);
      return;
    }
    final captured = _sessionKey;
    final seq = ++_seq;
    final SelectionDraft nextDraft;
    var nextOnceLabel = _onceFolderLabel;
    if (onceFolderId != null && onceFolderId.isNotEmpty) {
      nextDraft = _draft.copyWith(clearFolderKey: true, onceFolderId: onceFolderId);
      nextOnceLabel = onceFolderLabel ?? '';
    } else if (clearOverride) {
      nextDraft = _draft.copyWith(clearFolderKey: true, clearOnceFolderId: true);
      nextOnceLabel = '';
    } else if (folderKey != null) {
      nextDraft = _draft.copyWith(folderKey: folderKey, clearOnceFolderId: true);
      nextOnceLabel = '';
    } else {
      nextDraft = _draft;
    }
    setState(() {
      _draft = nextDraft;
      _onceFolderLabel = nextOnceLabel;
      _loading = true;
      _error = null;
      _preview = null;
    });
    try {
      final res = await app.api.previewDownloads([nextDraft]);
      if (!mounted || seq != _seq || _linksSessionKeyOf(AveraAppScope.of(context)) != captured) return;
      final item = res.items.isNotEmpty ? res.items.first : null;
      if (item == null) {
        setState(() {
          _loading = false;
          _error = '未返回可确认的去向预览，请稍后重试。';
        });
        return;
      }
      final usingOnce = (nextDraft.onceFolderId ?? '').trim().isNotEmpty;
      setState(() {
        _preview = item;
        _draft = usingOnce
            ? nextDraft
            : nextDraft.copyWith(
                folderKey: item.folderKey.isNotEmpty ? item.folderKey : nextDraft.folderKey,
                clearOnceFolderId: true,
              );
        _loading = false;
      });
    } catch (_) {
      if (!mounted || seq != _seq || _linksSessionKeyOf(AveraAppScope.of(context)) != captured) return;
      setState(() {
        _loading = false;
        _error = '预览去向失败，请稍后重试。';
      });
    }
  }

  Future<void> _pickOnceFolder(SelectionPreviewItem preview) async {
    final providerId = preview.provider.isNotEmpty ? preview.provider : _draft.provider;
    if (_loading || !preview.canChooseFolder || providerId.isEmpty) return;
    final captured = _sessionKey;
    final serviceName = _safeText(preview.intent.service, fallback: providerId);
    final picked = await showOneOrderFolderPickerSheet(
      context,
      providerId: providerId,
      providerName: serviceName,
      title: '只为这次选文件夹',
      subtitle: '仅对当前这一笔生效，不修改任何默认目录。',
      confirmButtonLabel: '使用此文件夹',
    );
    if (picked == null || !mounted || _linksSessionKeyOf(AveraAppScope.of(context)) != captured) {
      return;
    }
    unawaited(_fetchPreview(onceFolderId: picked.id, onceFolderLabel: picked.path));
  }

  @override
  Widget build(BuildContext context) {
    final pal = _linksPaletteOf(context);
    final preview = _preview;
    final onceFolderId = (_draft.onceFolderId ?? '').trim();
    final activeFolderKey = onceFolderId.isEmpty ? (_draft.folderKey ?? preview?.folderKey ?? '') : '';
    final canConfirm = !_loading &&
        _error == null &&
        preview != null &&
        preview.canConfirm &&
        preview.revision.isNotEmpty;

    return ConstrainedBox(
      constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(context).height * 0.85),
      child: Container(
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
          border: const Border(top: BorderSide(color: AveraTokens.strokeHi, width: 0.75)),
        ),
        child: Padding(
          padding: EdgeInsets.fromLTRB(16, 14, 16, 14 + MediaQuery.viewPaddingOf(context).bottom),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  const Expanded(
                    child: Text(
                      '确认下载去向',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: AveraTokens.textPrimary),
                    ),
                  ),
                  IconButton(
                    tooltip: '关闭',
                    color: AveraTokens.textDim,
                    onPressed: () => Navigator.of(context).pop(),
                    icon: const Icon(Icons.close, size: 20),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Flexible(
                child: SingleChildScrollView(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      if (_loading)
                        Padding(
                          padding: const EdgeInsets.symmetric(vertical: 28),
                          child: Center(
                            child: Column(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                CircularProgressIndicator(strokeWidth: 2, color: pal.accent),
                                const SizedBox(height: 10),
                                const Text('正在预览最终去向…', style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                              ],
                            ),
                          ),
                        )
                      else if (_error != null)
                        Container(
                          width: double.infinity,
                          padding: const EdgeInsets.all(12),
                          decoration: BoxDecoration(
                            color: AveraTokens.danger.withValues(alpha: 0.12),
                            borderRadius: BorderRadius.circular(10),
                            border: Border.all(color: AveraTokens.danger.withValues(alpha: 0.34), width: 0.75),
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(_error!, style: const TextStyle(fontSize: 12.5, color: AveraTokens.danger)),
                              const SizedBox(height: 8),
                              OutlinedButton(
                                style: OutlinedButton.styleFrom(
                                  visualDensity: VisualDensity.compact,
                                  backgroundColor: pal.cardHi,
                                  foregroundColor: AveraTokens.textPrimary,
                                  side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                                ),
                                onPressed: () => _fetchPreview(),
                                child: const Text('重试预览'),
                              ),
                            ],
                          ),
                        )
                      else if (preview != null) ...[
                        _intentFactsView(pal, preview),
                        if (preview.canChooseFolder &&
                            (preview.provider.isNotEmpty || _draft.provider.isNotEmpty)) ...[
                          const SizedBox(height: 10),
                          Wrap(
                            spacing: 8,
                            runSpacing: 6,
                            crossAxisAlignment: WrapCrossAlignment.center,
                            children: [
                              OutlinedButton.icon(
                                style: OutlinedButton.styleFrom(
                                  visualDensity: VisualDensity.compact,
                                  backgroundColor: pal.cardHi,
                                  foregroundColor: AveraTokens.textPrimary,
                                  side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                                ),
                                onPressed: _loading ? null : () => _pickOnceFolder(preview),
                                icon: const Icon(Icons.folder_open_outlined, size: 15),
                                label: Text(onceFolderId.isNotEmpty ? '重选本次文件夹' : '只为这次选文件夹'),
                              ),
                              if (onceFolderId.isNotEmpty)
                                TextButton(
                                  style: TextButton.styleFrom(
                                    visualDensity: VisualDensity.compact,
                                    foregroundColor: AveraTokens.textDim,
                                  ),
                                  onPressed: _loading ? null : () => _fetchPreview(clearOverride: true),
                                  child: const Text('恢复默认'),
                                ),
                            ],
                          ),
                          if (onceFolderId.isNotEmpty && _onceFolderLabel.isNotEmpty)
                            Padding(
                              padding: const EdgeInsets.only(top: 4),
                              child: Text(
                                '仅本次使用 $_onceFolderLabel（不修改默认目录）',
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(fontSize: 11.5, color: pal.ink),
                              ),
                            ),
                        ],
                        if (preview.destinations.length > 1) ...[
                          const SizedBox(height: 12),
                          const Text(
                            '已设目录预设（切换后重新预览）',
                            style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                          ),
                          const SizedBox(height: 6),
                          Wrap(
                            spacing: 8,
                            runSpacing: 6,
                            children: [
                              for (final d in preview.destinations)
                                ChoiceChip(
                                  showCheckmark: false,
                                  label: Text(d.displayText, maxLines: 1, overflow: TextOverflow.ellipsis),
                                  selected: onceFolderId.isEmpty && activeFolderKey == d.key,
                                  backgroundColor: pal.card,
                                  selectedColor: pal.soft,
                                  side: BorderSide(
                                    color: (onceFolderId.isEmpty && activeFolderKey == d.key)
                                        ? pal.ink.withValues(alpha: 0.42)
                                        : AveraTokens.stroke,
                                    width: 0.75,
                                  ),
                                  labelStyle: TextStyle(
                                    color: (onceFolderId.isEmpty && activeFolderKey == d.key)
                                        ? pal.ink
                                        : AveraTokens.textPrimary,
                                    fontSize: 12,
                                  ),
                                  onSelected: _loading
                                      ? null
                                      : (picked) {
                                          if (!picked || (onceFolderId.isEmpty && activeFolderKey == d.key)) {
                                            return;
                                          }
                                          unawaited(_fetchPreview(folderKey: d.key));
                                        },
                                ),
                            ],
                          ),
                        ],
                      ],
                      const SizedBox(height: 12),
                      Text(
                        widget.footerHint,
                        style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 12),
              Wrap(
                alignment: WrapAlignment.end,
                spacing: 8,
                runSpacing: 8,
                children: [
                  OutlinedButton(
                    style: OutlinedButton.styleFrom(
                      backgroundColor: pal.cardHi,
                      foregroundColor: AveraTokens.textPrimary,
                      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                    ),
                    onPressed: () => Navigator.of(context).pop(),
                    child: const Text('取消'),
                  ),
                  FilledButton(
                    style: FilledButton.styleFrom(
                      backgroundColor: pal.accent,
                      foregroundColor: pal.onAccent,
                      disabledBackgroundColor: pal.cardHi,
                      disabledForegroundColor: AveraTokens.textFaint,
                    ),
                    onPressed: canConfirm
                        ? () => Navigator.of(context).pop((
                              planRevision: preview.revision,
                              folderKey: onceFolderId.isEmpty ? activeFolderKey : '',
                              onceFolderId: onceFolderId,
                            ))
                        : null,
                    child: Text(widget.confirmLabel),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class StoredLinksPage extends StatefulWidget {
  const StoredLinksPage({
    super.key,
    this.initialChoices,
    this.openPasteOnStart = false,
    this.onChanged,
  });

  final DownloadChoices? initialChoices;
  final bool openPasteOnStart;
  final VoidCallback? onChanged;

  @override
  State<StoredLinksPage> createState() => _StoredLinksPageState();
}

class _StoredLinksPageState extends State<StoredLinksPage> with WidgetsBindingObserver {
  String _sessionKey = '';
  int _seq = 0, _choicesSeq = 0, _opSeq = 0;
  int _offset = 0, _total = 0;
  String _query = '';
  bool _loading = true, _busy = false, _pastePrompted = false;
  String? _err;
  List<StoredLinkInfo> _items = const [];
  final Set<String> _selectedIds = <String>{};
  DownloadChoices? _choices;
  final TextEditingController _searchCtrl = TextEditingController();
  final _openOverlays = <Object, BuildContext>{};

  @override
  void initState() {
    super.initState();
    _choices = widget.initialChoices;
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final key = _linksSessionKeyOf(app);
    final authed = app.isLoggedIn && app.api.hasAuth;
    final initialLoad = _sessionKey.isEmpty;
    if (key == _sessionKey) return;
    _sessionKey = key;
    _seq++;
    _choicesSeq++;
    _opSeq++;
    _dismissOverlays();
    _offset = 0;
    _total = 0;
    _query = '';
    _searchCtrl.clear();
    _items = const [];
    _selectedIds.clear();
    _choices = initialLoad ? widget.initialChoices : null;
    _err = authed ? null : '请先登录后查看已存链接';
    _loading = authed;
    if (authed) {
      unawaited(_load(fromLifecycle: true));
      unawaited(_loadChoices());
      if (widget.openPasteOnStart && !_pastePrompted) {
        _pastePrompted = true;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) unawaited(_openManualSaveDialog());
        });
      }
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _opSeq++;
      if (mounted && _busy) setState(() => _busy = false);
      _dismissOverlays();
    }
  }

  @override
  void dispose() {
    _seq++;
    _choicesSeq++;
    _opSeq++;
    _dismissOverlays();
    _searchCtrl.dispose();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _dismissOverlays() {
    final copy = _openOverlays.values.toList();
    _openOverlays.clear();
    for (final ctx in copy.reversed) {
      _removeRouteSafe(ctx);
    }
  }

  bool _sameSession(String captured) {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && app.api.hasAuth && _linksSessionKeyOf(app) == captured;
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(msg)));
  }

  Future<void> _loadChoices() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth) return;
    final captured = _sessionKey;
    final seq = ++_choicesSeq;
    try {
      final res = await app.api.getDownloadChoices();
      if (!mounted || seq != _choicesSeq || !_sameSession(captured)) return;
      setState(() => _choices = res);
    } catch (_) {}
  }

  Future<void> _load({bool silent = false, bool fromLifecycle = false}) async {
    final app = AveraAppScope.of(context);
    final captured = _sessionKey;
    final seq = ++_seq;
    if (!app.isLoggedIn || !app.api.hasAuth) {
      if (!fromLifecycle && mounted) {
        setState(() {
          _items = const [];
          _selectedIds.clear();
          _total = 0;
          _loading = false;
          _err = '请先登录后查看已存链接';
        });
      }
      return;
    }
    if (!fromLifecycle && !silent && mounted) {
      setState(() {
        _loading = true;
        _err = null;
      });
    }
    try {
      final page = await app.api.listStoredLinks(q: _query, offset: _offset, limit: _kLinksPageSize);
      if (!mounted || seq != _seq || !_sameSession(captured)) return;
      final curApp = AveraAppScope.of(context);
      if (curApp.currentUser.id > 0 && page.userId > 0 && page.userId != curApp.currentUser.id) {
        setState(() {
          _items = const [];
          _selectedIds.clear();
          _total = 0;
          _loading = false;
          _err = '当前账号状态已变动，请刷新核实';
        });
        return;
      }
      if (page.items.isEmpty && _offset > 0 && page.total > 0 && _offset >= page.total) {
        _offset = ((page.total - 1) ~/ _kLinksPageSize) * _kLinksPageSize;
        await _load(silent: true);
        return;
      }
      final validIds = page.items.map((e) => e.id).toSet();
      setState(() {
        _items = page.items;
        _total = page.total;
        _selectedIds.removeWhere((id) => !validIds.contains(id));
        _loading = false;
        _err = null;
      });
    } catch (e) {
      if (!mounted || seq != _seq || !_sameSession(captured)) return;
      final s = e.toString().toLowerCase();
      final msg = RegExp(r'\b401\b').hasMatch(s)
          ? '登录状态已失效，请重新登录'
          : (RegExp(r'\b403\b').hasMatch(s)
              ? '当前账号暂不可访问已存链接'
              : (RegExp(r'\b(404|405|501)\b').hasMatch(s)
                  ? '当前服务端暂不支持已存链接'
                  : '暂时无法加载已存链接，请刷新重试'));
      setState(() {
        if (RegExp(r'\b(401|403)\b').hasMatch(s)) {
          _items = const [];
          _selectedIds.clear();
          _total = 0;
        }
        _loading = false;
        _err = msg;
      });
    }
  }

  void _toggleSelect(String id) {
    setState(() {
      if (_selectedIds.contains(id)) {
        _selectedIds.remove(id);
      } else if (_selectedIds.length < _kMaxSelectLinks) {
        _selectedIds.add(id);
      } else {
        _toast('单次最多选择 $_kMaxSelectLinks 条链接');
      }
    });
  }

  Future<void> _copyLinks(List<String> ids, {bool launch = false}) async {
    if (_busy || ids.isEmpty || !_sameSession(_sessionKey)) return;
    final targetIds = ids.take(_kMaxSelectLinks).toList(growable: false);
    final captured = _sessionKey;
    final op = ++_opSeq;
    setState(() => _busy = true);
    try {
      final app = AveraAppScope.of(context);
      final uris = await app.api.copyStoredLinks(targetIds);
      if (!mounted || op != _opSeq || !_sameSession(captured)) return;
      if (uris.isEmpty) {
        _toast('未获取到可复制的链接，请刷新核实');
        return;
      }
      if (launch && uris.length == 1) {
        final value = uris.single;
        final safe = RegExp(r'^(magnet:\?|ed2k://\|file\|)', caseSensitive: false).hasMatch(value) &&
            !RegExp(r'[\x00-\x1f"\\]|%(0a|0d|00|22)', caseSensitive: false).hasMatch(value);
        bool opened = false;
        if (safe) {
          try {
            opened = await launchUrlString(value, mode: LaunchMode.externalApplication);
          } catch (_) {
            opened = false;
          }
        }
        if (mounted && op == _opSeq && _sameSession(captured) && !opened) {
          _toast('未能打开应用，可点「复制」粘贴到下载工具。');
        }
        return;
      }
      final joined = uris.join('\n');
      try {
        await Clipboard.setData(ClipboardData(text: joined));
        if (!mounted || op != _opSeq || !_sameSession(captured)) return;
        _toast('已复制 ${uris.length} 条链接');
      } catch (_) {
        if (!mounted || op != _opSeq || !_sameSession(captured)) return;
        await _showManualCopyFallback(joined, uris.length);
      }
    } catch (_) {
      if (mounted && op == _opSeq && _sameSession(captured)) {
        _toast('复制链接失败，请稍后重试');
      }
    } finally {
      if (mounted && op == _opSeq) setState(() => _busy = false);
    }
  }

  Future<void> _showManualCopyFallback(String text, int count) async {
    final pal = _linksPaletteOf(context);
    final dialogKey = Object();
    await showDialog<void>(
      context: context,
      builder: (ctx) {
        _openOverlays[dialogKey] = ctx;
        return AlertDialog(
          backgroundColor: pal.bgRaised,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AveraTokens.rCard),
            side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
          ),
          title: const Text('手动复制链接', style: TextStyle(color: AveraTokens.textPrimary)),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('系统剪贴板暂不可用，请手动复制以下 $count 条链接（关闭或切后台自动清除）。',
                    style: const TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                const SizedBox(height: 10),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: pal.card,
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: AveraTokens.stroke, width: 0.75),
                  ),
                  child: SelectableText(
                    text,
                    style: const TextStyle(fontSize: 11.5, color: AveraTokens.textPrimary),
                  ),
                ),
              ],
            ),
          ),
          actions: [
            FilledButton(
              style: FilledButton.styleFrom(backgroundColor: pal.accent, foregroundColor: pal.onAccent),
              onPressed: () => Navigator.of(ctx).pop(),
              child: const Text('关闭'),
            ),
          ],
        );
      },
    );
    _openOverlays.remove(dialogKey);
  }

  Future<void> _removeLinks(List<String> ids) async {
    if (_busy || ids.isEmpty || !_sameSession(_sessionKey)) return;
    final pal = _linksPaletteOf(context);
    final captured = _sessionKey;
    final dialogKey = Object();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        _openOverlays[dialogKey] = ctx;
        return AlertDialog(
          backgroundColor: pal.bgRaised,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AveraTokens.rCard),
            side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
          ),
          title: const Text('确认移除已存链接？', style: TextStyle(color: AveraTokens.textPrimary)),
          content: Text(
            '将从已存链接列表移除 ${ids.length} 条记录，不会删除已发起的下载任务或媒体文件。',
            style: const TextStyle(fontSize: 13, color: AveraTokens.textDim),
          ),
          actions: [
            TextButton(
              style: TextButton.styleFrom(foregroundColor: AveraTokens.textDim),
              onPressed: () => Navigator.of(ctx).pop(false),
              child: const Text('暂不'),
            ),
            FilledButton(
              style: FilledButton.styleFrom(
                backgroundColor: AveraTokens.danger,
                foregroundColor: AveraTokens.textPrimary,
              ),
              onPressed: () => Navigator.of(ctx).pop(true),
              child: const Text('确认移除'),
            ),
          ],
        );
      },
    );
    _openOverlays.remove(dialogKey);
    if (!mounted || ok != true || !_sameSession(captured)) return;

    final op = ++_opSeq;
    setState(() => _busy = true);
    try {
      final app = AveraAppScope.of(context);
      final removed = await app.api.removeStoredLinks(ids);
      if (!mounted || op != _opSeq || !_sameSession(captured)) return;
      _selectedIds.removeAll(ids);
      _toast(removed > 0 ? '已移除 $removed 条链接' : '已刷新列表');
      widget.onChanged?.call();
      await _load(silent: true);
    } catch (_) {
      if (mounted && op == _opSeq && _sameSession(captured)) {
        _toast('移除失败，请稍后重试');
      }
    } finally {
      if (mounted && op == _opSeq) setState(() => _busy = false);
    }
  }

  Future<void> _openManualSaveDialog() async {
    if (_busy || !_sameSession(_sessionKey)) return;
    final pal = _linksPaletteOf(context);
    final captured = _sessionKey;
    // The fields own their controllers until the dialog has fully unmounted.
    var uri = '', title = '';
    String? inlineErr;
    var saving = false;
    final dialogKey = Object();

    final saved = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        _openOverlays[dialogKey] = ctx;
        return StatefulBuilder(
          builder: (ctx, setModal) => AlertDialog(
            backgroundColor: pal.bgRaised,
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(AveraTokens.rCard),
              side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
            ),
            title: const Text('粘贴保存链接', style: TextStyle(color: AveraTokens.textPrimary)),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    '支持粘贴单条磁力或 ED2K 链接，仅保存备选，不会自动发起下载。',
                    style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    onChanged: (value) => uri = value,
                    enableSuggestions: false,
                    autocorrect: false,
                    enableIMEPersonalizedLearning: false,
                    enabled: !saving,
                    maxLines: 3,
                    minLines: 2,
                    style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                    decoration: InputDecoration(
                      labelText: '磁力或 ED2K 链接',
                      labelStyle: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                      filled: true,
                      fillColor: pal.card,
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(10),
                        borderSide: const BorderSide(color: AveraTokens.stroke),
                      ),
                    ),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    onChanged: (value) => title = value,
                    enableIMEPersonalizedLearning: false,
                    enabled: !saving,
                    maxLines: 1,
                    style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                    decoration: InputDecoration(
                      labelText: '备注名称（可选）',
                      labelStyle: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                      filled: true,
                      fillColor: pal.card,
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(10),
                        borderSide: const BorderSide(color: AveraTokens.stroke),
                      ),
                    ),
                  ),
                  if (inlineErr != null) ...[
                    const SizedBox(height: 8),
                    Text(inlineErr!, style: const TextStyle(fontSize: 12, color: AveraTokens.danger)),
                  ],
                ],
              ),
            ),
            actions: [
              TextButton(
                style: TextButton.styleFrom(foregroundColor: AveraTokens.textDim),
                onPressed: saving ? null : () => Navigator.of(ctx).pop(false),
                child: const Text('取消'),
              ),
              FilledButton(
                style: FilledButton.styleFrom(backgroundColor: pal.accent, foregroundColor: pal.onAccent),
                onPressed: saving
                    ? null
                    : () async {
                        if (!mounted || !_sameSession(captured) || !ctx.mounted || ModalRoute.of(ctx)?.isCurrent != true) return;
                        final raw = uri.trim();
                        if (!_isValidSingleDownloadUri(raw)) {
                          setModal(() => inlineErr = '请粘贴单条有效的磁力或 ED2K 链接');
                          return;
                        }
                        setModal(() {
                          saving = true;
                          inlineErr = null;
                        });
                        try {
                          final app = AveraAppScope.of(context);
                          await app.api.saveDownloadLink(
                            selectedUri: raw,
                            title: title.trim(),
                            origin: 'manual',
                          );
                          uri = title = '';
                          if (mounted && ctx.mounted && _sameSession(captured) && ModalRoute.of(ctx)?.isCurrent == true) {
                            Navigator.of(ctx).pop(true);
                          }
                        } catch (_) {
                          if (ctx.mounted) {
                            setModal(() {
                              saving = false;
                              inlineErr = '保存失败，请核对链接格式后重试';
                            });
                          }
                        }
                      },
                child: Text(saving ? '保存中…' : '保存链接'),
              ),
            ],
          ),
        );
      },
    );
    _openOverlays.remove(dialogKey);
    uri = title = '';
    if (saved == true && mounted && _sameSession(captured)) {
      _toast('链接已保存，尚未下载');
      widget.onChanged?.call();
      await _load(silent: true);
    }
  }

  bool _canPreviewAny(List<StoredLinkInfo> targets) {
    final c = _choices;
    if (c == null || targets.isEmpty) return false;
    if (c.restricted) {
      final sel = c.selection;
      if (sel == null) return false;
      return targets.any((t) {
        final r = c.selectionRuleForProtocol(t.protocol);
        return r != null && r.available;
      });
    }
    return c.hasServices || targets.any((t) => c.routeForProtocol(t.protocol) != null);
  }

  Future<void> _openPreviewFlow(List<StoredLinkInfo> targets) async {
    if (_busy || targets.isEmpty || !_sameSession(_sessionKey)) return;
    if (_choices == null) await _loadChoices();
    if (!mounted || !_sameSession(_sessionKey)) return;
    final choices = _choices;
    if (choices == null) {
      _toast('暂时无法获取下载服务选项，请稍后重试');
      return;
    }

    final single = targets.length == 1;
    final pal = _linksPaletteOf(context);
    final captured = _sessionKey;
    final isRestricted = choices.restricted;

    // Pre-select ONLY protocol route or a single legal service; never guess among multiple services.
    var spec = '';
    if (!isRestricted) {
      final anyRoute = targets.any((t) => choices.routeForProtocol(t.protocol) != null);
      if (anyRoute) {
        spec = 'preferred';
      } else if (choices.services.length == 1) {
        spec = 'service/${choices.services.first.id}';
      }
    }

    List<SelectionDraft> buildDrafts({String? folderKey, String? onceFolderId}) {
      final cleanOnce = onceFolderId?.trim() ?? '';
      final cleanFk = cleanOnce.isEmpty ? folderKey : null;
      final drafts = <SelectionDraft>[];
      for (final item in targets) {
        if (isRestricted) {
          final sel = choices.selection;
          final rule = choices.selectionRuleForProtocol(item.protocol);
          if (sel != null && rule != null && rule.available) {
            drafts.add(SelectionDraft(
              linkId: item.id,
              provider: rule.provider,
              useRoute: false,
              selectionRevision: sel.revision,
              folderKey: cleanFk,
              onceFolderId: cleanOnce.isNotEmpty ? cleanOnce : null,
            ));
          }
        } else if (spec == 'preferred') {
          final route = choices.routeForProtocol(item.protocol);
          if (route != null && route.isNotEmpty) {
            drafts.add(SelectionDraft(
              linkId: item.id,
              provider: route,
              useRoute: true,
              folderKey: cleanFk,
              onceFolderId: cleanOnce.isNotEmpty ? cleanOnce : null,
            ));
          }
        } else if (spec.startsWith('service/')) {
          final sid = spec.substring('service/'.length);
          final svc = choices.serviceById(sid);
          if (svc != null) {
            drafts.add(SelectionDraft(
              linkId: item.id,
              provider: svc.id,
              useRoute: false,
              folderKey: cleanFk,
              onceFolderId: cleanOnce.isNotEmpty ? cleanOnce : null,
            ));
          }
        }
      }
      return drafts;
    }

    var loading = true;
    var confirming = false;
    var historyAcknowledged = false;
    var guardChecked = !single;
    var uncertain = false;
    String? previewErr;
    SelectionPreviewResponse? response;
    String activeFolderKey = '';
    String activeOnceFolderId = '';
    String activeOnceFolderLabel = '';
    int previewSeq = 0;
    StateSetter? sheetChange;
    final sheetKey = Object();
    var closed = false;

    void setSheet(VoidCallback fn) {
      if (closed) return;
      sheetChange != null ? sheetChange!(fn) : fn();
    }

    Future<void> runPreview({
      String? nextFolderKey,
      String? nextOnceFolderId,
      String? nextOnceLabel,
      bool clearOverrides = false,
    }) async {
      final seq = ++previewSeq;
      historyAcknowledged = false;
      var fk = activeFolderKey;
      var onceId = activeOnceFolderId;
      var onceLabel = activeOnceFolderLabel;
      if (nextOnceFolderId != null && nextOnceFolderId.isNotEmpty) {
        fk = '';
        onceId = nextOnceFolderId;
        onceLabel = nextOnceLabel ?? '';
      } else if (clearOverrides) {
        fk = '';
        onceId = '';
        onceLabel = '';
      } else if (nextFolderKey != null) {
        fk = nextFolderKey;
        onceId = '';
        onceLabel = '';
      }
      final drafts = buildDrafts(
        folderKey: (single && onceId.isEmpty) ? fk : null,
        onceFolderId: (single && onceId.isNotEmpty) ? onceId : null,
      );
      if (drafts.isEmpty) {
        setSheet(() {
          activeFolderKey = fk;
          activeOnceFolderId = onceId;
          activeOnceFolderLabel = onceLabel;
          loading = false;
          response = null;
          previewErr = isRestricted
              ? '当前所选链接协议暂无可用授权规则，无法预览。'
              : (spec.isEmpty && choices.services.length > 1
                  ? '请先在上方选择一个下载服务以预览去向。'
                  : '当前所选链接协议暂无可用服务或偏好，请切换接收服务。');
        });
        return;
      }
      setSheet(() {
        activeFolderKey = fk;
        activeOnceFolderId = onceId;
        activeOnceFolderLabel = onceLabel;
        loading = true;
        previewErr = null;
        response = null;
      });
      try {
        final app = AveraAppScope.of(context);
        final res = await app.api.previewDownloads(drafts);
        if (!mounted || closed || seq != previewSeq || !_sameSession(captured)) return;
        final first = res.items.isNotEmpty ? res.items.first : null;
        setSheet(() {
          response = res;
          if (single && onceId.isEmpty && first != null && first.folderKey.isNotEmpty) {
            activeFolderKey = first.folderKey;
          }
          loading = false;
        });
      } catch (_) {
        if (!mounted || closed || seq != previewSeq || !_sameSession(captured)) return;
        setSheet(() {
          loading = false;
          previewErr = '预览去向失败，请稍后重试。';
        });
      }
    }

    if (single) {
      final api = AveraAppScope.of(context).api;
      unawaited(() async {
        final locked = await api.isUncertainDownloadLink(targets.first.id);
        if (!mounted || closed || !_sameSession(captured)) return;
        setSheet(() { uncertain = locked; guardChecked = true; });
      }());
    }
    unawaited(runPreview());

    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: pal.bgRaised,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
      ),
      builder: (sheetCtx) {
        _openOverlays[sheetKey] = sheetCtx;
        final maxH = MediaQuery.sizeOf(sheetCtx).height * 0.86;
        return StatefulBuilder(
          builder: (sheetCtx, change) {
            sheetChange = change;
            final singleItem = single && response != null && response!.items.isNotEmpty
                ? response!.items.first
                : null;
            final canConfirmSingle = single &&
                guardChecked && !uncertain &&
                !loading &&
                !confirming &&
                previewErr == null &&
                singleItem != null &&
                singleItem.canConfirm &&
                singleItem.revision.isNotEmpty;
            final canConfirmHistory = single && !loading && !confirming &&
                guardChecked && !uncertain &&
                previewErr == null && singleItem != null &&
                singleItem.historyObservedAt != null && !singleItem.canConfirm &&
                !singleItem.existing && !targets.first.submitted &&
                singleItem.provider.isNotEmpty && singleItem.intent.service.isNotEmpty &&
                singleItem.intent.folder.isNotEmpty && singleItem.revision.isNotEmpty &&
                historyAcknowledged;

            Future<void> submitSingle() async {
              final targetItem = singleItem;
              if ((!canConfirmSingle && !canConfirmHistory) || targetItem == null || confirming) return;
              final drafts = buildDrafts(
                folderKey: activeOnceFolderId.isEmpty ? activeFolderKey : null,
                onceFolderId: activeOnceFolderId.isNotEmpty ? activeOnceFolderId : null,
              );
              if (drafts.length != 1 || !_sameSession(captured)) return;
              final draft = drafts.first;
              final planRev = targetItem.revision;
              final op = ++_opSeq;
              setSheet(() => confirming = true);
              try {
                final app = AveraAppScope.of(context);
                final res = await app.api.confirmDownloadSelection(
                  draft, planRev, confirmHistory: canConfirmHistory,
                );
                if (!mounted || closed || op != _opSeq || !_sameSession(captured)) return;
                if (sheetCtx.mounted) Navigator.of(sheetCtx).pop();
                if (!res.created) {
                  _toast('下载中心已有记录，保留原选择与排位');
                } else if (res.taskState == 'needs_review') {
                  _toast('发现原交付记录，已留待核实');
                } else {
                  _toast('已加入下载中心，可在队列查看或撤回');
                }
                widget.onChanged?.call();
                unawaited(_load(silent: true));
              } catch (e) {
                if (!mounted || closed || op != _opSeq || !_sameSession(captured)) return;
                final api = AveraAppScope.of(context).api;
                final locked = await api.isUncertainDownloadLink(draft.linkId ?? '');
                if (!mounted || closed || op != _opSeq || !_sameSession(captured)) return;
                if (locked) {
                  setSheet(() { confirming = false; uncertain = true; guardChecked = true; });
                  return;
                }
                if (sheetCtx.mounted) Navigator.of(sheetCtx).pop();
                _toast(e is ApiException && (e.statusCode == 400 || e.statusCode == 403 || e.statusCode == 409 || e.statusCode == 422)
                    ? '规则或目录已变化，请重新核对后预览'
                    : '未确认提交结果，请先在下载中心核对，避免重复提交');
                unawaited(_load(silent: true));
              }
            }

            return ConstrainedBox(
              constraints: BoxConstraints(maxHeight: maxH),
              child: Container(
                decoration: BoxDecoration(
                  color: pal.bgRaised,
                  borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
                  border: const Border(top: BorderSide(color: AveraTokens.strokeHi, width: 0.75)),
                ),
                child: Padding(
                  padding: EdgeInsets.fromLTRB(16, 14, 16, 14 + MediaQuery.viewPaddingOf(sheetCtx).bottom),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              single ? '预览并确认下载' : '去向预览（只读 · ${targets.length} 条）',
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.w700, color: AveraTokens.textPrimary),
                            ),
                          ),
                          IconButton(
                            tooltip: '关闭',
                            color: AveraTokens.textDim,
                            onPressed: confirming ? null : () => Navigator.of(sheetCtx).pop(),
                            icon: const Icon(Icons.close, size: 20),
                          ),
                        ],
                      ),
                      if (single && uncertain) ...[
                        const Text('上次提交结果未明，请先在下载中心和原接收服务核对，避免重复提交。', style: TextStyle(color: AveraTokens.textDim, fontSize: 12)),
                        TextButton(
                          onPressed: confirming ? null : () async {
                            final confirmed = await showDialog<bool>(context: sheetCtx, builder: (dialogCtx) => AlertDialog(
                              title: const Text('解除本条核对限制？'),
                              content: const Text('请确认已核对下载中心和原接收服务。解除限制不会自动发送；之后仍需重新确认提交。'),
                              actions: [
                                TextButton(onPressed: () => Navigator.pop(dialogCtx, false), child: const Text('取消')),
                                TextButton(onPressed: () => Navigator.pop(dialogCtx, true), child: const Text('已核对，解除限制')),
                              ],
                            ));
                            if (confirmed != true || !mounted || closed || !_sameSession(captured)) return;
                            try {
                              await AveraAppScope.of(context).api.clearUncertainDownloadLink(targets.first.id);
                              if (mounted && !closed && _sameSession(captured)) setSheet(() => uncertain = false);
                            } catch (_) { if (mounted && !closed) _toast('解除失败，请稍后重新核对'); }
                          },
                          child: const Text('我已核对，解除限制'),
                        ),
                      ],
                      if (!isRestricted && (choices.routes.isNotEmpty || choices.services.isNotEmpty)) ...[
                        const SizedBox(height: 6),
                        Wrap(
                          spacing: 8,
                          runSpacing: 6,
                          children: [
                            if (targets.any((t) => choices.routeForProtocol(t.protocol) != null))
                              ChoiceChip(
                                showCheckmark: false,
                                label: const Text('按协议偏好'),
                                selected: spec == 'preferred',
                                backgroundColor: pal.card,
                                selectedColor: pal.soft,
                                side: BorderSide(
                                  color: spec == 'preferred' ? pal.ink.withValues(alpha: 0.42) : AveraTokens.stroke,
                                  width: 0.75,
                                ),
                                labelStyle: TextStyle(color: spec == 'preferred' ? pal.ink : AveraTokens.textDim, fontSize: 12),
                                onSelected: confirming
                                    ? null
                                    : (_) {
                                        if (spec == 'preferred') return;
                                        spec = 'preferred';
                                        unawaited(runPreview(clearOverrides: true));
                                      },
                              ),
                            for (final s in choices.services)
                              ChoiceChip(
                                showCheckmark: false,
                                label: Text(s.name, maxLines: 1, overflow: TextOverflow.ellipsis),
                                selected: spec == 'service/${s.id}',
                                backgroundColor: pal.card,
                                selectedColor: pal.soft,
                                side: BorderSide(
                                  color: spec == 'service/${s.id}' ? pal.ink.withValues(alpha: 0.42) : AveraTokens.stroke,
                                  width: 0.75,
                                ),
                                labelStyle: TextStyle(
                                  color: spec == 'service/${s.id}' ? pal.ink : AveraTokens.textDim,
                                  fontSize: 12,
                                ),
                                onSelected: confirming
                                    ? null
                                    : (_) {
                                        final nextSpec = 'service/${s.id}';
                                        if (spec == nextSpec) return;
                                        spec = nextSpec;
                                        unawaited(runPreview(clearOverrides: true));
                                      },
                              ),
                          ],
                        ),
                      ],
                      const SizedBox(height: 10),
                      Flexible(
                        child: SingleChildScrollView(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              if (loading)
                                Padding(
                                  padding: const EdgeInsets.symmetric(vertical: 28),
                                  child: Center(
                                    child: Column(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        CircularProgressIndicator(strokeWidth: 2, color: pal.accent),
                                        const SizedBox(height: 10),
                                        const Text('正在计算最终去向…', style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                                      ],
                                    ),
                                  ),
                                )
                              else if (previewErr != null)
                                Container(
                                  width: double.infinity,
                                  padding: const EdgeInsets.all(12),
                                  decoration: BoxDecoration(
                                    color: AveraTokens.danger.withValues(alpha: 0.12),
                                    borderRadius: BorderRadius.circular(10),
                                    border: Border.all(color: AveraTokens.danger.withValues(alpha: 0.34), width: 0.75),
                                  ),
                                  child: Text(previewErr!, style: const TextStyle(fontSize: 12.5, color: AveraTokens.danger)),
                                )
                              else if (response != null) ...[
                                if (!single) ...[
                                  Container(
                                    width: double.infinity,
                                    padding: const EdgeInsets.all(10),
                                    decoration: BoxDecoration(
                                      color: pal.card,
                                      borderRadius: BorderRadius.circular(10),
                                      border: Border.all(color: AveraTokens.stroke, width: 0.75),
                                    ),
                                    child: const Text(
                                      '多条仅提供只读去向分组预览，不支持批量发起，请返回单条确认。',
                                      style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                                    ),
                                  ),
                                  if (response!.groups.isNotEmpty) ...[
                                    const SizedBox(height: 10),
                                    Wrap(
                                      spacing: 8,
                                      runSpacing: 6,
                                      children: [
                                        for (final g in response!.groups)
                                          _linkPill(
                                            '${_safeText(g.service, fallback: '待定')} · ${_safeText(g.folder, fallback: '未设目录')} (${g.count})',
                                            pal.soft,
                                            pal.ink,
                                            border: pal.ink.withValues(alpha: 0.28),
                                          ),
                                      ],
                                    ),
                                  ],
                                  const SizedBox(height: 10),
                                  for (var i = 0; i < response!.items.length; i++) ...[
                                    if (i > 0) const SizedBox(height: 8),
                                    _intentFactsView(pal, response!.items[i]),
                                  ],
                                ] else if (singleItem != null) ...[
                                  if (singleItem.historyObservedAt != null) ...[
                                    Text('旧记录观察时间：${_fmtSavedTime(singleItem.historyObservedAt!).isEmpty ? '未知' : _fmtSavedTime(singleItem.historyObservedAt!)}\n旧记录服务及目录：未知；请先向原接收服务核对。下方为本次预览去向。',
                                        style: const TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                                    Material(
                                      type: MaterialType.transparency,
                                      child: CheckboxListTile(
                                        contentPadding: EdgeInsets.zero,
                                        value: historyAcknowledged,
                                        onChanged: confirming ? null : (v) => setSheet(() => historyAcknowledged = v == true),
                                        title: const Text('我已核对旧记录，需要重新发送这一条'),
                                      ),
                                    ),
                                  ],
                                  _intentFactsView(pal, singleItem),
                                  if (singleItem.canChooseFolder && singleItem.provider.isNotEmpty) ...[
                                    const SizedBox(height: 10),
                                    Wrap(
                                      spacing: 8,
                                      runSpacing: 6,
                                      crossAxisAlignment: WrapCrossAlignment.center,
                                      children: [
                                        OutlinedButton.icon(
                                          style: OutlinedButton.styleFrom(
                                            visualDensity: VisualDensity.compact,
                                            backgroundColor: pal.cardHi,
                                            foregroundColor: AveraTokens.textPrimary,
                                            side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                                          ),
                                          onPressed: (loading || confirming)
                                              ? null
                                              : () async {
                                                  final svcName = _safeText(
                                                    singleItem.intent.service,
                                                    fallback: singleItem.provider,
                                                  );
                                                  final picked = await showOneOrderFolderPickerSheet(
                                                    sheetCtx,
                                                    providerId: singleItem.provider,
                                                    providerName: svcName,
                                                    title: '只为这次选文件夹',
                                                    subtitle: '仅对当前这一笔生效，不修改任何默认目录。',
                                                    confirmButtonLabel: '使用此文件夹',
                                                  );
                                                  if (picked == null ||
                                                      !mounted ||
                                                      closed ||
                                                      !_sameSession(captured)) {
                                                    return;
                                                  }
                                                  unawaited(runPreview(
                                                    nextOnceFolderId: picked.id,
                                                    nextOnceLabel: picked.path,
                                                  ));
                                                },
                                          icon: const Icon(Icons.folder_open_outlined, size: 15),
                                          label: Text(
                                            activeOnceFolderId.isNotEmpty ? '重选本次文件夹' : '只为这次选文件夹',
                                          ),
                                        ),
                                        if (activeOnceFolderId.isNotEmpty)
                                          TextButton(
                                            style: TextButton.styleFrom(
                                              visualDensity: VisualDensity.compact,
                                              foregroundColor: AveraTokens.textDim,
                                            ),
                                            onPressed: (loading || confirming)
                                                ? null
                                                : () => runPreview(clearOverrides: true),
                                            child: const Text('恢复默认'),
                                          ),
                                      ],
                                    ),
                                    if (activeOnceFolderId.isNotEmpty && activeOnceFolderLabel.isNotEmpty)
                                      Padding(
                                        padding: const EdgeInsets.only(top: 4),
                                        child: Text(
                                          '仅本次使用 $activeOnceFolderLabel（不修改默认目录）',
                                          maxLines: 2,
                                          overflow: TextOverflow.ellipsis,
                                          style: TextStyle(fontSize: 11.5, color: pal.ink),
                                        ),
                                      ),
                                  ],
                                  if (singleItem.destinations.length > 1) ...[
                                    const SizedBox(height: 12),
                                    const Text(
                                      '已设目录预设（切换后重新预览）',
                                      style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                                    ),
                                    const SizedBox(height: 6),
                                    Wrap(
                                      spacing: 8,
                                      runSpacing: 6,
                                      children: [
                                        for (final d in singleItem.destinations)
                                          ChoiceChip(
                                            showCheckmark: false,
                                            label: Text(d.displayText, maxLines: 1, overflow: TextOverflow.ellipsis),
                                            selected: activeOnceFolderId.isEmpty && activeFolderKey == d.key,
                                            backgroundColor: pal.card,
                                            selectedColor: pal.soft,
                                            side: BorderSide(
                                              color: (activeOnceFolderId.isEmpty && activeFolderKey == d.key)
                                                  ? pal.ink.withValues(alpha: 0.42)
                                                  : AveraTokens.stroke,
                                              width: 0.75,
                                            ),
                                            labelStyle: TextStyle(
                                              color: (activeOnceFolderId.isEmpty && activeFolderKey == d.key)
                                                  ? pal.ink
                                                  : AveraTokens.textPrimary,
                                              fontSize: 12,
                                            ),
                                            onSelected: (loading || confirming)
                                                ? null
                                                : (picked) {
                                                    if (!picked ||
                                                        (activeOnceFolderId.isEmpty && activeFolderKey == d.key)) {
                                                      return;
                                                    }
                                                    unawaited(runPreview(nextFolderKey: d.key));
                                                  },
                                          ),
                                      ],
                                    ),
                                  ],
                                  const SizedBox(height: 10),
                                  const Text(
                                    '确认后留出一分钟撤回；若未连账号或未设目录将在原单等候，不自动改投。',
                                    style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                                  ),
                                ],
                              ],
                            ],
                          ),
                        ),
                      ),
                      const SizedBox(height: 12),
                      Wrap(
                        alignment: WrapAlignment.end,
                        spacing: 8,
                        runSpacing: 8,
                        children: [
                          OutlinedButton(
                            style: OutlinedButton.styleFrom(
                              backgroundColor: pal.cardHi,
                              foregroundColor: AveraTokens.textPrimary,
                              side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                            ),
                            onPressed: confirming ? null : () => Navigator.of(sheetCtx).pop(),
                            child: Text(single ? '取消' : '关闭'),
                          ),
                          if (single)
                            FilledButton(
                              style: FilledButton.styleFrom(
                                backgroundColor: pal.accent,
                                foregroundColor: pal.onAccent,
                                disabledBackgroundColor: pal.cardHi,
                                disabledForegroundColor: AveraTokens.textFaint,
                              ),
                              onPressed: (canConfirmSingle || canConfirmHistory) ? submitSingle : null,
                              child: Text(confirming ? '提交中…' : (singleItem?.historyObservedAt != null ? '确认重新加入这一条' : '确认加入下载中心')),
                            ),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
            );
          },
        );
      },
    );

    closed = true;
    sheetChange = null;
    previewSeq++;
    _openOverlays.remove(sheetKey);
  }

  void _runSearch() {
    setState(() {
      _query = _searchCtrl.text.trim();
      _offset = 0;
      _selectedIds.clear();
    });
    unawaited(_load());
  }

  void _goPage(int next) {
    if (_loading || next < 0 || next == _offset) return;
    setState(() {
      _offset = next;
      _selectedIds.clear();
    });
    unawaited(_load());
  }

  @override
  Widget build(BuildContext context) {
    final pal = _linksPaletteOf(context);
    final screenW = MediaQuery.sizeOf(context).width;
    final textScale = MediaQuery.textScalerOf(context).scale(1.0);
    final compactBar = screenW < 340 || textScale >= 1.25 || (screenW / textScale.clamp(1.0, 2.5)) < 320;
    final selectedItems = _items.where((e) => _selectedIds.contains(e.id)).toList(growable: false);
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
          titleSpacing: compactBar ? 4 : null,
          title: const Text('已存链接', maxLines: 1, overflow: TextOverflow.ellipsis),
          actions: [
            compactBar
                ? IconButton(
                    tooltip: '粘贴保存',
                    color: pal.ink,
                    onPressed: _busy ? null : _openManualSaveDialog,
                    icon: const Icon(Icons.add_link_rounded),
                  )
                : TextButton.icon(
                    style: TextButton.styleFrom(foregroundColor: pal.ink),
                    onPressed: _busy ? null : _openManualSaveDialog,
                    icon: const Icon(Icons.add_link_rounded, size: 17),
                    label: const Text('粘贴保存'),
                  ),
            IconButton(
              tooltip: '刷新',
              color: AveraTokens.textDim,
              onPressed: _loading ? null : () => _load(),
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        body: Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 6, 12, 8),
              child: TextField(
                controller: _searchCtrl,
                textInputAction: TextInputAction.search,
                onSubmitted: (_) => _runSearch(),
                style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                decoration: InputDecoration(
                  isDense: true,
                  hintText: '搜索片名、番号或来源',
                  hintStyle: const TextStyle(fontSize: 12.5, color: AveraTokens.textFaint),
                  filled: true,
                  fillColor: pal.card,
                  border: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(10),
                    borderSide: const BorderSide(color: AveraTokens.stroke, width: 0.75),
                  ),
                  enabledBorder: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(10),
                    borderSide: const BorderSide(color: AveraTokens.stroke, width: 0.75),
                  ),
                  prefixIcon: IconButton(
                    tooltip: '搜索',
                    onPressed: _runSearch,
                    icon: const Icon(Icons.search, size: 18, color: AveraTokens.textDim),
                  ),
                  suffixIcon: _query.isNotEmpty
                      ? IconButton(
                          tooltip: '清空',
                          onPressed: () {
                            _searchCtrl.clear();
                            _runSearch();
                          },
                          icon: const Icon(Icons.close, size: 18, color: AveraTokens.textDim),
                        )
                      : null,
                ),
              ),
            ),
            if (_selectedIds.isNotEmpty)
              Container(
                width: double.infinity,
                margin: const EdgeInsets.fromLTRB(12, 0, 12, 8),
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: pal.card,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            '已选 ${_selectedIds.length} / $_kMaxSelectLinks',
                            style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                          ),
                        ),
                        TextButton(
                          style: TextButton.styleFrom(
                            visualDensity: VisualDensity.compact,
                            foregroundColor: AveraTokens.textDim,
                          ),
                          onPressed: _busy ? null : () => setState(() => _selectedIds.clear()),
                          child: const Text('清空'),
                        ),
                      ],
                    ),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      children: [
                        OutlinedButton(
                          style: OutlinedButton.styleFrom(
                            visualDensity: VisualDensity.compact,
                            backgroundColor: pal.cardHi,
                            foregroundColor: AveraTokens.textPrimary,
                            side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                          ),
                          onPressed: _busy ? null : () => _copyLinks(_selectedIds.toList(growable: false)),
                          child: const Text('复制所选'),
                        ),
                        if (_canPreviewAny(selectedItems))
                          OutlinedButton(
                            style: OutlinedButton.styleFrom(
                              visualDensity: VisualDensity.compact,
                              backgroundColor: pal.soft,
                              foregroundColor: pal.ink,
                              side: BorderSide(color: pal.ink.withValues(alpha: 0.35), width: 0.75),
                            ),
                            onPressed: _busy ? null : () => _openPreviewFlow(selectedItems),
                            child: Text(selectedItems.length == 1 ? '预览下载' : '预览去向'),
                          ),
                        OutlinedButton(
                          style: OutlinedButton.styleFrom(
                            visualDensity: VisualDensity.compact,
                            backgroundColor: AveraTokens.danger.withValues(alpha: 0.08),
                            foregroundColor: AveraTokens.danger,
                            side: BorderSide(color: AveraTokens.danger.withValues(alpha: 0.4), width: 0.75),
                          ),
                          onPressed: _busy ? null : () => _removeLinks(_selectedIds.toList(growable: false)),
                          child: const Text('移除所选'),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            if (_loading && _items.isNotEmpty)
              LinearProgressIndicator(
                minHeight: 2,
                backgroundColor: pal.cardHi,
                valueColor: AlwaysStoppedAnimation<Color>(pal.accent),
              ),
            Expanded(
              child: RefreshIndicator(
                color: pal.accent,
                onRefresh: () => _load(silent: true),
                child: _buildBody(pal),
              ),
            ),
            if (_err == null && (_total > _kLinksPageSize || _offset > 0)) _buildPager(pal),
          ],
        ),
      ),
    );
  }

  Widget _buildBody(AveraPalette pal) {
    if (_loading && _items.isEmpty) {
      return Center(child: CircularProgressIndicator(color: pal.accent));
    }
    if (_err != null) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 72, 24, 24),
        children: [
          Text(_err!, textAlign: TextAlign.center, style: const TextStyle(fontSize: 14, color: AveraTokens.textDim)),
          const SizedBox(height: 12),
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
      );
    }
    if (_items.isEmpty) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 72, 24, 24),
        children: [
          const Text(
            '还没有保存的链接',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
          ),
          const SizedBox(height: 6),
          const Text(
            '可先粘贴一条磁力或 ED2K 链接，或在发现订阅池保存备选链接；未装下载器也能随时复制。',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim),
          ),
          const SizedBox(height: 14),
          Center(
            child: FilledButton.icon(
              style: FilledButton.styleFrom(backgroundColor: pal.accent, foregroundColor: pal.onAccent),
              onPressed: _busy ? null : _openManualSaveDialog,
              icon: const Icon(Icons.add_link_rounded, size: 17),
              label: const Text('粘贴保存'),
            ),
          ),
        ],
      );
    }
    return ListView.separated(
      physics: const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(12, 2, 12, 16),
      itemCount: _items.length,
      separatorBuilder: (_, __) => const SizedBox(height: 8),
      itemBuilder: (_, idx) => _buildCard(pal, _items[idx]),
    );
  }

  Widget _buildCard(AveraPalette pal, StoredLinkInfo item) {
    final selected = _selectedIds.contains(item.id);
    final title = _safeText(item.displayTitle, fallback: '未命名资源');
    final number = _safeText(item.number);
    final source = _safeText(item.source);
    final timeText = _fmtSavedTime(item.createdAt);
    final canPreview = _canPreviewAny([item]);

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: selected ? pal.soft.withValues(alpha: 0.6) : pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: selected ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
          width: selected ? 0.9 : 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              InkWell(
                onTap: _busy ? null : () => _toggleSelect(item.id),
                borderRadius: BorderRadius.circular(12),
                child: Padding(
                  padding: const EdgeInsets.only(right: 8, top: 1, bottom: 4),
                  child: Icon(
                    selected ? Icons.check_circle : Icons.radio_button_unchecked,
                    size: 20,
                    color: selected ? pal.ink : AveraTokens.textFaint,
                  ),
                ),
              ),
              Expanded(
                child: Text(
                  title,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              if (number.isNotEmpty && number != title)
                _linkPill(number, pal.cardHi, pal.ink, border: AveraTokens.stroke),
              _linkPill(item.protocol == 'ed2k' ? 'ED2K' : '磁力', pal.cardHi, AveraTokens.textDim, border: AveraTokens.stroke),
              if (item.submitted)
                _linkPill('已提交下载', pal.soft, pal.ink, border: pal.ink.withValues(alpha: 0.28)),
              for (final m in item.marks)
                if (_safeText(m).isNotEmpty)
                  _linkPill(_safeText(m), pal.cardHi, AveraTokens.textDim, border: AveraTokens.stroke),
            ],
          ),
          if (source.isNotEmpty || timeText.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              [if (source.isNotEmpty) source, if (timeText.isNotEmpty) timeText].join(' · '),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
            ),
          ],
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              OutlinedButton(
                style: OutlinedButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  backgroundColor: pal.cardHi,
                  foregroundColor: AveraTokens.textPrimary,
                  side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
                ),
                onPressed: _busy ? null : () => _copyLinks([item.id], launch: true),
                child: const Text('用本机应用打开'),
              ),
              OutlinedButton(
                onPressed: _busy ? null : () => _copyLinks([item.id]),
                child: const Text('复制'),
              ),
              if (canPreview)
                OutlinedButton(
                  style: OutlinedButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    backgroundColor: pal.soft,
                    foregroundColor: pal.ink,
                    side: BorderSide(color: pal.ink.withValues(alpha: 0.35), width: 0.75),
                  ),
                  onPressed: _busy ? null : () => _openPreviewFlow([item]),
                  child: const Text('预览下载'),
                ),
              OutlinedButton(
                style: OutlinedButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  backgroundColor: AveraTokens.danger.withValues(alpha: 0.08),
                  foregroundColor: AveraTokens.danger,
                  side: BorderSide(color: AveraTokens.danger.withValues(alpha: 0.4), width: 0.75),
                ),
                onPressed: _busy ? null : () => _removeLinks([item.id]),
                child: const Text('移除'),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildPager(AveraPalette pal) {
    final pages = ((_total + _kLinksPageSize - 1) ~/ _kLinksPageSize).clamp(1, 999999);
    final page = (_offset ~/ _kLinksPageSize) + 1;
    final btnStyle = OutlinedButton.styleFrom(
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );
    return SafeArea(
      top: false,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
        decoration: const BoxDecoration(border: Border(top: BorderSide(color: AveraTokens.stroke, width: 0.75))),
        child: Row(
          children: [
            OutlinedButton(
              style: btnStyle,
              onPressed: _offset > 0 && !_loading ? () => _goPage((_offset - _kLinksPageSize).clamp(0, _total)) : null,
              child: const Text('上一页'),
            ),
            Expanded(
              child: Text(
                '$page / $pages 页',
                textAlign: TextAlign.center,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: AveraTokens.textDim, fontSize: 13),
              ),
            ),
            OutlinedButton(
              style: btnStyle,
              onPressed: _offset + _kLinksPageSize < _total && !_loading ? () => _goPage(_offset + _kLinksPageSize) : null,
              child: const Text('下一页'),
            ),
          ],
        ),
      ),
    );
  }
}
