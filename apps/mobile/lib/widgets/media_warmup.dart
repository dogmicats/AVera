import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../core/api_client.dart' show ApiException;
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

/// Admin-only background media warmup status and controls.
/// Collapsed by default; fetches once on first expand and never polls.
class MediaWarmupCard extends StatelessWidget {
  const MediaWarmupCard({super.key});

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!app.isAdmin || !app.isLoggedIn) return const SizedBox.shrink();
    return _SessionWarmup(app.api.sessionKey);
  }
}

// A change of account or server disposes all previously loaded rows even
// when the same API client instance is kept by the root widget.
class _SessionWarmup extends StatefulWidget {
  _SessionWarmup(this.session) : super(key: ValueKey(session));
  final String session;

  @override
  State<_SessionWarmup> createState() => _MediaWarmupCardState();
}

class _MediaWarmupCardState extends State<_SessionWarmup> {
  static const _path = '/api/user/warmup';
  static const _defaultJobLimit = 5;
  static const _stateLabels = <String, String>{
    'idle': '空闲',
    'pending': '排队中',
    'running': '制作中',
    'paused': '已暂停',
    'stopped': '已停止',
    'changed': '素材已变更',
    'miss': '未找到合适画面',
    'error': '制作失败',
    'full': '队列已满',
    'ready': '已完成',
  };

  Map<String, dynamic>? _data;
  bool _loaded = false;
  bool _busy = false;
  bool _showAllJobs = false;
  bool _noticeIsError = false;
  String _notice = '';
  int? _jobNoticeActor;
  final Set<String> _expandedReasons = <String>{};

  bool _stillValid() {
    if (!mounted) return false;
    final current = AveraAppScope.of(context);
    return current.isAdmin &&
        current.isLoggedIn &&
        current.api.sessionKey == widget.session;
  }

  Future<void> _requestWarmup({String? lane, bool? paused}) async {
    if (!mounted || _busy) return;
    final app = AveraAppScope.of(context);
    if (!_stillValid()) return;
    final endpoint = app.api;
    final isPost = lane != null && paused != null;
    setState(() {
      _jobNoticeActor = null;
      _busy = true;
      _notice = '';
      _noticeIsError = false;
    });
    try {
      final res =
          lane != null && paused != null
              ? await endpoint.postJson(
                _path,
                body: {'lane': lane, 'paused': paused},
              )
              : await endpoint.getJson(_path);
      if (!_stillValid()) return;
      final lanes = _mapOf(res['lanes']);
      if (res['ok'] == true &&
          lanes.isNotEmpty &&
          (!isPost || _mapOf(lanes[lane])['paused'] == paused)) {
        _data = Map<String, dynamic>.from(res);
        _loaded = true;
      } else {
        _notice = _errorText(
          res,
          isPost ? '设置未生效，请刷新后重试。' : '暂时无法读取预热状态，请刷新后重试。',
        );
        _noticeIsError = true;
      }
    } catch (_) {
      if (_stillValid()) {
        _notice = isPost ? '暂时无法更新预热设置，请检查网络后重试。' : '暂时无法连接服务器，请稍后刷新重试。';
        _noticeIsError = true;
      }
    } finally {
      if (_stillValid()) setState(() => _busy = false);
    }
  }

