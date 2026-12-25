import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

/// 「识别错了？」安全纠错与一键撤销面板（同步 Web SourceCorrectionSheet）
Future<bool> showSourceCorrectionSheet(
  BuildContext context, {
  required int sourceId,
}) async {
  final changed = await showModalBottomSheet<bool>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: Colors.transparent,
    builder: (_) => _SourceCorrectionSheetBody(sourceId: sourceId),
  );
  return changed == true;
}

class _SourceCorrectionSheetBody extends StatefulWidget {
  const _SourceCorrectionSheetBody({required this.sourceId});

  final int sourceId;

  @override
  State<_SourceCorrectionSheetBody> createState() => _SourceCorrectionSheetBodyState();
}

class _SourceCorrectionSheetBodyState extends State<_SourceCorrectionSheetBody> {
  final TextEditingController _termCtrl = TextEditingController();
  bool _loading = true;
  bool _previewing = false;
  bool _applying = false;
  bool _undoing = false;
  String _error = '';

  String _fileName = '';
  String _libraryName = '';
  String _folderName = '';
  String _sourceVersion = '';
  String _itemStamp = '';
  String _multiWarning = '';
  List<Map<String, dynamic>> _workCands = const [];
  List<Map<String, dynamic>> _creatorCands = const [];
  bool _canCreate = false;
  String _createName = '';
  bool _canSaveFolderRule = false;
  bool _saveFolderRule = false;
  List<Map<String, dynamic>> _currentCreators = const [];
  int _replaceCreatorId = 0; // 0 = 仅追加新署名，>0 = 精准替换该错误署名

  String _choiceKind = ''; // 'work' | 'creator' | 'new_creator'
  int _choiceId = 0;
  String _choiceLabel = '';

