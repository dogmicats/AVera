import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart' show SchedulerPhase;

import '../core/api_client.dart';
import '../pages/detail_page.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'download_services.dart';

const int _kCompletedPageSize = 30;
final RegExp _kArrivalsRawUriRe = RegExp(r'(https?|magnet|ed2k):', caseSensitive: false);

AveraPalette _arrivalsPaletteOf(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<AveraThemeScope>()?.notifier?.palette ??
    AveraTokens.paletteOf(AveraTokens.defaultThemeKey);

String _arrivalsSessionKeyOf(AveraAppState app) {
  final authed = app.isLoggedIn && app.api.hasAuth;
  return '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${app.isAdmin ? 1 : 0}|${app.canDownload ? 1 : 0}|${authed ? 1 : 0}';
}

String _safeArrivalText(Object? raw) {
  final s = '${raw ?? ''}'.trim();
  if (s.isEmpty || _kArrivalsRawUriRe.hasMatch(s)) return '';
  return s;
}

int? _optPosInt(Object? raw) {
  if (raw is int) return raw > 0 ? raw : null;
  if (raw is num && raw.isFinite) {
    final v = raw.toInt();
    return v > 0 ? v : null;
  }
  return null;
}

String _fmtArrivalTime(String raw) {
  final dt = DateTime.tryParse(raw.trim())?.toLocal();
  if (dt == null) return '';
  String p(int n) => n.toString().padLeft(2, '0');
  final md = '${p(dt.month)}-${p(dt.day)} ${p(dt.hour)}:${p(dt.minute)}';
  return dt.year == DateTime.now().year ? md : '${dt.year}-$md';
}

Widget _arrivalPill(String text, Color bg, Color fg, {Color? border}) => Container(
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
        style: TextStyle(color: fg, fontSize: 11.5, fontWeight: FontWeight.w500),
      ),
    );

void _removeRouteSafely(BuildContext? ctx) {
  if (ctx == null || !ctx.mounted) return;
  final route = ModalRoute.of(ctx);
  if (route == null || !route.isActive) return;
  void remove() {
    if (route.isActive) route.navigator?.removeRoute(route);
  }
  if (WidgetsBinding.instance.schedulerPhase == SchedulerPhase.persistentCallbacks) {
    WidgetsBinding.instance.addPostFrameCallback((_) => remove());
  } else {
    remove();
  }
}

class _CloudArrival {
  const _CloudArrival({
    required this.taskId,
    required this.state,
    required this.provider,
    required this.alreadyPresent,
    required this.matchedItemId,
    required this.matchedSourceId,
    required this.reason,
    required this.matchLibrary,
    required this.intent,
  });

  final String taskId, state, provider, reason, matchLibrary;
  final bool alreadyPresent;
  final int? matchedItemId, matchedSourceId;
  final DownloadIntentInfo? intent;

  bool get isIndexed =>
      state == 'completed';

  bool get isCloudDownloaded => state == 'downloaded' && !isIndexed;

  static _CloudArrival? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final taskId = '${raw['task_id'] ?? ''}'.trim();
    final state = '${raw['state'] ?? ''}'.trim().toLowerCase();
    if (taskId.isEmpty && state.isEmpty) return null;
    return _CloudArrival(
      taskId: taskId,
      state: state,
      provider: _safeArrivalText(raw['provider']),
      alreadyPresent: raw['already_present'] == true,
      matchedItemId: _optPosInt(raw['matched_item_id']),
      matchedSourceId: _optPosInt(raw['matched_source_id']),
      reason: _safeArrivalText(raw['reason']),
      matchLibrary: _safeArrivalText(raw['match_library']),
      intent: DownloadIntentInfo.fromJson(raw['intent']),
    );
  }
}

class _LocalArrival {
  const _LocalArrival({
    required this.itemId,
    required this.localSourceId,
    required this.targetName,
  });

  final int? itemId, localSourceId;
  final String targetName;

  static _LocalArrival? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final targetName = _safeArrivalText(raw['target_name']);
    final itemId = _optPosInt(raw['item_id']);
    final srcId = _optPosInt(raw['local_source_id']);
    if (targetName.isEmpty && itemId == null && srcId == null) return null;
    return _LocalArrival(itemId: itemId, localSourceId: srcId, targetName: targetName);
  }
}

class _CompletedWork {
  const _CompletedWork({
    required this.number,
    required this.title,
    required this.updatedAt,
    required this.cloud,
    required this.local,
  });

  final String number, title, updatedAt;
  final List<_CloudArrival> cloud;
  final List<_LocalArrival> local;

  String get displayTitle =>
      title.isNotEmpty ? title : (number.isNotEmpty ? number : '已完成作品');

  static _CompletedWork? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final cloud = <_CloudArrival>[];
    if (raw['cloud'] is List) {
      for (final c in raw['cloud'] as List) {
        final parsed = _CloudArrival.fromJson(c);
        if (parsed != null) cloud.add(parsed);
      }
    }
    final local = <_LocalArrival>[];
    if (raw['local'] is List) {
      for (final l in raw['local'] as List) {
        final parsed = _LocalArrival.fromJson(l);
        if (parsed != null) local.add(parsed);
      }
    }
    if (cloud.isEmpty && local.isEmpty) return null;
    return _CompletedWork(
      number: _safeArrivalText(raw['number']),
      title: _safeArrivalText(raw['title']),
      updatedAt: '${raw['updated_at'] ?? ''}'.trim(),
      cloud: List<_CloudArrival>.unmodifiable(cloud),
      local: List<_LocalArrival>.unmodifiable(local),
    );
  }
}

class ArrivalFileButton extends StatelessWidget {
  const ArrivalFileButton(this.number, this.source, this.label, {super.key});
  final String number;
  final int? source;
  final String label;

  @override
  Widget build(BuildContext context) {
    final id = source;
    if (id == null || id <= 0 || number.isEmpty) return const SizedBox.shrink();
    return TextButton(
      onPressed: () {
        if (!AveraAppScope.of(context).isLoggedIn) return;
        Navigator.of(context).push(MaterialPageRoute<void>(
          builder: (_) => DetailPage(canonicalKey: number, focusSourceId: id),
        ));
      },
      child: Text(label),
    );
  }
}

