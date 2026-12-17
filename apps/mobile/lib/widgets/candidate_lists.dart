import 'dart:async';
import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'ambient_backdrop.dart';
import 'glass_kit.dart';
import 'stored_links.dart';

const int _kShadowPageSize = 40;
final RegExp _kSafeIdRe = RegExp(r'^[a-z0-9][a-z0-9_-]{1,48}$');
final RegExp _kLinkRefRe = RegExp(r'^[0-9a-f]{32}$');
final RegExp _kCtrlRe = RegExp(r'[\x00-\x1F\x7F]+');
final RegExp _kSchemeRe = RegExp(r'(https?|magnet|ed2k|file):', caseSensitive: false);
final RegExp _kPathRe = RegExp(
  r'([A-Za-z]:\\|\\\\|/(mnt|home|var|etc|tmp|Users|volume\d*)/)',
  caseSensitive: false,
);
final RegExp _kCredRe = RegExp(r'[A-Za-z0-9._%+-]+:[^@\s]+@');

String _cleanText(Object? raw, {int maxLen = 120}) {
  if (raw is! String) return '';
  final s = raw.replaceAll(_kCtrlRe, ' ').trim();
  if (s.isEmpty || _kSchemeRe.hasMatch(s) || _kPathRe.hasMatch(s) || _kCredRe.hasMatch(s)) {
    return '';
  }
  return s.length > maxLen ? '${s.substring(0, maxLen)}…' : s;
}

String _cleanActors(Object? raw) {
  if (raw is String) return _cleanText(raw, maxLen: 96);
  if (raw is List) {
    final out = <String>[];
    for (final e in raw) {
      final t = _cleanText(e, maxLen: 40);
      if (t.isNotEmpty && !out.contains(t)) out.add(t);
      if (out.length >= 6) break;
    }
    return out.join(' / ');
  }
  return '';
}

int _nonNegInt(Object? raw) {
  if (raw is int) return raw >= 0 ? raw : 0;
  if (raw is num && raw.isFinite && raw >= 0) return raw.toInt();
  if (raw is String) {
    final v = int.tryParse(raw.trim());
    return (v != null && v >= 0) ? v : 0;
  }
  return 0;
}

bool _isEligibleAdmin(AveraAppState app) =>
    app.role == 'admin' && app.isLoggedIn && app.api.hasAuth && app.currentUser.id > 0;

String _scopeKeyOf(AveraAppState app) {
  final ok = _isEligibleAdmin(app);
  return '${app.lastServerId}|${app.api.activeBase}|${app.api.lanUrl}|${app.api.wanUrl}|'
      '${app.api.sessionKey}|${app.currentUser.id}|${app.role}|${ok ? 1 : 0}';
}

class _CandidateListEntry {
  const _CandidateListEntry({
    required this.id,
    required this.label,
    required this.revision,
    required this.owner,
    required this.mode,
    required this.forwardWanted,
    required this.total,
  });

  final String id;
  final String label;
  final String revision;
  final int owner;
  final String mode; // 'selection' | 'shadow'
  final bool forwardWanted;
  final int total;

  bool get isSelection => mode == 'selection';

  static _CandidateListEntry? fromJson(Object? raw, int expectedOwner) {
    if (raw is! Map || expectedOwner <= 0) return null;
    final id = raw['id'] is String ? (raw['id'] as String).trim() : '';
    final rev = raw['revision'] is String ? (raw['revision'] as String).trim() : '';
    final owner = _nonNegInt(raw['owner']);
    final mode = raw['mode'] is String ? (raw['mode'] as String).trim() : '';
    if (!_kSafeIdRe.hasMatch(id) ||
        id.contains('..') ||
        !_kLinkRefRe.hasMatch(rev) ||
        owner != expectedOwner ||
        (mode != 'selection' && mode != 'shadow')) {
      return null;
    }
    final label = _cleanText(raw['label'], maxLen: 48);
    return _CandidateListEntry(
      id: id,
      label: label.isNotEmpty ? label : '动态清单',
      revision: rev,
      owner: owner,
      mode: mode,
      forwardWanted: raw['forward_wanted'] == true,
      total: _nonNegInt(raw['total']),
    );
  }
}

List<_CandidateListEntry> _parseEntries(Map<String, dynamic> raw, int ownerId) {
  final list = raw['items'];
  if (list is! List || ownerId <= 0) return const [];
  final out = <_CandidateListEntry>[];
  final seen = <String>{};
  for (final e in list) {
    final parsed = _CandidateListEntry.fromJson(e, ownerId);
    if (parsed != null && seen.add(parsed.id)) out.add(parsed);
  }
  return List<_CandidateListEntry>.unmodifiable(out);
}

typedef _CandidateLink = ({String ref, String label, String protocol});

List<_CandidateLink> _parseLinks(Object? raw) {
  if (raw is! List) return const [];
  final out = <_CandidateLink>[];
  final seen = <String>{};
  for (final e in raw) {
    if (e is! Map) continue;
    final ref = e['ref'] is String ? (e['ref'] as String).trim() : '';
    final protocol = e['protocol'] is String ? (e['protocol'] as String).trim() : '';
    if (!_kLinkRefRe.hasMatch(ref) ||
        (protocol != '磁力' && protocol != '电驴') ||
        !seen.add(ref)) {
      continue;
    }
    final label = _cleanText(e['label'], maxLen: 96);
    out.add((ref: ref, label: label.isNotEmpty ? label : protocol, protocol: protocol));
  }
  return List<_CandidateLink>.unmodifiable(out);
}

