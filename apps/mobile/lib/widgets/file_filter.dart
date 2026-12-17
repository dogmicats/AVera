import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/browse_options.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'list_sheets.dart';

const int _kBytesPerMiB = 1024 * 1024;
const int _kMaxInputInt = 100000000;

const List<ChipOption> _kKnownOptions = [
  ChipOption('', '不限'),
  ChipOption('yes', '已知'),
  ChipOption('no', '未知'),
];

class FileFilterState {
  const FileFilterState({
    this.sizeKnown = '',
    this.minMib,
    this.maxMib,
    this.durationKnown = '',
    this.minMinutes,
    this.maxMinutes,
  });

  final String sizeKnown;
  final int? minMib;
  final int? maxMib;
  final String durationKnown;
  final int? minMinutes;
  final int? maxMinutes;

  bool get hasSize => sizeKnown.isNotEmpty || minMib != null || maxMib != null;
  bool get hasDuration =>
      durationKnown.isNotEmpty || minMinutes != null || maxMinutes != null;
  int get activeCount => (hasSize ? 1 : 0) + (hasDuration ? 1 : 0);
  bool get isEmpty => activeCount == 0;

  Map<String, String> toQueryParams() {
    final out = <String, String>{};
    if (sizeKnown == 'yes' || sizeKnown == 'no') {
      out['file_size_known'] = sizeKnown;
    }
    if (sizeKnown != 'no') {
      if (minMib != null && minMib! > 0) {
        out['file_min_bytes'] = '${minMib! * _kBytesPerMiB}';
      }
      if (maxMib != null && maxMib! > 0) {
        out['file_max_bytes'] = '${maxMib! * _kBytesPerMiB}';
      }
    }
    if (durationKnown == 'yes' || durationKnown == 'no') {
      out['file_duration_known'] = durationKnown;
    }
    if (durationKnown != 'no') {
      if (minMinutes != null && minMinutes! > 0) {
        out['file_min_seconds'] = '${minMinutes! * 60}';
      }
      if (maxMinutes != null && maxMinutes! > 0) {
        out['file_max_seconds'] = '${maxMinutes! * 60}';
      }
    }
    return out;
  }

  String get summary {
    String bounds(int? min, int? max) {
      if (min == null) return '≤ $max';
      if (max == null) return '≥ $min';
      return '$min–$max';
    }
    final parts = <String>[];
    if (sizeKnown == 'no') {
      parts.add('大小未知');
    } else if (minMib != null || maxMib != null) {
      parts.add('大小 ${bounds(minMib, maxMib)} MiB');
    } else if (sizeKnown == 'yes') {
      parts.add('大小已知');
    }
    if (durationKnown == 'no') {
      parts.add('时长未知');
    } else if (minMinutes != null || maxMinutes != null) {
      parts.add('时长 ${bounds(minMinutes, maxMinutes)} 分');
    } else if (durationKnown == 'yes') {
      parts.add('时长已知');
    }
    return parts.join(' · ');
  }

  @override
  bool operator ==(Object other) =>
      other is FileFilterState &&
      other.sizeKnown == sizeKnown &&
      other.minMib == minMib &&
      other.maxMib == maxMib &&
      other.durationKnown == durationKnown &&
      other.minMinutes == minMinutes &&
      other.maxMinutes == maxMinutes;

  @override
  int get hashCode => Object.hash(
        sizeKnown,
        minMib,
        maxMib,
        durationKnown,
        minMinutes,
        maxMinutes,
      );
}

class FileFilterSection extends StatefulWidget {
  const FileFilterSection({
    super.key,
    required this.initial,
    required this.onApply,
  });

  final FileFilterState initial;
  final ValueChanged<FileFilterState> onApply;

  @override
  State<FileFilterSection> createState() => FileFilterSectionState();
}

class FileFilterSectionState extends State<FileFilterSection> {
  late bool _expanded;
  late String _sizeKnown;
  late String _durKnown;
  late FileFilterState _applied;
  late final TextEditingController _minMibCtrl;
  late final TextEditingController _maxMibCtrl;
  late final TextEditingController _minMinCtrl;
  late final TextEditingController _maxMinCtrl;
  String _error = '';

