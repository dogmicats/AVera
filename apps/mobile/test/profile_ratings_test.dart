import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/experience_focus.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/my_memories_page.dart';
import 'package:avera/pages/my_ratings_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/poster_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final scale in [1.0, 1.8]) {
    testWidgets('Personal ratings page, retries and identity changes at $scale', (
      tester,
    ) async {
      final calls = <String>[];
      var total = 55;
      var status = 200;
      var ignoredFilter = false;
      Completer<void>? blocker;
      final client = MockClient((req) async {
        expect(req.url.host, 'fixture.invalid');
        if (req.url.path == '/api/v1/memories') {
          return http.Response('{"items":[],"total":0}', 200);
        }
        expect(req.method, 'GET');
        expect(req.url.path, '/api/v1/catalog/items');
        final q = req.url.queryParameters;
        final sort = q['sort']!;
        expect(['rated_at', 'myrating'], contains(sort));
        final start = int.parse(q['offset']!);
        expect(q, {
          'sort': sort,
          'order': 'desc',
          'limit': '48',
          'myrating': '1',
          'offset': '$start',
        });
        calls.add('$sort/$start');
        final count = total;
        final prefix = sort == 'rated_at' ? 'RECENT' : 'STAR';
        final wait = blocker;
        blocker = null;
        if (wait != null) await wait.future;
        if (status != 200) {
          return http.Response('{"detail":"internal debug text"}', status);
        }
        final page = {
          'total': count,
          'items': [
            for (var i = start; i < start + 48 && i < count; i++)
              {
                'id': i + 1,
                'canonical_key': 'item-$i',
                'number': '$prefix-$i',
                'title': '雨天的散步',
                'my_rating': ignoredFilter ? 0 : 5,
                'is_online': true,
              },
          ],
        };
        return http.Response.bytes(
          utf8.encode(jsonEncode(page)),
          200,
          headers: {'content-type': 'application/json'},
        );
      });
      SharedPreferences.setMockInitialValues({});
      FlutterSecureStorage.setMockInitialValues({});
      final storage = AveraStorage();
      await storage.init();
      final api =
          AveraApiClient(httpClient: client)
            ..lanUrl = 'http://fixture.invalid'
            ..activeBase = 'http://fixture.invalid'
            ..token = 'fixture';
      final theme = AveraThemeController(initialKey: 'rose');
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(320, 865);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      Future<void> pumpUser() async {
        final app =
            AveraAppState(storage: storage, api: api, theme: theme)
              ..initialized = true
              ..connected = true
              ..username = 'fixture';
        app.preferences = app.preferences.copyWith(
          gridColumns: scale == 1.0 ? 3 : 4,
        );
        await tester.pumpWidget(
          AveraAppScope(
            state: app,
            child: AveraThemeScope(
              controller: theme,
              child: MaterialApp(
                theme: theme.buildThemeData(),
                home: MediaQuery(
                  data: MediaQueryData(
                    size: tester.view.physicalSize,
                    textScaler: TextScaler.linear(scale),
                  ),
                  child: const MyRatingsPage(),
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      Future<void> press(String label) async {
        await tester.tap(find.text(label));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
      }

      await pumpUser();
      expect(calls, ['rated_at/0']);
      expect(find.text('RECENT-0'), findsOneWidget);
      expect(find.text('共 55 部'), findsOneWidget);
      expect(find.textContaining('5星'), findsWidgets);
      if (scale == 1.0) {
        expect(find.text('5星 必藏'), findsWidgets);
      }
      expect(
        tester.widget<PosterCard>(find.byType(PosterCard).first).item.myRating,
        5,
      );
      await press('高分在前');
      expect(find.text('STAR-0'), findsOneWidget);
      status = 502;
      await press('下一页');
      expect(find.text('STAR-0'), findsOneWidget);
      expect(find.textContaining('internal debug text'), findsNothing);
      expect(calls.last, 'myrating/48');
      status = 200;
      await press('重试');
      expect(calls.last, 'myrating/48');
      expect(find.text('第 2 / 2 页'), findsOneWidget);
      expect(find.text('STAR-48'), findsOneWidget);

      await press('搜观影记录');
      expect(find.byType(MyMemoriesPage), findsOneWidget);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(find.text('STAR-48'), findsOneWidget);
      expect(calls.last, 'myrating/48');

      // Clearing all ratings on the final page moves back to the last valid page.
      total = 48;
      await press('搜观影记录');
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(calls.sublist(calls.length - 2), ['myrating/48', 'myrating/0']);
      expect(find.text('STAR-0'), findsOneWidget);
      expect(find.text('下一页'), findsNothing);
      status = 403;
      await press('最近评分');
      expect(find.byType(PosterCard), findsNothing);
      expect(find.textContaining('无权'), findsOneWidget);
      status = 200;
      ignoredFilter = true;
      await press('重试');
      expect(find.byType(PosterCard), findsNothing);
      expect(find.textContaining('未能核对'), findsOneWidget);
      ignoredFilter = false;
      await press('重试');
      expect(find.text('RECENT-0'), findsOneWidget);

      final old = Completer<void>();
      blocker = old;
      await tester.tap(find.text('高分在前'));
      await tester.pump();
      expect(calls.last, 'myrating/0');
      total = 0;
      api.token = 'other-fixture';
      await pumpUser();
      expect(find.byType(PosterCard), findsNothing);
      expect(find.text('还没有已评分影片'), findsOneWidget);
      old.complete();
      await tester.pumpAndSettle();
      expect(find.byType(PosterCard), findsNothing);
      expect(find.text('还没有已评分影片'), findsOneWidget);
      final before = calls.length;
      api.token = '';
      await pumpUser();
      expect(calls.length, before);
      expect(find.textContaining('请先登录'), findsWidgets);
      await tester.pumpWidget(const SizedBox.shrink());
      ExperienceFocusCoordinator.instance.syncSession(
        api: api,
        loggedIn: false,
      );
      await tester.pump();
      expect(tester.takeException(), isNull);
    });
  }
}
