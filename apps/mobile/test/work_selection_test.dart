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
  for (final mode in ['details', 'early', 'no-photo', 'stale']) {
    testWidgets('work choice at 320, large text · $mode', (tester) async {
      final requests = <String>[];
      final choices = <String>[];
      final c = MockClient((req) async {
        final p = req.url.path;
        final early = mode == 'early';
        final missing = mode == 'no-photo';
        final row = {
          'id': 15,
          'canonical_key': 'FERRY-111',
          'number': 'FERRY-111',
          'title': missing ? 'FERRY-111' : '大海与小镇',
          'state': early ? 'wanted' : 'new',
          'source_channel': 'rss_forum',
          'work': {
            'archived': true,
            'item_id': 97887529898629,
            'availability': 'none',
            'revision': 'e' * 64,
            'stage': early ? 'verify' : 'new',
            'status_label': '已收录 · 暂无片源',
            'first_seen': '2026-12-09T18:01:00Z',
            'resource_count': 1,
            'origin_count': 2,
            'new_marks': ['高清', '中字'],
          },
          'review': {
            'status': missing ? 'missing' : 'ready',
            'received_at': '2026-12-05T10:00:00',
            'origins': ['河岸放映室', '周末新片'],
            'reasons': ['关注的系列'],
            'rating': '8.1',
            if (!missing) 'field_sources': {'rating': '本地资料'},
            if (missing) 'missing': ['封面', '题材', '演员', '简介'],
            'can_check': true,
            'auto': false,
          },
          if (!missing) 'actors': ['苏雨', '张可'],
          if (!missing) 'release_date': '2026-08-15',
          if (!missing) 'plot': '从日出到海边的晚霞。',
          if (!missing) 'tags': ['旅行', '纪实'],
        };
        int status = 200;
        Object reply = {'items': [], 'tools': [], 'channels': []};
        if (req.method != 'GET') requests.add(p);
        if (p == '/api/v1/pool/items') {
          reply = {
            'items': [row],
            'total': 1,
            'counts': {'review': 1},
            'review_settings': {'enabled': true, 'can_manage': true},
          };
        } else if (p == '/api/v1/pool/summary') {
          reply = {'review': 1, 'recent': 1, 'wanted': 0, 'issues': 0};
        } else if (p == '/api/v1/pool/items/15/decide') {
          final edit = jsonDecode(utf8.decode(req.bodyBytes));
          choices.add(edit['decision'] as String);
          expect(edit['revision'], choices.length == 1 ? 'e' * 64 : 'f' * 64);
          status = mode == 'stale' ? 409 : 200;
          reply =
              status == 409
                  ? {'detail': '选择已改变'}
                  : {'ok': true, 'revision': 'f' * 64};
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
                home: const DiscoverPage(standaloneSelection: true),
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
      expect(requests, isEmpty);
      if (mode == 'early') {
        expect(find.textContaining('已有原交付记录'), findsWidgets);
        expect(find.text('保存链接'), findsNothing);
        expect(find.text('下载'), findsNothing);
        expect(find.text('跳过'), findsNothing);
      } else if (mode == 'no-photo') {
        expect(find.textContaining('8.1'), findsNothing);
        await tap(find.text('稍后决定').last);
        expect(choices, ['defer']);
      } else if (mode == 'stale') {
        await tap(find.text('跳过').last);
        expect(choices, ['tombstone']);
        expect(find.text('撤销'), findsNothing);
      } else {
        await tap(find.text('大海与小镇').last);
        expect(find.textContaining('本地资料'), findsWidgets);
        expect(find.textContaining('关注的系列'), findsWidgets);
        expect(find.textContaining('2026-12-05'), findsWidgets);
        expect(requests, isEmpty);
        final sheet = find.byType(DraggableScrollableSheet);
        final want = find.descendant(of: sheet, matching: find.text('想看'));
        await tester.dragUntilVisible(want, sheet, const Offset(0, -220));
        await tester.pumpAndSettle();
        await tap(want);
        expect(choices, ['want']);
        await tap(find.text('撤销').last);
        expect(choices, ['want', 'revert']);
      }
      expect(
        requests.every((p) => p == '/api/v1/pool/items/15/decide'),
        isTrue,
      );
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
      await tester.pumpAndSettle();
      c.close();
    });
  }
}
