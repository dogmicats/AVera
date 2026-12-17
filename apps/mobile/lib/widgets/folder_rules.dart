import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart' show SchedulerPhase;

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'download_services.dart';

const int _kMaxFolderRules = 25;

AveraPalette _rulesPaletteOf(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<AveraThemeScope>()?.notifier?.palette ??
    AveraTokens.paletteOf(AveraTokens.defaultThemeKey);

String _rulesSessionKeyOf(AveraAppState app) {
  final authed = app.isLoggedIn && app.api.hasAuth;
  return '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${app.canDownload}|${authed ? 1 : 0}';
}

String _placesPath(String providerId) =>
    '/api/v1/downloads/providers/${Uri.encodeComponent(providerId)}/places';

String _foldersPath(String providerId) =>
    '/api/v1/downloads/providers/${Uri.encodeComponent(providerId)}/folders';

void _removeRouteSafely(BuildContext? ctx) {
  if (ctx == null || !ctx.mounted) return;
  final route = ModalRoute.of(ctx);
  if (route == null || !route.isActive) return;
  void popRoute() {
    if (route.isActive) route.navigator?.removeRoute(route);
  }
  if (WidgetsBinding.instance.schedulerPhase == SchedulerPhase.persistentCallbacks) {
    WidgetsBinding.instance.addPostFrameCallback((_) => popRoute());
  } else {
    popRoute();
  }
}

class _FolderRuleItem {
  const _FolderRuleItem({
    required this.key,
    this.source = '',
    this.decision = '',
    this.purpose = '',
    this.marks = const [],
  });

  final String key, source, decision, purpose;
  final List<String> marks;

  bool get hasCondition =>
      source.isNotEmpty || decision.isNotEmpty || purpose.isNotEmpty || marks.isNotEmpty;

  Map<String, dynamic> toJson() => <String, dynamic>{
        'key': key,
        if (source.isNotEmpty) 'source': source,
        if (decision.isNotEmpty) 'decision': decision,
        if (purpose.isNotEmpty) 'purpose': purpose,
        'marks': marks,
      };

  static _FolderRuleItem? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final key = '${raw['key'] ?? ''}'.trim();
    if (key.isEmpty) return null;
    final marks = <String>[];
    if (raw['marks'] is List) {
      for (final m in raw['marks'] as List) {
        final s = '$m'.trim();
        if (s.isNotEmpty && !marks.contains(s)) marks.add(s);
      }
    }
    return _FolderRuleItem(
      key: key,
      source: '${raw['source'] ?? ''}'.trim(),
      decision: '${raw['decision'] ?? ''}'.trim(),
      purpose: '${raw['purpose'] ?? ''}'.trim(),
      marks: List<String>.unmodifiable(marks),
    );
  }
}

class _FolderRuleOptions {
  const _FolderRuleOptions({
    this.source = const {},
    this.decision = const {},
    this.purpose = const {},
    this.marks = const [],
  });

  final Map<String, String> source, decision, purpose;
  final List<String> marks;

  static Map<String, String> _parseMap(Object? raw) {
    if (raw is! Map) return const {};
    final out = <String, String>{};
    for (final e in raw.entries) {
      final k = '${e.key}'.trim();
      final v = '${e.value ?? ''}'.trim();
      if (k.isNotEmpty) out[k] = v.isEmpty ? k : v;
    }
    return Map<String, String>.unmodifiable(out);
  }

  factory _FolderRuleOptions.fromJson(Object? raw) {
    if (raw is! Map) return const _FolderRuleOptions();
    final marks = <String>[];
    if (raw['marks'] is List) {
      for (final m in raw['marks'] as List) {
        final s = '$m'.trim();
        if (s.isNotEmpty && !marks.contains(s)) marks.add(s);
      }
    }
    return _FolderRuleOptions(
      source: _parseMap(raw['source']),
      decision: _parseMap(raw['decision']),
      purpose: _parseMap(raw['purpose']),
      marks: List<String>.unmodifiable(marks),
    );
  }
}

class _FolderPreferencesData {
  const _FolderPreferencesData({
    required this.revision,
    required this.connected,
    required this.needsReview,
    required this.options,
    required this.rules,
    required this.destinations,
  });

  final String revision;
  final bool connected, needsReview;
  final _FolderRuleOptions options;
  final List<_FolderRuleItem> rules;
  final List<DownloadDestinationInfo> destinations;

  List<DownloadDestinationInfo> get configuredDestinations =>
      destinations.where((d) => d.hasBound).toList(growable: false);

  List<DownloadDestinationInfo> get customDestinations =>
      destinations.where((d) => d.custom).toList(growable: false);

  DownloadDestinationInfo? destinationByKey(String key) {
    for (final d in destinations) {
      if (d.key == key) return d;
    }
    return null;
  }

  factory _FolderPreferencesData.fromJson(Map<String, dynamic> json) {
    final rules = <_FolderRuleItem>[];
    if (json['rules'] is List) {
      for (final item in json['rules'] as List) {
        final parsed = _FolderRuleItem.fromJson(item);
        if (parsed != null) rules.add(parsed);
      }
    }
    final dests = <DownloadDestinationInfo>[];
    final seen = <String>{};
    if (json['destinations'] is List) {
      for (final item in json['destinations'] as List) {
        final parsed = DownloadDestinationInfo.fromJson(item);
        if (parsed != null && seen.add(parsed.key)) dests.add(parsed);
      }
    }
    return _FolderPreferencesData(
      revision: '${json['revision'] ?? ''}'.trim(),
      connected: json['connected'] == true,
      needsReview: json['needs_review'] == true,
      options: _FolderRuleOptions.fromJson(json['options']),
      rules: List<_FolderRuleItem>.unmodifiable(rules),
      destinations: List<DownloadDestinationInfo>.unmodifiable(dests),
    );
  }
}

