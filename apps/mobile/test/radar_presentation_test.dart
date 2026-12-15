import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/pages/discover_page.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final mode in [
    'modern',
    'legacy',
    'empty',
    'denied',
    'switched',
    'partial',
    'many',
  ]) {
    testWidgets('discover radar · $mode', (tester) async {
      final paths = <String>[];
      final writes = <String>[];
      var second = false;
      final c = MockClient((req) async {
        final path = req.url.path;
        if (req.method != 'GET') writes.add(path);
        paths.add(path);
        Object reply = {'items': [], 'channels': [], 'tools': []};
        var status = 200;
        if (path == '/api/v1/radar/subscriptions') {
          if (mode == 'legacy') status = 404;
          if (mode == 'denied') status = 403;
          if (mode != 'empty') {
            reply = {
              'items': [
                {
                  'id': 0,
                  'kind': 'actor',
                  'target_value': second ? '第二站' : '原有关注',
                  'last_status': 'never',
                },
                {
                  'id': 2,
                  'kind': 'keyword',
                  'target_value': '雨中列车',
                  'last_status': 'error',
                  'last_attempt': '2026-03-04T23:25:00Z',
                  'last_sync': '2026-03-01T03:00:00Z',
                  'last_fetched': 5,
                  'last_added': 2,
                },
                {
                  'id': 3,
                  'kind': 'series',
                  'target_value': '新一季',
                  'last_status': 'ok',
                  'last_fetched': 0,
                },
                {
                  'id': 4,
                  'kind': 'studio',
                  'target_value': '晚班车',
                  'last_status': 'error',
                },
                if (mode == 'many')
                  for (int i = 0; i < 160; i++)
                    {
                      'id': 10 + i,
                      'kind': 'keyword',
                      'target_value': '行程 $i',
                      'last_status': 'never',
                    },
              ],
            };
          }
        } else if (path == '/api/v1/radar') {
          reply = {
            'follows': [
              '老名字',
              {'actor_key': '第二位'},
            ],
            'items': [
              {'actor_key': '影片名字不能作为关注'},
            ],
          };
        } else if (path == '/api/v1/pool/items' && mode == 'partial') {
          status = 503;
        }
        return http.Response(
          jsonEncode(reply),
          status,
          headers: {'content-type': 'application/json'},
        );
      });
      SharedPreferences.setMockInitialValues({});
      FlutterSecureStorage.setMockInitialValues({});
      final storage = AveraStorage();
      await storage.init();
      final api =
          AveraApiClient(httpClient: c)
            ..lanUrl = 'http://fixture.invalid'
            ..activeBase = 'http://fixture.invalid'
            ..token = 'fixture';
      final theme = AveraThemeController(initialKey: 'rose');
      final app =
          AveraAppState(storage: storage, api: api, theme: theme)
            ..initialized = true
            ..connected = true
            ..role = 'admin'
            ..username = 'test';
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(320, 820);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      Future<void> open() async {
        await tester.pumpWidget(
          AveraAppScope(
            state: app,
            child: AveraThemeScope(
              controller: theme,
              child: MaterialApp(
                theme: theme.buildThemeData(),
                builder:
                    (context, child) => MediaQuery(
                      data: MediaQuery.of(context).copyWith(
                        disableAnimations: true,
                        textScaler: const TextScaler.linear(1.5),
                      ),
                      child: child!,
                    ),
                home: const DiscoverPage(initialTab: 5),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      Future<void> tap(Finder button) async {
        await tester.ensureVisible(button);
        await tester.pumpAndSettle();
        await tester.tap(button);
        await tester.pumpAndSettle();
      }

      await open();
      expect(tester.takeException(), isNull);
      expect(writes, isEmpty);

      expect(paths, contains('/api/v1/radar/subscriptions'));
      expect(find.text('追更关注'), findsOneWidget);
      if (mode == 'empty') {
        expect(find.text('暂未保存追更关注'), findsOneWidget);
      } else if (mode == 'denied') {
        expect(paths, isNot(contains('/api/v1/radar')));
        expect(find.textContaining('已关注暂不可用'), findsOneWidget);
        expect(find.text('暂未保存追更关注'), findsNothing);
      } else if (mode == 'legacy') {
        expect(find.text('老名字'), findsOneWidget);
        expect(find.text('第二位'), findsOneWidget);
        expect(find.text('影片名字不能作为关注'), findsNothing);
      } else {
        expect(find.text('原有关注'), findsOneWidget);
        expect(find.textContaining('上次部分结果'), findsOneWidget);
        expect(find.textContaining('新增 2 条'), findsOneWidget);
        expect(find.textContaining('上次完整成功'), findsOneWidget);
        expect(find.text('上次完成 · 0 条'), findsOneWidget);
        expect(find.text('晚班车'), findsNothing);
        await tap(find.text('展开'));
        expect(find.text('晚班车'), findsOneWidget);
        expect(find.text('上次检查失败'), findsOneWidget);
        if (mode == 'many') expect(find.text('行程 159'), findsNothing);
        if (mode == 'switched') {
          second = true;
          api.token = 'second';
          app.username = 'other';
          app.bumpRefresh();
          await tester.pumpAndSettle();
          expect(find.text('原有关注'), findsNothing);
          expect(find.text('第二站'), findsOneWidget);
        }
      }
      expect(writes, isEmpty);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(milliseconds: 200));
    });
  }
}
