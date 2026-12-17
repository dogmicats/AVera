import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/local_copies.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

const source = <String, dynamic>{
  'source_id': 47,
  'label': '云盘 · 中字',
  'kind': 'mounted',
  'available': true,
  'can_save': true,
  'choice': 'ok47',
  'target_keys': ['home'],
  'same_cut_ids': <int>[],
  'filename': 'SAIL-830.mp4',
  'size_bytes': 3333,
};
const task = <String, dynamic>{
  'job_id': '7b900',
  'item_id': 33,
  'source_id': 47,
  'state': 'paused',
  'title': 'SAIL-830 · 渡船',
  'label': '试映 · 4K',
  'target_name': '家里的电影',
  'bytes_total': 1000,
  'bytes_done': 375,
  'can_retry': true,
  'can_pause': false,
  'can_discard': true,
  'resume_bytes': 375,
  'message': '已暂停，原件未动。',
};
void main() {
  test('manual mount override applies only to the chosen source and target', () {
    final entry = LocalCopyItemData.fromJson({
      'can_manage': true,
      'sources': [
        {...source, 'method': '专用取回', 'mount_choice': 'once'},
        {
          ...source,
          'source_id': 48,
          'can_save': false,
          'choice': '',
          'reason': '服务暂不可用',
          'mount_choice': 'manual48',
        },
        {...source, 'source_id': 49, 'choice': 'ordinary'},
      ],
      'targets': [
        {'library_key': 'home', 'name': '本地'},
      ],
    }).sources;
    expect(entry.first.effectiveChoice(), 'ok47');
    expect(entry.first.effectiveChoice(useMountFallback: true), 'once');
    expect(entry[1].canSaveTo('home'), isFalse);
    expect(entry[1].canSaveTo('home', useMountFallback: true), isTrue);
    expect(entry[1].canSaveTo('other', useMountFallback: true), isFalse);
    expect(entry[1].effectiveChoice(useMountFallback: true), 'manual48');
    expect(entry[1].effectiveChoice(), isEmpty);
    expect(entry.last.hasMountFallback, isFalse);
    expect(entry.last.effectiveChoice(useMountFallback: true), 'ordinary');
  });

  test('decode server permissions and actual progress', () {
    final item = LocalCopyItemData.fromJson({
      'can_manage': true,
      'sources': [
        source,
        {
          ...source,
          'source_id': 48,
          'kind': 'local',
          'can_save': false,
          'can_copy': true,
        },
      ],
      'targets': [
        {'library_key': 'home', 'name': '家里的电影'},
      ],
      'jobs': [task],
    });
    expect(item.canManage, isTrue);
    expect(item.sources.first.canSaveTo('home'), isTrue);
    expect(item.sources.first.canSaveTo('elsewhere'), isFalse);
    expect(item.sources.last.canSaveAny, isFalse);
    expect(item.sources.last.isLocal, isTrue);
    expect(item.jobs.single.progressRatio, 0.375);
    expect(item.jobs.single.resumeBytes, 375);
    expect(item.jobs.single.verifyOnly, isFalse);
    expect(
      LocalCopyJob.fromJson({...task, 'verify_only': true}).verifyOnly,
      isTrue,
    );
  });
  test('one click cannot choose between edits or incomplete segments', () {
    List<LocalCopySource>? pick(
      List<Map<String, dynamic>> versions, {
      bool local = false,
    }) {
      return LocalCopyBatchItem.fromJson({
        'item_id': 33,
        'has_local': local,
        'sources': versions,
      }).unambiguousSourcesFor('home');
    }

    final a = {...source, 'part_number': 1, 'part_group': 1, 'part_count': 2};
    final b = {...a, 'part_number': 2, 'source_id': 48};
    expect(pick([source])?.length, 1);
    expect(pick([a, b])?.length, 2);
    expect(pick([a]), isNull);
    expect(
      pick([
        a,
        {...b, 'part_number': 3},
      ]),
      isNull,
    );
    expect(
      pick([
        a,
        {...b, 'part_group': 2},
      ]),
      isNull,
    );
    expect(
      pick([
        a,
        {...b, 'part_number': 1},
      ]),
      isNull,
    );
    expect(pick([a, b], local: true), isNull);
    expect(
      pick([
        source,
        {...source, 'source_id': 49},
      ]),
      isNull,
    );
    expect(
      pick([
        {...source, 'can_save': false},
      ]),
      isNull,
    );
  });
  test('navigation only uses a real catalog key and ignores unusable snapshots', () {
    expect(LocalCopyJob.fromJson(task).detailKey, isEmpty);
    expect(LocalCopyJob.fromJson({...task, 'canonical_key': 'SAIL-830'}).detailKey, 'SAIL-830');
    expect(LocalCopyQueueSnapshot.fromJson({'current':task})?.current,isNull);
    expect(LocalCopyQueueSnapshot.fromJson(null),isNull);
  });
  for (final mode in ['viewer', 'continue', 'discard', 'switched', 'batch', 'dashboard', 'cancelWhilePausing']) {
    testWidgets('local copy · $mode', (tester) async {
      final active = {
        ...task, 'state':'copying', 'can_pause':true, 'can_retry':false,
        'can_discard':false, 'resume_bytes':0, 'message':'', 'bytes_done':999,
        'canonical_key':'SAIL-830', 'rate_bps':2048, 'eta_seconds':65,
        if (mode == 'cancelWhilePausing') ...{
          'bytes_done': 0, 'generation': 3, 'can_pause': false, 'can_cancel': true, 'pausing': true,
          'remote_active': true, 'method': '专用取回',
        },
      };
      final paths = <String>[];
      final writes = <String>[];
      final c = MockClient((req) async {
        final path = req.url.path;
        paths.add(path);
        if (req.method == 'POST') writes.add(path);
        if (mode=='cancelWhilePausing' && req.method == 'POST') {
          expect(req.url.queryParameters['generation'], '3');
          expect(jsonDecode(req.body), {'confirm':true});
        }
        return http.Response(
          jsonEncode(
            req.method == 'POST'
                ? {'ok': true}
                : {
                  'can_manage': true,
                  'jobs': [mode=='dashboard'||mode=='cancelWhilePausing'?active:task],
                  if (mode=='dashboard'||mode=='cancelWhilePausing') 'queue': {
                    'current':active,'waiting':4,
                    'next_titles':['冬日长堤','远山','海风'],
                    'paused':2,'failed':1,
                  },
                  'targets': [
                    {'library_key': 'home', 'name': '家里的电影'},
                  ],
                  'counts': {'all': 1, 'attention': 1, 'active': 0, 'ready': 0},
                  'has_more': false,
                  'actors': [],
                  'items': [],
                  'total': 0,
                  'matched': 0,
                  'max_choices': 1024,
                },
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
                home: const LocalCopiesPage(),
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
      expect(tester.takeException(), isNull);
      expect(writes, isEmpty);
      if (mode == 'viewer') {
        expect(paths, isEmpty);
        expect(find.text('需管理员登录'), findsOneWidget);
      } else {
        expect(paths.first, '/api/v1/local-copies');
        if (mode=='cancelWhilePausing') {
          expect(find.textContaining('正在暂停'), findsWidgets);
          await tap(find.text('取消保存'));
          expect(writes, isEmpty);
          expect(find.text('取消本地保存？'), findsOneWidget);
          await tap(find.text('确认取消'));
          expect(writes, ['/api/v1/local-copies/7b900/cancel']);
        } else if (mode=='dashboard') {
          expect(find.textContaining('渡船'),findsOneWidget);
          expect(find.textContaining('99%'),findsOneWidget);
          expect(find.textContaining('100%'),findsNothing);
          expect(find.textContaining('2 KB/s'),findsOneWidget);
          expect(find.textContaining('冬日长堤'),findsOneWidget);
          await tap(find.text('暂停'));
          expect(writes, ['/api/v1/local-copies/7b900/pause']);
          app.role='viewer'; app.notifyListeners();
          await tester.pumpAndSettle();
          expect(find.textContaining('冬日长堤'),findsNothing);
        } else if (mode == 'batch') {
          await tap(find.text('批量保存'));
          expect(find.byType(TextField), findsWidgets);
        } else if (mode == 'switched') {
          app.role = 'viewer';
          app.notifyListeners();
          await tester.pumpAndSettle();
          expect(find.textContaining('渡船'), findsNothing);
          expect(find.text('需管理员登录'), findsOneWidget);
        } else if (mode == 'continue') {
          await tap(find.text('继续复制'));
          expect(writes, ['/api/v1/local-copies/7b900/retry']);
        } else {
          await tap(find.text('丢弃暂存'));
          expect(writes, isEmpty);
          await tap(find.text('确认永久丢弃'));
          expect(writes, ['/api/v1/local-copies/7b900/discard']);
        }
      }
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      c.close();
    });
  }
}
