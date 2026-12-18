import 'dart:async';
import 'package:flutter/material.dart';
import '../core/api_client.dart' show ApiException;
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

class ServerUpdateCard extends StatelessWidget {
  const ServerUpdateCard({super.key});
  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!app.isAdmin || !app.isLoggedIn) return const SizedBox.shrink();
    return _SessionServerUpdate(app.api.sessionKey);
  }
}

class _SessionServerUpdate extends StatefulWidget {
  _SessionServerUpdate(this.session) : super(key: ValueKey(session));
  final String session;
  @override
  State<_SessionServerUpdate> createState() => _ServerUpdateState();
}

class _ServerUpdateState extends State<_SessionServerUpdate> {
  static const _path = '/api/v1/update/server';
  static const _poll = Duration(seconds: 5);
  static const _terminal = {'complete', 'cancelled', 'restored', 'failed'};
  static const _busyMap = {
    'transfer': '取回或入库',
    'generation': '内容生成',
    'receipt': '待核对回执',
    'maintenance': '片库维护',
    'unknown': '待核对任务',
    'play': '播放',
    'playback': '播放',
    'stream': '播放',
    'streams': '播放',
    'scan': '扫描',
    'library': '扫描',
    'backup': '备份',
    'warmup': '预热',
    'download': '下载',
    'transcode': '转码',
    'scrape': '刮削',
    'upload': '上传',
  };
  static final _cnRe = RegExp(r'[\u4e00-\u9fff]');

