import 'package:flutter/material.dart';

import '../core/app_state.dart';
import '../core/phone_update.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

class PhoneUpdateCard extends StatefulWidget {
  const PhoneUpdateCard({super.key, this.margin = EdgeInsets.zero});

  final EdgeInsetsGeometry margin;

  @override
  State<PhoneUpdateCard> createState() => _PhoneUpdateCardState();
}

class _PhoneUpdateCardState extends State<PhoneUpdateCard> {
  final PhoneUpdateController _controller = PhoneUpdateController();
  String _lastSession = '';
  String _expandedNotesKey = '';
  bool _expanded = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final api = AveraAppScope.of(context).api;
    final session = api.sessionKey;
    if (_lastSession != session) {
      _lastSession = session;
      _expandedNotesKey = '';
    }
    _controller.bind(api);
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  String _formatBytes(int bytes) {
    final safe = bytes < 0 ? 0 : bytes;
    if (safe < 1024) return '$safe B';
    if (safe < 1024 * 1024) return '${(safe / 1024).toStringAsFixed(1)} KB';
    if (safe < 1024 * 1024 * 1024) {
      return '${(safe / (1024 * 1024)).toStringAsFixed(1)} MB';
    }
    return '${(safe / (1024 * 1024 * 1024)).toStringAsFixed(2)} GB';
  }

  Widget _txt(
    String text, {
    double size = 12,
    Color color = AveraTokens.textDim,
    FontWeight? weight,
  }) {
    return Text(
      text,
      softWrap: true,
      style: TextStyle(
        fontSize: size,
        height: 1.4,
        fontWeight: weight,
        color: color,
      ),
    );
  }

