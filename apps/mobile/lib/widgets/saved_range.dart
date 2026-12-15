import 'package:flutter/material.dart';
import '../core/api_client.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'glass_kit.dart';

typedef SavedRangeAliveCheck = bool Function();

final RegExp _kExactFileKeyRe = RegExp(r'^f([1-9]\d*)$');
final RegExp _kDigitsRe = RegExp(r'^\d+$');

int? _strictInt(dynamic v) {
  if (v is int) return v;
  if (v is num && v.isFinite && v.toInt() == v) return v.toInt();
  return null;
}

/// Strictly parses `f123` into positive integer `123`. Returns null otherwise.
int? parseSavedRangeSourceId(String? rawFileKey) {
  final s = (rawFileKey ?? '').trim();
  final m = _kExactFileKeyRe.firstMatch(s);
  if (m == null) return null;
  final id = int.tryParse(m.group(1)!);
  return (id != null && id > 0) ? id : null;
}

/// Returns verified positive `source_id` for a [MediaSource], or null if ambiguous.
int? verifiedSourceIdFor(MediaSource source) {
  final parsed = parseSavedRangeSourceId(source.fileKey);
  if (parsed == null) return null;
  if (source.id > 0 && source.id != parsed) return null;
  return parsed;
}

String _pad2(int n) => n < 10 ? '0$n' : '$n';

/// Formats non-negative milliseconds as `MM:SS` or `HH:MM:SS` without rounding.
String formatSavedClockMs(int ms) {
  final totalSec = ms > 0 ? ms ~/ 1000 : 0;
  final h = totalSec ~/ 3600;
  final m = (totalSec % 3600) ~/ 60;
  final s = totalSec % 60;
  if (h > 0) return '${_pad2(h)}:${_pad2(m)}:${_pad2(s)}';
  return '${_pad2(m)}:${_pad2(s)}';
}

String formatSavedRangeMs(int startMs, int endMs) =>
    '${formatSavedClockMs(startMs)} - ${formatSavedClockMs(endMs)}';

/// Parses `MM:SS` or `HH:MM:SS` into non-negative milliseconds.
int? parseClockInputToMs(String raw) {
  final text = raw.trim();
  if (text.isEmpty) return null;
  final parts = text.split(':');
  if (parts.length != 2 && parts.length != 3) return null;
  if (parts.any((p) => p.length > 4)) return null;
  for (final p in parts) {
    if (!_kDigitsRe.hasMatch(p)) return null;
  }
  if (parts.length == 2) {
    final m = int.tryParse(parts[0]);
    final s = int.tryParse(parts[1]);
    if (m == null || s == null || m < 0 || s < 0 || s >= 60) return null;
    return (m * 60 + s) * 1000;
  }
  final h = int.tryParse(parts[0]);
  final m = int.tryParse(parts[1]);
  final s = int.tryParse(parts[2]);
  if (h == null || m == null || s == null) return null;
  if (h < 0 || m < 0 || m >= 60 || s < 0 || s >= 60) return null;
  return (h * 3600 + m * 60 + s) * 1000;
}

String mapSavedRangeError(Object err, {bool forTargetLookup = false}) {
  if (err is ApiException) {
    final c = err.statusCode;
    if (c == 401) return '登录状态已失效，请重新登录后再试。';
    if (c == 403) return '当前账号无权执行该操作，请核对账号权限。';
    if (c == 404) {
      return forTargetLookup
          ? '未找到该影片的版本信息，请刷新页面并核对后再试。'
          : '未找到对应影片或版本，请刷新页面并核对后再试。';
    }
    if (c == 405 || c == 501) return '当前服务端版本暂不支持该收藏功能，请升级后再试。';
    if (c == 408 || c == 504) return '请求超时，请检查网络后重试。';
    if (c == 409) return '章节或片源状态已变化，请刷新页面并核对后再试。';
    if (c == 400 || c == 422) return '提交的版本或起止时间无效，请核对后重试。';
    if (c == 429) return '操作过于频繁，请稍后再试。';
    if (c >= 500) return '服务端暂时繁忙，请稍后重试。';
  }
  return forTargetLookup ? '暂时无法确认章节所属版本，请检查网络后重试。' : '收藏失败，请检查网络后重试。';
}

