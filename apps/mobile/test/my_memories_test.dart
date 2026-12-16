import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/experience_focus.dart';
import 'package:avera/pages/detail_page.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/my_memories_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final scale in [1.0, 1.8]) {
    testWidgets(
      'Personal search stays private and picks use their original source at $scale',
      (tester) async {
        final seen = <String>[];
        final recheck = Completer<void>();
        const point = {
          'id': 0,
          'kind': 'pick',
          'status': 'matched',
          'source_id': 34,
          'ms': 18800,
        };
        final entry = {
          'item_id': 17,
          'canonical_key': 'CIN-112',
          'title': '晨风',
          'number': 'CIN-112',
          'score': 5,
          'favorite': true,
          'collections': [
            {'id': 7, 'name': '只有自己知道的一个很长的清单名称散步电影'},
          ],
          'comments': [
            {
              'id': 9,
              'body': '等车的时候忽然下雨了 · Station',
              'at': '2026-06-05T16:22:00Z',
            },
          ],
          'moments': [
            {
              ...point,
              'record_key': 'f34',
              'label': '加长版对照',
              'at': '2026-06-05T16:22:00Z',
            },
            {
              'id': 29,
              'kind': 'annotation',
              'ms': 12345678,
              'status': 'offline',
              'source_id': 0,
              'label': '版本 1',
              'body': '再听一遍',
              'at': '2026-06-05T16:22:00Z',
            },
            for (final kind in ['segment', 'chapter'])
              {
                'id': kind == 'segment' ? 32 : 88,
                'kind': kind,
                'ms': 10125,
                'end_ms': kind == 'segment' ? 18000 : 32000,
                'status': 'changed',
                'source_id': 0,
                'playlist_id': 7,
                'label': '原剪辑已变化',
                'body': kind == 'segment' ? '寄信人' : '在下一站',
                'at': '2026-06-05T16:22:00Z',
              },
            {
              'id': 0,
              'kind': 'pick',
              'status': 'matched',
              'source_id': 34,
              'ms': null,
            },
          ],
        };
        var checks = 0;
        var failSearch = false;
        final client = MockClient((req) async {
          expect(req.url.host, 'fixture.invalid');
          expect(req.url.toString(), isNot(contains('Station')));
          const base = '/api/v1/memories';
          final path = req.url.path;
          Object content = {};
          seen.add('${req.method} ${req.url.path}${req.url.query}');
          if (path == '/api/v1/auth/logout') {
            content = {'ok': true};
          } else if (req.method == 'POST') {
            final data = jsonDecode(utf8.decode(req.bodyBytes));
            if (path == '$base/search') {
              expect(data, {'q': 'Station', 'offset': 0});
              if (failSearch) return http.Response('{}', 403);
              content = {
                'items': [
                  {...entry, 'match': 'Station'},
                ],
                'total': 1,
              };
            } else if (path == '$base/17/play') {
              expect(data, {
                'kind': 'pick',
                'id': 0,
                'source_id': 34,
                'ms': 18800,
              });
              checks++;
              if (checks == 2) await recheck.future;
              content = {
                'ok': true,
                'source_id': checks == 1 ? 31 : 34,
                'ms': 18800,
              };
            } else {
              fail('unexpected POST $path');
            }
          } else if (path == base) {
            final second = req.url.queryParameters['offset'] == '12';
            content = {
              'items': [
                second ? entry : {'item_id': 4, 'title': '白昼'},
              ],
              'next_offset': second ? null : 12,
              'total': 13,
            };
          } else if (path == '$base/17') {
            content = {'item': entry};
          } else {
            fail('unexpected call $path');
          }
          return http.Response.bytes(
            utf8.encode(jsonEncode(content)),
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
                    child: const MyMemoriesPage(),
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

        await pump(scale);
        expect(find.text('白昼'), findsOneWidget);
        await press(find.text('下一页'));
        expect(find.text('晨风'), findsOneWidget);
        await press(find.text('上一页'));
        expect(find.text('白昼'), findsOneWidget);
        await tester.enterText(find.byType(TextField), 'Station');
        await tester.pump();
        expect(seen.length, 3);
        await press(find.text('搜索'));
        expect(tester.testTextInput.isVisible, isFalse);
        expect(
          tester.widget<TextField>(find.byType(TextField)).focusNode?.hasFocus,
          isFalse,
        );
        expect(find.text('晨风'), findsOneWidget);
        expect(find.textContaining('命中'), findsOneWidget);
        expect(find.textContaining('忽然下雨'), findsNothing);
        await press(find.text('完整记录'));
        expect(find.textContaining('命中'), findsNothing);
        expect(find.textContaining('忽然下雨'), findsOneWidget);
        expect(find.text('再听一遍'), findsOneWidget);
        expect(find.text('章节'), findsOneWidget);
        expect(find.text('片段'), findsOneWidget);
        expect(find.text('00:10 - 00:32'), findsOneWidget);
        expect(find.text('00:10 - 00:18'), findsOneWidget);
        expect(find.text('回到这一幕'), findsOneWidget);
        expect(find.text('原文件离线'), findsOneWidget);
        await press(find.text('回到这一幕'));
        expect(checks, 1);
        expect(find.textContaining('找不到当时的片源'), findsOneWidget);
        expect(find.byType(DetailPage), findsNothing);
        await press(find.text('回到这一幕'));
        expect(checks, 2);
        await press(find.text('收起记录'));
        recheck.complete();
        await tester.pumpAndSettle();
        expect(find.byType(DetailPage), findsNothing);
        failSearch = true;
        await press(find.text('搜索'));
        expect(find.textContaining('无权'), findsOneWidget);
        expect(find.text('晨风'), findsNothing);
        expect(find.textContaining('忽然下雨'), findsNothing);
        final signOut = app.logout();
        await tester.pumpAndSettle();
        await signOut;
        await tester.pumpAndSettle();
        expect(find.text('请先登录账号'), findsOneWidget);
        expect(find.text('Station'), findsNothing);
        await tester.pumpWidget(const SizedBox.shrink());
        ExperienceFocusCoordinator.instance.syncSession(
          api: api,
          loggedIn: false,
        );
        await tester.pump();
        expect(tester.takeException(), isNull);
      },
    );
    testWidgets(
      'A matching quote stays with its precise cut and playlist entry at $scale',
      (tester) async {
        const clue = '雪停的那一分钟';
        const clip = {
          'id': 88,
          'kind': 'segment',
          'record_key': 'f52',
          'body': '山间列车',
          'at': '2026-05-19',
          'ms': 31000,
          'end_ms': 44000,
          'playlist_id': 7,
          'source_id': 52,
          'status': 'matched',
          'label': '版本 2',
        };
        const other = {
          'id': 89,
          'kind': 'segment',
          'record_key': 'f23',
          'body': '车窗',
          'ms': 12000,
          'end_ms': 27000,
          'source_id': 23,
          'playlist_id': 8,
          'status': 'offline',
          'label': '版本 1',
        };
        var change = false;
        var calls = 0;
        final slowPlay = Completer<void>();
        final client = MockClient((req) async {
          expect(req.url.query, isNot(contains('雪停')));
          const base = '/api/v1/memories';
          final result = {
            'title': '海边纪行',
            'number': 'TRIP-456',
            'canonical_key': 'TRIP-456',
            'item_id': 9,
            'score': 4,
            'favorite': true,
            'moment_count': 4,
            'collections': [],
            'comments': [],
          };
          Object content;
          if (req.url.path == base) {
            content = {
              'items': [result],
              'total': 1,
            };
          } else if (req.url.path == '$base/search') {
            expect(req.method, 'POST');
            expect(jsonDecode(utf8.decode(req.bodyBytes)), {
              'q': clue,
              'offset': 0,
            });
            content = {
              'total': 1,
              'items': [
                {
                  ...result,
                  'match': clue,
                  'match_kind': 'segment',
                  'moments': [
                    {...clip, 'playlist_count': 3, 'matched_text': clue},
                  ],
                },
              ],
            };
          } else if (req.url.path == '$base/9') {
            content = {
              'item': {
                ...result,
                if (change) ...{
                  'score': 2,
                  'favorite': false,
                  'moment_count': 2,
                  'collections': [
                    {'id': 17, 'name': '改后的清单'},
                  ],
                },
                'moments': [
                  other,
                  if (change) {...clip, 'id': 99, 'body': '同一秒的新片段'} else clip,
                ],
              },
            };
          } else if (req.url.path == '$base/9/play') {
            calls++;
            expect(jsonDecode(utf8.decode(req.bodyBytes)), {
              'kind': 'segment',
              'id': 88,
              'source_id': 52,
              'ms': 31000,
            });
            if (calls == 1) {
              await slowPlay.future;
              content = {'ok': true, 'source_id': 52, 'ms': 31000};
            } else if (calls == 2) {
              return http.Response('{}', 502);
            } else {
              content = {'ok': false};
            }
          } else {
            fail('Unexpected request');
          }
          return http.Response.bytes(
            utf8.encode(jsonEncode(content)),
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
                    child: const MyMemoriesPage(),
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

        await pump(scale);
        await tester.enterText(find.byType(TextField), clue);
        await press(find.text('搜索'));
        expect(find.text('版本 2'), findsOneWidget);
        expect(find.text('00:31 - 00:44'), findsOneWidget);
        expect(find.text('已入 3 个片单'), findsOneWidget);
        expect(find.text('版本 1'), findsNothing);
        expect(calls, 0);
        // Only an explicit match gets a direct action. Do not open the parent card.
        expect(find.text('回到这一幕'), findsOneWidget);
        await tester.ensureVisible(find.text('回到这一幕'));
        await tester.pumpAndSettle();
        await tester.tap(find.text('回到这一幕'));
        await tester.pump();
        expect(calls, 1);
        expect(find.text('定位中…'), findsOneWidget);
        expect(find.text('完整记录'), findsOneWidget);
        await tester.tap(find.text('定位中…'));
        await tester.pump();
        expect(calls, 1);
        await tester.tap(find.text('完整记录'));
        await tester.pump();
        slowPlay.complete();
        await tester.pumpAndSettle();
        expect(find.byType(DetailPage), findsNothing);
        expect(find.text('本次命中（1）'), findsOneWidget);
        await press(find.text('收起记录'));
        await press(find.text('回到这一幕'));
        expect(calls, 2);
        expect(find.text('重试'), findsOneWidget);
        await press(find.text('重试'));
        expect(calls, 3);
        expect(find.byType(DetailPage), findsNothing);
        await press(find.text('完整记录'));
        expect(find.text('本次命中（1）'), findsOneWidget);
        expect(find.text('已入 3 个片单'), findsOneWidget);
        expect(find.text('版本 1'), findsOneWidget);
        expect(
          tester.getTopLeft(find.text('00:31 - 00:44')).dy,
          lessThan(tester.getTopLeft(find.text('00:12 - 00:27')).dy),
        );
        await press(find.text('回到这一幕'));
        expect(calls, 4);
        expect(find.byType(DetailPage), findsNothing);
        await press(find.text('收起记录'));
        change = true;
        await press(find.text('完整记录'));
        expect(find.text('本次命中（1）'), findsNothing);
        expect(find.text('记录已变化，可重新搜索。'), findsOneWidget);
        expect(find.text('已入 3 个片单'), findsNothing);
        expect(find.text('同一秒的新片段'), findsOneWidget);
        expect(find.text('2 处片段'), findsOneWidget);
        expect(find.text('4 处片段'), findsNothing);
        expect(find.text('已收藏'), findsNothing);
        expect(find.text('改后的清单'), findsOneWidget);
        expect(calls, 4);
        await tester.pumpWidget(const SizedBox.shrink());
        ExperienceFocusCoordinator.instance.syncSession(
          api: api,
          loggedIn: false,
        );
        await tester.pump();
        expect(tester.takeException(), isNull);
      },
    );
  }
}