  Future<void> _controlJob(int actorId, String name, String action) async {
    if (!mounted || _busy || actorId <= 0) return;
    final isRetry = action == 'retry';
    if (isRetry &&
        !_jobs().any(
          (job) =>
              _actorId(job['actor_id']) == actorId && job['state'] == 'miss',
        )) {
      return;
    }
    final app = AveraAppScope.of(context);
    if (!_stillValid()) return;
    final endpoint = app.api;
    setState(() {
      _jobNoticeActor = actorId;
      _busy = true;
      _notice = '';
      _noticeIsError = false;
    });
    try {
      final res = await endpoint.postJson(
        isRetry
            ? '/api/user/actors/$actorId/live-portrait'
            : '/api/user/actors/$actorId/live-portrait/task',
        body:
            isRetry
                ? <String, dynamic>{'background': true, 'regenerate': false}
                : <String, dynamic>{'action': action},
      );
      if (!_stillValid()) return;
      final state = (res['state'] ?? '').toString();
      if (state == 'full') {
        _notice = '制作队列已满，未加入新任务。可以先处理排队中的任务。';
        _noticeIsError = true;
        return;
      }
      const accepted = {'pending', 'running', 'paused', 'ready'};
      if (res['ok'] != true) {
        _notice = _errorText(res, '任务操作未生效，请稍后重试。');
        _noticeIsError = true;
        return;
      }
      if (res['state'] is! String ||
          (state != 'idle' && _actorId(res['actor_id']) != actorId) ||
          (isRetry && !accepted.contains(state))) {
        _notice = '暂时无法确认任务状态，请刷新查看。';
        _noticeIsError = true;
        return;
      }
      _mergeJobResult(actorId, res);
      _notice = '$name：${_stateLabel(state)}';
      _noticeIsError = false;

      try {
        final latest = await endpoint.getJson(_path);
        if (!_stillValid()) return;
        if (latest['ok'] == true && latest['lanes'] is Map) {
          _data = Map<String, dynamic>.from(latest);
          _loaded = true;
          // A very short job may have advanced since the POST.
          for (final row in _jobs()) {
            if (_actorId(row['actor_id']) == actorId) {
              _notice = '$name：${_stateLabel((row['state'] ?? '').toString())}';
              break;
            }
          }
        }
      } catch (_) {
        // Keep authoritative task state if follow-up refresh fails.
      }
    } catch (err) {
      if (_stillValid()) {
        _notice = switch (err is ApiException ? err.statusCode : 0) {
          401 => '登录已过期，请重新登录。',
          403 => '当前账号没有操作权限，请确认登录账号。',
          404 => '演员资料已有变化，请刷新列表。',
          _ => '暂时无法确认进度，请刷新查看。',
        };
        _noticeIsError = true;
      }
    } finally {
      if (_stillValid()) setState(() => _busy = false);
    }
  }

  void _mergeJobResult(int actorId, Map<String, dynamic> task) {
    final data = _data;
    final rawJobs = data?['jobs'];
    if (data == null || rawJobs is! List) return;
    final nextJobs =
        rawJobs
            .where(
              (item) =>
                  task['state'] != 'idle' ||
                  item is! Map ||
                  _actorId(item['actor_id']) != actorId,
            )
            .map((item) {
              if (item is Map && _actorId(item['actor_id']) == actorId) {
                final merged = Map<String, dynamic>.from(item);
                for (final k in const [
                  'state',
                  'message',
                  'updated',
                  'auto',
                  'checked',
                  'frames',
                ]) {
                  if (task.containsKey(k)) merged[k] = task[k];
                }
                return merged;
              }
              return item;
            })
            .toList();
    _data = Map<String, dynamic>.from(data)..['jobs'] = nextJobs;
  }

  String _errorText(Map<String, dynamic> res, String fallback) {
    final msg = (res['error'] ?? res['message'] ?? '').toString().trim();
    return msg.length <= 96 &&
            RegExp(r'[\u4e00-\u9fff]').hasMatch(msg) &&
            !RegExp(r'[/\\<>]|https?:', caseSensitive: false).hasMatch(msg)
        ? msg
        : fallback;
  }

  Map<String, dynamic> _mapOf(dynamic raw) =>
      raw is Map ? Map<String, dynamic>.from(raw) : const {};

  Map<String, dynamic> _lane(String key) =>
      _mapOf(_mapOf(_data?['lanes'])[key]);

  List<Map<String, dynamic>> _jobs() {
    final raw = _data?['jobs'];
    if (raw is! List) return const [];
    return raw.whereType<Map>().map(Map<String, dynamic>.from).toList();
  }

