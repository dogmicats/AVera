import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/server_update_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final mode in [
    'viewer',
    'scheduled',
    'lost',
    'disabled',
    'rollback',
    'old',
  ]) {
    testWidgets('server update card · $mode', (tester) async {
      final posts = <Map<String, dynamic>>[];
      int requests = 0;
      final c = MockClient((req) async {
        expect(req.url.path, '/api/v1/update/server');
        requests++;
        if (mode == 'old') return http.Response('not found', 404);
        if (req.method == 'POST') {
          posts.add(
            jsonDecode(utf8.decode(req.bodyBytes)) as Map<String, dynamic>,
          );
          if (mode == 'lost') return http.Response('no reply', 503);
        }
        final pending = posts.isNotEmpty && posts.last['action'] != 'cancel';
        final state = {
          'paired': mode != 'disabled',
          'instance': 'fixture',
          'current': 'A',
          'message': '已有单独备份入口',
          'zone': 'Asia/Shanghai',
          'night': '01:00 – 05:00',
          'server_name': '客厅',
          'available': {'version': 'B', 'notes': '新增功能', 'target': 'b' * 64},
          'rollback':
              mode == 'rollback'
                  ? {'version': 'Z', 'notes': '兼容', 'target': 'c' * 64}
                  : null,
          'job':
              pending
                  ? {
                    'id': 'a' * 32,
                    'target': posts.last['target'],
                    'revision': 5,
                    'version': 'B',
                    'state': 'waiting',
                    'scheduled': true,
                    'busy': {'transfer': 1},
                    'start_at': '明天 01:00',
                    'stop_at': '明天 05:00',
                    'message': '等传输结束后继续',
                    'can_cancel': true,
                    'can_reschedule': true,
                    'backup_verified': false,
                  }
                  : null,
        };
        return http.Response.bytes(
          utf8.encode(jsonEncode(state)),
          200,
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
                home: Scaffold(
                  body: SingleChildScrollView(
                    padding: const EdgeInsets.all(16),
                    child: ServerUpdateCard(),
                  ),
                ),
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
      if (mode == 'viewer') {
        expect(find.text('服务器更新'), findsNothing);
        expect(requests, 0);
        return;
      }
      await tap(find.text('服务器更新'));
      if (mode == 'disabled' || mode == 'old') {
        expect(find.text('立即升级'), findsNothing);
        expect(posts, isEmpty);
      } else if (mode == 'rollback') {
        await tap(find.text('回退到此版本'));
        expect(posts, isEmpty);
        await tap(find.text('确认回退'));
        expect(posts.single['target'], 'c' * 64);
      } else {
        await tap(find.text('今晚空闲时升级'));
        expect(posts.single, {
          'action': 'schedule',
          'instance': 'fixture',
          'target': 'b' * 64,
          'revision': 0,
          'job_id': '',
        });
        await tester.pump(const Duration(seconds: 6));
        await tester.pumpAndSettle();
        expect(posts.length, 1);
        expect(find.text('等传输结束后继续'), findsOneWidget);
        await tap(find.text('取消任务'));
        expect(posts.last['job_id'], 'a' * 32);
        expect(posts.last['revision'], 5);
        expect(posts.length, 2);
      }
      await tester.pumpWidget(const SizedBox.shrink());
      final n = requests;
      await tester.pump(const Duration(seconds: 10));
      expect(requests, n);
    });
  }
}
