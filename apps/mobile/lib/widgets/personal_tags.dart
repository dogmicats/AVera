import 'package:flutter/material.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

class PersonalTagItem {
  const PersonalTagItem({required this.id, required this.name});

  final int id;
  final String name;
}

enum _TagActionSource { input, recent, remove }

class _TagSubmitError {
  const _TagSubmitError({
    required this.name,
    required this.present,
    required this.source,
    required this.message,
  });

  final String name;
  final bool present;
  final _TagActionSource source;
  final String message;
}

/// Account-private personal tags bar aligned with Web `PersonalTags.tsx`.
///
/// - Independent from source metadata tags.
/// - Tag text is only sent in POST body; never logged or persistently cached.
/// - Guards against stale responses across item switches and account switches.
/// - Hides on guest/unauthenticated/401/403/404; retries cleanly on network errors.
class PersonalTagsSection extends StatefulWidget {
  const PersonalTagsSection({
    super.key,
    required this.itemId,
    required this.onOpenTag,
  });

  static const int maxTagLength = 64;

  final int itemId;
  final ValueChanged<PersonalTagItem> onOpenTag;

  @override
  State<PersonalTagsSection> createState() => _PersonalTagsSectionState();
}

class _PersonalTagsSectionState extends State<PersonalTagsSection> {
  final TextEditingController _inputCtrl = TextEditingController();
  final FocusNode _inputFocus = FocusNode();

  bool _loaded = false;
  bool _hidden = false;
  bool _loadError = false;
  bool _open = false;
  bool _pending = false;
  int? _confirmRemoveId;
  _TagSubmitError? _submitError;

  List<PersonalTagItem> _items = const [];
  List<String> _common = const [];

  int _loadSeq = 0;
  int _mutSeq = 0;
  String _loadedScopeKey = '';

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  static int _parsePositiveInt(dynamic raw) {
    if (raw is int) return raw > 0 ? raw : 0;
    if (raw is num) {
      final d = raw.toDouble();
      if (d.isFinite && d > 0 && d.truncateToDouble() == d) {
        return d.toInt();
      }
      return 0;
    }
    if (raw is String) {
      final s = raw.trim();
      if (!RegExp(r'^[1-9]\d*$').hasMatch(s)) return 0;
      final n = int.tryParse(s) ?? 0;
      return n > 0 ? n : 0;
    }
    return 0;
  }

  static ({List<PersonalTagItem> items, List<String> common}) _normalize(
    Map<String, dynamic> raw,
  ) {
    final items = <PersonalTagItem>[];
    final seenIds = <int>{};
    final rawItems = raw['items'];
    if (rawItems is List) {
      for (final entry in rawItems) {
        if (entry is! Map) continue;
        final id = _parsePositiveInt(entry['id']);
        final rawName = entry['name'];
        final name = rawName is String ? rawName.trim() : '';
        if (id <= 0 || name.isEmpty || !seenIds.add(id)) continue;
        items.add(PersonalTagItem(id: id, name: name));
      }
    }
    final common = <String>[];
    final seenCommon = <String>{};
    final rawCommon = raw['common'];
    if (rawCommon is List) {
      for (final entry in rawCommon) {
        if (entry is! String) continue;
        final name = entry.trim();
        if (name.isEmpty || !seenCommon.add(name)) continue;
        common.add(name);
      }
    }
    return (items: items, common: common);
  }

  static bool _isHiddenStatus(int code) =>
      code == 401 || code == 403 || code == 404;

