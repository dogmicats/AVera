import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/plot_wall.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets('plot wall keeps one card, horizontal artwork only and exact scene', (tester) async {
    final paths = <String>[];
    final client = MockClient((req) async {
      paths.add(req.url.path);
      final data = req.url.path.endsWith('/plot-tags')
          ? {
              'items': [
                {
                  'id': 77,
                  'tag': '久别重逢',
                  'film_count': 1,
                  'scene_count': 1,
                  'hook_quote': '此处是一句很长很长的台词',
                  'poster': '/portrait.jpg',
                },
                {'id': 79, 'tag': '未收录', 'count': 0},
              ]
            }
          : {
              'tag': {'name': '久别重逢'},
              'scenes': [
                {
                  'chapter_idx': 1,
                  'chapter_title': '第一幕',
                  'start_ms': 16000,
                  'quote_text': '我们好像在这里见过。',
                  'metadata_id': 21,
                  'canonical_key': 'DEMO-21',
                  'number': 'DEMO-21',
                  'title': '八月晴天',
                  'poster': '/portrait.jpg',
                }
              ],
              'items': [
                {'id': 21, 'canonical_key': 'DEMO-21', 'title': '八月晴天'}
              ],
            };
      return http.Response.bytes(utf8.encode(jsonEncode(data)), 200,
          headers: {'content-type': 'application/json'});
    });
    SharedPreferences.setMockInitialValues({});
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
      ..username = 'fixture';
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    for (final width in [320, 390, 840]) {
      for (final scale in [1.0, 1.8]) {
        tester.view.physicalSize = Size(width.toDouble(), 970);
        await tester.pumpWidget(AveraAppScope(
          state: app,
          child: AveraThemeScope(
            controller: theme,
            child: MaterialApp(
              theme: theme.buildThemeData(),
              home: MediaQuery(
                data: MediaQueryData(size: tester.view.physicalSize, textScaler: TextScaler.linear(scale)),
                child: const Scaffold(body: PlotWall()),
              ),
            ),
          ),
        ));
        await tester.pumpAndSettle();
        expect(find.textContaining('久别重逢'), findsOneWidget);
        expect(find.textContaining('未收录'), findsNothing);
        expect(find.byType(Image), findsNothing);
        await tester.tap(find.textContaining('久别重逢'));
        await tester.pumpAndSettle();
        expect(find.textContaining('00:16'), findsOneWidget);
        expect(find.textContaining('第一幕'), findsWidgets);
        expect(find.byType(Image), findsNothing);
        expect(paths.last, '/api/user/plot-tags/77/media');
        await tester.tap(find.textContaining('关联影片'));
        await tester.pumpAndSettle();
        expect(find.text('八月晴天'), findsOneWidget);
        await tester.tap(find.text('返回'));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
      }
    }
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });
}
