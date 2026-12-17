import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/download_center.dart';
import 'package:avera/pages/discover_page.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  const path = '/api/v1/downloads';
  for (final mode in [
    'first',
    'arrivals',
    'pending',
    'pair',
    'read',
    'empty',
    'offline',
    'blocked',
    'obsolete',
    'readonly',
    'active',
    'frozen',
    'switch',
  ]) {
    testWidgets('personal download queue · $mode', (tester) async {
      final actions = <String>[];
      final reads = <String>[];
      var rev = 1;
      var paused = false;
      var removed = false, saved = false;
      final modern = const ['first', 'arrivals', 'pending', 'pair'].contains(mode);
      http.Response reply(Map<String, dynamic> body) => http.Response(
          jsonEncode(body), 200, headers: {'content-type': 'application/json; charset=utf-8'});
      final c = MockClient((req) async {
        final uri = req.url;
        if (mode == 'pair' && uri.path == '$path/tasks/demo/arrival') {
          if (req.method == 'GET') {
            return reply({
              'folder': '短片', 'count': 1, 'revision': 'a' * 32,
              'libraries': [
                {'id': 7, 'name': '示例网盘', 'suggested': true},
              ],
            });
          }
          expect(req.method, 'POST');
          expect(jsonDecode(req.body), {'revision': 'a' * 32, 'confirm': true, 'library_id': 7});
          actions.add('paired');
          return reply({'ok': true});
        }
        if (modern && uri.path == '$path/completed') {
          return reply({'items': [
            {'number': 'ARC-284', 'title': '蓝色列车', 'cloud': [
              {'task_id': 'first', 'state': 'completed', 'matched_item_id': 1, 'matched_source_id': 2}
            ], 'local': [
              {'item_id': 1, 'local_source_id': 9, 'target_name': '书房'}
            ]}
          ], 'total': 1});
        }
        if (modern && uri.path == '$path/choices') {
          return reply({'services': [], 'link_shelf': true});
        }
        if (modern && uri.path == '$path/links/list') {
          return reply({'items': [
            if (saved) {'number': 'ARC-284', 'title': '蓝色列车', 'source': '手动保存',
              'protocol': 'magnet', 'id': 'first', 'marks': ['中字']}
          ], 'total': saved ? 1 : 0});
        }
        if (modern && uri.path == '$path/links/save') {
          expect(jsonDecode(req.body)['selected_uri'], 'magnet:?xt=urn:btih:${'d'*40}');
          saved = true;
          return reply({'created': true, 'id': 'first'});
        }
        if (req.method == 'POST') {
          expect(uri.path, '$path/tasks/demo');
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          expect(body['revision'], rev);
          final action = body['action'] as String;
          actions.add(action);
          rev++;
          paused = action == 'pause';
          removed = action == 'cancel';
          return http.Response('{}', 200);
        }
        expect(uri.path, path);
        final tab = uri.queryParameters['tab']!;
        reads.add(tab);
        if (mode == 'offline') throw http.ClientException('connection');
        if (mode == 'blocked') return http.Response('{}', 403);
        if (mode == 'obsolete') return http.Response('{}', 404);
        final hide = mode == 'empty' || mode == 'first' || mode == 'arrivals' || removed || tab != 'active';
        return http.Response(
          jsonEncode({
            'dispatch_enabled': false,
            'can_download': mode != 'readonly',
            'link_shelf': modern,
            'completed_view': modern,
            'total': hide ? 0 : 1,
            'counts': {'active': removed ? 0 : 1, 'review': 0},
            'items': [
              if (!hide)
                {
                  'task_id': 'demo',
                  'title': '南方车站',
                  'state': mode == 'pending' || mode == 'pair' ? 'downloaded' : mode == 'read' ? 'running' : 'waiting_destination',
                  if (mode == 'pair') 'can_pair_arrival': actions.isEmpty,
                  if (mode == 'pair') 'match_state': actions.isEmpty ? 'mapping' : 'indexed',
                  if (mode == 'pending') 'match_state': 'indexed',
                  if (mode == 'pending') 'reason': '等待网盘片库识别文件',
                  'paused': paused,
                  'migration_hold': mode == 'frozen',
                  'revision': rev,
                  if (mode == 'read') 'progress': 42,
                  'actions':
                      (mode == 'active' || mode == 'switch')
                          ? [paused ? 'resume' : 'pause', 'cancel']
                          : [],
                },
            ],
          }),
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
      if (modern) {
        expect(find.text('保存到本地'), findsOneWidget);
        if (mode == 'pair') {
          await tap(find.text('选择关联片库'));
          await tap(find.text('示例网盘'));
          expect(actions, isEmpty);
          await tap(find.text('确认关联'));
          expect(actions, ['paired']);
          expect(find.text('选择关联片库'), findsNothing);
          expect(tester.takeException(), isNull);
          return;
        }
        if (mode == 'first') {
          await tap(find.text('先收集链接'));
          expect(find.text('粘贴保存链接'), findsOneWidget);
          await tester.enterText(find.descendant(of: find.byType(AlertDialog),
              matching: find.byType(TextField)).first, 'magnet:?xt=urn:btih:${'d'*40}');
          await tap(find.text('保存链接'));
          expect(saved, isTrue);
          expect(find.text('蓝色列车'), findsOneWidget);
          expect(find.textContaining('urn:btih:'), findsNothing);
        } else if (mode == 'arrivals') {
          await tap(find.text('已完成'));
          expect(find.text('蓝色列车'), findsOneWidget);
          expect(find.text('查看云端文件'), findsOneWidget);
          expect(find.text('查看本地文件'), findsOneWidget);
        } else {
          expect(find.text('等片库识别文件'), findsOneWidget);
          expect(find.text('已入库'), findsOneWidget); // category only
        }
        expect(actions, isEmpty);
        expect(tester.takeException(), isNull);
        return;
      }
      expect(find.byTooltip('本地保存'), findsOneWidget);
      expect(find.text('下载中心'), findsOneWidget);
      expect(reads, ['active']);
      if (mode == 'empty' ||
          mode == 'blocked' ||
          mode == 'obsolete' ||
          mode == 'offline') {
        expect(
          find.text(
            {
              'empty': '暂无云端下载任务',
              'blocked': '暂无查看权限',
              'obsolete': '当前服务端暂不支持',
              'offline': '暂未连接到服务器',
            }[mode]!,
          ),
          findsOneWidget,
        );
        expect(find.text('南方车站'), findsNothing);
      } else {
        expect(find.text('南方车站'), findsOneWidget);
      }
      if (mode == 'read') {
        expect(find.text('42%'), findsOneWidget);
        await tap(find.text('待核实'));
        expect(find.text('暂无待核实任务'), findsOneWidget);
        expect(reads, ['active', 'review']);
      }
      if (mode == 'switch') {
        await tap(find.text('取消'));
        app.api.token = '';
        app.username = '';
        app.notifyListeners();
        await tester.pumpAndSettle();
        await tap(find.text('确认取消'));
        expect(find.text('南方车站'), findsNothing);
      }
      if (mode == 'active') {
        await tap(find.text('暂停'));
        expect(find.text('已暂停'), findsOneWidget);
        await tap(find.text('继续'));
        await tap(find.text('取消'));
        await tap(find.text('暂不'));
        expect(actions, ['pause', 'resume']);
        await tap(find.text('取消'));
        await tap(find.text('确认取消'));
        expect(actions, ['pause', 'resume', 'cancel']);
        expect(find.text('南方车站'), findsNothing);
      } else {
        expect(actions, isEmpty);
        expect(find.text('暂停'), findsNothing);
      }
      expect(tester.takeException(), isNull);
    });
  }

  for (final scenario in ['choice', 'unbound', 'switch', 'race', 'offline', 'personal', 'disabled']) {
    testWidgets('confirmed resource → own service · $scenario', (tester) async {
      const first =
          'magnet:?xt=urn:btih:1234567890123456789012345678901234567890&dn=river.mp4';
      const second =
          'ed2k://|file|coast.mp4|1300|12345678901234567890123456789012|/';
      final writes = <Map<String, dynamic>>[];
      var reads = 0;
      final c = MockClient((req) async {
        final uri = req.url;
        var status = 200;
        Object reply = {'items': [], 'channels': [], 'tools': []};
        if (uri.path == '/api/v1/downloads/choices') {
          reads++;
          reply = {
            'routes': {'magnet': 'east'},
            'services': [
              if (scenario != 'unbound') {'id': 'east', 'name': '东岸'},
              {'id': 'west', 'name': '西桥'},
            ],
            'dispatch_enabled': false,
          };
          if (scenario == 'personal' || scenario == 'disabled') {
            reply = {
              'routes': <String, String>{},
              'services': [],
              'restricted': true,
              'dispatch_enabled': false,
              'selection': {
                'revision': '0123456789abcdef0123456789abcdef',
                'routes': {
                  'magnet': {
                    'provider': 'east', 'name': '东岸', 'label': '手动下载',
                    'folder': '卷宗', 'available': scenario == 'personal',
                  },
                  'ed2k': {
                    'provider': 'west', 'name': '西桥', 'label': '手动下载',
                    'folder': '待看', 'available': true,
                  },
                }
              },
            };
          }
          if (scenario == 'offline') status = 404;
        } else if (uri.path == '/api/v1/pool/tools') {
          reply = {
            'items': [
              {
                'plugin_id': 'tool',
                'id': 'old',
                'label': '原有接收工具',
                'single_link': true,
              },
            ],
          };
        } else if (uri.path == '/api/v1/pool/items') {
          reply = {
            'items': [
              {
                'id': 7,
                'canonical_key': 'RAIN-089',
                'title': '候车室',
                'channel': 'manual',
                'state': 'wanted',
                'payload': {
                  'links': [first, second],
                },
              },
            ],
            'total': 1,
          };
        } else if (req.method == 'POST') {
          expect(uri.path, '/api/v1/downloads/selections');
          writes.add(jsonDecode(req.body) as Map<String, dynamic>);
          reply = {
            'created': true,
            'task': {'state': 'waiting_login', 'title': '候车室'},
          };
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
      tester.view.physicalSize = const Size(375, 820);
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
                        textScaler: const TextScaler.linear(1.1),
                      ),
                      child: child!,
                    ),
                home: const DiscoverPage(initialTab: 5),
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

      tester.view.viewPadding = const FakeViewPadding(bottom: 48);
      addTearDown(tester.view.resetViewPadding);
      await open();

      expect(reads, 1);
      await tap(find.text('下载'));
      expect(find.text('原有接收工具'), findsNothing);
      expect(find.textContaining('urn:btih:'), findsNothing);
      expect(find.textContaining('ed2k://'), findsNothing);
      await tap(find.textContaining('river.mp4'));
      if (scenario == 'offline') {
        expect(find.text('原有接收工具'), findsNothing);
        await tap(find.text('更多方式'));
        expect(find.text('原有接收工具'), findsOneWidget);
        expect(writes, isEmpty);
        expect(find.textContaining('我的偏好'), findsNothing);
        return;
      }
      if (scenario == 'disabled') {
        expect(find.text('原有接收工具'), findsNothing);
        expect(writes, isEmpty);
        await tap(find.text('更多方式'));
        expect(find.text('原有接收工具'), findsOneWidget);
        expect(writes, isEmpty);
        return;
      }
      if (scenario == 'personal') {
        expect(find.textContaining('卷宗'), findsOneWidget);
        await tap(find.text('更多方式'));
        await tap(find.text('原有接收工具'));
        expect(find.text('确认交给工具'), findsOneWidget);
        await tap(find.textContaining('coast.mp4'));
        expect(find.text('确认交给工具'), findsNothing);
        expect(find.textContaining('待看'), findsOneWidget);
        await tap(find.text('加入下载中心').last);
        expect(writes.single, {
          'item_id': 7,
          'selected_uri': second,
          'provider': 'west',
          'use_route': false,
          'selection_revision': '0123456789abcdef0123456789abcdef',
        });
        return;
      }
      if (scenario == 'unbound') {
        expect(find.textContaining('等服务恢复'), findsOneWidget);
      }
      if (scenario == 'switch') {
        await tap(find.textContaining('coast.mp4'));
        expect(find.textContaining('我的偏好'), findsNothing);
        await tap(find.text('下载中心 · 西桥'));
      }
      if (scenario == 'race') {
        app.username = 'other';
        app.api.token = '';
        app.notifyListeners();
        await tester.pumpAndSettle();
        expect(find.textContaining('river.mp4'), findsNothing);
        expect(writes, isEmpty);
        return;
      }
      final submit = find.text('加入下载中心（仅排队）');
      await tester.ensureVisible(submit);
      await tester.pumpAndSettle();
      expect(
        tester
            .getBottomLeft(
              find.ancestor(of: submit, matching: find.byType(FilledButton)),
            )
            .dy,
        lessThanOrEqualTo(tester.view.physicalSize.height - 48),
      );
      await tap(submit);
      expect(writes.single, {
        'item_id': 7,
        'selected_uri': scenario == 'switch' ? second : first,
        'provider': scenario == 'switch' ? 'west' : 'east',
        'use_route': scenario != 'switch',
      });
      expect(reads, 1);
      expect(tester.takeException(), isNull);
    });
  }
}
