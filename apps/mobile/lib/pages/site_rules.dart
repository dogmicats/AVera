import 'dart:convert';

import 'package:file_selector/file_selector.dart';
import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/fx.dart';

typedef _Row = Map<String, dynamic>;

List<_Row> _rows(dynamic raw) =>
    raw is List ? raw.whereType<_Row>().toList() : [];
String _text(dynamic raw) => raw is String ? raw : '';
String _host(dynamic raw) =>
    _text(raw).isEmpty
        ? '未安装'
        : _text(raw).replaceFirst(RegExp(r'^https://'), '');
int _number(dynamic raw) => raw is int ? raw : 0;
String _list(dynamic raw) =>
    raw is List ? raw.whereType<String>().join('、') : '';

bool _adjusted(_Row row) =>
    row['installed'] == true ||
    row['custom_origin'] == true ||
    row['paused'] == true ||
    row['can_rollback'] == true ||
    row['can_unpin'] == true;

Iterable<String> _revisions(dynamic values, String label) sync* {
  if (values is! Map<String, dynamic>) return;
  for (final pair in values.entries) {
    if (pair.value is String) yield '$label${pair.key} → ${pair.value}';
  }
}

String _groupLabel(String group) {
  if (group == '资源嗅探') return '找片源';
  if (group == '站外网红') return '国产/网黄';
  return group;
}

const _groups = [
  '全部',
  '短剧',
  '追更查缺',
  '资源嗅探',
  '刮削',
  '演员',
  '站外网红',
  '字幕',
  '预告',
  '已调整',
];

String _failure(Object error) {
  if (error is ApiException) {
    if ([401, 403].contains(error.statusCode)) return '请用管理员账号重新登录。';
    if (error.statusCode == 404) return '当前服务器尚未提供站点规则管理。';
    if (error.statusCode == 409 &&
        RegExp(r'^[\u4e00-\u9fff][^<>\n]{1,150}$').hasMatch(error.message)) {
      return error.message;
    }
  }
  return '没有收到确认，请刷新后核对当前状态。';
}

class SiteRulesPage extends StatefulWidget {
  const SiteRulesPage({super.key, this.group = '全部', this.focus = ''});
  final String group;
  final String focus;

  @override
  State<SiteRulesPage> createState() => _SiteRulesPageState();
}

