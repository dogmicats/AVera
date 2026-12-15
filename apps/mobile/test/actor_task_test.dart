import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/experience_focus.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/actors_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/still_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final scenario in ['late', 'retry', 'visibility']) {
    testWidgets('Background portrait controls · $scenario', (tester) async {
      final changes = <String>[];
      final hosts = <String>{};
      final taskReads = <String>{};
      final updates = <String>[];
      final waiter = Completer<void>();
      var reads = 0;
      var state = 'idle';
      var failRead = false;
      var hold = false;
      var refreshed = 0;
      final client = MockClient((req) async {
        hosts.add(req.url.host);
        final path = req.url.path;
        const job = '/api/user/actors/4/live-portrait';
        Object data = {};
        if (path == job || path == '$job/task') {
          if (req.method == 'POST') {
            final body = jsonDecode(utf8.decode(req.bodyBytes));
            if (path == job) {
              expect(body, {'background': true, 'regenerate': false});
              changes.add('start');
              state = 'pending';
            } else {
              final action = body['action'] as String;
              changes.add(action);
              state =
                  const {
                    'pause': 'paused',
                    'resume': 'running',
                    'stop': 'stopped',
                  }[action]!;
            }
          } else {
            taskReads.add('${req.method} $path');
            reads++;
            if (failRead) return http.Response('unavailable', 503);
          }
          data = {
            'ok': true,
            'state': state,
            'actor_id': 4,
            'updated': 10.5 + reads,
            'message': state == 'idle' ? '' : '云层 · $state',
            'checked': 5,
            'frames': 21,
            'auto': false,
          };
          if (hold && req.method == 'GET') await waiter.future;
        } else if (path == '/api/v1/actors/4') {
          refreshed++;
          data = {
            'can_generate_live_portrait': true,
            if (state == 'ready') 'live_portrait': '/clip/saved',
            if (state == 'ready') 'avatar': '/still/revision',
          };
        } else if (path == '/api/v1/actors/5') {
          data = {'can_generate_live_portrait': false};
        }
        return http.Response.bytes(
          utf8.encode(jsonEncode(data)),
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
      tester.view.physicalSize = const Size(320, 820);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      Future<void> open(int id) async {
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
                        textScaler: const TextScaler.linear(1.6),
                      ),
                      child: child!,
                    ),
                home: ActorDetailPage(
                  actorId: id,
                  onPortraitChanged: updates.add,
                  actorName: id == 4 ? '山海' : '云朵',
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      Future<void> tap(String label) async {
        final item = find.text(label);
        await tester.ensureVisible(item);
        await tester.pumpAndSettle();
        await tester.tap(item);
        await tester.pumpAndSettle();
      }

      await open(4);
      expect(changes, isEmpty);
      expect(reads, 1);
      await tap('动态肖像');
      await tap('使用本地作品生成动态肖像');
      expect(changes, ['start']);
      expect(find.text('云层 · pending'), findsOneWidget);
      const interval = Duration(seconds: 4);
      if (scenario == 'late') {
        state = 'running';
        hold = true;
        await tester.pump(interval);
        expect(reads, 2);
        await tester.pump(interval * 2);
        expect(reads, 2);
        await tap('暂停');
        expect(find.text('云层 · paused'), findsOneWidget);
        waiter.complete();
        await tester.pumpAndSettle();
        await tester.pump(interval * 2);
        expect(find.text('云层 · paused'), findsOneWidget);
        expect(reads, 2);
        expect(changes, ['start', 'pause']);
        await tap('继续');
        await tap('停止');
        expect(changes, ['start', 'pause', 'resume', 'stop']);
        await tester.pump(interval * 2);
        expect(reads, 2);
        expect(find.text('云层 · stopped'), findsOneWidget);
      } else if (scenario == 'retry') {
        failRead = true;
        await tester.pump(interval);
        await tester.pumpAndSettle();
        expect(find.text('重新查询'), findsOneWidget);
        expect(find.text('云层 · pending'), findsOneWidget);
        final stoppedReading = reads;
        await tester.pump(interval * 2);
        expect(reads, stoppedReading);
        failRead = false;
        state = 'running';
        await tap('重新查询');
        expect(find.text('云层 · running'), findsOneWidget);
        state = 'ready';
        await tester.pump(interval);
        await tester.pumpAndSettle();
        expect(refreshed, 2);
        expect(updates, ['/still/revision']);
        expect(
          tester
              .widget<StillMotionImage>(find.byType(StillMotionImage))
              .liveUrl,
          isEmpty,
        );
        final saved = reads;
        await tester.pump(interval * 2);
        expect(reads, saved);
        expect(changes, ['start']);
      } else {
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
        await tester.pump(interval * 2);
        expect(reads, 1);
        state = 'running';
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        );
        await tester.pump(Duration.zero);
        await tester.pumpAndSettle();
        expect(reads, 2);
        expect(find.text('云层 · running'), findsOneWidget);
        await open(5);
        await tester.pump(interval * 2);
        expect(reads, 2);
        expect(find.textContaining('云层'), findsNothing);
        expect(changes, ['start']);
      }
      expect(hosts, {'fixture.invalid'});
      expect(taskReads, {'GET /api/user/actors/4/live-portrait/task'});
      await tester.pumpWidget(const SizedBox.shrink());
      ExperienceFocusCoordinator.instance.syncSession(
        api: api,
        loggedIn: false,
      );
    });
  }
}
