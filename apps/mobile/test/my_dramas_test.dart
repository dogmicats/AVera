import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/pages/my_dramas.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final mode in ['resume', 'new', 'empty', 'failed']) {
    testWidgets('Local series playback and new arrivals · $mode', (t) async {
      const hubEndpoint = '/api/v1/short-dramas/hub';
      const endpoint = '/api/v1/short-dramas/library';
      final calls = <String>[];
      var own = true, following = mode == 'new', unread = mode == 'new';
      var failed = mode == 'failed';
      Map<String, dynamic> version(int n) => {
        'canonical_key': 'FILM-$n',
        'file_key': 'f$n',
        'item_id': n,
        'source_id': n,
        'duration': 150,
        'position': n == 1 ? 75 : 0,
        'online': true,
        'label': '版本 $n',
        'episode_label': '第 1 集',
        'where': '本地',
      };
      final client = MockClient((request) async {
        calls.add(request.url.path);
        if (failed) {
          if (request.url.path == endpoint) {
            failed = false;
          }
          return http.Response('{}', 403);
        }
        if (request.url.path == '$endpoint/follow') {
          final b = jsonDecode(request.body);
          expect(b, {'key': 'series', 'enabled': !following});
          following = !following;
        } else if (request.url.path == '$endpoint/seen') {
          expect(jsonDecode(request.body), {
            'key': 'series',
            'revision': 'batch',
          });
          unread = false;
        } else if (request.url.path == hubEndpoint) {
          return http.Response.bytes(
            utf8.encode(jsonEncode({'ok': true})),
            200,
            headers: {'content-type': 'application/json'},
          );
        } else {
          expect(request.url.path, endpoint);
        }
        final obj = {
          'items': [
            if (own && mode != 'empty')
              {
                'key': 'series',
                'revision': 'batch',
                'title': '春日阳光',
                'following': following,
                'unread': unread ? 1 : 0,
                'available': 2,
                'total': 2,
                'missing': '片库缺第 2 集',
                'resume': version(1),
                'episodes': [
                  {
                    'season': 0,
                    'number': 1,
                    'label': '第 1 集',
                    'versions': [version(1), version(2)],
                  },
                  {
                    'season': 0,
                    'number': 2,
                    'label': '第 2 集',
                    'missing': true,
                    'versions': [],
                  },
                  {
                    'season': 0,
                    'number': 3,
                    'label': '第 3 集',
                    'versions': [version(3)],
                  },
                ],
              },
          ],
        };
        return http.Response.bytes(
          utf8.encode(jsonEncode(obj)),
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
            ..role = 'admin'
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
              home: const MyDramasPage(),
            ),
          ),
        ),
      );
      await t.pumpAndSettle();
      if (mode == 'empty') {
        expect(find.text('暂无本地短剧'), findsOneWidget);
        expect(calls, [hubEndpoint, endpoint]);
      } else {
        if (mode == 'failed') {
          expect(find.text('春日阳光'), findsNothing);
          await t.tap(find.byTooltip('刷新'));
          await t.pumpAndSettle();
        }
        expect(find.text('春日阳光'), findsOneWidget);
        expect(find.textContaining('继续看 第 1 集'), findsOneWidget);
        final button = find.text(mode == 'new' ? '清除新集提醒' : '设为在看');
        await t.ensureVisible(button);
        await t.tap(button);
        await t.pumpAndSettle();
        expect(
          calls.last,
          mode == 'new' ? '$endpoint/seen' : '$endpoint/follow',
        );
        expect(find.text('清除新集提醒'), findsNothing);
        await t.pump(const Duration(seconds: 5));
        await t.pumpAndSettle();
        await t.ensureVisible(find.text('选集'));
        await t.tap(find.text('选集'));
        await t.pumpAndSettle();
        expect(find.textContaining('第 2 集 · 缺'), findsOneWidget);
        final choices = find.text('第 1 集 · 2版');
        await t.ensureVisible(choices);
        await t.tap(choices);
        await t.pumpAndSettle();
        expect(find.textContaining('请选择这一集要播放的版本'), findsOneWidget);
        await t.tap(find.byTooltip('关闭'));
        await t.pumpAndSettle();
        own = false;
        api.token = 'test2';
        app.username = 'other';
        app.notifyListeners();
        await t.pumpAndSettle();
        expect(find.text('春日阳光'), findsNothing);
        expect(find.text('暂无本地短剧'), findsOneWidget);
      }
      expect(t.takeException(), isNull);
      await t.pumpWidget(const SizedBox.shrink());
    });
  }
}