  Timer? _timer;
  Map<String, dynamic>? _data;
  bool _loaded = false, _loading = false, _submitting = false, _hidden = false;
  bool _unsupported = false,
      _authLost = false,
      _verifying = false,
      _offline = false;
  bool _confirmRb = false, _showNotes = false;
  int _seq = 0, _retry = 0;
  String _notice = '';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_valid()) _load();
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  bool _valid() {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isAdmin &&
        app.isLoggedIn &&
        app.api.sessionKey == widget.session;
  }

  Map<String, dynamic>? _map(dynamic v) =>
      v is Map ? Map<String, dynamic>.from(v) : null;
  String _str(dynamic v) => v == null ? '' : v.toString().trim();
  int _int(dynamic v) => v is num && v.isFinite ? v.toInt() : 0;
  String _jobState(Map<String, dynamic>? d) =>
      d?['paired'] == true ? _str(_map(d?['job'])?['state']) : '';
  bool _isActive(Map<String, dynamic>? d) {
    final s = _jobState(d);
    return s.isNotEmpty && !_terminal.contains(s) && s != 'rescue';
  }

  bool _canCreate(Map<String, dynamic>? d) =>
      d?['paired'] == true &&
      (_jobState(d).isEmpty || _terminal.contains(_jobState(d)));
  String _jobLabel(Map<String, dynamic> job) => switch (_str(job['state'])) {
    'complete' => '已完成',
    'cancelled' => '已取消',
    'restored' => '已回退',
    'failed' => '未完成',
    'rescue' => '需人工处理',
    _ => job['scheduled'] == true ? '已预约' : '进行中',
  };

  String _busyText(dynamic raw) {
    if (raw is! Map) return '';
    final parts = <String>[];
    var other = 0;
    for (final e in raw.entries) {
      final n = _int(e.value);
      if (n <= 0) continue;
      final k = e.key.toString().trim(),
          lbl = _busyMap[k.toLowerCase()] ?? (_cnRe.hasMatch(k) ? k : '');
      if (lbl.isNotEmpty)
        parts.add('$lbl $n');
      else
        other += n;
    }
    if (other > 0) parts.add('其他活动 $other');
    return parts.join('、');
  }

  String _pairHint(Map<String, dynamic> d) {
    final msg = _str(d['message']),
        r = _str(d['reason']),
        cnR = _cnRe.hasMatch(r) ? r : '';
    if (cnR.isNotEmpty && msg.isNotEmpty && !msg.contains(cnR))
      return '$cnR：$msg';
    return msg.isNotEmpty
        ? msg
        : (cnR.isNotEmpty ? cnR : '当前服务器未接入更新服务或配对已中断，请检查服务端更新配置后刷新。');
  }

  void _schedule() {
    _timer?.cancel();
    if (_valid() && !_hidden && !_unsupported && !_authLost)
      _timer = Timer(_poll, () {
        if (_valid()) _load(silent: true);
      });
  }

  void _apply(Map<String, dynamic> res) {
    final copy = Map<String, dynamic>.from(res);
    setState(() {
      _data = copy;
      _loaded = true;
      _retry = 0;
      _notice = '';
      _unsupported = _authLost = _verifying = _offline = false;
      if (!_canCreate(copy) || _map(copy['rollback']) == null)
        _confirmRb = false;
    });
    if (_isActive(copy))
      _schedule();
    else
      _timer?.cancel();
  }

  void _onError(Object err, {required bool write}) {
    final code = err is ApiException ? err.statusCode : 0;
    if (code == 403) {
      _timer?.cancel();
      setState(() => _hidden = true);
      return;
    }
    if (code == 401) {
      _timer?.cancel();
      setState(() {
        _authLost = true;
        _verifying = false;
        _notice = '登录状态已失效，请重新登录后查看。';
      });
      return;
    }
    if (!write &&
        _data == null &&
        (code == 404 || code == 405 || code == 501)) {
      _timer?.cancel();
      setState(() {
        _unsupported = true;
        _verifying = false;
        _notice = '';
      });
      return;
    }
    if (write) {
      setState(() {
        _verifying = true;
        _notice = '正在核对是否已受理，不会重复提交。';
      });
      _schedule();
      return;
    }
    final keep = _verifying || _isActive(_data) || _retry < 6;
    setState(() {
      _offline = true;
      if (!_verifying && !_isActive(_data)) _retry++;
      _notice =
          _verifying
              ? '操作结果仍在核对中，服务器短暂离线，正在重新连接。'
              : (keep ? '服务器切换或短暂离线，正在重新连接…' : '暂时无法连接服务器，请稍后点击刷新重试。');
    });
    if (keep) _schedule();
  }

  Future<void> _load({bool silent = false}) async {
    if (!_valid() ||
        _submitting ||
        _hidden ||
        (silent && (_loading || _unsupported || _authLost)))
      return;
    final seq = ++_seq;
    _timer?.cancel();
    final api = AveraAppScope.of(context).api;
    if (!silent) setState(() => _loading = true);
    try {
      final res = await api.getJson(_path);
      if (!_valid() || seq != _seq) return;
      if (res['paired'] is! bool) {
        if (_data == null)
          setState(() {
            _unsupported = true;
            _verifying = false;
          });
        else
          _onError(StateError('bad'), write: false);
        return;
      }
      _apply(res);
    } catch (e) {
      if (_valid() && seq == _seq) _onError(e, write: false);
    } finally {
      if (_valid() && seq == _seq && _loading) setState(() => _loading = false);
    }
  }

  Future<void> _submit(String action) async {
    final d = _data;
    if (!_valid() ||
        _submitting ||
        _verifying ||
        d == null ||
        d['paired'] != true)
      return;
    final job = _map(d['job']),
        avail = _map(d['available']),
        rb = _map(d['rollback']);
    final isNew =
        action == 'upgrade' || action == 'schedule' || action == 'rollback';
    if ((isNew && !_canCreate(d)) ||
        (action == 'cancel' && job?['can_cancel'] != true))
      return;
    if ((action == 'now' || action == 'tonight') &&
        job?['can_reschedule'] != true)
      return;
    final target = switch (action) {
      'upgrade' || 'schedule' => _str(avail?['target']),
      'rollback' => _str(rb?['target']),
      _ => _str(job?['target']),
    };
    final jobId = job != null ? _str(job['id']) : '',
        rev = job != null ? _int(job['revision']) : 0;
    if ((isNew && target.isEmpty) || (!isNew && jobId.isEmpty)) return;
    final seq = ++_seq;
    _timer?.cancel();
    final api = AveraAppScope.of(context).api;
    setState(() {
      _submitting = true;
      _confirmRb = false;
      _notice = '';
    });
    try {
      final res = await api.postJson(
        _path,
        body: <String, dynamic>{
          'action': action,
          'instance': _str(d['instance']),
          'target': target,
          'job_id': jobId,
          'revision': rev,
        },
      );
      if (!_valid() || seq != _seq) return;
      if (res['paired'] is bool)
        _apply(res);
      else {
        setState(() {
          _verifying = true;
          _notice = '操作已发送，正在只读刷新核对结果，请勿重复提交。';
        });
        _schedule();
      }
    } catch (e) {
      if (_valid() && seq == _seq) _onError(e, write: true);
    } finally {
      if (_valid() && seq == _seq) setState(() => _submitting = false);
    }
  }

  Widget _txt(
    String s, {
    double sz = 11.5,
    Color c = AveraTokens.textDim,
    FontWeight? w,
    int? max,
  }) => Text(
    s,
    maxLines: max,
    overflow: max != null ? TextOverflow.ellipsis : null,
    style: TextStyle(fontSize: sz, height: 1.35, fontWeight: w, color: c),
  );
  Widget _act(String label, Color c, VoidCallback? onTap) => TextButton(
    style: TextButton.styleFrom(
      foregroundColor: c,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      minimumSize: const Size(0, 32),
      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
    ),
    onPressed: onTap,
    child: Text(label),
  );
  Widget _box(Color bg, Color border, List<Widget> kids) => Container(
    width: double.infinity,
    margin: const EdgeInsets.only(top: 8),
    padding: const EdgeInsets.all(10),
    decoration: BoxDecoration(
      color: bg,
      borderRadius: BorderRadius.circular(10),
      border: Border.all(color: border),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (var i = 0; i < kids.length; i++) ...[
          if (i > 0) const SizedBox(height: 4),
          kids[i],
        ],
      ],
    ),
  );

  (String, Color) _subtitle(Color ink) {
    if (_unsupported) return ('当前服务器暂不支持在线更新', AveraTokens.textFaint);
    if (_authLost) return ('登录状态已失效', AveraTokens.danger);
    final d = _data;
    if (d == null)
      return (
        _loading ? '正在读取服务器更新状态…' : '仅管理当前连接的服务器，独立于手机端',
        AveraTokens.textFaint,
      );
    final cur = _str(d['current']), pre = cur.isNotEmpty ? '当前 $cur · ' : '';
    if (d['paired'] != true)
      return ('未接入更新服务或配对已中断 · 展开查看指引', AveraTokens.danger);
    final job = _map(d['job']), st = _str(job?['state']);
    if (st == 'rescue') return ('需人工处理 · 展开查看下一步', AveraTokens.danger);
    if (_verifying || _offline) return ('正在核对或只读重连服务器…', AveraTokens.gold);
    if (job != null && _isActive(d))
      return (
        '${_jobLabel(job)} · ${_str(job['version']).isNotEmpty ? '目标 ${_str(job['version'])}' : '请稍候'}',
        ink,
      );
    final avail = _map(d['available']), avVer = _str(avail?['version']);
    if (avail != null && _str(avail['target']).isNotEmpty)
      return ('${pre}可更新至 ${avVer.isNotEmpty ? avVer : '新版本'}', ink);
    if (job != null && st.isNotEmpty)
      return (
        '${pre}最近任务${_jobLabel(job)}',
        st == 'failed' ? AveraTokens.danger : AveraTokens.textFaint,
      );
    return (
      cur.isNotEmpty ? '当前 $cur · 已是最新' : '仅管理当前连接的服务器',
      AveraTokens.textFaint,
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!app.isAdmin || !app.isLoggedIn || _hidden)
      return const SizedBox.shrink();
    final pal = AveraThemeScope.paletteOf(context);
    final d = _data, paired = d?['paired'] == true;
    final srv = _str(d?['server_name']),
        cur = _str(d?['current']),
        zone = _str(d?['zone']),
        night = _str(d?['night']),
        topMsg = _str(d?['message']);
    final job = paired ? _map(d?['job']) : null,
        st = _str(job?['state']),
        isRescue = st == 'rescue',
        isSched = job?['scheduled'] == true;
    final avail = paired ? _map(d?['available']) : null,
        hasAvail = avail != null && _str(avail['target']).isNotEmpty;
    final rb = paired ? _map(d?['rollback']) : null,
        hasRb = rb != null && _str(rb['target']).isNotEmpty;
    final canCreate = _canCreate(d),
        busy = _loading || _submitting,
        locked = busy || _verifying;
    final (subText, subColor) = _subtitle(pal.ink);
    final head = [
      if (srv.isNotEmpty) srv,
      if (cur.isNotEmpty) '当前 $cur',
    ].join(' · ');
    final jobMsg = _str(job?['message']),
        jobVer = _str(job?['version']),
        busyLine = _busyText(job?['busy']);
    final timeLine = [
      if (_str(job?['start_at']).isNotEmpty) '开始：${_str(job?['start_at'])}',
      if (_str(job?['stop_at']).isNotEmpty) '结束：${_str(job?['stop_at'])}',
    ].join(' · ');
    final avVer =
            _str(avail?['version']).isNotEmpty
                ? _str(avail?['version'])
                : '新版本',
        avNotes = _str(avail?['notes']);
    final rbVer =
            _str(rb?['version']).isNotEmpty ? _str(rb?['version']) : '上一版本',
        rbNotes = _str(rb?['notes']);

    return Material(
      color: pal.card,
      clipBehavior: Clip.antiAlias,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: AveraTokens.stroke),
      ),
      child: ExpansionTile(
        shape: const Border(),
        collapsedShape: const Border(),
        iconColor: pal.ink,
        collapsedIconColor: AveraTokens.textFaint,
        tilePadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 2),
        childrenPadding: const EdgeInsets.fromLTRB(14, 0, 14, 14),
        expandedCrossAxisAlignment: CrossAxisAlignment.start,
        title: _txt('服务器更新', sz: 14, c: AveraTokens.textPrimary, max: 1),
        subtitle: _txt(subText, sz: 12, c: subColor, max: 1),
        onExpansionChanged: (open) {
          if (open && !_loaded && !busy && !_unsupported && !_authLost) _load();
        },
        children: [
          if (busy)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: LinearProgressIndicator(
                color: pal.accent,
                backgroundColor: pal.cardHi,
              ),
            ),
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    _txt(
                      head.isNotEmpty ? head : '仅管理当前连接的服务器',
                      sz: 12.5,
                      c: AveraTokens.textPrimary,
                      w: FontWeight.w600,
                    ),
                    _txt('只更新服务器，不会更新手机应用。', sz: 11, c: AveraTokens.textFaint),
                  ],
                ),
              ),
              _act('刷新', pal.ink, busy ? null : () => _load()),
            ],
          ),
          if (_notice.isNotEmpty)
            _box(
              pal.cardHi,
              _authLost ? AveraTokens.danger : AveraTokens.gold,
              [
                _txt(
                  _notice,
                  c: _authLost ? AveraTokens.danger : AveraTokens.textPrimary,
                ),
              ],
            ),
          if (_unsupported)
            _box(pal.cardHi, AveraTokens.stroke, [
              _txt('这台服务器尚不支持在线升级，可继续使用原来的更新方式。', sz: 12),
            ]),
          if (d != null && !_unsupported) ...[
            if (night.isNotEmpty || zone.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: _txt(
                  night.isNotEmpty
                      ? '今晚空闲窗口：$night${zone.isNotEmpty ? '（$zone）' : ''}'
                      : '服务器时区：$zone',
                  c: AveraTokens.textFaint,
                ),
              ),
            if (!paired)
              _box(pal.cardHi, AveraTokens.danger, [
                _txt(
                  '未接入更新服务或配对已中断',
                  sz: 12.5,
                  c: AveraTokens.danger,
                  w: FontWeight.w600,
                ),
                _txt(_pairHint(d), sz: 12),
              ]),
            if (paired && topMsg.isNotEmpty && topMsg != jobMsg)
              _box(pal.cardHi, AveraTokens.stroke, [_txt(topMsg, sz: 12)]),
            if (job != null && st.isNotEmpty)
              _box(
                pal.cardHi,
                (isRescue || st == 'failed')
                    ? AveraTokens.danger
                    : AveraTokens.stroke,
                [
                  Row(
                    children: [
                      Expanded(
                        child: _txt(
                          jobVer.isNotEmpty ? '目标版本：$jobVer' : '更新任务',
                          sz: 13,
                          c: AveraTokens.textPrimary,
                          w: FontWeight.w600,
                        ),
                      ),
                      _txt(
                        _jobLabel(job),
                        c:
                            (isRescue || st == 'failed')
                                ? AveraTokens.danger
                                : pal.ink,
                        w: FontWeight.w600,
                      ),
                    ],
                  ),
                  if (jobMsg.isNotEmpty) _txt(jobMsg, sz: 12),
                  if (isRescue)
                    _txt('已停止自动轮询，请按指引人工处理后点击右上角刷新。', c: AveraTokens.danger),
                  if (timeLine.isNotEmpty)
                    _txt(
                      '$timeLine${zone.isNotEmpty ? '（$zone）' : ''}',
                      sz: 11,
                      c: AveraTokens.textFaint,
                    ),
                  if (job['backup_verified'] == true)
                    _txt('已通过更新前备份校验', sz: 11, c: pal.ink),
                  if (busyLine.isNotEmpty)
                    _txt('等待安全空闲：$busyLine', c: AveraTokens.gold),
                  if (job['can_reschedule'] == true ||
                      job['can_cancel'] == true)
                    Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      children: [
                        if (job['can_reschedule'] == true)
                          _act(
                            isSched ? '改为立即' : '改为今晚空闲',
                            pal.ink,
                            locked
                                ? null
                                : () => _submit(isSched ? 'now' : 'tonight'),
                          ),
                        if (job['can_cancel'] == true)
                          _act(
                            '取消任务',
                            AveraTokens.danger,
                            locked ? null : () => _submit('cancel'),
                          ),
                      ],
                    ),
                ],
              ),
            if (hasAvail)
              _box(pal.cardHi, AveraTokens.stroke, [
                Row(
                  children: [
                    Expanded(
                      child: _txt(
                        '可更新至 $avVer',
                        sz: 13,
                        c: AveraTokens.textPrimary,
                        w: FontWeight.w600,
                      ),
                    ),
                    if (avNotes.isNotEmpty)
                      _act(
                        _showNotes ? '收起说明' : '查看说明',
                        pal.ink,
                        () => setState(() => _showNotes = !_showNotes),
                      ),
                  ],
                ),
                if (_showNotes && avNotes.isNotEmpty) _txt(avNotes),
                _txt('立即升级仍会等待服务器安全空闲后执行。', sz: 11, c: AveraTokens.textFaint),
                if (canCreate)
                  Wrap(
                    spacing: 6,
                    runSpacing: 4,
                    children: [
                      _act(
                        '立即升级',
                        pal.ink,
                        locked ? null : () => _submit('upgrade'),
                      ),
                      _act(
                        '今晚空闲时升级',
                        pal.ink,
                        locked ? null : () => _submit('schedule'),
                      ),
                    ],
                  ),
              ]),
            if (hasRb)
              _box(
                pal.cardHi,
                _confirmRb ? AveraTokens.danger : AveraTokens.stroke,
                [
                  _txt(
                    '受支持回退目标：$rbVer',
                    sz: 12.5,
                    c: AveraTokens.textPrimary,
                    w: FontWeight.w600,
                  ),
                  _txt(
                    '将再次校验兼容性并保留新增数据。${rbNotes.isNotEmpty ? '\n$rbNotes' : ''}',
                    sz: 11,
                    c: AveraTokens.textFaint,
                  ),
                  if (canCreate && !_confirmRb)
                    _act(
                      '回退到此版本',
                      AveraTokens.gold,
                      locked ? null : () => setState(() => _confirmRb = true),
                    ),
                  if (canCreate && _confirmRb) ...[
                    _txt(
                      '确认回退到 $rbVer？将再次校验兼容性并保留新增数据，需等待安全空闲后执行。',
                      c: AveraTokens.danger,
                    ),
                    Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      children: [
                        _act(
                          '确认回退',
                          AveraTokens.danger,
                          locked ? null : () => _submit('rollback'),
                        ),
                        _act(
                          '取消',
                          AveraTokens.textDim,
                          locked
                              ? null
                              : () => setState(() => _confirmRb = false),
                        ),
                      ],
                    ),
                  ],
                ],
              ),
          ],
        ],
      ),
    );
  }
}
