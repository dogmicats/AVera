import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/models.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
// ignore: depend_on_referenced_packages
import 'package:path_provider_platform_interface/path_provider_platform_interface.dart';
import 'package:shared_preferences/shared_preferences.dart';

http.Response _json(Map<String, dynamic> body, {int status = 200}) =>
    http.Response(jsonEncode(body), status, headers: const {'content-type': 'application/json; charset=utf-8'});

http.Response _shorts(int id, String key, String title) =>
    _json({'items': [{'id': id, 'canonical_key': key, 'number': key, 'title': title}]});

class _TempPathProvider extends PathProviderPlatform {
  _TempPathProvider(this._docsPath);

  final String _docsPath;

  @override
  Future<String?> getApplicationDocumentsPath() async => _docsPath;
}

class _StubHttpClient extends http.BaseClient {
  _StubHttpClient(this._onSend, {this.onClose});

  final Future<http.StreamedResponse> Function(http.BaseRequest request) _onSend;
  final void Function()? onClose;

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) => _onSend(request);

  @override
  void close() {
    onClose?.call();
    super.close();
  }
}

class _OfflineHarness {
  _OfflineHarness({required this.app, required this.tempDir, required this.base});

  final AveraAppState app;
  final Directory tempDir;
  final String base;
}

List<int> _mp4Bytes(int fillByte, int totalLength) {
  const header = <int>[
    0x00, 0x00, 0x00, 0x18, // box size
    0x66, 0x74, 0x79, 0x70, // ftyp
    0x69, 0x73, 0x6F, 0x6D, // isom
    0x00, 0x00, 0x02, 0x00, // minor_version
    0x69, 0x73, 0x6F, 0x6D, // isom
    0x6D, 0x70, 0x34, 0x31, // mp41
  ];
  final padLen = totalLength > header.length ? totalLength - header.length : 0;
  return <int>[...header, ...List<int>.filled(padLen, fillByte)];
}

Future<_OfflineHarness> _createOfflineHarness() async {
  const base = 'http://127.0.0.1:18080';
  final prevPathProvider = PathProviderPlatform.instance;
  final tempDir = await Directory.systemTemp.createTemp('avera_b10_offline_');
  PathProviderPlatform.instance = _TempPathProvider(tempDir.path);
  addTearDown(() async {
    PathProviderPlatform.instance = prevPathProvider;
    if (await tempDir.exists()) {
      await tempDir.delete(recursive: true);
    }
  });

  SharedPreferences.setMockInitialValues(<String, Object>{});
  FlutterSecureStorage.setMockInitialValues(<String, String>{});

  final api = AveraApiClient(
    httpClient: MockClient((r) async {
      if (r.url.path.endsWith('/me')) {
        return _json({
          'local_scope': 'scope-b10',
          'user': {'id': 1, 'username': 'u1', 'role': 'viewer', 'can_download': true},
        });
      }
      return _json(const <String, dynamic>{});
    }),
  )
    ..lanUrl = base
    ..activeBase = base;

  final store = AveraStorage();
  await store.init();
  final theme = AveraThemeController(initialKey: 'rose');
  final app = AveraAppState(storage: store, api: api, theme: theme)..initialized = true;
  addTearDown(() async {
    await Future<void>.delayed(Duration.zero);
    app.dispose();
    theme.dispose();
  });

  await app.completeTokenLogin(bearerToken: 'tok-b10', user: 'u1', userRole: 'viewer');
  app.offlineWifiOnly = false;
  return _OfflineHarness(app: app, tempDir: tempDir, base: base);
}

Future<OfflineTask> _waitForTask(
  AveraAppState app,
  String canonicalKey,
  String fileKey,
  bool Function(OfflineTask task) predicate,
) async {
  final current = app.findOfflineTask(canonicalKey, fileKey);
  if (current != null && predicate(current)) return current;
  final completer = Completer<OfflineTask>();
  void listener() {
    final task = app.findOfflineTask(canonicalKey, fileKey);
    if (task != null && predicate(task) && !completer.isCompleted) {
      completer.complete(task);
    }
  }

  app.addListener(listener);
  try {
    return await completer.future.timeout(const Duration(seconds: 5));
  } finally {
    app.removeListener(listener);
  }
}

