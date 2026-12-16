import 'dart:convert';
import 'package:flutter/services.dart';

const int kStoryExportMaxBytes = 12 * 1024 * 1024;
const int kStoryExportHeadInspectBytes = 250;
const String kStoryExportImagesMeta =
    '<meta name="avera-images" content="embedded">';
const String kStoryExportJpegDataUriPrefix =
    'src="data:image/jpeg;base64,/9j/';
const String kStoryExportChannelName = 'io.github.dogmicats.avera/story_export';

final List<int> _embeddedMetaBytes = ascii.encode(kStoryExportImagesMeta);
final RegExp _bodyTagPattern = RegExp(r'<body\b', caseSensitive: false);
final RegExp _unsafeFileNameChars = RegExp(r'[\x00-\x1F\x7F<>:"/\\|?*]');
final RegExp _multiWhitespace = RegExp(r'\s+');

enum StoryExportErrorKind {
  unsupportedServer,
  draftChanged,
  noEmbeddedImages,
  tooLarge,
  invalidContent,
  authDenied,
  busy,
  saveFailed,
  networkFailed,
}

class StoryExportException implements Exception {
  const StoryExportException(this.kind, this.userMessage);

  final StoryExportErrorKind kind;
  final String userMessage;

  @override
  String toString() => 'StoryExportException($kind)';
}

enum StorySaveOutcome {
  saved,
  cancelled,
}

enum StoryExportOutcome {
  saved,
  cancelled,
  stale,
}

class StoryExportRequest {
  const StoryExportRequest({
    required this.itemId,
    required this.style,
    required this.plotOnly,
    required this.previous,
    required this.revision,
    this.voiceRevision = '',
  });

  final int itemId;
  final String style;
  final bool plotOnly;
  final bool previous;
  final String revision;
  final String voiceRevision;

  String get path {
    if (itemId <= 0) {
      throw const StoryExportException(
        StoryExportErrorKind.invalidContent,
        '当前故事标识无效，请重新打开阅读页后再试。',
      );
    }
    return '/api/user/story/$itemId/export';
  }

  Map<String, String> toQueryParameters() {
    if (itemId <= 0) {
      throw const StoryExportException(
        StoryExportErrorKind.invalidContent,
        '当前故事标识无效，请重新打开阅读页后再试。',
      );
    }
    final cleanStyle = style.trim();
    final cleanRevision = revision.trim();
    final cleanVoiceRevision = voiceRevision.trim();
    if (cleanStyle.isEmpty || cleanRevision.isEmpty) {
      throw const StoryExportException(
        StoryExportErrorKind.unsupportedServer,
        '当前稿件版本信息不完整，可能是服务端版本较旧，请升级服务端或重新打开阅读页后再试。',
      );
    }
    return <String, String>{
      'format': 'html',
      'illustrated': '1',
      'style': cleanStyle,
      'plot_only': plotOnly ? '1' : '0',
      'previous': previous ? '1' : '0',
      'revision': cleanRevision,
      if (!previous && cleanVoiceRevision.isNotEmpty)
        'voice_revision': cleanVoiceRevision,
    };
  }
}

Uint8List validateIllustratedStoryHtml(
  Uint8List bytes, {
  String? contentType,
}) {
  if (bytes.isEmpty) {
    throw const StoryExportException(
      StoryExportErrorKind.invalidContent,
      '导出的图文网页内容为空，请稍后重试。',
    );
  }
  if (bytes.length > kStoryExportMaxBytes) {
    throw const StoryExportException(
      StoryExportErrorKind.tooLarge,
      '导出的图文网页超过 12 MiB 上限，无法保存。',
    );
  }
  final ct = (contentType ?? '').trim().toLowerCase();
  if (ct.isNotEmpty && !ct.contains('text/html')) {
    throw const StoryExportException(
      StoryExportErrorKind.unsupportedServer,
      '当前服务端暂不支持导出内嵌图文网页，请升级服务端后再试。',
    );
  }

  final String html;
  try {
    html = utf8.decode(bytes, allowMalformed: false);
  } on FormatException {
    throw const StoryExportException(
      StoryExportErrorKind.invalidContent,
      '导出的网页编码异常，已停止保存。',
    );
  }

  if (!_containsBytes(
    bytes,
    _embeddedMetaBytes,
    maxEnd: kStoryExportHeadInspectBytes,
  )) {
    throw const StoryExportException(
      StoryExportErrorKind.unsupportedServer,
      '当前服务端未返回内嵌图文标记，请升级服务端后重试（不会保存无图网页）。',
    );
  }

  final bodyMatch = _bodyTagPattern.firstMatch(html);
  final searchStart = bodyMatch != null
      ? bodyMatch.start
      : (html.indexOf(kStoryExportImagesMeta) + kStoryExportImagesMeta.length);
  if (html.indexOf(kStoryExportJpegDataUriPrefix, searchStart) < 0) {
    throw const StoryExportException(
      StoryExportErrorKind.noEmbeddedImages,
      '当前故事网页未包含内嵌配图，已停止保存（不会导出无图版本）。',
    );
  }

  return bytes;
}

