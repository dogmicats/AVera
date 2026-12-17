import 'dart:async';
import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/experience_focus.dart';
import '../pages/detail_page.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'ambient_backdrop.dart';
import 'glass_kit.dart';

const Duration _kWritingPagePoll = Duration(seconds: 5);
const Duration _kWritingRowPoll = Duration(seconds: 6);

const Map<String, String> _kWritingStyleLabels = {
  'ultimate': '交织叙事',
  'light_novel': '轻小说',
  'diary_female': '女主视角',
  'diary_male': '男主视角',
  'erotica': '官能',
  'noir': '速览',
};

String _writingScopeKeyOf(AveraAppState app) {
  final authed = app.isLoggedIn && app.api.hasAuth;
  return '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${authed ? 1 : 0}';
}

int _nonNegInt(Object? raw) {
  if (raw is int) return raw > 0 ? raw : 0;
  if (raw is num && raw.isFinite) {
    final v = raw.toInt();
    return v > 0 ? v : 0;
  }
  return 0;
}

String _cleanWritingText(Object? raw) =>
    raw is String ? raw.trim().replaceAll(RegExp(r'[\r\n\t]+'), ' ') : '';

String _formatWritingTime(String raw) {
  final dt = DateTime.tryParse(raw.trim())?.toLocal();
  if (dt == null) return '';
  String p(int n) => n.toString().padLeft(2, '0');
  final now = DateTime.now();
  if (dt.year == now.year && dt.month == now.month && dt.day == now.day) {
    return '${p(dt.hour)}:${p(dt.minute)}';
  }
  final md = '${p(dt.month)}-${p(dt.day)} ${p(dt.hour)}:${p(dt.minute)}';
  return dt.year == now.year ? md : '${dt.year}-$md';
}

bool _isWritingUnsupported(Object err) =>
    err is ApiException &&
    (err.statusCode == 404 || err.statusCode == 405 || err.statusCode == 501);

class WritingActivityItem {
  const WritingActivityItem({
    required this.ticket,
    required this.itemId,
    required this.title,
    required this.number,
    required this.style,
    required this.chapter,
    required this.written,
    required this.total,
    required this.state,
    required this.seen,
    required this.startedAt,
    required this.updatedAt,
  });

  final String ticket;
  final int itemId;
  final String title;
  final String number;
  final String style;
  final int chapter;
  final int written;
  final int total;
  final String state;
  final bool seen;
  final String startedAt;
  final String updatedAt;

  bool get isWriting => state == 'writing';
  bool get isReady => state == 'ready';
  bool get isInterrupted => state == 'interrupted';
  bool get isFailed => state == 'failed' || state == 'interrupted';
  bool get hasUnread => !seen && (isReady || isFailed);

  String get styleLabel => _kWritingStyleLabels[style] ?? '故事';
  String get scopeLabel => chapter > 0 ? '第 $chapter 章' : '全书';

  String get displayTitle {
    if (title.isNotEmpty && number.isNotEmpty && !title.contains(number)) {
      return '$number · $title';
    }
    if (title.isNotEmpty) return title;
    if (number.isNotEmpty) return number;
    return '作品 #$itemId';
  }

  String get statusLabel {
    switch (state) {
      case 'writing':
        if (total <= 0) return '准备中';
        if (written <= 0) return '准备中 · 共 $total 章';
        return '已写 $written / $total 章';
      case 'ready':
        return '已完成';
      case 'interrupted':
        return '已中断';
      case 'failed':
        return '未完成';
      default:
        return '处理中';
    }
  }

  String get timeLabel =>
      _formatWritingTime(updatedAt.isNotEmpty ? updatedAt : startedAt);

  static WritingActivityItem? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final ticket = _cleanWritingText(raw['ticket']);
    final itemId = _nonNegInt(raw['item_id']);
    if (ticket.isEmpty || itemId <= 0) return null;
    final rawState = _cleanWritingText(raw['state']).toLowerCase();
    final state = switch (rawState) {
      'writing' || 'ready' || 'failed' || 'interrupted' => rawState,
      _ => 'writing',
    };
    return WritingActivityItem(
      ticket: ticket,
      itemId: itemId,
      title: _cleanWritingText(raw['title']),
      number: _cleanWritingText(raw['number']),
      style: _cleanWritingText(raw['style']),
      chapter: _nonNegInt(raw['chapter']),
      written: _nonNegInt(raw['written']),
      total: _nonNegInt(raw['total']),
      state: state,
      seen: raw['seen'] == true,
      startedAt: _cleanWritingText(raw['started_at']),
      updatedAt: _cleanWritingText(raw['updated_at']),
    );
  }
}

