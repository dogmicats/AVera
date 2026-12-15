import 'dart:async';
import 'package:flutter/material.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'ambient_backdrop.dart';
import 'glass_kit.dart';
import 'saved_range.dart';

const String _kLocalCopiesBase = '/api/v1/local-copies';
const Duration _kPollInterval = Duration(seconds: 5);
const int _kDefaultMaxChoices = 1024;
const int _kManagePageSize = 100;

String _scopeKeyFor(AveraAppState app) =>
    '${app.isLoggedIn ? 1 : 0}|${app.isAdmin ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

String _str(dynamic raw) => raw is String ? raw.trim() : '';

int? _intOf(dynamic raw) {
  if (raw is int) return raw;
  if (raw is num && raw.isFinite && raw.toInt() == raw) return raw.toInt();
  if (raw is String) return int.tryParse(raw.trim());
  return null;
}

int? _posInt(dynamic raw) {
  final v = _intOf(raw);
  return (v != null && v > 0) ? v : null;
}

int? _nonNegInt(dynamic raw) {
  final v = _intOf(raw);
  return (v != null && v >= 0) ? v : null;
}

List<String> _strListOf(dynamic raw) {
  if (raw is! List) return const [];
  final out = <String>[];
  for (final e in raw) {
    final s = e is String ? e.trim() : '';
    if (s.isNotEmpty && !out.contains(s)) out.add(s);
  }
  return out;
}

List<Map<String, dynamic>> _mapListOf(dynamic raw) {
  if (raw is! List) return const [];
  return raw.whereType<Map>().map((e) => Map<String, dynamic>.from(e)).toList();
}

final RegExp _kUnsafePathOrSecretRe = RegExp(
  r'([a-zA-Z]:\\|\\\\|/(?:mnt|volume\d*|data|srv|home|Users|var|etc|tmp|root)/|https?://|smb://|webdav://|ftp://|\b\d{1,3}(?:\.\d{1,3}){3}\b|token|secret|password|apikey|api_key|authorization|bearer|cookie|traceback|exception|stack\s*trace|socketexception|formatexception|sqlite|errno|oserror|null check)',
  caseSensitive: false,
);

String _sanitizeLabel(String raw, {String fallback = ''}) {
  final s = raw.trim().replaceAll(RegExp(r'[\r\n\t]+'), ' ');
  if (s.isEmpty) return fallback;
  if (RegExp(r'[\\/<>]').hasMatch(s) || _kUnsafePathOrSecretRe.hasMatch(s)) {
    return fallback;
  }
  return s.length > 96 ? '${s.substring(0, 96)}…' : s;
}

String _sanitizeMessage(dynamic raw, {String fallback = ''}) {
  final s = _str(raw).replaceAll(RegExp(r'[\r\n\t]+'), ' ');
  if (s.isEmpty) return fallback;
  if (s.length > 120) return fallback;
  if (RegExp(r'[\\/<>]').hasMatch(s) || _kUnsafePathOrSecretRe.hasMatch(s)) {
    return fallback;
  }
  if (!RegExp(r'[\u4e00-\u9fff]').hasMatch(s)) {
    return fallback;
  }
  return s;
}

String _mapApiError(
  Object err, {
  String fallback = '请求失败，请检查网络后重试。',
  String unsupportedText = '当前服务端版本暂不支持此功能，请升级后再试。',
}) {
  if (err is ApiException) {
    final c = err.statusCode;
    if (c == 401) return '登录状态已失效，请重新登录后再试。';
    if (c == 403) return '当前账号无管理员权限执行此操作。';
    if (c == 404 || c == 405 || c == 501) return unsupportedText;
    if (c == 408 || c == 504) return '请求超时，请检查网络后重试。';
    if (c == 409) return '片源或任务状态已变化，请刷新后核对。';
    if (c == 400 || c == 422) return '提交的参数已过期或无效，请刷新后重试。';
    if (c == 429) return '操作过于频繁，请稍后再试。';
    if (c >= 500) return '服务端暂时繁忙，请稍后重试。';
  }
  return fallback;
}

bool _isUnsupportedStatus(Object err, {bool includeBadRequest = false}) {
  if (err is! ApiException) return false;
  final c = err.statusCode;
  if (c == 404 || c == 405 || c == 501) return true;
  if (includeBadRequest && (c == 400 || c == 422)) return true;
  return false;
}

String _formatUpdatedAt(String raw) {
  final s = raw.trim();
  if (s.isEmpty) return '';
  final dt = DateTime.tryParse(s)?.toLocal();
  if (dt == null) return '';
  final now = DateTime.now();
  final hh = dt.hour.toString().padLeft(2, '0');
  final mm = dt.minute.toString().padLeft(2, '0');
  if (dt.year == now.year && dt.month == now.month && dt.day == now.day) {
    return '更新于 $hh:$mm';
  }
  return '更新于 ${dt.month}/${dt.day} $hh:$mm';
}

String _formatPartLabel({int? partGroup, int? partNumber, int? partCount}) {
  if (partNumber == null || partNumber <= 0) return '';
  final seg =
      partCount != null && partCount > 1
          ? '第 $partNumber/$partCount 段'
          : '第 $partNumber 段';
  if (partGroup != null && partGroup > 1) {
    return '第 $partGroup 组 · $seg';
  }
  return seg;
}

class LocalCopyTarget {
  const LocalCopyTarget({
    required this.libraryKey,
    required this.name,
    this.freeBytes,
  });

  final String libraryKey;
  final String name;
  final int? freeBytes;

  factory LocalCopyTarget.fromJson(Map<String, dynamic> j) {
    final key = _str(j['library_key'] ?? j['key']);
    final rawName = _str(j['name'] ?? j['label']);
    final name = _sanitizeLabel(rawName, fallback: '本地片库');
    final free = _nonNegInt(j['free_bytes'] ?? j['available_bytes']);
    return LocalCopyTarget(libraryKey: key, name: name, freeBytes: free);
  }
}

class LocalCopySource {
  const LocalCopySource({
    required this.sourceId,
    this.fileKey = '',
    this.filename = '',
    this.sourceTitle = '',
    this.label = '',
    this.libraryKey = '',
    this.libraryName = '',
    this.sizeBytes,
    this.canCopyFlag = false,
    this.reason = '',
    this.choice = '',
    this.targetKeys = const [],
    this.isLocal = false,
    this.usesNetwork = false,
    this.partGroup,
    this.partNumber,
    this.partCount,
  });

  final int sourceId;
  final String fileKey;
  final String filename;
  final String sourceTitle;
  final String label;
  final String libraryKey;
  final String libraryName;
  final int? sizeBytes;
  final bool canCopyFlag;
  final String reason;
  final String choice;
  final List<String> targetKeys;
  final bool isLocal;
  final bool usesNetwork;
  final int? partGroup;
  final int? partNumber;
  final int? partCount;

  bool get isPart => partNumber != null && partNumber! > 0;

  bool get hasKnownSize => sizeBytes != null && sizeBytes! > 0;

  bool canSaveTo(String targetKey) =>
      canCopyFlag &&
      sourceId > 0 &&
      choice.isNotEmpty &&
      targetKey.isNotEmpty &&
      targetKeys.contains(targetKey);

  bool get canSaveAny =>
      canCopyFlag && sourceId > 0 && choice.isNotEmpty && targetKeys.isNotEmpty;

  String get displayTitle {
    final st = _sanitizeLabel(sourceTitle);
    if (st.isNotEmpty) return st;
    final pl = _formatPartLabel(
      partGroup: partGroup,
      partNumber: partNumber,
      partCount: partCount,
    );
    if (pl.isNotEmpty) return pl;
    final lb = _sanitizeLabel(label);
    if (lb.isNotEmpty) return lb;
    if (filename.isNotEmpty) return filename;
    return '版本 #$sourceId';
  }

  String get secondaryFileHint {
    if (filename.isEmpty) return '';
    return filename == displayTitle ? '' : filename;
  }

  factory LocalCopySource.fromJson(
    Map<String, dynamic> j, {
    bool defaultCanCopyIfChoice = false,
  }) {
    final sid =
        _posInt(j['source_id'] ?? j['id']) ??
        parseSavedRangeSourceId(_str(j['file_key'])) ??
        0;
    final fk = _str(j['file_key']);
    final leaf = mediaDisplayName(
      _str(j['filename'] ?? j['file_name'] ?? j['name']),
    );
    final choice = _str(j['choice']);
    final targetKeys = _strListOf(j['target_keys']);
    final bool canCopy;
    if (j['can_save'] is bool) {
      canCopy = j['can_save'] as bool;
    } else if (j['can_copy'] is bool) {
      canCopy = j['can_copy'] as bool;
    } else if (j['copyable'] is bool) {
      canCopy = j['copyable'] as bool;
    } else if (j['eligible'] is bool) {
      canCopy = j['eligible'] as bool;
    } else {
      canCopy =
          defaultCanCopyIfChoice && choice.isNotEmpty && targetKeys.isNotEmpty;
    }
    final size = _posInt(j['size_bytes'] ?? j['file_size'] ?? j['size']);
    final provider = _str(j['provider']).toLowerCase();
    final isLocal =
        j['kind'] == 'local' ||
        j['is_local'] == true ||
        j['already_local'] == true ||
        provider == 'local';
    final usesNet =
        j['is_cloud'] == true ||
        j['is_remote'] == true ||
        j['remote'] == true ||
        j['uses_network'] == true ||
        (provider.isNotEmpty && provider != 'local') ||
        !isLocal;
    return LocalCopySource(
      sourceId: sid,
      fileKey: fk.isNotEmpty ? fk : (sid > 0 ? 'f$sid' : ''),
      filename: leaf,
      sourceTitle: _str(j['source_title']),
      label: _str(j['label'] ?? j['version_label']),
      libraryKey: _str(j['library_key']),
      libraryName: _sanitizeLabel(_str(j['library_name'])),
      sizeBytes: size,
      canCopyFlag: canCopy,
      reason: _sanitizeMessage(
        j['reason'] ??
            j['blocked_reason'] ??
            j['ineligible_reason'] ??
            j['status_reason'] ??
            j['message'],
      ),
      choice: choice,
      targetKeys: targetKeys,
      isLocal: isLocal,
      usesNetwork: usesNet,
      partGroup: _posInt(j['part_group']),
      partNumber: _posInt(j['part_number']),
      partCount: _posInt(j['part_count']),
    );
  }
}

class LocalCopyJob {
  const LocalCopyJob({
    required this.jobId,
    this.itemId = 0,
    this.sourceId = 0,
    this.number = '',
    this.title = '',
    this.sourceTitle = '',
    this.filename = '',
    this.sourceLibraryName = '',
    this.targetLibraryKey = '',
    this.targetLibraryName = '',
    this.state = '',
    this.copiedBytes = 0,
    this.totalBytes = 0,
    this.progressOverride,
    this.resumeBytes = 0,
    this.canPause = false,
    this.pausing = false,
    this.canRetry = false,
    this.canDiscard = false,
    this.verifyOnly = false,
    this.updatedAt = '',
    this.message = '',
    this.partGroup,
    this.partNumber,
    this.partCount,
  });

  final String jobId;
  final int itemId;
  final int sourceId;
  final String number;
  final String title;
  final String sourceTitle;
  final String filename;
  final String sourceLibraryName;
  final String targetLibraryKey;
  final String targetLibraryName;
  final String state;
  final int copiedBytes;
  final int totalBytes;
  final double? progressOverride;
  final int resumeBytes;
  final bool canPause;
  final bool pausing;
  final bool canRetry;
  final bool canDiscard;
  final bool verifyOnly;
  final String updatedAt;
  final String message;
  final int? partGroup;
  final int? partNumber;
  final int? partCount;

  bool get isActive =>
      state == 'queued' ||
      state == 'copying' ||
      state == 'checking' ||
      state == 'indexing' ||
      pausing;

  bool get isFinished => state == 'ready';

  double? get progressRatio {
    if (totalBytes > 0) {
      return (copiedBytes / totalBytes).clamp(0.0, 1.0);
    }
    return progressOverride;
  }

  String get stateLabel {
    if (pausing) return '正在暂停';
    switch (state) {
      case 'queued':
        return '排队中';
      case 'copying':
        return '复制中';
      case 'checking':
        return '核对中';
      case 'indexing':
        return '入库中';
      case 'ready':
        return '已完成';
      case 'failed':
        return '失败';
      case 'paused':
        return '已暂停';
      default:
        return '处理中';
    }
  }

  String get workHeading {
    final n = _sanitizeLabel(number);
    final t = _sanitizeLabel(title);
    if (n.isNotEmpty && t.isNotEmpty) return '$n · $t';
    if (t.isNotEmpty) return t;
    if (n.isNotEmpty) return n;
    return itemId > 0 ? '影片 #$itemId' : '本地保存任务';
  }

  String get versionDisplay {
    final st = _sanitizeLabel(sourceTitle);
    if (st.isNotEmpty) return st;
    final pl = _formatPartLabel(
      partGroup: partGroup,
      partNumber: partNumber,
      partCount: partCount,
    );
    if (pl.isNotEmpty) return pl;
    if (filename.isNotEmpty) return filename;
    return sourceId > 0 ? '版本 #$sourceId' : '';
  }

