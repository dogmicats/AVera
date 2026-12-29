import 'dart:io';
import 'dart:convert';

import 'package:avera/core/models.dart';
import 'package:avera/core/offline_playback.dart';
import 'package:avera/core/playback_bridge.dart';
import 'package:avera/core/storage.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('io.github.dogmicats.avera/playback');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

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
    final subtitle = File('${dir.path}/video.srt');
    await subtitle.writeAsString('subtitle');
    expect(await OfflinePlayback.sidecarUri(file.uri.toString()), subtitle.uri.toString());
    await file.writeAsBytes([]);
    await expectLater(verify(), throwsFormatException);
    await file.delete();
    await expectLater(verify(), throwsFormatException);
  });

  test('offline progress persists per scope and version and resumes only in range', () async {
    SharedPreferences.setMockInitialValues({});
    final storage = AveraStorage();
    await storage.init();
    await storage.saveOfflineProgress(scope: 'account-a', canonicalKey: 'A', fileKey: 'v1', position: 31, duration: 100);
    await storage.saveOfflineProgress(scope: 'account-a', canonicalKey: 'A', fileKey: 'v2', position: 20, duration: 100);
    await storage.saveOfflineProgress(scope: 'account-a', canonicalKey: 'A', fileKey: '', position: 12, duration: 100);
    final reopened = AveraStorage();
    await reopened.init();
    expect(OfflinePlayback.resumePosition(reopened.readOfflineProgress(scope: 'account-a', canonicalKey: 'A', fileKey: 'v1')), 31);
    expect(OfflinePlayback.resumePosition(reopened.readOfflineProgress(scope: 'account-a', canonicalKey: 'A', fileKey: 'v2')), 20);
    expect(OfflinePlayback.resumePosition(reopened.readOfflineProgress(scope: 'account-a', canonicalKey: 'A', fileKey: '')), 12);
    expect(reopened.readOfflineProgress(scope: 'account-a', canonicalKey: 'A', fileKey: '')!['updatedAtMs'], greaterThan(0));
    expect(reopened.readOfflineProgress(scope: 'account-b', canonicalKey: 'A', fileKey: 'v1'), isNull);
    expect(reopened.readOfflineProgress(scope: 'account-a', canonicalKey: 'B', fileKey: 'v1'), isNull);
    for (final position in [0.0, 5.0, 95.0, 100.0]) {
      expect(OfflinePlayback.resumePosition({'position': position, 'duration': 100}), 0);
    }
    expect(OfflinePlayback.resumePosition({'position': 5.1, 'duration': 100}), 5.1);
    expect(OfflinePlayback.resumePosition({'position': 31, 'duration': 100}, explicitStart: 0), 0);
    expect(OfflinePlayback.resumePosition({'position': 31, 'duration': 100}, explicitStart: 7), 7);
    final prefs = await SharedPreferences.getInstance();
    final oldKey = 'offline_progress_v1_${base64Url.encode(utf8.encode(jsonEncode(['account-a', 'old', ''])))}';
    await prefs.setString(oldKey, jsonEncode({'position': 10, 'duration': 100}));
    expect(OfflinePlayback.resumePosition(reopened.readOfflineProgress(scope: 'account-a', canonicalKey: 'old', fileKey: '')), 10);
    expect(prefs.getKeys().join(), isNot(contains('fixture-secret-token')));
    expect(prefs.getKeys().map((k) => prefs.get(k).toString()).join(), isNot(contains('fixture-secret-token')));
  });

  test('Wi-Fi and PiP capability fail closed for null and platform errors', () async {
    messenger.setMockMethodCallHandler(channel, (_) async => null);
    expect(await PlaybackPlatformBridge.instance.isOnWifi(), isFalse);
    expect(await PlaybackPlatformBridge.instance.isPipSupported(), isFalse);
    messenger.setMockMethodCallHandler(channel, (_) async => throw PlatformException(code: 'unavailable'));
    expect(await PlaybackPlatformBridge.instance.isOnWifi(), isFalse);
    expect(await PlaybackPlatformBridge.instance.isPipSupported(), isFalse);
    messenger.setMockMethodCallHandler(channel, (_) async => true);
    expect(await PlaybackPlatformBridge.instance.isOnWifi(), isTrue);
    expect(await PlaybackPlatformBridge.instance.isPipSupported(), isTrue);
  });
}
