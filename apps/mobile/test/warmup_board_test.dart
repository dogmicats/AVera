import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/media_warmup.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final mode in [
    'control',
    'offline',
    'identity',
    'viewer',
    'retry',
    'wrong',
    'malformed',
    'full',
    'badId',
  ]) {
    testWidgets('Media warmup settings · $mode', (tester) async {
      const endpoint = '/api/user/warmup';
      const actorTask = '/api/user/actors/7/live-portrait/task';
      const person = '海边白杨树与十月小船';
      final paths = <String>[];
      final posts = <Map<String, dynamic>>[];
      final coverResponse = Completer<void>();
      var paused = false;
      final isMiss = const {
        'retry',
        'wrong',
        'malformed',
        'full',
        'badId',
      }.contains(mode);
      var state = isMiss ? 'miss' : 'paused';
      var error = false;
      var hold = false;
      var otherUser = false;
      final c = MockClient((req) async {
        final path = req.url.path;
        paths.add(path);
        if (error) return http.Response('no service', 503);
        final previousUser = !otherUser;
        final job = <String, dynamic>{
          'state': state,
          'actor_id': mode == 'badId' ? 7.2 : 7,
          'checked': 1,
          'frames': 2,
          'auto': false,
          'message': '已处理一部作品 · $state',
          'updated': 12000,
        };
        if (req.method == 'POST') {
          final data =
              jsonDecode(utf8.decode(req.bodyBytes)) as Map<String, dynamic>;
          posts.add(data);
          if (path == endpoint) {
            if (data['lane'] == 'covers') paused = data['paused'] as bool;
          } else if (path == '/api/user/actors/7/live-portrait') {
            if (mode == 'retry') {
              await coverResponse.future;
              state = 'pending';
            }
            return http.Response.bytes(
              utf8.encode(
                jsonEncode({
                  'ok': true,
                  'state': mode == 'full' ? 'full' : 'pending',
                  if (mode != 'malformed') 'actor_id': mode == 'wrong' ? 8 : 7,
                  'message': '已接受新任务',
                }),
              ),
              200,
              headers: {'content-type': 'application/json'},
            );
          } else if (path == actorTask) {
            state =
                const {
                  'pause': 'paused',
                  'resume': 'running',
                  'stop': 'stopped',
                }[data['action']]!;
            return http.Response.bytes(
              utf8.encode(
                jsonEncode({
                  ...job,
                  'state': state,
                  'message': '已处理一部作品 · $state',
                  'ok': true,
                }),
              ),
              200,
              headers: {'content-type': 'application/json'},
            );
          }
        }
        if (hold) await coverResponse.future;
        final lanes = {
          'covers': {'paused': paused, 'done': 3, 'failed': true},
          'portraits': {'paused': false},
          'photos': {'paused': false, 'done': 1, 'total': 4},
          'creators': {'paused': false, 'pending': 0},
          'vision': {
            'paused': false,
            'running': false,
            'automatic': false,
            'done': 0,
            'total': 0,
          },
        };
        return http.Response.bytes(
          utf8.encode(
            jsonEncode({
              'ok': true,
              'scheduled': true,
              'lanes': lanes,
              'jobs': [
                if (previousUser) {...job, 'name': person},
              ],
            }),
          ),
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
                    child: MediaWarmupCard(),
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
      expect(paths, isEmpty);
      if (mode == 'viewer') {
        expect(find.text('预热管理'), findsNothing);
        return;
      }
      await tap(find.text('预热管理'));
      expect(paths, [endpoint]);
      for (final name in ['动态封面', '演员动态肖像', '演员写真', '创作者图片', '剧照找图', person]) {
        expect(find.text(name), findsOneWidget);
      }
      expect(find.textContaining('空闲 · 自动预热已开启'), findsOneWidget);
      expect(find.textContaining('本轮有失败'), findsOneWidget);
      if (isMiss) {
        final retry = find.widgetWithText(TextButton, '再找一批');
        expect(find.widgetWithText(TextButton, '停止'), findsNothing);
        if (mode == 'badId') {
          expect(retry, findsNothing);
          expect(posts, isEmpty);
        } else {
          expect(retry, findsOneWidget);
          await tester.ensureVisible(retry);
          await tester.pumpAndSettle();
          await tester.tap(retry);
          if (mode == 'retry') {
            await tester.tap(retry);
            await tester.pump(const Duration(milliseconds: 30));
            expect(posts, hasLength(1));
            coverResponse.complete();
          }
          await tester.pumpAndSettle();
          expect(posts, [
            {'background': true, 'regenerate': false},
          ]);
          expect(paths[1], '/api/user/actors/7/live-portrait');
          if (mode == 'retry') {
            expect(retry, findsNothing);
            expect(find.widgetWithText(TextButton, '停止'), findsOneWidget);
            state = 'miss';
            await tap(find.widgetWithText(TextButton, '刷新进度'));
            expect(retry, findsOneWidget);
            expect(find.widgetWithText(TextButton, '停止'), findsNothing);
            expect(posts, hasLength(1));
            expect(paths.last, endpoint);
          } else {
            expect(retry, findsOneWidget);
            expect(find.widgetWithText(TextButton, '停止'), findsNothing);
            expect(find.textContaining('已接受新任务'), findsNothing);
            expect(
              find.textContaining(mode == 'full' ? '队列已满' : '无法确认'),
              findsOneWidget,
            );
            expect(paths, hasLength(2));
          }
        }
      } else if (mode == 'control') {
        await tap(find.widgetWithText(TextButton, '暂停').first);
        expect(paused, isTrue);
        await tap(find.widgetWithText(TextButton, '恢复').first);
        expect(paused, isFalse);
        await tap(find.widgetWithText(TextButton, '继续'));
        expect(state, 'running');
        await tap(find.widgetWithText(TextButton, '停止'));
        expect(state, 'stopped');
        expect(posts, [
          {'lane': 'covers', 'paused': true},
          {'lane': 'covers', 'paused': false},
          {'action': 'resume'},
          {'action': 'stop'},
        ]);
        expect(paths.toSet(), {endpoint, actorTask});
      } else if (mode == 'offline') {
        error = true;
        await tap(find.text('刷新'));
        expect(find.textContaining('暂时无法连接服务器'), findsOneWidget);
        expect(find.text(person), findsOneWidget);
        await tester.pump(const Duration(seconds: 10));
        expect(paths, [endpoint, endpoint]);
        error = false;
        await tap(find.text('刷新'));
        expect(find.textContaining('暂时无法连接服务器'), findsNothing);
        expect(posts, isEmpty);
      } else {
        hold = true;
        final refresh = find.text('刷新');
        await tester.ensureVisible(refresh);
        await tester.pumpAndSettle();
        await tester.tap(refresh);
        await tester.pump(const Duration(milliseconds: 50));
        expect(paths, [endpoint, endpoint]);
        api.token = 'test-other';
        otherUser = true;
        await open();
        coverResponse.complete();
        await tester.pumpAndSettle();
        expect(find.text(person), findsNothing);
        hold = false;
        await tap(find.text('预热管理'));
        expect(find.text(person), findsNothing);
        expect(paths, [endpoint, endpoint, endpoint]);
        expect(posts, isEmpty);
      }
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }
}