  @override
  void initState() {
    super.initState();
    _applied = widget.initial;
    _expanded = !widget.initial.isEmpty;
    _sizeKnown = widget.initial.sizeKnown;
    _durKnown = widget.initial.durationKnown;
    _minMibCtrl = TextEditingController(text: widget.initial.minMib?.toString() ?? '');
    _maxMibCtrl = TextEditingController(text: widget.initial.maxMib?.toString() ?? '');
    _minMinCtrl = TextEditingController(text: widget.initial.minMinutes?.toString() ?? '');
    _maxMinCtrl = TextEditingController(text: widget.initial.maxMinutes?.toString() ?? '');
  }

  @override
  void dispose() {
    _minMibCtrl.dispose();
    _maxMibCtrl.dispose();
    _minMinCtrl.dispose();
    _maxMinCtrl.dispose();
    super.dispose();
  }

  (int?, String?) _parsePos(TextEditingController ctrl, String fieldLabel) {
    final t = ctrl.text.trim();
    if (t.isEmpty) return (null, null);
    final v = int.tryParse(t);
    if (v == null || v <= 0 || v > _kMaxInputInt) {
      return (null, '$fieldLabel须为正整数');
    }
    return (v, null);
  }

  (FileFilterState?, String) _buildDraft() {
    int? minMib, maxMib, minMin, maxMin;
    if (_sizeKnown != 'no') {
      final r1 = _parsePos(_minMibCtrl, '大小下限');
      if (r1.$2 != null) return (null, r1.$2!);
      final r2 = _parsePos(_maxMibCtrl, '大小上限');
      if (r2.$2 != null) return (null, r2.$2!);
      minMib = r1.$1;
      maxMib = r2.$1;
      if (minMib != null && maxMib != null && minMib > maxMib) {
        return (null, '文件大小下限不能大于上限');
      }
    }
    if (_durKnown != 'no') {
      final r1 = _parsePos(_minMinCtrl, '时长下限');
      if (r1.$2 != null) return (null, r1.$2!);
      final r2 = _parsePos(_maxMinCtrl, '时长上限');
      if (r2.$2 != null) return (null, r2.$2!);
      minMin = r1.$1;
      maxMin = r2.$1;
      if (minMin != null && maxMin != null && minMin > maxMin) {
        return (null, '实测时长下限不能大于上限');
      }
    }
    return (
      FileFilterState(
        sizeKnown: _sizeKnown,
        minMib: minMib,
        maxMib: maxMib,
        durationKnown: _durKnown,
        minMinutes: minMin,
        maxMinutes: maxMin,
      ),
      '',
    );
  }

  /// Validates and applies pending draft on sheet confirm. Returns false if invalid.
  bool applyIfPending() {
    final (draft, err) = _buildDraft();
    if (err.isNotEmpty || draft == null) {
      setState(() {
        _expanded = true;
        _error = err;
      });
      return false;
    }
    if (draft != _applied) {
      setState(() {
        _applied = draft;
        _error = '';
      });
      widget.onApply(draft);
    }
    return true;
  }

  void _applyNow() {
    final (draft, err) = _buildDraft();
    if (err.isNotEmpty || draft == null) {
      setState(() => _error = err);
      return;
    }
    setState(() {
      _applied = draft;
      _error = '';
    });
    widget.onApply(draft);
  }

  void _clearAll() {
    _minMibCtrl.clear();
    _maxMibCtrl.clear();
    _minMinCtrl.clear();
    _maxMinCtrl.clear();
    const empty = FileFilterState();
    setState(() {
      _sizeKnown = '';
      _durKnown = '';
      _error = '';
      _applied = empty;
    });
    widget.onApply(empty);
  }

  Widget _numField(AveraPalette pal, TextEditingController ctrl, String hint) =>
      Expanded(
        child: TextField(
          controller: ctrl,
          keyboardType: TextInputType.number,
          inputFormatters: [FilteringTextInputFormatter.digitsOnly],
          style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
          decoration: InputDecoration(
            hintText: hint,
            isDense: true,
            contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
            filled: true,
            fillColor: pal.card,
            hintStyle: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
            enabledBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(10),
              borderSide: const BorderSide(color: AveraTokens.stroke, width: 0.75),
            ),
            focusedBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(10),
              borderSide: BorderSide(color: pal.ink, width: 1),
            ),
          ),
          onChanged: (_) => setState(() => _error = ''),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final (draft, liveErr) = _buildDraft();
    final dirty = draft == null || draft != _applied;
    final hasAny =
        _sizeKnown.isNotEmpty ||
        _durKnown.isNotEmpty ||
        _minMibCtrl.text.trim().isNotEmpty ||
        _maxMibCtrl.text.trim().isNotEmpty ||
        _minMinCtrl.text.trim().isNotEmpty ||
        _maxMinCtrl.text.trim().isNotEmpty ||
        !_applied.isEmpty;