  static String _formatError(Object err, bool present) {
    if (err is ApiException) {
      if (err.statusCode == 401) return '登录状态已失效，请重新登录';
      if (err.statusCode == 403) return '当前账号无权修改我的标签';
      if (err.statusCode == 400 || err.statusCode == 422) {
        return '标签名称无效或超出 64 字限制';
      }
      if (err.statusCode == 0 || err.statusCode == 408) {
        return '连接中断，更改未保存，请重试';
      }
    }
    return present ? '添加标签失败，请重试' : '移除标签失败，请重试';
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _resetLocalState();
      if (app.isLoggedIn && app.api.hasAuth && widget.itemId > 0) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _load();
        });
      }
    }
  }

  @override
  void didUpdateWidget(covariant PersonalTagsSection oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.itemId != oldWidget.itemId) {
      _resetLocalState();
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    }
  }

  @override
  void dispose() {
    _loadSeq++;
    _mutSeq++;
    _inputCtrl.dispose();
    _inputFocus.dispose();
    super.dispose();
  }

  void _resetLocalState() {
    _loadSeq++;
    _mutSeq++;
    _inputCtrl.clear();
    _loaded = false;
    _hidden = false;
    _loadError = false;
    _open = false;
    _pending = false;
    _confirmRemoveId = null;
    _submitError = null;
    _items = const [];
    _common = const [];
  }

  Future<void> _load() async {
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    _loadedScopeKey = reqScope;
    final reqItemId = widget.itemId;
    if (!app.isLoggedIn || !app.api.hasAuth || reqItemId <= 0) {
      _loadSeq++;
      setState(() {
        _hidden = true;
        _loaded = false;
        _loadError = false;
        _items = const [];
        _common = const [];
      });
      return;
    }

    final seq = ++_loadSeq;
    setState(() {
      _hidden = false;
      _loadError = false;
    });

    try {
      final raw = await app.api.getJson('/api/v1/memories/$reqItemId/tags');
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (seq != _loadSeq ||
          widget.itemId != reqItemId ||
          _scopeKey(curApp) != reqScope ||
          !curApp.isLoggedIn ||
          !curApp.api.hasAuth) {
        return;
      }
      final data = _normalize(raw);
      setState(() {
        _items = data.items;
        _common = data.common;
        _loaded = true;
        _hidden = false;
        _loadError = false;
        _confirmRemoveId = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (seq != _loadSeq ||
          widget.itemId != reqItemId ||
          _scopeKey(curApp) != reqScope) {
        return;
      }
      if (_isHiddenStatus(e.statusCode)) {
        setState(() {
          _hidden = true;
          _loaded = false;
          _loadError = false;
          _items = const [];
          _common = const [];
        });
        return;
      }
      setState(() {
        _loaded = false;
        _loadError = true;
      });
    } catch (_) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (seq != _loadSeq ||
          widget.itemId != reqItemId ||
          _scopeKey(curApp) != reqScope) {
        return;
      }
      setState(() {
        _loaded = false;
        _loadError = true;
      });
    }
  }

  Future<void> _mutateTag(
    String rawName,
    bool present,
    _TagActionSource source,
  ) async {
    final name = rawName.trim();
    if (name.isEmpty ||
        (present && name.runes.length > PersonalTagsSection.maxTagLength)) {
      return;
    }
    if (_pending || !mounted) return;
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    final reqItemId = widget.itemId;
    if (!app.isLoggedIn || !app.api.hasAuth || reqItemId <= 0) return;

    final seq = ++_mutSeq;
    setState(() {
      _pending = true;
      _submitError = null;
    });

    try {
      final raw = await app.api.postJson(
        '/api/v1/memories/$reqItemId/tags',
        body: {'name': name, 'present': present},
      );
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (seq != _mutSeq ||
          widget.itemId != reqItemId ||
          _scopeKey(curApp) != reqScope ||
          !curApp.isLoggedIn ||
          !curApp.api.hasAuth) {
        return;
      }
      final next = _normalize(raw);
      if (present &&
          source == _TagActionSource.input &&
          _inputCtrl.text.trim() == name) {
        _inputCtrl.clear();
      }
      setState(() {
        _items = next.items;
        _common = next.common;
        _loaded = true;
        _confirmRemoveId = null;
        _submitError = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (seq != _mutSeq ||
          widget.itemId != reqItemId ||
          _scopeKey(curApp) != reqScope) {
        return;
      }
      if (e.statusCode == 404) {
        setState(() {
          _hidden = true;
          _loaded = false;
          _open = false;
        });
        return;
      }
      setState(() {
        _submitError = _TagSubmitError(
          name: name,
          present: present,
          source: source,
          message: _formatError(e, present),
        );
      });
    } catch (e) {
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      if (seq != _mutSeq ||
          widget.itemId != reqItemId ||
          _scopeKey(curApp) != reqScope) {
        return;
      }
      setState(() {
        _submitError = _TagSubmitError(
          name: name,
          present: present,
          source: source,
          message: _formatError(e, present),
        );
      });
    } finally {
      if (mounted && seq == _mutSeq) {
        setState(() => _pending = false);
      }
    }
  }

  void _toggleOpen() {
    setState(() {
      _confirmRemoveId = null;
      _submitError = null;
      _open = !_open;
    });
    if (_open) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _open) _inputFocus.requestFocus();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_hidden || (!_loaded && !_loadError)) {
      return const SizedBox.shrink();
    }
    final pal = AveraThemeScope.paletteOf(context);
    final maxPillTextW = (MediaQuery.sizeOf(context).width - 104).clamp(108.0, 220.0);

    if (_loadError) {
      return Padding(
        padding: const EdgeInsets.only(top: 14),
        child: Wrap(
          spacing: 8,
          runSpacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            const Text(
              '我的标签加载失败',
              style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
            _pillButton(
              pal: pal,
              label: '重试',
              onTap: _load,
            ),
          ],
        ),
      );
    }

    final boundNames = _items.map((t) => t.name).toSet();
    final suggestions = _common.where((n) => !boundNames.contains(n)).toList();
    final trimmedInput = _inputCtrl.text.trim();
    final tooLong = trimmedInput.runes.length > PersonalTagsSection.maxTagLength;
    final alreadyBound = trimmedInput.isNotEmpty && boundNames.contains(trimmedInput);
    final canAdd = !_pending && trimmedInput.isNotEmpty && !tooLong && !alreadyBound;

    return Padding(
      padding: const EdgeInsets.only(top: 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              _pillButton(
                pal: pal,
                label: _open ? '收起我的标签' : '我的标签 ＋',
                active: _open,
                onTap: _toggleOpen,
              ),
              if (!_open)
                for (final tag in _items)
                  _selectedTagPill(
                    pal: pal,
                    tag: tag,
                    maxTextW: maxPillTextW,
                    editable: false,
                  ),
            ],
          ),
          if (_open) ...[
            const SizedBox(height: 8),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: pal.card,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: AveraTokens.stroke),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (_items.isNotEmpty) ...[
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        for (final tag in _items)
                          _confirmRemoveId == tag.id
                              ? _confirmRemovePill(pal: pal, tag: tag, maxTextW: maxPillTextW)
                              : _selectedTagPill(
                                  pal: pal,
                                  tag: tag,
                                  maxTextW: maxPillTextW,
                                  editable: true,
                                ),
                      ],
                    ),
                    const SizedBox(height: 8),
                  ],
                  Row(
                    children: [
                      Expanded(
                        child: TextField(
                          controller: _inputCtrl,
                          focusNode: _inputFocus,
                          enabled: !_pending,
                          maxLines: 1,
                          maxLength: PersonalTagsSection.maxTagLength,
                          textInputAction: TextInputAction.done,
                          style: const TextStyle(
                            fontSize: 12.5,
                            color: AveraTokens.textPrimary,
                          ),
                          onChanged: (_) {
                            setState(() {
                              if (_submitError?.source == _TagActionSource.input) {
                                _submitError = null;
                              }
                            });
                          },
                          onSubmitted: (_) {
                            if (canAdd) {
                              _mutateTag(trimmedInput, true, _TagActionSource.input);
                            }
                          },
                          decoration: InputDecoration(
                            counterText: '',
                            isDense: true,
                            hintText: '输入我的标签（最多 64 字）',
                            hintStyle: const TextStyle(
                              fontSize: 12,
                              color: AveraTokens.textFaint,
                            ),
                            filled: true,
                            fillColor: pal.bgRaised,
                            contentPadding: const EdgeInsets.symmetric(
                              horizontal: 10,
                              vertical: 9,
                            ),
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(9),
                              borderSide: const BorderSide(color: AveraTokens.stroke),
                            ),
                            enabledBorder: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(9),
                              borderSide: const BorderSide(color: AveraTokens.stroke),
                            ),
                            focusedBorder: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(9),
                              borderSide: BorderSide(color: pal.ink.withValues(alpha: 0.65)),
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      _pillButton(
                        pal: pal,
                        label: _pending ? '处理中' : '添加',
                        active: canAdd,
                        disabled: !canAdd,
                        onTap: canAdd
                            ? () => _mutateTag(trimmedInput, true, _TagActionSource.input)
                            : null,
                      ),
                    ],
                  ),
                  if (tooLong) ...[
                    const SizedBox(height: 6),
                    const Text(
                      '标签最多 64 个字',
                      style: TextStyle(fontSize: 11, color: AveraTokens.danger),
                    ),
                  ] else if (alreadyBound) ...[
                    const SizedBox(height: 6),
                    Text(
                      '这部作品已有「$trimmedInput」',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                    ),
                  ],
                  if (suggestions.isNotEmpty) ...[
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        const Text(
                          '常用',
                          style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                        ),
                        for (final name in suggestions)
                          _suggestionPill(
                            pal: pal,
                            name: name,
                            maxTextW: maxPillTextW,
                          ),
                      ],
                    ),
                  ],
                  if (_submitError != null) ...[
                    const SizedBox(height: 8),
                    Container(
                      width: double.infinity,
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
                      decoration: BoxDecoration(
                        color: AveraTokens.danger.withValues(alpha: 0.12),
                        borderRadius: BorderRadius.circular(9),
                        border: Border.all(color: AveraTokens.danger.withValues(alpha: 0.75)),
                      ),
                      child: Row(
                        children: [
                          Expanded(
                            child: Text(
                              _submitError!.message,
                              style: const TextStyle(
                                fontSize: 11.5,
                                color: AveraTokens.danger,
                              ),
                            ),
                          ),
                          const SizedBox(width: 6),
                          GestureDetector(
                            onTap: _pending
                                ? null
                                : () => _mutateTag(
                                      _submitError!.name,
                                      _submitError!.present,
                                      _submitError!.source,
                                    ),
                            child: Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: pal.accent.withValues(alpha: 0.16),
                                borderRadius: BorderRadius.circular(999),
                                border: Border.all(color: pal.ink.withValues(alpha: 0.4)),
                              ),
                              child: Text(
                                '重试',
                                style: TextStyle(
                                  fontSize: 11,
                                  color: _pending ? AveraTokens.textFaint : pal.ink,
                                ),
                              ),
                            ),
                          ),
                          const SizedBox(width: 4),
                          GestureDetector(
                            onTap: () => setState(() => _submitError = null),
                            behavior: HitTestBehavior.opaque,
                            child: const Padding(
                              padding: EdgeInsets.all(2),
                              child: Icon(
                                Icons.close_rounded,
                                size: 14,
                                color: AveraTokens.textDim,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _pillButton({
    required AveraPalette pal,
    required String label,
    bool active = false,
    bool disabled = false,
    VoidCallback? onTap,
  }) {
    final fg = disabled
        ? AveraTokens.textFaint
        : (active ? pal.ink : AveraTokens.textDim);
    return GestureDetector(
      onTap: disabled ? null : onTap,
      behavior: HitTestBehavior.opaque,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: active ? pal.accent.withValues(alpha: 0.16) : pal.cardHi,
          borderRadius: BorderRadius.circular(999),
          border: Border.all(
            color: active ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
          ),
        ),
        child: Text(
          label,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            fontSize: 11.5,
            fontWeight: active ? FontWeight.w600 : FontWeight.normal,
            color: fg,
          ),
        ),
      ),
    );
  }

  Widget _selectedTagPill({
    required AveraPalette pal,
    required PersonalTagItem tag,
    required double maxTextW,
    required bool editable,
  }) {
    return Container(
      padding: EdgeInsets.fromLTRB(9, 4, editable ? 6 : 9, 4),
      decoration: BoxDecoration(
        color: pal.accent.withValues(alpha: 0.16),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: pal.ink.withValues(alpha: 0.42)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          GestureDetector(
            onTap: () => widget.onOpenTag(tag),
            behavior: HitTestBehavior.opaque,
            child: ConstrainedBox(
              constraints: BoxConstraints(maxWidth: maxTextW),
              child: Text(
                tag.name,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 11.5,
                  color: pal.ink,
                ),
              ),
            ),
          ),
          if (editable) ...[
            const SizedBox(width: 4),
            GestureDetector(
              onTap: _pending
                  ? null
                  : () => setState(() {
                        _submitError = null;
                        _confirmRemoveId = tag.id;
                      }),
              behavior: HitTestBehavior.opaque,
              child: Padding(
                padding: const EdgeInsets.all(2),
                child: Icon(
                  Icons.close_rounded,
                  size: 13,
                  color: _pending ? AveraTokens.textFaint : AveraTokens.textDim,
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _confirmRemovePill({
    required AveraPalette pal,
    required PersonalTagItem tag,
    required double maxTextW,
  }) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
      decoration: BoxDecoration(
        color: AveraTokens.danger.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: AveraTokens.danger),
      ),
      child: Wrap(
        spacing: 6,
        runSpacing: 2,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          ConstrainedBox(
            constraints: BoxConstraints(maxWidth: (maxTextW * 0.65).clamp(72.0, 140.0)),
            child: Text(
              tag.name,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 11.5, color: AveraTokens.textPrimary),
            ),
          ),
          GestureDetector(
            onTap: _pending
                ? null
                : () => _mutateTag(tag.name, false, _TagActionSource.remove),
            behavior: HitTestBehavior.opaque,
            child: Text(
              '确认移除',
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w600,
                color: _pending ? AveraTokens.textFaint : AveraTokens.danger,
              ),
            ),
          ),
          GestureDetector(
            onTap: _pending ? null : () => setState(() => _confirmRemoveId = null),
            behavior: HitTestBehavior.opaque,
            child: const Text(
              '取消',
              style: TextStyle(fontSize: 11, color: AveraTokens.textDim),
            ),
          ),
        ],
      ),
    );
  }

  Widget _suggestionPill({
    required AveraPalette pal,
    required String name,
    required double maxTextW,
  }) {
    return GestureDetector(
      onTap: _pending ? null : () => _mutateTag(name, true, _TagActionSource.recent),
      behavior: HitTestBehavior.opaque,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
        decoration: BoxDecoration(
          color: pal.cardHi,
          borderRadius: BorderRadius.circular(999),
          border: Border.all(color: AveraTokens.stroke),
        ),
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: maxTextW),
          child: Text(
            '＋ $name',
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 11.5,
              color: _pending ? AveraTokens.textFaint : AveraTokens.textDim,
            ),
          ),
        ),
      ),
    );
  }
}
