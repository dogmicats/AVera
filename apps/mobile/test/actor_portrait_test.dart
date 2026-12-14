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
  for (final exit in ['actor', 'logout']) {
    testWidgets('Portrait is opt-in and cannot cross $exit', (tester) async {
      final requests = <bool>[];
      final updates = <String>[];
      final first = Completer<void>();
      final last = Completer<void>();
      var refreshed = 0;
      var generated = false;
      final client = MockClient((req) async {
        expect(req.url.host, 'fixture.invalid');
        final path = req.url.path;
        Object content = {};
        if (path == '/api/user/actors/4/live-portrait') {
          expect(req.method, 'POST');
          requests.add(
            jsonDecode(utf8.decode(req.bodyBytes))['regenerate'] as bool,
          );
          if (requests.length == 1) {
            await first.future;
            content = {'ok': false, 'error': '这次暂时没选到合适的肖像'};
          } else {
            if (requests.length == 3) await last.future;
            generated = true;
            content = {
              'ok': true,
              'live_portrait': '/clip/${requests.length}',
              if (requests.length == 3) 'avatar': '/still/stale',
            };
          }
        } else if (path == '/api/v1/actors/4') {
          refreshed++;
          content = {
            'can_generate_live_portrait': true,
            if (generated) 'live_portrait': '/clip/2',
            if (generated) 'avatar': '/still/2',
          };
        } else if (path == '/api/v1/actors/5') {
          content = {'can_generate_live_portrait': false};
        } else if (path == '/api/v1/auth/logout') {
          content = {'ok': true};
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
      expect(find.text('山'), findsOneWidget);
      expect(requests, isEmpty);
      await tap('动态肖像');
      await tap('使用本地作品生成动态肖像');
      expect(requests, [false]);
      await tap('生成中…');
      expect(requests, [false]);
      first.complete();
      await tester.pumpAndSettle();
      expect(find.text('这次暂时没选到合适的肖像'), findsOneWidget);
      await tap('动态肖像');
      await tap('使用本地作品生成动态肖像');
      expect(requests, [false, false]);
      expect(refreshed, 2);
      expect(updates, ['/still/2']);
      expect(
        tester.widget<StillMotionImage>(find.byType(StillMotionImage)).liveUrl,
        isEmpty,
      );
      await tap('动态肖像');
      expect(find.text('显示动态'), findsOneWidget);
      await tap('使用本地作品换一帧');
      expect(requests, [false, false, true]);
      if (exit == 'actor') {
        await open(5);
        expect(find.text('云'), findsOneWidget);
      } else {
        final signOut = app.logout();
        await tester.pumpAndSettle();
        await signOut;
      }
      last.complete();
      await tester.pumpAndSettle();
      expect(refreshed, 2);
      expect(updates, ['/still/2']);
      expect(find.text('动态肖像'), findsNothing);
      expect(find.text('生成中…'), findsNothing);
      expect(find.textContaining('已换一帧'), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
      ExperienceFocusCoordinator.instance.syncSession(
        api: api,
        loggedIn: false,
      );
    });
  }
}
