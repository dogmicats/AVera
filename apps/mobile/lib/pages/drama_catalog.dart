part of 'short_drama_page.dart';

typedef _Record = Map<String, dynamic>;

List<_Record> _rows(dynamic values) =>
    values is List ? values.whereType<_Record>().toList() : [];

String _stamp(dynamic raw) {
  final date = raw is String ? DateTime.tryParse(raw)?.toLocal() : null;
  if (date == null) return '';
  String pad(int n) => n.toString().padLeft(2, '0');
  return '${date.month}/${date.day} ${pad(date.hour)}:${pad(date.minute)}';
}

class _DramaCatalog extends StatefulWidget {
  const _DramaCatalog({
    super.key,
    required this.admin,
    required this.following,
    required this.browse,
    required this.own,
  });
  final bool admin, following, browse;
  final Widget own;

  @override
  State<_DramaCatalog> createState() => _DramaCatalogState();
}

class _DramaCatalogState extends State<_DramaCatalog> {
  static const _base = '/api/v1/short-dramas/catalog';
  static const _tabs = ['站外新剧', '我的追更', '黄果榜单', '我的来源'];
  final _filter = TextEditingController();
  final _scroll = ScrollController();
  Timer? _poll;
  late int _tab;
  String _expanded = '', _error = '', _feedback = '', _loadedScopeKey = '';
  int _seq = 0;
  bool _busy = false, _settings = false;
  _Record? _data;
  List<_Record> _items = const [];
  List<_Record> _boards = const [];

