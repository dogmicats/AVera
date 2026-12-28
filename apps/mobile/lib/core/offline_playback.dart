import 'dart:io';

import 'models.dart';

class PlaybackSource {
  const PlaybackSource(this.uri, this.headers);
  final String uri;
  final Map<String, String> headers;

  static Future<PlaybackSource> prepare({
    required bool offline,
    required String raw,
    required String token,
    required Future<String> Function() local,
    required Future<String> Function() remote,
  }) async {
    if (offline) return PlaybackSource(await local(), const {});
    return PlaybackSource(await remote(), {
      if (token.isNotEmpty) 'Authorization': 'Bearer $token',
    });
  }
}

/// Only a completed task in the current account/server store may open a local file.
class OfflinePlayback {
  static bool looksLocal(String raw) {
    final value = raw.trim();
    return value.startsWith('file:') ||
        RegExp(r'^[A-Za-z]:[\\/]').hasMatch(value) ||
        value.startsWith('/data/') || value.startsWith('/storage/') ||
        value.startsWith('/var/mobile/') || value.startsWith('/private/var/') ||
        (value.startsWith('/') && File(value).existsSync());
  }

  static Future<String> verifiedUri({
    required String raw,
    required String scope,
    required String documentsPath,
    required String canonicalKey,
    required String fileKey,
    required List<OfflineTask> tasks,
  }) async {
    if (scope.isEmpty || scope.contains('/') || scope.contains('\\')) {
      throw const FormatException('离线文件不属于当前账号或服务器');
    }
    final path = raw.startsWith('file:') ? Uri.parse(raw).toFilePath() : raw;
    final matches = tasks.where((t) => t.canonicalKey == canonicalKey &&
        t.fileKey == fileKey && t.status == 'done' && t.localPath.isNotEmpty &&
        File(t.localPath).absolute.uri == File(path).absolute.uri &&
        t.doneBytes > 0);
    if (matches.isEmpty) throw const FormatException('离线文件不属于当前账号、服务器或影片版本');
    try {
      final file = File(path);
      final root = Directory('$documentsPath/avera_offline/$scope');
      final realRoot = await root.resolveSymbolicLinks();
      final realFile = await file.resolveSymbolicLinks();
      if (File(realFile).parent.path != realRoot ||
          await file.length() != matches.first.doneBytes) {
        throw const FormatException('离线文件已损坏或归属不明，请重新下载');
      }
      return Uri.file(realFile).toString();
    } on FormatException {
      rethrow;
    } catch (_) {
      throw const FormatException('离线文件不存在或已损坏，请重新下载');
    }
  }
}