bool _containsBytes(Uint8List haystack, List<int> needle, {int? maxEnd}) {
  final end = (maxEnd != null && maxEnd < haystack.length)
      ? maxEnd
      : haystack.length;
  if (needle.isEmpty || end < needle.length) return false;
  final limit = end - needle.length;
  for (var i = 0; i <= limit; i++) {
    var matched = true;
    for (var j = 0; j < needle.length; j++) {
      if (haystack[i + j] != needle[j]) {
        matched = false;
        break;
      }
    }
    if (matched) return true;
  }
  return false;
}

String sanitizeStoryExportFileName(String raw, {int itemId = 0}) {
  final normalizedPath = raw.replaceAll('\\', '/');
  final lastSegment = normalizedPath.split('/').last;
  var cleaned = lastSegment.replaceAll(_unsafeFileNameChars, ' ');
  cleaned = cleaned.replaceAll('..', ' ');
  cleaned = cleaned.replaceAll(_multiWhitespace, ' ').trim();
  cleaned = cleaned.replaceFirst(RegExp(r'^[.\s-]+'), '');
  cleaned = cleaned.replaceFirst(RegExp(r'[.\s-]+$'), '');

  final hasHtmlExt = cleaned.toLowerCase().endsWith('.html');
  var stem = hasHtmlExt
      ? cleaned.substring(0, cleaned.length - 5).trim()
      : cleaned;
  stem = stem.replaceFirst(RegExp(r'^[.\s]+'), '');
  stem = stem.replaceFirst(RegExp(r'[.\s]+$'), '');

  if (stem.isEmpty || stem == '.' || stem == '..') {
    stem = itemId > 0 ? 'avera-story-$itemId' : 'avera-story';
  }

  final runes = stem.runes.toList(growable: false);
  if (runes.length > 64) {
    stem = String.fromCharCodes(runes.sublist(0, 64)).trim();
  }
  if (stem.isEmpty) {
    stem = itemId > 0 ? 'avera-story-$itemId' : 'avera-story';
  }
  return '$stem.html';
}

String buildSafeStoryExportFileName({
  required String title,
  required int itemId,
  String styleLabel = '',
  bool previous = false,
}) {
  final parts = <String>[
    if (title.trim().isNotEmpty) title.trim(),
    if (styleLabel.trim().isNotEmpty) styleLabel.trim(),
    if (previous) '上一稿',
  ];
  final base = parts.isEmpty ? 'avera-story-$itemId' : parts.join('-');
  return sanitizeStoryExportFileName(base, itemId: itemId);
}

class StoryExportSaver {
  const StoryExportSaver({MethodChannel? channel}) : _channel = channel;

  static const MethodChannel _defaultChannel =
      MethodChannel(kStoryExportChannelName);

  final MethodChannel? _channel;

  MethodChannel get _effectiveChannel => _channel ?? _defaultChannel;

  Future<StorySaveOutcome> saveHtmlFile({
    required String fileName,
    required Uint8List bytes,
  }) async {
    if (bytes.isEmpty || bytes.length > kStoryExportMaxBytes) {
      throw const StoryExportException(
        StoryExportErrorKind.invalidContent,
        '导出文件内容大小异常，无法保存。',
      );
    }
    final safeName = sanitizeStoryExportFileName(fileName);
    try {
      final result = await _effectiveChannel.invokeMethod<String>(
        'saveHtmlFile',
        <String, Object>{
          'fileName': safeName,
          'bytes': bytes,
        },
      );
      if (result == 'saved') return StorySaveOutcome.saved;
      if (result == 'cancelled') return StorySaveOutcome.cancelled;
      throw const StoryExportException(
        StoryExportErrorKind.saveFailed,
        '未能确认文件保存结果，请稍后重试。',
      );
    } on MissingPluginException {
      throw const StoryExportException(
        StoryExportErrorKind.saveFailed,
        '当前平台暂不支持导出保存到文件。',
      );
    } on PlatformException catch (e) {
      if (e.code == 'BUSY') {
        throw const StoryExportException(
          StoryExportErrorKind.busy,
          '正在等待文件保存，请先完成当前保存操作。',
        );
      }
      throw const StoryExportException(
        StoryExportErrorKind.saveFailed,
        '未能保存到所选文件，请稍后重试。',
      );
    }
  }
}

typedef StoryHtmlFetcher = Future<Uint8List> Function(
  StoryExportRequest request,
);

Future<StoryExportOutcome> exportIllustratedStoryHtml({
  required StoryExportRequest request,
  required String fileName,
  required StoryHtmlFetcher fetchHtml,
  required bool Function() isStillCurrent,
  StoryExportSaver saver = const StoryExportSaver(),
}) async {
  if (!isStillCurrent()) return StoryExportOutcome.stale;
  final bytes = await fetchHtml(request);
  if (!isStillCurrent()) return StoryExportOutcome.stale;
  final validated = validateIllustratedStoryHtml(bytes);
  if (!isStillCurrent()) return StoryExportOutcome.stale;
  final saveOutcome = await saver.saveHtmlFile(
    fileName: sanitizeStoryExportFileName(fileName, itemId: request.itemId),
    bytes: validated,
  );
  return saveOutcome == StorySaveOutcome.saved
      ? StoryExportOutcome.saved
      : StoryExportOutcome.cancelled;
}