  int? _actorId(dynamic value) => value is int && value > 0 ? value : null;

  int? _toInt(dynamic value) =>
      value is num && value.isFinite ? value.toInt() : null;

  String _stateLabel(String state) =>
      _stateLabels[state] ?? (state.isNotEmpty ? state : '未知状态');

  Color _stateColor(String state, Color ink) {
    if (state == 'running' || state == 'pending' || state == 'ready') {
      return ink;
    }
    if (state == 'error' || state == 'full') return AveraTokens.danger;
    return AveraTokens.textDim;
  }

  String _formatUpdated(dynamic raw) {
    final sec = _toInt(raw);
    if (sec == null || sec <= 0) return '';
    final dt = DateTime.fromMillisecondsSinceEpoch(sec * 1000).toLocal();
    final now = DateTime.now();
    final hh = dt.hour.toString().padLeft(2, '0');
    final mm = dt.minute.toString().padLeft(2, '0');
    if (dt.year == now.year && dt.month == now.month && dt.day == now.day) {
      return '更新于 $hh:$mm';
    }
    return '更新于 ${dt.month}/${dt.day} $hh:$mm';
  }

  String _subtitleText() {
    final data = _data;
    if (data == null) return '查看与控制后台素材预热状态';
    if (data['scheduled'] == false) return '自动调度已关闭 · 手动仍可用';
    final covers = _lane('covers');
    final portraits = _lane('portraits');
    final photos = _lane('photos');
    final creators = _lane('creators');
    final vision = _lane('vision');
    final running =
        covers['running'] == true ||
        photos['running'] == true ||
        vision['running'] == true ||
        (_toInt(creators['pending']) ?? 0) > 0 ||
        _jobs().any((j) => j['state'] == 'running' || j['state'] == 'pending');
    if (running) return '有预热任务进行中';
    final pausedCount =
        [
          covers,
          portraits,
          photos,
          creators,
          vision,
        ].where((lane) => lane['paused'] == true).length;
    return pausedCount > 0 ? '已暂停 $pausedCount 项自动预热' : '自动预热已就绪';
  }

  String _roundStatus(Map<String, dynamic> lane, {bool withTotal = false}) {
    final paused = lane['paused'] == true;
    final running = lane['running'] == true;
    final done = _toInt(lane['done']);
    final total = withTotal ? _toInt(lane['total']) : null;
    final parts = <String>[];
    if (running) {
      parts.add(paused ? '本轮运行中（本轮后暂停）' : '本轮运行中');
      if (done != null && total != null && total > 0) {
        parts.add('$done / $total');
      } else if (done != null) {
        parts.add('已完成 $done');
      }
    } else {
      parts.add(paused ? '自动已暂停' : '空闲');
      if (done != null && total != null && total > 0) {
        parts.add('本轮 $done / $total');
      } else if (done != null && done > 0) {
        parts.add('本轮已完成 $done');
      }
    }
    if (lane['failed'] == true) parts.add('本轮有失败');
    final updated = _formatUpdated(lane['updated']);
    if (updated.isNotEmpty) parts.add(updated);
    return parts.join(' · ');
  }

  String _portraitsStatus(Map<String, dynamic> lane) {
    final parts = <String>[lane['paused'] == true ? '自动已暂停' : '自动已开启'];
    if (lane['failed'] == true) parts.add('本轮有失败');
    final updated = _formatUpdated(lane['updated']);
    if (updated.isNotEmpty) parts.add(updated);
    return parts.join(' · ');
  }

  String _creatorsStatus(Map<String, dynamic> lane) {
    final paused = lane['paused'] == true;
    final pending = _toInt(lane['pending']) ?? 0;
    final detail = pending > 0 ? '当前处理中 $pending 项' : '目前空闲';
    return paused ? '自动已暂停 · $detail' : detail;
  }