class CompletedArrivalsPage extends StatefulWidget {
  const CompletedArrivalsPage({super.key});

  @override
  State<CompletedArrivalsPage> createState() => _CompletedArrivalsPageState();
}

class _CompletedArrivalsPageState extends State<CompletedArrivalsPage>
    with WidgetsBindingObserver {
  String _sessionKey = '';
  int _seq = 0, _offset = 0, _total = 0;
  bool _loading = true;
  String? _err;
  List<_CompletedWork> _items = const [];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final key = _arrivalsSessionKeyOf(app);
    final authed = app.isLoggedIn && app.api.hasAuth;
    if (key == _sessionKey) return;
    _sessionKey = key;
    _seq++;
    _offset = 0;
    _total = 0;
    _items = const [];
    _err = authed ? null : '请先登录后查看已完成记录';
    _loading = authed;
    if (authed) unawaited(_load(fromLifecycle: true));
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _seq++;
      if (mounted && _loading) setState(() => _loading = false);
    }
  }

  @override
  void dispose() {
    _seq++;
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  bool _sameSession(String captured) {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && app.api.hasAuth && _arrivalsSessionKeyOf(app) == captured;
  }

  Future<void> _load({bool silent = false, bool fromLifecycle = false}) async {
    final app = AveraAppScope.of(context);
    final captured = _sessionKey;
    final seq = ++_seq;
    if (!app.isLoggedIn || !app.api.hasAuth) {
      if (!fromLifecycle && mounted) {
        setState(() {
          _items = const [];
          _total = 0;
          _loading = false;
          _err = '请先登录后查看已完成记录';
        });
      }
      return;
    }
    if (!fromLifecycle && !silent && mounted) {
      setState(() {
        _loading = true;
        _err = null;
      });
    }
    try {
      final data = await app.api.getJson(
        '/api/v1/downloads/completed',
        query: {'offset': '$_offset', 'limit': '$_kCompletedPageSize'},
      );
      if (!mounted || seq != _seq || !_sameSession(captured)) return;
      final rawItems = data['items'];
      if (rawItems is! List) {
        setState(() {
          _items = const [];
          _total = 0;
          _loading = false;
          _err = '当前服务端暂不支持按作品查看已完成记录';
        });
        return;
      }
      final parsed = rawItems
          .map(_CompletedWork.fromJson)
          .whereType<_CompletedWork>()
          .toList(growable: false);
      final total = data['total'] is num ? (data['total'] as num).toInt() : parsed.length;
      if (parsed.isEmpty && _offset > 0 && total > 0 && _offset >= total) {
        _offset = ((total - 1) ~/ _kCompletedPageSize) * _kCompletedPageSize;
        await _load(silent: true);
        return;
      }
      setState(() {
        _items = parsed;
        _total = total < 0 ? 0 : total;
        _loading = false;
        _err = null;
      });
    } catch (e) {
      if (!mounted || seq != _seq || !_sameSession(captured)) return;
      final code = e is ApiException ? e.statusCode : 0;
      setState(() {
        if (code == 401 || code == 403) {
          _items = const [];
          _total = 0;
        }
        _loading = false;
        _err = code == 401
            ? '登录状态已失效，请重新登录'
            : (code == 403
                ? '当前账号暂不可查看已完成记录'
                : ((code == 404 || code == 405 || code == 501)
                    ? '当前服务端暂不支持按作品查看已完成记录'
                    : '暂时无法获取已完成记录，请刷新重试'));
      });
    }
  }

  void _goPage(int next) {
    if (_loading || next < 0 || next == _offset) return;
    setState(() => _offset = next);
    unawaited(_load());
  }

  @override
  Widget build(BuildContext context) {
    final pal = _arrivalsPaletteOf(context);
    final localTheme = Theme.of(context).copyWith(
      scaffoldBackgroundColor: AveraTokens.bgRoot,
      dividerColor: AveraTokens.stroke,
      colorScheme: Theme.of(context).colorScheme.copyWith(
        primary: pal.accent,
        onPrimary: pal.onAccent,
        surface: pal.card,
        onSurface: AveraTokens.textPrimary,
        outline: AveraTokens.strokeHi,
        outlineVariant: AveraTokens.stroke,
      ),
    );
    return Theme(
      data: localTheme,
      child: Scaffold(
        backgroundColor: AveraTokens.bgRoot,
        appBar: AppBar(
          backgroundColor: AveraTokens.bgRoot,
          surfaceTintColor: Colors.transparent,
          title: const Text('已完成', maxLines: 1, overflow: TextOverflow.ellipsis),
          actions: [
            IconButton(
              tooltip: '刷新',
              color: AveraTokens.textDim,
              onPressed: _loading ? null : () => _load(),
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        body: Column(
          children: [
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
            if (_err == null && (_total > _kCompletedPageSize || _offset > 0))
              _buildPager(pal),
          ],
        ),
      ),
    );
  }

  Widget _buildBody(AveraPalette pal) {
    if (_loading && _items.isEmpty) {
      return Center(child: CircularProgressIndicator(color: pal.accent));
    }
    if (_err != null) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 72, 24, 24),
        children: [
          Text(_err!, textAlign: TextAlign.center, style: const TextStyle(color: AveraTokens.textDim, fontSize: 13.5)),
          const SizedBox(height: 12),
          Center(
            child: OutlinedButton(
              style: OutlinedButton.styleFrom(
                backgroundColor: pal.cardHi,
                foregroundColor: AveraTokens.textPrimary,
                side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
              ),
              onPressed: _loading ? null : () => _load(),
              child: const Text('刷新'),
            ),
          ),
        ],
      );
    }
    if (_items.isEmpty) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(24, 72, 24, 24),
        children: const [
          Text('暂无已完成作品', textAlign: TextAlign.center, style: TextStyle(color: AveraTokens.textPrimary, fontSize: 15, fontWeight: FontWeight.w600)),
          SizedBox(height: 6),
          Text('云端完成、已入库与电脑/NAS 本地副本会按同一作品合并展示。', textAlign: TextAlign.center, style: TextStyle(color: AveraTokens.textDim, fontSize: 12.5)),
        ],
      );
    }
    return ListView.separated(
      physics: const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(12, 6, 12, 16),
      itemCount: _items.length,
      separatorBuilder: (_, __) => const SizedBox(height: 8),
      itemBuilder: (_, idx) => _buildWorkCard(pal, _items[idx]),
    );
  }

  Widget _buildWorkCard(AveraPalette pal, _CompletedWork work) {
    final timeText = _fmtArrivalTime(work.updatedAt);
    final hasIndexed = work.cloud.any((c) => c.isIndexed);
    final hasCloudDone = work.cloud.any((c) => c.isCloudDownloaded);
    final hasLocal = work.local.isNotEmpty;

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            work.displayTitle,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 14, fontWeight: FontWeight.w600),
          ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              if (work.number.isNotEmpty && work.number != work.displayTitle)
                _arrivalPill(work.number, pal.cardHi, pal.ink, border: AveraTokens.stroke),
              if (hasIndexed)
                _arrivalPill('已入库', pal.soft, pal.ink, border: pal.ink.withValues(alpha: 0.3)),
              if (hasCloudDone)
                _arrivalPill('云端已完成', pal.cardHi, pal.accent2, border: AveraTokens.strokeHi),
              if (hasLocal)
                _arrivalPill('本地副本', pal.soft, pal.ink, border: pal.ink.withValues(alpha: 0.3)),
              if (timeText.isNotEmpty)
                Text(timeText, style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
            ],
          ),
          for (final c in work.cloud) _buildCloudLine(pal, c, work.number),
          for (final l in work.local) _buildLocalLine(pal, l, work.number),
        ],
      ),
    );
  }

  Widget _buildCloudLine(AveraPalette pal, _CloudArrival c, String number) {
    final intent = c.intent;
    final statusLabel = c.alreadyPresent
        ? '片库已有'
        : (c.isIndexed ? '已入库' : (c.state == 'downloaded' ? '云端完成' : '云端记录'));
    final folder = intent == null ? '' : _safeArrivalText(intent.folder);
    final destLabel = intent == null ? '' : _safeArrivalText(intent.destinationLabel);
    final purpose = intent == null ? '' : _safeArrivalText(intent.purpose);
    final service = _safeArrivalText(intent?.service).isNotEmpty
        ? _safeArrivalText(intent?.service)
        : c.provider;
    final lib = c.matchLibrary;
    final meta = <String>[
      statusLabel,
      if (service.isNotEmpty) service,
      if (lib.isNotEmpty) '片库：$lib',
      if (folder.isNotEmpty) folder else if (destLabel.isNotEmpty) destLabel,
      if (purpose.isNotEmpty) purpose,
    ].join(' · ');

    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            meta,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
          ),
          if (c.isIndexed && c.matchedItemId != null)
            ArrivalFileButton(number, c.matchedSourceId, '查看云端文件'),
          if (c.reason.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                c.reason,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildLocalLine(AveraPalette pal, _LocalArrival l, String number) {
    final text = l.targetName.isNotEmpty
        ? '本地副本（电脑 / NAS） · ${l.targetName}'
        : '本地副本（电脑 / NAS）';
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Row(
        children: [
          Icon(Icons.storage_rounded, size: 13.5, color: pal.ink),
          const SizedBox(width: 5),
          Expanded(
            child: Text(
              text,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          ),
          if (l.itemId != null) ArrivalFileButton(number, l.localSourceId, '查看本地文件'),
        ],
      ),
    );
  }

  Widget _buildPager(AveraPalette pal) {
    final pages = ((_total + _kCompletedPageSize - 1) ~/ _kCompletedPageSize).clamp(1, 999999);
    final page = (_offset ~/ _kCompletedPageSize) + 1;
    final btnStyle = OutlinedButton.styleFrom(
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );
    return SafeArea(
      top: false,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
        decoration: const BoxDecoration(border: Border(top: BorderSide(color: AveraTokens.stroke, width: 0.75))),
        child: Row(
          children: [
            OutlinedButton(
              style: btnStyle,
              onPressed: _offset > 0 && !_loading ? () => _goPage((_offset - _kCompletedPageSize).clamp(0, _total)) : null,
              child: const Text('上一页'),
            ),
            Expanded(
              child: Text(
                '$page / $pages 页',
                textAlign: TextAlign.center,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: AveraTokens.textDim, fontSize: 13),
              ),
            ),
            OutlinedButton(
              style: btnStyle,
              onPressed: _offset + _kCompletedPageSize < _total && !_loading ? () => _goPage(_offset + _kCompletedPageSize) : null,
              child: const Text('下一页'),
            ),
          ],
        ),
      ),
    );
  }
}

