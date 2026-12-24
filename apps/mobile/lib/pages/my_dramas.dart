import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/formatters.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/glass_kit.dart';
import 'detail_page.dart';
import 'shorts_page.dart';

final RegExp _kDramaRawUriRe = RegExp(
  r'(https?|magnet|ed2k):',
  caseSensitive: false,
);
final RegExp _kDramaCtrlRe = RegExp(r'[\x00-\x1F\x7F]+');

String _cleanDramaText(Object? raw, {int maxLen = 120}) {
  if (raw is! String) return '';
  final s = raw.replaceAll(_kDramaCtrlRe, ' ').trim();
  if (s.isEmpty || _kDramaRawUriRe.hasMatch(s)) return '';
  return s.length > maxLen ? '${s.substring(0, maxLen)}…' : s;
}

int _intVal(Object? raw) {
  if (raw is int) return raw;
  if (raw is num && raw.isFinite) return raw.toInt();
  if (raw is String) return int.tryParse(raw.trim()) ?? 0;
  return 0;
}

double _secVal(Object? raw) {
  if (raw is num && raw.isFinite && raw > 0) return raw.toDouble();
  if (raw is String) {
    final v = double.tryParse(raw.trim());
    if (v != null && v.isFinite && v > 0) return v;
  }
  return 0;
}

String _dramaScopeKeyOf(AveraAppState app) {
  final authed = app.isLoggedIn && app.api.hasAuth;
  return '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${authed ? 1 : 0}';
}

class _MyDramaVersion {
  const _MyDramaVersion({
    required this.itemId,
    required this.sourceId,
    required this.fileKey,
    required this.canonicalKey,
    required this.label,
    required this.online,
    required this.position,
    required this.duration,
    required this.finished,
    required this.episodeLabel,
    required this.where,
    required this.unread,
  });

  final int itemId;
  final int sourceId;
  final String fileKey;
  final String canonicalKey;
  final String label;
  final bool online;
  final double position;
  final double duration;
  final bool finished;
  final String episodeLabel;
  final String where;
  final bool unread;

  static _MyDramaVersion? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final itemId = _intVal(raw['item_id']);
    final sourceId = _intVal(raw['source_id']);
    final ck =
        raw['canonical_key'] is String
            ? (raw['canonical_key'] as String).trim()
            : '';
    final fk =
        raw['file_key'] is String ? (raw['file_key'] as String).trim() : '';
    if (itemId <= 0 || sourceId <= 0 || ck.isEmpty || fk != 'f$sourceId') {
      return null;
    }
    return _MyDramaVersion(
      itemId: itemId,
      sourceId: sourceId,
      fileKey: fk,
      canonicalKey: ck,
      label: _cleanDramaText(raw['label'], maxLen: 64),
      online: raw['online'] == true,
      position: _secVal(raw['position']),
      duration: _secVal(raw['duration']),
      finished: raw['finished'] == true,
      episodeLabel: _cleanDramaText(raw['episode_label'], maxLen: 48),
      where: _cleanDramaText(raw['where'], maxLen: 64),
      unread: raw['unread'] == true,
    );
  }
}

class _MyDramaEpisode {
  const _MyDramaEpisode({
    required this.season,
    required this.number,
    required this.label,
    required this.missing,
    required this.versions,
  });

  final int season;
  final int number;
  final String label;
  final bool missing;
  final List<_MyDramaVersion> versions;

  bool get isMissing => missing || versions.isEmpty;
  bool get hasOnline => versions.any((v) => v.online);
  bool get hasUnread => versions.any((v) => v.unread);

  String get shortLabel {
    if (label.isNotEmpty) return label;
    if (number > 0) return '第$number集';
    return '分集';
  }

  static _MyDramaEpisode? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final season = _intVal(raw['season']);
    final number = _intVal(raw['number']);
    final label = _cleanDramaText(raw['label'], maxLen: 48);
    final versions = <_MyDramaVersion>[];
    if (raw['versions'] is List) {
      for (final entry in raw['versions'] as List) {
        final v = _MyDramaVersion.fromJson(entry);
        if (v != null) versions.add(v);
      }
    }
    if (number <= 0 && label.isEmpty && versions.isEmpty) return null;
    return _MyDramaEpisode(
      season: season > 0 ? season : 0,
      number: number > 0 ? number : 0,
      label: label,
      missing: raw['missing'] == true,
      versions: List<_MyDramaVersion>.unmodifiable(versions),
    );
  }
}

class _MyDramaItem {
  const _MyDramaItem({
    required this.key,
    required this.revision,
    required this.title,
    required this.poster,
    required this.plot,
    required this.status,
    required this.basis,
    required this.following,
    required this.unread,
    required this.total,
    required this.available,
    required this.missing,
    required this.note,
    required this.resume,
    required this.next,
    required this.first,
    required this.episodes,
  });

  final String key;
  final String revision;
  final String title;
  final String poster;
  final String plot;
  final String status;
  final String basis;
  final bool following;
  final int unread;
  final int total;
  final int available;
  final String missing;
  final String note;
  final _MyDramaVersion? resume;
  final _MyDramaVersion? next;
  final _MyDramaVersion? first;
  final List<_MyDramaEpisode> episodes;

