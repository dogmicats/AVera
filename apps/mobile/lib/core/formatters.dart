import 'package:flutter/material.dart';
import 'models.dart';

/// Shared display title field pool (DESIGN_UI_RULES.md §2.1).
const List<String> kDefaultCardTitleFields = ['number', 'title', 'actors'];

const Map<String, String> kCardTitleFieldLabels = {
  'number': '编号',
  'title': '翻译标题',
  'original_title': '原标题',
  'actors': '演员',
  'year': '发行年份',
  'release_date': '发行日期',
  'studio': '片商',
  'series': '系列',
};

/// Single canonical display title formatter across all media list pages.
///
/// Rules (DESIGN_UI_RULES.md §2.1):
/// 1. Never mutates source fields; renders purely from atomic item fields.
/// 2. Default order: `number` + `title` (fallback `original_title`) + `actors`.
/// 3. Missing elements are skipped with ZERO orphan separators.
/// 4. Multi-actor lists truncate to first 2 actors + `等N人`.
/// 5. If every element is disabled/empty, falls back to `number` or `title`.
String formatDisplayTitle(
  MediaItem item, {
  List<String> fields = kDefaultCardTitleFields,
  String separator = ' · ',
}) {
  final parts = <String>[];
  for (final key in fields) {
    String val = '';
    switch (key) {
      case 'number':
        val = item.number.trim();
        break;
      case 'title':
        val = item.title.trim().isNotEmpty
            ? item.title.trim()
            : item.originalTitle.trim();
        break;
      case 'original_title':
        val = item.originalTitle.trim();
        break;
      case 'actors':
        if (item.actors.isNotEmpty) {
          if (item.actors.length <= 2) {
            val = item.actors.join(' / ');
          } else {
            val = '${item.actors.take(2).join(' / ')} 等${item.actors.length}人';
          }
        }
        break;
      case 'year':
        final d = item.releaseDate.trim();
        if (d.length >= 4) val = d.substring(0, 4);
        break;
      case 'release':
      case 'release_date':
        val = dateText(item.releaseDate);
        break;
      case 'studio':
        val = item.studio.trim();
        break;
      case 'series':
        val = item.series.trim();
        break;
    }
    if (val.isNotEmpty && !parts.contains(val)) {
      parts.add(val);
    }
  }
  if (parts.isEmpty) {
    if (item.number.trim().isNotEmpty) return item.number.trim();
    if (item.title.trim().isNotEmpty) return item.title.trim();
    if (item.originalTitle.trim().isNotEmpty) return item.originalTitle.trim();
    return item.canonicalKey;
  }
  return parts.join(separator);
}

/// Format seconds into `MM:SS` or `HH:MM:SS` (1:1 from amane-hap Util.ets).
String clock(num seconds) {
  if (!seconds.isFinite || seconds <= 0) return '00:00';
  final total = seconds.floor();
  final h = total ~/ 3600;
  final m = (total % 3600) ~/ 60;
  final s = total % 60;
  final mm = m.toString().padLeft(2, '0');
  final ss = s.toString().padLeft(2, '0');
  if (h > 0) {
    final hh = h.toString().padLeft(2, '0');
    return '$hh:$mm:$ss';
  }
  return '$mm:$ss';
}

/// Format runtime seconds into concise Chinese duration.
String runtimeText(int runtimeSec) {
  if (runtimeSec <= 0) return '';
  final rounded = (runtimeSec / 60).round();
  final minutes = rounded > 0 ? rounded : 1;
  final h = minutes ~/ 60;
  final m = minutes % 60;
  if (h <= 0) return '$m 分钟';
  return m > 0 ? '$h 小时 $m 分' : '$h 小时';
}