class _InboxDest {
  const _InboxDest({
    required this.key,
    required this.name,
    required this.label,
    required this.libraryId,
    required this.stale,
  });

  final String key, name, label;
  final int? libraryId;
  final bool stale;

  String get displayLabel => label.isNotEmpty ? label : key;

  static _InboxDest? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final key = '${raw['key'] ?? ''}'.trim();
    if (key.isEmpty) return null;
    return _InboxDest(
      key: key,
      name: _safeArrivalText(raw['name']),
      label: _safeArrivalText(raw['label']),
      libraryId: _optPosInt(raw['library_id']),
      stale: raw['stale'] == true,
    );
  }
}

class _InboxLibrary {
  const _InboxLibrary({required this.id, required this.name, required this.used});

  final int id;
  final String name;
  final bool used;

  static _InboxLibrary? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = _optPosInt(raw['id']);
    if (id == null) return null;
    final name = _safeArrivalText(raw['name']);
    return _InboxLibrary(id: id, name: name.isEmpty ? '片库 #$id' : name, used: raw['used'] == true);
  }
}

class _InboxMappingData {
  const _InboxMappingData({
    required this.revision,
    required this.destinations,
    required this.libraries,
  });

  final Object? revision;
  final List<_InboxDest> destinations;
  final List<_InboxLibrary> libraries;

