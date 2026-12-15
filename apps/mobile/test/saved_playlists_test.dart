import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';

import 'package:avera/pages/detail_page.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/collections_tier_stats_pages.dart';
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
      'Segment playlists verify the original cut, ignore late replies and only remove confirmed records at $scale',
      (tester) async {
        final requests = <Map<String, dynamic>>[];
        final removed = <String>[];
        var failLists = false;
        var deleted = false;
        var rejectDelete = false;
        var momentsFetches = 0;
        final recheck = Completer<void>();
        final entry = {
          'id': 29,
          'moment_kind': 'chapter',
          'playlist_id': 7,
          'item_id': 17,
          'canonical_key': 'CIN-112',
          'number': 'CIN-112',
          'title': '清晨的风',
          'label': '蓝色明信片',
          'file_key': 'f34',
          'version_status': 'matched',
          'file_label': '版本 2',
          'start_ms': 10125,
          'end_ms': 16750,
        };
        const base = '/api/v1/collections';
        final client = MockClient((req) async {
          final path = req.url.path;
          Object content = {'items': []};
          int status = 200;
          if (req.method == 'POST') {
            expect(path, '/api/v1/memories/17/play');
            final request =
                jsonDecode(utf8.decode(req.bodyBytes)) as Map<String, dynamic>;
            expect(request, {
              'kind': 'chapter',
              'id': 29,
              'source_id': 34,
              'ms': 10125,
            });
            requests.add(request);
            if (requests.length == 2) {
              await recheck.future;
            }
            content = {
              'ok': true,
              'source_id': requests.length == 1 ? 31 : 34,
              'ms': 10125,
            };
          } else if (req.method == 'DELETE') {
            expect(path, '$base/moments/7/items/29');
            removed.add(path);
            if (!rejectDelete) deleted = true;
            content = {'ok': true, 'removed': rejectDelete ? 0 : 1};
          } else if (path == '$base/moments') {
            momentsFetches++;
            if (failLists) {
              status = 403;
              content = {'detail': 'denied'};
            } else {
              content = {
                'items': [
                  {
                    'id': 7,
                    'name': '收藏的片段与章节',
                    'quick_save': 1,
                    'items': [
                      if (!deleted) entry,
                      {
                        ...entry,
                        'id': 38,
                        'file_key': '',
                        'version_status': 'unassigned',
                        'file_label': '历史记录未区分版本',
                        'label': '旧时车站',
                        'moment_kind': 'segment',
                      },
                    ],
                  },
                ],
              };
            }
          } else if (path != base && path != '$base/smart') {
            content = {};
          }
          return http.Response.bytes(
            utf8.encode(jsonEncode(content)),
            status,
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
                    child: const PlaylistsPage(),
                  ),
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();
        }

        await pump(scale);
        Future<void> click(String s, {bool settle = true}) async {
          final finder = find.text(s).first;
          await tester.ensureVisible(finder);
          await tester.pumpAndSettle();
          await tester.tap(finder);
          if (settle) {
            await tester.pumpAndSettle();
          } else {
            await tester.pump();
          }
        }

        await click('片段精选');
        expect(momentsFetches, 1);
        await click('收藏的片段与章节');
        expect(find.text('蓝色明信片'), findsOneWidget);
        expect(find.text('回看'), findsOneWidget);
        await click('回看');
        expect(requests, hasLength(1));
        expect(find.byType(DetailPage), findsNothing);
        await click('回看', settle: false);
        await tester.tap(find.text('静态收藏夹'));
        await tester.pump();
        recheck.complete();
        await tester.pumpAndSettle();
        expect(requests, hasLength(2));
        expect(find.byType(DetailPage), findsNothing);
        await click('片段精选');
        await click('移出');
        await click('取消');
        expect(removed, isEmpty);
        rejectDelete = true;
        await click('移出');
        await click('确认移出');
        expect(removed, hasLength(1));
        expect(find.text('蓝色明信片'), findsOneWidget);
        rejectDelete = false;
        failLists = true;
        await click('移出');
        await click('确认移出');
        expect(removed, hasLength(2));
        expect(find.text('暂无查看权限'), findsOneWidget);
        expect(find.text('蓝色明信片'), findsNothing);
        expect(find.text('旧时车站'), findsNothing);
        failLists = false;
        await click('重试');
        await click('收藏的片段与章节');
        expect(find.text('旧时车站'), findsOneWidget);
        expect(find.text('回看'), findsNothing);
        await tester.pumpWidget(const SizedBox.shrink());
        expect(tester.takeException(), isNull);
      },
    );
  }
}