class SavedRangeBookmarkResult {
  const SavedRangeBookmarkResult({
    required this.created,
    required this.id,
    required this.playlistId,
    required this.name,
    required this.kind,
    required this.sourceId,
    required this.ms,
    required this.endMs,
  });

  final bool created;
  final int id;
  final int playlistId;
  final String name;
  final String kind;
  final int sourceId;
  final int ms;
  final int endMs;

  String get rangeText => formatSavedRangeMs(ms, endMs);

  String get confirmationMessage {
    final listName = name.trim();
    if (created) {
      return listName.isNotEmpty
          ? '已收藏到「$listName」（$rangeText）'
          : '已收藏片段（$rangeText）';
    }
    return listName.isNotEmpty
        ? '已在「$listName」中收藏（$rangeText）'
        : '该区间已收藏（$rangeText）';
  }
}

class SavedRangeOutcome {
  const SavedRangeOutcome.ok(this.result)
    : errorMessage = '',
      isConflict = false,
      isAuthError = false,
      cancelled = false;

  const SavedRangeOutcome.error(
    this.errorMessage, {
    this.isConflict = false,
    this.isAuthError = false,
  }) : result = null,
       cancelled = false;

  const SavedRangeOutcome.cancelled()
    : result = null,
      errorMessage = '',
      isConflict = false,
      isAuthError = false,
      cancelled = true;

  final SavedRangeBookmarkResult? result;
  final String errorMessage;
  final bool isConflict;
  final bool isAuthError;
  final bool cancelled;

  bool get isOk => result != null;
}

class SavedRangeTargetLookup {
  const SavedRangeTargetLookup({
    this.sourceId,
    this.errorMessage = '',
    this.isConflict = false,
    this.isAuthError = false,
    this.stale = false,
  });

  final int? sourceId;
  final String errorMessage;
  final bool isConflict;
  final bool isAuthError;
  final bool stale;

  bool get hasError => errorMessage.isNotEmpty;
}

class SavedRangeSourceOption {
  const SavedRangeSourceOption({
    required this.source,
    required this.sourceId,
    required this.isCached,
  });

  final MediaSource source;
  final int sourceId;
  final bool isCached;
}

/// Calls `GET /api/v1/memories/{itemId}/chapter-target` on explicit user press.
Future<SavedRangeTargetLookup> fetchChapterTargetSourceId({
  required AveraApiClient api,
  required int itemId,
  required SavedRangeAliveCheck isAlive,
}) async {
  if (!isAlive()) return const SavedRangeTargetLookup(stale: true);
  if (!api.hasAuth) {
    return const SavedRangeTargetLookup(
      errorMessage: '请先登录后再收藏章节。',
      isAuthError: true,
    );
  }
  if (itemId <= 0) {
    return const SavedRangeTargetLookup(errorMessage: '影片信息尚未就绪，请刷新页面后重试。');
  }
  final reqSession = api.sessionKey;
  try {
    final res = await api.getJson(
      '/api/v1/memories/$itemId/chapter-target',
      timeout: const Duration(seconds: 10),
    );
    if (!isAlive() || api.sessionKey != reqSession || !api.hasAuth) {
      return const SavedRangeTargetLookup(stale: true);
    }
    if (res['file_key'] is! String) {
      return const SavedRangeTargetLookup(errorMessage: '服务端返回异常，请稍后重试。');
    }
    final rawKey =
        res['file_key'] is String ? (res['file_key'] as String).trim() : '';
    final sid = parseSavedRangeSourceId(rawKey);
    if (rawKey.isNotEmpty && sid == null) {
      return const SavedRangeTargetLookup(errorMessage: '版本信息已变化，请刷新页面。');
    }
    return SavedRangeTargetLookup(sourceId: sid);
  } catch (err) {
    if (!isAlive() || api.sessionKey != reqSession) {
      return const SavedRangeTargetLookup(stale: true);
    }
    final code = err is ApiException ? err.statusCode : 0;
    return SavedRangeTargetLookup(
      errorMessage: mapSavedRangeError(err, forTargetLookup: true),
      isConflict: code == 409,
      isAuthError: code == 401 || code == 403,
    );
  }
}