  _InboxLibrary? libraryById(int? id) {
    if (id == null) return null;
    for (final l in libraries) {
      if (l.id == id) return l;
    }
    return null;
  }

  factory _InboxMappingData.fromJson(Map<String, dynamic> json) {
    final dests = <_InboxDest>[];
    if (json['destinations'] is List) {
      for (final d in json['destinations'] as List) {
        final parsed = _InboxDest.fromJson(d);
        if (parsed != null) dests.add(parsed);
      }
    }
    final libs = <_InboxLibrary>[];
    if (json['libraries'] is List) {
      for (final l in json['libraries'] as List) {
        final parsed = _InboxLibrary.fromJson(l);
        if (parsed != null) libs.add(parsed);
      }
    }
    final rawRev = json['revision'];
    final Object? rev = rawRev is String ? rawRev.trim() : rawRev;
    return _InboxMappingData(
      revision: rev,
      destinations: List<_InboxDest>.unmodifiable(dests),
      libraries: List<_InboxLibrary>.unmodifiable(libs),
    );
  }
}

class ProviderInboxMappingPage extends StatefulWidget {
  const ProviderInboxMappingPage({super.key, required this.provider});

  final DownloadProviderInfo provider;

  @override
  State<ProviderInboxMappingPage> createState() => _ProviderInboxMappingPageState();
}