  bool get _manage => widget.admin && _data?['can_fetch'] == true;
  bool get _active => _data?['active'] == true;
  bool get _checking => _data?['checking'] == true;

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  @override
  void initState() {
    super.initState();
    _tab = widget.following ? 1 : 0;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load(widget.admin && widget.browse ? '/visit' : '');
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
      _seq++;
      _poll?.cancel();
      _data = null;
      _items = const [];
      _boards = const [];
      _expanded = '';
      _explained = '';
      _error = '';
      _feedback = '';
      _busy = false;
      _settings = false;
      _filter.clear();
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _load();
        });
      }
    }
  }

  @override
  void dispose() {
    _seq++;
    _poll?.cancel();
    _filter.dispose();
    _scroll.dispose();
    super.dispose();
  }

  Future<void> _load([String route = '', _Record payload = const {}]) async {
    if (_busy || !mounted) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final seq = ++_seq;
    final reqScope = _scopeKey(app);
    final session = app.api.sessionKey;
    bool current() {
      if (!mounted || seq != _seq) return false;
      final cur = AveraAppScope.of(context);
      return cur.isLoggedIn &&
          session == cur.api.sessionKey &&
          _scopeKey(cur) == reqScope;
    }

    _poll?.cancel();
    setState(() {
      _error = '';
      _busy = route.isNotEmpty;
      if (_busy) _feedback = '';
    });
    try {
      final data =
          route.isEmpty
              ? await app.api.getJson(_base)
              : await app.api.postJson('$_base$route', body: payload);
      if (!current()) return;
      if (data['boards'] is! List || data['items'] is! List) {
        throw const FormatException();
      }
      setState(() {
        _data = data;
        _items = _rows(data['items']);
        _boards = _rows(data['boards']);
        if (route.isNotEmpty) _feedback = _sanitizeNotice(data['message']);
        _busy = false;
      });
      final waiting = _active && _toSafeInt(data['pending']) > 0;
      final covers = data['covers_pending'] == true;
      if ((_checking || covers || waiting) && _tab != 3) {
        _poll = Timer(
          Duration(
            milliseconds:
                _checking
                    ? 1200
                    : covers
                    ? 3000
                    : 10000,
          ),
          () {
            if (current()) _load();
          },
        );
      }
    } catch (e) {
      if (!current()) return;
      setState(() {
        if (e is ApiException && [401, 403].contains(e.statusCode)) {
          _items = const [];
          _boards = const [];
          _data = null;
          _expanded = '';
        }
        _error = _toSafeError(e, '暂时读不到短剧目录，稍后可重试或查看「我的来源」。');
        _busy = false;
      });
    }
  }

  void _choose(int i) {
    if (_tab == i) return;
    final reload = _tab == 3;
    if (i == 3) _poll?.cancel();
    if (_scroll.hasClients) _scroll.jumpTo(0);
    setState(() {
      _tab = i;
      _expanded = '';
      _feedback = '';
      _settings = false;
      _filter.clear();
    });
    if (reload) _load();
  }

  Widget _button(String label, VoidCallback? action, {bool lit = false}) {
    final pal = AveraThemeScope.of(context).palette;
    return TextButton(
      onPressed: action,
      style: TextButton.styleFrom(
        foregroundColor: lit ? pal.ink : AveraTokens.textPrimary,
        backgroundColor: lit ? pal.soft : pal.card,
        minimumSize: const Size(0, 36),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AveraTokens.rCapsule),
          side: BorderSide(
            color: lit ? pal.ink.withValues(alpha: 0.42) : AveraTokens.stroke,
          ),
        ),
      ),
      child: Text(label, style: const TextStyle(fontSize: 12)),
    );
  }

  Widget _line(
    String value, {
    Color color = AveraTokens.textDim,
    bool strong = false,
  }) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 3),
    child: Text(
      value,
      style: TextStyle(
        color: color,
        height: 1.4,
        fontSize: strong ? 15 : 12,
        fontWeight: strong ? FontWeight.w600 : FontWeight.normal,
      ),
    ),
  );

  String _explained = '';
  bool get _supportsRepair => _data?['supports_repair'] == true;

  List<String> _sameTitleSourceNames(_Record item) {
    final keys = item['same_title'];
    if (keys is! List || keys.isEmpty) return const [];
    final names = <String>[];
    for (final other in _items) {
      if (other['source'] == item['source'] || !keys.contains(other['key'])) {
        continue;
      }
      final name = _sanitizeSingleLine(other['source_name']);
      if (name.isNotEmpty && !names.contains(name)) {
        names.add(name);
      }
    }
    return names;
  }

  Future<void> _siteRules([String? source]) async {
    if (!_manage || _busy) return;
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    await Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder:
            (_) => SiteRulesPage(
              group: '短剧',
              focus: source == null ? '' : 'drama.$source',
            ),
      ),
    );
    if (!mounted) return;
    final cur = AveraAppScope.of(context);
    if (cur.isLoggedIn && _scopeKey(cur) == reqScope) {
      await _load();
    }
  }

  Widget _sourceStatus(_Record b) {
    final warning = _sanitizeNotice(b['warning']);
    final notice = _sanitizeNotice(b['notice']);
    final more = b['retry'] == 'more';
    final checking = b['checking'] == true;
    final issue = _sanitizeNotice(b['issue']);
    final name = _sanitizeSingleLine(b['name']);
    final open = b['source'] == _explained;
    final retry = _active && _manage && (more || b['retry'] == 'board');
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Wrap(
          spacing: 8,
          runSpacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            checking || issue.isEmpty
                ? _line(
                  '$name · ${checking
                      ? "正在核对…"
                      : warning.isNotEmpty
                      ? warning
                      : notice}',
                )
                : Semantics(
                  button: true,
                  expanded: open,
                  child: InkWell(
                    onTap:
                        () => setState(
                          () =>
                              _explained =
                                  open ? '' : _sanitizeSingleLine(b['source']),
                        ),
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(minHeight: 36),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Icon(
                            Icons.circle,
                            size: 6,
                            color: AveraTokens.gold,
                          ),
                          const SizedBox(width: 6),
                          Flexible(
                            child: _line(
                              '$name · $issue',
                              color: AveraTokens.textPrimary,
                            ),
                          ),
                          Icon(
                            open ? Icons.expand_less : Icons.expand_more,
                            color: AveraTokens.textDim,
                            size: 15,
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
            if (retry)
              _button(
                more ? '重试这一页' : '重试此来源',
                _busy || checking
                    ? null
                    : () => _load('/retry', {'source': b['source']}),
              ),
          ],
        ),
        if (issue.isNotEmpty && open && !checking) ...[
          _line(warning),
          if (_manage && _data?['supports_site_rules'] == true)
            _button(
              '修复站点',
              _busy ? null : () => _siteRules(_sanitizeSingleLine(b['source'])),
            ),
        ],
      ],
    );
  }

  Widget _card(_Record it, AveraPalette pal, AveraApiClient api, int index) {
    final apiKey = it['key'];
    final rawKey = apiKey is String ? apiKey.trim() : '';
    final source = _sanitizeSingleLine(it['source']);
    final key = rawKey.isNotEmpty ? rawKey : 'series-$source-$index';
    final title = _sanitizeSingleLine(it['title']);
    final displayTitle = title.isNotEmpty ? title : '未命名剧目';
    final sourceName = _sanitizeSingleLine(it['source_name']);
    final progress = _formatSourceProgress(it);
    final reference = it['reference'] == true;
    final following = it['following'] == true;
    final checking = it['checking'] == true;
    final opened = _expanded == key;
    final warning = _sanitizeNotice(it['warning']);
    final disabled = it['disabled'] == true;
    final notice = _sanitizeNotice(it['notice']);
    final rank = _toSafeInt(it['rank']);
    final posterUrl = _safeDramaPosterUrl(api, it['poster_url']);
    final library = _parseDramaLibrary(it['library']);
    final legacyEpNumbers = _extractEpisodeNumbers(it['episodes']);
    final freshList = _sortedFreshNumbers(it['new_numbers']);
    final freshSet = freshList.toSet();
    final checked = _stamp(it['checked_at']);
    final hasSameTitle =
        it['same_title'] is List && (it['same_title'] as List).isNotEmpty;
    final sameTitleNames =
        opened ? _sameTitleSourceNames(it) : const <String>[];
    final canExpand =
        !reference ||
        library != null ||
        legacyEpNumbers.isNotEmpty ||
        hasSameTitle;

    void toggleExpand() {
      if (!canExpand) return;
      if (_busy && !opened) return;
      setState(() => _expanded = opened ? '' : key);
      if (!opened &&
          !reference &&
          _manage &&
          _active &&
          !checking &&
          !disabled &&
          rawKey.isNotEmpty) {
        _load('/episodes', {'key': apiKey});
      }
    }

    final sourceLine = [
      if (sourceName.isNotEmpty) sourceName,
      if (progress.isNotEmpty) progress,
    ].join(' · ');

    return Container(
      key: ValueKey(key),
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(AveraTokens.gM),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(
          color:
              freshList.isNotEmpty
                  ? pal.ink
                  : opened
                  ? pal.ink.withValues(alpha: 0.45)
                  : AveraTokens.stroke,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: canExpand ? toggleExpand : null,
            child: LayoutBuilder(
              builder: (_, box) {
                final narrow = box.maxWidth < 310;
                final posterW = narrow ? 64.0 : 74.0;
                final posterH = narrow ? 90.0 : 104.0;
                return Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    _DramaPoster(
                      url: posterUrl,
                      title: displayTitle,
                      width: posterW,
                      height: posterH,
                    ),
                    const SizedBox(width: 11),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            displayTitle,
                            maxLines: 3,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 15,
                              fontWeight: FontWeight.w700,
                              height: 1.35,
                              color: AveraTokens.textPrimary,
                            ),
                          ),
                          if (rank > 0 ||
                              sourceLine.isNotEmpty ||
                              disabled) ...[
                            const SizedBox(height: 5),
                            Wrap(
                              spacing: 6,
                              runSpacing: 4,
                              crossAxisAlignment: WrapCrossAlignment.center,
                              children: [
                                if (rank > 0)
                                  _DramaBadge(
                                    label: '#$rank',
                                    fillColor:
                                        rank <= 3
                                            ? AveraTokens.gold.withValues(
                                              alpha: 0.14,
                                            )
                                            : pal.cardHi,
                                    borderColor:
                                        rank <= 3
                                            ? AveraTokens.gold.withValues(
                                              alpha: 0.42,
                                            )
                                            : AveraTokens.stroke,
                                    textColor:
                                        rank <= 3
                                            ? AveraTokens.gold
                                            : AveraTokens.textDim,
                                    bold: rank <= 3,
                                  ),
                                if (sourceLine.isNotEmpty)
                                  Text(
                                    sourceLine,
                                    style: const TextStyle(
                                      fontSize: 12,
                                      height: 1.35,
                                      color: AveraTokens.textDim,
                                    ),
                                  ),
                                if (disabled)
                                  _DramaBadge(
                                    label: '来源已停用',
                                    fillColor: AveraTokens.gold.withValues(
                                      alpha: 0.12,
                                    ),
                                    borderColor: AveraTokens.gold.withValues(
                                      alpha: 0.40,
                                    ),
                                    textColor: AveraTokens.gold,
                                  ),
                              ],
                            ),
                          ],
                          if (warning.isNotEmpty)
                            _line(warning, color: AveraTokens.gold),
                          if (notice.isNotEmpty && warning.isEmpty && !checking)
                            _line(notice, color: AveraTokens.textDim),
                          _DramaStatusSummary(
                            pal: pal,
                            library: library,
                            following: following,
                            freshNumbers: freshList,
                          ),
                        ],
                      ),
                    ),
                  ],
                );
              },
            ),
          ),
          if (canExpand || !reference) ...[
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                if (canExpand)
                  _button(
                    opened
                        ? '收起'
                        : disabled
                        ? '查看记录'
                        : reference
                        ? '查看本地与分集'
                        : '查看分集',
                    _busy && !opened ? null : toggleExpand,
                  ),
                if (!reference)
                  _button(
                    following ? '取消追更' : '追更',
                    _busy || ((!_active || disabled) && !following)
                        ? null
                        : () => _load('/follow', {
                          'key': apiKey,
                          'enabled': !following,
                        }),
                    lit: !following && _active && !disabled,
                  ),
              ],
            ),
          ],
          if (canExpand && opened) ...[
            const Divider(color: AveraTokens.stroke, height: 18),
            _DramaLibraryPanel(
              key: ValueKey('cat-lib-$key'),
              pal: pal,
              library: library,
              legacyEpisodeNumbers: legacyEpNumbers,
              freshNumbers: freshSet,
              checkedAt: checked,
              disabled: disabled,
              checking: checking,
              active: _active,
              manage: _manage,
              following: following,
              reference: reference,
              onOpenVersion: (v) => _openDramaVersion(context, v),
            ),
            if (!reference &&
                (freshList.isNotEmpty ||
                    (_manage && _active && !disabled))) ...[
              const SizedBox(height: 10),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  if (freshList.isNotEmpty) ...[
                    _button(
                      '标记这次已读',
                      _busy || checking
                          ? null
                          : () => _load('/seen', {
                            'key': apiKey,
                            'revision': it['revision'],
                          }),
                      lit: true,
                    ),
                    const Text(
                      '只清除本次提醒，观看记录不变',
                      style: TextStyle(
                        fontSize: 11,
                        color: AveraTokens.textFaint,
                      ),
                    ),
                  ],
                  if (_manage && _active && !disabled)
                    _button(
                      checking ? '核对中' : '重新核对',
                      _busy || checking
                          ? null
                          : _supportsRepair
                          ? () => _load('/repair', {'key': apiKey})
                          : () => _load('/episodes', {
                            'key': apiKey,
                            'refresh': true,
                          }),
                    ),
                ],
              ),
            ],
            if (sameTitleNames.isNotEmpty) ...[
              const SizedBox(height: 8),
              _line('其他来源另有同名条目：${sameTitleNames.join("、")}（各条目独立，不混片）'),
            ],
          ],
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return const SizedBox.shrink();
    final pal = AveraThemeScope.of(context).palette;
    final more = _tab == 0 && _manage && _active && _data?['more'] == true;
    final fresh = _toSafeInt(_data?['unread']);
    final search = _filter.text.trim().toLowerCase();
    final items =
        _items
            .where(
              (it) =>
                  (_tab == 2
                      ? it['reference'] == true
                      : _tab == 1
                      ? it['following'] == true
                      : it['reference'] != true) &&
                  '${it['title']} ${it['source_name']}'.toLowerCase().contains(
                    search,
                  ),
            )
            .toList();
    final boards = _boards.where(
      (b) =>
          (b['reference'] ?? ['charts', 'calendar'].contains(b['source'])) ==
          (_tab == 2),
    );
    final issues =
        boards.where((b) => _sanitizeNotice(b['warning']).isNotEmpty).length;
    final checking = boards.any((b) => b['checking'] == true);
    final loaded = boards.where((b) => _toSafeInt(b['count']) > 0);
    final total = loaded.fold<int>(0, (sum, b) => sum + _toSafeInt(b['count']));
    final details =
        _tab == 2 ||
        (_tab == 0 && (_settings || (_active && loaded.isEmpty && !checking)));
    final status =
        checking
            ? ' · 正在查新…'
            : !_supportsRepair && _active && issues > 0
            ? ' · $issues 个来源暂未更新${_manage ? "，可在站外设置查看" : ""}'
            : '';
    final summary = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (_error.isNotEmpty) ...[
          _line(_error, color: AveraTokens.gold),
          _button('重新读取', _busy ? null : () => _load()),
        ],
        if (_data == null && _error.isEmpty) _line('正在读取短剧目录…'),
        if (_data != null) ...[
          if (_manage)
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                if (_active)
                  _button(
                    '查新',
                    _busy || boards.any((b) => b['checking'] == true)
                        ? null
                        : () => _load('/refresh'),
                  ),
                _button('站外设置', () => setState(() => _settings = !_settings)),
              ],
            ),
          if (!_active || _settings) ...[
            _line(
              '${_active
                  ? ""
                  : _data?["active"] == null
                  ? "还没有查询站外目录。"
                  : "站外更新已暂停，保留上次结果。"}${_manage ? "自动核对公开目录与更新进度，追更后定时查新。开关影响全服，个人追更各自可见。" : "请管理员开启站外更新。"}',
            ),
            if (_manage && _settings && _data?['supports_site_rules'] == true)
              Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: _button('站点规则', _busy ? null : () => _siteRules()),
              ),
            if (_manage)
              _button(
                _active
                    ? '暂停全服站外更新'
                    : _data?['active'] == null
                    ? '查看站外新剧'
                    : '恢复全服站外更新',
                _busy
                    ? null
                    : () {
                      setState(() => _settings = false);
                      _load('/setting', {'enabled': !_active});
                    },
                lit: true,
              ),
          ],
          _line(
            _tab == 2
                ? '黄果仅列推荐与更新进度，排名不代表实时播放量。'
                : _tab == 1
                ? '新集提醒优先显示。标为已读只清除提醒。'
                : '追更后有新集会自动提醒，本地已有片源的分集可直接播放。',
          ),
          if (_tab == 0 && !details && loaded.isNotEmpty)
            _line('${loaded.length} 个来源 · $total 条$status'),
          if (details)
            for (final b in boards) ...[
              _line(
                '${_sanitizeSingleLine(b["name"])} · ${_toSafeInt(b["count"])} 条  ${b["checking"] == true ? "查询中…" : _stamp(b["checked_at"])}',
              ),
              if (!_supportsRepair && _sanitizeNotice(b['warning']).isNotEmpty)
                _line(_sanitizeNotice(b['warning']), color: AveraTokens.gold),
            ],
          if (_supportsRepair && (_tab != 1 || _settings))
            for (final b in boards)
              if (_sanitizeNotice(b['warning']).isNotEmpty ||
                  _sanitizeNotice(b['notice']).isNotEmpty)
                _sourceStatus(b),
          if (_tab == 1 && _toSafeInt(_data?['pending']) > 0)
            _line('还有 ${_data?["pending"]} 部排队等候核对，可稍后回来查看。'),
          if (_feedback.isNotEmpty) _line(_feedback, color: pal.ink),
          if (items.isNotEmpty || search.isNotEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 10),
              child: TextField(
                controller: _filter,
                onChanged: (s) => setState(() {}),
                maxLength: 96,
                decoration: const InputDecoration(
                  isDense: true,
                  hintText: '找剧名、来源',
                  counterText: '',
                  prefixIcon: Icon(Icons.search),
                ),
              ),
            ),
          if (items.isEmpty)
            if (search.isNotEmpty)
              _line('当前列表没有匹配的短剧')
            else if (_tab == 1)
              _button('还没追剧，去挑一部', () => _choose(0))
            else if (_active)
              _line(_checking ? '正在查询公开目录…' : '暂无可显示的剧目，稍后可再查。'),
        ],
      ],
    );
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(
            AveraTokens.gS,
            0,
            AveraTokens.gS,
            6,
          ),
          child: Wrap(
            spacing: 5,
            runSpacing: 6,
            children: [
              for (int i = 0; i < _tabs.length; i++)
                _button(
                  '${_tabs[i]}${i == 1 && fresh > 0 ? " · $fresh 部有新集" : ""}',
                  () => _choose(i),
                  lit: i == _tab,
                ),
            ],
          ),
        ),
        Expanded(
          child:
              _tab == 3
                  ? widget.own
                  : ListView.builder(
                    controller: _scroll,
                    padding: const EdgeInsets.fromLTRB(
                      AveraTokens.pagePad,
                      4,
                      AveraTokens.pagePad,
                      AveraTokens.bottomSafe,
                    ),
                    itemCount: items.length + (more ? 2 : 1),
                    itemBuilder: (ctx, i) {
                      if (i == 0) return summary;
                      if (i <= items.length) {
                        return _card(items[i - 1], pal, app.api, i - 1);
                      }
                      final working = boards.any(
                        (board) => board['checking'] == true,
                      );
                      return Center(
                        child: _button(
                          working ? '正在查询…' : '再找一页较早的剧',
                          _busy || working ? null : () => _load('/more'),
                        ),
                      );
                    },
                  ),
        ),
      ],
    );
  }
}