  Widget _box(Color bg, Color border, List<Widget> children) {
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(top: 10),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(AveraTokens.rDefault),
        border: Border.all(color: border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (var i = 0; i < children.length; i++) ...[
            if (i > 0) const SizedBox(height: 6),
            children[i],
          ],
        ],
      ),
    );
  }

  Widget _primaryButton(
    String label,
    AveraPalette pal,
    VoidCallback? onPressed,
  ) {
    return FilledButton(
      style: FilledButton.styleFrom(
        backgroundColor: pal.accent,
        foregroundColor: pal.onAccent,
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        minimumSize: const Size(44, 40),
        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AveraTokens.rDefault),
        ),
      ),
      onPressed: onPressed,
      child: Text(
        label,
        softWrap: true,
        style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600),
      ),
    );
  }

  Widget _secondaryButton(
    String label,
    Color color,
    Color borderColor,
    VoidCallback? onPressed,
  ) {
    return OutlinedButton(
      style: OutlinedButton.styleFrom(
        foregroundColor: color,
        side: BorderSide(color: borderColor),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        minimumSize: const Size(44, 40),
        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AveraTokens.rDefault),
        ),
      ),
      onPressed: onPressed,
      child: Text(
        label,
        softWrap: true,
        style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600),
      ),
    );
  }

  (String, Color) _collapsedSubtitle(AveraPalette pal) {
    final local = _controller.localLabel.trim();
    final target = _controller.targetLabel.trim();
    final busy = _controller.busy;
    final total = _controller.total;
    final received = _controller.received < 0 ? 0 : _controller.received;
    final base = local.isNotEmpty ? local : '这台手机上的应用';
    if (_expanded) return (base, AveraTokens.textDim);

    if (busy) {
      if (total > 0) {
        final pct = ((received / total).clamp(0.0, 1.0).toDouble() * 100)
            .floor();
        return ('$base · 正在下载 $pct%', pal.ink);
      }
      return ('$base · 处理中…', pal.ink);
    }
    if (target.isNotEmpty) {
      return ('$base · $target', pal.ink);
    }
    return (base, AveraTokens.textFaint);
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);

    return ListenableBuilder(
      listenable: _controller,
      builder: (context, _) {
        if (!_controller.visible) return const SizedBox.shrink();

        final message = _controller.message.trim();
        final target = _controller.targetLabel.trim();
        final notes = _controller.notes.trim();
        final busy = _controller.busy;
        final canCheck = _controller.canCheck;
        final canSave = _controller.canSave;
        final canCancel = _controller.canCancel;
        final total = _controller.total;
        final received = _controller.received < 0 ? 0 : _controller.received;
        final hasRatio = busy && total > 0;
        final double? progressValue = hasRatio
            ? (received / total).clamp(0.0, 1.0).toDouble()
            : null;

        final notesKey = notes.isEmpty ? '' : '$target\n$notes';
        final showNotes = notesKey.isNotEmpty && _expandedNotesKey == notesKey;
        final hasCandidate = target.isNotEmpty || notes.isNotEmpty || canSave;
        final (subText, subColor) = _collapsedSubtitle(pal);

        String progressLabel = '';
        if (hasRatio) {
          final pct = (progressValue! * 100).floor();
          progressLabel =
              '已下载 ${_formatBytes(received)} / ${_formatBytes(total)}（$pct%）';
        } else if (busy && received > 0) {
          progressLabel = '已接收 ${_formatBytes(received)}（总大小未知）';
        }

        final actions = <Widget>[
          if (canSave)
            _primaryButton('下载并验证安装包', pal, () {
              if (_controller.canSave) _controller.save();
            }),
          if (canCheck)
            canSave
                ? _secondaryButton('检查应用更新', pal.ink, AveraTokens.strokeHi, () {
                    if (_controller.canCheck) _controller.check();
                  })
                : _primaryButton('检查应用更新', pal, () {
                    if (_controller.canCheck) _controller.check();
                  }),
        ];

        final card = Material(
          color: pal.card,
          clipBehavior: Clip.antiAlias,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(14),
            side: const BorderSide(color: AveraTokens.stroke),
          ),
          child: ExpansionTile(
            shape: const Border(),
            collapsedShape: const Border(),
            iconColor: pal.ink,
            collapsedIconColor: AveraTokens.textFaint,
            tilePadding: const EdgeInsets.symmetric(
              horizontal: 14,
              vertical: 2,
            ),
            childrenPadding: const EdgeInsets.fromLTRB(14, 0, 14, 14),
            expandedCrossAxisAlignment: CrossAxisAlignment.start,
            title: _txt('手机应用更新', size: 14, color: AveraTokens.textPrimary),
            subtitle: _txt(subText, size: 12, color: subColor),
            onExpansionChanged: (value) => setState(() => _expanded = value),
            children: [
              if (busy) ...[
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(AveraTokens.rPill),
                    child: LinearProgressIndicator(
                      value: progressValue,
                      color: pal.accent,
                      backgroundColor: pal.cardHi,
                    ),
                  ),
                ),
                Wrap(
                  spacing: 10,
                  runSpacing: 6,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    _txt(
                      progressLabel.isNotEmpty ? progressLabel : message,
                      size: 12,
                      color: pal.ink,
                      weight: FontWeight.w600,
                    ),
                    if (canCancel)
                      _secondaryButton(
                        '取消',
                        pal.ink,
                        AveraTokens.strokeHi,
                        _controller.cancel,
                      ),
                  ],
                ),
              ],
              if (!busy && !hasCandidate && message.isNotEmpty)
                _box(pal.cardHi, AveraTokens.stroke, [
                  _txt(message, size: 12, color: AveraTokens.textPrimary),
                ])
              else if (!busy && !hasCandidate && canCheck)
                _txt('只更新这台手机上的应用，服务器保持原版本。'),
              if (hasCandidate && !busy)
                _box(pal.cardHi, AveraTokens.stroke, [
                  if (target.isNotEmpty)
                    _txt(
                      target,
                      size: 13,
                      color: AveraTokens.textPrimary,
                      weight: FontWeight.w600,
                    ),
                  if (message.isNotEmpty)
                    _txt(message, size: 12, color: AveraTokens.textPrimary),
                  if (notes.isNotEmpty) ...[
                    TextButton(
                      style: TextButton.styleFrom(
                        foregroundColor: pal.ink,
                        padding: const EdgeInsets.symmetric(
                          horizontal: 8,
                          vertical: 6,
                        ),
                        minimumSize: const Size(44, 36),
                        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                      ),
                      onPressed: () {
                        setState(() {
                          _expandedNotesKey = showNotes ? '' : notesKey;
                        });
                      },
                      child: Text(
                        showNotes ? '收起更新说明' : '查看更新说明',
                        softWrap: true,
                        style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                    if (showNotes)
                      _txt(notes, size: 12, color: AveraTokens.textDim),
                  ],
                  if (canSave)
                    _txt(
                      '验证后选择保存位置。等播放结束，再打开安装包确认更新。',
                      size: 11.5,
                      color: AveraTokens.textDim,
                    ),
                ]),
              if (actions.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: Wrap(spacing: 8, runSpacing: 8, children: actions),
                ),
            ],
          ),
        );

        if (widget.margin == EdgeInsets.zero) return card;
        return Padding(padding: widget.margin, child: card);
      },
    );
  }
}
