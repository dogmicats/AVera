import 'dart:async';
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
    'ready',
    'prepared',
    'unsupported',
    'busy',
    'post-lost',
    'revoked',
    'switched',
    'expired',
    'expired-offline',
    'expired-denied',
    'background',
    'broken-time',
    'restored',
    'new-build',
    'kind-retry',
    'kind-replacement',
    'kind-invalid',
    'kind-unknown',
    'kind-null',
    'kind-bad-target',
  ]) {
    testWidgets('server update card · $mode', (tester) async {
      final posts = <Map<String, dynamic>>[];
      int requests = 0;
      final delayed = Completer<void>();
      final shared =
          !mode.startsWith('kind-') &&
          ![
            'viewer',
            'scheduled',
            'lost',
            'disabled',
            'rollback',
            'old',
            'restored',
            'new-build',
          ].contains(mode);
      var denied = false;
      var switched = false;
      final wrongRoutes = <String>[];
      addTearDown(() => expect(wrongRoutes, isEmpty));
      final c = MockClient((req) async {
        final route =
            shared && req.method == 'POST'
                ? '/api/v1/update/enrollment'
                : '/api/v1/update/server';
        if (route != req.url.path) wrongRoutes.add(req.url.path);
        requests++;
        if (mode == 'old') return http.Response('not found', 404);
        if (req.method == 'POST') {
          posts.add(
            jsonDecode(utf8.decode(req.bodyBytes)) as Map<String, dynamic>,
          );
          if (mode == 'switched' || mode == 'background') await delayed.future;
          if (mode == 'revoked') {
            denied = true;
            return http.Response('no access', 401);
          }
          if (mode == 'lost' || mode == 'post-lost') {
            return http.Response('no reply', 503);
          }
        }
        final pending = posts.isNotEmpty && posts.last['action'] != 'cancel';
        if (denied) return http.Response('no access', 401);
        if (shared) {
          if (mode == 'expired-offline' && requests == 3) {
            return http.Response('unavailable', 503);
          }
          if (mode == 'expired-denied' && requests == 3) {
            return http.Response('denied', 403);
          }
          final prepared =
              pending && !(mode.startsWith('expired') && requests > 2);
          final status =
              switched
                  ? 'unsupported'
                  : {'busy', 'unsupported'}.contains(mode)
                  ? mode
                  : prepared
                  ? 'prepared'
                  : 'ready';
          return http.Response.bytes(
            utf8.encode(
              jsonEncode({
                'paired': false,
                'instance': '',
                'server_name': switched ? '备用设备' : '书房',
                'current': 'A',
                'enrollment': {
                  'state': status,
                  'message':
                      {
                        'busy': '另一位管理员正在准备',
                        'unsupported': '保留原安装方式',
                      }[status] ??
                      '',
                  if (prepared)
                    'expires':
                        mode == 'broken-time' ? 99999999999999 : 1893456000,
                  if (prepared)
                    'remaining_seconds': mode.startsWith('expired') ? 2 : 1800,
                },
              }),
            ),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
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
        if (mode.startsWith('kind-')) {
          state['available'] = {
            'version': 'B',
            'notes': '新增功能',
            'target': mode == 'kind-bad-target' ? 'b' * 63 : 'b' * 64,
            'kind':
                mode == 'kind-null'
                    ? null
                    : mode == 'kind-bad-target'
                    ? 'new'
                    : mode.substring(5),
          };
        }
        if (posts.isEmpty &&
            (['restored', 'new-build'].contains(mode) ||
                mode.startsWith('kind-'))) {
          state['job'] = {
            'id': '1' * 32,
            'revision': 12,
            'target':
                (mode == 'restored' || mode == 'kind-retry' ? 'b' : 'a') * 64,
            'version': 'B',
            'state': 'restored',
            'message': '已恢复原版本。',
          };
        }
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
      if (shared) {
        expect(find.text('立即升级'), findsNothing);
        if (mode == 'unsupported' || mode == 'busy') {
          expect(
            find.text(mode == 'busy' ? '另一位管理员正在准备' : '保留原安装方式'),
            findsOneWidget,
          );
          expect(find.text('准备接入'), findsNothing);
          expect(find.text('撤销准备'), findsNothing);
          expect(posts, isEmpty);
        } else {
          expect(find.text('准备接入'), findsOneWidget);
          if (mode == 'switched' || mode == 'background') {
            final prep = find.text('准备接入');
            await tester.ensureVisible(prep);
            await tester.pumpAndSettle();
            await tester.tap(prep);
            await tester.tap(prep);
            await tester.pump();
            expect(posts.single, {'action': 'prepare'});
            if (mode == 'switched') {
              switched = true;
              api.token = 'replacement';
              await open();
              delayed.complete();
              await tester.pumpAndSettle();
              await tap(find.text('服务器更新'));
              expect(find.text('撤销准备'), findsNothing);
              expect(find.text('保留原安装方式'), findsOneWidget);
              expect(find.textContaining('书房'), findsNothing);
            } else {
              tester.binding.handleAppLifecycleStateChanged(
                AppLifecycleState.paused,
              );
              final n = requests;
              delayed.complete();
              await tester.idle();
              await tester.pumpAndSettle();
              await tester.pump(const Duration(seconds: 1803));
              expect(requests, n);
              tester.binding.handleAppLifecycleStateChanged(
                AppLifecycleState.resumed,
              );
              // Let the resumed frame process the mock client's request stream.
              await tester.pump();
              await tester.pumpAndSettle();
              expect(requests, n + 1);
              expect(find.text('撤销准备'), findsOneWidget);
            }
          } else {
            await tap(find.text('准备接入'));
            expect(posts.single, {'action': 'prepare'});
            if (mode == 'post-lost') {
              expect(find.textContaining('不会重复提交'), findsOneWidget);
              await tester.pump(const Duration(seconds: 6));
              await tester.pumpAndSettle();
              expect(posts.length, 1);
              expect(requests, 3);
            }
            if (mode == 'revoked') {
              expect(find.text('准备接入'), findsNothing);
              expect(find.textContaining('书房'), findsNothing);
              expect(find.text('撤销准备'), findsNothing);
            } else {
              expect(find.text('撤销准备'), findsOneWidget);
              expect(
                find.textContaining('本机时间'),
                mode == 'broken-time' ? findsNothing : findsOneWidget,
              );
              if (mode == 'expired-offline' || mode == 'expired-denied') {
                await tester.pump(const Duration(seconds: 4));
                await tester.pumpAndSettle();
                expect(requests, 3);
                expect(find.text('准备接入'), findsNothing);
                if (mode == 'expired-denied') {
                  expect(find.text('服务器更新'), findsNothing);
                  expect(find.text('撤销准备'), findsNothing);
                  await tester.pump(const Duration(seconds: 15));
                  expect(requests, 3);
                } else {
                  expect(find.textContaining('正在重新连接'), findsWidgets);
                  await tester.pump(const Duration(seconds: 6));
                  await tester.pumpAndSettle();
                  expect(requests, 4);
                  expect(find.text('准备接入'), findsOneWidget);
                }
                expect(posts.length, 1);
              } else if (mode == 'expired') {
                await tester.pump(const Duration(seconds: 4));
                await tester.pumpAndSettle();
                expect(find.text('准备接入'), findsOneWidget);
                expect(posts.length, 1);
                expect(requests, 3);
              } else if (mode == 'prepared') {
                await tap(find.text('撤销准备'));
                expect(posts.last, {'action': 'cancel'});
                expect(posts.length, 2);
                expect(find.text('准备接入'), findsOneWidget);
              }
            }
          }
        }
      } else if (mode == 'disabled' || mode == 'old') {
        expect(find.text('立即升级'), findsNothing);
        expect(posts, isEmpty);
      } else if (mode.startsWith('kind-')) {
        expect(posts, isEmpty);
        if (mode == 'kind-retry') {
          expect(find.text('立即升级'), findsNothing);
          await tap(find.text('今晚空闲时重试'));
          expect(posts.single['job_id'], '1' * 32);
          expect(posts.single['revision'], 12);
          expect(posts.single['action'], 'schedule');
        } else if (mode == 'kind-replacement') {
          expect(find.textContaining('安装包已换'), findsOneWidget);
          expect(find.text('重试此版本'), findsNothing);
          expect(find.text('立即升级'), findsOneWidget);
        } else {
          expect(find.text('立即升级'), findsNothing);
          expect(find.text('重试此版本'), findsNothing);
          expect(find.text('今晚空闲时升级'), findsNothing);
          expect(find.textContaining('还不能确认更新包'), findsOneWidget);
        }
      } else if (mode == 'restored' || mode == 'new-build') {
        expect(find.text('已恢复原版本。'), findsOneWidget);
        expect(posts, isEmpty);
        if (mode == 'restored') {
          expect(find.text('立即升级'), findsNothing);
          expect(find.text('今晚空闲时重试'), findsOneWidget);
          await tap(find.text('重试此版本'));
          expect(posts.single['action'], 'upgrade');
          expect(posts.single['job_id'], '1' * 32);
          expect(posts.single['revision'], 12);
          expect(posts.single['target'], 'b' * 64);
        } else {
          expect(find.text('立即升级'), findsOneWidget);
          expect(find.text('重试此版本'), findsNothing);
        }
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
