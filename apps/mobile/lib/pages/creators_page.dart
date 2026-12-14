import 'package:flutter/material.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/glass_kit.dart';
import 'detail_page.dart';

class _LibCreator {
  const _LibCreator(
    this.id,
    this.name,
    this.creatorKind,
    this.itemCount,
    this.platform,
    this.previews,
  );
  final int id, itemCount;
  final String name, creatorKind, platform;
  final List<String> previews;
}

class _CreatorWork {
  const _CreatorWork(this.id, this.canonicalKey, this.number, this.title);
  final int id;
  final String canonicalKey, number, title;
}

class _DiscoverCreator {
  const _DiscoverCreator(
    this.key,
    this.canonicalName,
    this.displayName,
    this.platform,
    this.previews,
    this.aliases,
    this.handles,
    this.kind,
    this.subscribed,
    this.trendBadge,
    this.bio,
  );
  final String key, canonicalName, displayName, platform, kind, trendBadge, bio;
  final List<String> previews, aliases, handles;
  final bool subscribed;
}

class _SniffItem {
  const _SniffItem(
    this.uri,
    this.title,
    this.label,
    this.sizeText,
    this.source,
  );
  final String uri, title, label, sizeText, source;
}

final RegExp _kHttpRe = RegExp(r'https?://\S+', caseSensitive: false);
final RegExp _kMagRe = RegExp(r'magnet:\S+', caseSensitive: false);
final RegExp _kEd2kRe = RegExp(r'ed2k:\S+', caseSensitive: false);
final RegExp _kCredRe = RegExp(
  r'[a-z0-9._%+-]+:[^@\s]+@',
  caseSensitive: false,
);

String _cleanText(dynamic raw) =>
    raw is! String
        ? ''
        : raw
            .replaceAll(_kHttpRe, '外部来源')
            .replaceAll(_kMagRe, '磁力线索')
            .replaceAll(_kEd2kRe, '电驴线索')
            .replaceAll(_kCredRe, '')
            .trim();

int _safeInt(dynamic raw) {
  if (raw is int) return raw;
  if (raw is num && raw.isFinite) return raw.toInt();
  return raw is String ? (int.tryParse(raw) ?? 0) : 0;
}

List<String> _strList(dynamic raw, {required bool clean}) {
  if (raw is! List) return const [];
  final out = <String>[];
  for (final e in raw) {
    if (e is! String) continue;
    final v = clean ? _cleanText(e) : e.trim();
    if (v.isNotEmpty && !out.contains(v)) out.add(v);
  }
  return out;
}

String _originOf(String raw) {
  final u = Uri.tryParse(raw.trim());
  if (u == null ||
      (u.scheme != 'http' && u.scheme != 'https') ||
      u.host.isEmpty) {
    return '';
  }
  return '${u.scheme.toLowerCase()}://${u.authority.toLowerCase()}';
}

String _safeMediaUrl(AveraApiClient api, String raw) {
  final s = raw.trim();
  if (s.isEmpty || s.startsWith('//') || s.contains('\\')) return '';
  if (s.startsWith('/api/')) {
    final r = api.resolveUrl(s);
    return (r.startsWith('http://') || r.startsWith('https://')) ? r : '';
  }
  final target = _originOf(s);
  if (target.isEmpty || !Uri.parse(s).path.startsWith('/api/')) return '';
  for (final base in [api.activeBase, api.lanUrl, api.wanUrl]) {
    if (_originOf(base) == target) return s;
  }
  return '';
}

List<String> _collectPreviews(
  AveraApiClient api,
  dynamic imgs,
  dynamic posters,
  dynamic avatar,
) {
  final raw = <String>[
    ..._strList(imgs, clean: false),
    ..._strList(posters, clean: false),
  ];
  if (avatar is String && avatar.trim().isNotEmpty) raw.add(avatar.trim());
  final out = <String>[];
  for (final entry in raw) {
    final u = _safeMediaUrl(api, entry);
    if (u.isNotEmpty && !out.contains(u)) out.add(u);
  }
  return out;
}

List<_LibCreator> _parseLib(AveraApiClient api, Map<String, dynamic> obj) {
  final raw = obj['items'];
  if (raw is! List) return const [];
  final out = <_LibCreator>[];
  for (final e in raw) {
    if (e is! Map) continue;
    final m = Map<String, dynamic>.from(e);
    final id = _safeInt(m['id']);
    if (id <= 0) continue;
    final name = _cleanText(m['name']);
    final cnt = _safeInt(m['item_count']);
    out.add(
      _LibCreator(
        id,
        name.isNotEmpty ? name : '创作者 #$id',
        _cleanText(m['creator_kind']),
        cnt < 0 ? 0 : cnt,
        _cleanText(m['platform']),
        _collectPreviews(
          api,
          m['preview_images'],
          m['preview_posters'],
          m['avatar_url'],
        ),
      ),
    );
  }
  return out;
}

List<_CreatorWork> _parseWorks(Map<String, dynamic> obj) {
  final raw = obj['works'];
  if (raw is! List) return const [];
  final out = <_CreatorWork>[];
  for (final e in raw) {
    if (e is! Map) continue;
    final m = Map<String, dynamic>.from(e);
    final numStr = _cleanText(m['number']);
    final title = _cleanText(m['title']);
    final id = _safeInt(m['id']);
    out.add(
      _CreatorWork(
        id < 0 ? 0 : id,
        m['canonical_key'] is String
            ? (m['canonical_key'] as String).trim()
            : '',
        numStr,
        title.isNotEmpty ? title : (numStr.isNotEmpty ? numStr : '未命名作品'),
      ),
    );
  }
  return out;
}