class _CandidateItem {
  const _CandidateItem({
    required this.k,
    required this.rev,
    required this.state,
    required this.title,
    required this.actors,
    required this.date,
    required this.kind,
    required this.locked,
    required this.canUndo,
    this.links = const [],
  });

  final String k;
  final int rev;
  final String state;
  final String title;
  final String actors;
  final String date;
  final String kind;
  final bool locked;
  final bool canUndo;
  final List<_CandidateLink> links;

  _CandidateItem copyWith({String? state, int? rev, bool? canUndo}) => _CandidateItem(
        k: k,
        rev: rev ?? this.rev,
        state: state ?? this.state,
        title: title,
        actors: actors,
        date: date,
        kind: kind,
        locked: locked,
        canUndo: canUndo ?? this.canUndo,
        links: links,
      );

  static _CandidateItem? fromJson(Object? raw, {bool parseLinks = false}) {
    if (raw is! Map) return null;
    final k = raw['k'] is String ? (raw['k'] as String).trim() : '';
    if (k.isEmpty || k.length > 128 || _kCtrlRe.hasMatch(k) || _kSchemeRe.hasMatch(k)) {
      return null;
    }
    final state = raw['state'] is String ? (raw['state'] as String).trim().toLowerCase() : '';
    final title = _cleanText(raw['title'], maxLen: 140);
    final locked = raw['locked'] == true;
    return _CandidateItem(
      k: k,
      rev: _nonNegInt(raw['rev']),
      state: state.isNotEmpty ? state : 'review',
      title: title.isNotEmpty ? title : k,
      actors: _cleanActors(raw['actors']),
      date: _cleanText(raw['date'], maxLen: 32),
      kind: _cleanText(raw['kind'], maxLen: 48),
      locked: locked,
      canUndo: raw['canUndo'] == true,
      links: (parseLinks && !locked) ? _parseLinks(raw['links']) : const [],
    );
  }
}

(String, bool) _stateMeta(String state) => switch (state) {
      'review' => ('待选', false),
      'want' => ('想要', true),
      'later' => ('稍后', false),
      'ignore' || 'ignored' => ('不要', false),
      'queued' => ('排队中', true),
      'sending' => ('发送中', true),
      'sent' => ('已发送', true),
      'verify' => ('待核验', true),
      'done' => ('已完成', true),
      'paused' => ('已暂停', false),
      'missing' => ('缺失', false),
      _ => ('状态未知', false),
    };

class CandidateLists extends StatefulWidget {
  const CandidateLists({super.key, required this.onOpenDownloads});

  final VoidCallback onOpenDownloads;

  @override
  State<CandidateLists> createState() => _CandidateListsState();
}

class _CandidateListsState extends State<CandidateLists> with WidgetsBindingObserver {
  String _scopeKey = '';
  bool _visible = true;
  int _seq = 0;
  bool _opening = false;
  List<_CandidateListEntry> _entries = const [];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKeyOf(app);
    final nextVisible = TickerMode.valuesOf(context).enabled;
    final scopeChanged = _scopeKey != nextScope;
    final becameVisible = !_visible && nextVisible;
    final becameHidden = _visible && !nextVisible;
    _visible = nextVisible;
    if (scopeChanged) {
      _scopeKey = nextScope;
      _seq++;
      _opening = false;
      _entries = const [];
      if (_isEligibleAdmin(app) && _visible) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) unawaited(_load());
        });
      }
      return;
    }
    if (becameHidden) {
      _seq++;
      _opening = false;
    } else if (becameVisible && _isEligibleAdmin(app)) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) unawaited(_load());
      });
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _seq++;
      _opening = false;
    } else if (state == AppLifecycleState.resumed && mounted && _visible) {
      final app = AveraAppScope.of(context);
      if (_isEligibleAdmin(app)) unawaited(_load());
    }
  }

  @override
  void dispose() {
    _seq++;
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  bool _sameScope(String captured) {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return _isEligibleAdmin(app) && _scopeKeyOf(app) == captured;
  }

  Future<List<_CandidateListEntry>?> _fetchEntries(AveraAppState app) async {
    final ownerId = app.currentUser.id;
    if (!_isEligibleAdmin(app) || ownerId <= 0) return null;
    final raw = await app.api.getJson('/api/v1/candidate-lists');
    return _parseEntries(raw, ownerId);
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    final captured = _scopeKey;
    final seq = ++_seq;
    if (!_isEligibleAdmin(app)) {
      if (mounted && _entries.isNotEmpty) setState(() => _entries = const []);
      return;
    }
    try {
      final parsed = await _fetchEntries(app);
      if (!mounted || seq != _seq || !_sameScope(captured)) return;
      setState(() => _entries = parsed ?? const []);
    } catch (_) {
      if (!mounted || seq != _seq || !_sameScope(captured)) return;
      if (_entries.isNotEmpty) setState(() => _entries = const []);
    }
  }

  Future<void> _openEntry(_CandidateListEntry entry) async {
    if (_opening) return;
    final app = AveraAppScope.of(context);
    final captured = _scopeKey;
    if (!_isEligibleAdmin(app) || entry.owner != app.currentUser.id) {
      if (mounted && _entries.isNotEmpty) setState(() => _entries = const []);
      return;
    }
    final seq = ++_seq;
    setState(() => _opening = true);
    _CandidateListEntry? verified;
    try {
      final fresh = await _fetchEntries(app);
      if (!mounted || seq != _seq || !_sameScope(captured)) return;
      final list = fresh ?? const <_CandidateListEntry>[];
      setState(() => _entries = list);
      for (final item in list) {
        if (item.id == entry.id && item.owner == app.currentUser.id) {
          verified = item;
          break;
        }
      }
    } catch (_) {
      if (!mounted || seq != _seq || !_sameScope(captured)) return;
      setState(() => _entries = const []);
      return;
    } finally {
      if (mounted) setState(() => _opening = false);
    }
    if (verified == null || !mounted || !_sameScope(captured)) return;
    final target = verified;
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder: (_) => _CandidateListPage(
          entry: target,
          onOpenDownloads: widget.onOpenDownloads,
        ),
      ),
    );
    if (mounted && _visible && _sameScope(captured)) {
      unawaited(_load());
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!_isEligibleAdmin(app) || _entries.isEmpty) {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          for (final entry in _entries)
            GlassCapsule(
              label: entry.total > 0 ? '${entry.label} (${entry.total})' : entry.label,
              icon: entry.isSelection
                  ? Icons.fact_check_outlined
                  : Icons.visibility_outlined,
              fontSize: 12,
              padH: 11,
              padV: 6,
              onTap: _opening ? null : () => _openEntry(entry),
            ),
        ],
      ),
    );
  }
}

