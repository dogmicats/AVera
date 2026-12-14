import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/experience_focus.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/detail_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final scenario in [
    'from-wall',
    'unknown',
    'stale',
    'delayed',
    'unavailable',
  ]) {
    testWidgets('Scene selection waits for an explicit cut: $scenario', (
      tester,
    ) async {
      final lookup = Completer<void>();
      final requests = <String>[];
      final client = MockClient((req) async {
        final path = req.url.path;
        requests.add('${req.method} $path');
        Map<String, dynamic> data = {};
        if (path == '/api/v1/catalog/items/DEMO-001') {
          data = {
            'id': 12,
            'canonical_key': 'DEMO-001',
            'number': 'DEMO-001',
            'title': '测试⸱两版',
            'sources': [
              {
                'id': 1,
                'name': 'same.mp4',
                'duration_sec': 64,
                'library_name': '短版',
                'is_online': true,
              },
              {
                'id': 2,
                'name': 'same.mp4',
                'duration_sec': 88,
                'library_name': '加长版',
                'is_online': true,
              },
            ],
            'history': {
              'resume_file_key': 'f1',
              'resume_status': 'matched',
              'position': 45,
              'duration': 64,
              'resume_versions': [
                {'file_key': 'f1', 'position': 45, 'duration': 64},
              ],
            },
          };
        } else if (path == '/api/v1/stream-choice/DEMO-001') {
          data = {'file_key': 'f1'};
        } else if (path == '/api/v1/memories/12/chapter-target') {
          if (scenario == 'delayed') await lookup.future;
          if (scenario == 'unavailable')
            return http.Response('temporarily unavailable', 503);
          data = {'file_key': scenario == 'stale' ? 'f1' : ''};
        } else if (path.endsWith('/similar') || path.endsWith('/tags')) {
          data = {'items': []};
        }
        return http.Response.bytes(
          utf8.encode(jsonEncode(data)),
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
      tester.view.physicalSize = const Size(390, 844);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final nav = GlobalKey<NavigatorState>();
      await tester.pumpWidget(
        AveraAppScope(
          state: app,
          child: AveraThemeScope(
            controller: theme,
            child: MaterialApp(
              theme: theme.buildThemeData(),
              navigatorKey: nav,
              home: DetailPage(
                canonicalKey: 'DEMO-001',
                autoPlayOnEnter: true,
                initialStartSec: 18.8,
                chooseSceneVersion: scenario == 'from-wall',
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(
        requests.where((r) => r.endsWith('/chapter-target')).length,
        scenario == 'from-wall' ? 0 : 1,
      );
      if (scenario == 'delayed') {
        nav.currentState!.push(
          MaterialPageRoute<void>(
            builder: (_) => const Scaffold(body: Text('已离开详情')),
          ),
        );
        await tester.pumpAndSettle();
        lookup.complete();
        await tester.pumpAndSettle();
        expect(find.text('已离开详情'), findsOneWidget);
        expect(find.textContaining('原版本未确定'), findsNothing);
        nav.currentState!.pop();
        await tester.pumpAndSettle();
      } else {
        expect(find.textContaining('原版本未确定'), findsOneWidget);
        expect(find.textContaining('00:18'), findsOneWidget);
        expect(find.textContaining('共 2 个文件'), findsOneWidget);
        expect(find.text('same.mp4'), findsNWidgets(2));
        expect(find.textContaining('短版 · 01:04'), findsOneWidget);
        expect(find.textContaining('加长版 · 01:28'), findsOneWidget);
        nav.currentState!.pop();
        await tester.pumpAndSettle();
      }
      expect(find.textContaining('仅这次使用'), findsNothing);
      expect(requests.where((r) => r.startsWith('PUT ')), isEmpty);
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