/// Calls `POST /api/v1/memories/{itemId}/bookmarks` and strictly verifies server response.
Future<SavedRangeOutcome> saveRangeBookmark({
  required AveraApiClient api,
  required int itemId,
  required String kind,
  required int sourceId,
  required int startMs,
  required int endMs,
  required SavedRangeAliveCheck isAlive,
}) async {
  if (!isAlive()) return const SavedRangeOutcome.cancelled();
  if (!api.hasAuth) {
    return const SavedRangeOutcome.error('请先登录后再收藏。', isAuthError: true);
  }
  if (itemId <= 0) {
    return const SavedRangeOutcome.error('影片信息尚未就绪，请刷新页面后重试。');
  }
  if (kind != 'chapter' && kind != 'segment') {
    return const SavedRangeOutcome.error('收藏类型无效。');
  }
  if (sourceId <= 0) {
    return const SavedRangeOutcome.error('未确认原版本文件，无法收藏。');
  }
  if (startMs < 0 || endMs <= startMs) {
    return const SavedRangeOutcome.error('起止时间无效，终点须晚于起点。');
  }

  final reqSession = api.sessionKey;
  try {
    final res = await api.postJson(
      '/api/v1/memories/$itemId/bookmarks',
      body: {
        'kind': kind,
        'source_id': sourceId,
        'start_ms': startMs,
        'end_ms': endMs,
      },
      timeout: const Duration(seconds: 15),
    );
    if (!isAlive() || api.sessionKey != reqSession || !api.hasAuth) {
      return const SavedRangeOutcome.cancelled();
    }
    final ok = res['ok'] == true;
    final created = res['created'];
    final id = _strictInt(res['id']);
    final playlistId = _strictInt(res['playlist_id']);
    final name = res['name'] is String ? (res['name'] as String).trim() : '';
    final rKind = res['kind'] is String ? (res['kind'] as String).trim() : '';
    final rSourceId = _strictInt(res['source_id']);
    final rMs = _strictInt(res['ms']);
    final rEndMs = _strictInt(res['end_ms']);
    if (!ok ||
        created is! bool ||
        id == null ||
        id <= 0 ||
        playlistId == null ||
        playlistId <= 0 ||
        rKind != kind ||
        rSourceId == null ||
        rSourceId != sourceId ||
        rMs == null ||
        rEndMs == null ||
        rMs < 0 ||
        rEndMs <= rMs ||
        rMs != startMs ||
        rEndMs != endMs) {
      return const SavedRangeOutcome.error(
        '服务端未确认收藏结果，请刷新页面并核对后再试。',
        isConflict: true,
      );
    }
    return SavedRangeOutcome.ok(
      SavedRangeBookmarkResult(
        created: created,
        id: id,
        playlistId: playlistId,
        name: name,
        kind: rKind,
        sourceId: rSourceId,
        ms: rMs,
        endMs: rEndMs,
      ),
    );
  } catch (err) {
    if (!isAlive() || api.sessionKey != reqSession) {
      return const SavedRangeOutcome.cancelled();
    }
    final code = err is ApiException ? err.statusCode : 0;
    return SavedRangeOutcome.error(
      mapSavedRangeError(err),
      isConflict: code == 409,
      isAuthError: code == 401 || code == 403,
    );
  }
}