  factory LocalCopyJob.fromJson(Map<String, dynamic> j) {
    final copied =
        _nonNegInt(
          j['bytes_done'] ??
              j['copied_bytes'] ??
              j['bytes_copied'] ??
              j['done_bytes'],
        ) ??
        0;
    final total =
        _nonNegInt(j['total_bytes'] ?? j['size_bytes'] ?? j['bytes_total']) ??
        0;
    double? prog;
    final rawProg = j['progress'] ?? j['ratio'];
    if (rawProg is num && rawProg.isFinite && rawProg >= 0) {
      final d = rawProg.toDouble();
      prog = (d > 1.0 ? d / 100.0 : d).clamp(0.0, 1.0);
    }
    return LocalCopyJob(
      jobId: _str(j['job_id'] ?? j['id']),
      itemId: _nonNegInt(j['item_id']) ?? 0,
      sourceId: _nonNegInt(j['source_id']) ?? 0,
      number: _str(j['number'] ?? j['item_number']),
      title: _str(j['title'] ?? j['item_title']),
      sourceTitle: _str(j['source_title'] ?? j['version_label'] ?? j['label']),
      filename: mediaDisplayName(
        _str(j['filename'] ?? j['source_filename'] ?? j['file_name']),
      ),
      sourceLibraryName: _sanitizeLabel(
        _str(j['source_library_name'] ?? j['library_name']),
      ),
      targetLibraryKey: _str(j['target_library_key'] ?? j['target_key']),
      targetLibraryName: _sanitizeLabel(
        _str(j['target_library_name'] ?? j['target_name']),
        fallback: '本地片库',
      ),
      state: _str(j['state'] ?? j['status']).toLowerCase(),
      copiedBytes: copied,
      totalBytes: total,
      progressOverride: prog,
      resumeBytes: _nonNegInt(j['resume_bytes']) ?? 0,
      canPause: j['can_pause'] == true,
      pausing: j['pausing'] == true,
      canRetry: j['can_retry'] == true,
      canDiscard: j['can_discard'] == true,
      verifyOnly: j['verify_only'] == true,
      updatedAt: _str(j['updated_at'] ?? j['created_at']),
      message: _sanitizeMessage(j['message'] ?? j['error'] ?? j['detail']),
      partGroup: _posInt(j['part_group']),
      partNumber: _posInt(j['part_number']),
      partCount: _posInt(j['part_count']),
    );
  }
}

class LocalCopyCounts {
  const LocalCopyCounts({
    this.all = 0,
    this.active = 0,
    this.attention = 0,
    this.ready = 0,
  });

  final int all;
  final int active;
  final int attention;
  final int ready;

  factory LocalCopyCounts.fromJson(
    dynamic raw, {
    List<LocalCopyJob> fallbackJobs = const [],
  }) {
    if (raw is Map) {
      return LocalCopyCounts(
        all: _nonNegInt(raw['all']) ?? fallbackJobs.length,
        active:
            _nonNegInt(raw['active']) ??
            fallbackJobs.where((j) => j.isActive).length,
        attention:
            _nonNegInt(raw['attention']) ??
            fallbackJobs
                .where((j) => j.state == 'paused' || j.state == 'failed')
                .length,
        ready:
            _nonNegInt(raw['ready']) ??
            fallbackJobs.where((j) => j.state == 'ready').length,
      );
    }
    return LocalCopyCounts(
      all: fallbackJobs.length,
      active: fallbackJobs.where((j) => j.isActive).length,
      attention:
          fallbackJobs
              .where((j) => j.state == 'paused' || j.state == 'failed')
              .length,
      ready: fallbackJobs.where((j) => j.state == 'ready').length,
    );
  }
}

class LocalCopyItemData {
  const LocalCopyItemData({
    required this.canManage,
    required this.sources,
    required this.targets,
    required this.jobs,
  });

  final bool canManage;
  final List<LocalCopySource> sources;
  final List<LocalCopyTarget> targets;
  final List<LocalCopyJob> jobs;

  factory LocalCopyItemData.fromJson(Map<String, dynamic> j) {
    return LocalCopyItemData(
      canManage: j['can_manage'] == true,
      sources:
          _mapListOf(
            j['sources'],
          ).map(LocalCopySource.fromJson).where((s) => s.sourceId > 0).toList(),
      targets:
          _mapListOf(j['targets'])
              .map(LocalCopyTarget.fromJson)
              .where((t) => t.libraryKey.isNotEmpty)
              .toList(),
      jobs:
          _mapListOf(j['jobs'])
              .map(LocalCopyJob.fromJson)
              .where((job) => job.jobId.isNotEmpty)
              .toList(),
    );
  }
}

class LocalCopyListData {
  const LocalCopyListData({
    required this.canManage,
    required this.jobs,
    required this.counts,
    required this.hasMore,
    required this.targets,
    required this.hasTargetsField,
  });

  final bool canManage;
  final List<LocalCopyJob> jobs;
  final LocalCopyCounts counts;
  final bool hasMore;
  final List<LocalCopyTarget> targets;
  final bool hasTargetsField;

  factory LocalCopyListData.fromJson(Map<String, dynamic> j) {
    final jobs =
        _mapListOf(j['jobs'] ?? j['items'])
            .map(LocalCopyJob.fromJson)
            .where((job) => job.jobId.isNotEmpty)
            .toList();
    final hasTargets = j['targets'] is List;
    return LocalCopyListData(
      canManage: j['can_manage'] == true,
      jobs: jobs,
      counts: LocalCopyCounts.fromJson(j['counts'], fallbackJobs: jobs),
      hasMore: j['has_more'] == true,
      targets:
          hasTargets
              ? _mapListOf(j['targets'])
                  .map(LocalCopyTarget.fromJson)
                  .where((t) => t.libraryKey.isNotEmpty)
                  .toList()
              : const [],
      hasTargetsField: hasTargets,
    );
  }
}

class LocalCopyBatchActor {
  const LocalCopyBatchActor({
    required this.id,
    required this.name,
    this.works = 0,
  });

  final int id;
  final String name;
  final int works;

  factory LocalCopyBatchActor.fromJson(Map<String, dynamic> j) {
    return LocalCopyBatchActor(
      id: _posInt(j['id']) ?? 0,
      name: _sanitizeLabel(_str(j['name']), fallback: '演员'),
      works: _nonNegInt(j['works']) ?? 0,
    );
  }
}

class LocalCopyBatchItem {
  const LocalCopyBatchItem({
    required this.itemId,
    required this.number,
    required this.title,
    required this.hasLocal,
    required this.sources,
  });

  final int itemId;
  final String number;
  final String title;
  final bool hasLocal;
  final List<LocalCopySource> sources;

  String get displayHeading {
    final n = _sanitizeLabel(number);
    final t = _sanitizeLabel(title);
    if (n.isNotEmpty && t.isNotEmpty) return '$n · $t';
    if (t.isNotEmpty) return t;
    if (n.isNotEmpty) return n;
    return '影片 #$itemId';
  }

  /// Returns unambiguous eligible sources for one-click auto-selection,
  /// or null if the work has a local copy already or has multiple cuts/groups.
  List<LocalCopySource>? unambiguousSourcesFor(String targetKey) {
    if (hasLocal) return null;
    final eligible = sources.where((s) => s.canSaveTo(targetKey)).toList();
    if (eligible.isEmpty) return null;
    if (eligible.length == 1) return eligible.first.isPart ? null : eligible;

    // Multiple files: ONLY unambiguous when they form one single complete
    // multi-part group (no alternate cuts, no multiple part groups).
    if (eligible.any((s) => !s.isPart)) return null;
    final groups = <int>{};
    final partNumbers = <int>{};
    int? expectedCount;
    for (final s in eligible) {
      if (s.partGroup == null) return null;
      groups.add(s.partGroup!);
      final pn = s.partNumber;
      if (pn == null || pn < 1 || pn > eligible.length || !partNumbers.add(pn)) {
        return null;
      }
      final pc = s.partCount;
      if (pc == null || pc != eligible.length) return null;
      if (expectedCount != null && expectedCount != pc) return null;
      expectedCount = pc;
    }
    if (groups.length != 1) return null;
    return eligible;
  }

  factory LocalCopyBatchItem.fromJson(Map<String, dynamic> j) {
    return LocalCopyBatchItem(
      itemId: _posInt(j['item_id'] ?? j['id']) ?? 0,
      number: _str(j['number']),
      title: _str(j['title']),
      hasLocal: j['has_local'] == true,
      sources:
          _mapListOf(j['sources'])
              .map(
                (m) =>
                    LocalCopySource.fromJson(m, defaultCanCopyIfChoice: true),
              )
              .where((s) => s.sourceId > 0)
              .toList(),
    );
  }
}

class LocalCopyBatchData {
  const LocalCopyBatchData({
    required this.canManage,
    required this.actors,
    required this.actor,
    required this.targets,
    required this.items,
    required this.matched,
    required this.total,
    required this.hasMore,
    required this.maxChoices,
  });

  final bool canManage;
  final List<LocalCopyBatchActor> actors;
  final LocalCopyBatchActor? actor;
  final List<LocalCopyTarget> targets;
  final List<LocalCopyBatchItem> items;
  final int matched;
  final int total;
  final bool hasMore;
  final int maxChoices;

  factory LocalCopyBatchData.fromJson(
    Map<String, dynamic> j, {
    required bool fallbackCanManage,
  }) {
    final rawActor = j['actor'];
    final actor =
        rawActor is Map
            ? LocalCopyBatchActor.fromJson(Map<String, dynamic>.from(rawActor))
            : null;
    final maxChoices = _posInt(j['max_choices']) ?? _kDefaultMaxChoices;
    return LocalCopyBatchData(
      canManage:
          j['can_manage'] is bool
              ? (j['can_manage'] as bool)
              : fallbackCanManage,
      actors:
          _mapListOf(
            j['actors'],
          ).map(LocalCopyBatchActor.fromJson).where((a) => a.id > 0).toList(),
      actor: (actor != null && actor.id > 0) ? actor : null,
      targets:
          _mapListOf(j['targets'])
              .map(LocalCopyTarget.fromJson)
              .where((t) => t.libraryKey.isNotEmpty)
              .toList(),
      items:
          _mapListOf(j['items'])
              .map(LocalCopyBatchItem.fromJson)
              .where((it) => it.itemId > 0)
              .toList(),
      matched: _nonNegInt(j['matched']) ?? 0,
      total: _nonNegInt(j['total']) ?? 0,
      hasMore: j['has_more'] == true,
      maxChoices: maxChoices,
    );
  }
}

class _SelectedBatchEntry {
  const _SelectedBatchEntry({
    required this.itemId,
    required this.workHeading,
    required this.hasLocal,
    required this.source,
  });

  final int itemId;
  final String workHeading;
  final bool hasLocal;
  final LocalCopySource source;
}

class _RejectedDetail {
  const _RejectedDetail({required this.label, required this.message});

  final String label;
  final String message;
}

class _BatchSubmitReceipt {
  const _BatchSubmitReceipt({
    required this.submitted,
    required this.existing,
    required this.rejected,
  });

  final int submitted;
  final int existing;
  final List<_RejectedDetail> rejected;
}

Color _jobStateColor(LocalCopyJob job, AveraPalette pal) {
  if (job.pausing) return AveraTokens.gold;
  switch (job.state) {
    case 'queued':
    case 'copying':
    case 'checking':
    case 'indexing':
    case 'ready':
      return pal.ink;
    case 'failed':
      return AveraTokens.danger;
    case 'paused':
      return AveraTokens.gold;
    default:
      return AveraTokens.textDim;
  }
}

Widget _noticeBox(
  String text, {
  required AveraPalette pal,
  bool isError = false,
  bool highlight = false,
}) {
  return Container(
    width: double.infinity,
    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
    decoration: BoxDecoration(
      color: pal.cardHi,
      borderRadius: BorderRadius.circular(10),
      border: Border.all(
        color:
            isError
                ? AveraTokens.danger.withValues(alpha: 0.6)
                : (highlight
                    ? pal.ink.withValues(alpha: 0.4)
                    : AveraTokens.stroke),
        width: 0.75,
      ),
    ),
    child: Text(
      text,
      style: TextStyle(
        fontSize: 11.5,
        height: 1.45,
        color:
            isError
                ? AveraTokens.danger
                : (highlight ? pal.ink : AveraTokens.textDim),
      ),
    ),
  );
}

Widget _noTargetGuidance(AveraPalette pal) {
  return _noticeBox(
    '当前没有可接收副本的本地片库。请由管理员前往「片源设置」为本地片库开启「接收本地副本」（移动端不会擅自创建或修改片库目录）。',
    pal: pal,
    highlight: true,
  );
}

Future<bool> _confirmDiscardJob(BuildContext context, LocalCopyJob job) async {
  final ok = await showDialog<bool>(
    context: context,
    builder: (ctx) {
      final pal = AveraThemeScope.paletteOf(ctx);
      final versionText = job.versionDisplay;
      return AlertDialog(
        backgroundColor: pal.bgRaised,
        title: const Text(
          '永久丢弃未完成任务？',
          style: TextStyle(
            fontSize: 16,
            fontWeight: FontWeight.bold,
            color: AveraTokens.textPrimary,
          ),
        ),
        content: Text(
          '将永久清除「${job.workHeading}${versionText.isNotEmpty ? ' · $versionText' : ''}」的未完成任务及其暂存文件，此操作不可恢复。\n\n原片文件会完整保留，不受影响。',
          style: const TextStyle(
            fontSize: 13,
            height: 1.5,
            color: AveraTokens.textDim,
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('取消'),
          ),
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            style: TextButton.styleFrom(foregroundColor: AveraTokens.danger),
            child: const Text('确认永久丢弃'),
          ),
        ],
      );
    },
  );
  return ok == true;
}

