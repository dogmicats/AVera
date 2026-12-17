import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/download_center.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  const path = '/api/v1/downloads';
  for (final scenario in [
    'batch',
    'single',
    'recover',
    'partial',
    'cancel',
    'offline',
    'invalid',
    'switch',
    'disabled',
    'readonly',
  ]) {
    testWidgets('change cloud destination · $scenario', (tester) async {
      final recovery = scenario == 'recover';
      final tasks = List.generate(
        4,
        (i) => <String, dynamic>{
          'task_id': 'task-$i',
          'title': '列车 $i',
          'state': recovery ? 'needs_review' : 'waiting_quota',
          'provider': 'west',
          'revision': 3,
          'can_retarget': !recovery,
          'can_recover': recovery,
          'actions': recovery ? ['check'] : ['pause', 'cancel'],
        },
      );
      final commands = <String>[];
      http.Response ok(Map<String, dynamic> body) =>
          http.Response(jsonEncode(body), 200, headers: {'content-type': 'application/json; charset=utf-8'});
      final c = MockClient((req) async {
        if (req.method == 'GET' && req.url.path == path) {
          return ok({
            'dispatch_enabled': true,
            'can_download': scenario != 'readonly',
            'retarget': scenario != 'disabled',
            'counts': {'active': 4},
            'items': tasks,
            'total': 4,
            'providers': [
              {'id': 'east', 'name': '东站', 'state': 'ready', 'quota_left': 8},
              {'id': 'west', 'name': '西站', 'state': 'waiting_quota', 'quota_left': 0},
            ],
          });
        }
        final payload = jsonDecode(req.body) as Map;
        commands.add(req.url.path);
        if (req.url.path == '$path/providers/east/folders') {
          expect(payload['parent_id'], '0');
          return ok({
            'items': [
              {'id': '9', 'name': '资料室'},
            ],
          });
        }
        expect(payload['provider'], 'east');
        expect(payload['folder_id'], '9');
        final all = payload['items'] as List;
        expect(all.map((t) => t['task_id']).toSet(), hasLength(all.length));
        expect(all.every((t) => t['revision'] == 3), isTrue);
        if (req.url.path == '$path/retarget/preview') {
          expect(payload.containsKey('confirm'), isFalse);
          expect(all, hasLength(recovery || scenario == 'single' ? 1 : 4));
          expect(payload['recover'] == true, recovery);
          expect(payload.containsKey('failure_confirmed'), isFalse);
          return ok({
            'recovery': recovery,
            'service': '东站',
            'folder': '资料室',
            'state': 'ready',
            'eligible': scenario == 'partial' ? 3 : all.length,
            'items': [
              for (var i = 0; i < all.length; i++)
                {
                  ...all[i] as Map,
                  'title': '列车 $i',
                  'provider': 'west',
                  'service': '西站',
                  'folder': '原目录',
                  'state': 'waiting_quota',
                  'protocol': 'ed2k',
                  'paused': i == 0,
                  'eligible': scenario != 'partial' || i != 0,
                  if (scenario == 'partial' && i == 0) 'reason': '请先核对原任务',
                  'proof': 'preview-$i',
                  if (scenario == 'invalid') 'revision': 4,
                },
            ],
          });
        }
        expect(req.url.path, '$path/retarget/confirm');
        expect(payload['confirm'], isTrue);
        expect(payload['recover'] == true, recovery);
        expect(payload['failure_confirmed'] == true, recovery);
        if (scenario == 'offline') throw http.ClientException('network unavailable');
        if (scenario == 'partial') expect(all, hasLength(3));
        final result = <Map>[];
        for (final request in all) {
          final task = tasks.singleWhere((t) => request['task_id'] == t['task_id']);
          expect(request['proof'], 'preview-${tasks.indexOf(task)}');
          final changed = scenario != 'partial' || task != tasks[1];
          if (changed) task.addAll({'provider': 'east', 'revision': 4, 'state': 'queued'});
          result.add({'task_id': task['task_id'], 'changed': changed, if (!changed) 'reason': '原目录刚刚失效'});
        }
        return ok({'changed': result.where((r) => r['changed'] == true).length, 'items': result});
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
                      data: MediaQuery.of(
                        context,
                      ).copyWith(disableAnimations: true, textScaler: const TextScaler.linear(1.5)),
                      child: child!,
                    ),
                home: const DownloadCenterPage(),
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
      final select = find.text('多选更换网盘或目录');
      final start = find.text(recovery ? '修改任务' : '更换网盘或目录');
      if (scenario == 'disabled' || scenario == 'readonly') {
        expect(select, findsNothing);
        expect(start, findsNothing);
        expect(commands, isEmpty);
        return;
      }
      if (!recovery && scenario != 'single') {
        await tap(select);
        await tap(find.text('全选本页可改 (4)'));
      }
      await tap(start.first);
      await tap(find.text('东站').last);
      await tap(find.text('浏览网盘文件夹'));
      await tap(find.text('资料室').first);
      await tap(find.text('选定此文件夹'));
      await tap(find.text('预览变更'));
      expect(commands, ['$path/providers/east/folders', '$path/retarget/preview']);
      if (recovery) {
        expect(find.text('确认修改并重新排队'), findsOneWidget);
        expect(tester.widget<Checkbox>(find.byType(Checkbox)).value, isFalse);
        await tap(find.text('我已在原网盘确认任务添加失败或已取消'));
        await tap(find.text('确认修改并重新排队'));
      } else if (scenario == 'switch') {
        api.token = 'changed';
        app.username = 'other';
        app.notifyListeners();
        await tester.pumpAndSettle();
        expect(find.text('核对目标并确认更改'), findsNothing);
      } else if (scenario == 'invalid') {
        expect(find.textContaining('确认更改 ('), findsNothing);
      } else if (scenario == 'cancel') {
        await tap(find.text('取消').last);
      } else {
        final n =
            scenario == 'single'
                ? 1
                : scenario == 'partial'
                ? 3
                : 4;
        await tap(find.text('确认更改 ($n)'));
        if (scenario == 'offline') {
          expect(find.textContaining('确认更改 ('), findsNothing);
          await tap(find.text('刷新原单并关闭'));
        } else if (scenario == 'partial') {
          expect(find.textContaining('另有 2 笔未更改'), findsOneWidget);
          expect(find.text('原目录刚刚失效'), findsOneWidget);
          expect(find.text('请先核对原任务'), findsOneWidget);
          await tap(find.text('刷新核对'));
        }
      }
      final sent = !const ['switch', 'cancel', 'invalid'].contains(scenario);
      expect(commands.where((k) => k.endsWith('/confirm')), hasLength(sent ? 1 : 0));
      expect(
        tasks.where((t) => t['provider'] == 'east'),
        hasLength(
          recovery || scenario == 'single'
              ? 1
              : scenario == 'partial'
              ? 2
              : scenario == 'batch'
              ? 4
              : 0,
        ),
      );
      expect(tester.takeException(), isNull);
    });
  }
}