/// Next-step sheet for unavailable files, permission issues, conflicts, or service errors.
Future<String?> showSavedRangeNoticeSheet({
  required BuildContext context,
  required String title,
  required String message,
  String? primaryLabel,
  String? primaryAction,
  String? secondaryLabel,
  String? secondaryAction,
}) {
  return showModalBottomSheet<String>(
    context: context,
    backgroundColor: Colors.transparent,
    isScrollControlled: true,
    builder: (ctx) {
      final pal = AveraThemeScope.paletteOf(ctx);
      return Container(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(ctx).height * 0.75,
        ),
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 14),
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
        ),
        child: SafeArea(
          top: false,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  style: const TextStyle(
                    fontSize: 15.5,
                    fontWeight: FontWeight.bold,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  message,
                  style: const TextStyle(
                    fontSize: 12.5,
                    height: 1.5,
                    color: AveraTokens.textDim,
                  ),
                ),
                const SizedBox(height: 14),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    if (primaryLabel != null && primaryAction != null)
                      GlassCapsule(
                        label: primaryLabel,
                        active: true,
                        padH: 14,
                        padV: 8,
                        onTap: () => Navigator.of(ctx).pop(primaryAction),
                      ),
                    if (secondaryLabel != null && secondaryAction != null)
                      GlassCapsule(
                        label: secondaryLabel,
                        padH: 14,
                        padV: 8,
                        onTap: () => Navigator.of(ctx).pop(secondaryAction),
                      ),
                    GlassCapsule(
                      label: '取消',
                      dim: true,
                      padH: 14,
                      padV: 8,
                      onTap: () => Navigator.of(ctx).pop(),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      );
    },
  );
}

/// Explicit playable version chooser when `chapter-target` returns empty `file_key`.
Future<SavedRangeSourceOption?> showChapterVersionPickerSheet({
  required BuildContext context,
  required String chapterTitle,
  required int startMs,
  required int endMs,
  required List<SavedRangeSourceOption> options,
  required SavedRangeAliveCheck isAlive,
}) {
  return showModalBottomSheet<SavedRangeSourceOption>(
    context: context,
    backgroundColor: Colors.transparent,
    isScrollControlled: true,
    builder: (ctx) {
      if (!isAlive()) return const _ExpiredRangeSheet();
      final pal = AveraThemeScope.paletteOf(ctx);
      final rangeText = formatSavedRangeMs(startMs, endMs);
      final hasPartOptions = options.any(
        (o) => o.source.isPart || o.source.sourceTitle.trim().isNotEmpty,
      );
      final allPartOptions =
          hasPartOptions && options.every((o) => o.source.isPart);
      return Container(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(ctx).height * 0.82,
        ),
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 12),
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
        ),
        child: SafeArea(
          top: false,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(
                      hasPartOptions
                          ? (allPartOptions ? '选择本章所属分段' : '选择本章所属分段或版本')
                          : '选择本章所属版本',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.bold,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  GlassCapsule(
                    label: '取消',
                    dim: true,
                    fontSize: 11.5,
                    padH: 10,
                    padV: 5,
                    onTap: () => Navigator.of(ctx).pop(),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Text(
                chapterTitle.trim().isNotEmpty
                    ? '「${chapterTitle.trim()}」 · $rangeText'
                    : '章节区间：$rangeText',
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12,
                  color: pal.ink,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
              const SizedBox(height: 4),
              Text(
                hasPartOptions
                    ? '各段或各版文件可能不同，请按段号、文件名和时长核对。'
                    : '各版剪辑可能不同，请按片名和时长核对。',
                style: const TextStyle(
                  fontSize: 11.5,
                  height: 1.4,
                  color: AveraTokens.textDim,
                ),
              ),
              const SizedBox(height: 10),
              Flexible(
                child: ListView.separated(
                  shrinkWrap: true,
                  itemCount: options.length,
                  separatorBuilder: (_, _) => const SizedBox(height: 8),
                  itemBuilder: (_, i) {
                    final opt = options[i];
                    final src = opt.source;
                    final sourceTitle = src.displaySourceTitle;
                    final shortName = src.shortFileName;
                    final fallbackTitle = src.fileKey.trim().isNotEmpty
                        ? src.fileKey.trim()
                        : '文件 #${opt.sourceId}';
                    final primaryTitle = sourceTitle.isNotEmpty
                        ? sourceTitle
                        : (shortName.isNotEmpty ? shortName : fallbackTitle);
                    final fileHint = sourceTitle.isNotEmpty &&
                            shortName.isNotEmpty &&
                            shortName != sourceTitle
                        ? shortName
                        : '';
                    final durText =
                        src.durationSec > 0
                            ? '时长 ${formatSavedClockMs(src.durationSec * 1000)}'
                            : ((src.isPart ||
                                    sourceTitle.isNotEmpty ||
                                    hasPartOptions)
                                ? '时长未知'
                                : '时长未提供');
                    final metaParts = <String>[
                      durText,
                      src.isOnline ? '在线' : (opt.isCached ? '已缓存' : '可用'),
                      if (src.libraryName.trim().isNotEmpty &&
                          !RegExp(r'[\\/\r\n]').hasMatch(src.libraryName))
                        src.libraryName.trim(),
                      if (src.versionTags.isNotEmpty) src.versionTags.join(' '),
                    ];
                    return Material(
                      color: pal.card,
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(12),
                        side: const BorderSide(color: AveraTokens.stroke),
                      ),
                      clipBehavior: Clip.antiAlias,
                      child: InkWell(
                        onTap: () => Navigator.of(ctx).pop(opt),
                        child: Padding(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 12,
                            vertical: 10,
                          ),
                          child: Row(
                            children: [
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      primaryTitle,
                                      maxLines: 2,
                                      overflow: TextOverflow.ellipsis,
                                      style: const TextStyle(
                                        fontSize: 13,
                                        fontWeight: FontWeight.w600,
                                        color: AveraTokens.textPrimary,
                                      ),
                                    ),
                                    if (fileHint.isNotEmpty) ...[
                                      const SizedBox(height: 2),
                                      Text(
                                        fileHint,
                                        maxLines: 2,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(
                                          fontSize: 11.5,
                                          color: AveraTokens.textDim,
                                        ),
                                      ),
                                    ],
                                    const SizedBox(height: 3),
                                    Text(
                                      metaParts.join(' · '),
                                      style: const TextStyle(
                                        fontSize: 11,
                                        color: AveraTokens.textDim,
                                        fontFeatures: [
                                          FontFeature.tabularFigures(),
                                        ],
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                              const SizedBox(width: 8),
                              Icon(
                                Icons.bookmark_add_outlined,
                                size: 20,
                                color: pal.ink,
                              ),
                            ],
                          ),
                        ),
                      ),
                    );
                  },
                ),
              ),
            ],
          ),
        ),
      );
    },
  );
}