  String _visionStatus(Map<String, dynamic> lane) {
    final paused = lane['paused'] == true;
    final running = lane['running'] == true;
    final automatic = lane['automatic'];
    final done = _toInt(lane['done']);
    final total = _toInt(lane['total']);
    final parts = <String>[];
    if (running) {
      parts.add(automatic == true ? '本轮自动分析中' : '本轮手动分析中');
      if (done != null && total != null && total > 0) {
        parts.add('$done / $total');
      } else if (done != null && done > 0) {
        parts.add('已处理 $done');
      }
      if (paused) parts.add('自动已暂停');
    } else {
      parts.add(paused ? '自动预热已暂停' : '空闲 · 自动预热已开启');
      if (done != null && total != null && total > 0) {
        parts.add('本轮 $done / $total');
      }
    }
    return parts.join(' · ');
  }

  ButtonStyle _btnStyle(Color color) => TextButton.styleFrom(
    foregroundColor: color,
    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
    minimumSize: const Size(0, 32),
    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
  );

  Widget _banner(
    String text, {
    required Color cardHi,
    required Color textColor,
    Color? borderColor,
  }) {
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: cardHi,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: borderColor ?? AveraTokens.stroke),
      ),
      child: Text(
        text,
        maxLines: 3,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(fontSize: 11.5, color: textColor),
      ),
    );
  }

  Widget _laneRow({
    required String title,
    required String status,
    required Color ink,
    String? hint,
    String? laneKey,
    bool paused = false,
  }) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Row(
        children: [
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
                    fontWeight: FontWeight.w500,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  status,
                  style: const TextStyle(
                    fontSize: 11.5,
                    color: AveraTokens.textDim,
                  ),
                ),
                if (hint != null) ...[
                  const SizedBox(height: 2),
                  Text(
                    hint,
                    style: const TextStyle(
                      fontSize: 11,
                      color: AveraTokens.textFaint,
                    ),
                  ),
                ],
              ],
            ),
          ),
          if (laneKey != null) ...[
            const SizedBox(width: 8),
            TextButton(
              style: _btnStyle(ink),
              onPressed:
                  _busy
                      ? null
                      : () => _requestWarmup(lane: laneKey, paused: !paused),
              child: Text(paused ? '恢复' : '暂停'),
            ),
          ],
        ],
      ),
    );
  }

  Widget _jobCard(
    Map<String, dynamic> job,
    int index,
    Color ink,
    Color cardHi,
  ) {
    final rawName = (job['name'] ?? '').toString().trim();
    final name = rawName.isNotEmpty ? rawName : '未命名演员';
    final state = (job['state'] ?? '').toString();
    final message = (job['message'] ?? '').toString().trim();
    final actorId = _actorId(job['actor_id']);
    final auto = job['auto'];
    final updated = _formatUpdated(job['updated']);
    final isRunning = state == 'running' || state == 'pending';
    final isPaused = state == 'paused';
    final isMiss = state == 'miss';
    final reasonKey = '${actorId ?? index}:$name';
    final longMsg = message.length > 72;
    final expanded = _expandedReasons.contains(reasonKey);

    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: cardHi,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AveraTokens.stroke),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  name,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Text(
                _stateLabel(state),
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w600,
                  color: _stateColor(state, ink),
                ),
              ),
            ],
          ),
          if (auto is bool || updated.isNotEmpty) ...[
            const SizedBox(height: 4),
            Wrap(
              spacing: 8,
              runSpacing: 2,
              children: [
                if (auto is bool)
                  Text(
                    auto ? '自动任务' : '手动任务',
                    style: const TextStyle(
                      fontSize: 11,
                      color: AveraTokens.textFaint,
                    ),
                  ),
                if (updated.isNotEmpty)
                  Text(
                    updated,
                    style: const TextStyle(
                      fontSize: 11,
                      color: AveraTokens.textFaint,
                    ),
                  ),
              ],
            ),
          ],
          if (message.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              message,
              maxLines: longMsg && !expanded ? 2 : null,
              overflow:
                  longMsg && !expanded
                      ? TextOverflow.ellipsis
                      : TextOverflow.visible,
              style: const TextStyle(
                fontSize: 11.5,
                height: 1.4,
                color: AveraTokens.textDim,
              ),
            ),
            if (longMsg)
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton(
                  style: _btnStyle(ink),
                  onPressed:
                      () => setState(() {
                        if (!expanded) {
                          _expandedReasons.add(reasonKey);
                        } else {
                          _expandedReasons.remove(reasonKey);
                        }
                      }),
                  child: Text(expanded ? '收起原因' : '展开原因'),
                ),
              ),
          ],
          if (_noticeIsError &&
              actorId != null &&
              actorId == _jobNoticeActor) ...[
            const SizedBox(height: 6),
            Text(
              _notice,
              style: const TextStyle(fontSize: 12, color: AveraTokens.danger),
            ),
          ],
          if (isPaused && auto == true) ...[
            const SizedBox(height: 4),
            Text(
              '继续该自动任务将转为本次手动执行',
              style: TextStyle(fontSize: 11, color: ink),
            ),
          ],
          if (actorId != null &&
              actorId > 0 &&
              (isRunning || isPaused || isMiss)) ...[
            const SizedBox(height: 4),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                if (isRunning)
                  TextButton(
                    style: _btnStyle(ink),
                    onPressed:
                        _busy
                            ? null
                            : () => _controlJob(actorId, name, 'pause'),
                    child: const Text('暂停'),
                  ),
                if (isMiss)
                  TextButton(
                    style: _btnStyle(ink),
                    onPressed:
                        _busy
                            ? null
                            : () => _controlJob(actorId, name, 'retry'),
                    child: const Text('再找一批'),
                  ),
                if (isPaused)
                  TextButton(
                    style: _btnStyle(ink),
                    onPressed:
                        _busy
                            ? null
                            : () => _controlJob(actorId, name, 'resume'),
                    child: Text(auto == true ? '继续（转手动）' : '继续'),
                  ),
                if (isRunning)
                  TextButton(
                    style: _btnStyle(ink),
                    onPressed: _busy ? null : () => _requestWarmup(),
                    child: const Text('刷新进度'),
                  ),
                if (isRunning || isPaused)
                  TextButton(
                    style: _btnStyle(AveraTokens.danger),
                    onPressed:
                        _busy ? null : () => _controlJob(actorId, name, 'stop'),
                    child: const Text('停止'),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!app.isAdmin) return const SizedBox.shrink();
    final pal = AveraThemeScope.paletteOf(context);
    final data = _data;
    final covers = _lane('covers');
    final portraits = _lane('portraits');
    final photos = _lane('photos');
    final creators = _lane('creators');
    final vision = _lane('vision');
    final jobs = _jobs();
    final visibleJobs =
        _showAllJobs ? jobs : jobs.take(_defaultJobLimit).toList();

    return Material(
      color: pal.card,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: AveraTokens.stroke),
      ),
      clipBehavior: Clip.antiAlias,
      child: ExpansionTile(
        shape: const Border(),
        collapsedShape: const Border(),
        iconColor: pal.ink,
        collapsedIconColor: AveraTokens.textFaint,
        tilePadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 2),
        childrenPadding: const EdgeInsets.fromLTRB(14, 0, 14, 14),
        expandedCrossAxisAlignment: CrossAxisAlignment.start,
        title: const Text(
          '预热管理',
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(fontSize: 14, color: AveraTokens.textPrimary),
        ),
        subtitle: Text(
          _subtitleText(),
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(fontSize: 12, color: AveraTokens.textFaint),
        ),
        onExpansionChanged: (expanded) {
          if (expanded && !_loaded && !_busy) _requestWarmup();
        },
        children: [
          if (_busy)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: LinearProgressIndicator(
                color: pal.accent,
                backgroundColor: pal.cardHi,
              ),
            ),
          Row(
            children: [
              const Expanded(
                child: Text(
                  '暂停自动处理后仍可手动制作。',
                  style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                ),
              ),
              const SizedBox(width: 8),
              TextButton(
                style: _btnStyle(pal.ink),
                onPressed: _busy ? null : () => _requestWarmup(),
                child: const Text('刷新'),
              ),
            ],
          ),
          if (data != null && data['scheduled'] == false)
            _banner(
              '自动调度已关闭，手动制作和补齐仍可用。',
              cardHi: pal.cardHi,
              textColor: pal.ink,
            ),
          if (_notice.isNotEmpty &&
              !visibleJobs.any(
                (j) =>
                    _jobNoticeActor != null &&
                    _actorId(j['actor_id']) == _jobNoticeActor,
              ))
            _banner(
              _notice,
              cardHi: pal.cardHi,
              textColor:
                  _noticeIsError ? AveraTokens.danger : AveraTokens.textDim,
              borderColor:
                  _noticeIsError ? AveraTokens.danger : AveraTokens.stroke,
            ),
          if (data == null && !_busy)
            const Padding(
              padding: EdgeInsets.only(top: 8),
              child: Text(
                '暂无预热状态数据，点右上角刷新重试。',
                style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
              ),
            ),
          if (data != null) ...[
            const SizedBox(height: 6),
            _laneRow(
              title: '动态封面',
              status: _roundStatus(covers),
              ink: pal.ink,
              laneKey: 'covers',
              paused: covers['paused'] == true,
            ),
            const Divider(color: AveraTokens.stroke, height: 1),
            _laneRow(
              title: '演员动态肖像',
              status: _portraitsStatus(portraits),
              hint: '自动设置与下方单条制作任务独立',
              ink: pal.ink,
              laneKey: 'portraits',
              paused: portraits['paused'] == true,
            ),
            const Divider(color: AveraTokens.stroke, height: 1),
            _laneRow(
              title: '演员写真',
              status: _roundStatus(photos, withTotal: true),
              hint: '图片部分来自已启用站点',
              ink: pal.ink,
              laneKey: 'photos',
              paused: photos['paused'] == true,
            ),
            const Divider(color: AveraTokens.stroke, height: 1),
            _laneRow(
              title: '创作者图片',
              status: _creatorsStatus(creators),
              hint: '为站外创作者补齐头像和代表作品预览',
              ink: pal.ink,
              laneKey: 'creators',
              paused: creators['paused'] == true,
            ),
            const Divider(color: AveraTokens.stroke, height: 1),
            _laneRow(
              title: '剧照找图',
              status: _visionStatus(vision),
              hint: '请前往上方“剧照分析与找图”调整开关',
              ink: pal.ink,
            ),
            const SizedBox(height: 10),
            Row(
              children: [
                const Expanded(
                  child: Text(
                    '最近制作记录',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                ),
                Text(
                  '${jobs.length} 条',
                  style: const TextStyle(
                    fontSize: 11.5,
                    color: AveraTokens.textFaint,
                  ),
                ),
              ],
            ),
            if (jobs.isEmpty)
              const Padding(
                padding: EdgeInsets.only(top: 6),
                child: Text(
                  '当前没有进行中或最近的动态肖像制作记录。',
                  style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                ),
              )
            else ...[
              for (var i = 0; i < visibleJobs.length; i++)
                _jobCard(visibleJobs[i], i, pal.ink, pal.cardHi),
              if (jobs.length > _defaultJobLimit)
                Align(
                  alignment: Alignment.centerLeft,
                  child: TextButton(
                    style: _btnStyle(pal.ink),
                    onPressed:
                        () => setState(() => _showAllJobs = !_showAllJobs),
                    child: Text(
                      _showAllJobs
                          ? '收起历史记录'
                          : '展开其余 ${jobs.length - _defaultJobLimit} 条',
                    ),
                  ),
                ),
            ],
          ],
        ],
      ),
    );
  }
}
