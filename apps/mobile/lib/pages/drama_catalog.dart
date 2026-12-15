part of 'short_drama_page.dart';

typedef _Record = Map<String, dynamic>;

List<_Record> _rows(dynamic values) =>
    values is List ? values.whereType<_Record>().toList() : [];

Uri? _detailLink(String source, dynamic url, dynamic approved) {
  final uri = _sourcePage(url);
  if (uri == null ||
      uri.hasPort ||
      uri.scheme != 'https' ||
      uri.hasQuery ||
      uri.hasFragment) {
    return null;
  }
  if (approved != null) {
    if (approved is! String ||
        approved.length > 261 ||
        url is! String ||
        !RegExp(
          r'^https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$',
        ).hasMatch(approved) ||
        RegExp(
          r'\.(?:local|lan|home|internal|localhost|onion|arpa)$',
        ).hasMatch(approved) ||
        !url.startsWith('$approved/') ||
        uri.origin != approved) {
      return null;
    }
    final path = url.substring(approved.length);
    if (!RegExp(r'^/[a-zA-Z0-9._~/-]{1,420}$').hasMatch(path) ||
        path.contains('//') ||
        path.split('/').any((part) => part == '.' || part == '..')) {
      return null;
    }
    return uri;
  }
  if (source == 'ai' &&
      uri.host == 'www.ysttv.com' &&
      RegExp(r'^/duanju/[1-9]\d*-[\w-]+/(?:[1-9]\d*/)?$').hasMatch(uri.path)) {
    return uri;
  }
  const hosts = {
    'recent': 'hongguopian.com',
    'net': 'appnetflav.com',
    'happ': 'apphongguo.com',
  };
  if (uri.host == hosts[source] &&
      RegExp(
        r'^/vod/(?:detail/id/[1-9]\d*|play/id/[1-9]\d*/sid/1/nid/[1-9]\d*)\.html$',
      ).hasMatch(uri.path)) {
    return uri;
  }
  return null;
}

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
    required this.open,
    required this.own,
  });
  final bool admin, following, browse;
  final Future<void> Function(Uri) open;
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
  String _expanded = '', _error = '', _feedback = '';
  int _seq = 0;
  bool _busy = false, _settings = false;
  _Record? _data;
  List<_Record> _items = const [];
  List<_Record> _boards = const [];

  bool get _manage => widget.admin && _data?['can_fetch'] == true;
  bool get _active => _data?['active'] == true;
  bool get _checking => _data?['checking'] == true;

  @override
  void initState() {
    super.initState();
    _tab = widget.following ? 1 : 0;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load(widget.admin && widget.browse ? '/visit' : '');
    });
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
    final session = app.api.sessionKey;
    bool current() =>
        mounted &&
        seq == _seq &&
        app.isLoggedIn &&
        session == app.api.sessionKey;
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
      if ((_checking || waiting) && _tab != 3) {
        _poll = Timer(Duration(milliseconds: _checking ? 1200 : 10000), () {
          if (current()) _load();
        });
      }
    } catch (e) {
      if (!current()) return;
      setState(() {
        if (e is ApiException && [401, 403].contains(e.statusCode)) {
          _items = [];
          _boards = [];
          _data = null;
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
        minimumSize: const Size(0, 38),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AveraTokens.rCapsule),
          side: const BorderSide(color: AveraTokens.stroke),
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

  List<Widget> _sameTitleLinks(_Record item) {
    final keys = item['same_title'];
    if (keys is! List || keys.isEmpty) return [];
    final links = <Widget>[];
    for (final other in _items) {
      final source = _sanitizeNotice(other['source']);
      if (source == item['source'] ||
          other['disabled'] == true ||
          !keys.contains(other['key'])) {
        continue;
      }
      final url = _detailLink(source, other['page_url'], other['site_origin']);
      if (url != null) {
        links.add(
          _button(
            '${_sanitizeNotice(other['source_name'])} ↗',
            () => widget.open(url),
          ),
        );
      }
    }
    return links;
  }

  Future<void> _siteRules([String? source]) async {
    if (!_manage || _busy) return;
    final session = AveraAppScope.of(context).api.sessionKey;
    await Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder:
            (_) => SiteRulesPage(
              group: '短剧',
              focus: source == null ? '' : 'drama.$source',
            ),
      ),
    );
    if (mounted && session == AveraAppScope.of(context).api.sessionKey) {
      await _load();
    }
  }

  Widget _sourceStatus(_Record b) {
    final warning = _sanitizeNotice(b['warning']);
    final notice = _sanitizeNotice(b['notice']);
    final more = b['retry'] == 'more';
    final checking = b['checking'] == true;
    final issue = _sanitizeNotice(b['issue']);
    final name = _sanitizeNotice(b['name']);
    final open = b['source'] == _explained;
    final retry = _active && _manage && (more || b['retry'] == 'board');
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Flexible(
              child:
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
                                        open
                                            ? ''
                                            : _sanitizeNotice(b['source']),
                              ),
                          child: ConstrainedBox(
                            constraints: const BoxConstraints(minHeight: 38),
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
            ),
            if (retry) ...[
              const SizedBox(width: 8),
              _button(
                more ? '重试这一页' : '重试此来源',
                _busy || checking
                    ? null
                    : () => _load('/retry', {'source': b['source']}),
              ),
            ],
          ],
        ),
        if (issue.isNotEmpty && open && !checking) ...[
          _line(warning),
          if (_manage && _data?['supports_site_rules'] == true)
            _button(
              '修复站点',
              _busy ? null : () => _siteRules(_sanitizeNotice(b['source'])),
            ),
        ],
      ],
    );
  }

  Widget _card(_Record it, AveraPalette pal) {
    final key = _sanitizeNotice(it['key']);
    final source = _sanitizeNotice(it['source']);
    final reference = it['reference'] == true;
    final following = it['following'] == true;
    final checking = it['checking'] == true;
    final opened = _expanded == key;
    final warning = _sanitizeNotice(it['warning']);
    final disabled = it['disabled'] == true;
    final notice = _sanitizeNotice(it['notice']);
    final alternatives =
        opened && !reference ? _sameTitleLinks(it) : <Widget>[];
    final rank = _toSafeInt(it['rank']);
    final fresh =
        it['new_numbers'] is List
            ? (it['new_numbers'] as List)
                .whereType<int>()
                .where((n) => n > 0)
                .toSet()
            : <int>{};
    final page = _detailLink(source, it['page_url'], it['site_origin']);
    final checked = _stamp(it['checked_at']);
    final links = <Widget>[];
    if (opened && !reference && !disabled) {
      for (final ep in _rows(it['episodes'])) {
        final url = _detailLink(source, ep['page_url'], it['site_origin']);
        final n = _toSafeInt(ep['number']);
        if (url != null && n > 0) {
          links.add(
            _button(
              '第$n集${fresh.contains(n) ? " · 新" : ""}',
              () => widget.open(url),
              lit: fresh.contains(n),
            ),
          );
        }
      }
    }
    return Container(
      key: ValueKey(key),
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(AveraTokens.gM),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        border: Border.all(
          color: fresh.isNotEmpty ? pal.ink : AveraTokens.stroke,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _line(
            '${rank > 0 ? "#$rank  " : ""}${_sanitizeNotice(it['title'])}',
            color: AveraTokens.textPrimary,
            strong: true,
          ),
          _line(
            '${_sanitizeNotice(it['source_name'])} · ${_sanitizeNotice(it['status'])}',
          ),
          if (fresh.isNotEmpty)
            _line(
              '新到第 ${fresh.take(8).join("、")} 集${fresh.length > 8 ? " 等" : ""}',
              color: pal.ink,
            ),
          if (warning.isNotEmpty) _line(warning, color: AveraTokens.gold),
          if (notice.isNotEmpty && warning.isEmpty && !checking)
            _line(notice, color: pal.ink),
          if (!reference)
            Wrap(
              spacing: 8,
              children: [
                _button(
                  opened
                      ? '收起'
                      : disabled
                      ? '查看记录'
                      : '查看分集',
                  _busy && !opened
                      ? null
                      : () {
                        setState(() => _expanded = opened ? '' : key);
                        if (!opened &&
                            _manage &&
                            _active &&
                            !checking &&
                            !disabled) {
                          _load('/episodes', {'key': key});
                        }
                      },
                ),
                _button(
                  following ? '取消追更' : '追更',
                  _busy || ((!_active || disabled) && !following)
                      ? null
                      : () =>
                          _load('/follow', {'key': key, 'enabled': !following}),
                  lit: !following && _active,
                ),
              ],
            ),
          if (!reference && opened) ...[
            const Divider(color: AveraTokens.stroke),
            _line(checked.isEmpty ? '分集在原站打开' : '上次核对 $checked'),
            if (disabled)
              _line(
                _rows(it['episodes']).isEmpty
                    ? '没有可用的旧链接。'
                    : '上次列出 ${_rows(it["episodes"]).length} 集，已停用旧链接。',
              )
            else if (links.isNotEmpty)
              Wrap(spacing: 6, children: links)
            else
              _line(
                checking
                    ? '正在核对最新分集…'
                    : !_active
                    ? '已暂停站外核对'
                    : !_manage
                    ? (following ? '服务器将定时核对这部剧。' : '可到原站选集，或追更后由服务器核对。')
                    : '暂无可直达的公开分集',
              ),
            Wrap(
              spacing: 6,
              children: [
                if (fresh.isNotEmpty)
                  _button(
                    '标记这次已读',
                    _busy || checking
                        ? null
                        : () => _load('/seen', {
                          'key': key,
                          'revision': it['revision'],
                        }),
                    lit: true,
                  ),
                if (_manage && _active && !disabled)
                  _button(
                    checking
                        ? '核对中'
                        : _supportsRepair
                        ? '重新找链接'
                        : '重新核对',
                    _busy || checking
                        ? null
                        : _supportsRepair
                        ? () => _load('/repair', {'key': key})
                        : () =>
                            _load('/episodes', {'key': key, 'refresh': true}),
                  ),
                if (!disabled && page != null)
                  _button('原站 ↗', () => widget.open(page)),
              ],
            ),
            if (alternatives.isNotEmpty) ...[
              _line('其他来源有同名剧，请核对版本'),
              Wrap(spacing: 6, children: alternatives),
            ],
          ],
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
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
                  : "站外更新已暂停，保留上次结果。"}${_manage ? "服务器访问公开目录和选集页，仅追更后约每 4 小时核对。开关影响全服，个人追更各自可见。" : "请管理员开启站外更新。"}',
            ),
            if (_manage && _settings && _data?['supports_site_rules'] == true)
              _button('站点规则', _busy ? null : () => _siteRules()),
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
                ? '黄果仅列推荐及更新进度，没有逐集入口。排名不代表实时播放量。'
                : _tab == 1
                ? '新集优先。补上的缺集也会提醒，标记已读不影响观看记录。'
                : '追更之后，新集会出现在个人动态。分集在原站打开。',
          ),
          if (_tab == 0 && !details && loaded.isNotEmpty)
            _line('${loaded.length} 个来源 · $total 条$status'),
          if (details)
            for (final b in boards) ...[
              _line(
                '${_sanitizeNotice(b["name"])} · ${_toSafeInt(b["count"])} 条  ${b["checking"] == true ? "查询中…" : _stamp(b["checked_at"])}',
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
          padding: const EdgeInsets.symmetric(horizontal: AveraTokens.gS),
          child: Wrap(
            spacing: 5,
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
                      if (i <= items.length) return _card(items[i - 1], pal);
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