class _ExpiredRangeSheet extends StatelessWidget {
  const _ExpiredRangeSheet();

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: Center(
        heightFactor: 2,
        child: GlassCapsule(
          label: '账号或版本已变化，返回重选',
          onTap: () => Navigator.of(context).maybePop(),
        ),
      ),
    );
  }
}

/// Player segment confirm / custom range editor sheet.
Future<SavedRangeBookmarkResult?> showSegmentBookmarkSheet({
  required BuildContext context,
  required int initialStartMs,
  required int initialEndMs,
  required int durationMs,
  required String versionLabel,
  bool isPart = false,
  bool hasSourceTitle = false,
  required int Function() readCurrentMs,
  required Future<SavedRangeOutcome> Function(int startMs, int endMs) onSubmit,
  required SavedRangeAliveCheck isAlive,
}) {
  return showModalBottomSheet<SavedRangeBookmarkResult>(
    context: context,
    backgroundColor: Colors.transparent,
    isScrollControlled: true,
    builder:
        (ctx) => _SegmentBookmarkSheet(
          initialStartMs: initialStartMs,
          initialEndMs: initialEndMs,
          durationMs: durationMs,
          versionLabel: versionLabel,
          isPart: isPart,
          hasSourceTitle: hasSourceTitle,
          readCurrentMs: readCurrentMs,
          onSubmit: onSubmit,
          isAlive: isAlive,
        ),
  );
}

class _SegmentBookmarkSheet extends StatefulWidget {
  const _SegmentBookmarkSheet({
    required this.initialStartMs,
    required this.initialEndMs,
    required this.durationMs,
    required this.versionLabel,
    this.isPart = false,
    this.hasSourceTitle = false,
    required this.readCurrentMs,
    required this.onSubmit,
    required this.isAlive,
  });