Widget _buildJobCard({
  required LocalCopyJob job,
  required AveraPalette pal,
  required bool canManage,
  required bool busy,
  bool showWorkHeading = true,
  bool selectable = false,
  bool selected = false,
  ValueChanged<bool>? onToggleSelect,
  VoidCallback? onPause,
  VoidCallback? onRetry,
  VoidCallback? onDiscard,
}) {
  final stateColor = _jobStateColor(job, pal);
  final ratio = job.progressRatio;
  final updatedText = _formatUpdatedAt(job.updatedAt);
  final versionText = job.versionDisplay;
  final fileHint =
      job.filename.isNotEmpty && job.filename != versionText
          ? job.filename
          : '';
  final bytesText =
      job.totalBytes > 0
          ? '${sizeText(job.copiedBytes)} / ${sizeText(job.totalBytes)}'
          : (job.copiedBytes > 0 ? '已复制 ${sizeText(job.copiedBytes)}' : '');
  final metaParts = <String>[
    if (job.sourceLibraryName.isNotEmpty) '来自 ${job.sourceLibraryName}',
    if (job.targetLibraryName.isNotEmpty) '存到 ${job.targetLibraryName}',
    if (bytesText.isNotEmpty) bytesText,
    if (updatedText.isNotEmpty) updatedText,
  ];
  final showPause = canManage && job.canPause && !job.pausing;
  final showRetry = canManage && job.canRetry && !job.pausing;
  final showDiscard = canManage && job.canDiscard && !job.pausing;

  return Container(
    width: double.infinity,
    margin: const EdgeInsets.only(bottom: 8),
    padding: const EdgeInsets.all(11),
    decoration: BoxDecoration(
      color: pal.card,
      borderRadius: BorderRadius.circular(12),
      border: Border.all(color: selected ? pal.ink : AveraTokens.stroke),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (selectable)
              Padding(
                padding: const EdgeInsets.only(right: 6),
                child: SizedBox(
                  width: 24,
                  height: 24,
                  child: Checkbox(
                    value: selected,
                    activeColor: pal.accent,
                    checkColor: pal.onAccent,
                    onChanged:
                        busy || onToggleSelect == null
                            ? null
                            : (v) => onToggleSelect(v == true),
                  ),
                ),
              ),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    showWorkHeading
                        ? job.workHeading
                        : (versionText.isNotEmpty
                            ? versionText
                            : job.workHeading),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                  if (showWorkHeading && versionText.isNotEmpty) ...[
                    const SizedBox(height: 2),
                    Text(
                      versionText,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  ],
                  if (fileHint.isNotEmpty) ...[
                    const SizedBox(height: 1),
                    Text(
                      fileHint,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 10.5,
                        color: AveraTokens.textFaint,
                      ),
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(width: 8),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2.5),
              decoration: BoxDecoration(
                color: stateColor.withValues(alpha: 0.16),
                borderRadius: BorderRadius.circular(8),
                border: Border.all(
                  color: stateColor.withValues(alpha: 0.45),
                  width: 0.6,
                ),
              ),
              child: Text(
                job.stateLabel,
                style: TextStyle(
                  fontSize: 10.5,
                  fontWeight: FontWeight.w600,
                  color: stateColor,
                ),
              ),
            ),
          ],
        ),
        if (metaParts.isNotEmpty) ...[
          const SizedBox(height: 5),
          Text(
            metaParts.join(' · '),
            style: const TextStyle(
              fontSize: 11,
              color: AveraTokens.textFaint,
              fontFeatures: [FontFeature.tabularFigures()],
            ),
          ),
        ],
        if (job.isActive) ...[
          const SizedBox(height: 7),
          ClipRRect(
            borderRadius: BorderRadius.circular(4),
            child: LinearProgressIndicator(
              value: ratio,
              minHeight: 4,
              color: pal.accent,
              backgroundColor: pal.cardHi,
            ),
          ),
        ],
        if (!job.isFinished && job.resumeBytes > 0) ...[
          const SizedBox(height: 5),
          Text(
            '已复制 ${sizeText(job.resumeBytes)}，可以从这里继续',
            style: TextStyle(
              fontSize: 11,
              height: 1.35,
              color: pal.ink,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
        ] else if ((job.state == 'paused' || job.state == 'failed') &&
            !job.verifyOnly &&
            job.resumeBytes == 0 &&
            job.canRetry) ...[
          const SizedBox(height: 5),
          const Text(
            '没有可用断点，需要从头复制',
            style: TextStyle(
              fontSize: 11,
              height: 1.35,
              color: AveraTokens.textFaint,
            ),
          ),
        ],
        if (job.message.isNotEmpty) ...[
          const SizedBox(height: 5),
          Text(
            job.message,
            maxLines: 3,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 11.5,
              height: 1.4,
              color:
                  job.state == 'failed'
                      ? AveraTokens.danger
                      : AveraTokens.textDim,
            ),
          ),
        ],
        if (showPause || showRetry || showDiscard) ...[
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              if (showPause)
                GlassCapsule(
                  label: busy ? '处理中…' : '暂停',
                  fontSize: 11,
                  padH: 10,
                  padV: 5,
                  dim: busy,
                  onTap: busy ? null : onPause,
                ),
              if (showRetry)
                GlassCapsule(
                  label:
                      busy
                          ? '处理中…'
                          : (job.verifyOnly
                              ? '重新核对'
                              : job.resumeBytes > 0
                              ? '继续复制'
                              : '重新复制'),
                  active: true,
                  fontSize: 11,
                  padH: 10,
                  padV: 5,
                  dim: busy,
                  onTap: busy ? null : onRetry,
                ),
              if (showDiscard)
                TextButton(
                  style: TextButton.styleFrom(
                    foregroundColor: AveraTokens.danger,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 5,
                    ),
                    minimumSize: const Size(0, 30),
                    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  ),
                  onPressed: busy ? null : onDiscard,
                  child: const Text('丢弃暂存', style: TextStyle(fontSize: 11.5)),
                ),
            ],
          ),
        ],
      ],
    ),
  );
}

LocalCopyJob? _extractJobFromResponse(Map<String, dynamic> res) {
  final nested = res['job'];
  if (nested is Map) {
    final job = LocalCopyJob.fromJson(Map<String, dynamic>.from(nested));
    if (job.jobId.isNotEmpty) return job;
  }
  if (res['job_id'] != null || res['id'] != null) {
    final job = LocalCopyJob.fromJson(res);
    if (job.jobId.isNotEmpty) return job;
  }
  return null;
}

/// Opens the admin-only item-scoped Local Copy bottom sheet for a film.
/// Returns `true` if any job was submitted or mutated during this sheet session.
Future<bool> showLocalCopyItemSheet({
  required BuildContext context,
  required int itemId,
  required String workTitle,
  String workNumber = '',
  int? initialSourceId,
}) async {
  final app = AveraAppScope.of(context);
  if (!app.isAdmin || !app.isLoggedIn || itemId <= 0) return false;
  var mutated = false;
  final changed = await showModalBottomSheet<bool>(
    context: context,
    backgroundColor: Colors.transparent,
    isScrollControlled: true,
    builder:
        (_) => _LocalCopyItemSheet(
          itemId: itemId,
          workTitle: workTitle,
          workNumber: workNumber,
          initialSourceId: initialSourceId,
          onMutated: () => mutated = true,
        ),
  );
  return mutated || changed == true;
}

class _LocalCopyItemSheet extends StatefulWidget {
  const _LocalCopyItemSheet({
    required this.itemId,
    required this.workTitle,
    required this.workNumber,
    this.initialSourceId,
    this.onMutated,
  });

  final int itemId;
  final String workTitle;
  final String workNumber;
  final int? initialSourceId;
  final VoidCallback? onMutated;

  @override
  State<_LocalCopyItemSheet> createState() => _LocalCopyItemSheetState();
}

