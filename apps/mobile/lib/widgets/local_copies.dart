import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart' show SchedulerPhase;
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../pages/detail_page.dart';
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
    '${app.isLoggedIn ? 1 : 0}|${app.api.hasAuth ? 1 : 0}|${app.isAdmin ? 1 : 0}|${app.currentUser.id}|${app.role}|${app.displayName}|${app.api.activeBase}|${app.api.sessionKey}';

String _str(dynamic raw) => raw is String ? raw.trim() : '';

String _firstStr(List<dynamic> values) {
  for (final v in values) {
    final s = _str(v);
    if (s.isNotEmpty) return s;
  }
  return '';
}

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

double? _posDouble(dynamic raw) {
  if (raw is num && raw.isFinite && raw > 0) return raw.toDouble();
  if (raw is String) {
    final v = double.tryParse(raw.trim());
    if (v != null && v.isFinite && v > 0) return v;
  }
  return null;
}

int? _nonNegRoundedInt(dynamic raw) {
  if (raw is int) return raw >= 0 ? raw : null;
  if (raw is num && raw.isFinite && raw >= 0) return raw.round();
  if (raw is String) {
    final v = double.tryParse(raw.trim());
    if (v != null && v.isFinite && v >= 0) return v.round();
  }
  return null;
}

String _formatRateBps(double bps) {
  if (!bps.isFinite || bps <= 0) return '';
  if (bps >= 1024 * 1024 * 1024) {
    return '${(bps / (1024 * 1024 * 1024)).toStringAsFixed(2)} GB/s';
  }
  if (bps >= 1024 * 1024) {
    return '${(bps / (1024 * 1024)).toStringAsFixed(1)} MB/s';
  }
  if (bps >= 1024) {
    return '${(bps / 1024).toStringAsFixed(0)} KB/s';
  }
  return '${bps.round()} B/s';
}

String _formatEtaSeconds(int seconds) {
  if (seconds < 0) return '';
  if (seconds < 60) return '约 ${seconds < 1 ? 1 : seconds} 秒';
  final mins = seconds ~/ 60;
  final remSec = seconds % 60;
  if (mins < 60) {
    return remSec > 0 ? '约 $mins 分 $remSec 秒' : '约 $mins 分钟';
  }
  final hours = mins ~/ 60;
  final remMin = mins % 60;
  return remMin > 0 ? '约 $hours 小时 $remMin 分' : '约 $hours 小时';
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

List<int> _posIntListOf(dynamic raw) {
  if (raw is! List) return const [];
  final out = <int>[];
  for (final e in raw) {
    final v = _posInt(e);
    if (v != null && !out.contains(v)) out.add(v);
  }
  return List<int>.unmodifiable(out);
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

bool _isNetworkError(Object err) {
  if (err is TimeoutException) return true;
  if (err is ApiException) {
    return err.statusCode == 408 || err.statusCode == 504;
  }
  final s = err.toString().toLowerCase();
  return s.contains('socket') ||
      s.contains('timeout') ||
      s.contains('timed out') ||
      s.contains('connection') ||
      s.contains('network') ||
      s.contains('offline') ||
      s.contains('failed host') ||
      s.contains('handshake') ||
      s.contains('clientexception');
}

String _bytesTextZeroable(int bytes) => bytes <= 0 ? '0 B' : sizeText(bytes);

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
    this.mountChoice = '',
    this.targetKeys = const [],
    this.sameCutIds = const [],
    this.isLocal = false,
    this.available,
    this.usesNetwork = false,
    this.method = '',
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
  final String mountChoice;
  final List<String> targetKeys;
  final List<int> sameCutIds;
  final bool isLocal;
  final bool? available;
  final bool usesNetwork;
  final String method;
  final int? partGroup;
  final int? partNumber;
  final int? partCount;

  bool get isVerifiedAvailableLocal => isLocal && available == true;

  String get methodDisplay => _methodLabel(method);

  bool get isDedicatedFetch => methodDisplay == '专用取回';

  bool get isPart => partNumber != null && partNumber! > 0;

  bool get hasKnownSize => sizeBytes != null && sizeBytes! > 0;

  bool get hasMountFallback =>
      sourceId > 0 && mountChoice.isNotEmpty && targetKeys.isNotEmpty;

  bool canMountFallbackTo(String targetKey) =>
      hasMountFallback &&
      targetKey.isNotEmpty &&
      targetKeys.contains(targetKey);

  bool canSaveTo(String targetKey, {bool useMountFallback = false}) {
    if (canCopyFlag &&
        sourceId > 0 &&
        choice.isNotEmpty &&
        targetKey.isNotEmpty &&
        targetKeys.contains(targetKey)) {
      return true;
    }
    return useMountFallback && canMountFallbackTo(targetKey);
  }

  bool get canSaveAny =>
      canCopyFlag && sourceId > 0 && choice.isNotEmpty && targetKeys.isNotEmpty;

  bool canSaveAnyWith({bool useMountFallback = false}) =>
      canSaveAny || (useMountFallback && hasMountFallback);

  bool usesMountFallbackChoice(bool useMountFallback) =>
      useMountFallback && mountChoice.isNotEmpty;

  String effectiveChoice({bool useMountFallback = false}) =>
      usesMountFallbackChoice(useMountFallback) ? mountChoice : choice;

  String effectiveMethodDisplay({bool useMountFallback = false}) =>
      usesMountFallbackChoice(useMountFallback)
          ? _methodLabel('mount')
          : methodDisplay;

  bool effectiveIsDedicatedFetch({bool useMountFallback = false}) =>
      usesMountFallbackChoice(useMountFallback) ? false : isDedicatedFetch;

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
    final mountChoice = _str(j['mount_choice']);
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
    final bool? availableFlag =
        j['available'] is bool
            ? j['available'] as bool
            : (j['online'] is bool
                ? (j['online'] as bool) && j['missing'] != true
                : (j['missing'] == true ? false : null));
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
      mountChoice: mountChoice,
      targetKeys: targetKeys,
      sameCutIds: _posIntListOf(j['same_cut_ids']),
      isLocal: isLocal,
      available: availableFlag,
      usesNetwork: usesNet,
      method: _str(j['method']),
      partGroup: _posInt(j['part_group']),
      partNumber: _posInt(j['part_number']),
      partCount: _posInt(j['part_count']),
    );
  }
}

String _methodLabel(String raw) {
  final m = raw.trim().toLowerCase();
  if (m.isEmpty) return '';
  switch (m) {
    case 'mount':
    case 'mounted':
    case 'mount_copy':
    case 'filesystem':
    case 'local_mount':
    case 'copy':
      return '普通挂载复制';
    case 'provider':
    case 'provider_fetch':
    case 'dedicated':
    case 'dedicated_fetch':
    case 'remote_fetch':
    case 'connector':
    case 'plugin':
    case 'fetch':
      return '专用取回';
    case 'link':
    case 'direct':
    case 'direct_link':
    case 'original_link':
    case 'url':
    case 'stream':
    case 'full_link':
    case 'source_link':
      return '完整原片链接';
    default:
      return _sanitizeMessage(raw);
  }
}

