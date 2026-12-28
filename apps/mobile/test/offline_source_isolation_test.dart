import 'dart:io';

import 'package:avera/core/models.dart';
import 'package:avera/core/offline_playback.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('local source never resolves network or sends authorization; remote does', () async {
    expect(OfflinePlayback.looksLocal('/data/user/0/missing.mp4'), isTrue);
    expect(OfflinePlayback.looksLocal('/api/v1/play/1'), isFalse);
    var remoteCalls = 0;
    Future<String> remote() async { remoteCalls++; return 'https://server/video'; }
    final local = await PlaybackSource.prepare(
      offline: true, raw: '/file', token: 'secret',
      local: () async => 'file:///video', remote: remote,
    );
    expect(local.uri, 'file:///video');
    expect(local.headers, isEmpty);
    expect(remoteCalls, 0);
    final online = await PlaybackSource.prepare(
      offline: false, raw: '/video', token: 'secret',
      local: () async => throw StateError('unexpected'), remote: remote,
    );
    expect(online.uri, 'https://server/video');
    expect(online.headers['Authorization'], 'Bearer secret');
    expect(remoteCalls, 1);
  });

  test('only the complete file in the current scoped store and version is accepted', () async {
    final temp = await Directory.systemTemp.createTemp('avera_offline_test_');
    addTearDown(() => temp.delete(recursive: true));
    final dir = await Directory('${temp.path}/avera_offline/user_server').create(recursive: true);
    final file = File('${dir.path}/video.mp4');
    await file.writeAsBytes([1, 2, 3]);
    final task = OfflineTask(canonicalKey: 'A', fileKey: 'v2', title: 'A', number: 'A', url: '',
        localPath: file.path, status: 'done', doneBytes: 3);
    Future<String> verify({String? raw, String scope = 'user_server', String version = 'v2'}) =>
        OfflinePlayback.verifiedUri(raw: raw ?? file.path, scope: scope, documentsPath: temp.path,
          canonicalKey: 'A', fileKey: version, tasks: [task]);
    expect(Uri.parse(await verify()), file.absolute.uri);
    expect(Uri.parse(await verify(raw: file.uri.toString())), file.absolute.uri);
    await expectLater(verify(scope: 'other'), throwsFormatException);
    await expectLater(verify(version: 'v1'), throwsFormatException);
    await file.writeAsBytes([]);
    await expectLater(verify(), throwsFormatException);
    await file.delete();
    await expectLater(verify(), throwsFormatException);
  });
}
