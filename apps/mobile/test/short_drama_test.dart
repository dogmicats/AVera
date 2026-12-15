import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/short_drama_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final admin in [false, true]) {
    testWidgets(
      'Short drama: deliberate actions, distinct ranks and choices (admin $admin)',
      (tester) async {
        final writes = <String>[];
        final names = ['剧场周榜', '新剧速递'];
        var following = false;
        int? savedId;
        final client = MockClient((req) async {
          expect(req.url.host, 'fixture.invalid');
          const base = '/api/v1/short-dramas';
          if (req.method == 'POST') {
            final body = jsonDecode(utf8.decode(req.bodyBytes));
            final action = req.url.path.split('/').last;
            writes.add(action);
            switch (action) {
              case 'follow':
                expect(body, {'key': 'after-rain', 'enabled': true});
                following = true;
              case 'keep':
                expect(body, {'id': 11});
                savedId = body['id'];
              case 'sniff':
                expect(admin, true);
                return http.Response('unavailable', 503);
              default:
                fail('unexpected mutation $action');
            }
          } else {
            expect(req.url.path, base);
          }
          return http.Response.bytes(
            utf8.encode(
              jsonEncode({
                'can_fetch': admin,
                'feeds': [
                  for (final i in [0, 1])
                    {
                      'id': i + 1,
                      'name': names[i],
                      'mode': 'paste',
                      'count': 3,
                    },
                ],
                'items': [
                  {
                    'key': 'after-rain',
                    'title': '雨过天晴',
                    'following': following,
                    'ranked': true,
                    'rank': 8,
                    'rank_source': names.first,
                    'episode_count': 2,
                    'sources': names,
                    'episodes': [
                      for (final id in [11, 12, 13])
                        {
                          'id': id,
                          'title': '雨过天晴',
                          'sources': names,
                          'label': id == 11 ? '第1集' : '第2集',
                          'kind': id == 13 ? 'ed2k' : 'magnet',
                          'saved': savedId == id,
                        },
                    ],
                  },
                  {
                    'key': 'evening',
                    'title': '暮色',
                    'following': false,
                    'ranked': false,
                    'rank': 3,
                    'sources': [names.first],
                    'episodes': [
                      {
                        'id': 22,
                        'title': '暮色',
                        'kind': 'page',
                        'page_url': 'javascript:evil()',
                      },
                      {
                        'id': 23,
                        'title': '暮色',
                        'kind': 'page',
                        'page_url': 'https://example.invalid/ep2',
                      },
                      {
                        'id': 24,
                        'title': '暮色',
                        'kind': 'page',
                        'page_url': 'https://user@example.invalid/ep3',
                      },
                    ],
                  },
                ],
              }),
            ),
            200,
            headers: {'content-type': 'application/json'},
          );
        });
        SharedPreferences.setMockInitialValues({});
        final storage = AveraStorage();
        await storage.init();
        final api =
            AveraApiClient(httpClient: client)
              ..lanUrl = 'http://fixture.invalid'
              ..activeBase = 'http://fixture.invalid'
              ..token = 'fixture';
        final theme = AveraThemeController(initialKey: 'rose');
        final app =
            AveraAppState(storage: storage, api: api, theme: theme)
              ..initialized = true
              ..connected = true
              ..username = 'fixture';
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = const Size(320, 1024);
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        Future<void> pump(double scale) async {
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
                    child: const ShortDramaPage(),
                  ),
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();
        }

        Future<void> press(Finder finder) async {
          await tester.ensureVisible(finder);
          await tester.pumpAndSettle();
          await tester.tap(finder);
          await tester.pumpAndSettle();
        }

        await pump(1);
        expect(writes, isEmpty);
        expect(find.text('剧场周榜 · 第 8 名'), findsOneWidget);
        expect(find.textContaining('第 3 名'), findsNothing);
        expect(find.text('手动嗅探'), admin ? findsOneWidget : findsNothing);
        expect(find.textContaining('2 集 · 3 条线索'), findsOneWidget);
        await press(find.text('追更').first);
        expect(writes, ['follow']);
        await press(find.text('展开分集 ▾').first);
        expect(find.text('+ 留在订阅池'), findsNWidgets(3));
        await press(find.text('+ 留在订阅池').first);
        expect(writes, ['follow', 'keep']);
        await pump(1.8);
        expect(tester.takeException(), isNull);
        await pump(1);
        expect(find.text('✓ 已在订阅池'), findsOneWidget);
        expect(find.text('1 条已留在订阅池'), findsOneWidget);
        await press(find.text('收起分集 ▴'));
        await press(find.text('展开分集 ▾').last);
        expect(find.text('+ 留在订阅池'), findsNothing);
        expect(find.textContaining('javascript:'), findsNothing);
        expect(find.text('仅记录'), findsNWidgets(3));
        expect(find.textContaining('http'), findsNothing);
        expect(find.text('来源页 ↗'), findsNothing);
        await pump(1.8);
        expect(tester.takeException(), isNull);
        await pump(1);
        if (admin) {
          await press(find.text('手动嗅探'));
          expect(writes.last, 'sniff');
          expect(find.textContaining('已保留现有列表'), findsOneWidget);
          expect(find.text('雨过天晴'), findsNWidgets(2));
        }
        await press(find.text('管理来源 ▾'));
        await pump(1.8);
        expect(tester.takeException(), isNull);
      },
    );
  }
}