List<_DiscoverCreator> _parseDiscover(
  AveraApiClient api,
  Map<String, dynamic> obj,
) {
  final raw = obj['items'];
  if (raw is! List) return const [];
  final out = <_DiscoverCreator>[];
  for (var i = 0; i < raw.length; i++) {
    final e = raw[i];
    if (e is! Map) continue;
    final m = Map<String, dynamic>.from(e);
    if (_safeInt(m['owned_count']) > 0) continue;
    final cname = _cleanText(m['canonical_name']);
    final dname = _cleanText(m['display_name']);
    final name = dname.isNotEmpty ? dname : cname;
    if (name.isEmpty) continue;
    out.add(
      _DiscoverCreator(
        cname.isNotEmpty ? cname : name,
        cname.isNotEmpty ? cname : name,
        name,
        _cleanText(m['platform']),
        _collectPreviews(api, m['preview_images'], null, m['avatar_url']),
        _strList(m['aliases'], clean: true),
        _strList(m['handles'], clean: true),
        _cleanText(m['kind']),
        m['subscribed'] == true,
        _cleanText(m['trend_badge']),
        _cleanText(m['bio']),
      ),
    );
  }
  return out;
}

List<_SniffItem> _parseSniff(Map<String, dynamic> obj) {
  final raw = obj['items'];
  if (raw is! List) return const [];
  final out = <_SniffItem>[];
  for (final e in raw) {
    if (e is! Map) continue;
    final m = Map<String, dynamic>.from(e);
    final title = _cleanText(m['title']);
    final label = _cleanText(m['label']);
    out.add(
      _SniffItem(
        m['uri'] is String ? (m['uri'] as String).trim() : '',
        title.isNotEmpty ? title : (label.isNotEmpty ? label : '未命名资源'),
        label,
        _cleanText(m['size_text']),
        _cleanText(m['source']),
      ),
    );
  }
  return out;
}

String _safeError(Object err, String fallback) {
  if (err is ApiException) {
    final c = err.statusCode;
    if (c == 401) return '登录状态已失效，请重新登录后再试。';
    if (c == 403) return '当前账号暂无该操作权限。';
    if (c == 404) return '当前服务端暂未开启该接口。';
    if (c == 408 || c == 504) return '请求超时，请稍后重试。';
    if (c == 429) return '操作过于频繁，请稍后再试。';
    if (c >= 500) return '服务暂时繁忙，请稍后重试。';
  }
  return fallback;
}

class _CreatorCollageStage extends StatefulWidget {
  const _CreatorCollageStage({
    required this.urls,
    required this.title,
    required this.subline,
    required this.badge,
    required this.subBadge,
  });
  final List<String> urls;
  final String title, subline, badge, subBadge;

  @override
  State<_CreatorCollageStage> createState() => _CreatorCollageStageState();
}

class _CreatorCollageStageState extends State<_CreatorCollageStage> {
  final Set<String> _failed = <String>{};