  final int initialStartMs;
  final int initialEndMs;
  final int durationMs;
  final String versionLabel;
  final bool isPart;
  final bool hasSourceTitle;
  final int Function() readCurrentMs;
  final Future<SavedRangeOutcome> Function(int startMs, int endMs) onSubmit;
  final SavedRangeAliveCheck isAlive;

  @override
  State<_SegmentBookmarkSheet> createState() => _SegmentBookmarkSheetState();
}

class _SegmentBookmarkSheetState extends State<_SegmentBookmarkSheet> {
  late final TextEditingController _startCtrl;
  late final TextEditingController _endCtrl;
  int? _startMs;
  int? _endMs;
  bool _submitting = false;
  String _errorText = '';

  @override
  void initState() {
    super.initState();
    _startMs = widget.initialStartMs < 0 ? 0 : widget.initialStartMs;
    _endMs = widget.initialEndMs < 0 ? 0 : widget.initialEndMs;
    _startCtrl = TextEditingController(text: formatSavedClockMs(_startMs!));
    _endCtrl = TextEditingController(text: formatSavedClockMs(_endMs!));
  }

  @override
  void dispose() {
    _startCtrl.dispose();
    _endCtrl.dispose();
    super.dispose();
  }

  int _clampMs(int ms) {
    if (ms < 0) return 0;
    if (widget.durationMs > 0 && ms > widget.durationMs) {
      return widget.durationMs;
    }
    return ms;
  }

  void _setStart(int ms) {
    final next = _clampMs(ms);
    setState(() {
      _startMs = next;
      _startCtrl.text = formatSavedClockMs(next);
      _errorText = '';
    });
  }

  void _setEnd(int ms) {
    final next = _clampMs(ms);
    setState(() {
      _endMs = next;
      _endCtrl.text = formatSavedClockMs(next);
      _errorText = '';
    });
  }

  String _validationError() {
    final s = _startMs;
    final e = _endMs;
    if (s == null || e == null) {
      return '时间格式请用 MM:SS 或 HH:MM:SS';
    }
    if (s < 0 || e <= s) {
      return '终点时间须晚于起点时间';
    }
    if (widget.durationMs > 0 && e > widget.durationMs) {
      return widget.isPart
          ? '终点超过了当前分段的时长'
          : (widget.hasSourceTitle ? '终点超过了当前文件的时长' : '终点超过了当前版本的时长');
    }
    return '';
  }

  Future<void> _submit() async {
    if (_submitting) return;
    if (!widget.isAlive()) {
      if (mounted) Navigator.of(context).pop();
      return;
    }
    final err = _validationError();
    if (err.isNotEmpty) {
      setState(() => _errorText = err);
      return;
    }
    final s = _startMs!;
    final e = _endMs!;
    setState(() {
      _submitting = true;
      _errorText = '';
    });
    final outcome = await widget.onSubmit(s, e);
    if (!mounted) return;
    if (outcome.cancelled || !widget.isAlive()) {
      Navigator.of(context).pop();
      return;
    }
    if (outcome.isOk) {
      Navigator.of(context).pop(outcome.result);
      return;
    }
    setState(() {
      _submitting = false;
      _errorText = outcome.errorMessage;
    });
  }