class _LocalCopyItemSheetState extends State<_LocalCopyItemSheet>
    with WidgetsBindingObserver {
  bool _loading = true;
  bool _submitting = false;
  bool _changed = false;
  bool _unsupported = false;
  bool _routeCurrent = true;
  bool _appResumed = true;
  String _error = '';
  String _notice = '';
  bool _noticeIsError = false;
  String _loadedScope = '';
  int _loadSeq = 0;
  int _sessionGen = 0;
  final Set<String> _busyJobIds = <String>{};
  LocalCopyItemData? _data;
  int? _selectedSourceId;
  String _selectedTargetKey = '';
  Timer? _pollTimer;
  bool _pollInFlight = false;

  void _markMutated() {
    _changed = true;
    widget.onMutated?.call();
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _selectedSourceId = widget.initialSourceId;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _routeCurrent =
        (ModalRoute.of(context)?.isCurrent ?? true) &&
        TickerMode.valuesOf(context).enabled;
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKeyFor(app);
    if (_loadedScope.isEmpty) {
      _loadedScope = nextScope;
    } else if (_loadedScope != nextScope) {
      _invalidateSession(nextScope, app);
    }
    _syncPollTimer();
  }

  @override
  void didUpdateWidget(covariant _LocalCopyItemSheet oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.itemId != widget.itemId) {
      _loadSeq++;
      _sessionGen++;
      _pollTimer?.cancel();
      _pollTimer = null;
      _data = null;
      _busyJobIds.clear();
      _submitting = false;
      _selectedSourceId = widget.initialSourceId;
      _selectedTargetKey = '';
      _error = '';
      _notice = '';
      _unsupported = false;
      _loading = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    if (_appResumed == resumed) return;
    _appResumed = resumed;
    _syncPollTimer();
    if (resumed && _hasActiveJobs && !_pollInFlight) {
      unawaited(_load(silent: true));
    }
  }

  @override
  void dispose() {
    _loadSeq++;
    _sessionGen++;
    _pollTimer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _invalidateSession(String nextScope, AveraAppState app) {
    _loadedScope = nextScope;
    _loadSeq++;
    _sessionGen++;
    _pollTimer?.cancel();
    _pollTimer = null;
    _data = null;
    _busyJobIds.clear();
    _submitting = false;
    _selectedTargetKey = '';
    _notice = '';
    _error = app.isLoggedIn && app.isAdmin ? '' : '账号或服务会话已变化，当前操作已失效。';
    _loading = app.isLoggedIn && app.isAdmin;
    if (app.isLoggedIn && app.isAdmin) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    }
  }

  bool _isAlive(String expectedScope) {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn &&
        app.isAdmin &&
        _scopeKeyFor(app) == expectedScope &&
        _loadedScope == expectedScope;
  }

  bool get _hasActiveJobs => _data?.jobs.any((j) => j.isActive) ?? false;

  void _syncPollTimer() {
    final shouldPoll =
        mounted &&
        _routeCurrent &&
        _appResumed &&
        !_unsupported &&
        _data != null &&
        _hasActiveJobs;
    if (!shouldPoll) {
      _pollTimer?.cancel();
      _pollTimer = null;
      return;
    }
    _pollTimer ??= Timer.periodic(_kPollInterval, (_) {
      if (!mounted || !_routeCurrent || !_appResumed || _pollInFlight) return;
      if (!_hasActiveJobs) {
        _syncPollTimer();
        return;
      }
      unawaited(_load(silent: true));
    });
  }

  LocalCopySource? _currentSource(LocalCopyItemData data) {
    if (data.sources.isEmpty) return null;
    final wanted = _selectedSourceId;
    if (wanted != null && wanted > 0) {
      for (final s in data.sources) {
        if (s.sourceId == wanted) return s;
      }
    }
    for (final s in data.sources) {
      if (s.canSaveAny) return s;
    }
    return data.sources.first;
  }

  List<LocalCopyTarget> _targetsForSource(
    LocalCopyItemData data,
    LocalCopySource? source,
  ) {
    if (source == null || source.targetKeys.isEmpty) return const [];
    return data.targets
        .where((t) => source.targetKeys.contains(t.libraryKey))
        .toList();
  }

  void _reconcileSelections(LocalCopyItemData data) {
    final src = _currentSource(data);
    _selectedSourceId = src?.sourceId;
    final allowed = _targetsForSource(data, src);
    if (allowed.isEmpty) {
      _selectedTargetKey = '';
    } else if (!allowed.any((t) => t.libraryKey == _selectedTargetKey)) {
      _selectedTargetKey = allowed.first.libraryKey;
    }
  }

  Future<void> _load({bool silent = false}) async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    _loadedScope = reqScope;
    if (!app.isLoggedIn || !app.isAdmin) {
      setState(() {
        _loading = false;
        _data = null;
        _error = '仅已登录管理员可使用本地保存功能。';
      });
      _syncPollTimer();
      return;
    }
    if (silent && _pollInFlight) return;
    final seq = ++_loadSeq;
    if (silent) {
      _pollInFlight = true;
    } else {
      setState(() {
        _loading = _data == null;
        _error = '';
      });
    }
    try {
      final path =
          Uri(
            path: _kLocalCopiesBase,
            queryParameters: {'item_id': '${widget.itemId}'},
          ).toString();
      final res = await app.api.getJson(
        path,
        timeout: const Duration(seconds: 15),
      );
      if (!_isAlive(reqScope) || seq != _loadSeq) return;
      final parsed = LocalCopyItemData.fromJson(res);
      setState(() {
        _data = parsed;
        _unsupported = false;
        _error = '';
        _loading = false;
        _reconcileSelections(parsed);
      });
      _syncPollTimer();
    } catch (err) {
      if (!_isAlive(reqScope) || seq != _loadSeq) return;
      if (!silent) {
        setState(() {
          _loading = false;
          _unsupported = _isUnsupportedStatus(err);
          _error = _mapApiError(
            err,
            fallback: '暂时无法读取本地保存信息，请稍后重试。',
            unsupportedText: '当前服务端版本暂不支持本地保存，请升级后再试。',
          );
        });
      }
      _syncPollTimer();
    } finally {
      if (silent) _pollInFlight = false;
    }
  }

  Future<void> _confirmAndSubmit(
    LocalCopyItemData data,
    LocalCopySource source,
    LocalCopyTarget target,
  ) async {
    if (_submitting ||
        !data.canManage ||
        !source.canSaveTo(target.libraryKey)) {
      return;
    }
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    if (!_isAlive(reqScope)) return;

    final sizeLabel =
        source.hasKnownSize ? sizeText(source.sizeBytes!) : '大小未知';
    final freeHint =
        target.freeBytes != null && target.freeBytes! > 0
            ? '（可用 ${sizeText(target.freeBytes!)}）'
            : '';
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final pal = AveraThemeScope.paletteOf(ctx);
        return AlertDialog(
          backgroundColor: pal.bgRaised,
          title: const Text(
            '确认保存到服务器片库？',
            style: TextStyle(
              fontSize: 16,
              fontWeight: FontWeight.bold,
              color: AveraTokens.textPrimary,
            ),
          ),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '版本：${source.displayTitle}',
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                if (source.secondaryFileHint.isNotEmpty) ...[
                  const SizedBox(height: 2),
                  Text(
                    '文件：${source.secondaryFileHint}',
                    style: const TextStyle(
                      fontSize: 11.5,
                      color: AveraTokens.textDim,
                    ),
                  ),
                ],
                const SizedBox(height: 6),
                Text(
                  '大小：$sizeLabel\n目标片库：${target.name}$freeHint',
                  style: const TextStyle(
                    fontSize: 12.5,
                    height: 1.5,
                    color: AveraTokens.textDim,
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  '• 将存到 AVera 所在电脑或 NAS 的片库，非下载到此设备离线缓存。\n'
                  '• 原片文件完整保留，不会被删除或修改。\n'
                  '• ${source.usesNetwork ? '该版本来自网盘或远端存储，复制会消耗对应网盘流量与服务器网络。' : '复制会占用目标片库存储空间，若经由远端存储将消耗对应流量。'}',
                  style: const TextStyle(
                    fontSize: 11.5,
                    height: 1.5,
                    color: AveraTokens.textDim,
                  ),
                ),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(false),
              child: const Text('取消'),
            ),
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(true),
              child: const Text('确认提交'),
            ),
          ],
        );
      },
    );
    if (ok != true || !_isAlive(reqScope)) return;

    final gen = _sessionGen;
    setState(() {
      _submitting = true;
      _notice = '';
      _noticeIsError = false;
    });
    try {
      final res = await app.api.postJson(
        _kLocalCopiesBase,
        body: {
          'item_id': widget.itemId,
          'source_id': source.sourceId,
          'target_library_key': target.libraryKey,
          'choice': source.choice,
        },
        timeout: const Duration(seconds: 20),
      );
      if (!_isAlive(reqScope) || gen != _sessionGen) return;
      final existing =
          res['existing'] == true ||
          res['reused'] == true ||
          res['created'] == false;
      final serverMsg = _sanitizeMessage(res['message']);
      _markMutated();
      setState(() {
        _submitting = false;
        _noticeIsError = false;
        _notice =
            serverMsg.isNotEmpty
                ? serverMsg
                : (existing
                    ? '该版本已在队列中或已存在任务，可在下方查看进度。'
                    : '已提交排队（已提交不等于已保存，请在下方或任务列表查看进度）。');
      });
      await _load(silent: true);
    } catch (err) {
      if (!_isAlive(reqScope) || gen != _sessionGen) return;
      setState(() {
        _submitting = false;
        _noticeIsError = true;
        _notice = _mapApiError(err, fallback: '提交本地保存失败，请刷新状态后核对。');
      });
    }
  }

  void _replaceItemJob(LocalCopyJob updated) {
    final current = _data;
    if (current == null) return;
    final replaced =
        current.jobs
            .map((j) => j.jobId == updated.jobId ? updated : j)
            .toList();
    _data = LocalCopyItemData(
      canManage: current.canManage,
      sources: current.sources,
      targets: current.targets,
      jobs: replaced,
    );
  }

  Future<void> _jobAction(LocalCopyJob job, String action) async {
    final data = _data;
    if (data == null || !data.canManage || _busyJobIds.contains(job.jobId)) {
      return;
    }
    if (action == 'pause' && (!job.canPause || job.pausing)) return;
    if (action == 'retry' && (!job.canRetry || job.pausing)) return;
    if (action == 'discard' && (!job.canDiscard || job.pausing)) return;

    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    if (!_isAlive(reqScope)) return;

    if (action == 'discard') {
      final confirmed = await _confirmDiscardJob(context, job);
      if (!confirmed || !_isAlive(reqScope)) return;
    }

    final gen = _sessionGen;
    setState(() {
      _busyJobIds.add(job.jobId);
      _notice = '';
      _noticeIsError = false;
    });
    try {
      final encodedId = Uri.encodeComponent(job.jobId);
      final res = await app.api.postJson(
        '$_kLocalCopiesBase/$encodedId/$action',
        body: const <String, dynamic>{},
        timeout: const Duration(seconds: 15),
      );
      if (!_isAlive(reqScope) || gen != _sessionGen) return;
      if (action == 'discard' && res['ok'] != true) {
        setState(() {
          _noticeIsError = true;
          _notice = _sanitizeMessage(
            res['message'] ?? res['error'],
            fallback: '未确认丢弃结果，请刷新核对。',
          );
        });
        return;
      }
      final updated = action == 'discard' ? null : _extractJobFromResponse(res);
      _markMutated();
      setState(() {
        if (updated != null) _replaceItemJob(updated);
        _noticeIsError = false;
        if (action == 'discard') {
          _notice = '已永久清除未完成任务及暂存文件（原片已保留）。';
        } else if (updated != null) {
          _notice =
              updated.pausing ? '任务正在暂停。' : '任务状态已更新：${updated.stateLabel}。';
        } else {
          _notice = action == 'retry' ? '已提交核对并继续。' : '已提交状态更新。';
        }
      });
      await _load(silent: true);
    } catch (err) {
      if (!_isAlive(reqScope) || gen != _sessionGen) return;
      setState(() {
        _noticeIsError = true;
        _notice = _mapApiError(err, fallback: '任务操作失败，请刷新核对。');
      });
    } finally {
      if (_isAlive(reqScope) && gen == _sessionGen) {
        setState(() => _busyJobIds.remove(job.jobId));
      }
    }
  }

  Future<void> _openManagePage() async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    if (!_isAlive(reqScope)) return;
    _pollTimer?.cancel();
    _pollTimer = null;
    await Navigator.of(
      context,
    ).push(MaterialPageRoute(builder: (_) => const LocalCopiesPage()));
    if (!_isAlive(reqScope)) return;
    await _load();
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final alive =
        app.isLoggedIn && app.isAdmin && _scopeKeyFor(app) == _loadedScope;
    final data = _data;
    final selectedSource = data != null ? _currentSource(data) : null;
    final allowedTargets =
        data != null
            ? _targetsForSource(data, selectedSource)
            : const <LocalCopyTarget>[];
    LocalCopyTarget? selectedTarget;
    for (final t in allowedTargets) {
      if (t.libraryKey == _selectedTargetKey) {
        selectedTarget = t;
        break;
      }
    }
    final canSubmit =
        alive &&
        !_submitting &&
        data != null &&
        data.canManage &&
        selectedSource != null &&
        selectedTarget != null &&
        selectedSource.canSaveTo(selectedTarget.libraryKey);

    final workHeader = [
      if (_sanitizeLabel(widget.workNumber).isNotEmpty)
        _sanitizeLabel(widget.workNumber),
      if (_sanitizeLabel(widget.workTitle).isNotEmpty)
        _sanitizeLabel(widget.workTitle),
    ].join(' · ');

    return Container(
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
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Expanded(
                  child: Text(
                    '本地保存到片库',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 15.5,
                      fontWeight: FontWeight.bold,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                ),
                if (alive && !_unsupported)
                  GlassCapsule(
                    label: '任务管理',
                    fontSize: 11,
                    padH: 9,
                    padV: 5,
                    onTap: _openManagePage,
                  ),
                const SizedBox(width: 6),
                GlassCapsule(
                  label: '关闭',
                  dim: true,
                  fontSize: 11,
                  padH: 9,
                  padV: 5,
                  onTap: () => Navigator.of(context).pop(_changed),
                ),
              ],
            ),
            const SizedBox(height: 4),
            const Text(
              '存到 AVera 所在电脑或 NAS 的片库（与「下载到此设备（离线）」独立，不影响原片与收藏）。',
              style: TextStyle(
                fontSize: 11.5,
                height: 1.4,
                color: AveraTokens.textDim,
              ),
            ),
            if (workHeader.isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(
                workHeader,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: pal.ink,
                ),
              ),
            ],
            const SizedBox(height: 10),
            Flexible(
              child: SingleChildScrollView(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (!alive)
                      _noticeBox(
                        '登录状态或管理员权限已变化，请返回重新打开。',
                        pal: pal,
                        isError: true,
                      )
                    else if (_loading && data == null)
                      Padding(
                        padding: const EdgeInsets.symmetric(vertical: 28),
                        child: Center(
                          child: CircularProgressIndicator(color: pal.accent),
                        ),
                      )
                    else if (_error.isNotEmpty && data == null) ...[
                      _noticeBox(_error, pal: pal, isError: !_unsupported),
                      if (!_unsupported) ...[
                        const SizedBox(height: 10),
                        GlassCapsule(
                          label: '重试读取',
                          active: true,
                          onTap: () => _load(),
                        ),
                      ],
                    ] else if (data != null) ...[
                      if (_notice.isNotEmpty) ...[
                        _noticeBox(
                          _notice,
                          pal: pal,
                          isError: _noticeIsError,
                          highlight: !_noticeIsError,
                        ),
                        const SizedBox(height: 10),
                      ],
                      if (!data.canManage) ...[
                        _noticeBox(
                          '当前账号仅可查看或无权发起本地保存，请以管理员身份核对权限。',
                          pal: pal,
                          isError: true,
                        ),
                        const SizedBox(height: 10),
                      ],
                      if (data.targets.isEmpty) ...[
                        _noTargetGuidance(pal),
                        const SizedBox(height: 10),
                      ],
                      Row(
                        children: [
                          const Expanded(
                            child: Text(
                              '选择版本',
                              style: TextStyle(
                                fontSize: 12.5,
                                fontWeight: FontWeight.w600,
                                color: AveraTokens.textPrimary,
                              ),
                            ),
                          ),
                          TextButton(
                            style: TextButton.styleFrom(
                              foregroundColor: pal.ink,
                              padding: const EdgeInsets.symmetric(
                                horizontal: 8,
                                vertical: 4,
                              ),
                              minimumSize: const Size(0, 28),
                              tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                            ),
                            onPressed: _submitting ? null : () => _load(),
                            child: const Text(
                              '刷新',
                              style: TextStyle(fontSize: 11.5),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 6),
                      if (data.sources.isEmpty)
                        _noticeBox('当前影片没有可核对的片源版本。', pal: pal)
                      else ...[
                        for (final src in data.sources)
                          Builder(
                            builder: (_) {
                              final picked =
                                  selectedSource?.sourceId == src.sourceId;
                              final saveable = src.canSaveAny;
                              final sizeStr =
                                  src.hasKnownSize
                                      ? sizeText(src.sizeBytes!)
                                      : '大小未知';
                              final meta = <String>[
                                if (src.libraryName.isNotEmpty) src.libraryName,
                                sizeStr,
                                saveable ? '可保存' : '不可保存',
                              ].join(' · ');
                              return Padding(
                                padding: const EdgeInsets.only(bottom: 8),
                                child: Material(
                                  color: pal.card,
                                  shape: RoundedRectangleBorder(
                                    borderRadius: BorderRadius.circular(12),
                                    side: BorderSide(
                                      color:
                                          picked ? pal.ink : AveraTokens.stroke,
                                      width: picked ? 1.2 : 0.8,
                                    ),
                                  ),
                                  clipBehavior: Clip.antiAlias,
                                  child: InkWell(
                                    onTap:
                                        _submitting
                                            ? null
                                            : () {
                                              setState(() {
                                                _selectedSourceId =
                                                    src.sourceId;
                                                _reconcileSelections(data);
                                              });
                                            },
                                    child: Padding(
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 11,
                                        vertical: 9,
                                      ),
                                      child: Row(
                                        crossAxisAlignment:
                                            CrossAxisAlignment.start,
                                        children: [
                                          Icon(
                                            picked
                                                ? Icons.radio_button_checked
                                                : Icons.radio_button_unchecked,
                                            size: 18,
                                            color:
                                                picked
                                                    ? pal.accent
                                                    : AveraTokens.textFaint,
                                          ),
                                          const SizedBox(width: 8),
                                          Expanded(
                                            child: Column(
                                              crossAxisAlignment:
                                                  CrossAxisAlignment.start,
                                              children: [
                                                Text(
                                                  src.displayTitle,
                                                  maxLines: 2,
                                                  overflow:
                                                      TextOverflow.ellipsis,
                                                  style: const TextStyle(
                                                    fontSize: 13,
                                                    fontWeight: FontWeight.w600,
                                                    color:
                                                        AveraTokens.textPrimary,
                                                  ),
                                                ),
                                                if (src
                                                    .secondaryFileHint
                                                    .isNotEmpty) ...[
                                                  const SizedBox(height: 2),
                                                  Text(
                                                    src.secondaryFileHint,
                                                    maxLines: 1,
                                                    overflow:
                                                        TextOverflow.ellipsis,
                                                    style: const TextStyle(
                                                      fontSize: 11,
                                                      color:
                                                          AveraTokens.textDim,
                                                    ),
                                                  ),
                                                ],
                                                const SizedBox(height: 3),
                                                Text(
                                                  meta,
                                                  style: TextStyle(
                                                    fontSize: 11,
                                                    color:
                                                        saveable
                                                            ? pal.ink
                                                            : AveraTokens
                                                                .textFaint,
                                                  ),
                                                ),
                                                if (!saveable &&
                                                    src.reason.isNotEmpty) ...[
                                                  const SizedBox(height: 3),
                                                  Text(
                                                    '不可保存原因：${src.reason}',
                                                    style: const TextStyle(
                                                      fontSize: 11,
                                                      height: 1.35,
                                                      color:
                                                          AveraTokens.textDim,
                                                    ),
                                                  ),
                                                ],
                                              ],
                                            ),
                                          ),
                                        ],
                                      ),
                                    ),
                                  ),
                                ),
                              );
                            },
                          ),
                      ],
                      if (selectedSource != null) ...[
                        const SizedBox(height: 6),
                        if (!selectedSource.canSaveAny)
                          _noticeBox(
                            selectedSource.reason.isNotEmpty
                                ? '所选版本当前不可保存：${selectedSource.reason}'
                                : '所选版本当前不可保存（可能已在目标片库中或片源暂不可用）。',
                            pal: pal,
                          )
                        else if (allowedTargets.isNotEmpty) ...[
                          const Text(
                            '目标本地片库',
                            style: TextStyle(
                              fontSize: 12.5,
                              fontWeight: FontWeight.w600,
                              color: AveraTokens.textPrimary,
                            ),
                          ),
                          const SizedBox(height: 6),
                          Wrap(
                            spacing: 8,
                            runSpacing: 8,
                            children: [
                              for (final t in allowedTargets)
                                GlassCapsule(
                                  label:
                                      t.freeBytes != null && t.freeBytes! > 0
                                          ? '${t.name} · 余 ${sizeText(t.freeBytes!)}'
                                          : t.name,
                                  active: t.libraryKey == _selectedTargetKey,
                                  fontSize: 11.5,
                                  padH: 10,
                                  padV: 6,
                                  onTap:
                                      _submitting
                                          ? null
                                          : () => setState(
                                            () =>
                                                _selectedTargetKey =
                                                    t.libraryKey,
                                          ),
                                ),
                            ],
                          ),
                          const SizedBox(height: 10),
                          _noticeBox(
                            '原片完整保留 · 大小：${selectedSource.hasKnownSize ? sizeText(selectedSource.sizeBytes!) : '大小未知'} · ${selectedSource.usesNetwork ? '复制将消耗网盘/远端流量与服务器网络' : '将写入目标本地片库'}。点击下方按钮核对确认后才提交。',
                            pal: pal,
                          ),
                          const SizedBox(height: 10),
                          Row(
                            children: [
                              Expanded(
                                child: Opacity(
                                  opacity: canSubmit ? 1.0 : 0.55,
                                  child: GlassPrimaryButton(
                                    label: _submitting ? '提交中…' : '核对并保存到片库',
                                    icon: Icons.storage_rounded,
                                    height: 40,
                                    busy: _submitting,
                                    onTap:
                                        canSubmit
                                            ? () => _confirmAndSubmit(
                                              data,
                                              selectedSource,
                                              selectedTarget!,
                                            )
                                            : null,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ],
                      ],
                      if (data.jobs.isNotEmpty) ...[
                        const SizedBox(height: 14),
                        SectionHead(
                          title: '本片保存任务',
                          count: '${data.jobs.length}',
                        ),
                        const SizedBox(height: 8),
                        for (final job in data.jobs)
                          _buildJobCard(
                            job: job,
                            pal: pal,
                            canManage: data.canManage,
                            busy: _busyJobIds.contains(job.jobId),
                            showWorkHeading: false,
                            onPause: () => _jobAction(job, 'pause'),
                            onRetry: () => _jobAction(job, 'retry'),
                            onDiscard: () => _jobAction(job, 'discard'),
                          ),
                      ],
                    ],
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

/// Lightweight admin settings entry card placed alongside VisionEngineCard / MediaWarmupCard.
class LocalCopiesEntryCard extends StatelessWidget {
  const LocalCopiesEntryCard({super.key});

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!app.isAdmin || !app.isLoggedIn) return const SizedBox.shrink();
    final pal = AveraThemeScope.paletteOf(context);
    return Material(
      color: pal.card,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: AveraTokens.stroke),
      ),
      clipBehavior: Clip.antiAlias,
      child: ListTile(
        contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 2),
        leading: Icon(Icons.storage_rounded, size: 22, color: pal.ink),
        title: const Text(
          '本地保存管理',
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(fontSize: 14, color: AveraTokens.textPrimary),
        ),
        subtitle: const Text(
          '在电脑或 NAS 上保存作品，查看进度和断点',
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
        ),
        trailing: const Icon(
          Icons.chevron_right_rounded,
          color: AveraTokens.textFaint,
        ),
        onTap:
            () => Navigator.of(
              context,
            ).push(MaterialPageRoute(builder: (_) => const LocalCopiesPage())),
      ),
    );
  }
}

/// Admin-only full management page for server-side Local Copies and Batch Precheck.
class LocalCopiesPage extends StatefulWidget {
  const LocalCopiesPage({super.key});

  @override
  State<LocalCopiesPage> createState() => _LocalCopiesPageState();
}

class _LocalCopiesPageState extends State<LocalCopiesPage>
    with WidgetsBindingObserver {
  static const List<({String key, String label})> _buckets = [
    (key: 'recent', label: '全部'),
    (key: 'active', label: '进行中'),
    (key: 'attention', label: '待处理'),
    (key: 'ready', label: '已完成'),
  ];

  int _tab = 0; // 0 = tasks, 1 = batch
  String _loadedScope = '';
  bool _routeCurrent = true;
  bool _appResumed = true;

  // --- Tasks tab state ---
  final TextEditingController _taskSearchCtrl = TextEditingController();
  String _bucket = 'recent';
  String _taskQuery = '';
  bool _tasksLoading = true;
  bool _tasksLoadingMore = false;
  bool _manageUnsupported = false;
  bool _canManage = false;
  String _tasksError = '';
  String _tasksNotice = '';
  bool _tasksNoticeIsError = false;
  LocalCopyCounts _counts = const LocalCopyCounts();
  List<LocalCopyJob> _jobs = const [];
  bool _tasksHasMore = false;
  List<LocalCopyTarget> _targets = const [];
  bool _targetsKnown = false;
  final Set<String> _busyJobIds = <String>{};
  bool _selectMode = false;
  final Set<String> _selectedJobIds = <String>{};
  bool _batchControlling = false;
  int _tasksSeq = 0;
  int _sessionGen = 0;
  Timer? _pollTimer;
  bool _pollInFlight = false;

  // --- Batch tab state ---
  final TextEditingController _batchSearchCtrl = TextEditingController();
  String _batchTargetKey = '';
  String _batchQuery = '';
  LocalCopyBatchActor? _selectedActor;
  bool _batchLoading = false;
  bool _batchLoadingMore = false;
  bool _batchSubmitting = false;
  bool _batchUnsupported = false;
  bool _batchPrechecked = false;
  String _batchError = '';
  String _batchNotice = '';
  bool _batchNoticeIsError = false;
  List<LocalCopyBatchActor> _batchActors = const [];
  List<LocalCopyBatchItem> _batchItems = const [];
  int _batchMatched = 0;
  int _batchTotal = 0;
  bool _batchHasMore = false;
  int _batchMaxChoices = _kDefaultMaxChoices;
  final Map<int, _SelectedBatchEntry> _selectedSources = {};
  String _autoSelectSummary = '';
  _BatchSubmitReceipt? _batchReceipt;
  int _batchSeq = 0;
  int _batchSubmitSeq = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadTasks(reset: true);
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _routeCurrent =
        (ModalRoute.of(context)?.isCurrent ?? true) &&
        TickerMode.valuesOf(context).enabled;
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKeyFor(app);
    if (_loadedScope.isEmpty) {
      _loadedScope = nextScope;
    } else if (_loadedScope != nextScope) {
      _invalidateForScope(nextScope, app);
    }
    _syncPollTimer();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    if (_appResumed == resumed) return;
    _appResumed = resumed;
    _syncPollTimer();
    if (resumed && _tab == 0 && _hasActiveTasks && !_pollInFlight) {
      unawaited(_loadTasks(reset: true, silent: true));
    }
  }

  @override
  void dispose() {
    _tasksSeq++;
    _sessionGen++;
    _batchSeq++;
    _batchSubmitSeq++;
    _pollTimer?.cancel();
    _taskSearchCtrl.dispose();
    _batchSearchCtrl.dispose();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _invalidateForScope(String nextScope, AveraAppState app) {
    _loadedScope = nextScope;
    _tasksSeq++;
    _sessionGen++;
    _batchSeq++;
    _batchSubmitSeq++;
    _pollTimer?.cancel();
    _pollTimer = null;
    _jobs = const [];
    _counts = const LocalCopyCounts();
    _targets = const [];
    _targetsKnown = false;
    _selectedJobIds.clear();
    _busyJobIds.clear();
    _selectMode = false;
    _batchControlling = false;
    _canManage = false;
    _tasksNotice = '';
    _tasksError = '';
    _manageUnsupported = false;

    _batchTargetKey = '';
    _batchQuery = '';
    _selectedActor = null;
    _batchActors = const [];
    _batchItems = const [];
    _selectedSources.clear();
    _autoSelectSummary = '';
    _batchReceipt = null;
    _batchPrechecked = false;
    _batchNotice = '';
    _batchError = '';
    _batchUnsupported = false;
    _batchSubmitting = false;

    _tasksLoading = app.isLoggedIn && app.isAdmin;
    if (app.isLoggedIn && app.isAdmin) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _loadTasks(reset: true);
      });
    }
  }

  bool _isAlive(String expectedScope) {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn &&
        app.isAdmin &&
        _scopeKeyFor(app) == expectedScope &&
        _loadedScope == expectedScope;
  }

  bool get _hasActiveTasks =>
      _counts.active > 0 || _jobs.any((j) => j.isActive);

  void _syncPollTimer() {
    final shouldPoll =
        mounted &&
        _tab == 0 &&
        _routeCurrent &&
        _appResumed &&
        !_manageUnsupported &&
        !_selectMode &&
        !_batchControlling &&
        _busyJobIds.isEmpty &&
        _hasActiveTasks;
    if (!shouldPoll) {
      _pollTimer?.cancel();
      _pollTimer = null;
      return;
    }
    _pollTimer ??= Timer.periodic(_kPollInterval, (_) {
      if (!mounted ||
          _tab != 0 ||
          !_routeCurrent ||
          !_appResumed ||
          _pollInFlight ||
          _tasksLoadingMore ||
          _selectMode ||
          _batchControlling ||
          _busyJobIds.isNotEmpty) {
        return;
      }
      if (!_hasActiveTasks) {
        _syncPollTimer();
        return;
      }
      unawaited(_loadTasks(reset: true, silent: true));
    });
  }

  void _mergeTargets(List<LocalCopyTarget> incoming, {required bool known}) {
    if (!known) return;
    _targetsKnown = true;
    _targets = incoming;
    if (_batchTargetKey.isEmpty && _targets.length == 1) {
      _batchTargetKey = _targets.first.libraryKey;
    } else if (_batchTargetKey.isNotEmpty &&
        !_targets.any((t) => t.libraryKey == _batchTargetKey)) {
      _batchTargetKey = _targets.length == 1 ? _targets.first.libraryKey : '';
      _selectedSources.clear();
    }
  }

  Future<void> _loadTasks({required bool reset, bool silent = false}) async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    _loadedScope = reqScope;
    if (!app.isLoggedIn || !app.isAdmin) {
      setState(() {
        _tasksLoading = false;
        _tasksError = '仅已登录管理员可管理本地保存。';
      });
      _syncPollTimer();
      return;
    }
    if (silent && _pollInFlight) return;
    if (!reset && (_tasksLoadingMore || !_tasksHasMore)) return;

    final offset = reset ? 0 : _jobs.length;
    final seq = ++_tasksSeq;
    if (silent) {
      _pollInFlight = true;
    } else {
      setState(() {
        if (reset) {
          _tasksLoading = _jobs.isEmpty;
          _tasksError = '';
          _selectedJobIds.clear();
        } else {
          _tasksLoadingMore = true;
        }
      });
    }

    try {
      final params = <String, String>{
        'bucket': _bucket,
        'offset': '$offset',
        if (_taskQuery.isNotEmpty) 'q': _taskQuery,
      };
      final path =
          Uri(path: _kLocalCopiesBase, queryParameters: params).toString();
      final res = await app.api.getJson(
        path,
        timeout: const Duration(seconds: 15),
      );
      if (!_isAlive(reqScope) || seq != _tasksSeq) return;
      final parsed = LocalCopyListData.fromJson(res);
      setState(() {
        _manageUnsupported = false;
        _canManage = parsed.canManage;
        _counts = parsed.counts;
        _tasksHasMore = parsed.hasMore;
        _mergeTargets(parsed.targets, known: parsed.hasTargetsField);
        if (reset) {
          _jobs = parsed.jobs;
        } else {
          final seen = _jobs.map((e) => e.jobId).toSet();
          _jobs = [..._jobs, ...parsed.jobs.where((e) => seen.add(e.jobId))];
        }
        final validIds = _jobs.map((e) => e.jobId).toSet();
        _selectedJobIds.removeWhere((id) => !validIds.contains(id));
        _tasksLoading = false;
        _tasksLoadingMore = false;
        _tasksError = '';
      });
      _syncPollTimer();
    } catch (err) {
      if (!_isAlive(reqScope) || seq != _tasksSeq) return;
      if (!silent) {
        final unsupported = _isUnsupportedStatus(
          err,
          includeBadRequest: _taskQuery.isEmpty && offset == 0,
        );
        setState(() {
          _tasksLoading = false;
          _tasksLoadingMore = false;
          _manageUnsupported = unsupported;
          _tasksError = _mapApiError(
            err,
            fallback: '暂时无法读取本地保存任务列表，请稍后重试。',
            unsupportedText: '当前服务端版本暂不支持本地保存全局管理，请升级服务端后再试。',
          );
        });
      }
      _syncPollTimer();
    } finally {
      if (silent) _pollInFlight = false;
    }
  }

  Future<void> _controlSingleJob(LocalCopyJob job, String action) async {
    if (!_canManage || _busyJobIds.contains(job.jobId) || _batchControlling) {
      return;
    }
    if (action == 'pause' && (!job.canPause || job.pausing)) return;
    if (action == 'retry' && (!job.canRetry || job.pausing)) return;
    if (action == 'discard' && (!job.canDiscard || job.pausing)) return;

    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    if (!_isAlive(reqScope)) return;

    if (action == 'discard') {
      final confirmed = await _confirmDiscardJob(context, job);
      if (!confirmed || !_isAlive(reqScope)) return;
    }

    final gen = _sessionGen;
    setState(() {
      _busyJobIds.add(job.jobId);
      _tasksNotice = '';
      _tasksNoticeIsError = false;
    });
    _syncPollTimer();
    try {
      final encodedId = Uri.encodeComponent(job.jobId);
      final res = await app.api.postJson(
        '$_kLocalCopiesBase/$encodedId/$action',
        body: const <String, dynamic>{},
        timeout: const Duration(seconds: 15),
      );
      if (!_isAlive(reqScope) || gen != _sessionGen) return;
      if (action == 'discard' && res['ok'] != true) {
        setState(() {
          _tasksNoticeIsError = true;
          _tasksNotice = _sanitizeMessage(
            res['message'] ?? res['error'],
            fallback: '服务端未确认丢弃结果，请刷新核对。',
          );
        });
        return;
      }
      final updated = action == 'discard' ? null : _extractJobFromResponse(res);
      setState(() {
        if (updated != null) {
          _jobs =
              _jobs.map((j) => j.jobId == updated.jobId ? updated : j).toList();
        }
        _selectedJobIds.remove(job.jobId);
        _tasksNoticeIsError = false;
        if (action == 'discard') {
          _tasksNotice = '已永久清除「${job.workHeading}」的未完成任务与暂存文件（原片已保留）。';
        } else if (updated != null) {
          _tasksNotice =
              updated.pausing
                  ? '「${job.workHeading}」正在暂停。'
                  : '「${job.workHeading}」状态已更新：${updated.stateLabel}。';
        } else {
          _tasksNotice =
              action == 'retry'
                  ? '已提交核对并继续「${job.workHeading}」。'
                  : '已更新「${job.workHeading}」状态。';
        }
      });
      await _loadTasks(reset: true, silent: true);
    } catch (err) {
      if (!_isAlive(reqScope) || gen != _sessionGen) return;
      setState(() {
        _tasksNoticeIsError = true;
        _tasksNotice = _mapApiError(err, fallback: '任务操作失败，请刷新核对。');
      });
    } finally {
      if (_isAlive(reqScope) && gen == _sessionGen) {
        setState(() => _busyJobIds.remove(job.jobId));
        _syncPollTimer();
      }
    }
  }

  Future<void> _controlSelectedJobs(String action) async {
    if (!_canManage || _batchControlling || _selectedJobIds.isEmpty) return;
    if (action != 'pause' && action != 'retry') return;

    final targetJobs =
        _jobs
            .where((j) => _selectedJobIds.contains(j.jobId))
            .where(
              (j) =>
                  action == 'pause'
                      ? (j.canPause && !j.pausing)
                      : (j.canRetry && !j.pausing),
            )
            .toList();
    if (targetJobs.isEmpty) return;

    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    if (!_isAlive(reqScope)) return;

    final gen = _sessionGen;
    setState(() {
      _batchControlling = true;
      _tasksNotice = '';
      _tasksNoticeIsError = false;
    });
    _syncPollTimer();
    try {
      final res = await app.api.postJson(
        '$_kLocalCopiesBase/control',
        body: {
          'action': action,
          'job_ids': targetJobs.map((j) => j.jobId).toList(),
        },
        timeout: const Duration(seconds: 20),
      );
      if (!_isAlive(reqScope) || gen != _sessionGen) return;
      final accepted = _strListOf(res['accepted']);
      final rejectedRaw = _mapListOf(res['rejected']);
      final rejReasons = <String>[];
      for (final r in rejectedRaw.take(3)) {
        final msg = _sanitizeMessage(r['message'], fallback: '状态不允许该操作');
        if (msg.isNotEmpty) rejReasons.add(msg);
      }
      final verb = action == 'pause' ? '暂停' : '继续/重试';
      final summary =
          '批量$verb回执：已受理 ${accepted.length} 项，未受理 ${rejectedRaw.length} 项'
          '${rejReasons.isNotEmpty ? '（${rejReasons.join('；')}）' : ''}。';
      setState(() {
        _batchControlling = false;
        _selectedJobIds.clear();
        _selectMode = false;
        _tasksNoticeIsError = accepted.isEmpty && rejectedRaw.isNotEmpty;
        _tasksNotice = summary;
      });
      await _loadTasks(reset: true, silent: true);
    } catch (err) {
      if (!_isAlive(reqScope) || gen != _sessionGen) return;
      setState(() {
        _batchControlling = false;
        _tasksNoticeIsError = true;
        _tasksNotice = _mapApiError(
          err,
          fallback: '批量控制失败，请刷新列表后核对。',
          unsupportedText: '当前服务端版本暂不支持批量控制任务。',
        );
      });
    } finally {
      _syncPollTimer();
    }
  }

  Future<void> _ensureBatchTargetsLoaded() async {
    if (_targetsKnown || _batchLoading || _batchUnsupported) return;
    await _runBatchPrecheck(reset: true, targetsOnly: true);
  }

  Future<void> _runBatchPrecheck({
    required bool reset,
    bool targetsOnly = false,
  }) async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    if (!_isAlive(reqScope)) return;
    if (!reset && (_batchLoadingMore || !_batchHasMore)) return;

    final offset = reset ? 0 : _batchItems.length;
    final seq = ++_batchSeq;
    setState(() {
      if (reset) {
        _batchLoading = true;
        _batchError = '';
        if (!targetsOnly) {
          _selectedSources.clear();
          _autoSelectSummary = '';
          _batchReceipt = null;
          _batchNotice = '';
        }
      } else {
        _batchLoadingMore = true;
      }
    });

    try {
      final params = <String, String>{'offset': '$offset'};
      if (_batchTargetKey.isNotEmpty) {
        params['target_library_key'] = _batchTargetKey;
      }
      if (!targetsOnly) {
        if (_selectedActor != null && _selectedActor!.id > 0) {
          params['actor_id'] = '${_selectedActor!.id}';
        } else if (_batchQuery.isNotEmpty) {
          params['q'] = _batchQuery;
        }
      }
      final path =
          Uri(
            path: '$_kLocalCopiesBase/batch',
            queryParameters: params,
          ).toString();
      final res = await app.api.getJson(
        path,
        timeout: const Duration(seconds: 20),
      );
      if (!_isAlive(reqScope) || seq != _batchSeq) return;
      final parsed = LocalCopyBatchData.fromJson(
        res,
        fallbackCanManage: _canManage,
      );
      setState(() {
        _batchUnsupported = false;
        _canManage = parsed.canManage;
        _mergeTargets(parsed.targets, known: res['targets'] is List);
        _batchMaxChoices = parsed.maxChoices;
        _batchLoading = false;
        _batchLoadingMore = false;
        _batchError = '';
        if (!targetsOnly) {
          _batchPrechecked = true;
          _batchActors = parsed.actors;
          if (parsed.actor != null) {
            _selectedActor = parsed.actor;
          }
          _batchMatched = parsed.matched;
          _batchTotal = parsed.total;
          _batchHasMore = parsed.hasMore;
          if (reset) {
            _batchItems = parsed.items;
          } else {
            final seen = _batchItems.map((e) => e.itemId).toSet();
            _batchItems = [
              ..._batchItems,
              ...parsed.items.where((e) => seen.add(e.itemId)),
            ];
          }
        }
      });
    } catch (err) {
      if (!_isAlive(reqScope) || seq != _batchSeq) return;
      setState(() {
        _batchLoading = false;
        _batchLoadingMore = false;
        _batchUnsupported = _isUnsupportedStatus(err);
        _batchError = _mapApiError(
          err,
          fallback: '批量预检失败，请检查网络后重试。',
          unsupportedText: '当前服务端版本暂不支持批量本地保存预检，请升级后再试。',
        );
      });
    }
  }

  void _autoSelectUnambiguous() {
    if (_batchTargetKey.isEmpty || _batchItems.isEmpty) return;
    final next = <int, _SelectedBatchEntry>{};
    int pickedWorks = 0;
    int skippedHasLocal = 0;
    int skippedAmbiguous = 0;
    int skippedLimit = 0;

    for (final item in _batchItems) {
      if (item.hasLocal) {
        skippedHasLocal++;
        continue;
      }
      final unambiguous = item.unambiguousSourcesFor(_batchTargetKey);
      if (unambiguous == null || unambiguous.isEmpty) {
        skippedAmbiguous++;
        continue;
      }
      if (next.length + unambiguous.length > _batchMaxChoices) {
        skippedLimit++;
        continue;
      }
      pickedWorks++;
      for (final src in unambiguous) {
        next[src.sourceId] = _SelectedBatchEntry(
          itemId: item.itemId,
          workHeading: item.displayHeading,
          hasLocal: item.hasLocal,
          source: src,
        );
      }
    }

    final totalSkipped = skippedHasLocal + skippedAmbiguous + skippedLimit;
    final skipParts = <String>[
      if (skippedHasLocal > 0) '已有其他本地版 $skippedHasLocal 部',
      if (skippedAmbiguous > 0) '多版/分组需手选 $skippedAmbiguous 部',
      if (skippedLimit > 0) '超出单次上限 $skippedLimit 部',
    ];
    setState(() {
      _selectedSources
        ..clear()
        ..addAll(next);
      _autoSelectSummary =
          '已选 $pickedWorks 部单版本作品（共 ${next.length} 份文件）；跳过 $totalSkipped 部'
          '${skipParts.isNotEmpty ? '（${skipParts.join(' · ')}）' : ''}。可在下方逐一勾选修订。';
    });
  }

  void _toggleBatchSource(LocalCopyBatchItem item, LocalCopySource src) {
    if (!src.canSaveTo(_batchTargetKey)) return;
    if (_selectedSources.containsKey(src.sourceId)) {
      setState(() => _selectedSources.remove(src.sourceId));
      return;
    }
    if (_selectedSources.length >= _batchMaxChoices) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('单次最多选择 $_batchMaxChoices 份文件，请先提交或取消部分勾选项。')),
      );
      return;
    }
    setState(() {
      _selectedSources[src.sourceId] = _SelectedBatchEntry(
        itemId: item.itemId,
        workHeading: item.displayHeading,
        hasLocal: item.hasLocal,
        source: src,
      );
    });
  }

  Future<void> _confirmAndSubmitBatch() async {
    if (_batchSubmitting ||
        !_canManage ||
        _batchTargetKey.isEmpty ||
        _selectedSources.isEmpty) {
      return;
    }
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    if (!_isAlive(reqScope)) return;

    final entries = _selectedSources.values.toList();
    if (entries.length > _batchMaxChoices) {
      setState(() {
        _batchNoticeIsError = true;
        _batchNotice = '已选文件数超过单次上限 $_batchMaxChoices 份，请精简后再提交。';
      });
      return;
    }
    LocalCopyTarget? target;
    for (final t in _targets) {
      if (t.libraryKey == _batchTargetKey) {
        target = t;
        break;
      }
    }
    final targetName = target?.name ?? '本地片库';
    final targetFree = target?.freeBytes;
    final freeHint =
        targetFree != null && targetFree > 0
            ? '（可用 ${sizeText(targetFree)}）'
            : '';

    int knownBytes = 0;
    int knownCount = 0;
    int unknownCount = 0;
    final workIds = <int>{};
    final localWorkIds = <int>{};
    for (final e in entries) {
      workIds.add(e.itemId);
      if (e.hasLocal) localWorkIds.add(e.itemId);
      if (e.source.hasKnownSize) {
        knownBytes += e.source.sizeBytes!;
        knownCount++;
      } else {
        unknownCount++;
      }
    }

    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final pal = AveraThemeScope.paletteOf(ctx);
        return AlertDialog(
          backgroundColor: pal.bgRaised,
          title: const Text(
            '确认批量提交到本地片库？',
            style: TextStyle(
              fontSize: 16,
              fontWeight: FontWeight.bold,
              color: AveraTokens.textPrimary,
            ),
          ),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '目标片库：$targetName$freeHint\n'
                  '总文件数：${entries.length} 份（涉及 ${workIds.length} 部影片）\n'
                  '已知大小：${knownCount > 0 ? '${sizeText(knownBytes)}（$knownCount 份）' : '0 份'}\n'
                  '未知大小：$unknownCount 份',
                  style: const TextStyle(
                    fontSize: 12.5,
                    height: 1.55,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                if (localWorkIds.isNotEmpty) ...[
                  const SizedBox(height: 6),
                  Text(
                    '注意：其中包含 ${localWorkIds.length} 部已有其他本地版的手动勾选项。',
                    style: const TextStyle(
                      fontSize: 11.5,
                      color: AveraTokens.gold,
                    ),
                  ),
                ],
                const SizedBox(height: 8),
                const Text(
                  '• 将存到 AVera 所在电脑或 NAS 的片库，非下载到此设备离线缓存。\n'
                  '• 所有原片文件完整保留，不会被删除或修改。\n'
                  '• 来自网盘或远端存储的文件将消耗网盘流量与服务器网络。\n'
                  '• 提交仅代表加入服务端队列，不等于已保存完成。',
                  style: TextStyle(
                    fontSize: 11.5,
                    height: 1.5,
                    color: AveraTokens.textDim,
                  ),
                ),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(false),
              child: const Text('取消'),
            ),
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(true),
              child: const Text('确认提交'),
            ),
          ],
        );
      },
    );
    if (ok != true || !_isAlive(reqScope)) return;

    final submitSeq = ++_batchSubmitSeq;
    setState(() {
      _batchSubmitting = true;
      _batchNotice = '';
      _batchNoticeIsError = false;
      _batchReceipt = null;
    });
    try {
      final payload = {
        'items':
            entries
                .map(
                  (e) => {
                    'item_id': e.itemId,
                    'source_id': e.source.sourceId,
                    'target_library_key': _batchTargetKey,
                    'choice': e.source.choice,
                  },
                )
                .toList(),
      };
      final res = await app.api.postJson(
        '$_kLocalCopiesBase/batch',
        body: payload,
        timeout: const Duration(seconds: 30),
      );
      if (!_isAlive(reqScope) || submitSeq != _batchSubmitSeq) return;

      final submitted = _nonNegInt(res['submitted']) ?? 0;
      final existing = _nonNegInt(res['existing']) ?? 0;
      final bySource = {for (final e in entries) e.source.sourceId: e};
      final rejected = <_RejectedDetail>[];
      for (final raw in _mapListOf(res['rejected'])) {
        final sid = _posInt(raw['source_id']) ?? 0;
        final entry = bySource[sid];
        final label =
            entry != null
                ? '${entry.workHeading} · ${entry.source.displayTitle}'
                : (sid > 0 ? '版本 #$sid' : '未受理文件');
        final msg = _sanitizeMessage(raw['message'], fallback: '该版本当前不可受理或已变更');
        rejected.add(_RejectedDetail(label: label, message: msg));
      }

      setState(() {
        _batchSubmitting = false;
        _selectedSources.clear();
        _autoSelectSummary = '';
        _batchReceipt = _BatchSubmitReceipt(
          submitted: submitted,
          existing: existing,
          rejected: rejected,
        );
      });
      unawaited(_loadTasks(reset: true, silent: true));
    } catch (err) {
      if (!_isAlive(reqScope) || submitSeq != _batchSubmitSeq) return;
      setState(() {
        _batchSubmitting = false;
        _batchNoticeIsError = true;
        _batchNotice = _mapApiError(err, fallback: '批量提交失败，请刷新预检结果后重试。');
      });
    }
  }

  Widget _buildTasksTab(AveraPalette pal) {
    final controllable =
        _jobs.where((j) => (j.canPause || j.canRetry) && !j.pausing).toList();
    final selectedPauseCount =
        _jobs
            .where(
              (j) =>
                  _selectedJobIds.contains(j.jobId) && j.canPause && !j.pausing,
            )
            .length;
    final selectedRetryCount =
        _jobs
            .where(
              (j) =>
                  _selectedJobIds.contains(j.jobId) && j.canRetry && !j.pausing,
            )
            .length;

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, 36),
      children: [
        _noticeBox(
          '将影片保存到 AVera 所在电脑或 NAS 的片库（与手机「下载到此设备（离线）」独立）。仅对未完成任务提供单项二次确认丢弃暂存，原片始终保留。',
          pal: pal,
        ),
        const SizedBox(height: 10),
        if (_manageUnsupported) ...[
          _noticeBox(_tasksError, pal: pal, highlight: true),
        ] else ...[
          if (_tasksNotice.isNotEmpty) ...[
            _noticeBox(
              _tasksNotice,
              pal: pal,
              isError: _tasksNoticeIsError,
              highlight: !_tasksNoticeIsError,
            ),
            const SizedBox(height: 10),
          ],
          if (!_tasksLoading && _tasksError.isEmpty && !_canManage) ...[
            _noticeBox('当前账号无本地保存管理写权限，仅展示当前状态。', pal: pal, isError: true),
            const SizedBox(height: 10),
          ],
          if (!_tasksLoading &&
              _targetsKnown &&
              _targets.isEmpty &&
              _tasksError.isEmpty) ...[
            _noTargetGuidance(pal),
            const SizedBox(height: 10),
          ],
          // Bucket filters
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final b in _buckets)
                GlassCapsule(
                  label:
                      '${b.label} (${b.key == 'recent'
                          ? _counts.all
                          : b.key == 'active'
                          ? _counts.active
                          : b.key == 'attention'
                          ? _counts.attention
                          : _counts.ready})',
                  active: _bucket == b.key,
                  fontSize: 11.5,
                  padH: 10,
                  padV: 6,
                  onTap: () {
                    if (_bucket == b.key) return;
                    setState(() {
                      _bucket = b.key;
                      _selectedJobIds.clear();
                      _selectMode = false;
                    });
                    _loadTasks(reset: true);
                  },
                ),
            ],
          ),
          const SizedBox(height: 10),
          // Search box
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 2),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: AveraTokens.stroke),
            ),
            child: Row(
              children: [
                const Icon(
                  Icons.search_rounded,
                  size: 18,
                  color: AveraTokens.textFaint,
                ),
                const SizedBox(width: 6),
                Expanded(
                  child: TextField(
                    controller: _taskSearchCtrl,
                    style: const TextStyle(
                      fontSize: 13,
                      color: AveraTokens.textPrimary,
                    ),
                    textInputAction: TextInputAction.search,
                    decoration: const InputDecoration(
                      isDense: true,
                      border: InputBorder.none,
                      hintText: '筛选当前任务（番号、片名或文件名）',
                      hintStyle: TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textFaint,
                      ),
                    ),
                    onChanged: (_) => setState(() {}),
                    onSubmitted: (v) {
                      setState(() {
                        _taskQuery = v.trim();
                        _selectedJobIds.clear();
                        _selectMode = false;
                      });
                      _loadTasks(reset: true);
                    },
                  ),
                ),
                if (_taskQuery.isNotEmpty || _taskSearchCtrl.text.isNotEmpty)
                  IconButton(
                    icon: const Icon(
                      Icons.close_rounded,
                      size: 17,
                      color: AveraTokens.textFaint,
                    ),
                    constraints: const BoxConstraints(
                      minWidth: 32,
                      minHeight: 32,
                    ),
                    padding: EdgeInsets.zero,
                    onPressed: () {
                      _taskSearchCtrl.clear();
                      setState(() {
                        _taskQuery = '';
                        _selectedJobIds.clear();
                        _selectMode = false;
                      });
                      _loadTasks(reset: true);
                    },
                  ),
                TextButton(
                  style: TextButton.styleFrom(
                    foregroundColor: pal.ink,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 4,
                    ),
                    minimumSize: const Size(0, 30),
                  ),
                  onPressed: () {
                    setState(() {
                      _taskQuery = _taskSearchCtrl.text.trim();
                      _selectedJobIds.clear();
                      _selectMode = false;
                    });
                    _loadTasks(reset: true);
                  },
                  child: const Text('搜索', style: TextStyle(fontSize: 12)),
                ),
              ],
            ),
          ),
          const SizedBox(height: 10),
          // Action toolbar
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              GlassCapsule(
                label: '刷新',
                icon: Icons.refresh_rounded,
                fontSize: 11.5,
                padH: 10,
                padV: 5,
                onTap: () => _loadTasks(reset: true),
              ),
              if (_canManage && controllable.isNotEmpty)
                GlassCapsule(
                  label: _selectMode ? '退出多选' : '多选控制',
                  active: _selectMode,
                  fontSize: 11.5,
                  padH: 10,
                  padV: 5,
                  onTap: () {
                    setState(() {
                      _selectMode = !_selectMode;
                      if (!_selectMode) _selectedJobIds.clear();
                    });
                    _syncPollTimer();
                  },
                ),
              if (_selectMode) ...[
                GlassCapsule(
                  label: '全选当前已加载 (${controllable.length})',
                  fontSize: 11,
                  padH: 9,
                  padV: 5,
                  onTap: () {
                    setState(() {
                      _selectedJobIds
                        ..clear()
                        ..addAll(controllable.map((j) => j.jobId));
                    });
                  },
                ),
                if (_selectedJobIds.isNotEmpty)
                  GlassCapsule(
                    label: '清空 (${_selectedJobIds.length})',
                    dim: true,
                    fontSize: 11,
                    padH: 9,
                    padV: 5,
                    onTap: () => setState(() => _selectedJobIds.clear()),
                  ),
              ],
            ],
          ),
          if (_selectMode) ...[
            const SizedBox(height: 8),
            Container(
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: pal.cardHi,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: AveraTokens.stroke),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '仅对当前列表中已勾选的任务生效（不会自动扩大到其他筛选或未加载页）；丢弃暂存仅支持单项二次确认。',
                    style: const TextStyle(
                      fontSize: 11,
                      height: 1.4,
                      color: AveraTokens.textDim,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      GlassCapsule(
                        label:
                            _batchControlling
                                ? '处理中…'
                                : '暂停已选 ($selectedPauseCount)',
                        active: selectedPauseCount > 0,
                        dim: selectedPauseCount == 0 || _batchControlling,
                        fontSize: 11.5,
                        padH: 10,
                        padV: 6,
                        onTap:
                            selectedPauseCount > 0 && !_batchControlling
                                ? () => _controlSelectedJobs('pause')
                                : null,
                      ),
                      GlassCapsule(
                        label:
                            _batchControlling
                                ? '处理中…'
                                : '核对并继续 ($selectedRetryCount)',
                        active: selectedRetryCount > 0,
                        dim: selectedRetryCount == 0 || _batchControlling,
                        fontSize: 11.5,
                        padH: 10,
                        padV: 6,
                        onTap:
                            selectedRetryCount > 0 && !_batchControlling
                                ? () => _controlSelectedJobs('retry')
                                : null,
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ],
          const SizedBox(height: 12),
          if (_tasksLoading && _jobs.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 36),
              child: Center(
                child: CircularProgressIndicator(color: pal.accent),
              ),
            )
          else if (_tasksError.isNotEmpty && _jobs.isEmpty)
            AveraEmptyState(
              icon: Icons.error_outline_rounded,
              title: '加载失败',
              subtitle: _tasksError,
              actionLabel: '重试',
              onAction: () => _loadTasks(reset: true),
            )
          else if (_jobs.isEmpty)
            AveraEmptyState(
              icon: Icons.inventory_2_outlined,
              title: '当前筛选下暂无本地保存任务',
              subtitle: '可从影片详情保存单部，也可在「批量保存」中按演员或作品查找。',
              actionLabel: '去批量保存',
              onAction: () {
                setState(() => _tab = 1);
                _syncPollTimer();
                unawaited(_ensureBatchTargetsLoaded());
              },
            )
          else ...[
            for (final job in _jobs)
              _buildJobCard(
                job: job,
                pal: pal,
                canManage: _canManage,
                busy: _busyJobIds.contains(job.jobId) || _batchControlling,
                selectable:
                    _selectMode &&
                    (job.canPause || job.canRetry) &&
                    !job.pausing,
                selected: _selectedJobIds.contains(job.jobId),
                onToggleSelect: (checked) {
                  setState(() {
                    if (checked) {
                      _selectedJobIds.add(job.jobId);
                    } else {
                      _selectedJobIds.remove(job.jobId);
                    }
                  });
                },
                onPause: () => _controlSingleJob(job, 'pause'),
                onRetry: () => _controlSingleJob(job, 'retry'),
                onDiscard: () => _controlSingleJob(job, 'discard'),
              ),
            if (_tasksHasMore)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Center(
                  child: GlassCapsule(
                    label:
                        _tasksLoadingMore
                            ? '加载中…'
                            : '加载更多（每页 $_kManagePageSize 条）',
                    fontSize: 11.5,
                    padH: 14,
                    padV: 7,
                    dim: _tasksLoadingMore,
                    onTap:
                        _tasksLoadingMore
                            ? null
                            : () => _loadTasks(reset: false),
                  ),
                ),
              ),
          ],
        ],
      ],
    );
  }

  Widget _buildBatchTab(AveraPalette pal) {
    int knownBytes = 0;
    int knownCount = 0;
    int unknownCount = 0;
    final selectedWorkIds = <int>{};
    for (final e in _selectedSources.values) {
      selectedWorkIds.add(e.itemId);
      if (e.source.hasKnownSize) {
        knownBytes += e.source.sizeBytes!;
        knownCount++;
      } else {
        unknownCount++;
      }
    }
    final canSearch =
        !_batchLoading && !_batchSubmitting && _batchTargetKey.isNotEmpty;
    final canSubmit =
        _canManage &&
        !_batchSubmitting &&
        _batchTargetKey.isNotEmpty &&
        _selectedSources.isNotEmpty;

    return Column(
      children: [
        Expanded(
          child: ListView(
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 20),
            children: [
              _noticeBox(
                '选择要保存到电脑或 NAS 的作品。单版本可一起勾选，多种剪辑或已有本地版的请自己选。',
                pal: pal,
              ),
              const SizedBox(height: 10),
              if (_batchUnsupported) ...[
                _noticeBox(_batchError, pal: pal, highlight: true),
              ] else ...[
                if (_batchNotice.isNotEmpty) ...[
                  _noticeBox(
                    _batchNotice,
                    pal: pal,
                    isError: _batchNoticeIsError,
                  ),
                  const SizedBox(height: 10),
                ],
                if (!_batchLoading && _batchPrechecked && !_canManage) ...[
                  _noticeBox(
                    '当前账号无本地保存管理写权限，无法提交批量保存。',
                    pal: pal,
                    isError: true,
                  ),
                  const SizedBox(height: 10),
                ],
                if (_batchReceipt != null) ...[
                  Container(
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      color: pal.card,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(
                        color: pal.ink.withValues(alpha: 0.45),
                      ),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '批量提交回执：新建排队 ${_batchReceipt!.submitted} 份 · 已有 ${_batchReceipt!.existing} 份 · 未受理 ${_batchReceipt!.rejected.length} 份',
                          style: TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w600,
                            color: pal.ink,
                          ),
                        ),
                        const SizedBox(height: 4),
                        const Text(
                          '已提交仅表示进入服务器队列，不等于已保存完成。',
                          style: TextStyle(
                            fontSize: 11.5,
                            color: AveraTokens.textDim,
                          ),
                        ),
                        if (_batchReceipt!.rejected.isNotEmpty) ...[
                          const SizedBox(height: 6),
                          for (final r in _batchReceipt!.rejected.take(6))
                            Padding(
                              padding: const EdgeInsets.only(bottom: 3),
                              child: Text(
                                '• ${r.label}：${r.message}',
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 11,
                                  color: AveraTokens.danger,
                                ),
                              ),
                            ),
                          if (_batchReceipt!.rejected.length > 6)
                            Text(
                              '另有 ${_batchReceipt!.rejected.length - 6} 项未受理。',
                              style: const TextStyle(
                                fontSize: 11,
                                color: AveraTokens.textFaint,
                              ),
                            ),
                        ],
                        const SizedBox(height: 8),
                        GlassCapsule(
                          label: '前往任务列表查看进度',
                          active: true,
                          fontSize: 11.5,
                          padH: 10,
                          padV: 5,
                          onTap: () {
                            setState(() => _tab = 0);
                            _syncPollTimer();
                            unawaited(_loadTasks(reset: true));
                          },
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 12),
                ],
                // Step 1: Select Target Library
                const Text(
                  '1. 选择目标本地片库',
                  style: TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                const SizedBox(height: 6),
                if (_targetsKnown && _targets.isEmpty && !_batchLoading)
                  _noTargetGuidance(pal)
                else if (_targets.isEmpty && _batchLoading)
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 8),
                    child: Text(
                      '正在读取可用本地片库…',
                      style: TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textFaint,
                      ),
                    ),
                  )
                else
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      for (final t in _targets)
                        GlassCapsule(
                          label:
                              t.freeBytes != null && t.freeBytes! > 0
                                  ? '${t.name} · 余 ${sizeText(t.freeBytes!)}'
                                  : t.name,
                          active: _batchTargetKey == t.libraryKey,
                          fontSize: 11.5,
                          padH: 10,
                          padV: 6,
                          onTap:
                              _batchSubmitting
                                  ? null
                                  : () {
                                    if (_batchTargetKey == t.libraryKey) return;
                                    setState(() {
                                      _batchTargetKey = t.libraryKey;
                                      _selectedSources.clear();
                                      _autoSelectSummary = '';
                                      _batchReceipt = null;
                                    });
                                    if (_batchPrechecked ||
                                        _selectedActor != null ||
                                        _batchQuery.isNotEmpty) {
                                      unawaited(_runBatchPrecheck(reset: true));
                                    }
                                  },
                        ),
                    ],
                  ),
                const SizedBox(height: 14),
                // Step 2: Search by actor or work
                const Text(
                  '2. 按演员、片名或番号预检',
                  style: TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
                const SizedBox(height: 6),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 2,
                  ),
                  decoration: BoxDecoration(
                    color: pal.card,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AveraTokens.stroke),
                  ),
                  child: Row(
                    children: [
                      const Icon(
                        Icons.search_rounded,
                        size: 18,
                        color: AveraTokens.textFaint,
                      ),
                      const SizedBox(width: 6),
                      Expanded(
                        child: TextField(
                          controller: _batchSearchCtrl,
                          enabled: !_batchSubmitting,
                          style: const TextStyle(
                            fontSize: 13,
                            color: AveraTokens.textPrimary,
                          ),
                          textInputAction: TextInputAction.search,
                          decoration: const InputDecoration(
                            isDense: true,
                            border: InputBorder.none,
                            hintText: '输入演员名、作品名或番号',
                            hintStyle: TextStyle(
                              fontSize: 12,
                              color: AveraTokens.textFaint,
                            ),
                          ),
                          onChanged: (_) => setState(() {}),
                          onSubmitted: (v) {
                            if (!canSearch) return;
                            setState(() {
                              _batchQuery = v.trim();
                              _selectedActor = null;
                            });
                            unawaited(_runBatchPrecheck(reset: true));
                          },
                        ),
                      ),
                      if (_batchSearchCtrl.text.isNotEmpty)
                        IconButton(
                          icon: const Icon(
                            Icons.close_rounded,
                            size: 17,
                            color: AveraTokens.textFaint,
                          ),
                          constraints: const BoxConstraints(
                            minWidth: 32,
                            minHeight: 32,
                          ),
                          padding: EdgeInsets.zero,
                          onPressed:
                              _batchSubmitting
                                  ? null
                                  : () {
                                    _batchSearchCtrl.clear();
                                    setState(() => _batchQuery = '');
                                  },
                        ),
                      TextButton(
                        style: TextButton.styleFrom(
                          foregroundColor: pal.ink,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 4,
                          ),
                          minimumSize: const Size(0, 30),
                        ),
                        onPressed:
                            canSearch
                                ? () {
                                  setState(() {
                                    _batchQuery = _batchSearchCtrl.text.trim();
                                    _selectedActor = null;
                                  });
                                  unawaited(_runBatchPrecheck(reset: true));
                                }
                                : null,
                        child: const Text('预检', style: TextStyle(fontSize: 12)),
                      ),
                    ],
                  ),
                ),
                if (_batchTargetKey.isEmpty && _targets.isNotEmpty) ...[
                  const SizedBox(height: 6),
                  const Text(
                    '请先在上方选择一个目标本地片库后再预检。',
                    style: TextStyle(fontSize: 11.5, color: AveraTokens.gold),
                  ),
                ],
                if (_selectedActor != null) ...[
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      GlassCapsule(
                        label: '按演员：${_selectedActor!.name}',
                        active: true,
                        fontSize: 11.5,
                        padH: 10,
                        padV: 5,
                      ),
                      GlassCapsule(
                        label: '清除演员筛选',
                        dim: true,
                        fontSize: 11,
                        padH: 9,
                        padV: 5,
                        onTap:
                            _batchSubmitting
                                ? null
                                : () {
                                  setState(() => _selectedActor = null);
                                  if (_batchTargetKey.isNotEmpty &&
                                      _batchQuery.isNotEmpty) {
                                    unawaited(_runBatchPrecheck(reset: true));
                                  }
                                },
                      ),
                    ],
                  ),
                ],
                if (_batchActors.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  const Text(
                    '匹配演员（点按直接按该演员预检）',
                    style: TextStyle(
                      fontSize: 11,
                      color: AveraTokens.textFaint,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      for (final a in _batchActors)
                        GlassCapsule(
                          label:
                              a.works > 0 ? '${a.name} (${a.works})' : a.name,
                          active: _selectedActor?.id == a.id,
                          fontSize: 11.5,
                          padH: 10,
                          padV: 5,
                          onTap:
                              canSearch
                                  ? () {
                                    setState(() => _selectedActor = a);
                                    unawaited(_runBatchPrecheck(reset: true));
                                  }
                                  : null,
                        ),
                    ],
                  ),
                ],
                const SizedBox(height: 12),
                if (_batchLoading)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 28),
                    child: Center(
                      child: CircularProgressIndicator(color: pal.accent),
                    ),
                  )
                else if (_batchError.isNotEmpty)
                  _noticeBox(_batchError, pal: pal, isError: true)
                else if (_batchPrechecked) ...[
                  Container(
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: pal.cardHi,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: AveraTokens.stroke),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '命中有片源影片 $_batchMatched 部 · 可存候选 $_batchTotal 部 · 当前已加载 ${_batchItems.length} 部（单次上限 $_batchMaxChoices 份文件）',
                          style: const TextStyle(
                            fontSize: 11.5,
                            color: AveraTokens.textDim,
                            fontFeatures: [FontFeature.tabularFigures()],
                          ),
                        ),
                        if (_batchItems.isNotEmpty) ...[
                          const SizedBox(height: 8),
                          Wrap(
                            spacing: 8,
                            runSpacing: 8,
                            children: [
                              GlassCapsule(
                                label: '勾选单版本作品',
                                active: true,
                                fontSize: 11.5,
                                padH: 10,
                                padV: 6,
                                onTap:
                                    _batchSubmitting
                                        ? null
                                        : _autoSelectUnambiguous,
                              ),
                              if (_selectedSources.isNotEmpty)
                                GlassCapsule(
                                  label: '清空已选 (${_selectedSources.length})',
                                  dim: true,
                                  fontSize: 11.5,
                                  padH: 10,
                                  padV: 6,
                                  onTap:
                                      _batchSubmitting
                                          ? null
                                          : () => setState(() {
                                            _selectedSources.clear();
                                            _autoSelectSummary = '';
                                          }),
                                ),
                            ],
                          ),
                        ],
                        if (_autoSelectSummary.isNotEmpty) ...[
                          const SizedBox(height: 6),
                          Text(
                            _autoSelectSummary,
                            style: TextStyle(
                              fontSize: 11.5,
                              height: 1.4,
                              color: pal.ink,
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                  const SizedBox(height: 10),
                  if (_batchItems.isEmpty)
                    const AveraEmptyState(
                      icon: Icons.check_circle_outline_rounded,
                      title: '暂无可保存的候选影片',
                      subtitle: '命中影片可能均已在目标片库中，或当前条件下无可用片源。',
                    )
                  else ...[
                    for (final item in _batchItems)
                      _buildBatchItemCard(item, pal),
                    if (_batchHasMore)
                      Padding(
                        padding: const EdgeInsets.only(top: 6),
                        child: Center(
                          child: GlassCapsule(
                            label: _batchLoadingMore ? '加载中…' : '加载更多候选',
                            fontSize: 11.5,
                            padH: 14,
                            padV: 7,
                            dim: _batchLoadingMore,
                            onTap:
                                _batchLoadingMore
                                    ? null
                                    : () => _runBatchPrecheck(reset: false),
                          ),
                        ),
                      ),
                  ],
                ],
              ],
            ],
          ),
        ),
        if (!_batchUnsupported && _selectedSources.isNotEmpty)
          Container(
            padding: const EdgeInsets.fromLTRB(16, 10, 16, 10),
            decoration: BoxDecoration(
              color: pal.bgRaised,
              border: const Border(
                top: BorderSide(color: AveraTokens.stroke, width: 0.75),
              ),
            ),
            child: SafeArea(
              top: false,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '已选 ${_selectedSources.length}/$_batchMaxChoices 份文件（${selectedWorkIds.length} 部影片） · 已知大小 ${knownCount > 0 ? sizeText(knownBytes) : '0 B'}（$knownCount 份） · 未知大小 $unknownCount 份',
                    style: const TextStyle(
                      fontSize: 11.5,
                      color: AveraTokens.textDim,
                      fontFeatures: [FontFeature.tabularFigures()],
                    ),
                  ),
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Expanded(
                        child: Opacity(
                          opacity: canSubmit ? 1.0 : 0.55,
                          child: GlassPrimaryButton(
                            label:
                                _batchSubmitting
                                    ? '提交中…'
                                    : '核对并批量提交 (${_selectedSources.length} 份)',
                            icon: Icons.storage_rounded,
                            height: 40,
                            busy: _batchSubmitting,
                            onTap: canSubmit ? _confirmAndSubmitBatch : null,
                          ),
                        ),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
      ],
    );
  }

  Widget _buildBatchItemCard(LocalCopyBatchItem item, AveraPalette pal) {
    final eligible =
        item.sources.where((s) => s.canSaveTo(_batchTargetKey)).toList();
    if (eligible.isEmpty) return const SizedBox.shrink();
    final isAmbiguous =
        !item.hasLocal && item.unambiguousSourcesFor(_batchTargetKey) == null;
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.stroke),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            item.displayHeading,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w600,
              color: AveraTokens.textPrimary,
            ),
          ),
          if (item.hasLocal || isAmbiguous) ...[
            const SizedBox(height: 4),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                if (item.hasLocal)
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 7,
                      vertical: 2,
                    ),
                    decoration: BoxDecoration(
                      color: AveraTokens.gold.withValues(alpha: 0.16),
                      borderRadius: BorderRadius.circular(6),
                    ),
                    child: const Text(
                      '已有其他本地版 · 一键跳过',
                      style: TextStyle(fontSize: 10.5, color: AveraTokens.gold),
                    ),
                  ),
                if (isAmbiguous)
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 7,
                      vertical: 2,
                    ),
                    decoration: BoxDecoration(
                      color: pal.cardHi,
                      borderRadius: BorderRadius.circular(6),
                      border: Border.all(color: AveraTokens.stroke, width: 0.6),
                    ),
                    child: const Text(
                      '多版或分组 · 请手动勾选',
                      style: TextStyle(
                        fontSize: 10.5,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  ),
              ],
            ),
          ],
          const SizedBox(height: 6),
          for (final src in eligible)
            Builder(
              builder: (_) {
                final checked = _selectedSources.containsKey(src.sourceId);
                final sizeStr =
                    src.hasKnownSize ? sizeText(src.sizeBytes!) : '大小未知';
                final meta = <String>[
                  if (src.libraryName.isNotEmpty) src.libraryName,
                  sizeStr,
                ].join(' · ');
                return InkWell(
                  borderRadius: BorderRadius.circular(8),
                  onTap:
                      _batchSubmitting
                          ? null
                          : () => _toggleBatchSource(item, src),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(vertical: 5),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        SizedBox(
                          width: 24,
                          height: 24,
                          child: Checkbox(
                            value: checked,
                            activeColor: pal.accent,
                            checkColor: pal.onAccent,
                            onChanged:
                                _batchSubmitting
                                    ? null
                                    : (_) => _toggleBatchSource(item, src),
                          ),
                        ),
                        const SizedBox(width: 6),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                src.displayTitle,
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 12.5,
                                  color: AveraTokens.textPrimary,
                                ),
                              ),
                              if (src.secondaryFileHint.isNotEmpty)
                                Text(
                                  src.secondaryFileHint,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 10.5,
                                    color: AveraTokens.textFaint,
                                  ),
                                ),
                              Text(
                                meta,
                                style: const TextStyle(
                                  fontSize: 11,
                                  color: AveraTokens.textDim,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                );
              },
            ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final allowed =
        app.isLoggedIn && app.isAdmin && _scopeKeyFor(app) == _loadedScope;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            const NavHeader(
              title: '本地保存管理',
              subtitle: '存到 AVera 所在电脑或 NAS 的片库',
            ),
            if (!allowed)
              const Expanded(
                child: AveraEmptyState(
                  icon: Icons.lock_outline_rounded,
                  title: '需管理员登录',
                  subtitle: '当前账号状态或服务已变化，请以管理员重新登录后进入。',
                ),
              )
            else ...[
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 2, 16, 8),
                child: Row(
                  children: [
                    Expanded(
                      child: GlassCapsule(
                        label: '任务列表',
                        active: _tab == 0,
                        fontSize: 12,
                        padH: 10,
                        padV: 7,
                        onTap: () {
                          if (_tab == 0) return;
                          setState(() => _tab = 0);
                          _syncPollTimer();
                          unawaited(_loadTasks(reset: true, silent: true));
                        },
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: GlassCapsule(
                        label: '批量保存',
                        active: _tab == 1,
                        fontSize: 12,
                        padH: 10,
                        padV: 7,
                        onTap: () {
                          if (_tab == 1) return;
                          setState(() => _tab = 1);
                          _syncPollTimer();
                          unawaited(_ensureBatchTargetsLoaded());
                        },
                      ),
                    ),
                  ],
                ),
              ),
              Expanded(
                child: _tab == 0 ? _buildTasksTab(pal) : _buildBatchTab(pal),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