class _ProviderInboxMappingPageState extends State<ProviderInboxMappingPage>
    with WidgetsBindingObserver {
  String _sessionKey = '';
  bool _appResumed = true;
  bool _accountSwitched = false;
  int _seq = 0;
  bool _loading = true, _busy = false, _conflict = false;
  String? _err;
  _InboxMappingData? _data;
  BuildContext? _openSheet;

  String get _path => '/api/v1/downloads/providers/${Uri.encodeComponent(widget.provider.id)}/inboxes';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final key = _arrivalsSessionKeyOf(app);
    final allowed = app.isLoggedIn && app.api.hasAuth && app.isAdmin;
    if (key == _sessionKey) return;
    final initial = _sessionKey.isEmpty;
    _sessionKey = key;
    _seq++;
    _dismissSheet();
    _data = null;
    _busy = false;
    _conflict = false;
    if (!allowed) {
      _accountSwitched = !initial;
      _loading = false;
      _err = '仅管理员可管理下载目录与片库关联';
      return;
    }
    if (!initial) {
      _accountSwitched = true;
      _loading = false;
      _err = '账号或会话已切换，请返回下载服务重新进入';
      return;
    }
    _err = null;
    _loading = true;
    unawaited(_load(fromLifecycle: true));
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    _appResumed = resumed;
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _seq++;
      _dismissSheet();
      if (mounted) {
        setState(() {
          _busy = false;
          _data = null;
          _conflict = false;
          _loading = false;
          _err = '应用已切后台，返回后请点击刷新重新加载';
        });
      }
    }
  }

  @override
  void dispose() {
    _seq++;
    _dismissSheet();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _dismissSheet() {
    final ctx = _openSheet;
    _openSheet = null;
    _removeRouteSafely(ctx);
  }

  bool _sameSession(String captured) {
    if (!mounted || _accountSwitched) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && app.api.hasAuth && app.isAdmin && _arrivalsSessionKeyOf(app) == captured;
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(msg)));
  }

  Future<void> _load({bool fromLifecycle = false}) async {
    if (_accountSwitched) return;
    final app = AveraAppScope.of(context);
    final captured = _sessionKey;
    final seq = ++_seq;
    if (!app.isLoggedIn || !app.api.hasAuth || !app.isAdmin) {
      if (!fromLifecycle && mounted) {
        setState(() {
          _data = null;
          _loading = false;
          _err = '仅管理员可管理下载目录与片库关联';
        });
      }
      return;
    }
    if (!fromLifecycle && mounted) {
      setState(() {
        _loading = true;
        _err = null;
        _conflict = false;
      });
    }
    try {
      final raw = await app.api.getJson(_path);
      if (!mounted || seq != _seq || !_sameSession(captured) || !_appResumed) return;
      setState(() {
        _data = _InboxMappingData.fromJson(raw);
        _loading = false;
        _conflict = false;
        _err = null;
      });
    } catch (e) {
      if (!mounted || seq != _seq || !_sameSession(captured)) return;
      final code = e is ApiException ? e.statusCode : 0;
      setState(() {
        _loading = false;
        _err = code == 401
            ? '登录状态已失效，请重新登录'
            : (code == 403
                ? '仅管理员可管理下载目录与片库关联'
                : ((code == 404 || code == 405 || code == 501)
                    ? '当前服务端暂不支持目录片库关联'
                    : '暂时无法获取关联配置，请刷新重试'));
      });
    }
  }

  Future<void> _pickLibrary(_InboxDest dest) async {
    final cur = _data;
    if (cur == null || _busy || _conflict || !_sameSession(_sessionKey) || !_appResumed) return;
    final captured = _sessionKey;
    final pal = _arrivalsPaletteOf(context);
    final result = await showModalBottomSheet<({bool apply, int? libraryId})>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: pal.bgRaised,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
      ),
      builder: (sheetCtx) {
        _openSheet = sheetCtx;
        final maxH = MediaQuery.sizeOf(sheetCtx).height * 0.8;
        return ConstrainedBox(
          constraints: BoxConstraints(maxHeight: maxH),
          child: Padding(
            padding: EdgeInsets.fromLTRB(16, 14, 16, 14 + MediaQuery.viewPaddingOf(sheetCtx).bottom),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        '关联片库 · ${dest.displayLabel}',
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                      ),
                    ),
                    IconButton(
                      tooltip: '关闭',
                      color: AveraTokens.textDim,
                      onPressed: () => Navigator.of(sheetCtx).pop(),
                      icon: const Icon(Icons.close, size: 20),
                    ),
                  ],
                ),
                const Text(
                  '仅匹配已有挂载片库，不会扫描或搬移文件；已被其他目录占用的片库暂不可选。',
                  style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                ),
                const SizedBox(height: 10),
                Flexible(
                  child: SingleChildScrollView(
                    child: Column(
                      children: [
                        if (dest.libraryId != null)
                          _libTile(
                            pal,
                            title: '取消关联',
                            subtitle: '不再将此目录匹配到片库',
                            selected: false,
                            disabled: false,
                            onTap: () => Navigator.of(sheetCtx).pop((apply: true, libraryId: null)),
                          ),
                        for (final lib in cur.libraries)
                          _libTile(
                            pal,
                            title: lib.name,
                            subtitle: lib.id == dest.libraryId
                                ? '当前已关联'
                                : (lib.used ? '已关联其他目录' : '可关联'),
                            selected: lib.id == dest.libraryId,
                            disabled: lib.used && lib.id != dest.libraryId,
                            onTap: (lib.used || lib.id == dest.libraryId)
                                ? null
                                : () => Navigator.of(sheetCtx).pop((apply: true, libraryId: lib.id)),
                          ),
                        if (cur.libraries.isEmpty)
                          const Padding(
                            padding: EdgeInsets.symmetric(vertical: 20),
                            child: Text('当前没有可关联的可见片库。', style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim)),
                          ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
    _openSheet = null;
    if (result == null || !result.apply || !_sameSession(captured) || !_appResumed) return;
    await _saveMapping(dest.key, result.libraryId, captured);
  }

  Widget _libTile(
    AveraPalette pal, {
    required String title,
    required String subtitle,
    required bool selected,
    required bool disabled,
    VoidCallback? onTap,
  }) =>
      Padding(
        padding: const EdgeInsets.only(bottom: 8),
        child: InkWell(
          onTap: disabled ? null : onTap,
          borderRadius: BorderRadius.circular(10),
          child: Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 9),
            decoration: BoxDecoration(
              color: selected ? pal.soft : pal.card,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(
                color: selected ? pal.ink.withValues(alpha: 0.42) : AveraTokens.stroke,
                width: 0.75,
              ),
            ),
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
                        style: TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                          color: disabled ? AveraTokens.textFaint : AveraTokens.textPrimary,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        subtitle,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 11.5,
                          color: selected ? pal.ink : AveraTokens.textDim,
                        ),
                      ),
                    ],
                  ),
                ),
                if (selected) Icon(Icons.check_circle, size: 18, color: pal.ink),
              ],
            ),
          ),
        ),
      );

  Future<void> _saveMapping(String key, int? libraryId, String captured) async {
    final cur = _data;
    if (cur == null || _busy || !_sameSession(captured) || !_appResumed) return;
    final seq = ++_seq;
    setState(() {
      _busy = true;
      _conflict = false;
    });
    try {
      final app = AveraAppScope.of(context);
      final raw = await app.api.postJson(
        _path,
        body: <String, dynamic>{
          'revision': cur.revision,
          'key': key,
          'library_id': libraryId,
        },
      );
      if (!mounted || seq != _seq || !_sameSession(captured) || !_appResumed) return;
      setState(() {
        _data = _InboxMappingData.fromJson(raw);
        _busy = false;
        _conflict = false;
      });
      _toast(libraryId == null ? '已取消片库关联' : '已更新片库关联');
    } catch (e) {
      if (!mounted || seq != _seq || !_sameSession(captured)) return;
      final code = e is ApiException ? e.statusCode : 0;
      setState(() {
        _busy = false;
        if (code == 409) _conflict = true;
      });
      _toast(code == 409
          ? '关联配置已更新，请先刷新后再修改'
          : (code == 400 || code == 422 ? '该片库暂不可关联，请刷新后核对' : '保存关联失败，请稍后重试'));
    }
  }

  @override
  Widget build(BuildContext context) {
    final pal = _arrivalsPaletteOf(context);
    final data = _data;
    final localTheme = Theme.of(context).copyWith(
      scaffoldBackgroundColor: AveraTokens.bgRoot,
      dividerColor: AveraTokens.stroke,
      colorScheme: Theme.of(context).colorScheme.copyWith(
        primary: pal.accent,
        onPrimary: pal.onAccent,
        surface: pal.card,
        onSurface: AveraTokens.textPrimary,
        outline: AveraTokens.strokeHi,
        outlineVariant: AveraTokens.stroke,
      ),
    );
    final secBtn = OutlinedButton.styleFrom(
      visualDensity: VisualDensity.compact,
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );

    return Theme(
      data: localTheme,
      child: Scaffold(
        backgroundColor: AveraTokens.bgRoot,
        appBar: AppBar(
          backgroundColor: AveraTokens.bgRoot,
          surfaceTintColor: Colors.transparent,
          title: const Text('关联片库', maxLines: 1, overflow: TextOverflow.ellipsis),
          actions: [
            IconButton(
              tooltip: '刷新',
              color: AveraTokens.textDim,
              onPressed: (_accountSwitched || _loading || _busy) ? null : () => _load(),
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        body: _loading && data == null
            ? Center(child: CircularProgressIndicator(color: pal.accent))
            : _err != null && data == null
                ? ListView(
                    padding: const EdgeInsets.fromLTRB(24, 72, 24, 24),
                    children: [
                      Text(_err!, textAlign: TextAlign.center, style: const TextStyle(fontSize: 13.5, color: AveraTokens.textDim)),
                      const SizedBox(height: 12),
                      Center(
                        child: OutlinedButton(
                          style: secBtn,
                          onPressed: _accountSwitched
                              ? () => Navigator.of(context).maybePop()
                              : (_loading ? null : () => _load()),
                          child: Text(_accountSwitched ? '返回' : '刷新'),
                        ),
                      ),
                    ],
                  )
                : data == null
                    ? const SizedBox.shrink()
                    : ListView(
                        padding: const EdgeInsets.fromLTRB(12, 8, 12, 24),
                        children: [
                          if (_busy)
                            Padding(
                              padding: const EdgeInsets.only(bottom: 8),
                              child: LinearProgressIndicator(
                                minHeight: 2,
                                backgroundColor: pal.cardHi,
                                valueColor: AlwaysStoppedAnimation<Color>(pal.accent),
                              ),
                            ),
                          Container(
                            padding: const EdgeInsets.all(11),
                            decoration: BoxDecoration(
                              color: pal.card,
                              borderRadius: BorderRadius.circular(10),
                              border: Border.all(color: AveraTokens.stroke, width: 0.75),
                            ),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  widget.provider.displayName,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                                ),
                                const SizedBox(height: 4),
                                const Text(
                                  '只匹配已有挂载片库，不扫描、不搬移文件。',
                                  style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                                ),
                              ],
                            ),
                          ),
                          if (_conflict) ...[
                            const SizedBox(height: 8),
                            Container(
                              padding: const EdgeInsets.all(10),
                              decoration: BoxDecoration(
                                color: AveraTokens.gold.withValues(alpha: 0.14),
                                borderRadius: BorderRadius.circular(10),
                                border: Border.all(color: AveraTokens.gold.withValues(alpha: 0.34), width: 0.75),
                              ),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  const Text('配置已有变动，请刷新核验后再保存。', style: TextStyle(fontSize: 12, color: AveraTokens.gold)),
                                  const SizedBox(height: 8),
                                  OutlinedButton(
                                    style: secBtn,
                                    onPressed: _loading ? null : () => _load(),
                                    child: const Text('刷新核验'),
                                  ),
                                ],
                              ),
                            ),
                          ],
                          const SizedBox(height: 10),
                          if (data.destinations.isEmpty)
                            const Padding(
                              padding: EdgeInsets.symmetric(vertical: 28),
                              child: Text('当前服务没有可关联的下载目录。', textAlign: TextAlign.center, style: TextStyle(fontSize: 13, color: AveraTokens.textDim)),
                            )
                          else
                            for (final dest in data.destinations) ...[
                              _destCard(pal, data, dest, secBtn),
                              const SizedBox(height: 8),
                            ],
                        ],
                      ),
      ),
    );
  }

  Widget _destCard(
    AveraPalette pal,
    _InboxMappingData data,
    _InboxDest dest,
    ButtonStyle secBtn,
  ) {
    final lib = data.libraryById(dest.libraryId);
    final boundText = lib != null
        ? '已关联片库：${lib.name}'
        : (dest.libraryId != null ? '已关联片库 #${dest.libraryId}' : '未关联片库');
    return Container(
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: dest.stale ? AveraTokens.gold.withValues(alpha: 0.34) : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                dest.displayLabel,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
              ),
              if (dest.stale)
                _arrivalPill(
                  '需核对',
                  AveraTokens.gold.withValues(alpha: 0.14),
                  AveraTokens.gold,
                  border: AveraTokens.gold.withValues(alpha: 0.34),
                ),
            ],
          ),
          if (dest.name.isNotEmpty) ...[
            const SizedBox(height: 3),
            Text(
              '云端目录：${dest.name}',
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          ],
          const SizedBox(height: 3),
          Text(
            boundText,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 12,
              color: dest.libraryId != null ? pal.ink : AveraTokens.textFaint,
            ),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            style: secBtn,
            onPressed: (_busy || _conflict) ? null : () => _pickLibrary(dest),
            icon: const Icon(Icons.link_rounded, size: 15),
            label: Text(dest.libraryId != null ? '更改关联' : '关联片库'),
          ),
        ],
      ),
    );
  }
}

