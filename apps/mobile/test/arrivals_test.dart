import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/experience_focus.dart';
import 'package:avera/pages/detail_page.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/arrivals_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final scale in [1.0, 1.8]) {
    testWidgets(
      'Active arrival, unfetched source, alias, cursor and explicit seen / wish at $scale',
      (tester) async {
        final writes = <String>[];
        final reads = <String>[];
        var confirmed = false;
        var marked = false;
        final client = MockClient((req) async {
          expect(req.url.host, 'fixture.invalid');
          const base = '/api/v1/discovery/updates';
          final path = req.url.path;
          Object content = {};
          if (req.method == 'POST') {
            final body = jsonDecode(utf8.decode(req.bodyBytes));
            writes.add(path.substring(base.length));
            if (path == '$base/seen') {
              expect(body, {
                'ids': [7],
              });
              confirmed = true;
              content = {'confirmed': 1};
            } else if (path == '$base/9/want') {
              marked = true;
              content = {'state': 'wanted'};
            } else {
              fail('unexpected POST $path');
            }
          } else if (path == base) {
            final query = req.url.queryParameters;
            final cursor = query['before'] ?? '0';
            expect(
              query['offset_min'],
              DateTime.now().timeZoneOffset.inMinutes.toString(),
            );
            final today = query['period'] == 'today';
            reads.add('${query['period']}:$cursor');
            content = {
              'unread': confirmed ? 1 : 2,
              'today': 2,
              'incomplete': [
                {'target': '山下剧社', 'reason': '有一项尚未查完'},
              ],
              'next_before': cursor == '0' && !confirmed ? 9 : null,
              'items': [
                if (cursor == '0')
                  {
                    'id': 9,
                    'kind': 'follow',
                    'title': '吹过的风',
                    'reason': '你在追的创作者',
                    'number': 'DEMO-736',
                    'read': false,
                    'can_want': !marked,
                    'status': marked ? '已想看，等片源' : '尚未入库',
                  },
                if (cursor == '9' || today)
                  {
                    'id': 7,
                    'kind': 'ready',
                    'title': '晨风',
                    'item_id': 12,
                    'canonical_key': 'ARCHIVE-101',
                    'source_id': 2,
                    'reason': '你等的本地版本已入库',
                    'status': '有本地文件',
                    'read': confirmed,
                  },
              ],
            };
          } else if (path == '/api/v1/catalog/items/ARCHIVE-101') {
            content = {
              'id': 12,
              'canonical_key': 'ARCHIVE-101',
              'number': 'ARCHIVE-101',
              'title': '晨风',
              'sources': [
                {'id': 1, 'name': 'first.mp4', 'is_online': true},
                {'id': 2, 'name': 'new.mp4', 'is_online': true},
              ],
            };
          } else if (path.endsWith('/similar') || path.endsWith('/tags')) {
            content = {'items': []};
          } else if (req.method == 'PUT') {
            fail('looking at an update must not change defaults');
          }
          return http.Response.bytes(
            utf8.encode(jsonEncode(content)),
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
                    child: const ArrivalsPage(),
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
        expect(find.text('吹过的风'), findsOneWidget);
        expect(find.textContaining('山下剧社'), findsOneWidget);
        expect(writes, isEmpty);
        expect(reads, ['unread:0']);
        await press(find.text('想看'));
        expect(writes, ['/9/want']);
        expect(find.text('已想看，等片源'), findsOneWidget);
        await press(find.text('下一页'));
        expect(reads.last, 'unread:9');
        expect(find.text('晨风'), findsOneWidget);
        expect(writes, ['/9/want']);
        await press(find.text('上一页'));
        expect(reads.last, 'unread:0');
        await press(find.text('下一页'));
        await press(find.text('查看版本'));
        expect(find.textContaining('本次更新 · new.mp4'), findsOneWidget);
        expect(
          tester.getTopLeft(find.textContaining('本次更新 · new.mp4')).dy,
          lessThan(tester.getTopLeft(find.text('first.mp4')).dy),
        );
        Navigator.of(tester.element(find.text('first.mp4'))).pop();
        await tester.pumpAndSettle();
        Navigator.of(tester.element(find.byType(DetailPage))).pop();
        await tester.pumpAndSettle();
        expect(writes, ['/9/want']);
        await press(find.textContaining('这页已读'));
        expect(writes, ['/9/want', '/seen']);
        expect(reads.last, 'unread:0');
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
