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
  const path = '/api/v1/radar/shelf';
  for (final mode in [
    'admin',
    'viewer',
    'denied',
    'empty',
    'search',
    'switch',
    'gone',
    'more',
    'offline',
  ]) {
    testWidgets('radar to shelf · $mode', (tester) async {
      final requests = <Uri>[];
      final writes = <String>[];
      final c = MockClient((req) async {
        final uri = req.url;
        final item = {
          'number': 'SAIL-245',
          'title': '桥上的人',
          'series': '长夜班车' * 13,
          'actors': ['车站甲', '车站乙'],
          'matches': [
            {'kind': 'actor', 'target_value': '港口'},
          ],
          'tags': ['清晨', '星空'],
          'item_id': mode == 'viewer' ? 53 : 0,
          'canonical_key': mode == 'viewer' ? 'WALK-777' : '',
          'owned': mode == 'viewer',
        };
        Object reply = {'items': [], 'channels': [], 'tools': []};
        int status = 200;
        if (uri.path.startsWith(path)) {
          requests.add(uri);
          if (req.method != 'GET') writes.add(uri.path);
          if (uri.path == path) {
            final later = uri.queryParameters['offset'] == '1';
            final query = uri.queryParameters['q'];
            if (mode == 'denied') status = 403;
            reply = {
              'items':
                  mode == 'empty' || (mode == 'gone' && requests.length > 1)
                      ? []
                      : [
                        if (later || query != null)
                          {...item, 'title': '第二班', 'number': 'SAIL-246'}
                        else
                          item,
                      ],
              'has_more': mode == 'more' && !later,
              'counts': {
                'missing': 3421,
                'wanted': 23,
                'owned': 1001,
                'folded': 32,
              },
              'total': mode == 'more' ? 2 : 1,
              'offset': later ? 1 : 0,
            };
          } else if (uri.path.endsWith('/refresh')) {
            reply = {
              'status': mode == 'offline' ? 'offline' : 'partial',
              'item': {'number': 'SAIL-245', 'studio': '南方'},
            };
          } else {
            if (mode == 'gone') status = 404;
            reply = {...item, 'plot': '岸边有一座灯塔。'};
          }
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
            ..role = mode == 'viewer' ? 'viewer' : 'admin'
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

      expect(requests, isEmpty);
      await tap(find.text('关注查缺'));
      expect(requests.single.queryParameters['section'], 'missing');
      expect(writes, isEmpty);
      if (mode == 'empty') {
        expect(find.text('暂无待入库作品'), findsOneWidget);
      } else if (mode == 'denied') {
        expect(find.text('无权查看关注查缺'), findsOneWidget);
        expect(find.text('桥上的人'), findsNothing);
      } else if (mode == 'more') {
        await tap(find.textContaining('加载更多'));
        expect(requests.last.queryParameters['offset'], '1');
        expect(find.text('第二班'), findsOneWidget);
      } else if (mode == 'search') {
        await tester.enterText(find.byType(TextField).last, '远方');
        await tap(find.text('查找'));
        expect(requests.last.queryParameters['q'], '远方');
        expect(find.text('第二班'), findsOneWidget);
      } else {
        await tap(find.text('桥上的人'));
        expect(requests[1].path, '$path/SAIL-245');
        if (mode == 'gone') {
          expect(requests.map((r) => r.path), [path, '$path/SAIL-245', path]);
          expect(find.text('补全资料'), findsNothing);
          expect(find.text('这部作品已不在关注查缺中'), findsOneWidget);
          await tap(find.text('返回列表'));
          expect(find.text('桥上的人'), findsNothing);
          expect(find.text('暂无待入库作品'), findsOneWidget);
        } else if (mode == 'viewer') {
          expect(find.text('查看片库详情'), findsOneWidget);
          expect(find.text('补全资料'), findsNothing);
        } else if (mode == 'switch') {
          api.token = 'other';
          app.username = 'other';
          app.bumpRefresh();
          await tester.pumpAndSettle();
          expect(find.text('桥上的人'), findsNothing);
          expect(find.text('岸边有一座灯塔。'), findsNothing);
        } else {
          await tap(find.text('补全资料'));
          expect(writes, isEmpty);
          await tap(find.text('取消'));
          expect(writes, isEmpty);
          await tap(find.text('补全资料'));
          await tap(find.text('开始查询'));
          expect(writes, ['$path/SAIL-245/refresh']);
          expect(find.text('桥上的人'), findsOneWidget);
          expect(find.textContaining('原有信息已保留'), findsWidgets);
        }
      }
      if (mode != 'admin' && mode != 'offline') expect(writes, isEmpty);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(milliseconds: 200));
    });
  }
}