class _TaskArrivalLibrary {
  const _TaskArrivalLibrary({
    required this.id,
    required this.name,
    required this.suggested,
  });

  final int id;
  final String name;
  final bool suggested;

  static _TaskArrivalLibrary? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = _optPosInt(raw['id']);
    if (id == null) return null;
    final name = _safeArrivalText(raw['name']);
    return _TaskArrivalLibrary(
      id: id,
      name: name.isEmpty ? '片库 #$id' : name,
      suggested: raw['suggested'] == true,
    );
  }
}

class _TaskArrivalOptions {
  const _TaskArrivalOptions({
    required this.revision,
    required this.folder,
    required this.count,
    required this.libraries,
  });

  final String revision;
  final String folder;
  final int count;
  final List<_TaskArrivalLibrary> libraries;

  int? get uniqueSuggestedId {
    int? found;
    for (final lib in libraries) {
      if (!lib.suggested) continue;
      if (found != null) return null;
      found = lib.id;
    }
    return found;
  }

  factory _TaskArrivalOptions.fromJson(Map<String, dynamic> json) {
    final libs = <_TaskArrivalLibrary>[];
    final seen = <int>{};
    if (json['libraries'] is List) {
      for (final raw in json['libraries'] as List) {
        final parsed = _TaskArrivalLibrary.fromJson(raw);
        if (parsed != null && seen.add(parsed.id)) libs.add(parsed);
      }
    }
    final rawCount = json['count'];
    final count = rawCount is num && rawCount > 0 ? rawCount.toInt() : 0;
    return _TaskArrivalOptions(
      revision: '${json['revision'] ?? ''}'.trim(),
      folder: _safeArrivalText(json['folder']),
      count: count,
      libraries: List<_TaskArrivalLibrary>.unmodifiable(libs),
    );
  }
}

/// Inline card library pairing for an admin's downloaded task awaiting mapping.
/// Loads options strictly on tap, marks only a unique suggestion without
/// auto-submitting, and clears transient state on account switch or occlusion.
class TaskArrivalPairBox extends StatefulWidget {
  const TaskArrivalPairBox({
    super.key,
    required this.taskId,
    required this.sessionKey,
    required this.onPaired,
    this.disabled = false,
  });

  final String taskId;
  final String sessionKey;
  final Future<void> Function() onPaired;
  final bool disabled;