  Widget _timeRow({
    required String label,
    required TextEditingController ctrl,
    required int? currentMs,
    required ValueChanged<String> onChanged,
    required ValueChanged<int> onAdjust,
    required VoidCallback onNow,
    required AveraPalette pal,
  }) {
    return Container(
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.stroke),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Text(
                label,
                style: const TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: AveraTokens.textPrimary,
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: TextField(
                  controller: ctrl,
                  enabled: !_submitting,
                  keyboardType: TextInputType.datetime,
                  onChanged: onChanged,
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                    fontFeatures: [FontFeature.tabularFigures()],
                  ),
                  decoration: const InputDecoration(
                    isDense: true,
                    border: InputBorder.none,
                    hintText: 'MM:SS',
                    hintStyle: TextStyle(
                      fontSize: 12.5,
                      color: AveraTokens.textFaint,
                    ),
                    contentPadding: EdgeInsets.symmetric(vertical: 4),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              GlassCapsule(
                label: '-5s',
                fontSize: 11,
                padH: 8,
                padV: 4,
                onTap:
                    _submitting
                        ? null
                        : () => onAdjust((currentMs ?? 0) - 5000),
              ),
              GlassCapsule(
                label: '+5s',
                fontSize: 11,
                padH: 8,
                padV: 4,
                onTap:
                    _submitting
                        ? null
                        : () => onAdjust((currentMs ?? 0) + 5000),
              ),
              GlassCapsule(
                label: '取当前',
                fontSize: 11,
                padH: 8,
                padV: 4,
                onTap: _submitting ? null : onNow,
              ),
            ],
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (!widget.isAlive()) return const _ExpiredRangeSheet();
    final pal = AveraThemeScope.paletteOf(context);
    final bottomInset = MediaQuery.viewInsetsOf(context).bottom;
    final validation = _validationError();
    final canSubmit = !_submitting && validation.isEmpty;

    return Padding(
      padding: EdgeInsets.only(bottom: bottomInset),
      child: Container(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(context).height * 0.88,
        ),
        padding: const EdgeInsets.fromLTRB(16, 14, 16, 14),
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
        ),
        child: SafeArea(
          top: false,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    const Expanded(
                      child: Text(
                        '收藏片段',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.bold,
                          color: AveraTokens.textPrimary,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    GlassCapsule(
                      label: '取消',
                      dim: true,
                      fontSize: 11.5,
                      padH: 10,
                      padV: 5,
                      onTap: () => Navigator.of(context).pop(),
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                Text(
                  '${widget.isPart ? '当前分段' : (widget.hasSourceTitle ? '当前播放' : '当前版本')}：${widget.versionLabel}${widget.durationMs > 0 ? ' · 总长 ${formatSavedClockMs(widget.durationMs)}' : ((widget.isPart || widget.hasSourceTitle) ? ' · 时长未知' : '')}',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 11.5,
                    color: AveraTokens.textDim,
                    fontFeatures: [FontFeature.tabularFigures()],
                  ),
                ),
                const SizedBox(height: 10),
                _timeRow(
                  label: '起点',
                  ctrl: _startCtrl,
                  currentMs: _startMs,
                  onChanged:
                      (v) => setState(() {
                        _startMs = parseClockInputToMs(v);
                        _errorText = '';
                      }),
                  onAdjust: _setStart,
                  onNow: () => _setStart(widget.readCurrentMs()),
                  pal: pal,
                ),
                const SizedBox(height: 8),
                _timeRow(
                  label: '终点',
                  ctrl: _endCtrl,
                  currentMs: _endMs,
                  onChanged:
                      (v) => setState(() {
                        _endMs = parseClockInputToMs(v);
                        _errorText = '';
                      }),
                  onAdjust: _setEnd,
                  onNow: () => _setEnd(widget.readCurrentMs()),
                  pal: pal,
                ),
                const SizedBox(height: 8),
                Text(
                  validation.isEmpty
                      ? '收藏区间：${formatSavedRangeMs(_startMs!, _endMs!)}'
                      : validation,
                  style: TextStyle(
                    fontSize: 12,
                    color: validation.isEmpty ? pal.ink : AveraTokens.gold,
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
                if (_errorText.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 8,
                    ),
                    decoration: BoxDecoration(
                      color: pal.card,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(
                        color: AveraTokens.danger.withValues(alpha: 0.6),
                        width: 0.75,
                      ),
                    ),
                    child: Text(
                      _errorText,
                      style: const TextStyle(
                        fontSize: 11.5,
                        height: 1.4,
                        color: AveraTokens.danger,
                      ),
                    ),
                  ),
                ],
                const SizedBox(height: 12),
                Row(
                  children: [
                    Expanded(
                      child: Opacity(
                        opacity: canSubmit ? 1.0 : 0.55,
                        child: GlassPrimaryButton(
                          label:
                              _submitting
                                  ? '收藏中…'
                                  : (_errorText.isNotEmpty ? '重试收藏' : '确认收藏'),
                          height: 40,
                          busy: _submitting,
                          onTap: canSubmit ? _submit : null,
                        ),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