class _SiteRulesPageState extends State<SiteRulesPage> {
  static const _base = '/api/v1/site-rules';
  _Row? _data;
  String _scope = '';
  bool _busy = false;
  String _info = '';
  String _error = '';
  late String _group;
  late String _expanded;
  late String _focus;
  String _review = '';
  bool _editing = false;
  bool _channels = false;
  int _seq = 0;
  final _query = TextEditingController();
  final _address = TextEditingController();
  final _channel = TextEditingController();

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final scope = '${app.isLoggedIn}|${app.isAdmin}|${app.api.sessionKey}';
    if (_scope == scope) return;
    _scope = scope;
    _seq++;
    _data = null;
    _busy = _editing = _channels = false;
    _info = _error = _review = '';
    _group = widget.group;
    _focus = _expanded = widget.focus;
    _query.clear();
    _address.clear();
    _channel.clear();
    if (!app.isAdmin || !app.isLoggedIn) {
      _error = '请用管理员账号登录。';
      return;
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && scope == _scope) _request();
    });
  }

  @override
  void dispose() {
    _seq++;
    _address.dispose();
    _query.dispose();
    _channel.dispose();
    super.dispose();
  }

  Future<void> _request([String route = '', _Row payload = const {}]) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !app.isAdmin || _busy) return;
    final seq = ++_seq;
    final session = app.api.sessionKey;
    bool current() =>
        mounted &&
        session == app.api.sessionKey &&
        app.isLoggedIn &&
        app.isAdmin &&
        seq == _seq;
    setState(() {
      _busy = true;
      _info = route == '/check' ? '正在检查更新…' : '正在核对站点…';
      _error = '';
    });
    try {
      final state =
          route.isEmpty
              ? await app.api.getJson(_base)
              : await app.api.postJson(
                '$_base$route',
                body: payload,
                timeout: const Duration(seconds: 35),
              );
      if (!current()) return;
      if ([
        'items',
        'pending',
        'feeds',
        'offers',
        'issues',
      ].any((key) => state[key] is! List)) {
        throw const FormatException();
      }
      setState(() {
        _data = state;
        _info = _text(state['message']);
        if (route == '/check' &&
            (payload['address'] != null || payload['content'] != null)) {
          _group = '全部';
          _query.clear();
          _focus = '';
        }
        if ((route == '/address' && payload.containsKey('receipt')) ||
            (route == '/decide' &&
                !['test', 'dismiss'].contains(payload['action']))) {
          _editing = false;
          _address.clear();
          _expanded = _text(payload['site']);
          _review = '';
        }
        if (route == '/subscription') _channel.clear();
      });
    } catch (e) {
      if (!current()) return;
      setState(() {
        if (e is ApiException && [401, 403].contains(e.statusCode)) {
          _data = null;
        }
        _info = '';
        _error = _failure(e);
      });
    } finally {
      if (current()) setState(() => _busy = false);
    }
  }

  Future<void> _pick() async {
    final scope = _scope;
    try {
      const type = XTypeGroup(
        label: '站点规则',
        extensions: ['json'],
        mimeTypes: ['application/json'],
        uniformTypeIdentifiers: ['public.json'],
      );
      final file = await openFile(acceptedTypeGroups: [type]);
      if (file == null || !mounted || scope != _scope) return;
      final size = await file.length();
      if (size <= 0 || size > 256 * 1024) throw const FormatException();
      final content = utf8.decode(await file.readAsBytes());
      if (!mounted || scope != _scope) return;
      await _request('/check', {'content': content});
    } catch (_) {
      if (mounted && scope == _scope) {
        setState(() => _error = '请选择不超过 256 KB 的签名规则包。');
      }
    }
  }

  Future<void> _ask(
    String title,
    String message,
    String route,
    _Row input,
  ) async {
    final scope = _scope;
    final confirmed = await showDialog<bool>(
      context: context,
      builder:
          (ctx) => AlertDialog(
            backgroundColor: AveraTokens.bgRoot,
            title: Text(title),
            content: SingleChildScrollView(child: Text(message)),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(ctx, false),
                child: const Text('取消'),
              ),
              TextButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: Text('确认$title'),
              ),
            ],
          ),
    );
    if (confirmed == true && mounted && scope == _scope) {
      await _request(route, input);
    }
  }

  void _control(_Row item, String action, String title) {
    final target = _text(
      item[switch (action) {
        'clear-address' => 'declared_origin',
        'reset' => 'builtin_origin',
        'rollback' => 'previous_origin',
        _ => 'origin',
      }],
    );
    final intro =
        target.isNotEmpty && target != item['origin'] ? '将改用 $target。\n' : '';
    final body =
        action == 'unpin'
            ? '解除签名绑定并清除可切回的旧规则。下次安装前请核对新签名。'
            : '此操作对全服生效，其他站点和个人追更保留。';
    _ask(title, '${item['name']}\n$intro$body', '/decide', {
      'site': item['id'],
      'action': action,
      'base': item['base'],
    });
  }

  void _decide(_Row item, String action) {
    _request('/decide', {
      'site': item['id'],
      'action': action,
      'base': item['base'],
      'digest': item['digest'],
      'fingerprint': item['fingerprint'],
    });
  }

  void _subscribe(_Row item, bool follow) {
    _ask(
      follow ? '订阅' : '停止订阅',
      '${item['host']}\n${follow ? '每 12 小时只检查，不自动替换。' : '已安装的规则仍可使用。'}',
      '/subscription',
      {'id': item['id'], 'fingerprint': item['fingerprint'], 'follow': follow},
    );
  }

  void _selectGroup(String value) {
    setState(() {
      _focus = _expanded = '';
      _editing = false;
      _address.clear();
      _group = value;
    });
  }

  bool _matches(_Row item, Set<String> changed) {
    if (_focus.isNotEmpty) return _focus == item['id'];
    final match =
        _group == '已调整'
            ? changed.contains(item['id'])
            : _group == '全部' || _list(item['uses']).contains(_group);
    return match &&
        '${item['name']}${item['origin']}${_list(item['uses'])}'
            .toLowerCase()
            .contains(_query.text.trim().toLowerCase());
  }

  String get _origin {
    final value = _address.text.trim().toLowerCase().replaceFirst(
      RegExp(r'/+$'),
      '',
    );
    return value.isNotEmpty && !value.contains('://')
        ? 'https://$value'
        : value;
  }

  Widget _button(String label, VoidCallback invoke, {bool lit = false}) {
    final pal = AveraThemeScope.of(context).palette;
    return TextButton(
      onPressed: _busy ? null : invoke,
      style: TextButton.styleFrom(
        foregroundColor: lit ? pal.ink : AveraTokens.textPrimary,
        backgroundColor: lit ? pal.soft : pal.card,
        minimumSize: const Size(0, 40),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AveraTokens.rCapsule),
          side: const BorderSide(color: AveraTokens.stroke),
        ),
      ),
      child: Text(label, style: const TextStyle(fontSize: 13)),
    );
  }

  Widget _hint(String value, {bool alert = false}) => Text(
    value,
    style: TextStyle(
      fontSize: 13,
      height: 1.46,
      color: alert ? AveraTokens.gold : AveraTokens.textDim,
    ),
  );

  Widget _box(List<Widget> children) => Container(
    width: double.infinity,
    margin: const EdgeInsets.only(bottom: 10),
    padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 10),
    decoration: BoxDecoration(
      color: AveraThemeScope.of(context).palette.card,
      border: Border.all(color: AveraTokens.stroke),
      borderRadius: BorderRadius.circular(AveraTokens.rCard),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final (index, child) in children.indexed) ...[
          if (index > 0) const SizedBox(height: 8),
          child,
        ],
      ],
    ),
  );

  Widget _input(
    TextEditingController input,
    String hint, {
    int limit = 280,
    bool filter = false,
  }) => TextField(
    controller: input,
    maxLength: limit,
    enabled: !_busy,
    autocorrect: false,
    enableSuggestions: false,
    keyboardType: filter ? TextInputType.text : TextInputType.url,
    style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 14),
    decoration: InputDecoration(
      hintText: hint,
      counterText: '',
      hintStyle: const TextStyle(color: AveraTokens.textDim, fontSize: 13),
    ),
    onChanged: (_) => setState(() {}),
  );

  Widget _proposal(_Row item) {
    final reviewing = item['digest'] == _review;
    final current = _number(item['from_version']);
    final before = _text(item['from_origin']);
    final moved = before != item['origin'];
    return _box([
      Text(
        '${item['name']} · ${current > 0 ? "v$current → " : "新站点 "}v${item['version']}',
        style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
      ),
      _hint(
        '${moved && before.isNotEmpty ? "${_host(before)} → " : ""}${_host(item['origin'])}',
      ),
      Text(_text(item['note'])),
      _hint('${_list(item['changes'])} · ${_list(item['uses'])}'),
      if (reviewing) ...[
        _hint(
          '${item['author']} · ${item['known'] == true ? "签名一致" : "请核对维护者指纹"}\n${item['fingerprint']}',
        ),
        _hint('来自 ${item['via']} · 试读 ${item['probe']}'),
        for (final text in _revisions(item['routes'], '访问路径 · ')) _hint(text),
        for (final text in _revisions(item['markers'], '页面标记 · ')) _hint(text),
        if (moved) _hint('请核对新域名。全服已启用的相关查询会转至新站，账号凭据不会转交。', alert: true),
        _hint('只试读公开页面。更新前会再次核对，通过才生效。'),
      ],
      if (_text(item['message']).isNotEmpty) _hint(_text(item['message'])),
      Wrap(
        spacing: 6,
        runSpacing: 4,
        children: [
          if (reviewing) ...[
            _button(
              current == 0 ? '试读并添加' : '试读并更新',
              () => _decide(item, 'apply'),
              lit: true,
            ),
            _button('仅试读', () => _decide(item, 'test')),
            _button('收起', () => setState(() => _review = '')),
          ] else
            _button(
              '查看修订',
              () => setState(() => _review = _text(item['digest'])),
              lit: true,
            ),
          _button('暂时略过', () => _decide(item, 'dismiss')),
        ],
      ),
    ]);
  }

  Widget _site(_Row row) {
    final id = _text(row['id']);
    final bundled = row['bundled'] == true;
    final installed = row['installed'] == true;
    final paused = row['paused'] == true;
    final temporary = row['custom_origin'] == true;
    final version = _number(row['version']);
    final prior = _number(row['previous_version']);
    final restore =
        prior == 0
            ? '撤回添加'
            : prior > version
            ? '重新使用 v$prior'
            : '退回 v$prior';
    final reset = bundled ? '恢复内置' : '移除站点';
    final disable = paused ? '恢复使用' : '停用';
    final status =
        paused
            ? '已停用'
            : temporary
            ? '已换址'
            : version == 0
            ? '已移除'
            : installed
            ? 'v$version'
            : '内置';
    final selected = _expanded == id;
    final trial = _data?['trial'];
    final matched =
        trial is _Row &&
        trial['id'] == id &&
        trial['base'] == row['base'] &&
        trial['origin'] == _origin;
    return _box([
      InkWell(
        onTap:
            _busy
                ? null
                : () => setState(() {
                  _expanded = selected ? '' : id;
                  _address.clear();
                  _editing = false;
                }),
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 46),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      _text(row['name']),
                      style: const TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    _hint(_host(row['origin'])),
                  ],
                ),
              ),
              const SizedBox(width: 6),
              _hint(status),
              Icon(
                selected ? Icons.expand_less : Icons.expand_more,
                size: 21,
                color: AveraTokens.textDim,
              ),
            ],
          ),
        ),
      ),
      if (selected) ...[
        _hint('${_list(row['uses'])} · ${row['note']}'),
        if (installed) _hint('${row['author']} · ${row['fingerprint']}'),
        if (temporary) _hint('原地址 · ${row['declared_origin']}'),
        Wrap(
          spacing: 6,
          runSpacing: 4,
          children: [
            if (!paused && version > 0)
              _button(
                _editing ? '取消换址' : '更换域名',
                () => setState(() => _editing = !_editing),
              ),
            if (temporary)
              _button('恢复原地址', () => _control(row, 'clear-address', '恢复原地址')),
            if (row['can_rollback'] == true)
              _button(restore, () => _control(row, 'rollback', restore)),
            if (row['can_unpin'] == true)
              _button('更换维护者', () => _control(row, 'unpin', '更换维护者')),
            if (installed &&
                (row['can_rollback'] != true ||
                    prior != (bundled ? 1 : 0) ||
                    row['previous_origin'] != row['builtin_origin']))
              _button(reset, () => _control(row, 'reset', reset)),
            if (id.startsWith('drama.') && version > 0)
              _button(
                disable,
                () => _control(row, paused ? 'resume' : 'pause', disable),
              ),
          ],
        ),
        if (_editing && version > 0 && !paused) ...[
          _input(_address, '新域名，默认使用 HTTPS'),
          if (matched) ...[
            _hint(_text(trial['message'])),
            _hint('请确认 $_origin 属于原站。全服相关查询会改用此地址，账号凭据不会转交。', alert: true),
            _button(
              '确认换址',
              () => _request('/address', {
                'site': id,
                'base': row['base'],
                'origin': _origin,
                'receipt': trial['receipt'],
              }),
              lit: true,
            ),
          ] else ...[
            _hint('只换域名可在这里试读。页面结构变化请检查更新。'),
            _button('试读新地址', () {
              if (_origin.isNotEmpty) {
                _request('/address', {
                  'site': id,
                  'base': row['base'],
                  'origin': _origin,
                });
              }
            }, lit: true),
          ],
        ],
        if (_error.isNotEmpty) _hint(_error, alert: true),
      ],
    ]);
  }

  Widget _subscriptions(_Row data) => _box([
    InkWell(
      onTap: () => setState(() => _channels = !_channels),
      child: SizedBox(
        height: 42,
        child: Row(
          children: [
            const Expanded(
              child: Text('订阅与离线更新', style: TextStyle(fontSize: 14)),
            ),
            Icon(
              _channels ? Icons.remove : Icons.add,
              size: 19,
              color: AveraTokens.textDim,
            ),
          ],
        ),
      ),
    ),
    if (_channels) ...[
      _hint('订阅后每 12 小时检查一次。只提示，不自动替换。'),
      for (final item in _rows(data['feeds'])) ...[
        _hint('${item['host']} · ${item['author']}\n${item['fingerprint']}'),
        _button('停止订阅', () => _subscribe(item, false)),
      ],
      _input(_channel, '维护者提供的 HTTPS 规则地址', limit: 360),
      Wrap(
        spacing: 6,
        runSpacing: 4,
        children: [
          _button('检查地址', () {
            if (_channel.text.trim().isNotEmpty) {
              _request('/check', {'address': _channel.text.trim()});
            }
          }),
          _button('打开规则包', _pick),
        ],
      ),
      for (final item in _rows(data['offers'])) ...[
        _hint(
          '${item['host']} · ${item['author']}\n请独立核对维护者指纹\n${item['fingerprint']}',
        ),
        _button('订阅这位维护者', () => _subscribe(item, true), lit: true),
      ],
    ],
  ]);

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final data = _data;
    final all = _rows(data?['items']);
    final changed = all.where(_adjusted).map((row) => _text(row['id'])).toSet();
    final rows = all.where((row) => _matches(row, changed)).toList();
    final pending = _rows(
      data?['pending'],
    ).where((row) => _matches(row, changed));
    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        title: const Text('站点网址修复'),
        actions: [
          if (app.isAdmin && app.isLoggedIn)
            Padding(
              padding: const EdgeInsets.only(right: 12),
              child: _button('检查更新', () => _request('/check'), lit: true),
            ),
        ],
      ),
      body: Stack(
        children: [
          const SettingsAmbientGlow(glowHeight: 220),
          Column(
            children: [
              if (_info.isNotEmpty || _error.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 5, 16, 9),
                  child: Row(
                    children: [
                      Expanded(
                        child: _hint(
                          _error.isNotEmpty ? _error : _info,
                          alert: _error.isNotEmpty,
                        ),
                      ),
                      if (_error.isNotEmpty && app.isAdmin && app.isLoggedIn)
                        _button('刷新', () => _request()),
                    ],
                  ),
                ),
              if (data != null)
                Expanded(
                  child: ListView(
                    padding: const EdgeInsets.fromLTRB(15, 4, 15, 42),
                    children: [
                      for (final msg
                          in (data['issues'] as List).whereType<String>())
                        _hint(msg, alert: true),
                      _subscriptions(data),
                      for (final item in pending) _proposal(item),
                      if (_focus.isNotEmpty)
                        Align(
                          alignment: Alignment.centerLeft,
                          child: _button('查看所有站点', () => _selectGroup('全部')),
                        )
                      else ...[
                        _input(_query, '搜索站点、地址或功能', limit: 80, filter: true),
                        Wrap(
                          spacing: 6,
                          runSpacing: 4,
                          children: [
                            for (final group in _groups)
                              _button(
                                _groupLabel(group),
                                () => _selectGroup(group),
                                lit: _group == group,
                              ),
                          ],
                        ),
                      ],
                      const SizedBox(height: 8),
                      for (final item in rows)
                        KeyedSubtree(
                          key: ValueKey(item['id']),
                          child: _site(item),
                        ),
                      if (rows.isEmpty) _hint('没有符合条件的站点。'),
                      _hint('站点规则只管理公开地址。网盘、媒体服务器、账号和模型服务请在原处核对。'),
                    ],
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }
}