List<WritingActivityItem> parseWritingActivityItems(Object? raw) {
  if (raw is! List) return const [];
  final out = <WritingActivityItem>[];
  final seenTickets = <String>{};
  for (final e in raw) {
    final parsed = WritingActivityItem.fromJson(e);
    if (parsed != null && seenTickets.add(parsed.ticket)) {
      out.add(parsed);
    }
  }
  return List<WritingActivityItem>.unmodifiable(out);
}

/// Restrained entry row embedded in ProfilePage's existing grouped card.
class WritingActivityProfileRow extends StatefulWidget {
  const WritingActivityProfileRow({
    super.key,
    this.refreshToken = 0,
  });

  final int refreshToken;

  @override
  State<WritingActivityProfileRow> createState() =>
      _WritingActivityProfileRowState();
}

class _WritingActivityProfileRowState extends State<WritingActivityProfileRow>
    with WidgetsBindingObserver {
  String _scopeKey = '';
  int _seq = 0;
  bool _routeCurrent = true;
  bool _appResumed = true;
  bool _unsupported = false;
  bool _inFlight = false;
  List<WritingActivityItem> _items = const [];
  Timer? _pollTimer;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final wasCurrent = _routeCurrent;
    _routeCurrent =
        !ExperienceFocusBoundary.isOccludedOf(context) &&
        (ModalRoute.of(context)?.isCurrent ?? true) &&
        TickerMode.valuesOf(context).enabled;
    final app = AveraAppScope.of(context);
    final nextScope = _writingScopeKeyOf(app);
    final authed = app.isLoggedIn && app.api.hasAuth;
    if (_scopeKey != nextScope) {
      _scopeKey = nextScope;
      _seq++;
      _stopTimer();
      _items = const [];
      _unsupported = false;
      _inFlight = false;
      if (authed && _routeCurrent && _appResumed) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) unawaited(_load());
        });
      }
      return;
    }
    _syncTimer();
    if (!wasCurrent && _routeCurrent && _appResumed && authed && !_unsupported) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) unawaited(_load());
      });
    }
  }

  @override
  void didUpdateWidget(covariant WritingActivityProfileRow oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.refreshToken != widget.refreshToken &&
        _routeCurrent &&
        _appResumed) {
      _unsupported = false;
      unawaited(_load());
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    if (_appResumed == resumed) return;
    _appResumed = resumed;
    _syncTimer();
    if (resumed && _routeCurrent && !_unsupported) {
      unawaited(_load());
    }
  }

  @override
  void dispose() {
    _seq++;
    _stopTimer();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _stopTimer() {
    _pollTimer?.cancel();
    _pollTimer = null;
  }

  bool get _hasWriting => _items.any((e) => e.isWriting);

  void _syncTimer() {
    if (!mounted) {
      _stopTimer();
      return;
    }
    final app = AveraAppScope.of(context);
    final shouldPoll =
        app.isLoggedIn &&
        app.api.hasAuth &&
        _routeCurrent &&
        _appResumed &&
        !_unsupported &&
        _hasWriting;
    if (!shouldPoll) {
      _stopTimer();
      return;
    }
    _pollTimer ??= Timer.periodic(_kWritingRowPoll, (_) {
      if (!mounted || !_routeCurrent || !_appResumed || _inFlight) return;
      if (!_hasWriting) {
        _stopTimer();
        return;
      }
      unawaited(_load());
    });
  }

  Future<void> _load() async {
    if (!mounted || _inFlight) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth) {
      _stopTimer();
      if (_items.isNotEmpty) setState(() => _items = const []);
      return;
    }
    final captured = _scopeKey;
    final seq = ++_seq;
    _inFlight = true;
    try {
      final res = await app.api.getUserWriting();
      if (!mounted || seq != _seq || _writingScopeKeyOf(AveraAppScope.of(context)) != captured) {
        return;
      }
      final parsed = parseWritingActivityItems(res['items']);
      setState(() {
        _items = parsed;
        _unsupported = false;
      });
      _syncTimer();
    } catch (err) {
      if (!mounted || seq != _seq || _writingScopeKeyOf(AveraAppScope.of(context)) != captured) {
        return;
      }
      if (_isWritingUnsupported(err)) {
        setState(() {
          _items = const [];
          _unsupported = true;
        });
      }
      _syncTimer();
    } finally {
      if (seq == _seq) _inFlight = false;
    }
  }

  Future<void> _openPage() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth) return;
    final captured = _scopeKey;
    _stopTimer();
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder: (_) => WritingActivityPage(initialItems: _items),
      ),
    );
    if (!mounted || _writingScopeKeyOf(AveraAppScope.of(context)) != captured) {
      return;
    }
    await _load();
  }

  String _subtitleText() {
    if (_items.isEmpty) return '查看故事写作进度与最近成稿';
    final writing = _items.where((e) => e.isWriting).toList(growable: false);
    if (writing.isNotEmpty) {
      final top = writing.first;
      return writing.length > 1
          ? '${writing.length} 篇写作中 · ${top.displayTitle}（${top.statusLabel}）'
          : '写作中 · ${top.displayTitle}（${top.statusLabel}）';
    }
    final unread = _items.where((e) => e.hasUnread).toList(growable: false);
    if (unread.isNotEmpty) {
      final top = unread.first;
      return unread.length > 1
          ? '${unread.length} 篇待查看 · ${top.displayTitle}'
          : '${top.statusLabel} · ${top.displayTitle}';
    }
    return '最近 ${_items.length} 条 · ${_items.first.displayTitle}';
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth) return const SizedBox.shrink();
    final pal = AveraThemeScope.paletteOf(context);
    final writingCount = _items.where((e) => e.isWriting).length;
    final unreadCount = _items.where((e) => e.hasUnread).length;
    final badgeText = writingCount > 0
        ? '$writingCount 进行中'
        : (unreadCount > 0 ? '$unreadCount 未读' : '');

    return ListTile(
      leading: Container(
        width: 34,
        height: 34,
        decoration: BoxDecoration(
          color: pal.accent.withValues(alpha: 0.14),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Icon(Icons.edit_note_rounded, size: 18, color: pal.ink),
      ),
      title: Wrap(
        spacing: 6,
        runSpacing: 4,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          const Text(
            '写作记录',
            style: TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.w500,
              color: AveraTokens.textPrimary,
            ),
          ),
          if (badgeText.isNotEmpty)
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1.5),
              decoration: BoxDecoration(
                color: pal.soft,
                borderRadius: BorderRadius.circular(999),
                border: Border.all(
                  color: pal.ink.withValues(alpha: 0.35),
                  width: 0.6,
                ),
              ),
              child: Text(
                badgeText,
                style: TextStyle(
                  fontSize: 10,
                  fontWeight: FontWeight.w600,
                  color: pal.ink,
                ),
              ),
            ),
        ],
      ),
      subtitle: Text(
        _subtitleText(),
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
      ),
      trailing: const Icon(
        Icons.chevron_right_rounded,
        size: 18,
        color: AveraTokens.textFaint,
      ),
      onTap: _openPage,
    );
  }
}