  int _receiptOpId = 0;
  String _receiptText = '';
  bool _receiptUndone = false;
  bool _changed = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadContext();
    });
  }

  @override
  void dispose() {
    _termCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadContext() async {
    final app = AveraAppScope.of(context);
    setState(() {
      _loading = true;
      _error = '';
    });
    try {
      final res = await app.api.getJson('/api/v1/catalog/sources/${widget.sourceId}/correction-context');
      if (!mounted) return;
      final src = (res['source'] as Map?) ?? const {};
      _fileName = '${src['file_name'] ?? ''}';
      _libraryName = '${src['library_name'] ?? ''}';
      _folderName = '${src['folder_name'] ?? ''}';
      _sourceVersion = '${src['version'] ?? ''}';
      _itemStamp = '${src['item_stamp'] ?? ''}';
      final curCreators = ((res['current_creators'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      _currentCreators = curCreators;
      _replaceCreatorId = curCreators.length == 1 ? ((curCreators.first['id'] as num?)?.toInt() ?? 0) : 0;
      _termCtrl.text = '${res['suggested_term'] ?? ''}';
      setState(() => _loading = false);
      await _runPreview();
    } catch (_) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = '无法读取该文件的纠错信息（需要管理员权限）';
        });
      }
    }
  }

  int _previewSeq = 0;

  Future<void> _runPreview() async {
    final app = AveraAppScope.of(context);
    final seq = ++_previewSeq;
    setState(() {
      _previewing = true;
      _error = '';
      _choiceKind = '';
      _choiceId = 0;
      _choiceLabel = '';
      _saveFolderRule = false;
    });
    try {
      final res = await app.api.postJson(
        '/api/v1/catalog/sources/${widget.sourceId}/correction-preview',
        body: {
          'term': _termCtrl.text.trim(),
          'include_siblings': false,
          if (_replaceCreatorId > 0) 'replace_creator_id': _replaceCreatorId,
        },
      );
      if (!mounted || seq != _previewSeq) return;
      final create = (res['can_create_creator'] as Map?) ?? const {};
      setState(() {
        final sv = '${res['source_version'] ?? ''}';
        if (sv.isNotEmpty) _sourceVersion = sv;
        _itemStamp = '${res['item_stamp'] ?? _itemStamp}';
        _multiWarning = '${res['multi_version_warning'] ?? ''}';
        _workCands = ((res['work_candidates'] as List?) ?? const [])
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
        _creatorCands = ((res['creator_candidates'] as List?) ?? const [])
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
        _canCreate = create['allowed'] == true;
        _createName = '${create['clean_name'] ?? ''}';
        _canSaveFolderRule = res['can_save_folder_rule'] == true;
        _choiceKind = '';
        _choiceId = 0;
        _choiceLabel = '';
        _previewing = false;
      });
    } catch (_) {
      if (mounted && seq == _previewSeq) {
        setState(() {
          _previewing = false;
          _workCands = const [];
          _creatorCands = const [];
          _error = '查询候选目标失败，请稍后重试';
        });
      }
    }
  }

  Future<void> _apply() async {
    if (_applying || _previewing || _choiceKind.isEmpty || _sourceVersion.isEmpty) return;
    final app = AveraAppScope.of(context);
    setState(() {
      _applying = true;
      _error = '';
    });
    try {
      final body = <String, dynamic>{
        'action': _choiceKind == 'work' ? 'move_to_work' : 'set_creator',
        'source_version': _sourceVersion,
        'item_stamp': _itemStamp,
        'save_folder_rule': _canSaveFolderRule && _saveFolderRule,
        if (_choiceKind == 'work') 'target_item_id': _choiceId,
        if (_choiceKind == 'creator') 'target_creator_id': _choiceId,
        if (_choiceKind == 'new_creator') 'create_creator_name': _createName,
        if ((_choiceKind == 'creator' || _choiceKind == 'new_creator') && _replaceCreatorId > 0)
          'replace_creator_id': _replaceCreatorId,
      };
      final res = await app.api.postJson(
        '/api/v1/catalog/sources/${widget.sourceId}/correction-apply',
        body: body,
      );
      if (!mounted) return;
      if (res['ok'] == true) {
        setState(() {
          _receiptOpId = (res['op_id'] as num?)?.toInt() ?? 0;
          _receiptText = '${res['receipt_text'] ?? '已修正归属至「$_choiceLabel」'}';
          _receiptUndone = false;
          _changed = true;
          _applying = false;
        });
      } else {
        setState(() {
          _applying = false;
          _error = '${res['detail'] ?? '修正未生效，请刷新后重试'}';
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _applying = false;
          _error = '提交修正失败，请刷新确认文件状态';
        });
      }
    }
  }

  Future<void> _undo() async {
    if (_undoing || _receiptOpId <= 0 || _receiptUndone) return;
    final app = AveraAppScope.of(context);
    setState(() => _undoing = true);
    try {
      final res = await app.api.postJson('/api/v1/catalog/corrections/$_receiptOpId/undo', body: const {});
      if (!mounted) return;
      setState(() {
        _receiptUndone = res['ok'] == true;
        _receiptText = '${res['receipt_text'] ?? '已撤销本次修正'}';
        _undoing = false;
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _undoing = false;
          _error = '撤销失败，请刷新核对';
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return Container(
      padding: EdgeInsets.fromLTRB(16, 16, 16, MediaQuery.viewInsetsOf(context).bottom + 24),
      decoration: BoxDecoration(
        color: pal.bgRaised,
        borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
        border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('识别错了？安全纠错',
                        style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary)),
                    SizedBox(height: 2),
                    Text('只修正归属，不删除原视频文件；生效后支持一键撤销',
                        style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
                  ],
                ),
              ),
              TextButton(
                onPressed: () => Navigator.of(context).pop(_changed),
                child: const Text('关闭', style: TextStyle(color: AveraTokens.textDim)),
              ),
            ],
          ),
          const SizedBox(height: 10),
          if (_loading)
            const SizedBox(height: 120, child: Center(child: CircularProgressIndicator()))
          else if (_receiptOpId > 0) ...[
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(color: pal.card, borderRadius: BorderRadius.circular(14)),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    _receiptUndone ? '已撤销本次修正' : '修正已生效',
                    style: TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.bold,
                      color: _receiptUndone ? AveraTokens.textDim : const Color(0xFF6EE7B7),
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text(_receiptText, style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 13)),
                  const SizedBox(height: 12),
                  Row(
                    children: [
                      if (!_receiptUndone) ...[
                        Expanded(
                          child: OutlinedButton(
                            onPressed: _undoing ? null : _undo,
                            child: Text(_undoing ? '撤销中…' : '撤销本次修正'),
                          ),
                        ),
                        const SizedBox(width: 10),
                      ],
                      Expanded(
                        child: FilledButton(
                          onPressed: () => Navigator.of(context).pop(_changed),
                          child: const Text('完成'),
                        ),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ] else ...[
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(color: pal.card, borderRadius: BorderRadius.circular(10)),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    _fileName.isNotEmpty ? _fileName : '文件 #${widget.sourceId}',
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w500, color: AveraTokens.textPrimary),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    '$_libraryName${_folderName.isNotEmpty ? ' · $_folderName' : ''}',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                  ),
                ],
              ),
            ),
            if (_multiWarning.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text(_multiWarning, style: const TextStyle(fontSize: 11.5, color: Color(0xFFFCD34D))),
            ],
            const SizedBox(height: 10),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: _termCtrl,
                    style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                    decoration: InputDecoration(
                      hintText: '输入正确番号、片名或网黄名字…',
                      hintStyle: const TextStyle(fontSize: 12.5, color: AveraTokens.textFaint),
                      isDense: true,
                      filled: true,
                      fillColor: pal.card,
                      border: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide.none),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                FilledButton(
                  onPressed: _previewing ? null : _runPreview,
                  child: Text(_previewing ? '查中…' : '查找'),
                ),
              ],
            ),
            if (_error.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text(_error, style: const TextStyle(fontSize: 12, color: Color(0xFFFF8FA0))),
            ],
            const SizedBox(height: 10),
            ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 240),
              child: SingleChildScrollView(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (_workCands.isNotEmpty) ...[
                      const Text('移到正确作品', style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
                      const SizedBox(height: 6),
                      for (final w in _workCands.take(6))
                        _candTile(
                          pal: pal,
                          title: '${w['number'] ?? ''}'.isNotEmpty
                              ? '${w['number']} · ${w['title'] ?? ''}'
                              : '${w['title'] ?? ''}',
                          subtitle: '${w['impact_text'] ?? ''}',
                          selected: _choiceKind == 'work' && _choiceId == ((w['item_id'] as num?)?.toInt() ?? 0),
                          onTap: () => setState(() {
                            _choiceKind = 'work';
                            _choiceId = (w['item_id'] as num?)?.toInt() ?? 0;
                            _choiceLabel = '${w['number'] ?? w['title'] ?? ''}';
                          }),
                        ),
                    ],
                    if (_creatorCands.isNotEmpty || (_canCreate && _createName.isNotEmpty)) ...[
                      const SizedBox(height: 6),
                      const Text('归属到国产/网黄博主', style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
                      if (_currentCreators.length >= 2) ...[
                        const SizedBox(height: 6),
                        const Text('多人署名处理方式（选一个替换错误署名，或仅追加）：',
                            style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                        const SizedBox(height: 4),
                        Wrap(
                          spacing: 6,
                          runSpacing: 4,
                          children: [
                            for (final cc in _currentCreators)
                              ChoiceChip(
                                label: Text('替换「${cc['name'] ?? ''}」', style: const TextStyle(fontSize: 11)),
                                selected: _replaceCreatorId == ((cc['id'] as num?)?.toInt() ?? 0),
                                onSelected: (_) {
                                  setState(() => _replaceCreatorId = (cc['id'] as num?)?.toInt() ?? 0);
                                  _runPreview();
                                },
                              ),
                            ChoiceChip(
                              label: const Text('仅追加新署名', style: TextStyle(fontSize: 11)),
                              selected: _replaceCreatorId == 0,
                              onSelected: (_) {
                                setState(() => _replaceCreatorId = 0);
                                _runPreview();
                              },
                            ),
                          ],
                        ),
                      ],
                      const SizedBox(height: 6),
                      for (final c in _creatorCands.take(6))
                        _candTile(
                          pal: pal,
                          title: '${c['name'] ?? ''}（${c['item_count'] ?? 0} 部）',
                          subtitle: '${c['impact_text'] ?? ''}',
                          selected: _choiceKind == 'creator' && _choiceId == ((c['creator_id'] as num?)?.toInt() ?? 0),
                          onTap: () => setState(() {
                            _choiceKind = 'creator';
                            _choiceId = (c['creator_id'] as num?)?.toInt() ?? 0;
                            _choiceLabel = '${c['name'] ?? ''}';
                          }),
                        ),
                      if (_canCreate && _createName.isNotEmpty)
                        _candTile(
                          pal: pal,
                          title: '新建博主「$_createName」并归入',
                          subtitle: '将创建新博主档案并归入本文件',
                          selected: _choiceKind == 'new_creator',
                          onTap: () => setState(() {
                            _choiceKind = 'new_creator';
                            _choiceId = 0;
                            _choiceLabel = _createName;
                          }),
                        ),
                    ],
                  ],
                ),
              ),
            ),
            if (_canSaveFolderRule && _choiceKind.isNotEmpty && _choiceKind != 'work') ...[
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                dense: true,
                title: const Text('同文件夹新片默认归给这位博主', style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim)),
                value: _saveFolderRule,
                onChanged: (v) => setState(() => _saveFolderRule = v),
              ),
            ],
            const SizedBox(height: 10),
            SizedBox(
              width: double.infinity,
              child: FilledButton(
                onPressed: (_choiceKind.isEmpty || _applying) ? null : _apply,
                child: Text(_applying
                    ? '正在修正…'
                    : (_choiceLabel.isNotEmpty ? '确认修正为「$_choiceLabel」' : '请先选择一个目标')),
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _candTile({
    required AveraPalette pal,
    required String title,
    required String subtitle,
    required bool selected,
    required VoidCallback onTap,
  }) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: GestureDetector(
        onTap: onTap,
        child: Container(
          width: double.infinity,
          padding: const EdgeInsets.all(10),
          decoration: BoxDecoration(
            color: selected ? pal.accent.withValues(alpha: 0.2) : pal.card,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: selected ? pal.accent : AveraTokens.stroke, width: 0.75),
          ),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary, fontWeight: FontWeight.w500)),
                    if (subtitle.isNotEmpty)
                      Text(subtitle,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                  ],
                ),
              ),
              if (selected) Text('已选 ✓', style: TextStyle(fontSize: 11.5, color: pal.ink)),
            ],
          ),
        ),
      ),
    );
  }
}
