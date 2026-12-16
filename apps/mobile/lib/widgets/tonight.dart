import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../core/tonight.dart';
import '../pages/detail_page.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'poster_card.dart';

final _openSession = Expando<String>();
String _sessionOf(AveraAppState app) => app.isLoggedIn ? app.api.sessionKey.trim() : '';

TonightToggleResult toggleTonight(BuildContext context, int itemId) {
  final app = AveraAppScope.of(context);
  final session = _sessionOf(app);
  app.tonight.sync(session);
  if (session.isEmpty || itemId <= 0) return TonightToggleResult.invalid;
  final result = app.tonight.toggle(itemId);
  final messenger = ScaffoldMessenger.maybeOf(context);
  if (messenger == null) return result;
  final accent = AveraThemeScope.paletteOf(context).accent;
  final fallback = Navigator.maybeOf(context)?.context;
  final msg = switch (result) {
    TonightToggleResult.added => '已加入今晚候选（${app.tonight.count}）',
    TonightToggleResult.removed => '已从今晚候选移除',
    TonightToggleResult.full => '今晚候选已满（最多 ${TonightQueue.maxItems} 部）',
    TonightToggleResult.invalid => '',
  };
  if (msg.isNotEmpty) {
    // Scaffold's bottom inset excludes the app's floating tab strip. Keep
    // both the tabs and the shortlist button reachable during feedback.
    final bottom = MediaQuery.sizeOf(context).height >= 500 ? AveraTokens.bottomSafe + 54 : 14.0;
    messenger
      ..removeCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          behavior: SnackBarBehavior.floating,
          duration: const Duration(milliseconds: 2200),
          margin: EdgeInsets.fromLTRB(12, 0, 12, bottom),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 4),
          backgroundColor: AveraTokens.bgRoot,
          content: Row(
            children: [
              Expanded(child: Text(msg, style: const TextStyle(color: AveraTokens.textPrimary))),
              if (app.tonight.isNotEmpty)
                TextButton(
                  child: Text('打开候选', style: TextStyle(color: accent)),
                  onPressed: () {
                    final host =
                        context.mounted
                            ? context
                            : (fallback != null && fallback.mounted ? fallback : null);
                    if (host != null && _sessionOf(app) == session && app.tonight.isNotEmpty) {
                      showTonight(host);
                    }
                  },
                ),
            ],
          ),
        ),
      );
  }
  return result;
}

Future<void> showTonight(BuildContext context) async {
  final app = AveraAppScope.of(context);
  final session = _sessionOf(app);
  app.tonight.sync(session);
  if (session.isEmpty || _openSession[app] == session) return;
  ScaffoldMessenger.maybeOf(context)?.hideCurrentSnackBar();
  _openSession[app] = session;
  try {
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: AveraTokens.bgRoot,
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(20))),
      builder: (_) => const SafeArea(top: false, child: _TonightSheet()),
    );
  } finally {
    if (_openSession[app] == session) _openSession[app] = null;
  }
}

class TonightButton extends StatelessWidget {
  const TonightButton({
    super.key,
    required this.itemId,
    this.compact = false,
    this.saved = false,
    this.onSaveLater,
  });
  final int itemId;
  final bool compact;
  final bool saved;
  final VoidCallback? onSaveLater;
  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (_sessionOf(app).isEmpty || itemId <= 0) return const SizedBox.shrink();
    final accent = AveraThemeScope.paletteOf(context).accent;
    return ListenableBuilder(
      listenable: app.tonight,
      builder: (ctx, _) {
        final added = app.tonight.contains(itemId);
        final fg = added ? accent : AveraTokens.textPrimary;
        return Semantics(
          button: true,
          selected: added,
          label: added ? '已在今晚候选' : '加入今晚候选',
          child: _chip(
            bg: added ? accent.withAlpha(30) : AveraTokens.bgRoot,
            border: added ? accent.withAlpha(180) : AveraTokens.strokeHi,
            minHeight: 36,
            padding: EdgeInsets.symmetric(horizontal: compact ? 10 : 8, vertical: 7),
            onTap: () => toggleTonight(ctx, itemId),
            onLongPress:
                onSaveLater == null
                    ? (app.tonight.isNotEmpty ? () => showTonight(ctx) : null)
                    : () => _laterChoice(ctx),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Icon(
                  added
                      ? Icons.nights_stay_rounded
                      : (compact ? Icons.add_rounded : Icons.nights_stay_outlined),
                  size: 16,
                  color: fg,
                ),
                if (!compact) ...[
                  const SizedBox(width: 4),
                  Flexible(child: _oneLine(added ? '已加入' : '加入今晚', 12.5, fg, FontWeight.w600)),
                ],
              ],
            ),
          ),
        );
      },
    );
  }

  Future<void> _laterChoice(BuildContext context) async {
    final app = AveraAppScope.of(context);
    final session = _sessionOf(app);
    final confirmed = await showModalBottomSheet<bool>(
      context: context,
      backgroundColor: AveraTokens.bgRoot,
      useSafeArea: true,
      builder:
          (context) => SafeArea(
            child: ListTile(
              leading: const Icon(Icons.watch_later_outlined),
              title: Text(saved ? '从稍后再看移除' : '留到以后'),
              onTap: () => Navigator.of(context).pop(true),
            ),
          ),
    );
    if (confirmed == true && context.mounted && session.isNotEmpty && _sessionOf(app) == session) {
      onSaveLater?.call();
    }
  }
}