class _CandidateListPage extends StatefulWidget {
  const _CandidateListPage({
    required this.entry,
    required this.onOpenDownloads,
  });

  final _CandidateListEntry entry;
  final VoidCallback onOpenDownloads;

  @override
  State<_CandidateListPage> createState() => _CandidateListPageState();
}

class _CandidateListPageState extends State<_CandidateListPage>
    with WidgetsBindingObserver {
  final TextEditingController _searchCtrl = TextEditingController();
  final ScrollController _scrollCtrl = ScrollController();
  final Set<String> _busyKeys = <String>{};

  String _scopeKey = '';
  int _browseSeq = 0;
  int _writeEpoch = 0;
  bool _loading = true;
  bool _picking = false;
  bool _stale = false;
  String? _error;
  String _notice = '';
  String _noticeAction = '';

  // Selection mode state
  String _selFilter = 'all';
  String _selQuery = '';
  List<_CandidateItem> _selItems = const [];

  // Shadow mode state
  String _shadowState = 'all';
  String _shadowQuery = '';
  int _shadowOffset = 0;
  int _shadowTotal = 0;
  List<_CandidateItem> _shadowItems = const [];

  static const List<(String, String)> _kSelFilters = [
    ('all', '全部'),
    ('review', '待选'),
    ('want', '想要'),
    ('later', '稍后'),
    ('ignore', '不要'),
  ];

  static const List<(String, String)> _kShadowStates = [
    ('all', '全部'),
    ('queue', '队列中'),
    ('review', '待选'),
    ('history', '历史'),
    ('ignored', '已忽略'),
  ];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final next = _scopeKeyOf(app);
    if (_scopeKey == next) return;
    _scopeKey = next;
    _browseSeq++;
    _writeEpoch++;
    _busyKeys.clear();
    _selItems = const [];
    _shadowItems = const [];
    _shadowOffset = 0;
    _shadowTotal = 0;
    _notice = '';
    _noticeAction = '';
    if (!_ownerMatches(app)) {
      _loading = false;
      _stale = true;
      _error = '账号或权限已变化，请返回刷新';
      return;
    }
    _stale = false;
    _error = null;
    _loading = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) unawaited(_load());
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _browseSeq++;
      _writeEpoch++;
      if (mounted && (_loading || _busyKeys.isNotEmpty)) {
        setState(() {
          _loading = false;
          _busyKeys.clear();
        });
      }
    } else if (state == AppLifecycleState.resumed && mounted) {
      final app = AveraAppScope.of(context);
      if (_ownerMatches(app) && !_stale) unawaited(_load(silent: true));
    }
  }

  @override
  void dispose() {
    _browseSeq++;
    _writeEpoch++;
    _searchCtrl.dispose();
    _scrollCtrl.dispose();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  bool _ownerMatches(AveraAppState app) =>
      _isEligibleAdmin(app) && app.currentUser.id == widget.entry.owner;

  bool _sameScope(String captured) {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return _ownerMatches(app) && _scopeKeyOf(app) == captured;
  }

  Future<Map<String, dynamic>> _run(
    AveraAppState app,
    String action,
    Map<String, dynamic> payload,
  ) async {
    final res = await app.api.postJson(
      '/api/v1/candidate-lists/${Uri.encodeComponent(widget.entry.id)}',
      body: <String, dynamic>{
        'revision': widget.entry.revision,
        'owner': widget.entry.owner,
        'action': action,
        'payload': payload,
      },
    );
    if (res['ok'] != true || res['result'] is! Map) {
      throw ApiException(500, 'invalid_result');
    }
    return Map<String, dynamic>.from(res['result'] as Map);
  }

  Future<void> _load({bool silent = false}) async {
    if (_busyKeys.isNotEmpty || _picking) return;
    final app = AveraAppScope.of(context);
    final captured = _scopeKey;
    final seq = ++_browseSeq;
    if (!_ownerMatches(app)) {
      if (mounted) {
        setState(() {
          _loading = false;
          _stale = true;
          _selItems = const [];
          _shadowItems = const [];
          _error = '账号或权限已变化，请返回刷新';
        });
      }
      return;
    }
    if (!silent && mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final payload = widget.entry.isSelection
          ? const <String, dynamic>{}
          : <String, dynamic>{
              'state': _shadowState,
              'q': _shadowQuery,
              'offset': _shadowOffset,
              'limit': _kShadowPageSize,
            };
      final result = await _run(app, 'browse', payload);
      if (!mounted || seq != _browseSeq || !_sameScope(captured)) return;
      final rawItems = result['items'];
      final parsed = rawItems is List
          ? rawItems
              .map((e) => _CandidateItem.fromJson(e, parseLinks: widget.entry.isSelection))
              .whereType<_CandidateItem>()
              .toList(growable: false)
          : const <_CandidateItem>[];
      setState(() {
        if (widget.entry.isSelection) {
          _selItems = parsed;
        } else {
          _shadowItems = parsed;
          final total = _nonNegInt(result['total']);
          _shadowTotal = total < parsed.length ? parsed.length : total;
        }
        _loading = false;
        _stale = false;
        _error = null;
      });
    } catch (err) {
      if (!mounted || seq != _browseSeq || !_sameScope(captured)) return;
      final code = err is ApiException ? err.statusCode : 0;
      final msg = code == 409
          ? '清单版本已变更或账号状态变化，请返回刷新后再进入'
          : (code == 401 || code == 403
              ? '当前登录状态或权限不足，请返回核对'
              : '暂时无法读取清单内容，请稍后刷新');
      setState(() {
        _loading = false;
        if (code == 409) {
          _stale = true;
        } else if (code == 401 || code == 403) {
          _stale = true;
          _selItems = const [];
          _shadowItems = const [];
        }
        _error = msg;
        if ((widget.entry.isSelection ? _selItems : _shadowItems).isNotEmpty) {
          _notice = msg;
          _noticeAction = '';
        }
      });
    }
  }

  void _applyWriteError(Object err, String fallback) {
    final code = err is ApiException ? err.statusCode : 0;
    setState(() {
      if (code == 409) {
        _stale = true;
        _notice = '清单状态已变更或存在版本冲突，请返回刷新后再操作';
      } else if (code == 401 || code == 403) {
        _stale = true;
        _notice = '当前账号无权限继续操作，请返回核对';
      } else {
        _notice = fallback;
      }
      _noticeAction = '';
    });
  }

  Future<void> _submitSelectionAction(
    _CandidateItem item,
    String action,
    String op,
  ) async {
    final app = AveraAppScope.of(context);
    final captured = _scopeKey;
    final epoch = _writeEpoch;
    if (!widget.entry.isSelection ||
        _stale ||
        _loading ||
        _picking ||
        item.locked ||
        _busyKeys.isNotEmpty ||
        !_ownerMatches(app)) {
      return;
    }
    setState(() {
      _busyKeys.add(item.k);
      _notice = '';
      _noticeAction = '';
    });
    try {
      final result = await _run(app, action, <String, dynamic>{
        'k': item.k,
        'rev': item.rev,
        'op': op,
      });
      if (!mounted || epoch != _writeEpoch || !_sameScope(captured)) return;
      final resKey = result['k'] is String ? (result['k'] as String).trim() : '';
      final resState = result['state'] is String
          ? (result['state'] as String).trim().toLowerCase()
          : '';
      final rawRev = result['rev'];
      final validState = const {'review', 'want', 'later', 'ignore'}.contains(resState);
      if (resKey != item.k ||
          !validState ||
          rawRev is! int ||
          rawRev <= item.rev ||
          result['submitted'] != false) {
        setState(() {
          _notice = '回执异常，未能确认本次操作，请手动刷新核对';
          _noticeAction = '';
        });
        return;
      }
      final nextCanUndo = result['canUndo'] == true;
      final updated = _selItems
          .map((e) => e.k == item.k
              ? e.copyWith(state: resState, rev: rawRev, canUndo: nextCanUndo)
              : e)
          .toList(growable: false);
      final (msg, act) = switch (op) {
        'want' => widget.entry.forwardWanted
            ? ('已标记想要，将按已授权规则另行核验，非立即发送', 'downloads')
            : ('已记录为想要（仅记录，不发送）', ''),
        'later' => ('已标记为稍后，不会发送', ''),
        'ignore' => ('已标记为不要，不会发送', ''),
        'undo' => ('已撤回上一步决定', ''),
        'restore' => ('已恢复为待选', ''),
        _ => ('已更新状态', ''),
      };
      setState(() {
        _selItems = updated;
        _notice = msg;
        _noticeAction = act;
      });
    } catch (err) {
      if (!mounted || epoch != _writeEpoch || !_sameScope(captured)) return;
      _applyWriteError(err, '操作未完成，未自动重试，请刷新核对后再试');
    } finally {
      if (mounted && epoch == _writeEpoch) {
        setState(() => _busyKeys.remove(item.k));
      }
    }
  }

  Future<void> _saveCandidateLink(_CandidateItem item) async {
    final app = AveraAppScope.of(context);
    final captured = _scopeKey;
    final epoch = _writeEpoch;
    if (!widget.entry.isSelection ||
        _stale ||
        _loading ||
        _picking ||
        item.locked ||
        item.links.isEmpty ||
        _busyKeys.isNotEmpty ||
        !_ownerMatches(app)) {
      return;
    }
    String? chosenRef;
    if (item.links.length == 1) {
      chosenRef = item.links.first.ref;
    } else {
      setState(() => _picking = true);
      try {
        final pal = AveraThemeScope.paletteOf(context);
        String? picked;
        chosenRef = await showModalBottomSheet<String>(
          context: context,
          useSafeArea: true,
          isScrollControlled: true,
          backgroundColor: pal.bgRaised,
          shape: const RoundedRectangleBorder(
            borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
          ),
          builder: (sheet) => StatefulBuilder(
            builder: (sheet, change) {
              final cur = AveraAppScope.of(sheet);
              if (!mounted || epoch != _writeEpoch || !_ownerMatches(cur) || _scopeKeyOf(cur) != captured) {
                return Padding(
                  padding: EdgeInsets.fromLTRB(20, 20, 20, 20 + MediaQuery.viewPaddingOf(sheet).bottom),
                  child: TextButton(onPressed: () => Navigator.pop(sheet), child: const Text('账号状态已变更，返回')),
                );
              }
              return SingleChildScrollView(
                padding: EdgeInsets.fromLTRB(20, 18, 20, 20 + MediaQuery.viewPaddingOf(sheet).bottom),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const Text('选择要保存的一条链接', style: TextStyle(fontSize: 15.5, fontWeight: FontWeight.w700, color: AveraTokens.textPrimary)),
                    const SizedBox(height: 4),
                    const Text('仅保存到下载中心已存链接，不会改动筛选状态，也不发送下载。', style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                    const SizedBox(height: 8),
                    for (final link in item.links)
                      ListTile(
                        contentPadding: EdgeInsets.zero,
                        leading: Icon(
                          picked == link.ref ? Icons.check_circle : Icons.radio_button_unchecked,
                          color: picked == link.ref ? pal.ink : AveraTokens.textFaint,
                        ),
                        title: Text(
                          '${link.protocol} · ${link.label}',
                          maxLines: 3,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                        ),
                        onTap: () => change(() => picked = link.ref),
                      ),
                    const SizedBox(height: 10),
                    FilledButton(
                      style: FilledButton.styleFrom(backgroundColor: pal.accent, foregroundColor: pal.onAccent),
                      onPressed: picked == null ? null : () => Navigator.pop(sheet, picked),
                      child: const Text('保存这条链接'),
                    ),
                  ],
                ),
              );
            },
          ),
        );
      } finally {
        if (mounted) setState(() => _picking = false);
      }
    }
    if (chosenRef == null ||
        !_kLinkRefRe.hasMatch(chosenRef) ||
        !mounted ||
        epoch != _writeEpoch ||
        !_sameScope(captured) ||
        _stale ||
        _loading ||
        _busyKeys.isNotEmpty) {
      return;
    }
    setState(() {
      _busyKeys.add(item.k);
      _notice = '';
      _noticeAction = '';
    });
    try {
      final result = await _run(AveraAppScope.of(context), 'save', <String, dynamic>{
        'k': item.k,
        'rev': item.rev,
        'ref': chosenRef,
      });
      if (!mounted || epoch != _writeEpoch || !_sameScope(captured)) return;
      final resId = result['id'] is String ? (result['id'] as String).trim() : '';
      final created = result['created'];
      if (resId.isEmpty || created is! bool) {
        setState(() {
          _notice = '回执异常，未能确认保存结果，请手动刷新核对';
          _noticeAction = '';
        });
        return;
      }
      setState(() {
        _notice = created ? '链接已保存，尚未下载' : '已在收藏中';
        _noticeAction = 'stored_links';
      });
    } catch (err) {
      if (!mounted || epoch != _writeEpoch || !_sameScope(captured)) return;
      _applyWriteError(err, '保存未完成，未自动重试，请刷新核对后再试');
    } finally {
      if (mounted && epoch == _writeEpoch) {
        setState(() => _busyKeys.remove(item.k));
      }
    }
  }

  void _openDownloadsSafe() {
    final app = AveraAppScope.of(context);
    if (!mounted || !_ownerMatches(app)) return;
    widget.onOpenDownloads();
  }

  void _openStoredLinksSafe() {
    final app = AveraAppScope.of(context);
    if (!mounted || !_ownerMatches(app)) return;
    Navigator.of(context).push(
      MaterialPageRoute<void>(builder: (_) => const StoredLinksPage()),
    );
  }

  void _commitShadowSearch() {
    final next = _searchCtrl.text.trim();
    setState(() {
      _shadowQuery = next;
      _shadowOffset = 0;
    });
    if (_scrollCtrl.hasClients) _scrollCtrl.jumpTo(0);
    unawaited(_load());
  }

  void _goShadowPage(int nextOffset) {
    if (_loading || nextOffset < 0 || nextOffset == _shadowOffset) return;
    setState(() => _shadowOffset = nextOffset);
    if (_scrollCtrl.hasClients) _scrollCtrl.jumpTo(0);
    unawaited(_load());
  }

  List<_CandidateItem> get _visibleSelectionItems {
    final q = _selQuery.trim().toLowerCase();
    return _selItems.where((it) {
      if (_selFilter != 'all' && it.state != _selFilter) return false;
      if (q.isEmpty) return true;
      return it.title.toLowerCase().contains(q) ||
          it.k.toLowerCase().contains(q) ||
          it.actors.toLowerCase().contains(q);
    }).toList(growable: false);
  }

  int _selCount(String key) =>
      key == 'all' ? _selItems.length : _selItems.where((e) => e.state == key).length;

  Widget _badge(String text, AveraPalette pal, {bool accent = false}) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
        decoration: BoxDecoration(
          color: accent ? pal.soft : pal.cardHi,
          borderRadius: BorderRadius.circular(6),
          border: Border.all(
            color: accent ? pal.ink.withValues(alpha: 0.4) : AveraTokens.stroke,
            width: 0.75,
          ),
        ),
        child: Text(
          text,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            fontSize: 11,
            fontWeight: FontWeight.w600,
            color: accent ? pal.ink : AveraTokens.textDim,
          ),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final isSel = widget.entry.isSelection;
    final items = isSel ? _visibleSelectionItems : _shadowItems;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      appBar: AppBar(
        backgroundColor: AveraTokens.bgRoot,
        surfaceTintColor: Colors.transparent,
        title: Text(widget.entry.label, maxLines: 1, overflow: TextOverflow.ellipsis),
        actions: [
          if (widget.entry.forwardWanted || !isSel)
            IconButton(
              tooltip: '下载中心',
              color: AveraTokens.textDim,
              onPressed: _openDownloadsSafe,
              icon: const Icon(Icons.downloading_outlined),
            ),
          IconButton(
            tooltip: '刷新',
            color: AveraTokens.textDim,
            onPressed: (_loading || _picking || _busyKeys.isNotEmpty) ? null : () => _load(),
            icon: const Icon(Icons.refresh_rounded),
          ),
        ],
      ),
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            _buildBanner(pal, isSel),
            if (_notice.isNotEmpty) _buildNoticeBar(pal),
            _buildFilterBar(pal, isSel),
            _buildSearchBar(pal, isSel),
            if (_loading && items.isNotEmpty)
              LinearProgressIndicator(
                minHeight: 2,
                backgroundColor: pal.cardHi,
                valueColor: AlwaysStoppedAnimation<Color>(pal.accent),
              ),
            Expanded(
              child: RefreshIndicator(
                color: pal.accent,
                onRefresh: () => _load(silent: true),
                child: _buildBody(pal, isSel, items),
              ),
            ),
            if (!isSel && _error == null && (_shadowTotal > _kShadowPageSize || _shadowOffset > 0))
              _buildShadowPager(pal),
          ],
        ),
      ),
    );
  }

  Widget _buildBanner(AveraPalette pal, bool isSel) {
    final text = isSel
        ? (widget.entry.forwardWanted
            ? '选「想要」仅记录偏好，将按已授权规则另行核验，不会立即发送；已入队任务在下载中心管理。其他状态不会发送。'
            : '当前清单仅记录筛选结果，所有操作均不会发送或触发下载。')
        : '只读状态清单，不在此发起决定或发送；已入队任务请在下载中心查看。';
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.fromLTRB(12, 4, 12, 8),
      padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 8),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Wrap(
        spacing: 8,
        runSpacing: 4,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(
            text,
            style: const TextStyle(fontSize: 11.5, height: 1.4, color: AveraTokens.textDim),
          ),
          if (widget.entry.forwardWanted || !isSel)
            TextButton(
              style: TextButton.styleFrom(
                foregroundColor: pal.ink,
                visualDensity: VisualDensity.compact,
                padding: const EdgeInsets.symmetric(horizontal: 6),
                minimumSize: const Size(0, 28),
              ),
              onPressed: _openDownloadsSafe,
              child: const Text('打开下载中心', style: TextStyle(fontSize: 12)),
            ),
        ],
      ),
    );
  }

  Widget _buildNoticeBar(AveraPalette pal) => Container(
        width: double.infinity,
        margin: const EdgeInsets.fromLTRB(12, 0, 12, 8),
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
        decoration: BoxDecoration(
          color: pal.soft,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: pal.ink.withValues(alpha: 0.32), width: 0.75),
        ),
        child: Row(
          children: [
            Expanded(
              child: Wrap(
                spacing: 8,
                runSpacing: 4,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  Text(_notice, style: TextStyle(fontSize: 12, color: pal.ink)),
                  if (_noticeAction == 'downloads' || _noticeAction == 'stored_links')
                    TextButton(
                      style: TextButton.styleFrom(
                        foregroundColor: pal.accent,
                        visualDensity: VisualDensity.compact,
                        padding: const EdgeInsets.symmetric(horizontal: 4),
                        minimumSize: const Size(0, 26),
                      ),
                      onPressed: _noticeAction == 'stored_links'
                          ? _openStoredLinksSafe
                          : _openDownloadsSafe,
                      child: Text(
                        _noticeAction == 'stored_links' ? '查看已存链接' : '下载中心',
                        style: const TextStyle(fontSize: 12),
                      ),
                    ),
                ],
              ),
            ),
            IconButton(
              tooltip: '关闭提示',
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 28, minHeight: 28),
              icon: const Icon(Icons.close_rounded, size: 16, color: AveraTokens.textFaint),
              onPressed: () => setState(() {
                _notice = '';
                _noticeAction = '';
              }),
            ),
          ],
        ),
      );

  Widget _buildFilterBar(AveraPalette pal, bool isSel) {
    final options = isSel ? _kSelFilters : _kShadowStates;
    final activeKey = isSel ? _selFilter : _shadowState;
    return SizedBox(
      width: double.infinity,
      child: SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
        child: Row(
          children: [
            for (final opt in options)
              Padding(
                padding: const EdgeInsets.only(right: 8),
                child: ChoiceChip(
                  showCheckmark: false,
                  label: Text(
                    isSel ? '${opt.$2} ${_selCount(opt.$1)}' : opt.$2,
                  ),
                  selected: activeKey == opt.$1,
                  backgroundColor: pal.card,
                  selectedColor: pal.soft,
                  side: BorderSide(
                    color: activeKey == opt.$1
                        ? pal.ink.withValues(alpha: 0.45)
                        : AveraTokens.stroke,
                    width: 0.75,
                  ),
                  labelStyle: TextStyle(
                    fontSize: 12,
                    color: activeKey == opt.$1 ? pal.ink : AveraTokens.textDim,
                    fontWeight: activeKey == opt.$1 ? FontWeight.w600 : FontWeight.w500,
                  ),
                  onSelected: (_) {
                    if (isSel) {
                      setState(() => _selFilter = opt.$1);
                    } else if (_shadowState != opt.$1 || _error != null) {
                      setState(() {
                        _shadowState = opt.$1;
                        _shadowOffset = 0;
                      });
                      if (_scrollCtrl.hasClients) _scrollCtrl.jumpTo(0);
                      unawaited(_load());
                    }
                  },
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildSearchBar(AveraPalette pal, bool isSel) => Padding(
        padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 2),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: AveraTokens.stroke, width: 0.75),
          ),
          child: Row(
            children: [
              const Icon(Icons.search_rounded, size: 18, color: AveraTokens.textFaint),
              const SizedBox(width: 6),
              Expanded(
                child: TextField(
                  controller: _searchCtrl,
                  textInputAction: TextInputAction.search,
                  style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                  decoration: const InputDecoration(
                    isDense: true,
                    border: InputBorder.none,
                    hintText: '搜片名、编号或演员',
                    hintStyle: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                  ),
                  onChanged: (v) {
                    if (isSel) {
                      setState(() => _selQuery = v);
                    } else {
                      setState(() {});
                    }
                  },
                  onSubmitted: (_) {
                    if (!isSel) _commitShadowSearch();
                  },
                ),
              ),
              if (_searchCtrl.text.isNotEmpty || (isSel ? _selQuery.isNotEmpty : _shadowQuery.isNotEmpty))
                IconButton(
                  tooltip: '清空',
                  padding: EdgeInsets.zero,
                  constraints: const BoxConstraints(minWidth: 30, minHeight: 30),
                  icon: const Icon(Icons.close_rounded, size: 17, color: AveraTokens.textFaint),
                  onPressed: () {
                    _searchCtrl.clear();
                    if (isSel) {
                      setState(() => _selQuery = '');
                    } else {
                      setState(() {
                        _shadowQuery = '';
                        _shadowOffset = 0;
                      });
                      if (_scrollCtrl.hasClients) _scrollCtrl.jumpTo(0);
                      unawaited(_load());
                    }
                  },
                ),
              if (!isSel)
                TextButton(
                  style: TextButton.styleFrom(
                    foregroundColor: pal.ink,
                    visualDensity: VisualDensity.compact,
                  ),
                  onPressed: _loading ? null : _commitShadowSearch,
                  child: const Text('搜索', style: TextStyle(fontSize: 12)),
                ),
            ],
          ),
        ),
      );

  Widget _buildBody(AveraPalette pal, bool isSel, List<_CandidateItem> items) {
    if (_loading && items.isEmpty) {
      return Center(child: CircularProgressIndicator(color: pal.accent));
    }
    if (_error != null && items.isEmpty) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 48, 24, 24),
        children: [
          AveraEmptyState(
            icon: Icons.fact_check_outlined,
            title: '无法读取清单',
            subtitle: _error!,
            actionLabel: _stale ? '返回刷新' : '重试',
            onAction: _stale ? () => Navigator.of(context).pop() : () => _load(),
          ),
        ],
      );
    }
    if (items.isEmpty) {
      final hasFilter = isSel
          ? (_selFilter != 'all' || _selQuery.trim().isNotEmpty)
          : (_shadowState != 'all' || _shadowQuery.isNotEmpty);
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 48, 24, 24),
        children: [
          AveraEmptyState(
            icon: Icons.inbox_outlined,
            title: hasFilter ? '没有匹配的条目' : '清单暂无条目',
            subtitle: hasFilter ? '可清空搜索词或切回全部状态查看' : '下拉或点击右上角刷新查看最新内容',
            actionLabel: hasFilter ? '查看全部' : '刷新',
            onAction: hasFilter
                ? () {
                    _searchCtrl.clear();
                    if (isSel) {
                      setState(() {
                        _selFilter = 'all';
                        _selQuery = '';
                      });
                    } else {
                      setState(() {
                        _shadowState = 'all';
                        _shadowQuery = '';
                        _shadowOffset = 0;
                      });
                      unawaited(_load());
                    }
                  }
                : () => _load(),
          ),
        ],
      );
    }
    return ListView.separated(
      controller: _scrollCtrl,
      physics: const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(12, 2, 12, 16),
      itemCount: items.length,
      separatorBuilder: (_, __) => const SizedBox(height: 8),
      itemBuilder: (_, idx) => _buildCard(pal, isSel, items[idx]),
    );
  }

  Widget _buildCard(AveraPalette pal, bool isSel, _CandidateItem item) {
    final busy = _loading || _picking || _busyKeys.isNotEmpty;
    final (stateLabel, stateAccent) = _stateMeta(item.state);
    final showCode = item.k.toLowerCase() != item.title.toLowerCase();
    final metaParts = <String>[
      if (showCode) item.k,
      if (item.date.isNotEmpty) item.date,
      if (item.kind.isNotEmpty) item.kind,
    ].join(' · ');
    final secStyle = OutlinedButton.styleFrom(
      visualDensity: VisualDensity.compact,
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );
    final primaryStyle = OutlinedButton.styleFrom(
      visualDensity: VisualDensity.compact,
      backgroundColor: pal.soft,
      foregroundColor: pal.ink,
      side: BorderSide(color: pal.ink.withValues(alpha: 0.42), width: 0.75),
    );
    final canWrite = isSel && !_stale && !item.locked;
    final canDecide = canWrite && (item.state == 'review' || item.state == 'later');
    final isDecided =
        canWrite && (item.state == 'want' || item.state == 'ignore' || item.state == 'later');

    return Container(
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  item.title,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              _badge(stateLabel, pal, accent: stateAccent),
            ],
          ),
          if (metaParts.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              metaParts,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 11.5,
                color: AveraTokens.textFaint,
                fontFeatures: [FontFeature.tabularFigures()],
              ),
            ),
          ],
          if (item.actors.isNotEmpty) ...[
            const SizedBox(height: 3),
            Text(
              item.actors,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          ],
          if (isSel) ...[
            const SizedBox(height: 8),
            if (item.locked)
              const Text(
                '当前条目已锁定，暂不可更改',
                style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
              )
            else
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  if (canDecide)
                    OutlinedButton(
                      style: primaryStyle,
                      onPressed: busy
                          ? null
                          : () => _submitSelectionAction(item, 'decide', 'want'),
                      child: const Text('想要'),
                    ),
                  if (canDecide && item.state != 'later')
                    OutlinedButton(
                      style: secStyle,
                      onPressed: busy
                          ? null
                          : () => _submitSelectionAction(item, 'decide', 'later'),
                      child: const Text('稍后'),
                    ),
                  if (canDecide)
                    TextButton(
                      style: TextButton.styleFrom(
                        visualDensity: VisualDensity.compact,
                        foregroundColor: AveraTokens.textDim,
                      ),
                      onPressed: busy
                          ? null
                          : () => _submitSelectionAction(item, 'decide', 'ignore'),
                      child: const Text('不要'),
                    ),
                  if (canWrite && item.canUndo)
                    OutlinedButton(
                      style: secStyle,
                      onPressed: busy
                          ? null
                          : () => _submitSelectionAction(item, 'manage', 'undo'),
                      child: const Text('撤回'),
                    ),
                  if (isDecided)
                    TextButton(
                      style: TextButton.styleFrom(
                        visualDensity: VisualDensity.compact,
                        foregroundColor: AveraTokens.textDim,
                      ),
                      onPressed: busy
                          ? null
                          : () => _submitSelectionAction(item, 'manage', 'restore'),
                      child: const Text('恢复待选'),
                    ),
                  if (canWrite && item.links.isNotEmpty)
                    OutlinedButton(
                      style: secStyle,
                      onPressed: busy ? null : () => _saveCandidateLink(item),
                      child: const Text('保存链接到下载中心'),
                    ),
                ],
              ),
          ],
        ],
      ),
    );
  }

  Widget _buildShadowPager(AveraPalette pal) {
    final pages = ((_shadowTotal + _kShadowPageSize - 1) ~/ _kShadowPageSize).clamp(1, 999999);
    final page = (_shadowOffset ~/ _kShadowPageSize) + 1;
    final btnStyle = OutlinedButton.styleFrom(
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );
    return SafeArea(
      top: false,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
        decoration: const BoxDecoration(
          border: Border(top: BorderSide(color: AveraTokens.stroke, width: 0.75)),
        ),
        child: Row(
          children: [
            OutlinedButton(
              style: btnStyle,
              onPressed: _shadowOffset > 0 && !_loading
                  ? () => _goShadowPage((_shadowOffset - _kShadowPageSize).clamp(0, _shadowTotal))
                  : null,
              child: const Text('上一页'),
            ),
            Expanded(
              child: Text(
                '第 $page / $pages 页 · 共 $_shadowTotal 条',
                textAlign: TextAlign.center,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: AveraTokens.textDim, fontSize: 12.5),
              ),
            ),
            OutlinedButton(
              style: btnStyle,
              onPressed: _shadowOffset + _kShadowPageSize < _shadowTotal && !_loading
                  ? () => _goShadowPage(_shadowOffset + _kShadowPageSize)
                  : null,
              child: const Text('下一页'),
            ),
          ],
        ),
      ),
    );
  }
}