  @override
  State<TaskArrivalPairBox> createState() => _TaskArrivalPairBoxState();
}

class _TaskArrivalPairBoxState extends State<TaskArrivalPairBox>
    with WidgetsBindingObserver {
  String _ownerKey = '';
  bool _appResumed = true;
  bool _open = false;
  bool _loading = false;
  bool _submitting = false;
  bool _stale = false;
  int _seq = 0;
  _TaskArrivalOptions? _options;
  int? _selectedLibId;
  String? _err;

  String get _path =>
      '/api/v1/downloads/tasks/${Uri.encodeComponent(widget.taskId)}/arrival';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  bool _isAllowed(AveraAppState app) =>
      app.isLoggedIn &&
      app.api.hasAuth &&
      app.isAdmin &&
      app.role.trim().toLowerCase() != 'demo';

  void _clearTransient({bool notify = true}) {
    _seq++;
    if (!_open &&
        !_loading &&
        !_submitting &&
        !_stale &&
        _options == null &&
        _selectedLibId == null &&
        _err == null) {
      return;
    }
    void reset() {
      _open = false;
      _loading = false;
      _submitting = false;
      _stale = false;
      _options = null;
      _selectedLibId = null;
      _err = null;
    }

    if (notify && mounted) {
      setState(reset);
    } else {
      reset();
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final key = _arrivalsSessionKeyOf(app);
    final visible = TickerMode.of(context);
    if (_ownerKey.isEmpty) {
      _ownerKey = key;
    }
    if (key != _ownerKey || !_isAllowed(app) || !visible) {
      _ownerKey = key;
      _clearTransient(notify: false);
    }
  }

  @override
  void didUpdateWidget(covariant TaskArrivalPairBox oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.sessionKey != widget.sessionKey || oldWidget.taskId != widget.taskId) {
      _clearTransient(notify: false);
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    if (!resumed) {
      _appResumed = false;
      _clearTransient();
    } else if (!_appResumed) {
      if (mounted) {
        setState(() => _appResumed = true);
      } else {
        _appResumed = true;
      }
    }
  }

  @override
  void dispose() {
    _seq++;
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  bool _sameSession(String capturedOwner, String capturedParentKey) {
    if (!mounted || !_appResumed || !TickerMode.of(context)) return false;
    if (widget.sessionKey != capturedParentKey) return false;
    final app = AveraAppScope.of(context);
    return _isAllowed(app) && _arrivalsSessionKeyOf(app) == capturedOwner;
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(msg)));
  }

  Future<void> _openAndLoad() async {
    if (widget.disabled || _loading || _submitting || !_appResumed) return;
    final app = AveraAppScope.of(context);
    if (!_isAllowed(app) || !TickerMode.of(context)) return;
    final capturedOwner = _arrivalsSessionKeyOf(app);
    final capturedParent = widget.sessionKey;
    final seq = ++_seq;
    setState(() {
      _open = true;
      _loading = true;
      _stale = false;
      _err = null;
      _selectedLibId = null;
    });
    try {
      final res = await app.api.getJson(_path);
      if (!mounted || seq != _seq || !_sameSession(capturedOwner, capturedParent)) return;
      final parsed = _TaskArrivalOptions.fromJson(res);
      if (parsed.revision.isEmpty) {
        setState(() {
          _options = null;
          _loading = false;
          _stale = true;
          _err = '当前关联状态已变化，请刷新队列核对。';
        });
        return;
      }
      setState(() {
        _options = parsed;
        _selectedLibId = null;
        _loading = false;
        _stale = false;
        _err = null;
      });
    } catch (e) {
      if (!mounted || seq != _seq || !_sameSession(capturedOwner, capturedParent)) return;
      final code = e is ApiException ? e.statusCode : 0;
      setState(() {
        _loading = false;
        _options = null;
        _selectedLibId = null;
        _stale = code == 404 || code == 409;
        _err = switch (code) {
          401 => '登录状态已失效，请重新登录。',
          403 => '仅管理员可设置片库关联。',
          404 || 409 => '该任务状态已变化或无需关联，请刷新队列核对。',
          _ => '暂时无法读取可选片库，请稍后重试。',
        };
      });
    }
  }

  Future<void> _confirmPair() async {
    final opts = _options;
    final libId = _selectedLibId;
    if (widget.disabled ||
        _loading ||
        _submitting ||
        !_appResumed ||
        opts == null ||
        opts.revision.isEmpty ||
        libId == null) {
      return;
    }
    final app = AveraAppScope.of(context);
    if (!_isAllowed(app) || !TickerMode.of(context)) return;
    final capturedOwner = _arrivalsSessionKeyOf(app);
    final capturedParent = widget.sessionKey;
    final seq = ++_seq;
    setState(() {
      _submitting = true;
      _err = null;
      _stale = false;
    });
    try {
      final res = await app.api.postJson(
        _path,
        body: <String, dynamic>{
          'revision': opts.revision,
          'library_id': libId,
          'confirm': true,
        },
      );
      if (!mounted || seq != _seq || !_sameSession(capturedOwner, capturedParent)) return;
      if (res['ok'] == true) {
        _clearTransient();
        _toast('已关联片库，后台将自动核对已索引文件');
        unawaited(widget.onPaired());
        return;
      }
      setState(() {
        _submitting = false;
        _stale = true;
        _err = '关联未生效，请刷新后核对。';
      });
    } catch (e) {
      if (!mounted || seq != _seq || !_sameSession(capturedOwner, capturedParent)) return;
      final code = e is ApiException ? e.statusCode : 0;
      setState(() {
        _submitting = false;
        _stale = code == 404 || code == 409;
        if (_stale) {
          _options = null;
          _selectedLibId = null;
        }
        _err = switch (code) {
          401 => '登录状态已失效，请重新登录。',
          403 => '仅管理员可设置片库关联。',
          404 || 409 => '关联状态已失效或被更新，请刷新队列后重新选择。',
          _ => '未确认关联结果，请刷新核对后再试。',
        };
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!_appResumed ||
        !TickerMode.of(context) ||
        !_isAllowed(app) ||
        widget.taskId.trim().isEmpty) {
      return const SizedBox.shrink();
    }
    final pal = _arrivalsPaletteOf(context);
    final secBtn = OutlinedButton.styleFrom(
      visualDensity: VisualDensity.compact,
      backgroundColor: pal.cardHi,
      foregroundColor: AveraTokens.textPrimary,
      side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
    );
    if (!_open) {
      return Align(
        alignment: Alignment.centerLeft,
        child: OutlinedButton.icon(
          style: OutlinedButton.styleFrom(
            visualDensity: VisualDensity.compact,
            backgroundColor: AveraTokens.gold.withValues(alpha: 0.12),
            foregroundColor: AveraTokens.gold,
            side: BorderSide(color: AveraTokens.gold.withValues(alpha: 0.42), width: 0.75),
          ),
          onPressed: widget.disabled ? null : _openAndLoad,
          icon: const Icon(Icons.link_rounded, size: 15),
          label: const Text('选择关联片库'),
        ),
      );
    }

    final opts = _options;
    final uniqueSugId = opts?.uniqueSuggestedId;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Expanded(
                child: Text(
                  '选择关联片库',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
              ),
              TextButton(
                style: TextButton.styleFrom(
                  visualDensity: VisualDensity.compact,
                  foregroundColor: AveraTokens.textDim,
                ),
                onPressed: _submitting ? null : () => _clearTransient(),
                child: const Text('收起'),
              ),
            ],
          ),
          if (opts != null) ...[
            if (opts.folder.isNotEmpty || opts.count > 1)
              Padding(
                padding: const EdgeInsets.only(bottom: 4),
                child: Text(
                  <String>[
                    if (opts.folder.isNotEmpty) '文件夹：${opts.folder}',
                    if (opts.count > 1) '同目录 ${opts.count} 笔任务可沿用',
                  ].join(' · '),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 12, color: AveraTokens.textPrimary),
                ),
              ),
            const Text(
              '选定后供本人同一网盘同账号该文件夹沿用，后台自动核对已索引文件；不下载、不扫描、不影响原片。',
              style: TextStyle(fontSize: 11.5, color: AveraTokens.textDim, height: 1.4),
            ),
            const SizedBox(height: 8),
          ],
          if (_loading)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 10),
              child: Row(
                children: [
                  SizedBox(
                    width: 15,
                    height: 15,
                    child: CircularProgressIndicator(strokeWidth: 2, color: pal.accent),
                  ),
                  const SizedBox(width: 8),
                  const Expanded(
                    child: Text(
                      '正在读取可选片库…',
                      style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                    ),
                  ),
                ],
              ),
            )
          else if (_err != null) ...[
            Text(
              _err!,
              style: const TextStyle(fontSize: 12, color: AveraTokens.gold, height: 1.4),
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                if (!_stale)
                  OutlinedButton(
                    style: secBtn,
                    onPressed: _openAndLoad,
                    child: const Text('重试'),
                  ),
                OutlinedButton(
                  style: secBtn,
                  onPressed: () {
                    _clearTransient();
                    unawaited(widget.onPaired());
                  },
                  child: const Text('刷新队列'),
                ),
              ],
            ),
          ] else if (opts != null && opts.libraries.isEmpty) ...[
            const Text(
              '当前没有可关联的片库。请先在服务端为该网盘添加片库并完成索引，再回来重新读取。',
              style: TextStyle(fontSize: 12, color: AveraTokens.textDim, height: 1.4),
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                OutlinedButton(
                  style: secBtn,
                  onPressed: _openAndLoad,
                  child: const Text('重新读取'),
                ),
                OutlinedButton(
                  style: secBtn,
                  onPressed: () {
                    _clearTransient();
                    unawaited(widget.onPaired());
                  },
                  child: const Text('刷新队列'),
                ),
              ],
            ),
          ] else if (opts != null) ...[
            for (final lib in opts.libraries) ...[
              Container(
                margin: const EdgeInsets.only(bottom: 6),
                decoration: BoxDecoration(
                  color: _selectedLibId == lib.id ? pal.soft : pal.card,
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(
                    color: _selectedLibId == lib.id
                        ? pal.ink.withValues(alpha: 0.45)
                        : AveraTokens.stroke,
                    width: 0.75,
                  ),
                ),
                child: InkWell(
                  borderRadius: BorderRadius.circular(8),
                  onTap: _submitting
                      ? null
                      : () => setState(() {
                            _selectedLibId = lib.id;
                            _err = null;
                          }),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 8),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Padding(
                          padding: const EdgeInsets.only(top: 1),
                          child: Icon(
                            _selectedLibId == lib.id
                                ? Icons.radio_button_checked
                                : Icons.radio_button_unchecked,
                            size: 17,
                            color: _selectedLibId == lib.id ? pal.ink : AveraTokens.textDim,
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Wrap(
                            spacing: 6,
                            runSpacing: 4,
                            crossAxisAlignment: WrapCrossAlignment.center,
                            children: [
                              Text(
                                lib.name,
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 12.5,
                                  fontWeight: FontWeight.w500,
                                  color: AveraTokens.textPrimary,
                                ),
                              ),
                              if (uniqueSugId == lib.id)
                                _arrivalPill(
                                  '推荐',
                                  pal.soft,
                                  pal.ink,
                                  border: pal.ink.withValues(alpha: 0.35),
                                ),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ],
            const SizedBox(height: 4),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                FilledButton(
                  style: FilledButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    backgroundColor: pal.accent,
                    foregroundColor: pal.onAccent,
                    disabledBackgroundColor: pal.card,
                    disabledForegroundColor: AveraTokens.textFaint,
                  ),
                  onPressed: (_selectedLibId != null && !_submitting) ? _confirmPair : null,
                  child: Text(_submitting ? '保存中…' : '确认关联'),
                ),
                OutlinedButton(
                  style: secBtn,
                  onPressed: _submitting ? null : () => _clearTransient(),
                  child: const Text('取消'),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}
