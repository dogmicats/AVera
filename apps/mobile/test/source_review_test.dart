import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/pages/source_review.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final mode in ['keep', 'missing', 'denied']) {
    testWidgets('Check one file without accessing storage · $mode', (t) async {
      const path = '/api/v1/source-review';
      String state = mode == 'missing' ? 'missing' : 'pending';
      final actions = <String>[];
      final client = MockClient((req) async {
        if (req.method == 'POST') {
          expect(req.url.path, '$path/120');
          final b = jsonDecode(req.body);
          expect(b.keys.toSet(), {'stamp', 'action'});
          expect(b['stamp'], 'revision');
          actions.add(b['action']);
          state = switch (actions.last) {
            'keep' => 'kept',
            'ignore' => 'ignored',
            _ => mode == 'missing' ? 'missing' : 'pending',
          };
          return http.Response('{"ok":true}', 200);
        }
        expect(req.url.path, path);
        final group = req.url.queryParameters['group'];
        final payload = {
          'counts': {state: 1},
          'can_manage': true,
          'total': state == group ? 1 : 0,
          'offset': 0,
          'items': [
            if (state == group)
              {
                'item_id': 15,
                'source_id': 120,
                'stamp': 'revision',
                'state': state,
                'title': '海边城镇',
                'number': 'SR-015',
                'filename': 'xx-video.mp4',
                'size_bytes': 10485760,
                'duration': 28,
                'library': '试看片库',
                'reason': mode == 'missing' ? '原位置找不到' : '多个目录有相同字节数的文件。',
                'missing': mode == 'missing',
                'online': mode != 'missing',
                'where': '本地',
              },
          ],
        };
        return http.Response.bytes(
          utf8.encode(jsonEncode(payload)),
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
            ..lanUrl = 'https://demo.invalid'
            ..activeBase = 'https://demo.invalid'
            ..token = 'test';
      final theme = AveraThemeController(initialKey: 'rose');
      final app =
          AveraAppState(storage: storage, api: api, theme: theme)
            ..initialized = true
            ..connected = true
            ..role = mode == 'denied' ? 'viewer' : 'admin'
            ..username = 'demo';
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(320, 790);
      addTearDown(t.view.resetDevicePixelRatio);
      addTearDown(t.view.resetPhysicalSize);
      await t.pumpWidget(
        AveraAppScope(
          state: app,
          child: AveraThemeScope(
            controller: theme,
            child: MaterialApp(
              theme: theme.buildThemeData(),
              builder:
                  (ctx, child) => MediaQuery(
                    data: MediaQuery.of(
                      ctx,
                    ).copyWith(textScaler: const TextScaler.linear(1.5)),
                    child: child!,
                  ),
              home: const MySourceReviewPage(),
            ),
          ),
        ),
      );
      await t.pumpAndSettle();
      final file = find.textContaining('xx-video');
      if (mode == 'denied') {
        expect(file, findsNothing);
        expect(find.text('保留'), findsNothing);
      } else {
        Future<void> press(String label) async {
          final target = find.text(label);
          await t.ensureVisible(target);
          await t.pumpAndSettle();
          await t.tap(target);
          await t.pumpAndSettle();
        }

        if (mode == 'missing') await press('原位置找不到 1');
        expect(file, findsOneWidget);
        await press(mode == 'missing' ? '忽略提醒' : '保留');
        expect(file, findsNothing);
        expect(actions, [mode == 'missing' ? 'ignore' : 'keep']);
        await press(mode == 'missing' ? '已忽略 1' : '已保留 1');
        expect(file, findsOneWidget);
        await press('恢复核对');
        expect(file, findsNothing);
        expect(actions.last, 'reset');
        await press(mode == 'missing' ? '原位置找不到 1' : '待核对 1');
        expect(file, findsOneWidget);
        app.role = 'viewer';
        app.notifyListeners();
        await t.pumpAndSettle();
        expect(file, findsNothing);
        expect(actions.length, 2);
      }
      expect(t.takeException(), isNull);
      await t.pumpWidget(const SizedBox.shrink());
    });
  }
}