  static _MyDramaItem? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final key = raw['key'] is String ? (raw['key'] as String).trim() : '';
    if (key.isEmpty) return null;
    final title = _cleanDramaText(raw['title'], maxLen: 96);
    final episodes = <_MyDramaEpisode>[];
    if (raw['episodes'] is List) {
      for (final entry in raw['episodes'] as List) {
        final ep = _MyDramaEpisode.fromJson(entry);
        if (ep != null) episodes.add(ep);
      }
    }
    return _MyDramaItem(
      key: key,
      revision:
          raw['revision'] is String ? (raw['revision'] as String).trim() : '',
      poster: raw['poster_url'] is String && RegExp(r'^/api/(user|v1)/').hasMatch(raw['poster_url'])
          ? raw['poster_url'] as String : '',
      plot: _cleanDramaText(raw['plot'], maxLen: 480),
      status: _cleanDramaText(raw['status']),
      basis: _cleanDramaText(raw['basis']),
      title: title.isNotEmpty ? title : '未命名剧集',
      following: raw['following'] == true,
      unread: _intVal(raw['unread']).clamp(0, 999999),
      total: _intVal(raw['total']).clamp(0, 999999),
      available: _intVal(raw['available']).clamp(0, 999999),
      missing: _cleanDramaText(raw['missing'], maxLen: 120),
      note: _cleanDramaText(raw['note'], maxLen: 160),
      resume: _MyDramaVersion.fromJson(raw['resume']),
      next: _MyDramaVersion.fromJson(raw['next']),
      first: _MyDramaVersion.fromJson(raw['first']),
      episodes: List<_MyDramaEpisode>.unmodifiable(episodes),
    );
  }
}

List<_MyDramaItem> _parseMyDramas(Map<String, dynamic> raw) {
  final list = raw['items'];
  if (list is! List) return const [];
  final out = <_MyDramaItem>[];
  final seen = <String>{};
  for (final e in list) {
    final parsed = _MyDramaItem.fromJson(e);
    if (parsed != null && seen.add(parsed.key)) out.add(parsed);
  }
  return List<_MyDramaItem>.unmodifiable(out);
}

class MyDramasPage extends StatefulWidget {
  const MyDramasPage({super.key, this.initialFollowingOnly = false});

  final bool initialFollowingOnly;

  @override
  State<MyDramasPage> createState() => _MyDramasPageState();
}

class _MyDramasPageState extends State<MyDramasPage> {
  final ScrollController _scrollCtrl = ScrollController();
  final TextEditingController _searchCtrl = TextEditingController();
  final Set<String> _expandedKeys = <String>{};
  final Set<String> _busyKeys = <String>{};

