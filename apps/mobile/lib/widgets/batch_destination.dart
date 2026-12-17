import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart' show SchedulerPhase;

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'one_order_folder.dart';

AveraPalette _batchPaletteOf(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<AveraThemeScope>()?.notifier?.palette ??
    AveraTokens.paletteOf(AveraTokens.defaultThemeKey);

String _batchStateLabel(String raw) => switch (raw.trim().toLowerCase()) {
      'ready' => '可用',
      'waiting_login' => '待登录',
      'waiting_destination' => '待选文件夹',
      'waiting_quota' => '额度不足（将等候）',
      'waiting_space' => '空间不足（将等候）',
      'unavailable' => '暂不可用',
      _ => '',
    };

class BatchDestinationSection extends StatefulWidget {
  const BatchDestinationSection({
    super.key,
    required this.choices,
    required this.sessionKey,
    required this.onChanged,
    this.disabled = false,
  });

  final List<BatchChoiceInfo> choices;
  final String sessionKey;
  final Future<void> Function() onChanged;
  final bool disabled;

  @override
  State<BatchDestinationSection> createState() => _BatchDestinationSectionState();
}

class _BatchDestinationSectionState extends State<BatchDestinationSection>
    with WidgetsBindingObserver {
  int _seq = 0;
  bool _appResumed = true;
  bool _sheetOpen = false;
  BuildContext? _sheetCtx;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didUpdateWidget(covariant BatchDestinationSection oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.sessionKey != widget.sessionKey) {
      _dismissTransient();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    if (_appResumed != resumed) {
      setState(() => _appResumed = resumed);
    }
    if (!resumed) _dismissTransient();
  }

  @override
  void dispose() {
    _seq++;
    _sheetCtx = null;
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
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

  void _dismissTransient() {
    _seq++;
    _removeRouteSafe(_sheetCtx);
    _sheetCtx = null;
    _sheetOpen = false;
  }

  bool _sameSession(String captured) {
    if (!mounted || !_appResumed || widget.sessionKey != captured) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && app.api.hasAuth && app.role.trim().toLowerCase() != 'demo';
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(msg)));
  }

  Future<void> _openChoiceSheet(BatchChoiceInfo item) async {
    if (widget.disabled || _sheetOpen || !_appResumed) return;
    final captured = widget.sessionKey;
    if (!_sameSession(captured)) return;

    final pal = _batchPaletteOf(context);
    final selectedOpt = item.optionByProvider(item.selected);
    var pickedProvider =
        (item.selected.isNotEmpty && selectedOpt != null && selectedOpt.available)
            ? item.selected
            : '';
    var pickedDuration = item.duration == 'always' ? 'always' : 'next';
    var saving = false;
    String? inlineErr;
    var closed = false;
    StateSetter? sheetChange;

    void setSheet(VoidCallback fn) {
      if (closed) return;
      sheetChange != null ? sheetChange!(fn) : fn();
    }

    Future<void> submitChoice(BuildContext sheetCtx, String provider, String duration) async {
      if (saving || !_sameSession(captured)) return;
      final cleanProv = provider.trim();
      final cleanDur = cleanProv.isEmpty ? 'next' : (duration == 'always' ? 'always' : 'next');
      if (cleanProv.isNotEmpty) {
        final opt = item.optionByProvider(cleanProv);
        if (opt == null || !opt.available) return;
      }
      final seq = ++_seq;
      setSheet(() {
        saving = true;
        inlineErr = null;
      });
      try {
        final app = AveraAppScope.of(context);
        await app.api.setDownloadBatchChoice(
          id: item.id,
          revision: item.revision,
          provider: cleanProv,
          duration: cleanDur,
        );
        if (!mounted || closed || seq != _seq || !_sameSession(captured)) return;
        if (sheetCtx.mounted) Navigator.of(sheetCtx).pop();
        _toast(cleanProv.isEmpty ? '已恢复默认路线' : '已更新下一批接收网盘');
        unawaited(widget.onChanged());
      } catch (e) {
        if (!mounted || closed || seq != _seq || !_sameSession(captured)) return;
        final code = e is ApiException ? e.statusCode : 0;
        if (code == 403) {
          if (sheetCtx.mounted) Navigator.of(sheetCtx).pop();
          _toast('当前账号无权修改此项');
          unawaited(widget.onChanged());
          return;
        }
        if (code == 401) {
          if (sheetCtx.mounted) Navigator.of(sheetCtx).pop();
          _toast('登录状态已失效，请重新登录');
          return;
        }
        if (code == 409) {
          setSheet(() {
            saving = false;
            inlineErr = '批次配置已更新，请关闭后刷新列表再选。';
          });
          unawaited(widget.onChanged());
          return;
        }
        setSheet(() {
          saving = false;
          inlineErr = '未确认保存结果，请稍后重试。';
        });
      }
    }

    _sheetOpen = true;
    try {
      await showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        backgroundColor: pal.bgRaised,
        shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
        ),
        builder: (sheetCtx) {
          _sheetCtx = sheetCtx;
          final maxH = MediaQuery.sizeOf(sheetCtx).height * 0.85;
          final label = safeDownloadText(item.label, fallback: '版本更新批次');
          final defaultText = safeDownloadText(item.defaultText, fallback: '默认路线');
          final secBtn = OutlinedButton.styleFrom(
            visualDensity: VisualDensity.compact,
            backgroundColor: pal.cardHi,
            foregroundColor: AveraTokens.textPrimary,
            side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
          );
          return StatefulBuilder(
            builder: (sheetCtx, change) {
              sheetChange = change;
              final chosenOpt = pickedProvider.isNotEmpty
                  ? item.optionByProvider(pickedProvider)
                  : null;
              final canConfirm = !saving &&
                  (pickedProvider.isEmpty
                      ? (item.selected.isNotEmpty || item.blocked)
                      : (chosenOpt != null && chosenOpt.available));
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
                      14 + MediaQuery.viewPaddingOf(sheetCtx).bottom,
                    ),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Row(
                          children: [
                            Expanded(
                              child: Text(
                                '选网盘 · $label',
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 15.5,
                                  fontWeight: FontWeight.w700,
                                  color: AveraTokens.textPrimary,
                                ),
                              ),
                            ),
                            IconButton(
                              tooltip: '关闭',
                              color: AveraTokens.textDim,
                              onPressed: saving ? null : () => Navigator.of(sheetCtx).pop(),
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
                                Container(
                                  width: double.infinity,
                                  padding: const EdgeInsets.all(10),
                                  decoration: BoxDecoration(
                                    color: pal.card,
                                    borderRadius: BorderRadius.circular(10),
                                    border: Border.all(
                                      color: item.blocked
                                          ? AveraTokens.gold.withValues(alpha: 0.38)
                                          : AveraTokens.stroke,
                                      width: 0.75,
                                    ),
                                  ),
                                  child: Text(
                                    item.blocked
                                        ? '原选网盘当前不可用，请重新选择网盘或恢复默认。选定后不会转交另一家，无额度时会原单等候。'
                                        : '只影响新任务，额度不足会等，不换网盘。选「仅下一批」时，有新任务入队才算一批。',
                                    style: TextStyle(
                                      fontSize: 12,
                                      height: 1.4,
                                      color: item.blocked ? AveraTokens.gold : AveraTokens.textDim,
                                    ),
                                  ),
                                ),
                                const SizedBox(height: 10),
                                _optionTile(
                                  pal: pal,
                                  selected: pickedProvider.isEmpty,
                                  enabled: !saving,
                                  title: '跟随默认',
                                  subtitle: defaultText,
                                  onTap: () => change(() {
                                    pickedProvider = '';
                                    pickedDuration = 'next';
                                    inlineErr = null;
                                  }),
                                ),
                                for (final opt in item.options) ...[
                                  const SizedBox(height: 6),
                                  _optionTile(
                                    pal: pal,
                                    selected: pickedProvider == opt.provider,
                                    enabled: !saving && opt.available,
                                    title: safeDownloadText(opt.name, fallback: opt.provider),
                                    subtitle: _optionSubtitle(opt),
                                    unavailable: !opt.available,
                                    onTap: () => change(() {
                                      pickedProvider = opt.provider;
                                      inlineErr = null;
                                    }),
                                  ),
                                ],
                                if (pickedProvider.isNotEmpty) ...[
                                  const SizedBox(height: 12),
                                  const Text(
                                    '生效范围',
                                    style: TextStyle(
                                      fontSize: 12,
                                      fontWeight: FontWeight.w600,
                                      color: AveraTokens.textDim,
                                    ),
                                  ),
                                  const SizedBox(height: 6),
                                  Wrap(
                                    spacing: 8,
                                    runSpacing: 6,
                                    children: [
                                      for (final d in const [('next', '仅下一批'), ('always', '以后每一批')])
                                        ChoiceChip(
                                          showCheckmark: false,
                                          label: Text(d.$2),
                                          selected: pickedDuration == d.$1,
                                          backgroundColor: pal.card,
                                          selectedColor: pal.soft,
                                          side: BorderSide(
                                            color: pickedDuration == d.$1
                                                ? pal.ink.withValues(alpha: 0.42)
                                                : AveraTokens.stroke,
                                            width: 0.75,
                                          ),
                                          labelStyle: TextStyle(
                                            fontSize: 12,
                                            color: pickedDuration == d.$1
                                                ? pal.ink
                                                : AveraTokens.textPrimary,
                                          ),
                                          onSelected: saving
                                              ? null
                                              : (_) => change(() => pickedDuration = d.$1),
                                        ),
                                    ],
                                  ),
                                ],
                                if (inlineErr != null) ...[
                                  const SizedBox(height: 10),
                                  Text(
                                    inlineErr!,
                                    style: const TextStyle(fontSize: 12, color: AveraTokens.danger),
                                  ),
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
                              style: secBtn,
                              onPressed: saving ? null : () => Navigator.of(sheetCtx).pop(),
                              child: const Text('取消'),
                            ),
                            if (item.selected.isNotEmpty || item.blocked)
                              OutlinedButton(
                                style: secBtn,
                                onPressed: saving
                                    ? null
                                    : () => submitChoice(sheetCtx, '', 'next'),
                                child: const Text('恢复默认'),
                              ),
                            FilledButton(
                              style: FilledButton.styleFrom(
                                backgroundColor: pal.accent,
                                foregroundColor: pal.onAccent,
                                disabledBackgroundColor: pal.cardHi,
                                disabledForegroundColor: AveraTokens.textFaint,
                              ),
                              onPressed: canConfirm
                                  ? () => submitChoice(sheetCtx, pickedProvider, pickedDuration)
                                  : null,
                              child: Text(saving ? '保存中…' : '确认设置'),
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
    } finally {
      closed = true;
      _sheetOpen = false;
      _sheetCtx = null;
    }
  }

  String _optionSubtitle(BatchChoiceOption opt) {
    final folder = safeDownloadText(opt.folder, fallback: '未选文件夹');
    final reason = safeDownloadText(opt.reason);
    final st = _batchStateLabel(opt.state);
    return <String>[
      folder,
      if (st.isNotEmpty && !opt.available) st,
      if (reason.isNotEmpty) reason,
    ].join(' · ');
  }

  Widget _optionTile({
    required AveraPalette pal,
    required bool selected,
    required bool enabled,
    required String title,
    required String subtitle,
    bool unavailable = false,
    required VoidCallback onTap,
  }) {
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
        onTap: enabled ? onTap : null,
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
                      : (unavailable ? AveraTokens.textFaint : AveraTokens.textDim),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                        color: unavailable ? AveraTokens.textFaint : AveraTokens.textPrimary,
                      ),
                    ),
                    if (subtitle.isNotEmpty) ...[
                      const SizedBox(height: 2),
                      Text(
                        subtitle,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 11.5,
                          color: unavailable ? AveraTokens.gold : AveraTokens.textDim,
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

  String _summaryLine(BatchChoiceInfo item) {
    if (item.blocked) return '下一批：待重新选择（原选网盘暂不可用）';
    if (item.selected.isNotEmpty) {
      final opt = item.optionByProvider(item.selected);
      final target = formatServiceFolderLine(
        service: opt?.name ?? item.selected,
        folder: opt?.folder ?? '',
      );
      final durText = item.duration == 'always' ? '以后每批' : '仅下一批';
      return '下一批：$target（$durText）';
    }
    final def = safeDownloadText(item.defaultText, fallback: '默认路线');
    return '下一批：$def';
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!_appResumed ||
        !TickerMode.of(context) ||
        !app.isLoggedIn ||
        !app.api.hasAuth ||
        app.role.trim().toLowerCase() == 'demo' ||
        widget.choices.isEmpty) {
      return const SizedBox.shrink();
    }
    final pal = _batchPaletteOf(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
      child: Column(
        children: [
          for (var i = 0; i < widget.choices.length; i++) ...[
            if (i > 0) const SizedBox(height: 6),
            _buildEntryCard(pal, widget.choices[i]),
          ],
        ],
      ),
    );
  }

  Widget _buildEntryCard(AveraPalette pal, BatchChoiceInfo item) {
    final label = safeDownloadText(item.label, fallback: '自动更新批次');
    final mark = safeDownloadText(item.targetMark);
    final summary = _summaryLine(item);
    final last = item.last;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 9),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: item.blocked ? AveraTokens.gold.withValues(alpha: 0.4) : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: LayoutBuilder(
        builder: (_, box) => Wrap(
          spacing: 10,
          runSpacing: 8,
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            ConstrainedBox(
              constraints: BoxConstraints(maxWidth: box.maxWidth),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Wrap(
                    spacing: 6,
                    runSpacing: 4,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      Text(
                        label,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                          color: AveraTokens.textPrimary,
                        ),
                      ),
                      if (mark.isNotEmpty && !label.contains(mark))
                        Container(
                          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1.5),
                          decoration: BoxDecoration(
                            color: pal.cardHi,
                            borderRadius: BorderRadius.circular(5),
                            border: Border.all(color: AveraTokens.stroke, width: 0.6),
                          ),
                          child: Text(
                            mark,
                            style: const TextStyle(fontSize: 10.5, color: AveraTokens.textDim),
                          ),
                        ),
                      if (item.blocked)
                        Container(
                          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1.5),
                          decoration: BoxDecoration(
                            color: AveraTokens.gold.withValues(alpha: 0.14),
                            borderRadius: BorderRadius.circular(5),
                            border: Border.all(
                              color: AveraTokens.gold.withValues(alpha: 0.36),
                              width: 0.6,
                            ),
                          ),
                          child: const Text(
                            '待重选',
                            style: TextStyle(fontSize: 10.5, color: AveraTokens.gold),
                          ),
                        ),
                    ],
                  ),
                  const SizedBox(height: 3),
                  Text(
                    summary,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 12,
                      color: item.blocked ? AveraTokens.gold : AveraTokens.textDim,
                    ),
                  ),
                  if (last != null) ...[
                    const SizedBox(height: 2),
                    Text(
                      '上次选择的${safeDownloadText(last.name)} 已排队 ${last.count} 笔（不算已下载）',
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                    ),
                  ],
                ],
              ),
            ),
            OutlinedButton(
              style: OutlinedButton.styleFrom(
                visualDensity: VisualDensity.compact,
                backgroundColor: item.blocked ? pal.soft : pal.cardHi,
                foregroundColor: item.blocked ? pal.ink : AveraTokens.textPrimary,
                side: BorderSide(
                  color: item.blocked ? pal.ink.withValues(alpha: 0.4) : AveraTokens.strokeHi,
                  width: 0.75,
                ),
              ),
              onPressed: widget.disabled ? null : () => _openChoiceSheet(item),
              child: const Text('选网盘'),
            ),
          ],
        ),
      ),
    );
  }
}