/// Only display a total already verified by the server for this whole cut.
String formatDetailDuration({
  required List<MediaSource> sources,
  int? reportedSourceCount,
  String selectedFileKey = '',
  int metadataSeconds = 0,
}) {
  final fallback = metadataSeconds > 0 ? '资料标注 ${clock(metadataSeconds)}' : '';
  if (sources.isEmpty) return fallback;
  final complete = reportedSourceCount == null || reportedSourceCount == sources.length;
  bool offline(MediaSource s) => !s.isOnline || s.fileFact?.online == false || s.fileFact?.missing == true;
  bool measured(MediaSource s) {
    final f = s.fileFact;
    return f != null && (f.sourceId == 0 || s.matchesSourceId(f.sourceId)) &&
        f.evidence != 'reference' && (f.seconds ?? 0) > 0 &&
        (f.format != 'STRM' || f.measured);
  }
  final total = sources.first.fileFact?.groupSeconds;
  if (complete && sources.length > 1 && total != null && total > 0 &&
      sources.every((s) => measured(s) && s.fileFact?.groupParts == sources.length &&
          s.fileFact?.groupSeconds == total)) {
    return '${sources.any(offline) ? '离线记录' : '分段合计'} ${clock(total)}';
  }
  final selected = normalizeMediaFileKey(selectedFileKey);
  final src = complete && sources.length == 1 ? sources.first :
      sources.where((s) => selected.isNotEmpty && normalizeMediaFileKey(s.fileKey) == selected).firstOrNull;
  if (src == null) return fallback.isEmpty ? '按版本看时长' : fallback;
  if (src.fileFact?.evidence == 'reference') return '原片时长未知';
  if (!measured(src)) return src.isPart ? '按文件看时长' : fallback;
  final label = offline(src) ? '离线记录' : (src.isPart ? '本段时长' : '文件时长');
  return '$label ${clock(src.fileFact!.seconds!)}';
}

String sizeText(int bytes) {
  if (bytes <= 0) return '';
  double value = bytes.toDouble();
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  int unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit++;
  }
  return '${value.toStringAsFixed(unit >= 3 ? 2 : 0)} ${units[unit]}';
}

String dateText(String iso) {
  final t = iso.trim();
  if (t.length < 10) return t;
  return t.substring(0, 10);
}

String scoreText(double score) {
  if (score <= 0) return '';
  return score.toStringAsFixed(1);
}

String remainText(double position, double duration) {
  if (duration <= 0) return '';
  final left = duration - position;
  if (left <= 60) return '即将播完';
  return '剩 ${clock(left)}';
}

/// Server-computed mark badge palette (matches amane-hap Util.ets 1:1).
Color markColor(String label) {
  switch (label) {
    case '破解':
    case 'LTX':
      return const Color(0xFFFF6B8A);
    case '流出':
      return const Color(0xFFFFB454);
    case '无码':
      return const Color(0xFF7FE3C0);
    case '归档':
      return const Color(0xFFF2C14E);
    case '4K':
      return const Color(0xFFC084FC);
    case '已入库':
      return const Color(0xFF4ADE80);
    case '待入库':
      return const Color(0xFF60A5FA);
    case '入库失败':
      return const Color(0xFFFF6B6B);
    case '已跳过':
      return const Color(0xFFA3A3B2);
    default:
      return const Color(0xFF8FC6FF);
  }
}

/// Neutral, compliant 5-tier rating semantics + color progression.
const List<String> kRateLabels = ['', '一般', '不错', '推荐', '常看', '必藏'];
const List<String> kRateDescs = [
  '',
  '随便看看',
  '有亮点，不亏',
  '合口味，会留着',
  '会重看，值得存',
  '经典必藏',
];
const List<Color> kRateColors = [
  Color(0xFF8A8F99),
  Color(0xFF6FA8DC),
  Color(0xFF5FC9C0),
  Color(0xFF7BC98A),
  Color(0xFFFFB347),
  Color(0xFFFF5A7A),
];

Color rateColor(int score) {
  if (score < 1 || score > 5) return kRateColors[0];
  return kRateColors[score];
}

String rateLabel(int score) {
  if (score < 1 || score > 5) return '';
  return kRateLabels[score];
}

String rateDesc(int score) {
  if (score < 1 || score > 5) return '';
  return kRateDescs[score];
}
