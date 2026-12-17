import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/experience_focus.dart';
import 'package:avera/core/models.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/transfer_tray.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final mode in ['local', 'cloud', 'queued', 'owner', 'stale', 'empty', 'denied', 'switch']) {
    testWidgets('downloads in the top bar · $mode', (tester) async {
      const activity = '/api/v1/downloads/activity';
      final posts = <http.Request>[];
      var summaries = 0;
      var details = 0;
      var stale = false;
      final cloud = mode == 'cloud' || mode == 'queued';
      final client = MockClient((req) async {
        if (req.method != 'GET') {
          posts.add(req);
          return http.Response('{}', 200);
        }
        expect(req.url.path, activity);
        final open = req.url.queryParameters['details'] == 'true';
        if (open) {
          details++;
          if (stale) return http.Response('{}', 500);
          if (mode == 'denied') return http.Response('{}', 403);
        } else {
          summaries++;
        }
        return http.Response.bytes(utf8.encode(jsonEncode({
          'user_id': mode == 'owner' && open ? 2 : 1,
          'active': mode == 'empty' ? 0 : 1,
          'attention': mode == 'empty' ? 0 : 2,
          'setup': false,
          'can_local': !cloud,
          'items': [
            if (open && mode != 'empty')
              {
                'id': 'demo',
                'kind': cloud ? 'cloud' : 'local',
                'bucket': 'active',
                'status': '排队中',
                'title': '沿海公路',
                'revision': 17 + posts.length,
                if (mode != 'queued') 'progress': 35,
                'actions': [posts.isEmpty ? 'pause' : 'resume', 'cancel'],
              }
          ],
        })), 200, headers: {'content-type': 'application/json'});
      });
      SharedPreferences.setMockInitialValues({});
      FlutterSecureStorage.setMockInitialValues({});
      final storage = AveraStorage();
      await storage.init();
      final api = AveraApiClient(httpClient: client)
        ..lanUrl = 'http://fixture.invalid'
        ..activeBase = 'http://fixture.invalid'
        ..token = 'fixture';
      final theme = AveraThemeController(initialKey: 'rose');
      final app = AveraAppState(storage: storage, api: api, theme: theme)
        ..initialized = true
        ..connected = true
        ..role = cloud ? 'viewer' : 'admin'
        ..username = 'test'
        ..currentUser = const UserAccount(id: 1, username: 'test');
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(320, 740);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      Future<void> pump(bool hidden) async {
        await tester.pumpWidget(AveraAppScope(
          state: app,
          child: AveraThemeScope(controller: theme, child: MaterialApp(
            theme: theme.buildThemeData(),
            builder: (context, child) => MediaQuery(
              data: MediaQuery.of(context).copyWith(textScaler: const TextScaler.linear(1.5)),
              child: child!,
            ),
            home: Scaffold(body: ExperienceFocusBoundary(
              occluded: hidden,
              child: const TransferTrayButton(),
            )),
          )),
        ));
        await tester.pumpAndSettle();
      }
      await pump(true);
      await tester.pump(const Duration(seconds: 62));
      expect(summaries, 0);
      await pump(false);
      expect(summaries, 1);
      expect(details, 0);
      if (mode != 'empty') expect(find.text('3'), findsOneWidget);
      await tester.tap(find.byType(TransferTrayButton));
      await tester.pumpAndSettle();
      expect(details, 1);
      if (mode == 'owner' || mode == 'empty' || mode == 'denied') {
        expect(find.text('沿海公路'), findsNothing);
        expect(find.text('暂停'), findsNothing);
        if (mode == 'empty') expect(find.text('当前暂无传输中的任务'), findsOneWidget);
        if (mode == 'denied') expect(find.text('暂无查看权限'), findsOneWidget);
      } else {
        expect(find.text('沿海公路'), findsOneWidget);
        if (mode == 'queued') {
          expect(find.byType(LinearProgressIndicator), findsNothing);
        } else {
          final bar = tester.widget<LinearProgressIndicator>(find.byType(LinearProgressIndicator));
          expect(bar.value, closeTo(0.35, 0.001));
        }
        expect(find.text('本地保存管理'), cloud ? findsNothing : findsOneWidget);
        expect(find.text('取消'), findsNothing);
        expect(find.text('下载中心'), findsOneWidget);
        if (mode == 'switch') {
          api.token = 'next';
          app.username = 'next';
          app.currentUser = const UserAccount(id: 2, username: 'next');
          app.notifyListeners();
          await pump(false);
          expect(find.text('沿海公路'), findsNothing);
          expect(find.text('3'), findsNothing);
        } else if (mode == 'stale') {
          stale = true;
          await tester.pump(const Duration(seconds: 5));
          await tester.pumpAndSettle();
          expect(find.textContaining('更新失败'), findsOneWidget);
          expect(find.text('暂停'), findsNothing);
        } else {
          await tester.ensureVisible(find.text('暂停'));
          await tester.tap(find.text('暂停'));
          await tester.pumpAndSettle();
          expect(posts, hasLength(1));
          if (cloud) {
            expect(posts.single.url.path, '/api/v1/downloads/tasks/demo');
            expect(jsonDecode(posts.single.body), {'revision': 17, 'action': 'pause'});
          } else {
            expect(posts.single.url.path, '/api/v1/local-copies/demo/pause');
            expect(posts.single.url.queryParameters['generation'], '17');
          }
          expect(find.text('继续'), findsOneWidget);
          // The last drawable frame precedes hidden/paused. The sheet
          // must already have disappeared before Flutter suspends frames.
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
          await tester.pumpAndSettle();
          expect(find.text('沿海公路'), findsNothing);
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
          final count = summaries + details;
          await tester.pump(const Duration(seconds: 65));
          expect(summaries + details, count);
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
          await tester.pumpAndSettle();
          expect(find.text('沿海公路'), findsNothing);
        }
      }
      expect(tester.takeException(), isNull);
      expect(posts, hasLength(['local', 'cloud', 'queued'].contains(mode) ? 1 : 0));
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }
}