  @override
  void didUpdateWidget(covariant _CreatorCollageStage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.urls.join('\n') != widget.urls.join('\n')) _failed.clear();
  }

  void _markFailed(String url) {
    if (!mounted || url.isEmpty || _failed.contains(url)) return;
    setState(() => _failed.add(url));
  }

  Widget _tile(String url) => Image.network(
    url,
    key: ValueKey<String>(url),
    fit: BoxFit.cover,
    width: double.infinity,
    height: double.infinity,
    gaplessPlayback: true,
    errorBuilder: (_, __, ___) {
      WidgetsBinding.instance.addPostFrameCallback((_) => _markFailed(url));
      return const SizedBox.shrink();
    },
  );

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final vis =
        widget.urls
            .where((u) => u.isNotEmpty && !_failed.contains(u))
            .take(3)
            .toList();
    final initial =
        widget.title.trim().isNotEmpty
            ? widget.title.trim().substring(0, 1).toUpperCase()
            : '?';
    Widget stage;
    if (vis.length >= 3) {
      stage = Row(
        children: [
          Expanded(flex: 7, child: ClipRect(child: _tile(vis[0]))),
          const SizedBox(width: 2),
          Expanded(
            flex: 5,
            child: Column(
              children: [
                Expanded(child: ClipRect(child: _tile(vis[1]))),
                const SizedBox(height: 2),
                Expanded(child: ClipRect(child: _tile(vis[2]))),
              ],
            ),
          ),
        ],
      );
    } else if (vis.length == 2) {
      stage = Row(
        children: [
          Expanded(child: ClipRect(child: _tile(vis[0]))),
          const SizedBox(width: 2),
          Expanded(child: ClipRect(child: _tile(vis[1]))),
        ],
      );
    } else if (vis.length == 1) {
      stage = _tile(vis[0]);
    } else {
      stage = Container(
        padding: const EdgeInsets.only(bottom: 26),
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [pal.accent.withValues(alpha: 0.18), pal.cardHi, pal.card],
          ),
        ),
        alignment: Alignment.center,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              initial,
              style: TextStyle(
                fontSize: 26,
                fontWeight: FontWeight.w700,
                color: pal.ink,
              ),
            ),
            const SizedBox(height: 4),
            const Text(
              '暂无预览',
              style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
            ),
          ],
        ),
      );
    }
    return AspectRatio(
      aspectRatio: 16 / 10,
      child: ColoredBox(
        color: pal.cardHi,
        child: Stack(
          fit: StackFit.expand,
          children: [
            stage,
            IgnorePointer(
              child: DecoratedBox(
                decoration: BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topCenter,
                    end: Alignment.bottomCenter,
                    stops: const [0.32, 0.70, 1.0],
                    colors: [
                      AveraTokens.bgRoot.withValues(alpha: 0.0),
                      AveraTokens.bgRoot.withValues(alpha: 0.52),
                      AveraTokens.bgRoot.withValues(alpha: 0.90),
                    ],
                  ),
                ),
              ),
            ),
            if (widget.badge.isNotEmpty || widget.subBadge.isNotEmpty)
              Positioned(
                left: 10,
                top: 10,
                right: 10,
                child: IgnorePointer(
                  child: Wrap(
                    spacing: 6,
                    runSpacing: 4,
                    children: [
                      if (widget.badge.isNotEmpty)
                        Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 3,
                          ),
                          decoration: BoxDecoration(
                            color: AveraTokens.bgRoot.withValues(alpha: 0.72),
                            borderRadius: BorderRadius.circular(
                              AveraTokens.rPill,
                            ),
                            border: Border.all(
                              color: AveraTokens.stroke,
                              width: 0.6,
                            ),
                          ),
                          child: Text(
                            widget.badge,
                            style: const TextStyle(
                              fontSize: 10.5,
                              fontWeight: FontWeight.w500,
                              color: AveraTokens.textPrimary,
                            ),
                          ),
                        ),
                      if (widget.subBadge.isNotEmpty)
                        Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 3,
                          ),
                          decoration: BoxDecoration(
                            color: pal.accent.withValues(alpha: 0.24),
                            borderRadius: BorderRadius.circular(
                              AveraTokens.rPill,
                            ),
                            border: Border.all(
                              color: pal.ink.withValues(alpha: 0.45),
                              width: 0.6,
                            ),
                          ),
                          child: Text(
                            widget.subBadge,
                            style: TextStyle(
                              fontSize: 10.5,
                              fontWeight: FontWeight.w500,
                              color: pal.ink,
                            ),
                          ),
                        ),
                    ],
                  ),
                ),
              ),
            Positioned(
              left: 12,
              right: 12,
              bottom: 10,
              child: IgnorePointer(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      widget.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w700,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                    if (widget.subline.isNotEmpty)
                      Text(
                        widget.subline,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 11,
                          color: AveraTokens.textDim,
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class CreatorsPage extends StatefulWidget {
  const CreatorsPage({super.key});
  @override
  State<CreatorsPage> createState() => _CreatorsPageState();
}

class _CreatorsPageState extends State<CreatorsPage> {
  String _activeTab = 'library',
      _libError = '',
      _worksError = '',
      _discError = '',
      _expandedDiscKey = '',
      _busyKey = '',
      _feedbackText = '';
  String _sniffTitle = '',
      _sniffError = '',
      _sniffNote = '',
      _loadedScopeKey = '';
  bool _isAdmin = false,
      _libLoading = false,
      _libLoaded = false,
      _worksLoading = false,
      _discLoading = false,
      _discLoaded = false,
      _sniffOpen = false,
      _sniffLoading = false;
  int _expandedLibId = -1,
      _epoch = 0,
      _tabEpoch = 0,
      _libSeq = 0,
      _discSeq = 0,
      _worksSeq = 0,
      _sniffSeq = 0,
      _adminSeq = 0;
  List<_LibCreator> _libItems = const [];
  List<_CreatorWork> _worksList = const [];
  List<_DiscoverCreator> _discItems = const [];
  List<_SniffItem> _sniffItems = const [];
  final Set<int> _subscribedIds = <int>{};
  final Set<String> _subscribedDiscKeys = <String>{},
      _clueBusyUris = <String>{},
      _clueDoneUris = <String>{};

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';
  bool _reqAlive(int e, String scope) {
    if (!mounted || e != _epoch) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && _scopeKey(app) == scope;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _bootSession();
        });
      }
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _resetState();
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _bootSession();
        });
      }
    }
  }

  @override
  void dispose() {
    _epoch++;
    super.dispose();
  }

  int _libTotal = 0, _discTotal = 0, _libOffset = 0, _discOffset = 0;
  void _resetState() {
    _libTotal = _discTotal = _libOffset = _discOffset = 0;
    _epoch++;
    _tabEpoch++;
    _isAdmin = false;
    _libItems = const [];
    _libLoading = false;
    _libError = '';
    _libLoaded = false;
    _subscribedIds.clear();
    _expandedLibId = -1;
    _worksList = const [];
    _worksLoading = false;
    _worksError = '';
    _discItems = const [];
    _subscribedDiscKeys.clear();
    _discLoading = false;
    _discError = '';
    _discLoaded = false;
    _expandedDiscKey = '';
    _busyKey = '';
    _feedbackText = '';
    _closeSniff(notify: false);
  }

  void _bootSession() {
    _confirmAdmin();
    _loadTab(_activeTab);
  }

  void _switchTab(String next) {
    if (_activeTab == next) return;
    setState(() {
      _activeTab = next;
      _tabEpoch++;
      _feedbackText = '';
      _libLoading = false;
      _discLoading = false;
      _worksLoading = false;
      _closeSniff(notify: false);
    });
    if ((next == 'library' && !_libLoaded) ||
        (next == 'discover' && !_discLoaded)) {
      _loadTab(next);
    }
  }

  void _closeSniff({bool notify = true}) {
    _sniffSeq++;
    void clear() {
      _sniffOpen = false;
      _sniffTitle = '';
      _sniffLoading = false;
      _sniffError = '';
      _sniffNote = '';
      _sniffItems = const [];
      _clueBusyUris.clear();
      _clueDoneUris.clear();
    }

    if (notify && mounted) {
      setState(clear);
    } else {
      clear();
    }
  }

  Future<void> _confirmAdmin() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final e = _epoch, scope = _scopeKey(app), seq = ++_adminSeq;
    try {
      final res = await app.api.getJson('/api/v1/auth/me');
      if (!_reqAlive(e, scope) || seq != _adminSeq) return;
      final role = '${res['role'] ?? ''}'.trim().toLowerCase();
      setState(() => _isAdmin = role == 'admin');
      if (_isAdmin) _loadSubscriptions();
    } catch (_) {
      if (_reqAlive(e, scope) && seq == _adminSeq) {
        setState(() => _isAdmin = false);
      }
    }
  }

  Future<void> _loadSubscriptions() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !_isAdmin) return;
    final e = _epoch, scope = _scopeKey(app);
    try {
      final res = await app.api.getJson('/api/v1/creators/subscriptions');
      if (!_reqAlive(e, scope) || !_isAdmin) return;
      final raw = res['creator_ids'];
      final ids = <int>{};
      if (raw is List) {
        for (final v in raw) {
          final n = _safeInt(v);
          if (n > 0) ids.add(n);
        }
      }
      setState(() {
        _subscribedIds
          ..clear()
          ..addAll(ids);
      });
    } catch (_) {}
  }

  Future<void> _loadTab(String tab, {bool append = false}) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final e = _epoch,
        t = _tabEpoch,
        scope = _scopeKey(app),
        isLib = tab == 'library';
    final seq = isLib ? ++_libSeq : ++_discSeq;
    final offset = append ? (isLib ? _libOffset : _discOffset) : 0;
    setState(() {
      if (isLib) {
        _libLoading = true;
        _libError = '';
      } else {
        _discLoading = true;
        _discError = '';
      }
    });
    try {
      final res =
          isLib
              ? await app.api.getJson(
                '/api/v1/creators',
                query: {'limit': '48', 'offset': '$offset'},
              )
              : await app.api.getJson(
                '/api/v1/creators/discover',
                query: {'scope': 'unowned', 'limit': '36', 'offset': '$offset'},
              );
      if (!_reqAlive(e, scope) ||
          t != _tabEpoch ||
          seq != (isLib ? _libSeq : _discSeq)) {
        return;
      }
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      final count = res['items'] is List ? (res['items'] as List).length : 0;
      final consumed = offset + count;
      final declared = _safeInt(res['total']);
      final total = count == 0 || declared < consumed ? consumed : declared;
      setState(() {
        _feedbackText = '';
        if (isLib) {
          final items = _parseLib(curApp.api, res);
          final listed = _libItems.map((item) => item.id).toSet();
          _libItems =
              append
                  ? [
                    ..._libItems,
                    ...items.where((item) => !listed.contains(item.id)),
                  ]
                  : items;
          _libTotal = total;
          _libOffset = consumed;
          _libLoaded = true;
          _libLoading = false;
        } else {
          final items = _parseDiscover(curApp.api, res);
          final listed = _discItems.map((item) => item.key).toSet();
          _discItems =
              append
                  ? [
                    ..._discItems,
                    ...items.where((item) => !listed.contains(item.key)),
                  ]
                  : items;
          if (!append) _subscribedDiscKeys.clear();
          _subscribedDiscKeys.addAll(
            items.where((it) => it.subscribed).map((it) => it.key),
          );
          _discTotal = total;
          _discOffset = consumed;
          _discLoaded = true;
          _discLoading = false;
        }
      });
    } catch (err) {
      if (!_reqAlive(e, scope) ||
          t != _tabEpoch ||
          seq != (isLib ? _libSeq : _discSeq)) {
        return;
      }
      final msg = _safeError(
        err,
        isLib ? '片库创作者加载失败，请稍后重试。' : '站外热榜加载失败，请稍后重试。',
      );
      setState(() {
        if (isLib) {
          _libError = msg;
          _libLoading = false;
          if (_libItems.isNotEmpty) _feedbackText = msg;
        } else {
          _discError = msg;
          _discLoading = false;
          if (_discItems.isNotEmpty) _feedbackText = msg;
        }
      });
    }
  }

  Future<void> _toggleLibExpand(_LibCreator item) async {
    if (_expandedLibId == item.id) {
      _worksSeq++;
      setState(() {
        _expandedLibId = -1;
        _worksList = const [];
        _worksError = '';
        _worksLoading = false;
      });
      return;
    }
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final e = _epoch, t = _tabEpoch, scope = _scopeKey(app), seq = ++_worksSeq;
    setState(() {
      _expandedLibId = item.id;
      _worksList = const [];
      _worksError = '';
      _worksLoading = true;
    });
    try {
      final res = await app.api.getJson('/api/v1/creators/${item.id}');
      if (!_reqAlive(e, scope) || t != _tabEpoch || seq != _worksSeq) return;
      setState(() {
        _worksList = _parseWorks(res);
        _worksLoading = false;
      });
    } catch (err) {
      if (!_reqAlive(e, scope) || t != _tabEpoch || seq != _worksSeq) return;
      setState(() {
        _worksError = _safeError(err, '作品列表加载失败，请稍后重试。');
        _worksLoading = false;
      });
    }
  }

  void _openWork(_CreatorWork work) {
    final ck =
        work.canonicalKey.isNotEmpty
            ? work.canonicalKey
            : (work.id > 0 ? '${work.id}' : work.number);
    if (ck.isEmpty) return;
    Navigator.of(
      context,
    ).push(MaterialPageRoute(builder: (_) => DetailPage(canonicalKey: ck)));
  }

  bool _isLibSub(int id) => _isAdmin && _subscribedIds.contains(id);
  bool _isDiscSub(String key) => _isAdmin && _subscribedDiscKeys.contains(key);

  Future<void> _postSub(
    String key,
    String path,
    Map<String, dynamic> body,
    bool nextSub,
    String label,
    ValueChanged<bool> onApply,
  ) async {
    final app = AveraAppScope.of(context);
    if (!_isAdmin || !app.isLoggedIn || _busyKey.isNotEmpty) return;
    final e = _epoch, scope = _scopeKey(app);
    setState(() => _busyKey = key);
    try {
      final res = await app.api.postJson(path, body: body);
      if (!_reqAlive(e, scope)) return;
      final okSub =
          res.containsKey('subscribed') ? res['subscribed'] == true : nextSub;
      setState(() {
        onApply(okSub);
        _feedbackText = okSub ? '已追更「$label」' : '已取消追更「$label」';
        if (_busyKey == key) _busyKey = '';
      });
    } catch (err) {
      if (!_reqAlive(e, scope)) return;
      setState(() {
        _feedbackText = _safeError(err, '追更操作失败，请稍后重试。');
        if (_busyKey == key) _busyKey = '';
      });
    }
  }

  Future<void> _runSniff(
    String title,
    String path,
    Map<String, dynamic> body,
  ) async {
    final app = AveraAppScope.of(context);
    if (!_isAdmin || !app.isLoggedIn) return;
    final e = _epoch, t = _tabEpoch, scope = _scopeKey(app), seq = ++_sniffSeq;
    setState(() {
      _sniffOpen = true;
      _sniffTitle = title;
      _sniffLoading = true;
      _sniffError = '';
      _sniffNote = '';
      _sniffItems = const [];
      _clueBusyUris.clear();
      _clueDoneUris.clear();
    });
    try {
      final res = await app.api.postJson(
        path,
        body: body,
        timeout: const Duration(seconds: 45),
      );
      if (!_reqAlive(e, scope) || t != _tabEpoch || seq != _sniffSeq) return;
      setState(() {
        _sniffItems = _parseSniff(res);
        _sniffNote = _cleanText(res['note'] ?? res['message']);
        _sniffLoading = false;
      });
    } catch (err) {
      if (!_reqAlive(e, scope) || t != _tabEpoch || seq != _sniffSeq) return;
      setState(() {
        _sniffError = _safeError(err, '嗅探请求失败，请稍后重试。');
        _sniffLoading = false;
      });
    }
  }

  Future<void> _keepClue(_SniffItem item) async {
    final app = AveraAppScope.of(context);
    if (!_isAdmin ||
        !app.isLoggedIn ||
        item.uri.isEmpty ||
        _clueBusyUris.contains(item.uri) ||
        _clueDoneUris.contains(item.uri)) {
      return;
    }
    final e = _epoch, scope = _scopeKey(app), seq = _sniffSeq;
    setState(() => _clueBusyUris.add(item.uri));
    try {
      final res = await app.api.postJson(
        '/api/v1/pool/clues',
        body: {'title': item.title, 'uri': item.uri},
      );
      if (!_reqAlive(e, scope) || seq != _sniffSeq) return;
      final msg = _cleanText(res['message']);
      setState(() {
        _clueBusyUris.remove(item.uri);
        _clueDoneUris.add(item.uri);
        _feedbackText = msg.isNotEmpty ? msg : '已保留线索';
      });
    } catch (err) {
      if (!_reqAlive(e, scope) || seq != _sniffSeq) return;
      setState(() {
        _clueBusyUris.remove(item.uri);
        _feedbackText = _safeError(err, '保留线索失败，请稍后重试。');
      });
    }
  }

  String _subtitleText() =>
      _activeTab == 'library'
          ? (_libLoaded ? '片库 $_libTotal 位' : '片库创作者与作品')
          : (_discLoaded ? '站外热榜 · 未收录 $_discTotal 位' : '站外热榜与未收录发现');

  String _discSubline(_DiscoverCreator item) {
    if (item.platform.isNotEmpty && item.handles.isNotEmpty) {
      return '${item.platform} · ${item.handles.first}';
    }
    return item.platform.isNotEmpty
        ? item.platform
        : (item.handles.isNotEmpty ? item.handles.first : '站外未收录');
  }

  Widget _pillBtn(
    String label,
    AveraPalette pal, {
    bool active = false,
    bool busy = false,
    required VoidCallback onTap,
  }) => Opacity(
    opacity: busy ? 0.5 : 1.0,
    child: GestureDetector(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: active ? pal.accent.withValues(alpha: 0.20) : pal.cardHi,
          borderRadius: BorderRadius.circular(AveraTokens.rPill),
          border: Border.all(
            color:
                active ? pal.ink.withValues(alpha: 0.48) : AveraTokens.stroke,
            width: 0.75,
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 11.5,
            color: active ? pal.ink : AveraTokens.textPrimary,
          ),
        ),
      ),
    ),
  );

  Widget _more(String tab, bool busy) => TextButton(
    onPressed: busy ? null : () => _loadTab(tab, append: true),
    child: Text(busy ? '加载中…' : '加载更多'),
  );

  Widget _cardShell(
    AveraPalette pal, {
    required _CreatorCollageStage stage,
    required VoidCallback onToggle,
    required String toggleLabel,
    required bool subbed,
    required bool subBusy,
    required VoidCallback onSniff,
    required VoidCallback onSub,
    Widget? expandedBody,
  }) => Container(
    decoration: BoxDecoration(
      color: pal.card,
      borderRadius: BorderRadius.circular(AveraTokens.rCard),
      border: Border.all(color: AveraTokens.stroke, width: 0.75),
    ),
    clipBehavior: Clip.antiAlias,
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        GestureDetector(onTap: onToggle, child: stage),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          child: Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 8,
            runSpacing: 8,
            children: [
              GestureDetector(
                onTap: onToggle,
                child: Text(
                  toggleLabel,
                  style: TextStyle(fontSize: 12, color: pal.ink),
                ),
              ),
              if (_isAdmin)
                Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    _pillBtn('嗅探', pal, onTap: onSniff),
                    const SizedBox(width: 8),
                    _pillBtn(
                      subbed ? '已追更' : '追更',
                      pal,
                      active: subbed,
                      busy: subBusy,
                      onTap: onSub,
                    ),
                  ],
                ),
            ],
          ),
        ),
        if (expandedBody != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
            child: expandedBody,
          ),
      ],
    ),
  );

  Widget _buildLibCard(AveraPalette pal, Color danger, _LibCreator item) {
    final expanded = _expandedLibId == item.id, subbed = _isLibSub(item.id);
    return _cardShell(
      pal,
      stage: _CreatorCollageStage(
        urls: item.previews,
        title: item.name,
        subline: item.platform,
        badge: '${item.itemCount} 部',
        subBadge: subbed ? '追更中' : '',
      ),
      onToggle: () => _toggleLibExpand(item),
      toggleLabel: expanded ? '收起作品 ▴' : '查看作品 ▾',
      subbed: subbed,
      subBusy: _busyKey == 'ls-${item.id}',
      onSniff:
          () => _runSniff(
            item.name,
            '/api/v1/creators/${item.id}/sniff',
            const {'limit': 20},
          ),
      onSub: () {
        final next = !subbed;
        _postSub(
          'ls-${item.id}',
          '/api/v1/creators/${item.id}/subscribe',
          {'subscribed': next},
          next,
          item.name,
          (ok) {
            if (ok) {
              _subscribedIds.add(item.id);
            } else {
              _subscribedIds.remove(item.id);
            }
          },
        );
      },
      expandedBody:
          !expanded
              ? null
              : Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Divider(
                    color: AveraTokens.stroke,
                    height: 12,
                    thickness: 0.5,
                  ),
                  Text(
                    '${item.name} · 片库作品',
                    style: const TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w500,
                      color: AveraTokens.textDim,
                    ),
                  ),
                  const SizedBox(height: 8),
                  if (_worksLoading)
                    const Text(
                      '正在加载作品…',
                      style: TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textFaint,
                      ),
                    )
                  else if (_worksError.isNotEmpty)
                    Text(
                      _worksError,
                      style: TextStyle(fontSize: 12, color: danger),
                    )
                  else if (_worksList.isEmpty)
                    const Text(
                      '名下暂无可见作品',
                      style: TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textFaint,
                      ),
                    )
                  else
                    for (final w in _worksList)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 6),
                        child: GestureDetector(
                          onTap: () => _openWork(w),
                          child: Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 10,
                              vertical: 8,
                            ),
                            decoration: BoxDecoration(
                              color: pal.cardHi,
                              borderRadius: BorderRadius.circular(
                                AveraTokens.rImg,
                              ),
                              border: Border.all(
                                color: AveraTokens.stroke,
                                width: 0.5,
                              ),
                            ),
                            child: Row(
                              children: [
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment:
                                        CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        w.title,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(
                                          fontSize: 12.5,
                                          color: AveraTokens.textPrimary,
                                        ),
                                      ),
                                      if (w.number.isNotEmpty &&
                                          w.number != w.title)
                                        Text(
                                          w.number,
                                          style: const TextStyle(
                                            fontSize: 10.5,
                                            color: AveraTokens.textFaint,
                                          ),
                                        ),
                                    ],
                                  ),
                                ),
                                const Text(
                                  '›',
                                  style: TextStyle(
                                    fontSize: 16,
                                    color: AveraTokens.textDim,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ),
                ],
              ),
    );
  }

  Widget _buildDiscCard(AveraPalette pal, _DiscoverCreator item) {
    final expanded = _expandedDiscKey == item.key,
        subbed = _isDiscSub(item.key);
    return _cardShell(
      pal,
      stage: _CreatorCollageStage(
        urls: item.previews,
        title: item.displayName,
        subline: _discSubline(item),
        badge: item.trendBadge.isNotEmpty ? item.trendBadge : '站外热榜',
        subBadge: subbed ? '已追更' : '未收录',
      ),
      onToggle:
          () => setState(() => _expandedDiscKey = expanded ? '' : item.key),
      toggleLabel: expanded ? '收起信息 ▴' : '站外详情 ▾',
      subbed: subbed,
      subBusy: _busyKey == 'ds-${item.key}',
      onSniff:
          () => _runSniff(item.displayName, '/api/v1/creators/discover/sniff', {
            'name': item.canonicalName,
            'limit': 20,
          }),
      onSub: () {
        final next = !subbed;
        _postSub(
          'ds-${item.key}',
          '/api/v1/creators/discover/subscribe',
          {
            'canonical_name': item.canonicalName,
            'display_name': item.displayName,
            'kind': item.kind,
            'platform': item.platform,
            'subscribed': next,
          },
          next,
          item.displayName,
          (ok) {
            if (ok) {
              _subscribedDiscKeys.add(item.key);
            } else {
              _subscribedDiscKeys.remove(item.key);
            }
          },
        );
      },
      expandedBody:
          !expanded
              ? null
              : Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Divider(
                    color: AveraTokens.stroke,
                    height: 12,
                    thickness: 0.5,
                  ),
                  const Text(
                    '站外热榜档案 · 尚未收录至片库',
                    style: TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w500,
                      color: AveraTokens.gold,
                    ),
                  ),
                  const SizedBox(height: 6),
                  if (item.canonicalName != item.displayName)
                    Text(
                      '规范名：${item.canonicalName}',
                      style: const TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  if (item.platform.isNotEmpty || item.kind.isNotEmpty)
                    Text(
                      '平台/分类：${item.platform.isNotEmpty ? item.platform : '—'} · ${item.kind.isNotEmpty ? item.kind : '—'}',
                      style: const TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  if (item.aliases.isNotEmpty)
                    Text(
                      '别名：${item.aliases.join(' / ')}',
                      style: const TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  if (item.handles.isNotEmpty)
                    Text(
                      '账号：${item.handles.join(' · ')}',
                      style: const TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  if (item.bio.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(top: 4),
                      child: Text(
                        item.bio,
                        style: const TextStyle(
                          fontSize: 12,
                          color: AveraTokens.textFaint,
                          height: 1.45,
                        ),
                      ),
                    ),
                ],
              ),
    );
  }

  Widget _buildSniffOverlay(AveraPalette pal, Color danger) => Positioned.fill(
    child: ColoredBox(
      color: AveraTokens.bgRoot.withValues(alpha: 0.78),
      child: Center(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: AveraTokens.pagePad),
          child: Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(AveraTokens.rCard),
              border: Border.all(color: AveraTokens.stroke, width: 0.75),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        '资源嗅探 · $_sniffTitle',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w700,
                          color: AveraTokens.textPrimary,
                        ),
                      ),
                    ),
                    _pillBtn('关闭', pal, onTap: _closeSniff),
                  ],
                ),
                const SizedBox(height: 10),
                if (_sniffLoading)
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 18),
                    child: Center(
                      child: Text(
                        '正在跨源嗅探资源…',
                        style: TextStyle(
                          fontSize: 12.5,
                          color: AveraTokens.textDim,
                        ),
                      ),
                    ),
                  )
                else if (_sniffError.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 8),
                    child: Text(
                      _sniffError,
                      style: TextStyle(fontSize: 12.5, color: danger),
                    ),
                  )
                else if (_sniffItems.isEmpty)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 14),
                    child: Text(
                      _sniffNote.isNotEmpty ? _sniffNote : '暂未嗅探到可用资源线索',
                      style: const TextStyle(
                        fontSize: 12.5,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  )
                else
                  ConstrainedBox(
                    constraints: const BoxConstraints(maxHeight: 360),
                    child: ListView.separated(
                      shrinkWrap: true,
                      itemCount: _sniffItems.length,
                      separatorBuilder: (_, __) => const SizedBox(height: 8),
                      itemBuilder: (_, idx) {
                        final si = _sniffItems[idx],
                            done = _clueDoneUris.contains(si.uri),
                            busy = _clueBusyUris.contains(si.uri);
                        return Container(
                          padding: const EdgeInsets.all(10),
                          decoration: BoxDecoration(
                            color: pal.cardHi,
                            borderRadius: BorderRadius.circular(
                              AveraTokens.rImg,
                            ),
                            border: Border.all(
                              color: AveraTokens.stroke,
                              width: 0.5,
                            ),
                          ),
                          child: Row(
                            children: [
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      si.title,
                                      maxLines: 2,
                                      overflow: TextOverflow.ellipsis,
                                      style: const TextStyle(
                                        fontSize: 12.5,
                                        color: AveraTokens.textPrimary,
                                      ),
                                    ),
                                    const SizedBox(height: 3),
                                    Text(
                                      '${si.source.isNotEmpty ? si.source : '公开源'}${si.sizeText.isNotEmpty ? ' · ${si.sizeText}' : ''}',
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: const TextStyle(
                                        fontSize: 11,
                                        color: AveraTokens.textFaint,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                              if (si.uri.isNotEmpty) ...[
                                const SizedBox(width: 8),
                                _pillBtn(
                                  done ? '已留存' : (busy ? '保存中…' : '留存线索'),
                                  pal,
                                  active: !done,
                                  busy: busy,
                                  onTap: () => _keepClue(si),
                                ),
                              ],
                            ],
                          ),
                        );
                      },
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    ),
  );

  Widget _tabPill(String label, String tab, AveraPalette pal) {
    final active = _activeTab == tab;
    return GestureDetector(
      onTap: () => _switchTab(tab),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 7),
        decoration: BoxDecoration(
          color: active ? pal.accent.withValues(alpha: 0.22) : pal.card,
          borderRadius: BorderRadius.circular(AveraTokens.rPill),
          border: Border.all(
            color:
                active ? pal.ink.withValues(alpha: 0.48) : AveraTokens.stroke,
            width: 0.75,
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 13,
            fontWeight: active ? FontWeight.w700 : FontWeight.w500,
            color: active ? pal.ink : AveraTokens.textDim,
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context),
        pal = AveraThemeScope.of(context).palette,
        danger = Theme.of(context).colorScheme.error;
    Widget body;
    if (!app.isLoggedIn) {
      body = const AveraEmptyState(
        icon: Icons.lock_outline_rounded,
        title: '请先登录账号',
        subtitle: '登录或切换有效账号后将自动读取创作者列表。',
      );
    } else if (_activeTab == 'library') {
      if (_libLoading && _libItems.isEmpty) {
        body = const Center(
          child: Text(
            '正在加载片库创作者…',
            style: TextStyle(fontSize: 13, color: AveraTokens.textDim),
          ),
        );
      } else if (_libError.isNotEmpty && _libItems.isEmpty) {
        body = AveraEmptyState(
          icon: Icons.cloud_off_rounded,
          title: '加载失败',
          subtitle: _libError,
          actionLabel: '重试',
          onAction: () => _loadTab('library'),
        );
      } else if (_libItems.isEmpty) {
        body = const AveraEmptyState(
          icon: Icons.person_search_rounded,
          title: '片库暂无创作者',
          subtitle: '可切换至「站外热榜」发现未收录创作者。',
        );
      } else {
        body = ListView.separated(
          padding: const EdgeInsets.fromLTRB(
            AveraTokens.pagePad,
            2,
            AveraTokens.pagePad,
            AveraTokens.bottomSafe,
          ),
          itemCount: _libItems.length + (_libOffset < _libTotal ? 1 : 0),
          separatorBuilder: (_, __) => const SizedBox(height: 12),
          itemBuilder:
              (_, idx) =>
                  idx == _libItems.length
                      ? _more('library', _libLoading)
                      : _buildLibCard(pal, danger, _libItems[idx]),
        );
      }
    } else {
      if (_discLoading && _discItems.isEmpty) {
        body = const Center(
          child: Text(
            '正在加载站外热榜…',
            style: TextStyle(fontSize: 13, color: AveraTokens.textDim),
          ),
        );
      } else if (_discError.isNotEmpty && _discItems.isEmpty) {
        body = AveraEmptyState(
          icon: Icons.cloud_off_rounded,
          title: '加载失败',
          subtitle: _discError,
          actionLabel: '重试',
          onAction: () => _loadTab('discover'),
        );
      } else if (_discItems.isEmpty) {
        body = const AveraEmptyState(
          icon: Icons.explore_outlined,
          title: '暂无站外未收录推荐',
          subtitle: '请稍后刷新查看最新站外热榜。',
        );
      } else {
        body = ListView.separated(
          padding: const EdgeInsets.fromLTRB(
            AveraTokens.pagePad,
            2,
            AveraTokens.pagePad,
            AveraTokens.bottomSafe,
          ),
          itemCount: _discItems.length + (_discOffset < _discTotal ? 1 : 0),
          separatorBuilder: (_, __) => const SizedBox(height: 12),
          itemBuilder:
              (_, idx) =>
                  idx == _discItems.length
                      ? _more('discover', _discLoading)
                      : _buildDiscCard(pal, _discItems[idx]),
        );
      }
    }

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: Stack(
        children: [
          Column(
            children: [
              NavHeader(title: '创作者', subtitle: _subtitleText()),
              Padding(
                padding: const EdgeInsets.fromLTRB(
                  AveraTokens.pagePad,
                  0,
                  AveraTokens.pagePad,
                  10,
                ),
                child: Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  alignment: WrapAlignment.spaceBetween,
                  children: [
                    Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        _tabPill('片库', 'library', pal),
                        const SizedBox(width: 8),
                        _tabPill('站外热榜', 'discover', pal),
                      ],
                    ),
                    _pillBtn('刷新', pal, onTap: () => _loadTab(_activeTab)),
                  ],
                ),
              ),
              if (_feedbackText.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.fromLTRB(
                    AveraTokens.pagePad,
                    0,
                    AveraTokens.pagePad,
                    8,
                  ),
                  child: Row(
                    children: [
                      Expanded(
                        child: Text(
                          _feedbackText,
                          style: TextStyle(fontSize: 12, color: pal.ink),
                        ),
                      ),
                      GestureDetector(
                        onTap: () => setState(() => _feedbackText = ''),
                        child: const Text(
                          '✕',
                          style: TextStyle(
                            fontSize: 12,
                            color: AveraTokens.textFaint,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              Expanded(child: body),
            ],
          ),
          if (_sniffOpen && _isAdmin) _buildSniffOverlay(pal, danger),
        ],
      ),
    );
  }
}