class _CloudFolderNode {
  const _CloudFolderNode({required this.id, required this.name});
  final String id, name;

  static _CloudFolderNode? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = '${raw['id'] ?? ''}'.trim();
    if (id.isEmpty || id == '0') return null;
    final name = '${raw['name'] ?? ''}'.trim();
    return _CloudFolderNode(id: id, name: name.isEmpty ? id : name);
  }
}

class FolderRulesPage extends StatefulWidget {
  const FolderRulesPage({
    super.key,
    required this.provider,
    this.onDestinationsChanged,
  });

  final DownloadProviderInfo provider;
  final ValueChanged<List<DownloadDestinationInfo>>? onDestinationsChanged;

  @override
  State<FolderRulesPage> createState() => _FolderRulesPageState();
}

class _FolderRulesPageState extends State<FolderRulesPage> with WidgetsBindingObserver {
  String _sessionKey = '';
  bool _appResumed = true;
  bool _accountSwitched = false;
  int _seq = 0, _folderSeq = 0;
  bool _loading = true, _busy = false, _conflict = false;
  String? _err;
  _FolderPreferencesData? _prefs;
  final List<BuildContext?> _openOverlays = <BuildContext?>[];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final key = _rulesSessionKeyOf(app);
    final authed = app.isLoggedIn && app.api.hasAuth;
    if (key == _sessionKey) return;
    final initial = _sessionKey.isEmpty;
    _sessionKey = key;
    _seq++;
    _folderSeq++;
    _dismissOverlays();
    _prefs = null;
    _busy = false;
    _conflict = false;
    if (!authed) {
      _accountSwitched = !initial;
      _loading = false;
      _err = '请先登录后管理保存位置与规则';
      return;
    }
    if (!initial) {
      _accountSwitched = true;
      _loading = false;
      _err = '账号或会话已切换，请返回下载服务重新进入';
      return;
    }
    _err = null;
    _loading = true;
    unawaited(_load(fromLifecycle: true));
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    final backgrounded = state == AppLifecycleState.inactive ||
        state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached;
    _appResumed = resumed;
    if (backgrounded) {
      _seq++;
      _folderSeq++;
      _dismissOverlays();
      final dropData = state != AppLifecycleState.inactive;
      if (mounted) {
        setState(() {
          _busy = false;
          if (dropData) {
            _prefs = null;
            _conflict = false;
            _loading = false;
            _err = '应用已切后台，返回后请点击刷新重新加载';
          }
        });
      } else if (dropData) {
        _prefs = null;
        _busy = false;
      }
    }
  }

  @override
  void dispose() {
    _seq++;
    _folderSeq++;
    _dismissOverlays();
    _prefs = null;
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _dismissOverlays() {
    final copy = List<BuildContext?>.from(_openOverlays);
    _openOverlays.clear();
    for (final ctx in copy.reversed) {
      _removeRouteSafely(ctx);
    }
  }

  bool _sameSession(String captured) {
    if (!mounted || _accountSwitched) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && app.api.hasAuth && _rulesSessionKeyOf(app) == captured;
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(msg)));
  }

  String _safeErrorText(Object err, {String fallback = '操作未完成，请稍后重试'}) {
    if (err is ApiException) {
      if (err.statusCode == 401) return '登录状态已失效，请重新登录';
      if (err.statusCode == 403) return '当前账号暂不可管理该服务目录规则';
      if (err.statusCode == 404 || err.statusCode == 405 || err.statusCode == 501) {
        return '当前服务端暂不支持目录规则';
      }
      if (err.statusCode == 409) return '保存位置或规则已有更新，请先刷新核验';
      if (err.statusCode == 400 || err.statusCode == 422) return fallback;
    }
    return fallback;
  }

  Future<void> _load({bool fromLifecycle = false}) async {
    if (_accountSwitched) return;
    final app = AveraAppScope.of(context);
    final captured = _sessionKey;
    final seq = ++_seq;
    if (!app.isLoggedIn || !app.api.hasAuth) {
      if (!fromLifecycle && mounted) {
        setState(() {
          _prefs = null;
          _loading = false;
          _conflict = false;
          _err = '请先登录后管理保存位置与规则';
        });
      }
      return;
    }
    if (!fromLifecycle && mounted) {
      setState(() {
        _loading = true;
        _err = null;
        _conflict = false;
      });
    }
    try {
      final raw = await app.api.getJson(_placesPath(widget.provider.id));
      if (!mounted || seq != _seq || !_sameSession(captured) || !_appResumed) return;
      final parsed = _FolderPreferencesData.fromJson(raw);
      setState(() {
        _prefs = parsed;
        _loading = false;
        _conflict = false;
        _err = null;
      });
      widget.onDestinationsChanged?.call(parsed.destinations);
    } catch (e) {
      if (!mounted || seq != _seq || !_sameSession(captured)) return;
      setState(() {
        _loading = false;
        _err = _safeErrorText(e, fallback: '暂时无法读取保存位置与规则，请刷新重试');
      });
    }
  }

  Future<bool> _submitChange(
    Map<String, dynamic> body, {
    required String okToast,
    required String badRequestMsg,
  }) async {
    final cur = _prefs;
    if (_busy || cur == null || !_sameSession(_sessionKey) || !_appResumed) return false;
    final captured = _sessionKey;
    final seq = ++_seq;
    setState(() {
      _busy = true;
      _conflict = false;
    });
    try {
      final app = AveraAppScope.of(context);
      final raw = await app.api.postJson(
        _placesPath(widget.provider.id),
        body: <String, dynamic>{'revision': cur.revision, ...body},
      );
      if (!mounted || seq != _seq || !_sameSession(captured) || !_appResumed) return false;
      final updated = _FolderPreferencesData.fromJson(raw);
      setState(() {
        _prefs = updated;
        _busy = false;
        _conflict = false;
        _err = null;
      });
      widget.onDestinationsChanged?.call(updated.destinations);
      _toast(okToast);
      return true;
    } catch (e) {
      if (!mounted || seq != _seq || !_sameSession(captured)) return false;
      final is409 = e is ApiException && e.statusCode == 409;
      setState(() {
        _busy = false;
        if (is409) _conflict = true;
      });
      _toast(_safeErrorText(e, fallback: badRequestMsg));
      return false;
    }
  }

  Future<void> _saveRules(List<_FolderRuleItem> nextRules, {required String okToast}) async {
    await _submitChange(
      <String, dynamic>{
        'action': 'rules',
        'rules': nextRules.map((r) => r.toJson()).toList(growable: false),
      },
      okToast: okToast,
      badRequestMsg: '规则未通过校验，请核对条件与目录后重试',
    );
  }

  Future<void> _moveRule(int index, int delta) async {
    final cur = _prefs;
    if (cur == null || _busy || _conflict) return;
    final target = index + delta;
    if (index < 0 || target < 0 || index >= cur.rules.length || target >= cur.rules.length) return;
    final next = List<_FolderRuleItem>.from(cur.rules);
    final item = next.removeAt(index);
    next.insert(target, item);
    await _saveRules(next, okToast: '规则顺序已更新');
  }

  Future<void> _deleteRule(int index) async {
    final cur = _prefs;
    if (cur == null || _busy || _conflict || index < 0 || index >= cur.rules.length) return;
    final captured = _sessionKey;
    final pal = _rulesPaletteOf(context);
    BuildContext? dialogCtx;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        dialogCtx = ctx;
        _openOverlays.add(ctx);
        return AlertDialog(
          backgroundColor: pal.bgRaised,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AveraTokens.rCard),
            side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
          ),
          title: const Text('确认删除规则？', style: TextStyle(color: AveraTokens.textPrimary)),
          content: const Text(
            '删除后仅影响之后新加入的任务，不会改动已在队列中的任务。',
            style: TextStyle(fontSize: 13, color: AveraTokens.textDim),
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
              child: const Text('确认删除'),
            ),
          ],
        );
      },
    );
    _openOverlays.remove(dialogCtx);
    if (ok != true || !_sameSession(captured) || !_appResumed) return;
    final latest = _prefs;
    if (latest == null || index >= latest.rules.length) return;
    final next = List<_FolderRuleItem>.from(latest.rules)..removeAt(index);
    await _saveRules(next, okToast: '已删除规则');
  }

  Future<void> _openRuleEditor({int? editIndex}) async {
    final cur = _prefs;
    if (cur == null || _busy || _conflict || !_sameSession(_sessionKey) || !_appResumed) return;
    final configured = cur.configuredDestinations;
    if (configured.isEmpty) {
      _toast('请先为服务配置至少一个可用目录');
      return;
    }
    final editing = editIndex != null && editIndex >= 0 && editIndex < cur.rules.length
        ? cur.rules[editIndex]
        : null;
    if (editing == null && cur.rules.length >= _kMaxFolderRules) {
      _toast('最多可配置 $_kMaxFolderRules 条规则');
      return;
    }

    final captured = _sessionKey;
    final pal = _rulesPaletteOf(context);
    var source = editing?.source ?? '';
    var decision = editing?.decision ?? '';
    var purpose = editing?.purpose ?? '';
    final marks = <String>{...?editing?.marks};
    var destKey = (editing != null && configured.any((d) => d.key == editing.key))
        ? editing.key
        : configured.first.key;

    BuildContext? sheetRef;
    final result = await showModalBottomSheet<_FolderRuleItem>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: pal.bgRaised,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
      ),
      builder: (sheetCtx) {
        sheetRef = sheetCtx;
        _openOverlays.add(sheetCtx);
        final maxH = MediaQuery.sizeOf(sheetCtx).height * 0.86;
        return StatefulBuilder(
          builder: (sheetCtx, change) {
            final opts = cur.options;
            final hasCond = source.isNotEmpty || decision.isNotEmpty || purpose.isNotEmpty || marks.isNotEmpty;
            final canSave = hasCond && destKey.isNotEmpty;

            Widget singleChoiceGroup(
              String title,
              Map<String, String> entries,
              String value,
              ValueChanged<String> onPick,
            ) {
              if (entries.isEmpty) return const SizedBox.shrink();
              return Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(title, style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary)),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        _selectChip(pal, '不限', value.isEmpty, () => change(() => onPick(''))),
                        for (final e in entries.entries)
                          _selectChip(pal, e.value, value == e.key, () => change(() => onPick(e.key))),
                      ],
                    ),
                  ],
                ),
              );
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
                              editing == null ? '添加匹配规则' : '编辑第 ${editIndex! + 1} 条规则',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.w700, color: AveraTokens.textPrimary),
                            ),
                          ),
                          IconButton(
                            tooltip: '关闭',
                            color: AveraTokens.textDim,
                            onPressed: () => Navigator.of(sheetCtx).pop(),
                            icon: const Icon(Icons.close, size: 20),
                          ),
                        ],
                      ),
                      const Text(
                        '至少设置一个条件；版本属性需在同一文件上同时满足。',
                        style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                      ),
                      const SizedBox(height: 10),
                      Flexible(
                        child: SingleChildScrollView(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              singleChoiceGroup('来源', opts.source, source, (v) => source = v),
                              singleChoiceGroup('触发方式', opts.decision, decision, (v) => decision = v),
                              singleChoiceGroup('用途', opts.purpose, purpose, (v) => purpose = v),
                              if (opts.marks.isNotEmpty) ...[
                                const Text(
                                  '版本属性（同文件同时满足）',
                                  style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                                ),
                                const SizedBox(height: 6),
                                Wrap(
                                  spacing: 6,
                                  runSpacing: 6,
                                  children: [
                                    for (final m in opts.marks)
                                      _selectChip(
                                        pal,
                                        m,
                                        marks.contains(m),
                                        () => change(() {
                                          if (marks.contains(m)) {
                                            marks.remove(m);
                                          } else {
                                            marks.add(m);
                                          }
                                        }),
                                      ),
                                  ],
                                ),
                                const SizedBox(height: 12),
                              ],
                              const Text(
                                '匹配后保存到',
                                style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                              ),
                              const SizedBox(height: 6),
                              for (final d in configured)
                                Padding(
                                  padding: const EdgeInsets.only(bottom: 6),
                                  child: InkWell(
                                    onTap: () => change(() => destKey = d.key),
                                    borderRadius: BorderRadius.circular(10),
                                    child: Container(
                                      width: double.infinity,
                                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                                      decoration: BoxDecoration(
                                        color: destKey == d.key ? pal.soft : pal.card,
                                        borderRadius: BorderRadius.circular(10),
                                        border: Border.all(
                                          color: destKey == d.key
                                              ? pal.ink.withValues(alpha: 0.45)
                                              : AveraTokens.stroke,
                                          width: 0.75,
                                        ),
                                      ),
                                      child: Row(
                                        children: [
                                          Icon(
                                            destKey == d.key ? Icons.check_circle : Icons.radio_button_unchecked,
                                            size: 18,
                                            color: destKey == d.key ? pal.ink : AveraTokens.textFaint,
                                          ),
                                          const SizedBox(width: 8),
                                          Expanded(
                                            child: Column(
                                              crossAxisAlignment: CrossAxisAlignment.start,
                                              children: [
                                                Text(
                                                  d.displayLabel,
                                                  maxLines: 1,
                                                  overflow: TextOverflow.ellipsis,
                                                  style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                                                ),
                                                Text(
                                                  d.name,
                                                  maxLines: 1,
                                                  overflow: TextOverflow.ellipsis,
                                                  style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                                                ),
                                              ],
                                            ),
                                          ),
                                        ],
                                      ),
                                    ),
                                  ),
                                ),
                            ],
                          ),
                        ),
                      ),
                      const SizedBox(height: 10),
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
                            onPressed: () => Navigator.of(sheetCtx).pop(),
                            child: const Text('取消'),
                          ),
                          FilledButton(
                            style: FilledButton.styleFrom(
                              backgroundColor: pal.accent,
                              foregroundColor: pal.onAccent,
                              disabledBackgroundColor: pal.cardHi,
                              disabledForegroundColor: AveraTokens.textFaint,
                            ),
                            onPressed: canSave
                                ? () => Navigator.of(sheetCtx).pop(
                                      _FolderRuleItem(
                                        key: destKey,
                                        source: source,
                                        decision: decision,
                                        purpose: purpose,
                                        marks: opts.marks.where(marks.contains).toList(growable: false),
                                      ),
                                    )
                                : null,
                            child: Text(editing == null ? '保存规则' : '保存修改'),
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
    _openOverlays.remove(sheetRef);
    if (result == null || !_sameSession(captured) || !_appResumed) return;
    final latest = _prefs;
    if (latest == null) return;
    final next = List<_FolderRuleItem>.from(latest.rules);
    if (editing != null && editIndex != null && editIndex < next.length) {
      next[editIndex] = result;
    } else {
      if (next.length >= _kMaxFolderRules) {
        _toast('最多可配置 $_kMaxFolderRules 条规则');
        return;
      }
      next.add(result);
    }
    await _saveRules(next, okToast: editing == null ? '已添加规则' : '规则已更新');
  }

  Future<void> _addCustomFolder() async {
    final cur = _prefs;
    if (cur == null || _busy || _conflict || !cur.connected || !_sameSession(_sessionKey) || !_appResumed) {
      return;
    }
    final captured = _sessionKey;
    final picked = await _pickCloudFolder(captured);
    if (picked == null || !_sameSession(captured) || !_appResumed) return;

    final pal = _rulesPaletteOf(context);
    final labelCtrl = TextEditingController(text: picked.name);
    String? inlineErr;
    BuildContext? dialogCtx;
    final label = await showDialog<String>(
      context: context,
      builder: (ctx) {
        dialogCtx = ctx;
        _openOverlays.add(ctx);
        return StatefulBuilder(
          builder: (ctx, setModal) => AlertDialog(
            backgroundColor: pal.bgRaised,
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(AveraTokens.rCard),
              side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
            ),
            title: const Text('命名常用目录', style: TextStyle(color: AveraTokens.textPrimary)),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('云端目录：${picked.path}', style: const TextStyle(fontSize: 12.5, color: AveraTokens.textDim)),
                  const SizedBox(height: 10),
                  TextField(
                    controller: labelCtrl,
                    maxLength: 40,
                    style: const TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary),
                    decoration: InputDecoration(
                      labelText: '目录名称',
                      labelStyle: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                      filled: true,
                      fillColor: pal.card,
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(10),
                        borderSide: const BorderSide(color: AveraTokens.stroke),
                      ),
                    ),
                  ),
                  if (inlineErr != null)
                    Text(inlineErr!, style: const TextStyle(fontSize: 12, color: AveraTokens.danger)),
                ],
              ),
            ),
            actions: [
              TextButton(
                style: TextButton.styleFrom(foregroundColor: AveraTokens.textDim),
                onPressed: () => Navigator.of(ctx).pop(),
                child: const Text('取消'),
              ),
              FilledButton(
                style: FilledButton.styleFrom(backgroundColor: pal.accent, foregroundColor: pal.onAccent),
                onPressed: () {
                  final text = labelCtrl.text.trim();
                  if (text.isEmpty) {
                    setModal(() => inlineErr = '请填写目录名称');
                    return;
                  }
                  Navigator.of(ctx).pop(text);
                },
                child: const Text('确认添加'),
              ),
            ],
          ),
        );
      },
    );
    _openOverlays.remove(dialogCtx);
    labelCtrl.clear();
    labelCtrl.dispose();
    if (label == null || label.isEmpty || !_sameSession(captured) || !_appResumed) return;
    await _submitChange(
      <String, dynamic>{'action': 'add', 'folder_id': picked.id, 'label': label},
      okToast: '已添加常用目录',
      badRequestMsg: '无法添加该目录，请检查名称或目录后重试',
    );
  }

  Future<({String id, String name, String path})?> _pickCloudFolder(String captured) async {
    final stack = <_CloudFolderNode>[];
    var items = <_CloudFolderNode>[];
    _CloudFolderNode? selected;
    var loading = true;
    var closed = false;
    String? error;
    StateSetter? sheetChange;
    BuildContext? sheetRef;

    void updateSheet(VoidCallback fn) {
      if (closed) return;
      sheetChange != null ? sheetChange!(fn) : fn();
    }

    Future<void> loadLevel(String parentId, List<_CloudFolderNode> nextStack) async {
      final seq = ++_folderSeq;
      updateSheet(() {
        stack
          ..clear()
          ..addAll(nextStack);
        items = const [];
        selected = null;
        loading = true;
        error = null;
      });
      try {
        final app = AveraAppScope.of(context);
        final res = await app.api.postJson(
          _foldersPath(widget.provider.id),
          body: <String, dynamic>{'parent_id': parentId.isEmpty ? '0' : parentId},
        );
        if (!mounted || closed || seq != _folderSeq || !_sameSession(captured) || !_appResumed) return;
        final parsed = <_CloudFolderNode>[];
        if (res['items'] is List) {
          for (final entry in res['items'] as List) {
            final f = _CloudFolderNode.fromJson(entry);
            if (f != null) parsed.add(f);
          }
        }
        updateSheet(() {
          items = parsed;
          loading = false;
        });
      } catch (_) {
        if (!mounted || closed || seq != _folderSeq || !_sameSession(captured)) return;
        updateSheet(() {
          loading = false;
          error = '读取云端目录失败，请确认服务已连接后重试。';
        });
      }
    }

    String pathOf(_CloudFolderNode target) => [
          for (final f in stack) f.name,
          if (stack.isEmpty || stack.last.id != target.id) target.name,
        ].join(' / ');

    unawaited(loadLevel('', const []));

    final sheetPal = _rulesPaletteOf(context);
    final picked = await showModalBottomSheet<({String id, String name, String path})>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: sheetPal.bgRaised,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
      ),
      builder: (sheetCtx) {
        sheetRef = sheetCtx;
        _openOverlays.add(sheetCtx);
        final pal = _rulesPaletteOf(sheetCtx);
        final maxH = MediaQuery.sizeOf(sheetCtx).height * 0.85;
        final secBtn = OutlinedButton.styleFrom(
          visualDensity: VisualDensity.compact,
          backgroundColor: pal.cardHi,
          foregroundColor: AveraTokens.textPrimary,
          side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
        );
        return StatefulBuilder(
          builder: (sheetCtx, change) {
            sheetChange = change;
            final currentParent = stack.isNotEmpty ? stack.last : null;
            final canPick = selected != null && selected!.id.isNotEmpty && selected!.id != '0' && !loading && error == null;
            return ConstrainedBox(
              constraints: BoxConstraints(maxHeight: maxH),
              child: Container(
                decoration: BoxDecoration(
                  color: pal.bgRaised,
                  borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
                  border: const Border(top: BorderSide(color: AveraTokens.strokeHi, width: 0.75)),
                ),
                child: Padding(
                  padding: EdgeInsets.only(bottom: MediaQuery.viewPaddingOf(sheetCtx).bottom),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Padding(
                        padding: const EdgeInsets.fromLTRB(16, 14, 8, 8),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                '选择云端文件夹 · ${widget.provider.displayName}',
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                              ),
                            ),
                            IconButton(
                              tooltip: '关闭',
                              color: AveraTokens.textDim,
                              onPressed: () => Navigator.of(sheetCtx).pop(),
                              icon: const Icon(Icons.close),
                            ),
                          ],
                        ),
                      ),
                      const Divider(height: 1, color: AveraTokens.stroke),
                      Container(
                        color: pal.card,
                        padding: const EdgeInsets.all(10),
                        child: Wrap(
                          spacing: 8,
                          runSpacing: 6,
                          crossAxisAlignment: WrapCrossAlignment.center,
                          children: [
                            if (stack.isNotEmpty)
                              OutlinedButton.icon(
                                style: secBtn,
                                onPressed: loading
                                    ? null
                                    : () {
                                        final next = stack.sublist(0, stack.length - 1);
                                        loadLevel(next.isNotEmpty ? next.last.id : '', next);
                                      },
                                icon: const Icon(Icons.chevron_left, size: 16),
                                label: const Text('上一级'),
                              ),
                            OutlinedButton.icon(
                              style: secBtn,
                              onPressed: loading
                                  ? null
                                  : () => loadLevel(currentParent?.id ?? '', List<_CloudFolderNode>.from(stack)),
                              icon: const Icon(Icons.refresh, size: 15),
                              label: const Text('刷新'),
                            ),
                            if (currentParent != null)
                              _selectChip(
                                pal,
                                '选当前：${currentParent.name}',
                                selected?.id == currentParent.id,
                                () => updateSheet(() => selected = selected?.id == currentParent.id ? null : currentParent),
                              ),
                          ],
                        ),
                      ),
                      const Divider(height: 1, color: AveraTokens.stroke),
                      Flexible(
                        child: loading
                            ? Padding(
                                padding: const EdgeInsets.symmetric(vertical: 32),
                                child: Center(child: CircularProgressIndicator(strokeWidth: 2, color: pal.accent)),
                              )
                            : error != null
                                ? Padding(
                                    padding: const EdgeInsets.all(16),
                                    child: Text(error!, style: const TextStyle(fontSize: 13, color: AveraTokens.danger)),
                                  )
                                : items.isEmpty
                                    ? Padding(
                                        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 24),
                                        child: Text(
                                          currentParent != null ? '当前层级无子目录，可点上方选当前目录。' : '当前层级无子目录。',
                                          textAlign: TextAlign.center,
                                          style: const TextStyle(fontSize: 12.5, color: AveraTokens.textDim),
                                        ),
                                      )
                                    : ListView.separated(
                                        shrinkWrap: true,
                                        padding: const EdgeInsets.all(12),
                                        itemCount: items.length,
                                        separatorBuilder: (_, __) => const SizedBox(height: 8),
                                        itemBuilder: (_, idx) {
                                          final folder = items[idx];
                                          final isSel = selected?.id == folder.id;
                                          return Container(
                                            decoration: BoxDecoration(
                                              color: isSel ? pal.soft : pal.card,
                                              borderRadius: BorderRadius.circular(10),
                                              border: Border.all(
                                                color: isSel ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
                                                width: 0.75,
                                              ),
                                            ),
                                            child: Row(
                                              children: [
                                                Expanded(
                                                  child: InkWell(
                                                    borderRadius: BorderRadius.circular(10),
                                                    onTap: () => updateSheet(() => selected = isSel ? null : folder),
                                                    child: Padding(
                                                      padding: const EdgeInsets.all(10),
                                                      child: Row(
                                                        children: [
                                                          Icon(
                                                            isSel ? Icons.check_circle : Icons.radio_button_unchecked,
                                                            size: 18,
                                                            color: isSel ? pal.ink : AveraTokens.textDim,
                                                          ),
                                                          const SizedBox(width: 8),
                                                          const Icon(Icons.folder_outlined, size: 17, color: AveraTokens.gold),
                                                          const SizedBox(width: 8),
                                                          Expanded(
                                                            child: Text(
                                                              folder.name,
                                                              maxLines: 2,
                                                              overflow: TextOverflow.ellipsis,
                                                              style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                                                            ),
                                                          ),
                                                        ],
                                                      ),
                                                    ),
                                                  ),
                                                ),
                                                TextButton(
                                                  style: TextButton.styleFrom(foregroundColor: AveraTokens.textDim),
                                                  onPressed: loading ? null : () => loadLevel(folder.id, [...stack, folder]),
                                                  child: const Text('进入'),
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
                              selected != null ? '已选：${pathOf(selected!)}' : '请点选具体文件夹（不含根目录）',
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                            ),
                            const SizedBox(height: 10),
                            Wrap(
                              alignment: WrapAlignment.end,
                              spacing: 8,
                              runSpacing: 8,
                              children: [
                                OutlinedButton(
                                  style: secBtn,
                                  onPressed: () => Navigator.of(sheetCtx).pop(),
                                  child: const Text('取消'),
                                ),
                                FilledButton(
                                  style: FilledButton.styleFrom(
                                    backgroundColor: pal.accent,
                                    foregroundColor: pal.onAccent,
                                    disabledBackgroundColor: pal.cardHi,
                                    disabledForegroundColor: AveraTokens.textFaint,
                                  ),
                                  onPressed: canPick
                                      ? () {
                                          final chosen = selected!;
                                          Navigator.of(sheetCtx).pop((
                                            id: chosen.id,
                                            name: chosen.name,
                                            path: pathOf(chosen),
                                          ));
                                        }
                                      : null,
                                  child: const Text('下一步命名'),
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
          },
        );
      },
    );
    closed = true;
    sheetChange = null;
    _folderSeq++;
    _openOverlays.remove(sheetRef);
    return picked;
  }

  Future<void> _removeCustomFolder(DownloadDestinationInfo dest) async {
    final cur = _prefs;
    if (cur == null || _busy || _conflict || !dest.custom) return;
    if (cur.rules.any((r) => r.key == dest.key)) {
      _toast('该目录正被规则使用，请先调整或删除对应规则');
      return;
    }
    final captured = _sessionKey;
    final pal = _rulesPaletteOf(context);
    BuildContext? dialogCtx;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        dialogCtx = ctx;
        _openOverlays.add(ctx);
        return AlertDialog(
          backgroundColor: pal.bgRaised,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AveraTokens.rCard),
            side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
          ),
          title: const Text('确认移除常用目录？', style: TextStyle(color: AveraTokens.textPrimary)),
          content: Text(
            '仅从常用目录移除「${dest.displayLabel}」，不会删除云端文件夹或已有文件。',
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
    _openOverlays.remove(dialogCtx);
    if (ok != true || !_sameSession(captured) || !_appResumed) return;
    await _submitChange(
      <String, dynamic>{'action': 'remove', 'key': dest.key},
      okToast: '已移除常用目录',
      badRequestMsg: '该目录正被规则或任务使用，暂不可移除',
    );
  }

  Widget _selectChip(AveraPalette pal, String label, bool selected, VoidCallback onTap) => ChoiceChip(
        showCheckmark: false,
        label: Text(label, maxLines: 1, overflow: TextOverflow.ellipsis),
        selected: selected,
        backgroundColor: pal.card,
        selectedColor: pal.soft,
        side: BorderSide(
          color: selected ? pal.ink.withValues(alpha: 0.42) : AveraTokens.stroke,
          width: 0.75,
        ),
        labelStyle: TextStyle(color: selected ? pal.ink : AveraTokens.textPrimary, fontSize: 12),
        onSelected: (_) => onTap(),
      );

  Widget _pill(String text, Color bg, Color fg, {Color? border}) => Container(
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

  @override
  Widget build(BuildContext context) {
    final pal = _rulesPaletteOf(context);
    final prefs = _prefs;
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
          title: const Text('保存位置与规则', maxLines: 1, overflow: TextOverflow.ellipsis),
          actions: [
            IconButton(
              tooltip: '刷新',
              color: AveraTokens.textDim,
              onPressed: (_accountSwitched || _loading || _busy) ? null : () => _load(),
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        body: _loading && prefs == null
            ? Center(child: CircularProgressIndicator(color: pal.accent))
            : _err != null && prefs == null
                ? ListView(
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
                          onPressed: _accountSwitched
                              ? () => Navigator.of(context).maybePop()
                              : (_loading ? null : () => _load()),
                          child: Text(_accountSwitched ? '返回' : '刷新'),
                        ),
                      ),
                    ],
                  )
                : prefs == null
                    ? const SizedBox.shrink()
                    : _buildContent(pal, prefs),
      ),
    );
  }

  Widget _buildContent(AveraPalette pal, _FolderPreferencesData prefs) {
    final customDests = prefs.customDestinations;
    final hasConfigured = prefs.configuredDestinations.isNotEmpty;
    final secBtn = OutlinedButton.styleFrom(
      visualDensity: VisualDensity.compact,
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );

    return ListView(
      padding: const EdgeInsets.fromLTRB(12, 8, 12, 24),
      children: [
        if (_busy)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: LinearProgressIndicator(
              minHeight: 2,
              backgroundColor: pal.cardHi,
              valueColor: AlwaysStoppedAnimation<Color>(pal.accent),
            ),
          ),
        Container(
          padding: const EdgeInsets.all(11),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: AveraTokens.stroke, width: 0.75),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                widget.provider.displayName,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
              ),
              const SizedBox(height: 4),
              const Text(
                '本次指定优先、然后顺序匹配、最后对应默认目录。不会改动已加入的任务。',
                style: TextStyle(fontSize: 12, height: 1.4, color: AveraTokens.textDim),
              ),
            ],
          ),
        ),
        if (_conflict) ...[
          const SizedBox(height: 8),
          Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: AveraTokens.gold.withValues(alpha: 0.14),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AveraTokens.gold.withValues(alpha: 0.34), width: 0.75),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  '配置已在其他位置更新，请先刷新核验最新状态后再继续修改。',
                  style: TextStyle(fontSize: 12, color: AveraTokens.gold),
                ),
                const SizedBox(height: 8),
                OutlinedButton(
                  style: secBtn,
                  onPressed: _loading ? null : () => _load(),
                  child: const Text('刷新核验'),
                ),
              ],
            ),
          ),
        ],
        if (prefs.needsReview) ...[
          const SizedBox(height: 8),
          Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: AveraTokens.gold.withValues(alpha: 0.12),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AveraTokens.gold.withValues(alpha: 0.3), width: 0.75),
            ),
            child: const Text(
              '部分规则对应的目录需要核对，请确认目标目录仍已配置。',
              style: TextStyle(fontSize: 12, color: AveraTokens.gold),
            ),
          ),
        ],
        const SizedBox(height: 14),
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          spacing: 8,
          runSpacing: 6,
          children: [
            Text(
              '常用目录（自定义 ${customDests.length}）',
              style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
            ),
            OutlinedButton.icon(
              style: secBtn,
              onPressed: (_busy || _conflict || !prefs.connected) ? null : _addCustomFolder,
              icon: const Icon(Icons.create_new_folder_outlined, size: 15),
              label: const Text('添加常用目录'),
            ),
          ],
        ),
        const SizedBox(height: 6),
        if (customDests.isEmpty)
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AveraTokens.stroke, width: 0.75),
            ),
            child: Text(
              prefs.connected
                  ? '暂无自定义常用目录，可添加该服务下的具体云端文件夹供规则或临时指定使用。'
                  : '当前服务尚未连接，连接后可添加具体云端文件夹。',
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          )
        else
          for (final dest in customDests) ...[
            _customDestCard(pal, prefs, dest),
            const SizedBox(height: 8),
          ],
        const SizedBox(height: 10),
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          spacing: 8,
          runSpacing: 6,
          children: [
            Text(
              '顺序匹配规则（${prefs.rules.length}/$_kMaxFolderRules）',
              style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
            ),
            FilledButton.tonalIcon(
              style: FilledButton.styleFrom(
                visualDensity: VisualDensity.compact,
                backgroundColor: pal.soft,
                foregroundColor: pal.ink,
                side: BorderSide(color: pal.ink.withValues(alpha: 0.35), width: 0.75),
              ),
              onPressed: (_busy || _conflict || !hasConfigured || prefs.rules.length >= _kMaxFolderRules)
                  ? null
                  : () => _openRuleEditor(),
              icon: const Icon(Icons.add, size: 16),
              label: const Text('添加规则'),
            ),
          ],
        ),
        const SizedBox(height: 6),
        if (prefs.rules.isEmpty)
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AveraTokens.stroke, width: 0.75),
            ),
            child: Text(
              hasConfigured ? '暂未配置额外规则，新任务将按对应默认目录保存。' : '请先在下载服务页绑定默认目录，再添加匹配规则。',
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          )
        else
          for (var i = 0; i < prefs.rules.length; i++) ...[
            _ruleCard(pal, prefs, i, prefs.rules[i], secBtn),
            if (i + 1 < prefs.rules.length) const SizedBox(height: 8),
          ],
      ],
    );
  }

  Widget _customDestCard(
    AveraPalette pal,
    _FolderPreferencesData prefs,
    DownloadDestinationInfo dest,
  ) {
    final inUse = prefs.rules.any((r) => r.key == dest.key);
    return Container(
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                dest.displayLabel,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
              ),
              if (inUse)
                _pill('规则使用中', pal.soft, pal.ink, border: pal.ink.withValues(alpha: 0.28)),
            ],
          ),
          const SizedBox(height: 4),
          Row(
            children: [
              const Icon(Icons.folder_outlined, size: 15, color: AveraTokens.textDim),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  dest.hasBound ? dest.name : '未绑定目录',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          OutlinedButton(
            style: OutlinedButton.styleFrom(
              visualDensity: VisualDensity.compact,
              backgroundColor: inUse ? pal.cardHi : AveraTokens.danger.withValues(alpha: 0.08),
              foregroundColor: inUse ? AveraTokens.textFaint : AveraTokens.danger,
              side: BorderSide(
                color: inUse ? AveraTokens.stroke : AveraTokens.danger.withValues(alpha: 0.4),
                width: 0.75,
              ),
            ),
            onPressed: (_busy || _conflict) ? null : () => _removeCustomFolder(dest),
            child: Text(inUse ? '被规则使用，暂不可移除' : '移除'),
          ),
        ],
      ),
    );
  }

  Widget _ruleCard(
    AveraPalette pal,
    _FolderPreferencesData prefs,
    int idx,
    _FolderRuleItem rule,
    ButtonStyle secBtn,
  ) {
    final dest = prefs.destinationByKey(rule.key);
    final opts = prefs.options;
    final condPills = <String>[
      if (rule.source.isNotEmpty) '来源：${opts.source[rule.source] ?? rule.source}',
      if (rule.decision.isNotEmpty) '触发：${opts.decision[rule.decision] ?? rule.decision}',
      if (rule.purpose.isNotEmpty) '用途：${opts.purpose[rule.purpose] ?? rule.purpose}',
      if (rule.marks.isNotEmpty) '属性：${rule.marks.join(' + ')}',
    ];
    final targetText = dest == null
        ? '目标目录已失效（请编辑重选）'
        : (dest.hasBound ? '${dest.displayLabel} · ${dest.name}' : '${dest.displayLabel}（未绑定目录）');
    final missingTarget = dest == null || !dest.hasBound;

    return Container(
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: missingTarget ? AveraTokens.gold.withValues(alpha: 0.34) : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              _pill('第 ${idx + 1} 条', pal.soft, pal.ink, border: pal.ink.withValues(alpha: 0.28)),
              for (final text in condPills)
                _pill(text, pal.cardHi, AveraTokens.textPrimary, border: AveraTokens.stroke),
            ],
          ),
          const SizedBox(height: 6),
          Row(
            children: [
              Icon(Icons.folder_outlined, size: 15, color: missingTarget ? AveraTokens.gold : AveraTokens.textDim),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  targetText,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 12, color: missingTarget ? AveraTokens.gold : AveraTokens.textDim),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              OutlinedButton(
                style: secBtn,
                onPressed: (_busy || _conflict || idx == 0) ? null : () => _moveRule(idx, -1),
                child: const Text('上移'),
              ),
              OutlinedButton(
                style: secBtn,
                onPressed: (_busy || _conflict || idx + 1 >= prefs.rules.length) ? null : () => _moveRule(idx, 1),
                child: const Text('下移'),
              ),
              OutlinedButton(
                style: secBtn,
                onPressed: (_busy || _conflict) ? null : () => _openRuleEditor(editIndex: idx),
                child: const Text('编辑'),
              ),
              OutlinedButton(
                style: OutlinedButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  backgroundColor: AveraTokens.danger.withValues(alpha: 0.08),
                  foregroundColor: AveraTokens.danger,
                  side: BorderSide(color: AveraTokens.danger.withValues(alpha: 0.4), width: 0.75),
                ),
                onPressed: (_busy || _conflict) ? null : () => _deleteRule(idx),
                child: const Text('删除'),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