    return Container(
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: !_applied.isEmpty ? pal.ink.withValues(alpha: 0.4) : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          InkWell(
            borderRadius: BorderRadius.circular(12),
            onTap: () => setState(() => _expanded = !_expanded),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              child: Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Text(
                          '文件大小与实测时长',
                          style: TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w600,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                        if (_applied.summary.isNotEmpty) ...[
                          const SizedBox(height: 2),
                          Text(
                            _applied.summary,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(fontSize: 11, color: pal.ink),
                          ),
                        ],
                      ],
                    ),
                  ),
                  Icon(
                    _expanded ? Icons.expand_less_rounded : Icons.expand_more_rounded,
                    size: 18,
                    color: AveraTokens.textDim,
                  ),
                ],
              ),
            ),
          ),
          if (_expanded)
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  ChipGroup(
                    title: '文件实际大小（MiB）',
                    options: _kKnownOptions,
                    current: _sizeKnown,
                    onPick: (k) => setState(() {
                      _sizeKnown = k;
                      if (k == 'no') {
                        _minMibCtrl.clear();
                        _maxMibCtrl.clear();
                      }
                      _error = '';
                    }),
                  ),
                  if (_sizeKnown != 'no') ...[
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        _numField(pal, _minMibCtrl, '下限 MiB'),
                        const Padding(
                          padding: EdgeInsets.symmetric(horizontal: 6),
                          child: Text('–', style: TextStyle(color: AveraTokens.textFaint)),
                        ),
                        _numField(pal, _maxMibCtrl, '上限 MiB'),
                      ],
                    ),
                  ],
                  const SizedBox(height: 12),
                  ChipGroup(
                    title: '实测时长（分钟）',
                    options: _kKnownOptions,
                    current: _durKnown,
                    onPick: (k) => setState(() {
                      _durKnown = k;
                      if (k == 'no') {
                        _minMinCtrl.clear();
                        _maxMinCtrl.clear();
                      }
                      _error = '';
                    }),
                  ),
                  if (_durKnown != 'no') ...[
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        _numField(pal, _minMinCtrl, '下限 分钟'),
                        const Padding(
                          padding: EdgeInsets.symmetric(horizontal: 6),
                          child: Text('–', style: TextStyle(color: AveraTokens.textFaint)),
                        ),
                        _numField(pal, _maxMinCtrl, '上限 分钟'),
                      ],
                    ),
                  ],
                  if (_error.isNotEmpty || liveErr.isNotEmpty) ...[
                    const SizedBox(height: 8),
                    Text(
                      _error.isNotEmpty ? _error : liveErr,
                      style: const TextStyle(fontSize: 11.5, color: AveraTokens.danger),
                    ),
                  ],
                  const SizedBox(height: 10),
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    children: [
                      OutlinedButton(
                        style: OutlinedButton.styleFrom(
                          visualDensity: VisualDensity.compact,
                          backgroundColor: dirty && liveErr.isEmpty ? pal.soft : pal.cardHi,
                          foregroundColor: dirty && liveErr.isEmpty ? pal.ink : AveraTokens.textDim,
                          side: BorderSide(
                            color: dirty && liveErr.isEmpty
                                ? pal.ink.withValues(alpha: 0.45)
                                : AveraTokens.stroke,
                            width: 0.75,
                          ),
                        ),
                        onPressed: liveErr.isEmpty && dirty ? _applyNow : null,
                        child: Text(dirty ? '应用文件筛选' : '已应用'),
                      ),
                      if (hasAny)
                        TextButton(
                          style: TextButton.styleFrom(
                            visualDensity: VisualDensity.compact,
                            foregroundColor: AveraTokens.textDim,
                          ),
                          onPressed: _clearAll,
                          child: const Text('清除'),
                        ),
                    ],
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}