Future<void> _verifyLateStaleResponse({required int lateStatus}) async {
  final harness = await _createOfflineHarness();
  final app = harness.app;
  final tempDir = harness.tempDir;
  const canonicalKey = 'B10-KEY';
  const fileKey = 'f1';
  final streamUrl = '${harness.base}/media/b10_$lateStatus.mp4';
  final staleBytes = _mp4Bytes(0x11, 96);
  final freshBytes = _mp4Bytes(0x22, 128);

  final staleStarted = Completer<void>();
  final releaseStale = Completer<http.StreamedResponse>();
  final staleClosed = Completer<void>();
  addTearDown(() async {
    if (!releaseStale.isCompleted) {
      releaseStale.complete(
        http.StreamedResponse(const Stream<List<int>>.empty(), 503),
      );
    }
    if (staleStarted.isCompleted && !staleClosed.isCompleted) {
      try {
        await staleClosed.future.timeout(const Duration(seconds: 2));
      } catch (_) {}
    }
  });

  final firstMsg = await http.runWithClient(
    () => app.enqueueOfflineDownload(
      canonicalKey: canonicalKey,
      fileKey: fileKey,
      number: 'B10-001',
      title: 'B10 Stale $lateStatus',
      streamUrl: streamUrl,
    ),
    () => _StubHttpClient(
      (_) {
        if (!staleStarted.isCompleted) staleStarted.complete();
        return releaseStale.future;
      },
      onClose: () {
        if (!staleClosed.isCompleted) staleClosed.complete();
      },
    ),
  );
  expect(firstMsg, '已加入离线下载队列');

  await staleStarted.future.timeout(const Duration(seconds: 5));
  final initialTask = app.findOfflineTask(canonicalKey, fileKey);
  expect(initialTask, isNotNull);

  await app.removeOfflineTask(initialTask!);
  expect(app.offlineTasks, isEmpty);

  final freshClosed = Completer<void>();
  final secondMsg = await http.runWithClient(
    () => app.enqueueOfflineDownload(
      canonicalKey: canonicalKey,
      fileKey: fileKey,
      number: 'B10-001',
      title: 'B10 Fresh $lateStatus',
      streamUrl: streamUrl,
    ),
    () => _StubHttpClient(
      (_) async => http.StreamedResponse(
        Stream<List<int>>.value(freshBytes),
        200,
        contentLength: freshBytes.length,
        headers: const {'content-type': 'video/mp4'},
      ),
      onClose: () {
        if (!freshClosed.isCompleted) freshClosed.complete();
      },
    ),
  );
  expect(secondMsg, '已加入离线下载队列');

  final doneTask = await _waitForTask(
    app,
    canonicalKey,
    fileKey,
    (t) => t.status == 'done',
  );
  await freshClosed.future.timeout(const Duration(seconds: 5));
  expect(app.hasValidOfflineFile(doneTask), isTrue);

  releaseStale.complete(
    lateStatus == 200
        ? http.StreamedResponse(
            Stream<List<int>>.value(staleBytes),
            200,
            contentLength: staleBytes.length,
            headers: const {'content-type': 'video/mp4'},
          )
        : http.StreamedResponse(
            const Stream<List<int>>.empty(),
            lateStatus,
            headers: const {'content-type': 'text/plain'},
          ),
  );
  await staleClosed.future.timeout(const Duration(seconds: 5));
  await Future<void>.delayed(const Duration(milliseconds: 20));

  expect(app.offlineTasks, hasLength(1));
  final settled = app.findOfflineTask(canonicalKey, fileKey);
  expect(settled, isNotNull);
  expect(settled!.status, 'done');
  expect(app.hasValidOfflineFile(settled), isTrue);
  expect(app.offlineTaskError(settled), isEmpty);
  expect(settled.doneBytes, freshBytes.length);
  expect(settled.totalBytes, freshBytes.length);
  expect(app.offlineTotalBytes, freshBytes.length);

  final savedFile = File(settled.localPath);
  expect(await savedFile.exists(), isTrue);
  expect(await savedFile.readAsBytes(), orderedEquals(freshBytes));
  final remainingFiles = tempDir.listSync(recursive: true).whereType<File>().toList();
  expect(remainingFiles, hasLength(1));
  expect(remainingFiles.single.resolveSymbolicLinksSync(), savedFile.resolveSymbolicLinksSync());

  await app.removeOfflineTask(settled);
  expect(app.offlineTasks, isEmpty);
  expect(app.offlineTotalBytes, 0);
  expect(app.hasValidOfflineFile(settled), isFalse);
  expect(await savedFile.exists(), isFalse);
  expect(tempDir.listSync(recursive: true).whereType<File>(), isEmpty);
}