  String _scopeKey = '';
  int _seq = 0;
  bool _loading = true;
  bool _unsupported = false;
  bool _onlyFollowing = false;
  String _query = '';
  String? _error;
  List<_MyDramaItem> _items = const [];

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final next = _dramaScopeKeyOf(app);
    final authed = app.isLoggedIn && app.api.hasAuth;
    if (_scopeKey == next) return;
    _scopeKey = next;
    _seq++;
    _items = const [];
    _expandedKeys.clear();
    _busyKeys.clear();
    _onlyFollowing = widget.initialFollowingOnly;
    _query = '';
    _searchCtrl.clear();
    _unsupported = false;
    _error = authed ? null : '请先登录后查看我的短剧';
    _loading = authed;
    if (authed) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) unawaited(_load());
      });
    }
  }

  @override
  void dispose() {
    _seq++;
    _scrollCtrl.dispose();
    _searchCtrl.dispose();
    super.dispose();
  }

  bool _sameScope(String captured) {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn &&
        app.api.hasAuth &&
        _dramaScopeKeyOf(app) == captured;
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(msg)));
  }

  String _mapErr(Object err) {
    if (err is ApiException) {
      final c = err.statusCode;
      if (c == 401) return '登录状态已失效，请重新登录';
      if (c == 403) return '当前账号暂不可查看本地短剧';
      if (c == 404 || c == 405 || c == 501) return '当前服务端暂不支持独立本地短剧列表';
      if (c == 409) return '剧集状态已有变化，请刷新后再试';
    }
    return '暂时无法读取本地短剧，请下拉或点击刷新重试';
  }

  Future<void> _load({bool silent = false}) async {
    final app = AveraAppScope.of(context);
    final captured = _scopeKey;
    final seq = ++_seq;
    if (!app.isLoggedIn || !app.api.hasAuth) {
      if (mounted) {
        setState(() {
          _items = const [];
          _loading = false;
          _error = '请先登录后查看我的短剧';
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
      Map<String, dynamic> raw;
      try {
        final hub = await app.api.getJson('/api/v1/short-dramas/hub');
        if (hub['library_items'] is List) {
          raw = {'items': hub['library_items'], 'ok': true};
        } else {
          raw = await app.api.getJson('/api/v1/short-dramas/library');
        }
      } catch (_) {
        raw = await app.api.getJson('/api/v1/short-dramas/library');
      }
      if (!mounted || seq != _seq || !_sameScope(captured)) return;
      final parsed = _parseMyDramas(raw);
      setState(() {
        _items = parsed;
        _loading = false;
        _unsupported = false;
        _error = null;
      });
    } catch (err) {
      if (!mounted || seq != _seq || !_sameScope(captured)) return;
      final code = err is ApiException ? err.statusCode : 0;
      setState(() {
        if (code == 401 || code == 403) _items = const [];
        _unsupported = code == 404 || code == 405 || code == 501;
        _loading = false;
        if (!silent || _items.isEmpty) _error = _mapErr(err);
      });
    }
  }

  Future<void> _toggleFollow(_MyDramaItem drama) async {
    final captured = _scopeKey;
    if (_busyKeys.contains(drama.key) || !_sameScope(captured)) return;
    final seq = ++_seq;
    setState(() => _busyKeys.add(drama.key));
    try {
      final app = AveraAppScope.of(context);
      final raw = await app.api.postJson(
        '/api/v1/short-dramas/library/follow',
        body: <String, dynamic>{'key': drama.key, 'enabled': !drama.following},
      );
      if (!mounted || seq != _seq || !_sameScope(captured)) return;
      setState(() {
        _items = _parseMyDramas(raw);
        _error = null;
      });
      _toast(!drama.following ? '已设为在看，新集到库时提醒' : '已取消在看提醒');
    } catch (err) {
      if (!mounted || !_sameScope(captured)) return;
      _toast(_mapErr(err));
    } finally {
      if (mounted && _sameScope(captured)) {
        setState(() => _busyKeys.remove(drama.key));
      }
    }
  }

  Future<void> _markSeen(_MyDramaItem drama) async {
    final captured = _scopeKey;
    if (drama.unread <= 0 ||
        drama.revision.isEmpty ||
        _busyKeys.contains(drama.key) ||
        !_sameScope(captured)) {
      return;
    }
    final seq = ++_seq;
    setState(() => _busyKeys.add(drama.key));
    try {
      final app = AveraAppScope.of(context);
      final raw = await app.api.postJson(
        '/api/v1/short-dramas/library/seen',
        body: <String, dynamic>{'key': drama.key, 'revision': drama.revision},
      );
      if (!mounted || seq != _seq || !_sameScope(captured)) return;
      setState(() {
        _items = _parseMyDramas(raw);
        _error = null;
      });
      _toast('已清除本剧新集到库提醒');
    } catch (err) {
      if (!mounted || !_sameScope(captured)) return;
      _toast(_mapErr(err));
    } finally {
      if (mounted && _sameScope(captured)) {
        setState(() => _busyKeys.remove(drama.key));
      }
    }
  }

  Future<void> _openVersion(_MyDramaVersion version) async {
    final captured = _scopeKey;
    if (!_sameScope(captured)) return;
    final startSec =
        !version.online
            ? -1.0
            : (!version.finished && version.position > 0
                ? version.position
                : 0.0);
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder:
            (_) => DetailPage(
              canonicalKey: version.canonicalKey,
              initialFileKey: version.fileKey,
              initialStartSec: startSec,
              autoPlayOnEnter: version.online,
            ),
      ),
    );
    if (!mounted || !_sameScope(captured)) return;
    await _load(silent: true);
  }

  Future<void> _pickVersionSheet(_MyDramaItem drama, _MyDramaEpisode ep) async {
    final captured = _scopeKey;
    if (!_sameScope(captured) || ep.versions.isEmpty) return;
    final pal = AveraThemeScope.paletteOf(context);
    final chosen = await showModalBottomSheet<_MyDramaVersion>(
      context: context,
      backgroundColor: pal.bgRaised,
      isScrollControlled: true,
      useSafeArea: true,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
      ),
      builder:
          (ctx) => Padding(
            padding: EdgeInsets.fromLTRB(
              16,
              14,
              16,
              14 + MediaQuery.viewPaddingOf(ctx).bottom,
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        '${drama.title} · ${ep.shortLabel}',
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w600,
                          color: AveraTokens.textPrimary,
                        ),
                      ),
                    ),
                    IconButton(
                      tooltip: '关闭',
                      color: AveraTokens.textDim,
                      onPressed: () => Navigator.of(ctx).pop(),
                      icon: const Icon(Icons.close, size: 20),
                    ),
                  ],
                ),
                const Text(
                  '请选择这一集要播放的版本，进度按版本独立续看。',
                  style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                ),
                const SizedBox(height: 10),
                Flexible(
                  child: SingleChildScrollView(
                    child: Column(
                      children: [
                        for (var i = 0; i < ep.versions.length; i++)
                          _versionRow(ctx, pal, ep.versions[i], i),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
    );
    if (chosen != null && mounted && _sameScope(captured)) {
      await _openVersion(chosen);
    }
  }

  Widget _versionRow(
    BuildContext ctx,
    AveraPalette pal,
    _MyDramaVersion v,
    int idx,
  ) {
    final title = v.label.isNotEmpty ? v.label : '版本 ${idx + 1}';
    final progress =
        v.finished
            ? '已看完'
            : (v.position > 0
                ? (v.duration > 0
                    ? '看到 ${clock(v.position)} / ${clock(v.duration)}'
                    : '看到 ${clock(v.position)}')
                : (v.duration > 0 ? '时长 ${clock(v.duration)}' : '未开始'));
    final meta = <String>[
      v.online ? '在线可播' : '离线详情',
      if (v.where.isNotEmpty) v.where,
      progress,
      if (v.unread) '新到库',
    ].join(' · ');

    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: OutlinedButton(
        style: OutlinedButton.styleFrom(
          alignment: Alignment.centerLeft,
          backgroundColor: v.online ? pal.card : pal.cardHi,
          foregroundColor: AveraTokens.textPrimary,
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          side: BorderSide(
            color:
                v.unread ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
            width: 0.75,
          ),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(10),
          ),
        ),
        onPressed: () => Navigator.of(ctx).pop(v),
        child: Row(
          children: [
            Icon(
              v.online ? Icons.play_arrow_rounded : Icons.info_outline_rounded,
              size: 18,
              color: v.online ? pal.ink : AveraTokens.textDim,
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 13.5,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    meta,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 11.5,
                      color: AveraTokens.textDim,
                      fontFeatures: [FontFeature.tabularFigures()],
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  List<_MyDramaItem> get _filteredItems {
    final q = _query.trim().toLowerCase();
    return _items
        .where((it) {
          if (_onlyFollowing && !it.following) return false;
          if (q.isEmpty) return true;
          return it.title.toLowerCase().contains(q) ||
              it.note.toLowerCase().contains(q);
        })
        .toList(growable: false);
  }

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
      style: TextStyle(fontSize: 11, fontWeight: FontWeight.w500, color: fg),
    ),
  );

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final followingCount = _items.where((e) => e.following).length;
    final visible = _filteredItems;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      appBar: AppBar(
        backgroundColor: AveraTokens.bgRoot,
        surfaceTintColor: Colors.transparent,
        title: const Text('我的短剧', maxLines: 1, overflow: TextOverflow.ellipsis),
        actions: [
          IconButton(
            tooltip: '刷新',
            color: AveraTokens.textDim,
            onPressed: _loading ? null : () => _load(),
            icon: const Icon(Icons.refresh_rounded),
          ),
        ],
      ),
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            if (_items.isNotEmpty) _buildSearchRow(pal, followingCount),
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
                child: _buildBody(pal, visible),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildSearchRow(AveraPalette pal, int followingCount) => Padding(
    padding: const EdgeInsets.fromLTRB(14, 4, 14, 8),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 2),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: AveraTokens.stroke, width: 0.75),
          ),
          child: Row(
            children: [
              const Icon(
                Icons.search_rounded,
                size: 18,
                color: AveraTokens.textFaint,
              ),
              const SizedBox(width: 6),
              Expanded(
                child: TextField(
                  controller: _searchCtrl,
                  style: const TextStyle(
                    fontSize: 13,
                    color: AveraTokens.textPrimary,
                  ),
                  decoration: const InputDecoration(
                    isDense: true,
                    border: InputBorder.none,
                    hintText: '找剧名或备注',
                    hintStyle: TextStyle(
                      fontSize: 12,
                      color: AveraTokens.textFaint,
                    ),
                  ),
                  onChanged: (v) => setState(() => _query = v),
                ),
              ),
              if (_query.isNotEmpty)
                IconButton(
                  tooltip: '清空',
                  padding: EdgeInsets.zero,
                  constraints: const BoxConstraints(
                    minWidth: 30,
                    minHeight: 30,
                  ),
                  icon: const Icon(
                    Icons.close_rounded,
                    size: 17,
                    color: AveraTokens.textFaint,
                  ),
                  onPressed: () {
                    _searchCtrl.clear();
                    setState(() => _query = '');
                  },
                ),
            ],
          ),
        ),
        if (followingCount > 0) ...[
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              ChoiceChip(
                showCheckmark: false,
                label: Text('全部 (${_items.length})'),
                selected: !_onlyFollowing,
                backgroundColor: pal.card,
                selectedColor: pal.soft,
                side: BorderSide(
                  color:
                      !_onlyFollowing
                          ? pal.ink.withValues(alpha: 0.45)
                          : AveraTokens.stroke,
                  width: 0.75,
                ),
                labelStyle: TextStyle(
                  fontSize: 12,
                  color: !_onlyFollowing ? pal.ink : AveraTokens.textDim,
                ),
                onSelected: (_) => setState(() => _onlyFollowing = false),
              ),
              ChoiceChip(
                showCheckmark: false,
                label: Text('在看 ($followingCount)'),
                selected: _onlyFollowing,
                backgroundColor: pal.card,
                selectedColor: pal.soft,
                side: BorderSide(
                  color:
                      _onlyFollowing
                          ? pal.ink.withValues(alpha: 0.45)
                          : AveraTokens.stroke,
                  width: 0.75,
                ),
                labelStyle: TextStyle(
                  fontSize: 12,
                  color: _onlyFollowing ? pal.ink : AveraTokens.textDim,
                ),
                onSelected: (_) => setState(() => _onlyFollowing = true),
              ),
            ],
          ),
        ],
      ],
    ),
  );

  Widget _buildBody(AveraPalette pal, List<_MyDramaItem> visible) {
    if (_loading && _items.isEmpty) {
      return Center(child: CircularProgressIndicator(color: pal.accent));
    }
    if (_error != null && _items.isEmpty) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 64, 24, 24),
        children: [
          AveraEmptyState(
            icon: Icons.video_library_outlined,
            title: _unsupported ? '暂不支持我的短剧' : '无法加载我的短剧',
            subtitle: _error!,
            actionLabel: _unsupported ? null : '刷新',
            onAction: _unsupported ? null : () => _load(),
          ),
        ],
      );
    }
    if (_items.isEmpty) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 64, 24, 24),
        children: const [
          AveraEmptyState(
            icon: Icons.video_library_outlined,
            title: '暂无本地短剧',
            subtitle: '把短剧导入本地或挂载片库并扫描后会自动归集在这里，无需配置外部短剧站点即可选集续看。',
          ),
        ],
      );
    }
    if (visible.isEmpty) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 64, 24, 24),
        children: [
          AveraEmptyState(
            icon: Icons.search_off_rounded,
            title: '没有匹配的短剧',
            subtitle: '可清空搜索词或切换回全部剧集查看',
            actionLabel: '查看全部',
            onAction: () {
              _searchCtrl.clear();
              setState(() {
                _query = '';
                _onlyFollowing = widget.initialFollowingOnly;
              });
            },
          ),
        ],
      );
    }
    return ListView.separated(
      controller: _scrollCtrl,
      physics: const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(14, 4, 14, 28),
      itemCount: visible.length,
      separatorBuilder: (_, __) => const SizedBox(height: 10),
      itemBuilder: (_, idx) => _buildDramaCard(pal, visible[idx]),
    );
  }

  Widget _buildDramaCard(AveraPalette pal, _MyDramaItem drama) {
    final expanded = _expandedKeys.contains(drama.key);
    final busy = _busyKeys.isNotEmpty;

    final _MyDramaVersion? primaryVersion =
        drama.resume ?? drama.next ?? drama.first;
    final String primaryLabel;
    if (drama.resume != null) {
      final v = drama.resume!;
      final epPart = v.episodeLabel.isNotEmpty ? '${v.episodeLabel} ' : '';
      final secPart = v.position > 0 ? clock(v.position) : '';
      final suffix = !v.online ? '（离线）' : '';
      primaryLabel = '继续看 $epPart$secPart$suffix'.trim();
    } else if (drama.next != null) {
      final v = drama.next!;
      final epPart = v.episodeLabel.isNotEmpty ? ' · ${v.episodeLabel}' : '';
      primaryLabel = '下一集$epPart${!v.online ? '（离线）' : ''}';
    } else if (drama.first != null) {
      final v = drama.first!;
      final epPart = v.episodeLabel.isNotEmpty ? ' · ${v.episodeLabel}' : '';
      primaryLabel = '从这集看$epPart${!v.online ? '（离线）' : ''}';
    } else {
      primaryLabel = expanded ? '收起选集' : '展开选集';
    }

    final countLabel =
        drama.total > drama.available
            ? '已收 ${drama.total} 集 · 可播 ${drama.available} 集'
            : '已收 ${drama.total} 集';

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(
          color:
              drama.unread > 0
                  ? pal.ink.withValues(alpha: 0.45)
                  : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            if (drama.poster.isNotEmpty) ...[
              AveraCachedImage(
                url: AveraAppScope.of(context).api.resolveUrl(drama.poster),
                width: 76, height: 108, borderRadius: BorderRadius.circular(10),
              ),
              const SizedBox(width: 12),
            ],
            Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(drama.title, maxLines: 2, overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary)),
              for (final line in [drama.status, drama.plot, drama.basis])
                if (line.isNotEmpty) Padding(
                  padding: const EdgeInsets.only(top: 5),
                  child: Text(line, maxLines: expanded ? 8 : 2, overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                ),
            ])),
          ]),
          const SizedBox(height: 6),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              _pill(
                countLabel,
                pal.cardHi,
                AveraTokens.textDim,
                border: AveraTokens.stroke,
              ),
              if (drama.unread > 0)
                _pill(
                  '新到库 ${drama.unread} 集',
                  pal.soft,
                  pal.ink,
                  border: pal.ink.withValues(alpha: 0.45),
                ),
            ],
          ),
          if (drama.missing.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              drama.missing,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 12,
                color: AveraTokens.gold,
                fontWeight: FontWeight.w500,
              ),
            ),
          ],
          if (drama.note.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              drama.note,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          ],
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              FilledButton.icon(
                style: FilledButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  backgroundColor: pal.accent,
                  foregroundColor: pal.onAccent,
                ),
                onPressed: () {
                  if (primaryVersion != null) {
                    unawaited(_openVersion(primaryVersion));
                  } else {
                    setState(() {
                      if (!_expandedKeys.remove(drama.key)) {
                        _expandedKeys.add(drama.key);
                      }
                    });
                  }
                },
                icon: Icon(
                  primaryVersion == null
                      ? (expanded
                          ? Icons.expand_less_rounded
                          : Icons.expand_more_rounded)
                      : (primaryVersion.online
                          ? Icons.play_arrow_rounded
                          : Icons.info_outline_rounded),
                  size: 16,
                ),
                label: Text(primaryLabel),
              ),
              if (drama.available > 0)
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    backgroundColor: pal.soft,
                    foregroundColor: pal.ink,
                    side: BorderSide(
                      color: pal.ink.withValues(alpha: 0.45),
                      width: 0.75,
                    ),
                  ),
                  onPressed: () {
                    Navigator.of(context).push(
                      MaterialPageRoute(
                        builder: (_) => ShortsPage(
                          initialMode: 'drama',
                          initialDramaKey: drama.key,
                          onClose: () => Navigator.of(context).pop(),
                        ),
                      ),
                    );
                  },
                  icon: const Icon(Icons.bolt_rounded, size: 15),
                  label: const Text('连刷全集'),
                ),
              if (primaryVersion != null && drama.episodes.isNotEmpty)
                OutlinedButton(
                  style: OutlinedButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    backgroundColor: pal.cardHi,
                    foregroundColor: AveraTokens.textPrimary,
                    side: const BorderSide(
                      color: AveraTokens.strokeHi,
                      width: 0.75,
                    ),
                  ),
                  onPressed:
                      () => setState(() {
                        if (!_expandedKeys.remove(drama.key)) {
                          _expandedKeys.add(drama.key);
                        }
                      }),
                  child: Text(expanded ? '收起选集' : '选集'),
                ),
              OutlinedButton(
                style: OutlinedButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  backgroundColor: drama.following ? pal.soft : pal.cardHi,
                  foregroundColor:
                      drama.following ? pal.ink : AveraTokens.textPrimary,
                  side: BorderSide(
                    color:
                        drama.following
                            ? pal.ink.withValues(alpha: 0.4)
                            : AveraTokens.strokeHi,
                    width: 0.75,
                  ),
                ),
                onPressed: busy ? null : () => _toggleFollow(drama),
                child: Text(drama.following ? '在看 · 到库提醒' : '设为在看'),
              ),
              OutlinedButton.icon(
                style: OutlinedButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  backgroundColor: pal.cardHi,
                  foregroundColor: pal.ink,
                  side: BorderSide(
                    color: pal.ink.withValues(alpha: 0.35),
                    width: 0.75,
                  ),
                ),
                onPressed: () => unawaited(_openSniffSheet(drama)),
                icon: const Icon(Icons.travel_explore_rounded, size: 15),
                label: const Text('搜补集'),
              ),
              if (drama.unread > 0 && drama.revision.isNotEmpty)
                TextButton(
                  style: TextButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    foregroundColor: pal.ink,
                  ),
                  onPressed: busy ? null : () => _markSeen(drama),
                  child: const Text('清除新集提醒'),
                ),
            ],
          ),
          if (expanded && drama.episodes.isNotEmpty) ...[
            const SizedBox(height: 10),
            const Divider(height: 1, color: AveraTokens.stroke),
            const SizedBox(height: 10),
            _buildSeasonGrid(pal, drama),
          ],
        ],
      ),
    );
  }

  Widget _buildSeasonGrid(AveraPalette pal, _MyDramaItem drama) {
    final seasonOrder = <int>[];
    final grouped = <int, List<_MyDramaEpisode>>{};
    for (final ep in drama.episodes) {
      if (!grouped.containsKey(ep.season)) {
        seasonOrder.add(ep.season);
        grouped[ep.season] = <_MyDramaEpisode>[];
      }
      grouped[ep.season]!.add(ep);
    }
    final showSeasonHeader =
        seasonOrder.length > 1 ||
        (seasonOrder.length == 1 && seasonOrder.first > 0);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (var i = 0; i < seasonOrder.length; i++) ...[
          if (i > 0) const SizedBox(height: 10),
          if (showSeasonHeader) ...[
            Text(
              seasonOrder[i] > 0 ? '第 ${seasonOrder[i]} 季' : '其他剧集',
              style: const TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w600,
                color: AveraTokens.textDim,
              ),
            ),
            const SizedBox(height: 6),
          ],
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (final ep in grouped[seasonOrder[i]]!)
                _buildEpisodeButton(pal, drama, ep),
            ],
          ),
        ],
      ],
    );
  }

  Widget _buildEpisodeButton(
    AveraPalette pal,
    _MyDramaItem drama,
    _MyDramaEpisode ep,
  ) {
    if (ep.isMissing) {
      return OutlinedButton(
        style: OutlinedButton.styleFrom(
          visualDensity: VisualDensity.compact,
          backgroundColor: AveraTokens.gold.withValues(alpha: 0.1),
          foregroundColor: AveraTokens.gold,
          disabledForegroundColor: AveraTokens.gold,
          side: BorderSide(
            color: AveraTokens.gold.withValues(alpha: 0.4),
            width: 0.75,
          ),
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
        ),
        onPressed: () => unawaited(_openSniffSheet(drama)),
        child: Text(
          '${ep.shortLabel} · 缺',
          style: const TextStyle(fontSize: 11.5),
        ),
      );
    }
    final single = ep.versions.length == 1 ? ep.versions.first : null;
    final tags = <String>[ep.shortLabel];
    if (single != null) {
      if (!single.online) {
        tags.add('离线');
      } else if (single.finished) {
        tags.add('已看');
      } else if (single.position > 0) {
        tags.add(clock(single.position));
      }
      if (single.unread) tags.add('新');
    } else {
      tags.add('${ep.versions.length}版');
      if (ep.hasUnread) tags.add('新');
    }
    final highlight = ep.hasUnread || ep.hasOnline;
    return OutlinedButton(
      style: OutlinedButton.styleFrom(
        visualDensity: VisualDensity.compact,
        backgroundColor: ep.hasUnread ? pal.soft : pal.cardHi,
        foregroundColor: highlight ? pal.ink : AveraTokens.textDim,
        side: BorderSide(
          color:
              ep.hasUnread
                  ? pal.ink.withValues(alpha: 0.48)
                  : (ep.hasOnline
                      ? pal.ink.withValues(alpha: 0.3)
                      : AveraTokens.stroke),
          width: 0.75,
        ),
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      ),
      onPressed: () {
        if (single != null) {
          unawaited(_openVersion(single));
        } else {
          unawaited(_pickVersionSheet(drama, ep));
        }
      },
      child: Text(
        tags.join(' · '),
        style: const TextStyle(
          fontSize: 11.5,
          fontFeatures: [FontFeature.tabularFigures()],
        ),
      ),
    );
  }

  Future<void> _openSniffSheet(_MyDramaItem drama) async {
    final pal = AveraThemeScope.paletteOf(context);
    final app = AveraAppScope.of(context);
    final queryCtrl = TextEditingController(text: drama.title);
    var loading = true;
    var showCollapsed = false;
    String? error;
    List<Map<String, dynamic>> items = const [];
    String suggestedFolder = '短剧 / ${drama.title}';
    String note = '';

    Future<void> runSearch(StateSetter setModalState) async {
      setModalState(() {
        loading = true;
        error = null;
      });
      try {
        final raw = await app.api.postJson(
          '/api/v1/short-dramas/library/sniff',
          body: <String, dynamic>{
            'key': drama.key,
            'title': queryCtrl.text.trim().isEmpty
                ? drama.title
                : queryCtrl.text.trim(),
            'limit': 20,
          },
        );
        final list =
            (raw['items'] is List ? raw['items'] as List : const [])
                .whereType<Map>()
                .map((e) => Map<String, dynamic>.from(e))
                .toList(growable: false);
        final summary =
            raw['local_summary'] is Map
                ? Map<String, dynamic>.from(raw['local_summary'] as Map)
                : const <String, dynamic>{};
        setModalState(() {
          items = list;
          suggestedFolder =
              _cleanDramaText(summary['suggested_folder']) .isNotEmpty
                  ? _cleanDramaText(summary['suggested_folder'])
                  : suggestedFolder;
          note = _cleanDramaText(raw['note'], maxLen: 200);
          loading = false;
        });
      } catch (err) {
        setModalState(() {
          loading = false;
          error = _mapErr(err);
        });
      }
    }

    var started = false;
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: pal.card,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
      ),
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setModalState) {
          if (!started) {
            started = true;
            unawaited(runSearch(setModalState));
          }
          bool collapsedOf(Map<String, dynamic> it) {
            final kind = '${it['match_kind'] ?? ''}';
            return it['already_in_downloads'] == true ||
                kind == 'owned' ||
                kind == 'clip';
          }

          final primary = items.where((e) => !collapsedOf(e)).toList();
          final collapsed = items.where(collapsedOf).toList();

          Widget rowCard(Map<String, dynamic> it) {
            final uri = '${it['uri'] ?? ''}'.trim();
            final title = _cleanDramaText(it['title'], maxLen: 140);
            final label = _cleanDramaText(it['match_label'], maxLen: 80);
            final size = _cleanDramaText(it['size_text'], maxLen: 40);
            final source = _cleanDramaText(it['source'], maxLen: 40);
            final ticket = '${it['download_ticket'] ?? ''}'.trim();
            final inDl = it['already_in_downloads'] == true;
            final downloadable =
                uri.toLowerCase().startsWith('magnet:') ||
                uri.toLowerCase().startsWith('ed2k:');

            return Container(
              margin: const EdgeInsets.only(bottom: 8),
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: pal.cardHi,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: AveraTokens.stroke, width: 0.75),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Wrap(
                    spacing: 6,
                    runSpacing: 4,
                    children: [
                      if (label.isNotEmpty)
                        _pill(
                          label,
                          pal.soft,
                          pal.ink,
                          border: pal.ink.withValues(alpha: 0.35),
                        ),
                      if (inDl)
                        _pill(
                          '已在下载中心',
                          pal.card,
                          AveraTokens.textDim,
                          border: AveraTokens.stroke,
                        ),
                    ],
                  ),
                  const SizedBox(height: 6),
                  Text(
                    title.isNotEmpty ? title : '未命名资源',
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                  if (size.isNotEmpty || source.isNotEmpty) ...[
                    const SizedBox(height: 3),
                    Text(
                      [size, source].where((e) => e.isNotEmpty).join(' · '),
                      style: const TextStyle(
                        fontSize: 11,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  ],
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    children: [
                      if (downloadable && ticket.isNotEmpty && !inDl)
                        FilledButton.tonalIcon(
                          style: FilledButton.styleFrom(
                            visualDensity: VisualDensity.compact,
                            backgroundColor: pal.soft,
                            foregroundColor: pal.ink,
                          ),
                          onPressed: () async {
                            try {
                              await app.api.postJson(
                                '/api/v1/downloads/links/save',
                                body: <String, dynamic>{
                                  'origin': 'discovery',
                                  'title': title.isNotEmpty ? title : drama.title,
                                  'selected_uri': uri,
                                  'download_ticket': ticket,
                                },
                              );
                              if (mounted) _toast('已保存到下载中心待确认链接');
                            } catch (e) {
                              if (mounted) _toast(_mapErr(e));
                            }
                          },
                          icon: const Icon(Icons.download_rounded, size: 15),
                          label: const Text('暂存到下载中心'),
                        ),
                      if (uri.isNotEmpty)
                        OutlinedButton.icon(
                          style: OutlinedButton.styleFrom(
                            visualDensity: VisualDensity.compact,
                            foregroundColor: AveraTokens.textPrimary,
                            side: const BorderSide(
                              color: AveraTokens.strokeHi,
                              width: 0.75,
                            ),
                          ),
                          onPressed: () async {
                            await Clipboard.setData(ClipboardData(text: uri));
                            if (mounted) _toast('已复制链接');
                          },
                          icon: const Icon(Icons.copy_rounded, size: 14),
                          label: const Text('复制'),
                        ),
                    ],
                  ),
                ],
              ),
            );
          }

          return SafeArea(
            child: Padding(
              padding: EdgeInsets.fromLTRB(
                16,
                14,
                16,
                MediaQuery.of(ctx).viewInsets.bottom + 14,
              ),
              child: ConstrainedBox(
                constraints: BoxConstraints(
                  maxHeight: MediaQuery.of(ctx).size.height * 0.8,
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            '搜补集 · ${drama.title}',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 15,
                              fontWeight: FontWeight.w600,
                              color: AveraTokens.textPrimary,
                            ),
                          ),
                        ),
                        IconButton(
                          onPressed: () => Navigator.of(ctx).pop(),
                          icon: const Icon(Icons.close, size: 20),
                          color: AveraTokens.textDim,
                        ),
                      ],
                    ),
                    Text(
                      '建议保存目录：$suggestedFolder（磁力标题仅供参考，推送需人工确认）',
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: AveraTokens.textDim,
                      ),
                    ),
                    const SizedBox(height: 10),
                    Row(
                      children: [
                        Expanded(
                          child: TextField(
                            controller: queryCtrl,
                            style: const TextStyle(
                              fontSize: 13,
                              color: AveraTokens.textPrimary,
                            ),
                            decoration: InputDecoration(
                              isDense: true,
                              hintText: '剧名或别名',
                              filled: true,
                              fillColor: pal.cardHi,
                              border: OutlineInputBorder(
                                borderRadius: BorderRadius.circular(10),
                                borderSide: const BorderSide(
                                  color: AveraTokens.stroke,
                                ),
                              ),
                            ),
                            onSubmitted: (_) => unawaited(runSearch(setModalState)),
                          ),
                        ),
                        const SizedBox(width: 8),
                        FilledButton(
                          style: FilledButton.styleFrom(
                            backgroundColor: pal.accent,
                            foregroundColor: pal.onAccent,
                          ),
                          onPressed:
                              loading ? null : () => unawaited(runSearch(setModalState)),
                          child: const Text('检索'),
                        ),
                      ],
                    ),
                    const SizedBox(height: 10),
                    Flexible(
                      child:
                          loading
                              ? const Center(
                                child: Padding(
                                  padding: EdgeInsets.all(24),
                                  child: CircularProgressIndicator(),
                                ),
                              )
                              : error != null
                              ? Padding(
                                padding: const EdgeInsets.all(12),
                                child: Text(
                                  error!,
                                  style: const TextStyle(
                                    color: AveraTokens.danger,
                                    fontSize: 12.5,
                                  ),
                                ),
                              )
                              : items.isEmpty
                              ? Padding(
                                padding: const EdgeInsets.all(12),
                                child: Text(
                                  note.isNotEmpty
                                      ? note
                                      : '暂未搜到匹配片源，可尝试修改剧名关键词后再试。',
                                  style: const TextStyle(
                                    color: AveraTokens.textDim,
                                    fontSize: 12.5,
                                  ),
                                ),
                              )
                              : SingleChildScrollView(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    for (final it in primary) rowCard(it),
                                    if (collapsed.isNotEmpty) ...[
                                      TextButton(
                                        onPressed:
                                            () => setModalState(
                                              () =>
                                                  showCollapsed = !showCollapsed,
                                            ),
                                        child: Text(
                                          '${showCollapsed ? '收起' : '展开'}已折叠的 ${collapsed.length} 条（已有 / 已在下载 / 剪辑）',
                                        ),
                                      ),
                                      if (showCollapsed)
                                        for (final it in collapsed) rowCard(it),
                                    ],
                                  ],
                                ),
                              ),
                    ),
                  ],
                ),
              ),
            ),
          );
        },
      ),
    );
    queryCtrl.dispose();
  }
}