class LocalCopyJob {
  const LocalCopyJob({
    required this.jobId,
    this.itemId = 0,
    this.canonicalKey = '',
    this.sourceId = 0,
    this.localSourceId = 0,
    this.number = '',
    this.title = '',
    this.sourceTitle = '',
    this.filename = '',
    this.sourceLibraryName = '',
    this.targetLibraryKey = '',
    this.targetLibraryName = '',
    this.state = '',
    this.generation = 0,
    this.canCancel = false,
    this.cancelPending = false,
    this.remoteActive = false,
    this.method = '',
    this.copiedBytes = 0,
    this.totalBytes = 0,
    this.progressOverride,
    this.rateBps,
    this.etaSeconds,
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
  final String canonicalKey;
  final int sourceId;
  final int localSourceId;
  final String number;
  final String title;
  final String sourceTitle;
  final String filename;
  final String sourceLibraryName;
  final String targetLibraryKey;
  final String targetLibraryName;
  final String state;
  final int generation;
  final bool canCancel;
  final bool cancelPending;
  final bool remoteActive;
  final String method;
  final int copiedBytes;
  final int totalBytes;
  final double? progressOverride;
  final double? rateBps;
  final int? etaSeconds;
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

  bool get isCancelled => state == 'cancelled';

  bool get isFinalizingStage => state == 'checking' || state == 'indexing';

  bool get isActive =>
      !isCancelled &&
      (state == 'queued' ||
          state == 'copying' ||
          state == 'checking' ||
          state == 'indexing' ||
          pausing ||
          cancelPending);

  bool get isRunningStage =>
      !isCancelled &&
      (state == 'copying' || state == 'checking' || state == 'indexing');

  bool get isFinished => state == 'ready';

  bool get canCancelNow =>
      canCancel &&
      generation > 0 &&
      !cancelPending &&
      !isCancelled &&
      !isFinished &&
      !isFinalizingStage;

  bool get hasKnownTotal => totalBytes > 0;

  String get methodDisplay => _methodLabel(method);

  String get detailKey {
    final ck = canonicalKey.trim();
    if (ck.isNotEmpty) return ck;
    return '';
  }

  double? get progressRatio {
    if (totalBytes > 0) {
      return (copiedBytes / totalBytes).clamp(0.0, 1.0);
    }
    if (progressOverride != null && progressOverride! > 0) {
      return progressOverride;
    }
    return null;
  }

  String get stateLabel {
    if (isCancelled) return '已取消';
    if (cancelPending) return '正在取消';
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
      case 'cancelled':
        return '已取消';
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
      jobId: _firstStr([j['job_id'], j['id']]),
      itemId: _nonNegInt(j['item_id']) ?? 0,
      canonicalKey: _str(j['canonical_key']),
      sourceId: _nonNegInt(j['source_id']) ?? 0,
      localSourceId: _nonNegInt(j['local_source_id']) ?? 0,
      number: _firstStr([j['number'], j['item_number']]),
      title: _firstStr([j['title'], j['item_title']]),
      sourceTitle: _firstStr([
        j['source_title'],
        j['version_label'],
        j['label'],
      ]),
      filename: mediaDisplayName(
        _firstStr([j['filename'], j['source_filename'], j['file_name']]),
      ),
      sourceLibraryName: _sanitizeLabel(
        _firstStr([j['source_library_name'], j['library_name']]),
      ),
      targetLibraryKey: _firstStr([j['target_library_key'], j['target_key']]),
      targetLibraryName: _sanitizeLabel(
        _firstStr([j['target_library_name'], j['target_name']]),
        fallback: '本地片库',
      ),
      state: _str(j['state'] ?? j['status']).toLowerCase(),
      generation: _posInt(j['generation']) ?? 0,
      canCancel: j['can_cancel'] == true,
      cancelPending: j['cancel_pending'] == true,
      remoteActive: j['remote_active'] == true,
      method: _str(j['method']),
      copiedBytes: copied,
      totalBytes: total,
      progressOverride: prog,
      rateBps: _posDouble(j['rate_bps']),
      etaSeconds: _nonNegRoundedInt(j['eta_seconds']),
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

class LocalCopyQueueSnapshot {
  const LocalCopyQueueSnapshot({
    this.current,
    this.waiting = 0,
    this.nextTitles = const [],
    this.paused = 0,
    this.failed = 0,
  });

  final LocalCopyJob? current;
  final int waiting;
  final List<String> nextTitles;
  final int paused;
  final int failed;

  bool get hasRunningOrWaiting => current != null || waiting > 0;

  static LocalCopyQueueSnapshot? fromJson(dynamic raw) {
    if (raw is! Map) return null;
    final m = Map<String, dynamic>.from(raw);
    LocalCopyJob? cur;
    final rawCur = m['current'];
    if (rawCur is Map) {
      final parsed = LocalCopyJob.fromJson(Map<String, dynamic>.from(rawCur));
      if (parsed.jobId.isNotEmpty && const {'copying', 'checking', 'indexing'}.contains(parsed.state)) {
        cur = parsed;
      }
    }
    final nextTitles = <String>[];
    final rawNext = m['next_titles'];
    if (rawNext is List) {
      for (final entry in rawNext) {
        final cleaned = _sanitizeLabel(_str(entry));
        if (cleaned.isNotEmpty) {
          nextTitles.add(cleaned);
          if (nextTitles.length >= 3) break;
        }
      }
    }
    return LocalCopyQueueSnapshot(
      current: cur,
      waiting: _nonNegInt(m['waiting']) ?? 0,
      nextTitles: List<String>.unmodifiable(nextTitles),
      paused: _nonNegInt(m['paused']) ?? 0,
      failed: _nonNegInt(m['failed']) ?? 0,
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
    this.queue,
  });

  final bool canManage;
  final List<LocalCopyJob> jobs;
  final LocalCopyCounts counts;
  final bool hasMore;
  final List<LocalCopyTarget> targets;
  final bool hasTargetsField;
  final LocalCopyQueueSnapshot? queue;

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
      queue: LocalCopyQueueSnapshot.fromJson(j['queue']),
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
  List<LocalCopySource>? unambiguousSourcesFor(
    String targetKey, {
    bool useMountFallback = false,
  }) {
    if (hasLocal) return null;
    final eligible =
        sources
            .where(
              (s) => s.canSaveTo(targetKey, useMountFallback: useMountFallback),
            )
            .toList();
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
  if (job.isCancelled) return AveraTokens.textDim;
  if (job.cancelPending || job.pausing) return AveraTokens.gold;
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
    case 'cancelled':
      return AveraTokens.textDim;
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

Widget _buildMountFallbackToggle({
  required AveraPalette pal,
  required bool value,
  required bool disabled,
  required String title,
  required String subtitle,
  required ValueChanged<bool> onChanged,
}) {
  return Material(
    color: value ? pal.cardHi : pal.card,
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(10),
      side: BorderSide(
        color: value ? pal.ink.withValues(alpha: 0.55) : AveraTokens.stroke,
        width: value ? 1.0 : 0.75,
      ),
    ),
    clipBehavior: Clip.antiAlias,
    child: InkWell(
      onTap: disabled ? null : () => onChanged(!value),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SizedBox(
              width: 24,
              height: 24,
              child: Checkbox(
                value: value,
                activeColor: pal.accent,
                checkColor: pal.onAccent,
                onChanged: disabled ? null : (v) => onChanged(v == true),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    title,
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                      color: value ? pal.ink : AveraTokens.textPrimary,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    subtitle,
                    style: const TextStyle(
                      fontSize: 11,
                      height: 1.4,
                      color: AveraTokens.textDim,
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    ),
  );
}

Future<bool> _confirmCancelJob(BuildContext context, LocalCopyJob job) async {
  final ok = await showDialog<bool>(
    context: context,
    builder: (ctx) {
      final pal = AveraThemeScope.paletteOf(ctx);
      final versionText = job.versionDisplay;
      final extra = <String>[
        '• 只结束本次到电脑或 NAS 的本地保存，并清理本次未完成的暂存文件。',
        '• 云端原件及已完成的本地副本会完整保留，不受影响。',
        if (job.remoteActive)
          '• 已触发的外部或远端任务可能仍在继续，取消不会要求远端删除，也不会自动重投。',
      ].join('\n');
      return AlertDialog(
        backgroundColor: pal.bgRaised,
        title: const Text(
          '取消本地保存？',
          style: TextStyle(
            fontSize: 16,
            fontWeight: FontWeight.bold,
            color: AveraTokens.textPrimary,
          ),
        ),
        content: SingleChildScrollView(
          child: Text(
            '确定取消「${job.workHeading}${versionText.isNotEmpty ? ' · $versionText' : ''}」的本地保存吗？\n\n$extra',
            style: const TextStyle(
              fontSize: 13,
              height: 1.5,
              color: AveraTokens.textDim,
            ),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('暂不'),
          ),
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            style: TextButton.styleFrom(foregroundColor: AveraTokens.danger),
            child: const Text('确认取消'),
          ),
        ],
      );
    },
  );
  return ok == true;
}

String _cancelFeedbackText(
  LocalCopyJob? updated, {
  required bool hadRemoteActive,
}) {
  if (updated == null) return '已提交取消请求，请以最新任务状态为准。';
  final remote = updated.remoteActive || hadRemoteActive;
  if (updated.isCancelled) {
    return remote
        ? '已取消本次本地保存并清理暂存，云端原件已保留；外部任务可能仍在继续，不会要求远端删除或重投。'
        : '已取消本次本地保存并清理未完成暂存，云端原件与已完成副本已保留。';
  }
  if (updated.cancelPending) {
    return remote
        ? '已阻止入库，正在等待清理本次暂存；外部任务可能继续，不会要求远端删除或重投。'
        : '已阻止入库，正在等待本次未完成暂存清理完成。';
  }
  if (updated.isFinished) {
    return '文件已完成核验入库，已保留完成的本地副本。';
  }
  return '任务状态已更新：${updated.stateLabel}。';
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

String _transferred(int bytes) => bytes > 0 ? sizeText(bytes) : '0 B';

String _jobProgressDetailText(LocalCopyJob job) {
  final ratio = job.progressRatio;
  final pct = ratio != null ? '${(ratio * 100).floor()}%' : '';
  if (job.cancelPending) {
    return '正在取消 · 已阻止入库，等待清理';
  }
  if (job.pausing) {
    if (job.totalBytes > 0) {
      return '正在暂停 · $pct · ${_transferred(job.copiedBytes)} / ${sizeText(job.totalBytes)}';
    }
    if (job.copiedBytes > 0) {
      return '正在暂停 · 已复制 ${sizeText(job.copiedBytes)}';
    }
    return '正在暂停';
  }
  switch (job.state) {
    case 'checking':
      return ratio != null && ratio >= 1.0
          ? '已传 100% · 正在校验，尚未完成'
          : '正在校验，尚未完成';
    case 'indexing':
      return ratio != null && ratio >= 1.0
          ? '已传 100% · 正在入库，尚未完成'
          : '正在入库，尚未完成';
    case 'copying':
      if (job.totalBytes > 0) {
        return '$pct · ${_transferred(job.copiedBytes)} / ${sizeText(job.totalBytes)}';
      }
      if (job.copiedBytes > 0) {
        return '已复制 ${sizeText(job.copiedBytes)} · 大小未知';
      }
      return '复制中 · 大小未知';
    case 'queued':
      return job.totalBytes > 0 ? '排队中 · ${sizeText(job.totalBytes)}' : '排队等候中';
    default:
      return '';
  }
}

String _jobSpeedEtaText(LocalCopyJob job) {
  if (job.state != 'copying' || job.pausing || job.cancelPending || job.isCancelled) {
    return '';
  }
  final rate = job.rateBps != null ? _formatRateBps(job.rateBps!) : '';
  final eta = job.etaSeconds != null ? _formatEtaSeconds(job.etaSeconds!) : '';
  if (rate.isNotEmpty && eta.isNotEmpty) {
    return '当前文件 $rate · 剩余 $eta';
  }
  if (rate.isNotEmpty) return '当前文件 $rate';
  if (eta.isNotEmpty) return '当前文件剩余 $eta';
  return '';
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
  VoidCallback? onOpenDetail,
  VoidCallback? onPause,
  VoidCallback? onRetry,
  VoidCallback? onCancel,
  VoidCallback? onDiscard,
}) {
  final stateColor = _jobStateColor(job, pal);
  final ratio = job.progressRatio;
  final updatedText = _formatUpdatedAt(job.updatedAt);
  final versionText = job.versionDisplay;
  final methodText = job.methodDisplay;
  final fileHint =
      job.filename.isNotEmpty && job.filename != versionText
          ? job.filename
          : '';
  final activeProgressText = job.isActive ? _jobProgressDetailText(job) : '';
  final speedEtaText = job.isActive ? _jobSpeedEtaText(job) : '';
  final bytesText =
      activeProgressText.isNotEmpty
          ? ''
          : (job.totalBytes > 0
              ? '${_transferred(job.copiedBytes)} / ${sizeText(job.totalBytes)}'
              : (job.copiedBytes > 0 ? '已复制 ${sizeText(job.copiedBytes)}' : ''));
  final metaParts = <String>[
    if (methodText.isNotEmpty) methodText,
    if (job.sourceLibraryName.isNotEmpty) '来自 ${job.sourceLibraryName}',
    if (job.targetLibraryName.isNotEmpty) '存到 ${job.targetLibraryName}',
    if (bytesText.isNotEmpty) bytesText,
    if (updatedText.isNotEmpty) updatedText,
  ];
  final showPause =
      canManage && job.canPause && !job.pausing && !job.cancelPending && !job.isCancelled;
  final showRetry =
      canManage && job.canRetry && !job.pausing && !job.cancelPending && !job.isCancelled;
  final showCancel = canManage && job.canCancelNow && onCancel != null;
  final showDiscard =
      canManage && job.canDiscard && !job.pausing && !job.cancelPending && !job.isCancelled;
  final showFinalizingHint =
      canManage && job.isFinalizingStage && !job.cancelPending && !job.isCancelled;
  final canOpenWork = showWorkHeading && onOpenDetail != null && job.detailKey.isNotEmpty;

  final headingText = Text(
    showWorkHeading
        ? job.workHeading
        : (versionText.isNotEmpty ? versionText : job.workHeading),
    maxLines: 2,
    overflow: TextOverflow.ellipsis,
    style: const TextStyle(
      fontSize: 13,
      fontWeight: FontWeight.w600,
      color: AveraTokens.textPrimary,
    ),
  );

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
                  if (canOpenWork)
                    GestureDetector(
                      behavior: HitTestBehavior.opaque,
                      onTap: onOpenDetail,
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.center,
                        children: [
                          Flexible(child: headingText),
                          const SizedBox(width: 2),
                          Icon(
                            Icons.chevron_right_rounded,
                            size: 16,
                            color: pal.ink,
                          ),
                        ],
                      ),
                    )
                  else
                    headingText,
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
          if (activeProgressText.isNotEmpty || speedEtaText.isNotEmpty) ...[
            const SizedBox(height: 5),
            Wrap(
              spacing: 8,
              runSpacing: 2,
              children: [
                if (activeProgressText.isNotEmpty)
                  Text(
                    activeProgressText,
                    style: TextStyle(
                      fontSize: 11,
                      color:
                          job.state == 'checking' || job.state == 'indexing'
                              ? pal.ink
                              : AveraTokens.textDim,
                      fontFeatures: const [FontFeature.tabularFigures()],
                    ),
                  ),
                if (speedEtaText.isNotEmpty)
                  Text(
                    speedEtaText,
                    style: TextStyle(
                      fontSize: 11,
                      color: pal.ink,
                      fontFeatures: const [FontFeature.tabularFigures()],
                    ),
                  ),
              ],
            ),
          ],
        ],
        if (!job.isFinished &&
            !job.isCancelled &&
            !job.cancelPending &&
            job.resumeBytes > 0) ...[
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
        ] else if (job.state == 'failed' &&
            !job.verifyOnly &&
            !job.cancelPending &&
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
        if (job.cancelPending) ...[
          const SizedBox(height: 5),
          Text(
            job.remoteActive
                ? '已阻止入库，正在等待清理本次暂存；外部任务可能继续，不会要求远端删除或重投。'
                : '已阻止入库，正在等待本次未完成暂存清理完成。',
            style: const TextStyle(
              fontSize: 11,
              height: 1.35,
              color: AveraTokens.gold,
            ),
          ),
        ] else if (showFinalizingHint) ...[
          const SizedBox(height: 5),
          const Text(
            '正在核验或落位入库，此时不可取消，以保护刚写入的本地副本。',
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
        if (showPause || showRetry || showCancel || showDiscard) ...[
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
                              : job.state == 'paused' ? '开始复制' : '重新复制'),
                  active: true,
                  fontSize: 11,
                  padH: 10,
                  padV: 5,
                  dim: busy,
                  onTap: busy ? null : onRetry,
                ),
              if (showCancel)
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
                  onPressed: busy ? null : onCancel,
                  child: Text(
                    busy ? '处理中…' : '取消保存',
                    style: const TextStyle(fontSize: 11.5),
                  ),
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
                  child: Text(
                    job.resumeBytes > 0 ? '丢弃暂存' : '移除任务',
                    style: const TextStyle(fontSize: 11.5),
                  ),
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

enum _SpaceCheckStatus {
  checking,
  ready,
  unknown,
  unsupported,
  failed,
  networkLost,
  authBlocked,
  invalidated,
}

class _LocalCopyConfirmResult {
  const _LocalCopyConfirmResult({
    required this.confirmed,
    required this.target,
  });

  final bool confirmed;
  final LocalCopyTarget target;
}

class _LocalCopyConfirmDialog extends StatefulWidget {
  const _LocalCopyConfirmDialog({
    required this.expectedScope,
    required this.title,
    required this.initialTarget,
    required this.requiredKnownBytes,
    required this.unknownSizeCount,
    required this.isBatch,
    required this.summaryBuilder,
    required this.notes,
    this.switchableTargets = const [],
    this.canReturnToSwitchTarget = false,
  });

  final String expectedScope;
  final String title;
  final LocalCopyTarget initialTarget;
  final int requiredKnownBytes;
  final int unknownSizeCount;
  final bool isBatch;
  final Widget Function(
    BuildContext context,
    LocalCopyTarget target,
    String freeHint,
  )
  summaryBuilder;
  final String notes;
  final List<LocalCopyTarget> switchableTargets;
  final bool canReturnToSwitchTarget;

  @override
  State<_LocalCopyConfirmDialog> createState() =>
      _LocalCopyConfirmDialogState();
}

class _LocalCopyConfirmDialogState extends State<_LocalCopyConfirmDialog>
    with WidgetsBindingObserver {
  late LocalCopyTarget _activeTarget;
  _SpaceCheckStatus _status = _SpaceCheckStatus.checking;
  int? _availableBytes;
  int _checkSeq = 0;
  bool _appResumed = true;
  bool _invalidated = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _activeTarget = widget.initialTarget;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _checkSpace();
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_isScopeAlive()) {
      _invalidateAndClose();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _appResumed = false;
      _invalidateAndClose();
    } else if (state == AppLifecycleState.resumed) {
      _appResumed = true;
    }
  }

  @override
  void dispose() {
    _checkSeq++;
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  bool _isScopeAlive() {
    if (!mounted || _invalidated) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn &&
        app.api.hasAuth &&
        app.isAdmin &&
        _scopeKeyFor(app) == widget.expectedScope;
  }

  void _invalidateAndClose() {
    if (_invalidated) return;
    _invalidated = true;
    _checkSeq++;
    _availableBytes = null;
    _status = _SpaceCheckStatus.invalidated;
    if (!mounted) return;
    final route = ModalRoute.of(context);
    if (route == null || !route.isActive) return;
    void remove() {
      if (route.isActive) route.navigator?.removeRoute(route);
    }

    if (WidgetsBinding.instance.schedulerPhase ==
        SchedulerPhase.persistentCallbacks) {
      WidgetsBinding.instance.addPostFrameCallback((_) => remove());
    } else {
      remove();
    }
  }

  Future<void> _checkSpace() async {
    if (!mounted || _invalidated || !_appResumed || !_isScopeAlive()) {
      _invalidateAndClose();
      return;
    }
    final targetKey = _activeTarget.libraryKey;
    if (targetKey.isEmpty) {
      setState(() {
        _status = _SpaceCheckStatus.authBlocked;
        _availableBytes = null;
      });
      return;
    }
    final seq = ++_checkSeq;
    setState(() {
      _status = _SpaceCheckStatus.checking;
      _availableBytes = null;
    });
    try {
      final app = AveraAppScope.of(context);
      final res = await app.api.postJson(
        '$_kLocalCopiesBase/space',
        body: {'target_library_key': targetKey},
        timeout: const Duration(seconds: 12),
      );
      if (!mounted ||
          _invalidated ||
          !_appResumed ||
          seq != _checkSeq ||
          targetKey != _activeTarget.libraryKey) {
        return;
      }
      if (!_isScopeAlive()) {
        _invalidateAndClose();
        return;
      }
      if (!res.containsKey('available_bytes')) {
        setState(() {
          _availableBytes = null;
          _status = _SpaceCheckStatus.failed;
        });
        return;
      }
      final rawAvail = res['available_bytes'];
      final avail = _nonNegInt(rawAvail);
      setState(() {
        _availableBytes = avail;
        _status =
            avail != null
                ? _SpaceCheckStatus.ready
                : (rawAvail == null
                    ? _SpaceCheckStatus.unknown
                    : _SpaceCheckStatus.failed);
      });
    } catch (err) {
      if (!mounted ||
          _invalidated ||
          !_appResumed ||
          seq != _checkSeq ||
          targetKey != _activeTarget.libraryKey) {
        return;
      }
      if (!_isScopeAlive()) {
        _invalidateAndClose();
        return;
      }
      setState(() {
        _availableBytes = null;
        if (err is ApiException &&
            (err.statusCode == 401 || err.statusCode == 403)) {
          _status = _SpaceCheckStatus.authBlocked;
        } else if (_isUnsupportedStatus(err)) {
          _status = _SpaceCheckStatus.unsupported;
        } else if (_isNetworkError(err)) {
          _status = _SpaceCheckStatus.networkLost;
        } else {
          _status = _SpaceCheckStatus.failed;
        }
      });
    }
  }

  void _switchTarget(LocalCopyTarget next) {
    if (_invalidated ||
        next.libraryKey.isEmpty ||
        next.libraryKey == _activeTarget.libraryKey) {
      return;
    }
    setState(() {
      _activeTarget = next;
      _availableBytes = null;
      _status = _SpaceCheckStatus.checking;
    });
    unawaited(_checkSpace());
  }

  bool get _isInsufficient =>
      _status == _SpaceCheckStatus.ready &&
      _availableBytes != null &&
      widget.requiredKnownBytes > 0 &&
      _availableBytes! < widget.requiredKnownBytes;

  bool get _canConfirm =>
      !_invalidated &&
      _appResumed &&
      _isScopeAlive() &&
      !_isInsufficient &&
      (_status == _SpaceCheckStatus.ready ||
          _status == _SpaceCheckStatus.unknown ||
          _status == _SpaceCheckStatus.unsupported);

  String get _freeHint {
    switch (_status) {
      case _SpaceCheckStatus.checking:
        return '（正在核对空间…）';
      case _SpaceCheckStatus.ready:
        if (_availableBytes == null) return '';
        return '（可用 ${_bytesTextZeroable(_availableBytes!)}，已扣除预留和队列）';
      case _SpaceCheckStatus.unsupported:
        final fb = _activeTarget.freeBytes;
        return fb != null && fb > 0 ? '（可用 ${sizeText(fb)}）' : '';
      case _SpaceCheckStatus.unknown:
      case _SpaceCheckStatus.failed:
      case _SpaceCheckStatus.networkLost:
      case _SpaceCheckStatus.authBlocked:
      case _SpaceCheckStatus.invalidated:
        return '';
    }
  }

  void _handleConfirm() {
    if (!_canConfirm || !_isScopeAlive()) return;
    Navigator.of(
      context,
    ).pop(_LocalCopyConfirmResult(confirmed: true, target: _activeTarget));
  }

  Widget? _buildSpaceBox(AveraPalette pal) {
    switch (_status) {
      case _SpaceCheckStatus.checking:
        return Container(
          width: double.infinity,
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
          decoration: BoxDecoration(
            color: pal.cardHi,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: AveraTokens.stroke, width: 0.75),
          ),
          child: Row(
            children: [
              SizedBox(
                width: 14,
                height: 14,
                child: CircularProgressIndicator(
                  strokeWidth: 2,
                  color: pal.accent,
                ),
              ),
              const SizedBox(width: 8),
              const Expanded(
                child: Text(
                  '正在核对目标剩余空间（已扣除预留和队列）…',
                  style: TextStyle(
                    fontSize: 11.5,
                    height: 1.4,
                    color: AveraTokens.textDim,
                  ),
                ),
              ),
            ],
          ),
        );
      case _SpaceCheckStatus.ready:
        if (_isInsufficient) {
          final needStr = sizeText(widget.requiredKnownBytes);
          final availStr = _bytesTextZeroable(_availableBytes!);
          final msg =
              widget.isBatch
                  ? '目标片库可用空间不足：仅已知大小部分就需要 $needStr，当前可用 $availStr（已扣除预留和队列）${widget.unknownSizeCount > 0 ? '，另有 ${widget.unknownSizeCount} 份未知大小' : ''}。先不提交，可释放空间后重新检查、精简勾选或更换目标片库。'
                  : '目标片库可用空间不足：需要 $needStr，当前可用 $availStr（已扣除预留和队列）。先不提交，可释放空间后重新检查或更换目标片库。';
          return _noticeBox(msg, pal: pal, isError: true);
        }
        if (widget.unknownSizeCount > 0) {
          final msg =
              widget.isBatch
                  ? '所选包含 ${widget.unknownSizeCount} 份未知大小文件，提交后将按实际执行时检查剩余空间。'
                  : '当前片源大小未知，提交后将按实际执行时检查剩余空间。';
          return _noticeBox(msg, pal: pal);
        }
        return null;
      case _SpaceCheckStatus.unknown:
        return _noticeBox(
          '暂未能获取目标剩余空间，提交后将按实际执行时检查。',
          pal: pal,
        );
      case _SpaceCheckStatus.unsupported:
        return _noticeBox(
          '当前服务端暂不支持提交前核对空间，提交后将按实际执行时检查。',
          pal: pal,
        );
      case _SpaceCheckStatus.failed:
        return _noticeBox(
          '空间核对失败，暂不提交，请稍后点击重新检查。',
          pal: pal,
          isError: true,
        );
      case _SpaceCheckStatus.networkLost:
        return _noticeBox(
          '网络连接已失效或超时，暂不提交，请恢复网络后点击重新检查。',
          pal: pal,
          isError: true,
        );
      case _SpaceCheckStatus.authBlocked:
        return _noticeBox(
          '登录状态或管理员权限已失效，暂不提交，请关闭后重新登录。',
          pal: pal,
          isError: true,
        );
      case _SpaceCheckStatus.invalidated:
        return null;
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_invalidated || !_isScopeAlive()) return const SizedBox.shrink();
    final pal = AveraThemeScope.paletteOf(context);
    final spaceBox = _buildSpaceBox(pal);
    final otherTargets =
        widget.switchableTargets
            .where((t) => t.libraryKey != _activeTarget.libraryKey)
            .toList();
    final showRecheck =
        _status != _SpaceCheckStatus.checking &&
        _status != _SpaceCheckStatus.authBlocked &&
        _status != _SpaceCheckStatus.unsupported;
    final showReturnSwitch =
        _isInsufficient &&
        otherTargets.isEmpty &&
        widget.canReturnToSwitchTarget;

    return AlertDialog(
      backgroundColor: pal.bgRaised,
      title: Text(
        widget.title,
        style: const TextStyle(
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
            widget.summaryBuilder(context, _activeTarget, _freeHint),
            if (spaceBox != null) ...[
              const SizedBox(height: 8),
              spaceBox,
            ],
            if (_isInsufficient && otherTargets.isNotEmpty) ...[
              const SizedBox(height: 8),
              const Text(
                '更换目标片库',
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w600,
                  color: AveraTokens.textPrimary,
                ),
              ),
              const SizedBox(height: 6),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  for (final t in otherTargets)
                    GlassCapsule(
                      label: t.name,
                      fontSize: 11,
                      padH: 9,
                      padV: 5,
                      onTap: () => _switchTarget(t),
                    ),
                ],
              ),
            ],
            const SizedBox(height: 8),
            Text(
              widget.notes,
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
          onPressed: () => Navigator.of(context).pop(null),
          child: Text(showReturnSwitch ? '换目标' : '取消'),
        ),
        if (showRecheck)
          TextButton(
            onPressed: _checkSpace,
            child: const Text('重新检查'),
          ),
        TextButton(
          onPressed: _canConfirm ? _handleConfirm : null,
          child: const Text('确认提交'),
        ),
      ],
    );
  }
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
  bool _queuedNoticeTracked = false;
  String _queuedNoticeJobId = '';
  String _queuedNoticeScope = '';
  String _loadedScope = '';
  int _loadSeq = 0;
  int _sessionGen = 0;
  final Set<String> _busyJobIds = <String>{};
  LocalCopyItemData? _data;
  int? _selectedSourceId;
  String _selectedTargetKey = '';
  bool _useMountFallback = false;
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
      _useMountFallback = false;
      _error = '';
      _notice = '';
      _clearQueuedNoticeTracking();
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
    if (resumed && (_hasActiveJobs || _queuedNoticeTracked) && !_pollInFlight) {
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
    _useMountFallback = false;
    _notice = '';
    _clearQueuedNoticeTracking();
    _error = app.isLoggedIn && app.isAdmin ? '' : '账号或服务会话已变化，当前操作已失效。';
    _loading = app.isLoggedIn && app.isAdmin;
    if (app.isLoggedIn && app.isAdmin) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    }
  }

  void _clearQueuedNoticeTracking() {
    _queuedNoticeTracked = false;
    _queuedNoticeJobId = '';
    _queuedNoticeScope = '';
  }

  void _reconcileQueuedNotice(LocalCopyItemData parsed, String reqScope) {
    if (!_queuedNoticeTracked || _noticeIsError) return;
    if (_queuedNoticeScope != reqScope) {
      _clearQueuedNoticeTracking();
      _notice = '';
      return;
    }
    LocalCopyJob? matched;
    if (_queuedNoticeJobId.isNotEmpty) {
      for (final j in parsed.jobs) {
        if (j.jobId == _queuedNoticeJobId) {
          matched = j;
          break;
        }
      }
    }
    if (matched == null) {
      _clearQueuedNoticeTracking();
      _notice = '';
      return;
    }
    if (matched.state == 'queued') return;
    if (matched.isFinished) {
      _clearQueuedNoticeTracking();
      final localId = matched.localSourceId;
      _notice = parsed.sources.any((s) => s.sourceId == localId && s.isVerifiedAvailableLocal)
          ? '已保存在本地，任务已完成。' : '';
    } else if (matched.isRunningStage &&
        !matched.pausing &&
        !matched.cancelPending) {
      _notice = '任务已开始（${matched.stateLabel}），可在下方查看进度。';
    } else {
      _clearQueuedNoticeTracking();
      _notice = '';
    }
  }

  bool _hasVerifiedLocalCopy(LocalCopyItemData data, LocalCopySource src) {
    if (src.isVerifiedAvailableLocal) return true;
    final byId = <int, LocalCopySource>{
      for (final s in data.sources) s.sourceId: s,
    };
    for (final cutId in src.sameCutIds) {
      if (cutId == src.sourceId) continue;
      final peer = byId[cutId];
      if (peer != null && peer.isVerifiedAvailableLocal) return true;
    }
    for (final peer in data.sources) {
      if (peer.sourceId != src.sourceId &&
          peer.isVerifiedAvailableLocal &&
          peer.sameCutIds.contains(src.sourceId)) {
        return true;
      }
    }
    // A historic job does not prove that today's origin is the same cut.
    return false;
  }

  bool _isAlive(String expectedScope) {
    if (!mounted) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn &&
        app.api.hasAuth &&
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
    for (final s in data.sources) {
      if (s.hasMountFallback && _targetsForSource(data, s).isNotEmpty) {
        return s;
      }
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
    final prevSourceId = _selectedSourceId;
    final src = _currentSource(data);
    _selectedSourceId = src?.sourceId;
    final allowed = _targetsForSource(data, src);
    if (allowed.isEmpty) {
      _selectedTargetKey = '';
    } else if (!allowed.any((t) => t.libraryKey == _selectedTargetKey)) {
      _selectedTargetKey = allowed.first.libraryKey;
    }
    if (prevSourceId != _selectedSourceId ||
        src == null ||
        !src.hasMountFallback ||
        allowed.isEmpty ||
        !data.canManage) {
      _useMountFallback = false;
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
        _useMountFallback = false;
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
        _reconcileQueuedNotice(parsed, reqScope);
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
    List<LocalCopyTarget> allowedTargets, {
    required bool useMountFallback,
  }) async {
    final activeFallback =
        useMountFallback && source.usesMountFallbackChoice(true);
    if (_submitting ||
        !data.canManage ||
        !source.canSaveTo(
          target.libraryKey,
          useMountFallback: activeFallback,
        )) {
      return;
    }
    final submitChoice = source.effectiveChoice(
      useMountFallback: activeFallback,
    );
    if (submitChoice.isEmpty) return;
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    if (!_isAlive(reqScope) || !_appResumed) return;

    final gen = _sessionGen;
    final sizeLabel =
        source.hasKnownSize ? sizeText(source.sizeBytes!) : '大小未知';
    final methodText = source.effectiveMethodDisplay(
      useMountFallback: activeFallback,
    );
    final methodSummary =
        activeFallback && methodText.isNotEmpty
            ? '$methodText（仅本次备用，可能较慢）'
            : methodText;
    final notes = [
      '• 副本将存到运行 AVera 的电脑或 NAS。手机离线需另选。',
      '• 原片文件完整保留，不会被删除或修改。',
      if (activeFallback)
        '• 仅本次改走普通挂载复制（可能较慢），不会改变后续默认方式。',
      if (source.effectiveIsDedicatedFetch(useMountFallback: activeFallback))
        '• 专用取回中途暂停或取消只影响 AVera 接收，外部服务可能仍在继续。',
      '• ${source.usesNetwork ? '该版本来自网盘或远端存储，复制会消耗对应网盘流量与服务器网络。' : '复制会占用目标片库存储空间，若经由远端存储将消耗对应流量。'}',
    ].join('\n');

    final result = await showDialog<_LocalCopyConfirmResult>(
      context: context,
      builder:
          (_) => _LocalCopyConfirmDialog(
            expectedScope: reqScope,
            title: '确认保存到电脑或 NAS？',
            initialTarget: target,
            switchableTargets: allowedTargets,
            requiredKnownBytes: source.hasKnownSize ? source.sizeBytes! : 0,
            unknownSizeCount: source.hasKnownSize ? 0 : 1,
            isBatch: false,
            notes: notes,
            summaryBuilder: (_, activeTarget, freeHint) => Column(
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
                  '${methodSummary.isNotEmpty ? '方式：$methodSummary\n' : ''}大小：$sizeLabel\n目标片库：${activeTarget.name}$freeHint',
                  style: const TextStyle(
                    fontSize: 12.5,
                    height: 1.5,
                    color: AveraTokens.textDim,
                  ),
                ),
              ],
            ),
          ),
    );
    if (result == null ||
        !result.confirmed ||
        !_isAlive(reqScope) ||
        !_appResumed ||
        gen != _sessionGen ||
        (activeFallback && !_useMountFallback)) {
      return;
    }
    final chosenTarget = result.target;
    if (!source.canSaveTo(
      chosenTarget.libraryKey,
      useMountFallback: activeFallback,
    )) {
      return;
    }

    setState(() {
      _selectedTargetKey = chosenTarget.libraryKey;
      _submitting = true;
      _notice = '';
      _noticeIsError = false;
      _clearQueuedNoticeTracking();
    });
    try {
      final res = await app.api.postJson(
        _kLocalCopiesBase,
        body: {
          'item_id': widget.itemId,
          'source_id': source.sourceId,
          'target_library_key': chosenTarget.libraryKey,
          'choice': submitChoice,
        },
        timeout: const Duration(seconds: 20),
      );
      if (!_isAlive(reqScope) || gen != _sessionGen) return;
      final submittedJob = _extractJobFromResponse(res);
      final existing =
          res['existing'] == true ||
          res['reused'] == true ||
          res['created'] == false;
      final serverMsg = _sanitizeMessage(res['message']);
      _markMutated();
      setState(() {
        _submitting = false;
        _useMountFallback = false;
        _noticeIsError = false;
        if (submittedJob != null && submittedJob.isFinished) {
          _clearQueuedNoticeTracking();
          _notice = '已保存在本地，任务已完成。';
        } else if (submittedJob != null &&
            submittedJob.isRunningStage &&
            !submittedJob.pausing &&
            !submittedJob.cancelPending) {
          _queuedNoticeTracked = true;
          _queuedNoticeJobId = submittedJob.jobId;
          _queuedNoticeScope = reqScope;
          _notice = '任务已开始（${submittedJob.stateLabel}），可在下方查看进度。';
        } else {
          _queuedNoticeTracked = true;
          _queuedNoticeJobId = submittedJob?.jobId ?? '';
          _queuedNoticeScope = reqScope;
          _notice =
              serverMsg.isNotEmpty
                  ? serverMsg
                  : (existing
                      ? '该版本已在队列中或已存在任务，可在下方查看进度。'
                      : '已提交排队（已提交不等于已保存，请在下方或任务列表查看进度）。');
        }
      });
      await _load(silent: true);
    } catch (err) {
      if (!_isAlive(reqScope) || gen != _sessionGen) return;
      setState(() {
        _submitting = false;
        _clearQueuedNoticeTracking();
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
    if (action == 'pause' &&
        (!job.canPause || job.pausing || job.cancelPending || job.isCancelled)) {
      return;
    }
    if (action == 'retry' &&
        (!job.canRetry || job.pausing || job.cancelPending || job.isCancelled)) {
      return;
    }
    if (action == 'cancel' && !job.canCancelNow) return;
    if (action == 'discard' &&
        (!job.canDiscard || job.pausing || job.cancelPending || job.isCancelled)) {
      return;
    }

    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    if (!_isAlive(reqScope)) return;

    if (action == 'cancel') {
      final confirmed = await _confirmCancelJob(context, job);
      if (!confirmed || !_isAlive(reqScope)) return;
    } else if (action == 'discard') {
      final confirmed = await _confirmDiscardJob(context, job);
      if (!confirmed || !_isAlive(reqScope)) return;
    }

    final gen = _sessionGen;
    setState(() {
      _busyJobIds.add(job.jobId);
      _notice = '';
      _noticeIsError = false;
      _clearQueuedNoticeTracking();
    });
    try {
      final encodedId = Uri.encodeComponent(job.jobId);
      final res = await app.api.postJson(
        '$_kLocalCopiesBase/$encodedId/$action',
        query:
            action == 'cancel'
                ? <String, String>{'generation': '${job.generation}'}
                : null,
        body:
            action == 'cancel'
                ? const <String, dynamic>{'confirm': true}
                : const <String, dynamic>{},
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
        } else if (action == 'cancel') {
          _notice = _cancelFeedbackText(
            updated,
            hadRemoteActive: job.remoteActive,
          );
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
        app.isLoggedIn &&
        app.api.hasAuth &&
        app.isAdmin &&
        _scopeKeyFor(app) == _loadedScope;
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
    final canOfferFallback =
        alive &&
        data != null &&
        data.canManage &&
        selectedSource != null &&
        selectedSource.hasMountFallback &&
        allowedTargets.isNotEmpty;
    final activeFallback = canOfferFallback && _useMountFallback;
    final canSubmit =
        alive &&
        !_submitting &&
        data != null &&
        data.canManage &&
        selectedSource != null &&
        selectedTarget != null &&
        selectedSource.canSaveTo(
          selectedTarget.libraryKey,
          useMountFallback: activeFallback,
        );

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
            SizedBox(
              width: double.infinity,
              child: Wrap(
                spacing: 8,
                runSpacing: 6,
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  const Text(
                    '保存到本地（电脑 / NAS）',
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 15.5,
                      fontWeight: FontWeight.bold,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      if (alive && !_unsupported)
                        GlassCapsule(
                          label: '任务管理',
                          fontSize: 11,
                          padH: 9,
                          padV: 5,
                          onTap: _openManagePage,
                        ),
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
                ],
              ),
            ),
            const SizedBox(height: 4),
            const Text(
              '「保存到本地」指存到运行 AVera 的电脑或 NAS 片库，非手机离线缓存，不影响原片与收藏。',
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
                              final usesFallback =
                                  picked &&
                                  activeFallback &&
                                  src.usesMountFallbackChoice(true);
                              final saveableDefault = src.canSaveAny;
                              final hasFallback =
                                  data.canManage &&
                                  src.hasMountFallback &&
                                  _targetsForSource(data, src).isNotEmpty;
                              final saveableNow = src.canSaveAnyWith(
                                useMountFallback: usesFallback,
                              );
                              final verifiedLocal = _hasVerifiedLocalCopy(
                                data,
                                src,
                              );
                              final localBadge =
                                  src.isVerifiedAvailableLocal
                                      ? '已保存在本地'
                                      : '已有本地副本';
                              final statusText =
                                  usesFallback
                                      ? (verifiedLocal
                                          ? '$localBadge · 仅本次备用（可能较慢）'
                                          : '仅本次备用（可能较慢）')
                                      : saveableDefault
                                      ? (verifiedLocal
                                          ? '$localBadge · 可存到其他目录'
                                          : '可保存')
                                      : (verifiedLocal
                                          ? (hasFallback
                                              ? '$localBadge · 可选备用'
                                              : localBadge)
                                          : (hasFallback
                                              ? '默认不可保存 · 可选备用'
                                              : '不可保存'));
                              final methodText = src.effectiveMethodDisplay(
                                useMountFallback: usesFallback,
                              );
                              final sizeStr =
                                  src.hasKnownSize
                                      ? sizeText(src.sizeBytes!)
                                      : '大小未知';
                              final meta = <String>[
                                if (src.libraryName.isNotEmpty) src.libraryName,
                                if (methodText.isNotEmpty) methodText,
                                sizeStr,
                                statusText,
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
                                                if (_selectedSourceId !=
                                                    src.sourceId) {
                                                  _useMountFallback = false;
                                                }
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
                                                        (saveableNow ||
                                                                verifiedLocal)
                                                            ? pal.ink
                                                            : AveraTokens
                                                                .textFaint,
                                                  ),
                                                ),
                                                if (!saveableDefault &&
                                                    src.reason.isNotEmpty) ...[
                                                  const SizedBox(height: 3),
                                                  Text(
                                                    verifiedLocal
                                                        ? src.reason
                                                        : (usesFallback
                                                            ? '原方式说明：${src.reason}'
                                                            : '不可保存原因：${src.reason}'),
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
                        if (!selectedSource.canSaveAny) ...[
                          if (_hasVerifiedLocalCopy(data, selectedSource))
                            _noticeBox(
                              selectedSource.isVerifiedAvailableLocal
                                  ? '当前版本已保存在本地，可直接播放。'
                                  : '当前版本已有本地副本，可直接播放本地版本。',
                              pal: pal,
                              highlight: true,
                            )
                          else
                            _noticeBox(
                              selectedSource.reason.isNotEmpty
                                  ? '所选版本当前不可保存：${selectedSource.reason}'
                                  : '所选版本当前不可保存（可能已在目标片库中或片源暂不可用）。',
                              pal: pal,
                            ),
                          if (canOfferFallback) const SizedBox(height: 8),
                        ],
                        if (canOfferFallback) ...[
                          _buildMountFallbackToggle(
                            pal: pal,
                            value: activeFallback,
                            disabled: _submitting,
                            title: '仅本次改用普通挂载复制（备用）',
                            subtitle:
                                activeFallback
                                    ? '已选仅本次改走普通挂载复制，可能较慢；切换版本、提交、换号或重开后恢复默认。'
                                    : (selectedSource.canSaveAny
                                        ? '${selectedSource.methodDisplay.isNotEmpty ? '当前默认方式：${selectedSource.methodDisplay}。' : '当前按默认方式保存。'}勾选后仅本次改走普通挂载复制，可能较慢。'
                                        : '默认不会自动降级；勾选后仅本次改走普通挂载复制，可能较慢。'),
                            onChanged:
                                (v) => setState(() => _useMountFallback = v),
                          ),
                          if (selectedSource.canSaveAnyWith(
                                useMountFallback: activeFallback,
                              ) &&
                              allowedTargets.isNotEmpty)
                            const SizedBox(height: 8),
                        ],
                        if (selectedSource.canSaveAnyWith(
                              useMountFallback: activeFallback,
                            ) &&
                            allowedTargets.isNotEmpty) ...[
                          if (allowedTargets.length == 1)
                            _noticeBox(
                              '保存目标：${allowedTargets.first.name}'
                              '${allowedTargets.first.freeBytes != null && allowedTargets.first.freeBytes! > 0 ? '（余 ${sizeText(allowedTargets.first.freeBytes!)}）' : ''}'
                              '${activeFallback ? ' · 方式：${selectedSource.effectiveMethodDisplay(useMountFallback: true)}（仅本次备用，可能较慢）' : (selectedSource.methodDisplay.isNotEmpty ? ' · 方式：${selectedSource.methodDisplay}' : '')}'
                              ' · 存到运行 AVera 的电脑或 NAS（原片保留 · 大小：${selectedSource.hasKnownSize ? sizeText(selectedSource.sizeBytes!) : '大小未知'}）。点击下方确认后开始。',
                              pal: pal,
                            )
                          else ...[
                            const Text(
                              '目标本地片库（电脑 / NAS）',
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
                              '${activeFallback ? '方式：${selectedSource.effectiveMethodDisplay(useMountFallback: true)}（仅本次备用，可能较慢） · ' : (selectedSource.methodDisplay.isNotEmpty ? '方式：${selectedSource.methodDisplay} · ' : '')}原片完整保留 · 大小：${selectedSource.hasKnownSize ? sizeText(selectedSource.sizeBytes!) : '大小未知'} · ${selectedSource.usesNetwork ? '复制将消耗网盘/远端流量与服务器网络' : '将写入运行 AVera 的电脑或 NAS 片库'}。点击下方按钮核对确认后才提交。',
                              pal: pal,
                            ),
                          ],
                          const SizedBox(height: 10),
                          Row(
                            children: [
                              Expanded(
                                child: Opacity(
                                  opacity: canSubmit ? 1.0 : 0.55,
                                  child: GlassPrimaryButton(
                                    label:
                                        _submitting
                                            ? '提交中…'
                                            : (allowedTargets.length == 1
                                                ? '确认保存到电脑 / NAS'
                                                : '核对并保存到片库'),
                                    icon: Icons.storage_rounded,
                                    height: 40,
                                    busy: _submitting,
                                    onTap:
                                        canSubmit
                                            ? () => _confirmAndSubmit(
                                              data,
                                              selectedSource,
                                              selectedTarget!,
                                              allowedTargets,
                                              useMountFallback: activeFallback,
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
                            onCancel: () => _jobAction(job, 'cancel'),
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
          '存到运行 AVera 的电脑或 NAS（非手机离线），查看进度、取消与断点',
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
  LocalCopyQueueSnapshot? _queue;
  List<LocalCopyJob> _jobs = const [];
  Set<String> _firstPageJobIds = <String>{};
  bool _hasExtraPages = false;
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
  Duration? _pollCadence;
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
  bool _batchUseMountFallback = false;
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
    if (resumed && _routeCurrent && _tab == 0 && !_pollInFlight && !_tasksLoading && !_tasksLoadingMore) {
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
    _firstPageJobIds = <String>{};
    _hasExtraPages = false;
    _counts = const LocalCopyCounts();
    _queue = null;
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
    _batchUseMountFallback = false;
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
        app.api.hasAuth &&
        app.isAdmin &&
        _scopeKeyFor(app) == expectedScope &&
        _loadedScope == expectedScope;
  }

  bool get _hasActiveTasks =>
      _counts.active > 0 ||
      (_queue?.hasRunningOrWaiting ?? false) ||
      _jobs.any((j) => j.isActive);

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
        _canManage &&
        (_hasActiveTasks || _queue != null);
    if (!shouldPoll) {
      _pollTimer?.cancel();
      _pollTimer = null;
      return;
    }
    final cadence =
        (_queue?.current?.pausing == true ||
                _queue?.current?.cancelPending == true ||
                _jobs.any((j) => j.cancelPending))
            ? const Duration(milliseconds: 900)
            : _hasActiveTasks
            ? const Duration(milliseconds: 2500)
            : const Duration(seconds: 12);
    if (_pollCadence != cadence) {
      _pollTimer?.cancel();
      _pollTimer = null;
      _pollCadence = cadence;
    }
    _pollTimer ??= Timer.periodic(cadence, (_) {
      if (!mounted ||
          _tab != 0 ||
          !_routeCurrent ||
          !_appResumed ||
          _pollInFlight ||
          _tasksLoading ||
          _tasksLoadingMore ||
          _selectMode ||
          _batchControlling ||
          _busyJobIds.isNotEmpty) {
        return;
      }
      if (!_hasActiveTasks && _queue == null) {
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
      _batchUseMountFallback = false;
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
    _pollInFlight = silent;
    if (!silent) {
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
      // Only progress changed? Preserve previously loaded history. When a
      // transition shifts the boundary, rebuild it from the server instead.
      final keepHistory = reset && silent && _hasExtraPages && parsed.hasMore &&
          parsed.counts.all == _counts.all && parsed.counts.active == _counts.active &&
          parsed.counts.attention == _counts.attention && parsed.counts.ready == _counts.ready &&
          parsed.jobs.length == _firstPageJobIds.length &&
          parsed.jobs.every((job) => _firstPageJobIds.contains(job.jobId));
      setState(() {
        _manageUnsupported = false;
        _canManage = parsed.canManage;
        _counts = parsed.counts;
        _queue = parsed.queue;
        _mergeTargets(parsed.targets, known: parsed.hasTargetsField);
        if (reset) {
          final freshIds = <String>{};
          final freshJobs = <LocalCopyJob>[];
          for (final job in parsed.jobs) {
            if (freshIds.add(job.jobId)) freshJobs.add(job);
          }
          if (keepHistory) {
            final preservedTail = _jobs
                .where(
                  (j) =>
                      !_firstPageJobIds.contains(j.jobId) &&
                      !freshIds.contains(j.jobId),
                )
                .toList();
            final cur = parsed.queue?.current;
            final updatedTail =
                cur == null
                    ? preservedTail
                    : preservedTail
                        .map((j) => j.jobId == cur.jobId ? cur : j)
                        .toList();
            _jobs = [...freshJobs, ...updatedTail];
            if (updatedTail.isEmpty) {
              _hasExtraPages = false;
              _tasksHasMore = parsed.hasMore;
            }
          } else {
            _jobs = freshJobs;
            _hasExtraPages = false;
            _tasksHasMore = parsed.hasMore;
          }
          _firstPageJobIds = freshIds;
        } else {
          final seen = _jobs.map((e) => e.jobId).toSet();
          final appended =
              parsed.jobs.where((e) => seen.add(e.jobId)).toList();
          if (appended.isNotEmpty) {
            _hasExtraPages = true;
          }
          _jobs = [..._jobs, ...appended];
          _tasksHasMore = parsed.hasMore;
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
      if (silent && seq == _tasksSeq) _pollInFlight = false;
    }
  }

  Future<void> _controlSingleJob(LocalCopyJob job, String action) async {
    if (!_canManage || _busyJobIds.contains(job.jobId) || _batchControlling) {
      return;
    }
    if (action == 'pause' &&
        (!job.canPause || job.pausing || job.cancelPending || job.isCancelled)) {
      return;
    }
    if (action == 'retry' &&
        (!job.canRetry || job.pausing || job.cancelPending || job.isCancelled)) {
      return;
    }
    if (action == 'cancel' && !job.canCancelNow) return;
    if (action == 'discard' &&
        (!job.canDiscard || job.pausing || job.cancelPending || job.isCancelled)) {
      return;
    }

    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    if (!_isAlive(reqScope)) return;

    if (action == 'cancel') {
      final confirmed = await _confirmCancelJob(context, job);
      if (!confirmed || !_isAlive(reqScope)) return;
    } else if (action == 'discard') {
      final confirmed = await _confirmDiscardJob(context, job);
      if (!confirmed || !_isAlive(reqScope)) return;
    }

    final gen = _sessionGen;
    _tasksSeq++;
    _pollInFlight = false;
    setState(() {
      _tasksLoadingMore = false;
      _busyJobIds.add(job.jobId);
      _tasksNotice = '';
      _tasksNoticeIsError = false;
    });
    _syncPollTimer();
    try {
      final encodedId = Uri.encodeComponent(job.jobId);
      final res = await app.api.postJson(
        '$_kLocalCopiesBase/$encodedId/$action',
        query:
            action == 'cancel'
                ? <String, String>{'generation': '${job.generation}'}
                : null,
        body:
            action == 'cancel'
                ? const <String, dynamic>{'confirm': true}
                : const <String, dynamic>{},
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
        if (action == 'discard') {
          _jobs = _jobs.where((j) => j.jobId != job.jobId).toList();
          _firstPageJobIds.remove(job.jobId);
        } else if (updated != null) {
          _jobs =
              _jobs.map((j) => j.jobId == updated.jobId ? updated : j).toList();
          final q = _queue;
          if (q != null && q.current?.jobId == updated.jobId) {
            _queue = LocalCopyQueueSnapshot(
              current: updated.isRunningStage ? updated : null,
              waiting: q.waiting,
              nextTitles: q.nextTitles,
              paused: q.paused,
              failed: q.failed,
            );
          }
        }
        _selectedJobIds.remove(job.jobId);
        _tasksNoticeIsError = false;
        if (action == 'discard') {
          _tasksNotice = '已永久清除「${job.workHeading}」的未完成任务与暂存文件（原片已保留）。';
        } else if (action == 'cancel') {
          _tasksNotice = _cancelFeedbackText(
            updated,
            hadRemoteActive: job.remoteActive,
          );
        } else {
          // A pending acknowledgement soon becomes stale. Render the latest
          // job itself instead of pinning a conflicting status above it.
          _tasksNotice = updated == null ? '已提交操作，请以任务列表为准。' : '';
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
                  !j.pausing &&
                  !j.cancelPending &&
                  !j.isCancelled &&
                  (action == 'pause' ? j.canPause : j.canRetry),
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
          _batchUseMountFallback = false;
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
            _batchUseMountFallback = false;
          } else {
            final seen = _batchItems.map((e) => e.itemId).toSet();
            _batchItems = [
              ..._batchItems,
              ...parsed.items.where((e) => seen.add(e.itemId)),
            ];
            if (!_batchHasMountFallback) {
              _batchUseMountFallback = false;
            }
          }
        }
      });
    } catch (err) {
      if (!_isAlive(reqScope) || seq != _batchSeq) return;
      final authFailed =
          err is ApiException &&
          (err.statusCode == 401 || err.statusCode == 403);
      setState(() {
        _batchLoading = false;
        _batchLoadingMore = false;
        _batchUnsupported = _isUnsupportedStatus(err);
        if (authFailed) {
          _canManage = false;
          _selectedSources.clear();
          _batchUseMountFallback = false;
          _batchItems = const [];
          _batchActors = const [];
          _batchPrechecked = false;
        } else if (reset && !targetsOnly) {
          _selectedSources.clear();
          _batchUseMountFallback = false;
          _batchItems = const [];
          _batchPrechecked = false;
        }
        _batchError = _mapApiError(
          err,
          fallback: '批量预检失败，请检查网络后重试。',
          unsupportedText: '当前服务端版本暂不支持批量本地保存预检，请升级后再试。',
        );
      });
    }
  }

  int get _batchMountFallbackSourceCount {
    if (_batchTargetKey.isEmpty) return 0;
    int count = 0;
    for (final item in _batchItems) {
      for (final src in item.sources) {
        if (src.canMountFallbackTo(_batchTargetKey)) count++;
      }
    }
    return count;
  }

  bool get _batchHasMountFallback => _batchMountFallbackSourceCount > 0;

  void _setBatchUseMountFallback(bool next) {
    if (_batchSubmitting || _batchUseMountFallback == next) return;
    if (next && (!_canManage || !_batchHasMountFallback)) return;
    setState(() {
      _batchUseMountFallback = next;
      if (!next) {
        _selectedSources.removeWhere(
          (_, entry) => !entry.source.canSaveTo(_batchTargetKey),
        );
        _autoSelectSummary = '';
      }
    });
  }

  void _autoSelectUnambiguous() {
    if (_batchTargetKey.isEmpty || _batchItems.isEmpty) return;
    final useFallback = _batchUseMountFallback && _batchHasMountFallback;
    final next = <int, _SelectedBatchEntry>{};
    int pickedWorks = 0;
    int skippedHasLocal = 0;
    int skippedNeedFallback = 0;
    int skippedAmbiguous = 0;
    int skippedLimit = 0;

    for (final item in _batchItems) {
      if (item.hasLocal) {
        skippedHasLocal++;
        continue;
      }
      final unambiguous = item.unambiguousSourcesFor(
        _batchTargetKey,
        useMountFallback: useFallback,
      );
      if (unambiguous == null || unambiguous.isEmpty) {
        if (!useFallback &&
            !item.sources.any((s) => s.canSaveTo(_batchTargetKey)) &&
            item.sources.any((s) => s.canMountFallbackTo(_batchTargetKey))) {
          skippedNeedFallback++;
        } else {
          skippedAmbiguous++;
        }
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

    final totalSkipped =
        skippedHasLocal + skippedNeedFallback + skippedAmbiguous + skippedLimit;
    final skipParts = <String>[
      if (skippedHasLocal > 0) '已有其他本地版 $skippedHasLocal 部',
      if (skippedNeedFallback > 0) '需开启备用 $skippedNeedFallback 部',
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
    final activeFallback = _batchUseMountFallback && _batchHasMountFallback;
    if (!src.canSaveTo(_batchTargetKey, useMountFallback: activeFallback)) {
      return;
    }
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
    if (!_isAlive(reqScope) || !_appResumed) return;

    final gen = _sessionGen;
    final submitTargetKey = _batchTargetKey;
    final useMountFallback = _batchUseMountFallback && _batchHasMountFallback;
    final entries =
        _selectedSources.values
            .where(
              (e) =>
                  e.source.canSaveTo(
                    submitTargetKey,
                    useMountFallback: useMountFallback,
                  ) &&
                  e.source
                      .effectiveChoice(useMountFallback: useMountFallback)
                      .isNotEmpty,
            )
            .toList();
    if (entries.isEmpty) return;
    if (entries.length > _batchMaxChoices) {
      setState(() {
        _batchNoticeIsError = true;
        _batchNotice = '已选文件数超过单次上限 $_batchMaxChoices 份，请精简后再提交。';
      });
      return;
    }
    LocalCopyTarget? target;
    for (final t in _targets) {
      if (t.libraryKey == submitTargetKey) {
        target = t;
        break;
      }
    }
    final resolvedTarget =
        target ?? LocalCopyTarget(libraryKey: submitTargetKey, name: '本地片库');

    int knownBytes = 0;
    int knownCount = 0;
    int unknownCount = 0;
    int fallbackCount = 0;
    final workIds = <int>{};
    final localWorkIds = <int>{};
    final methods = <String>[];
    bool hasDedicatedFetch = false;
    for (final e in entries) {
      workIds.add(e.itemId);
      if (e.hasLocal) localWorkIds.add(e.itemId);
      if (e.source.hasKnownSize) {
        knownBytes += e.source.sizeBytes!;
        knownCount++;
      } else {
        unknownCount++;
      }
      if (e.source.usesMountFallbackChoice(useMountFallback)) {
        fallbackCount++;
      }
      final m = e.source.effectiveMethodDisplay(
        useMountFallback: useMountFallback,
      );
      if (m.isNotEmpty && !methods.contains(m)) methods.add(m);
      if (e.source.effectiveIsDedicatedFetch(
        useMountFallback: useMountFallback,
      )) {
        hasDedicatedFetch = true;
      }
    }

    final notes = [
      '• 副本将存到运行 AVera 的电脑或 NAS。手机离线需另选。',
      '• 所有原片文件完整保留，不会被删除或修改。',
      if (fallbackCount > 0)
        '• 仅本次对 $fallbackCount 份带备用选项的片源改走普通挂载复制（可能较慢），其余片源仍按默认方式，提交后恢复默认。',
      if (hasDedicatedFetch)
        '• 包含专用取回任务，中途暂停或取消只影响 AVera 接收，外部服务可能仍在继续。',
      '• 来自网盘或远端存储的文件将消耗网盘流量与服务器网络。',
      '• 提交仅代表加入服务端队列，不等于已保存完成。',
    ].join('\n');

    final result = await showDialog<_LocalCopyConfirmResult>(
      context: context,
      builder:
          (_) => _LocalCopyConfirmDialog(
            expectedScope: reqScope,
            title: '确认批量提交到本地片库？',
            initialTarget: resolvedTarget,
            canReturnToSwitchTarget: _targets.length > 1,
            requiredKnownBytes: knownBytes,
            unknownSizeCount: unknownCount,
            isBatch: true,
            notes: notes,
            summaryBuilder: (_, activeTarget, freeHint) => Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '目标片库：${activeTarget.name}$freeHint\n'
                  '总文件数：${entries.length} 份（涉及 ${workIds.length} 部影片）\n'
                  '${methods.isNotEmpty ? '方式：${methods.join(' / ')}${fallbackCount > 0 ? '（含 $fallbackCount 份仅本次备用，可能较慢）' : ''}\n' : ''}'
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
              ],
            ),
          ),
    );
    if (result == null ||
        !result.confirmed ||
        !_isAlive(reqScope) ||
        !_appResumed ||
        gen != _sessionGen ||
        _batchTargetKey != submitTargetKey ||
        (_batchUseMountFallback && _batchHasMountFallback) !=
            useMountFallback ||
        _selectedSources.isEmpty) {
      return;
    }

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
                    'target_library_key': submitTargetKey,
                    'choice': e.source.effectiveChoice(
                      useMountFallback: useMountFallback,
                    ),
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
        _batchUseMountFallback = false;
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

  Future<void> _openDetailForJob(LocalCopyJob job) async {
    final key = job.detailKey;
    if (key.isEmpty) return;
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKeyFor(app);
    if (!_isAlive(reqScope)) return;
    _pollTimer?.cancel();
    _pollTimer = null;
    await Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => DetailPage(canonicalKey: key)),
    );
    if (!_isAlive(reqScope)) return;
    _syncPollTimer();
    unawaited(_loadTasks(reset: true, silent: true));
  }

  void _jumpToBucket(String nextBucket) {
    if (_bucket == nextBucket) return;
    setState(() {
      _bucket = nextBucket;
      _selectedJobIds.clear();
      _selectMode = false;
    });
    _loadTasks(reset: true);
  }

  Widget _buildQueueOverviewCard(AveraPalette pal) {
    final q = _queue;
    final isFiltered = _bucket != 'recent' || _taskQuery.isNotEmpty;
    if (q == null) {
      if (_tasksLoading && _jobs.isEmpty) return const SizedBox.shrink();
      if (_tasksError.isNotEmpty && _jobs.isEmpty) return const SizedBox.shrink();
      return Container(
        width: double.infinity,
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: BoxDecoration(
          color: pal.card,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: AveraTokens.stroke),
        ),
        child: Row(
          children: [
            Icon(Icons.storage_rounded, size: 16, color: pal.ink),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                'NAS / 电脑保存队列 · 进行中 ${_counts.active} · 待处理 ${_counts.attention} · 已完成 ${_counts.ready}',
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 11.5,
                  color: AveraTokens.textDim,
                  fontFeatures: [FontFeature.tabularFigures()],
                ),
              ),
            ),
          ],
        ),
      );
    }

    final cur = q.current;
    final curBusy =
        cur != null && (_busyJobIds.contains(cur.jobId) || _batchControlling);
    final curShowPause =
        cur != null &&
        _canManage &&
        cur.canPause &&
        !cur.pausing &&
        !cur.cancelPending &&
        !cur.isCancelled;
    final curShowCancel = cur != null && _canManage && cur.canCancelNow;
    final curShowFinalizingHint =
        cur != null &&
        _canManage &&
        cur.isFinalizingStage &&
        !cur.cancelPending &&
        !cur.isCancelled;
    final curCanOpen = cur != null && cur.detailKey.isNotEmpty;
    final curVersion = cur?.versionDisplay ?? '';
    final curMethod = cur?.methodDisplay ?? '';
    final curTarget = cur?.targetLibraryName ?? '';
    final curSub = [
      if (curMethod.isNotEmpty) curMethod,
      if (curVersion.isNotEmpty) curVersion,
      if (curTarget.isNotEmpty) '存到 $curTarget',
    ].join(' · ');
    final curProgressText = cur != null ? _jobProgressDetailText(cur) : '';
    final curSpeedEta = cur != null ? _jobSpeedEtaText(cur) : '';
    final curStateColor = cur != null ? _jobStateColor(cur, pal) : pal.ink;

    final attentionParts = <String>[
      if (q.paused > 0) '暂停 ${q.paused}',
      if (q.failed > 0) '需核对 ${q.failed}',
    ];

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color:
              cur != null
                  ? pal.ink.withValues(alpha: 0.35)
                  : AveraTokens.stroke,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(Icons.storage_rounded, size: 15, color: pal.ink),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  cur != null
                      ? '正在保存到 NAS / 电脑'
                      : (q.waiting > 0
                          ? 'NAS / 电脑队列等候中'
                          : 'NAS / 电脑保存队列'),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textPrimary,
                  ),
                ),
              ),
              if (cur != null)
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 7,
                    vertical: 2,
                  ),
                  decoration: BoxDecoration(
                    color: curStateColor.withValues(alpha: 0.16),
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(
                      color: curStateColor.withValues(alpha: 0.45),
                      width: 0.6,
                    ),
                  ),
                  child: Text(
                    cur.stateLabel,
                    style: TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w600,
                      color: curStateColor,
                    ),
                  ),
                ),
            ],
          ),
          if (cur != null) ...[
            const SizedBox(height: 8),
            Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (curCanOpen)
                  GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onTap: () => _openDetailForJob(cur),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Flexible(
                          child: Text(
                            cur.workHeading,
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 13,
                              fontWeight: FontWeight.w600,
                              color: AveraTokens.textPrimary,
                            ),
                          ),
                        ),
                        const SizedBox(width: 2),
                        Icon(
                          Icons.chevron_right_rounded,
                          size: 16,
                          color: pal.ink,
                        ),
                      ],
                    ),
                  )
                else
                  Text(
                    cur.workHeading,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                if (curSub.isNotEmpty) ...[
                  const SizedBox(height: 2),
                  Text(
                    curSub,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 11,
                      color: AveraTokens.textDim,
                    ),
                  ),
                ],
              ],
            ),
            const SizedBox(height: 7),
            ClipRRect(
              borderRadius: BorderRadius.circular(4),
              child: LinearProgressIndicator(
                value: cur.progressRatio,
                minHeight: 5,
                color: pal.accent,
                backgroundColor: pal.cardHi,
              ),
            ),
            if (curProgressText.isNotEmpty || curSpeedEta.isNotEmpty) ...[
              const SizedBox(height: 5),
              Wrap(
                spacing: 8,
                runSpacing: 2,
                children: [
                  if (curProgressText.isNotEmpty)
                    Text(
                      curProgressText,
                      style: TextStyle(
                        fontSize: 11,
                        color:
                            cur.state == 'checking' || cur.state == 'indexing'
                                ? pal.ink
                                : AveraTokens.textDim,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  if (curSpeedEta.isNotEmpty)
                    Text(
                      curSpeedEta,
                      style: TextStyle(
                        fontSize: 11,
                        color: pal.ink,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                ],
              ),
            ],
            if (cur.cancelPending) ...[
              const SizedBox(height: 5),
              Text(
                cur.remoteActive
                    ? '已阻止入库，正在等待清理本次暂存；外部任务可能继续，不会要求远端删除或重投。'
                    : '已阻止入库，正在等待本次未完成暂存清理完成。',
                style: const TextStyle(
                  fontSize: 11,
                  height: 1.35,
                  color: AveraTokens.gold,
                ),
              ),
            ] else if (curShowFinalizingHint) ...[
              const SizedBox(height: 5),
              const Text(
                '正在核验或落位入库，此时不可取消，以保护刚写入的本地副本。',
                style: TextStyle(
                  fontSize: 11,
                  height: 1.35,
                  color: AveraTokens.textFaint,
                ),
              ),
            ],
            if (curShowPause || curShowCancel) ...[
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  if (curShowPause)
                    GlassCapsule(
                      label: curBusy ? '处理中…' : '暂停',
                      fontSize: 11,
                      padH: 9,
                      padV: 4,
                      dim: curBusy,
                      onTap:
                          curBusy
                              ? null
                              : () => _controlSingleJob(cur, 'pause'),
                    ),
                  if (curShowCancel)
                    TextButton(
                      style: TextButton.styleFrom(
                        foregroundColor: AveraTokens.danger,
                        padding: const EdgeInsets.symmetric(
                          horizontal: 10,
                          vertical: 4,
                        ),
                        minimumSize: const Size(0, 30),
                        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                      ),
                      onPressed:
                          curBusy
                              ? null
                              : () => _controlSingleJob(cur, 'cancel'),
                      child: Text(
                        curBusy ? '处理中…' : '取消保存',
                        style: const TextStyle(fontSize: 11.5),
                      ),
                    ),
                ],
              ),
            ],
          ] else if (q.waiting == 0 && q.paused == 0 && q.failed == 0) ...[
            const SizedBox(height: 4),
            Text(
              '暂无任务正在保存',
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 11.5,
                color: AveraTokens.textDim,
                fontFeatures: [FontFeature.tabularFigures()],
              ),
            ),
          ],
          if (q.waiting > 0 || q.nextTitles.isNotEmpty) ...[
            const SizedBox(height: 7),
            Text(
              q.nextTitles.isNotEmpty
                  ? '下一批等候（${q.waiting > 0 ? q.waiting : q.nextTitles.length}）：${q.nextTitles.join(' · ')}${q.waiting > q.nextTitles.length ? ' 等' : ''}'
                  : '下一批等候：${q.waiting} 项按序保存到 NAS / 电脑',
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 11,
                height: 1.35,
                color: AveraTokens.textDim,
                fontFeatures: [FontFeature.tabularFigures()],
              ),
            ),
          ],
          if (attentionParts.isNotEmpty) ...[
            const SizedBox(height: 7),
            Wrap(
              spacing: 8,
              runSpacing: 4,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text(
                  '待处理：${attentionParts.join(' · ')}',
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w500,
                    color: q.failed > 0 ? AveraTokens.danger : AveraTokens.gold,
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
                if (_bucket != 'attention')
                  GestureDetector(
                    onTap: () => _jumpToBucket('attention'),
                    child: Text(
                      '查看待处理 ›',
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w600,
                        color: pal.ink,
                      ),
                    ),
                  ),
              ],
            ),
          ],
          if (isFiltered) ...[
            const SizedBox(height: 5),
            const Text(
              '这里显示全部任务的进度',
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(fontSize: 10.5, color: AveraTokens.textFaint),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildTasksTab(AveraPalette pal) {
    final controllable =
        _jobs
            .where(
              (j) =>
                  (j.canPause || j.canRetry) &&
                  !j.pausing &&
                  !j.cancelPending &&
                  !j.isCancelled,
            )
            .toList();
    final selectedPauseCount =
        _jobs
            .where(
              (j) =>
                  _selectedJobIds.contains(j.jobId) &&
                  j.canPause &&
                  !j.pausing &&
                  !j.cancelPending &&
                  !j.isCancelled,
            )
            .length;
    final selectedRetryCount =
        _jobs
            .where(
              (j) =>
                  _selectedJobIds.contains(j.jobId) &&
                  j.canRetry &&
                  !j.pausing &&
                  !j.cancelPending &&
                  !j.isCancelled,
            )
            .length;

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, 36),
      children: [
        if (_manageUnsupported) ...[
          _noticeBox(_tasksError, pal: pal, highlight: true),
        ] else ...[
          _buildQueueOverviewCard(pal),
          const SizedBox(height: 10),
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
              if (_selectMode || job.jobId != _queue?.current?.jobId)
                _buildJobCard(
                job: job,
                pal: pal,
                canManage: _canManage,
                busy: _busyJobIds.contains(job.jobId) || _batchControlling,
                selectable:
                    _selectMode &&
                    (job.canPause || job.canRetry) &&
                    !job.pausing &&
                    !job.cancelPending &&
                    !job.isCancelled,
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
                onOpenDetail:
                    job.detailKey.isNotEmpty
                        ? () => _openDetailForJob(job)
                        : null,
                onPause: () => _controlSingleJob(job, 'pause'),
                onRetry: () => _controlSingleJob(job, 'retry'),
                onCancel: () => _controlSingleJob(job, 'cancel'),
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
    final fallbackSourceCount = _batchMountFallbackSourceCount;
    final activeBatchFallback =
        _batchUseMountFallback && fallbackSourceCount > 0;
    int knownBytes = 0;
    int knownCount = 0;
    int unknownCount = 0;
    int selectedFallbackCount = 0;
    final selectedWorkIds = <int>{};
    final selectedMethods = <String>[];
    for (final e in _selectedSources.values) {
      selectedWorkIds.add(e.itemId);
      if (e.source.hasKnownSize) {
        knownBytes += e.source.sizeBytes!;
        knownCount++;
      } else {
        unknownCount++;
      }
      if (e.source.usesMountFallbackChoice(activeBatchFallback)) {
        selectedFallbackCount++;
      }
      final m = e.source.effectiveMethodDisplay(
        useMountFallback: activeBatchFallback,
      );
      if (m.isNotEmpty && !selectedMethods.contains(m)) {
        selectedMethods.add(m);
      }
    }
    final app = AveraAppScope.of(context);
    final alive =
        app.isLoggedIn &&
        app.api.hasAuth &&
        app.isAdmin &&
        _scopeKeyFor(app) == _loadedScope;
    final canSearch =
        alive && !_batchLoading && !_batchSubmitting && _batchTargetKey.isNotEmpty;
    final canSubmit =
        alive &&
        _canManage &&
        !_batchLoading &&
        !_batchSubmitting &&
        _batchError.isEmpty &&
        _batchPrechecked &&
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
                                      _batchUseMountFallback = false;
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
                              _batchUseMountFallback = false;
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
                                    _batchUseMountFallback = false;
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
                                  setState(() {
                                    _selectedActor = null;
                                    _batchUseMountFallback = false;
                                    _selectedSources.removeWhere(
                                      (_, entry) =>
                                          !entry.source.canSaveTo(
                                            _batchTargetKey,
                                          ),
                                    );
                                    _autoSelectSummary = '';
                                  });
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
                                    setState(() {
                                      _selectedActor = a;
                                      _batchUseMountFallback = false;
                                    });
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
                        if (_canManage && fallbackSourceCount > 0) ...[
                          const SizedBox(height: 8),
                          _buildMountFallbackToggle(
                            pal: pal,
                            value: activeBatchFallback,
                            disabled: _batchSubmitting,
                            title: '仅本次对支持备用的源改用普通挂载复制',
                            subtitle:
                                activeBatchFallback
                                    ? '已开启仅本次备用：仅对这 $fallbackSourceCount 份带备用选项的片源改走普通挂载复制（可能较慢），其余仍按默认方式；提交、切换批次、换号或重开后重置。'
                                    : '当前已加载候选中有 $fallbackSourceCount 份片源带备用选项。默认按原方式且不自动降级；勾选后仅本次对有备用的源改走普通挂载复制，可能较慢。',
                            onChanged: _setBatchUseMountFallback,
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
                  if (selectedMethods.isNotEmpty ||
                      selectedFallbackCount > 0) ...[
                    const SizedBox(height: 3),
                    Text(
                      selectedFallbackCount > 0
                          ? '本次方式：${selectedMethods.isNotEmpty ? selectedMethods.join(' / ') : _methodLabel('mount')} · 含 $selectedFallbackCount 份仅本次备用（可能较慢）'
                          : '本次方式：${selectedMethods.join(' / ')}',
                      style: TextStyle(
                        fontSize: 11,
                        color:
                            selectedFallbackCount > 0
                                ? pal.ink
                                : AveraTokens.textFaint,
                      ),
                    ),
                  ],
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
    final activeFallback = _batchUseMountFallback && _batchHasMountFallback;
    final displaySources =
        item.sources
            .where((s) => s.canSaveTo(_batchTargetKey, useMountFallback: true))
            .toList();
    if (displaySources.isEmpty) return const SizedBox.shrink();
    final pickableNow =
        displaySources
            .where(
              (s) => s.canSaveTo(
                _batchTargetKey,
                useMountFallback: activeFallback,
              ),
            )
            .toList();
    final isAmbiguous =
        !item.hasLocal &&
        pickableNow.isNotEmpty &&
        item.unambiguousSourcesFor(
              _batchTargetKey,
              useMountFallback: activeFallback,
            ) ==
            null;
    final needsFallbackOnly = pickableNow.isEmpty;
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
          if (item.hasLocal || isAmbiguous || needsFallbackOnly) ...[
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
                if (needsFallbackOnly)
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
                      '默认不可保存 · 开启备用后可选',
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
          for (final src in displaySources)
            Builder(
              builder: (_) {
                final canPick = src.canSaveTo(
                  _batchTargetKey,
                  useMountFallback: activeFallback,
                );
                final usesFallback = src.usesMountFallbackChoice(
                  activeFallback,
                );
                final fallbackOnly =
                    !src.canSaveTo(_batchTargetKey) &&
                    src.canMountFallbackTo(_batchTargetKey);
                final checked =
                    canPick && _selectedSources.containsKey(src.sourceId);
                final sizeStr =
                    src.hasKnownSize ? sizeText(src.sizeBytes!) : '大小未知';
                final methodStr = src.effectiveMethodDisplay(
                  useMountFallback: activeFallback,
                );
                final meta = <String>[
                  if (src.libraryName.isNotEmpty) src.libraryName,
                  if (methodStr.isNotEmpty)
                    (usesFallback ? '$methodStr（仅本次备用，可能较慢）' : methodStr),
                  sizeStr,
                  if (fallbackOnly && !activeFallback) '默认不可保存 · 可选备用',
                ].join(' · ');
                return InkWell(
                  borderRadius: BorderRadius.circular(8),
                  onTap:
                      (_batchSubmitting || !canPick)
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
                                (_batchSubmitting || !canPick)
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
                                style: TextStyle(
                                  fontSize: 12.5,
                                  color:
                                      canPick
                                          ? AveraTokens.textPrimary
                                          : AveraTokens.textDim,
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
                                style: TextStyle(
                                  fontSize: 11,
                                  color:
                                      usesFallback
                                          ? pal.ink
                                          : (canPick
                                              ? AveraTokens.textDim
                                              : AveraTokens.textFaint),
                                ),
                              ),
                              if (fallbackOnly && src.reason.isNotEmpty) ...[
                                const SizedBox(height: 2),
                                Text(
                                  activeFallback
                                      ? '原方式说明：${src.reason}'
                                      : '不可保存原因：${src.reason}',
                                  style: const TextStyle(
                                    fontSize: 10.5,
                                    height: 1.35,
                                    color: AveraTokens.textDim,
                                  ),
                                ),
                              ],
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
              subtitle: '保存到运行 AVera 的电脑或 NAS · 非手机离线',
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