class TonightLauncher extends StatelessWidget {
  const TonightLauncher({super.key});
  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (_sessionOf(app).isEmpty) return const SizedBox.shrink();
    final accent = AveraThemeScope.paletteOf(context).accent;
    return ListenableBuilder(
      listenable: app.tonight,
      builder: (ctx, _) {
        final count = app.tonight.count;
        if (count <= 0) return const SizedBox.shrink();
        return Semantics(
          button: true,
          label: '今晚候选，共 $count 部',
          child: _chip(
            bg: accent.withAlpha(28),
            border: accent.withAlpha(150),
            radius: 18,
            minHeight: 34,
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
            onTap: () => showTonight(ctx),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.nights_stay_rounded, size: 15, color: accent),
                const SizedBox(width: 4),
                Flexible(child: _oneLine('今晚', 12.5, AveraTokens.textPrimary, FontWeight.w600)),
                const SizedBox(width: 5),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                  decoration: BoxDecoration(color: accent, borderRadius: BorderRadius.circular(10)),
                  child: Text(
                    '$count',
                    maxLines: 1,
                    softWrap: false,
                    style: const TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.w700,
                      color: AveraTokens.bgRoot,
                      fontFeatures: [FontFeature.tabularFigures()],
                    ),
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _TonightEntry {
  const _TonightEntry(
    this.id,
    this.item,
    this.runtime,
    this.sourceCount,
    this.isOnline,
    this.watchLater,
    this.actors,
    this.tags,
  );
  final int id, runtime, sourceCount;
  final MediaItem item;
  final bool isOnline, watchLater;
  final List<String> actors, tags;
  _TonightEntry asSaved() => _TonightEntry(id, item, runtime, sourceCount, isOnline, true, actors, tags);
}

class _TonightSheet extends StatefulWidget {
  const _TonightSheet();
  @override
  State<_TonightSheet> createState() => _TonightSheetState();
}

class _TonightSheetState extends State<_TonightSheet> {
  AveraAppState? _app;
  String _boundSession = '';
  final Map<int, _TonightEntry> _entries = <int, _TonightEntry>{};
  final Set<int> _savingLater = <int>{};
  Set<int> _inFlight = const <int>{};
  int _reqSeq = 0;
  int? _openingId;
  bool _loading = false, _closing = false;
  String? _error, _notice;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    if (_app != app) {
      _app?.tonight.removeListener(_onQueueChanged);
      _app = app;
      app.tonight.addListener(_onQueueChanged);
    }
    final session = _sessionOf(app);
    if (session.isEmpty || (_boundSession.isNotEmpty && _boundSession != session)) {
      final shouldPop = !_closing;
      _reset('');
      _closing = true;
      if (shouldPop) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted || !_closing) return;
          final route = ModalRoute.of(context);
          if (route != null && route.isActive) Navigator.of(context).removeRoute(route);
        });
      }
      return;
    }
    if (_closing) return;
    if (session != _boundSession) {
      _reset(session);
      app.tonight.sync(session);
      if (app.tonight.isNotEmpty) _fetch(rebuild: false);
    }
  }

  void _reset(String next) {
    _boundSession = next;
    _closing = _loading = false;
    _entries.clear();
    _savingLater.clear();
    _inFlight = const <int>{};
    _openingId = null;
    _error = _notice = null;
    _reqSeq++;
  }

  @override
  void dispose() {
    _app?.tonight.removeListener(_onQueueChanged);
    super.dispose();
  }

  void _onQueueChanged() {
    if (!mounted) return;
    final app = _app;
    if (app == null || _sessionOf(app) != _boundSession) {
      setState(() {});
      return;
    }
    _entries.removeWhere((id, _) => !app.tonight.contains(id));
    final ids = app.tonight.ids;
    if (ids.isEmpty) {
      _reqSeq++;
      _inFlight = const <int>{};
      setState(() {
        _loading = false;
        _error = null;
      });
      return;
    }
    if (ids.any((id) => !_entries.containsKey(id) && !_inFlight.contains(id))) {
      _fetch();
    } else {
      setState(() {});
    }
  }

  Future<void> _fetch({bool rebuild = true}) async {
    final app = _app;
    if (app == null) return;
    final reqSession = _sessionOf(app);
    if (reqSession.isEmpty || reqSession != _boundSession) return;
    final reqIds = app.tonight.ids.where((id) => id > 0).toList();
    if (reqIds.isEmpty) {
      _entries.clear();
      _loading = false;
      _error = null;
      if (rebuild) setState(() {});
      return;
    }
    final token = ++_reqSeq, reqRev = app.tonight.revision, reqSet = reqIds.toSet();
    _inFlight = reqSet;
    _loading = true;
    _error = null;
    if (rebuild) setState(() {});
    try {
      final res = await app.api.postJson('/api/v1/discovery/tonight', body: {'ids': reqIds});
      if (!mounted || token != _reqSeq || _sessionOf(app) != reqSession) return;
      final rawItems = res['items'];
      if (rawItems is! List) {
        _failFetch('候选数据异常，请重试');
        return;
      }
      final valid = <int, _TonightEntry>{};
      for (final raw in rawItems) {
        if (raw is! Map) continue;
        final row = Map<String, dynamic>.from(raw);
        final id = _asInt(row['id']);
        if (id <= 0 || row['id'] != id || !reqSet.contains(id) ||
            row['source_count'] is! int || _asInt(row['source_count']) < 0 ||
            row['is_online'] is! bool || row['watch_later'] is! bool) {
          continue;
        }
        try {
          // The shortlist already contains the title. Never guess a poster
          // path or try to sample a cloud video just to draw the card.
          row['cover_hint'] ??= {'title': _asString(row['title']), 'variant': id % 6};
          valid[id] = _TonightEntry(
            id,
            MediaItem.fromJson(row),
            _asInt(row['runtime']),
            _asInt(row['source_count']),
            _asInt(row['source_count']) > 0 && _asBool(row['is_online']),
            _asBool(row['watch_later']),
            _asStrings(row['actors']),
            _asStrings(row['tags']),
          );
        } catch (_) {}
      }
      if (rawItems.length != valid.length) {
        _failFetch('候选解析失败，请重试');
        return;
      }
      if (reqRev != app.tonight.revision) {
        await _fetch();
        return;
      }
      for (final id in reqIds) {
        final e = valid[id];
        if (e != null) {
          _entries[id] = e;
        } else {
          _entries.remove(id);
        }
      }
      _inFlight = const <int>{};
      setState(() {
        _loading = false;
        _error = null;
      });
      app.tonight.removeMissing(reqIds, valid.keys.toSet(), maxRevision: reqRev);
    } catch (_) {
      if (!mounted || token != _reqSeq || _sessionOf(app) != reqSession) return;
      _failFetch('加载候选失败，请重试');
    }
  }

  void _failFetch(String msg) {
    _inFlight = const <int>{};
    setState(() {
      _loading = false;
      _error = msg;
    });
  }

  Future<void> _openDetail(_TonightEntry entry, {required bool play}) async {
    final app = _app;
    if (_openingId != null || app == null) return;
    final reqSession = _sessionOf(app);
    if (reqSession.isEmpty || reqSession != _boundSession) return;
    setState(() {
      _openingId = entry.id;
      _notice = null;
    });
    try {
      final res = await app.api.getJson('/api/user/item/${entry.id}');
      if (!mounted ||
          _sessionOf(app) != reqSession ||
          !app.tonight.contains(entry.id) ||
          ModalRoute.of(context)?.isCurrent != true ||
          _entries[entry.id] == null) {
        return;
      }
      final data = res['item'] is Map ? Map<String, dynamic>.from(res['item'] as Map) : res;
      final ck = _asString(data['canonical_key']).trim();
      if (_asInt(data['id']) != entry.id || ck.isEmpty) {
        setState(() => _notice = '作品信息异常，无法打开详情');
        return;
      }
      final online = data.containsKey('is_online') ? _asBool(data['is_online']) : entry.isOnline;
      await Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder:
              (_) => DetailPage(canonicalKey: ck, autoPlayOnEnter: play && entry.isOnline && online),
        ),
      );
      // The user may have assigned or released a file while the sheet was covered.
      if (mounted && _sessionOf(app) == reqSession && app.tonight.isNotEmpty) {
        await _fetch();
      }
    } catch (_) {
      if (mounted && _sessionOf(app) == reqSession) setState(() => _notice = '获取详情失败，请重试');
    } finally {
      if (mounted && _sessionOf(app) == reqSession) setState(() => _openingId = null);
    }
  }

  Future<void> _saveLater(_TonightEntry entry) async {
    final app = _app;
    if (entry.watchLater || _savingLater.contains(entry.id) || app == null) return;
    final reqSession = _sessionOf(app);
    if (reqSession.isEmpty || reqSession != _boundSession) return;
    setState(() {
      _savingLater.add(entry.id);
      _notice = null;
    });
    try {
      await app.api.postJson('/api/user/watch_later/${entry.id}');
      if (!mounted || _sessionOf(app) != reqSession) return;
      final cur = _entries[entry.id];
      if (cur != null) _entries[entry.id] = cur.asSaved();
      app.bumpRefresh();
      setState(() => _notice = '已留到稍后观看');
    } catch (_) {
      if (mounted && _sessionOf(app) == reqSession) setState(() => _notice = '留到以后失败，请重试');
    } finally {
      if (mounted && _sessionOf(app) == reqSession) setState(() => _savingLater.remove(entry.id));
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (_closing || _sessionOf(app).isEmpty || _boundSession != _sessionOf(app)) {
      return const SizedBox.shrink();
    }
    final accent = AveraThemeScope.paletteOf(context).accent;
    final ids = app.tonight.ids;
    final visible = <_TonightEntry>[
      for (final id in ids)
        if (_entries[id] != null) _entries[id]!,
    ];
    return ConstrainedBox(
      constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(context).height * 0.86),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          const SizedBox(height: 10),
          Container(
            width: 36,
            height: 4,
            decoration: BoxDecoration(
              color: AveraTokens.strokeHi,
              borderRadius: BorderRadius.circular(2),
            ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 10, 8, 8),
            child: Row(
              children: [
                Expanded(
                  child: Wrap(
                    spacing: 8,
                    runSpacing: 4,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      const Text(
                        '今晚候选',
                        style: TextStyle(
                          fontSize: 16,
                          fontWeight: FontWeight.w700,
                          color: AveraTokens.textPrimary,
                        ),
                      ),
                      Text(
                        '${ids.length}/${TonightQueue.maxItems}',
                        style: const TextStyle(
                          fontSize: 12,
                          color: AveraTokens.textDim,
                          fontFeatures: [FontFeature.tabularFigures()],
                        ),
                      ),
                    ],
                  ),
                ),
                if (ids.isNotEmpty)
                  TextButton(
                    onPressed: () {
                      setState(() => _notice = null);
                      app.tonight.clear();
                    },
                    child: const Text('清空', style: TextStyle(color: AveraTokens.textDim)),
                  ),
                IconButton(
                  onPressed: () => Navigator.of(context).pop(),
                  icon: const Icon(Icons.close_rounded, color: AveraTokens.textDim),
                ),
              ],
            ),
          ),
          _loading && visible.isNotEmpty
              ? LinearProgressIndicator(minHeight: 2, color: accent, backgroundColor: AveraTokens.stroke)
              : const Divider(height: 1, color: AveraTokens.stroke),
          if (_notice != null) _banner(_notice!, accent, onClose: () => setState(() => _notice = null)),
          if (_error != null && visible.isNotEmpty) _banner(_error!, AveraTokens.gold, onRetry: _fetch),
          Flexible(child: _body(ids, visible, accent)),
        ],
      ),
    );
  }

  Widget _banner(String text, Color tint, {VoidCallback? onRetry, VoidCallback? onClose}) => Container(
    width: double.infinity,
    padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
    decoration: BoxDecoration(
      color: tint.withAlpha(24),
      border: const Border(bottom: BorderSide(color: AveraTokens.stroke)),
    ),
    child: Row(
      children: [
        Expanded(
          child: Text(text, style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary)),
        ),
        if (onRetry != null)
          TextButton(
            onPressed: _loading ? null : onRetry,
            child: Text('重试', style: TextStyle(color: tint)),
          ),
        if (onClose != null)
          IconButton(
            visualDensity: VisualDensity.compact,
            onPressed: onClose,
            icon: const Icon(Icons.close_rounded, size: 16, color: AveraTokens.textDim),
          ),
      ],
    ),
  );

  Widget _body(List<int> ids, List<_TonightEntry> visible, Color accent) {
    if (ids.isEmpty) {
      return _stateBox([
        const Icon(Icons.nights_stay_outlined, size: 32, color: AveraTokens.textFaint),
        const SizedBox(height: 10),
        const Text(
          '还没有今晚候选',
          style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
        ),
        const SizedBox(height: 4),
        const Text(
          '可将想看的作品先加入此处，方便同屏比较后再决定',
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim),
        ),
      ]);
    }
    if (_loading && visible.isEmpty) {
      return _stateBox([
        SizedBox(
          width: 24,
          height: 24,
          child: CircularProgressIndicator(strokeWidth: 2.4, color: accent),
        ),
        const SizedBox(height: 12),
        const Text('正在加载今晚候选…', style: TextStyle(fontSize: 13, color: AveraTokens.textDim)),
      ]);
    }
    if (_error != null && visible.isEmpty) {
      return _stateBox([
        Text(
          _error!,
          textAlign: TextAlign.center,
          style: const TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary),
        ),
        const SizedBox(height: 12),
        OutlinedButton(
          onPressed: _fetch,
          style: OutlinedButton.styleFrom(
            foregroundColor: accent,
            side: BorderSide(color: accent.withAlpha(160)),
          ),
          child: const Text('重试'),
        ),
      ]);
    }
    return ListView.builder(
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 10),
      shrinkWrap: true,
      itemCount: visible.length,
      itemBuilder:
          (_, i) =>
              Padding(padding: const EdgeInsets.only(bottom: 12), child: _card(visible[i], accent)),
    );
  }

  Widget _stateBox(List<Widget> children) => SingleChildScrollView(
    padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 36),
    child: Column(mainAxisSize: MainAxisSize.min, children: children),
  );

  Widget _card(_TonightEntry entry, Color accent) {
    final busy = _openingId != null,
        opening = _openingId == entry.id,
        saving = _savingLater.contains(entry.id);
    final src =
        entry.sourceCount == 0
            ? '只有资料'
            : entry.isOnline
            ? '有片源'
            : '暂时离线';
    return LayoutBuilder(
      builder:
          (_, c) => Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: AveraTokens.stroke),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                SizedBox(
                  width: (c.maxWidth * 0.30).clamp(76.0, 102.0),
                  child: PosterCard(
                    item: entry.item,
                    allowTonight: false,
                    showAvailability: false,
                    onTap: busy ? null : () => _openDetail(entry, play: false),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      if (entry.item.title.isNotEmpty) ...[
                        Text(
                          entry.item.title,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.w700,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                        const SizedBox(height: 7),
                      ],
                      Wrap(
                        spacing: 6,
                        runSpacing: 4,
                        children: [
                          _pill(src, entry.isOnline ? accent : AveraTokens.textFaint),
                          if (entry.runtime > 0)
                            _pill(
                              entry.runtime < 60
                                  ? '${entry.runtime} 秒'
                                  : '${(entry.runtime / 60).round()} 分钟',
                              AveraTokens.gold,
                            ),
                        ],
                      ),
                      if (entry.actors.isNotEmpty) ...[
                        const SizedBox(height: 8),
                        _oneLine(entry.actors.join(' / '), 12, AveraTokens.textPrimary),
                      ],
                      if (entry.tags.isNotEmpty) ...[
                        const SizedBox(height: 4),
                        Text(
                          entry.tags.take(4).join(' · '),
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                        ),
                      ],
                      const SizedBox(height: 10),
                      Wrap(
                        spacing: 8,
                        runSpacing: 6,
                        children: [
                          _action(
                            opening ? '打开中…' : (entry.isOnline ? '播放' : '看资料'),
                            entry.isOnline ? Icons.play_arrow_rounded : Icons.info_outline_rounded,
                            entry.isOnline ? AveraTokens.bgRoot : AveraTokens.textPrimary,
                            entry.isOnline ? accent : AveraTokens.bgRoot,
                            entry.isOnline ? accent : AveraTokens.strokeHi,
                            busy ? null : () => _openDetail(entry, play: entry.isOnline),
                          ),
                          _action(
                            entry.watchLater ? '已在稍后' : (saving ? '保存中…' : '留到以后'),
                            entry.watchLater ? Icons.check_rounded : Icons.bookmark_add_outlined,
                            entry.watchLater ? AveraTokens.textFaint : AveraTokens.textPrimary,
                            AveraTokens.bgRoot,
                            AveraTokens.strokeHi,
                            entry.watchLater || saving ? null : () => _saveLater(entry),
                          ),
                          _action(
                            '移除',
                            Icons.close_rounded,
                            AveraTokens.textDim,
                            AveraTokens.bgRoot,
                            AveraTokens.stroke,
                            () {
                              setState(() {
                                _notice = null;
                                _entries.remove(entry.id);
                              });
                              _app?.tonight.remove(entry.id);
                            },
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
    );
  }
}

Widget _chip({
  required Color bg,
  required Color border,
  required VoidCallback? onTap,
  VoidCallback? onLongPress,
  double radius = 10,
  double minHeight = 32,
  EdgeInsets padding = const EdgeInsets.symmetric(horizontal: 9, vertical: 6),
  required Widget child,
}) => Material(
  color: bg,
  shape: RoundedRectangleBorder(
    borderRadius: BorderRadius.circular(radius),
    side: BorderSide(color: border),
  ),
  clipBehavior: Clip.antiAlias,
  child: InkWell(
    onTap: onTap,
    onLongPress: onLongPress,
    child: ConstrainedBox(
      constraints: BoxConstraints(minHeight: minHeight),
      child: Padding(padding: padding, child: child),
    ),
  ),
);
Widget _pill(String label, Color color) => Container(
  padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
  decoration: BoxDecoration(
    color: color.withAlpha(24),
    borderRadius: BorderRadius.circular(6),
    border: Border.all(color: color.withAlpha(110), width: 0.7),
  ),
  child: _oneLine(label, 11, color, FontWeight.w600),
);
Widget _action(String label, IconData icon, Color fg, Color bg, Color border, VoidCallback? onTap) =>
    _chip(
      bg: bg,
      border: border,
      radius: 8,
      minHeight: 30,
      onTap: onTap,
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 14, color: fg),
          const SizedBox(width: 4),
          Flexible(child: _oneLine(label, 12, fg, FontWeight.w600)),
        ],
      ),
    );
Widget _oneLine(String text, double size, Color color, [FontWeight weight = FontWeight.w400]) => Text(
  text,
  maxLines: 1,
  overflow: TextOverflow.ellipsis,
  softWrap: false,
  style: TextStyle(fontSize: size, fontWeight: weight, color: color),
);
int _asInt(Object? v) =>
    v is int ? v : (v is num ? v.toInt() : (v is String ? int.tryParse(v.trim()) ?? 0 : 0));
bool _asBool(Object? v) =>
    v is bool
        ? v
        : (v is num ? v != 0 : (v is String && (v.trim().toLowerCase() == 'true' || v.trim() == '1')));
String _asString(Object? v) => v is String ? v : '';
List<String> _asStrings(Object? v) =>
    v is! List
        ? const <String>[]
        : [
          for (final x in v)
            if ((x is String ? x : (x is Map ? _asString(x['name']) : '')).trim().isNotEmpty)
              (x is String ? x : _asString((x as Map)['name'])).trim(),
        ];