/// Dedicated page listing the current user's writing jobs in server order.
class WritingActivityPage extends StatefulWidget {
  const WritingActivityPage({
    super.key,
    this.initialItems = const [],
  });

  final List<WritingActivityItem> initialItems;

  @override
  State<WritingActivityPage> createState() => _WritingActivityPageState();
}

class _WritingActivityPageState extends State<WritingActivityPage>
    with WidgetsBindingObserver {
  String _scopeKey = '';
  int _seq = 0;
  bool _routeCurrent = true;
  bool _appResumed = true;
  bool _loading = true;
  bool _unsupported = false;
  bool _inFlight = false;
  String? _error;
  List<WritingActivityItem> _items = const [];
  Timer? _pollTimer;

  @override
  void initState() {
    super.initState();
    _items = List<WritingActivityItem>.from(widget.initialItems);
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final wasCurrent = _routeCurrent;
    _routeCurrent =
        !ExperienceFocusBoundary.isOccludedOf(context) &&
        (ModalRoute.of(context)?.isCurrent ?? true) &&
        TickerMode.valuesOf(context).enabled;
    final app = AveraAppScope.of(context);
    final nextScope = _writingScopeKeyOf(app);
    final authed = app.isLoggedIn && app.api.hasAuth;
    if (_scopeKey != nextScope) {
      final initial = _scopeKey.isEmpty;
      _scopeKey = nextScope;
      _seq++;
      _stopTimer();
      _inFlight = false;
      _unsupported = false;
      if (!initial) {
        _items = const [];
      }
      if (!authed) {
        _items = const [];
        _loading = false;
        _error = '请先登录后查看写作记录';
        return;
      }
      _error = null;
      _loading = _items.isEmpty;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) unawaited(_load(silent: _items.isNotEmpty));
      });
      return;
    }
    _syncTimer();
    if (!wasCurrent && _routeCurrent && _appResumed && authed && !_unsupported) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) unawaited(_load(silent: true));
      });
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    if (_appResumed == resumed) return;
    _appResumed = resumed;
    _syncTimer();
    if (resumed && _routeCurrent && !_unsupported) {
      unawaited(_load(silent: true));
    }
  }

  @override
  void dispose() {
    _seq++;
    _stopTimer();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _stopTimer() {
    _pollTimer?.cancel();
    _pollTimer = null;
  }

  bool get _hasWriting => _items.any((e) => e.isWriting);

  void _syncTimer() {
    if (!mounted) {
      _stopTimer();
      return;
    }
    final app = AveraAppScope.of(context);
    final shouldPoll =
        app.isLoggedIn &&
        app.api.hasAuth &&
        _routeCurrent &&
        _appResumed &&
        !_unsupported &&
        _hasWriting;
    if (!shouldPoll) {
      _stopTimer();
      return;
    }
    _pollTimer ??= Timer.periodic(_kWritingPagePoll, (_) {
      if (!mounted || !_routeCurrent || !_appResumed || _inFlight) return;
      if (!_hasWriting) {
        _stopTimer();
        return;
      }
      unawaited(_load(silent: true));
    });
  }

  Future<void> _load({bool silent = false}) async {
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.api.hasAuth) {
      _stopTimer();
      setState(() {
        _items = const [];
        _loading = false;
        _error = '请先登录后查看写作记录';
      });
      return;
    }
    if (silent && _inFlight) return;
    final captured = _scopeKey;
    final seq = ++_seq;
    _inFlight = true;
    if (!silent) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final res = await app.api.getUserWriting();
      if (!mounted || seq != _seq || _writingScopeKeyOf(AveraAppScope.of(context)) != captured) {
        return;
      }
      final parsed = parseWritingActivityItems(res['items']);
      setState(() {
        _items = parsed;
        _loading = false;
        _unsupported = false;
        _error = null;
      });
      _syncTimer();
    } catch (err) {
      if (!mounted || seq != _seq || _writingScopeKeyOf(AveraAppScope.of(context)) != captured) {
        return;
      }
      final code = err is ApiException ? err.statusCode : 0;
      setState(() {
        if (code == 401 || code == 403) {
          _items = const [];
        }
        _loading = false;
        _unsupported = _isWritingUnsupported(err);
        if (!silent || _items.isEmpty) {
          _error = code == 401
              ? '登录状态已失效，请重新登录'
              : (code == 403
                  ? '当前账号暂不可查看写作记录'
                  : (_unsupported
                      ? '当前服务端暂不支持写作记录，升级后可在此找回进度与成稿'
                      : '暂时无法获取写作记录，请下拉或点击刷新重试'));
        }
      });
      _syncTimer();
    } finally {
      if (seq == _seq) _inFlight = false;
    }
  }

  Future<void> _openItem(WritingActivityItem item) async {
    final app = AveraAppScope.of(context);
    final captured = _scopeKey;
    if (!app.isLoggedIn || !app.api.hasAuth || _writingScopeKeyOf(app) != captured) {
      return;
    }
    _stopTimer();
    await openWritingStoryReader(
      context,
      itemId: item.itemId,
      resumeTicket: item.ticket,
      fallbackTitle: item.title.isNotEmpty ? item.title : item.number,
      fallbackCanonicalKey: item.number,
      style: item.style,
      initialChapter: item.chapter,
    );
    if (!mounted || _writingScopeKeyOf(AveraAppScope.of(context)) != captured) {
      return;
    }
    await _load(silent: true);
  }

  Color _stateColor(WritingActivityItem item, AveraPalette pal) {
    if (item.state == 'failed') return AveraTokens.danger;
    if (item.isInterrupted) return AveraTokens.gold;
    return pal.ink;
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
          style: TextStyle(
            fontSize: 11.5,
            fontWeight: FontWeight.w500,
            color: fg,
          ),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      appBar: AppBar(
        backgroundColor: AveraTokens.bgRoot,
        surfaceTintColor: Colors.transparent,
        title: const Text('写作记录', maxLines: 1, overflow: TextOverflow.ellipsis),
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
            if (_hasWriting)
              Padding(
                padding: const EdgeInsets.fromLTRB(14, 0, 14, 8),
                child: Container(
                  width: double.infinity,
                  padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 7),
                  decoration: BoxDecoration(
                    color: pal.card,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: AveraTokens.stroke, width: 0.75),
                  ),
                  child: const Text(
                    '有进行中的写作，离开页面仅停止查询，不会中断写作。',
                    style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                  ),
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
          ],
        ),
      ),
    );
  }

  Widget _buildBody(AveraPalette pal) {
    if (_loading && _items.isEmpty) {
      return Center(child: CircularProgressIndicator(color: pal.accent));
    }
    if (_error != null && _items.isEmpty) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 64, 24, 24),
        children: [
          AveraEmptyState(
            icon: Icons.edit_note_rounded,
            title: _unsupported ? '暂不支持写作记录' : '无法读取写作记录',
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
            icon: Icons.menu_book_outlined,
            title: '暂无写作记录',
            subtitle: '在作品故事模式发起写作或单章换视角后，进度与成稿会留在这里，随时可找回。',
          ),
        ],
      );
    }
    return ListView.separated(
      physics: const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(14, 6, 14, 28),
      itemCount: _items.length,
      separatorBuilder: (_, __) => const SizedBox(height: 10),
      itemBuilder: (_, idx) => _buildCard(pal, _items[idx]),
    );
  }

  Widget _buildCard(AveraPalette pal, WritingActivityItem item) {
    final stColor = _stateColor(item, pal);
    final timeStr = item.timeLabel;
    return Material(
      color: pal.card,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(
          color: item.hasUnread
              ? pal.ink.withValues(alpha: 0.42)
              : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () => _openItem(item),
        child: Padding(
          padding: const EdgeInsets.all(13),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Text(
                      item.displayTitle,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w600,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ),
                  const SizedBox(width: 6),
                  const Icon(
                    Icons.chevron_right_rounded,
                    size: 18,
                    color: AveraTokens.textFaint,
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  _pill(
                    item.statusLabel,
                    stColor.withValues(alpha: 0.14),
                    stColor,
                    border: stColor.withValues(alpha: 0.36),
                  ),
                  _pill(
                    item.styleLabel,
                    pal.cardHi,
                    AveraTokens.textDim,
                    border: AveraTokens.stroke,
                  ),
                  _pill(
                    item.scopeLabel,
                    pal.cardHi,
                    AveraTokens.textDim,
                    border: AveraTokens.stroke,
                  ),
                  if (item.hasUnread)
                    _pill(
                      '未读',
                      pal.soft,
                      pal.ink,
                      border: pal.ink.withValues(alpha: 0.35),
                    ),
                  if (timeStr.isNotEmpty)
                    Text(
                      timeStr,
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: AveraTokens.textFaint,
                      ),
                    ),
                ],
              ),
              if (item.isFailed) ...[
                const SizedBox(height: 6),
                const Text(
                  '本次未能完成，点此查看说明或打开已存旧稿；重写需手动确认。',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
