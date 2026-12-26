import 'dart:async';
import 'dart:convert';
import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/models.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

http.Response _json(Map<String, dynamic> body, {int status = 200}) =>
    http.Response(jsonEncode(body), status, headers: const {'content-type': 'application/json; charset=utf-8'});

http.Response _shorts(int id, String key, String title) =>
    _json({'items': [{'id': id, 'canonical_key': key, 'number': key, 'title': title}]});

void main() {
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
}