void main() {
  test('many small chunks do not each invoke the Wi-Fi platform check', () async {
    final harness = await _createOfflineHarness();
    final app = harness.app..offlineWifiOnly = true;
    const channel = MethodChannel('io.github.dogmicats.avera/playback');
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    var checks = 0;
    messenger.setMockMethodCallHandler(channel, (_) async { checks++; return true; });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    final bytes = _mp4Bytes(7, 50 * 1024);
    final chunks = <List<int>>[];
    for (var i = 0; i < bytes.length; i += 512) {
      chunks.add(bytes.sublist(i, (i + 512).clamp(0, bytes.length)));
    }
    await http.runWithClient(() => app.enqueueOfflineDownload(
      canonicalKey: 'wifi-fast', fileKey: 'v1', number: 'wifi', title: 'wifi', streamUrl: '${harness.base}/video',
    ), () => _StubHttpClient((_) async => http.StreamedResponse(Stream.fromIterable(chunks), 200,
        contentLength: bytes.length, headers: {'content-type': 'video/mp4'})));
    final done = await _waitForTask(app, 'wifi-fast', 'v1', (t) => t.status == 'done');
    expect(await File(done.localPath).readAsBytes(), bytes);
    expect(checks, lessThan(10));
  });

  test('Wi-Fi loss pauses an active download and resumes retained bytes', () async {
    final harness = await _createOfflineHarness();
    final app = harness.app..offlineWifiOnly = true;
    const channel = MethodChannel('io.github.dogmicats.avera/playback');
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    var wifi = true;
    messenger.setMockMethodCallHandler(channel, (_) async => wifi);
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    final body = StreamController<List<int>>();
    final bytes = _mp4Bytes(7, 64);
    await http.runWithClient(() => app.enqueueOfflineDownload(
      canonicalKey: 'wifi', fileKey: 'v1', number: 'wifi', title: 'wifi', streamUrl: '${harness.base}/video',
    ), () => _StubHttpClient((_) async => http.StreamedResponse(body.stream, 200, contentLength: 64, headers: {'content-type': 'video/mp4'})));
    body.add(bytes.sublist(0, 32));
    await _waitForTask(app, 'wifi', 'v1', (t) => t.doneBytes == 32);
    wifi = false;
    await Future<void>.delayed(const Duration(milliseconds: 1200));
    body.add(bytes.sublist(32));
    final paused = await _waitForTask(app, 'wifi', 'v1', (t) => t.status == 'pause');
    expect(paused.doneBytes, 32);
    expect(await File(paused.localPath).readAsBytes(), bytes.sublist(0, 32));
    expect(app.offlineTaskError(paused), contains('Wi-Fi'));
    await body.close();
    wifi = true;
    String? range;
    await http.runWithClient(() => app.enqueueOfflineDownload(
      canonicalKey: 'wifi', fileKey: 'v1', number: 'wifi', title: 'wifi', streamUrl: '${harness.base}/video',
    ), () => _StubHttpClient((req) async {
      range = req.headers['Range'];
      return http.StreamedResponse(Stream.value(bytes.sublist(32)), 206, contentLength: 32,
          headers: {'content-type': 'video/mp4', 'content-range': 'bytes 32-63/64'});
    }));
    final done = await _waitForTask(app, 'wifi', 'v1', (t) => t.status == 'done');
    expect(range, 'bytes=32-');
    expect(await File(done.localPath).readAsBytes(), bytes);
  });

  test('Wi-Fi only blocks unknown network without creating a download', () async {
    final harness = await _createOfflineHarness();
    final app = harness.app..offlineWifiOnly = true;
    const channel = MethodChannel('io.github.dogmicats.avera/playback');
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(channel, (_) async => null);
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    final result = await app.enqueueOfflineDownload(canonicalKey: 'A', fileKey: 'v1', number: 'A', title: 'A', streamUrl: '/video');
    expect(result, contains('Wi-Fi'));
    expect(app.offlineTasks, isEmpty);
  });

  TestWidgetsFlutterBinding.ensureInitialized();

  test('offline tasks, shorts likes and prefetch stay isolated across accounts', () async {
    const base = 'http://127.0.0.1:18080';
    SharedPreferences.setMockInitialValues(<String, Object>{
      'offline_tasks_v1': jsonEncode([
        {'canonical_key': 'LEGACY-1', 'file_key': 'f0', 'title': 'Legacy', 'number': 'L-1', 'url': '$base/l.mp4', 'local_path': '', 'status': 'done', 'done_bytes': 64, 'total_bytes': 64},
      ]),
      'shorts_likes': <String>['LEGACY-LIKE'],
    });
    FlutterSecureStorage.setMockInitialValues(<String, String>{});

    Completer<http.Response>? holdShortsA;
    Completer<void>? reachedA;

    final api = AveraApiClient(
      httpClient: MockClient((r) async {
        final auth = r.headers['Authorization'] ?? r.headers['authorization'] ?? '';
        final isB = auth.contains('tok-b');
        if (r.url.path.endsWith('/me')) {
          return _json({
            'local_scope': isB ? 'scope-b' : 'scope-a',
            'user': {'id': isB ? 2 : 1, 'username': isB ? 'b' : 'a', 'role': 'viewer', 'can_download': true},
          });
        }
        if (r.url.path.endsWith('/shorts/feed')) {
          if (!isB && holdShortsA != null && !holdShortsA.isCompleted) {
            if (reachedA != null && !reachedA.isCompleted) {
              reachedA.complete();
            }
            return holdShortsA.future;
          }
          return _shorts(isB ? 2 : 1, isB ? 'B-1' : 'A-1', isB ? 'clip-b' : 'clip-a');
        }
        return _json(const <String, dynamic>{});
      }),
    )
      ..lanUrl = base
      ..activeBase = base;

    final store = AveraStorage();
    await store.init();
    final theme = AveraThemeController(initialKey: 'rose');
    final app = AveraAppState(storage: store, api: api, theme: theme)..initialized = true;

    await app.completeTokenLogin(bearerToken: 'tok-a', user: 'a', userRole: 'viewer');
    await app.prefetchShorts(force: true);
    final scopeA = app.localScope;
    expect(scopeA, isNotEmpty);
    expect(app.offlineTasks, isEmpty);
    expect(app.shortsLikes, isEmpty);
    expect(app.prefetchedShorts.map((c) => c.title), ['clip-a']);

    await app.toggleShortsLike('KEY-A');
    await store.saveOfflineTasks([
      OfflineTask(canonicalKey: 'KEY-A', fileKey: 'fa', title: 'Task A', number: 'A-100', url: '$base/a.mp4', localPath: '', status: 'pause', doneBytes: 128, totalBytes: 1024),
    ], scope: scopeA);

    holdShortsA = Completer<http.Response>();
    reachedA = Completer<void>();
    final staleA = app.prefetchShorts(force: true);
    await reachedA.future;

    await app.completeTokenLogin(bearerToken: 'tok-b', user: 'b', userRole: 'viewer');
    await app.prefetchShorts(force: true);
    expect(app.localScope, allOf(isNotEmpty, isNot(scopeA)));
    expect(app.offlineTasks, isEmpty);
    expect(app.shortsLikes, isEmpty);
    expect(app.prefetchedShorts.map((c) => c.title), ['clip-b']);

    holdShortsA.complete(_shorts(9, 'A-9', 'stale-a'));
    await staleA;
    expect(app.prefetchedShorts.map((c) => c.title), ['clip-b']);

    holdShortsA = null;
    await app.completeTokenLogin(bearerToken: 'tok-a', user: 'a', userRole: 'viewer');
    await app.prefetchShorts(force: true);
    expect(app.localScope, scopeA);
    expect(app.offlineTasks.map((t) => t.canonicalKey), ['KEY-A']);
    expect(app.shortsLikes, {'KEY-A'});

    holdShortsA = Completer<http.Response>();
    reachedA = Completer<void>();
    final lateAfterLogout = app.prefetchShorts(force: true);
    await reachedA.future;

    await app.logout();
    expect(app.isLoggedIn, isFalse);
    expect(app.localScope, isEmpty);
    expect(app.offlineTasks, isEmpty);
    expect(app.shortsLikes, isEmpty);
    expect(app.prefetchedShorts, isEmpty);

    holdShortsA.complete(_shorts(10, 'A-10', 'late-a'));
    await lateAfterLogout;
    expect(app.prefetchedShorts, isEmpty);

    await Future<void>.delayed(Duration.zero);
    app.dispose();
    theme.dispose();
  });

  test('re-downloaded offline task stays done when stale 503 arrives late', () async {
    await _verifyLateStaleResponse(lateStatus: 503);
  });

  test('re-downloaded offline task stays done when stale 200 arrives late', () async {
    await _verifyLateStaleResponse(lateStatus: 200);
  });

  test('truncated offline download cannot become done and removes cleanly', () async {
    final harness = await _createOfflineHarness();
    final app = harness.app;
    final tempDir = harness.tempDir;
    const canonicalKey = 'B10-TRUNC';
    const fileKey = 'f1';
    final partialBytes = _mp4Bytes(0x33, 40);
    const declaredLength = 128;

    final closed = Completer<void>();
    final msg = await http.runWithClient(
      () => app.enqueueOfflineDownload(
        canonicalKey: canonicalKey,
        fileKey: fileKey,
        number: 'B10-002',
        title: 'B10 Truncated',
        streamUrl: '${harness.base}/media/b10_trunc.mp4',
      ),
      () => _StubHttpClient(
        (_) async => http.StreamedResponse(
          Stream<List<int>>.value(partialBytes),
          200,
          contentLength: declaredLength,
          headers: const {'content-type': 'video/mp4'},
        ),
        onClose: () {
          if (!closed.isCompleted) closed.complete();
        },
      ),
    );
    expect(msg, '已加入离线下载队列');

    final failedTask = await _waitForTask(
      app,
      canonicalKey,
      fileKey,
      (t) => t.status != 'run',
    );
    await closed.future.timeout(const Duration(seconds: 5));
    expect(failedTask.status, 'fail');
    expect(app.hasValidOfflineFile(failedTask), isFalse);
    expect(app.offlineTaskError(failedTask), isNotEmpty);
    expect(failedTask.doneBytes, partialBytes.length);
    expect(failedTask.totalBytes, declaredLength);

    await app.removeOfflineTask(failedTask);
    expect(app.offlineTasks, isEmpty);
    expect(app.offlineTotalBytes, 0);
    expect(tempDir.listSync(recursive: true).whereType<File>(), isEmpty);
  });
}
