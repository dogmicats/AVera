import 'dart:async';
import 'dart:convert';
import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/models.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/source_finder.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

http.Response payload(Object data, [int code = 200]) => http.Response.bytes(
  utf8.encode(jsonEncode(data)),
  code,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

Future<AveraAppState> mount(
  WidgetTester t,
  MockClient fake, {
  bool admin = false,
  bool sniff = false,
  bool mayDownload = true,
  VoidCallback? changed,
  double scale = 1,
}) async {
  t.view.physicalSize = const Size(320, 640);
  t.view.devicePixelRatio = 1;
  t.view.padding = const FakeViewPadding(bottom: 48);
  addTearDown(() {
    t.view.resetPhysicalSize();
    t.view.resetDevicePixelRatio();
    t.view.resetPadding();
    t.view.resetViewInsets();
  });
  final api =
      AveraApiClient(httpClient: fake)
        ..lanUrl = 'http://fixture.invalid'
        ..activeBase = 'http://fixture.invalid'
        ..token = 'synthetic';
  final theme = AveraThemeController(initialKey: 'rose');
  final app =
      AveraAppState(storage: AveraStorage(), api: api, theme: theme)
        ..role = admin ? 'admin' : 'viewer'
        ..currentUser = UserAccount(
          role: admin ? 'admin' : 'viewer',
          canDownload: mayDownload,
        )
        ..connected = true
        ..bumpRefresh();
  await t.pumpWidget(
    AveraAppScope(
      state: app,
      child: AveraThemeScope(
        controller: theme,
        child: MaterialApp(
          builder:
              (ctx, child) => MediaQuery(
                data: MediaQuery.of(
                  ctx,
                ).copyWith(textScaler: TextScaler.linear(scale)),
                child: child!,
              ),
          home: Builder(
            builder:
                (ctx) => Scaffold(
                  body: TextButton(
                    onPressed:
                        () => showModalBottomSheet<void>(
                          context: ctx,
                          isScrollControlled: true,
                          useSafeArea: true,
                          builder:
                              (context) => SourceFinderSheet(
                                itemId: 21,
                                code: 'AWAIT-135',
                                title: '等待航班',
                                canSniff: sniff,
                                onChanged: changed ?? () {},
                                onRepair: () {},
                              ),
                        ),
                    child: const Text('找片源'),
                  ),
                ),
          ),
        ),
      ),
    ),
  );
  await t.tap(find.text('找片源'));
  await t.pump(const Duration(milliseconds: 10));
  await t.pump(const Duration(milliseconds: 600));
  await t.pump();
  return app;
}

Future<void> press(WidgetTester t, String label) async {
  final button = find.text(label).first;
  await t.ensureVisible(button);
  await t.pump(const Duration(milliseconds: 150));
  await t.tap(button);
  await t.pumpAndSettle();
}

Future<void> finish(WidgetTester t, AveraAppState app) async {
  expect(t.takeException(), isNull);
  await t.pumpWidget(const SizedBox());
  app.dispose();
}

void main() {
  test('Only an explicit empty source list denotes a metadata-only item', () {
    expect(MediaDetail.fromJson({'sources': []}).sourcesReported, isTrue);
    expect(MediaDetail.fromJson({}).sourcesReported, isFalse);
    expect(
      MediaDetail.fromJson({
        'sources': [false],
      }).sourcesReported,
      isFalse,
    );
    expect(
      MediaDetail.fromJson({'content_type': 'cn_selfie'}).contentType,
      'cn_selfie',
    );
  });
  testWidgets('Viewer with permission can save a link without a receiver', (t) async {
    final calls = <String>[];
    final app = await mount(t, MockClient((r) async {
      calls.add('${r.method} ${r.url.path}');
      if (r.url.path == '/api/v1/downloads/choices') {
        return payload({'services': [], 'link_shelf': true});
      }
      return payload({
        'items': [
          {'uri': 'magnet:?xt=urn:btih:${'c' * 40}', 'label': '单一链接'},
        ],
      });
    }), sniff: true, mayDownload: true, scale: 1.6);
    await t.pumpAndSettle();
    expect(calls, unorderedEquals([
      'GET /api/v1/ingest/sniff/AWAIT-135',
      'GET /api/v1/downloads/choices',
    ]));
    expect(find.text('保存链接到下载中心'), findsOneWidget);
    expect(find.textContaining('magnet:'), findsNothing);
    expect(find.text('指定库内文件'), findsNothing);
    await finish(t, app);
  });

  testWidgets(
    'Private items, viewer and explicitly requested single-source repair',
    (t) async {
      final calls = <String>[];
      final app = await mount(
        t,
        MockClient((r) async {
          final query = r.url.hasQuery ? '?${r.url.query}' : '';
          calls.add('${r.method} ${r.url.path}$query');
          if (r.method == 'POST') {
            return payload({
              'failed_sources': r.url.hasQuery ? [] : ['javdb', 'unsupported'],
            });
          }
          return payload({
            'items': [
              {'uri': 'https://example.invalid/private', 'title': '不要复制'},
              {
                'uri': 'magnet:?xt=fixture',
                'title': 'https://example.invalid/private',
                'label': '试验资料',
              },
            ],
          });
        }),
        sniff: true,
        mayDownload: false,
        scale: 1.6,
      );
      await t.pumpAndSettle();
      expect(calls, ['GET /api/v1/ingest/sniff/AWAIT-135']);
      expect(find.text('保存链接到下载中心'), findsNothing);
      expect(find.textContaining('example.invalid'), findsNothing);
      expect(find.text('不要复制'), findsNothing);
      expect(find.text('指定库内文件'), findsNothing);
      await press(t, '嗅探资源链接');
      expect(find.text('修复站点'), findsNothing);
      expect(find.textContaining('unsupported'), findsNothing);
      await press(t, '补查 javdb');
      expect(calls.where((c) => c.startsWith('POST')), [
        'POST /api/v1/ingest/sniff/AWAIT-135/active',
        'POST /api/v1/ingest/sniff/AWAIT-135/active?source=javdb',
      ]);
      expect(find.text('补查 javdb'), findsNothing);
      await finish(t, app);
    },
  );
  testWidgets(
    'Explicit assignment and undo use current revisions only, including a lost acknowledgement',
    (t) async {
      var assigned = false;
      var refresh = 0;
      final writes = <Map<String, dynamic>>[];
      final app = await mount(
        t,
        MockClient((r) async {
          expect(r.url.path, '/api/v1/catalog/items/21/files');
          if (r.method == 'POST') {
            final body = jsonDecode(r.body) as Map<String, dynamic>;
            writes.add(body);
            if (writes.length == 1) {
              return payload({'detail': 'private-path'}, 409);
            }
            assigned = !assigned;
            return payload({
              'ok': true,
              'item_id': assigned ? 21 : 12,
              'old_item_id': assigned ? 12 : 21,
            });
          }
          final file = {
            'id': 9,
            'owner_id': assigned ? 21 : 12,
            'title': assigned ? '等待航班' : '晚班车',
            'file': 'one.mp4',
            'number': assigned ? 'AWAIT-135' : 'N-12',
            'library': '本地',
            'size': 42,
            'duration': 12,
            'assigned': assigned,
            'version': assigned ? 'moved' : 'fresh',
          };
          return payload({
            'target': 'original',
            'items': assigned ? [] : [file],
            'assigned': assigned ? [file] : [],
            'more': false,
          });
        }),
        admin: true,
        scale: 1.35,
        changed: () => refresh++,
      );
      await t.ensureVisible(find.text('指定库内文件'));
      await t.pumpAndSettle();
      expect(t.getBottomRight(find.text('指定库内文件')).dy, lessThanOrEqualTo(640 - 48));
      await press(t, '指定库内文件');
      t.view.viewInsets = const FakeViewPadding(bottom: 220);
      await t.pumpAndSettle();
      t.view.resetViewInsets();
      await t.pumpAndSettle();
      await press(t, '选择');
      expect(writes, isEmpty);
      expect(find.textContaining('不移动原文件'), findsOneWidget);
      await press(t, '取消');
      expect(writes, isEmpty);
      await press(t, '选择');
      await press(t, '确认指定');
      expect(writes, hasLength(1));
      expect(find.text('确认指定'), findsNothing);
      expect(find.textContaining('private-path'), findsNothing);
      await press(t, '刷新核实');
      await press(t, '选择');
      await press(t, '确认指定');
      expect(refresh, 1);
      expect(writes.last, {
        'target': 'original',
        'source_id': 9,
        'version': 'fresh',
        'undo': false,
      });
      await press(t, '撤销指定');
      expect(writes, hasLength(2));
      await press(t, '确认撤销');
      expect(writes.last, {
        'target': 'original',
        'source_id': 9,
        'version': 'moved',
        'undo': true,
      });
      expect(writes, hasLength(3));
      expect(assigned, isFalse);
      expect(refresh, 2);
      await finish(t, app);
    },
  );
  testWidgets(
    'Sign-in change cannot reuse or show the previous title or file results',
    (t) async {
      final response = Completer<http.Response>();
      var calls = 0;
      final app = await mount(
        t,
        MockClient((r) async {
          calls++;
          return response.future;
        }),
        admin: true,
      );
      app.api.token = 'new-session';
      app.bumpRefresh();
      await t.pump();
      response.complete(payload({'assigned': [], 'items': []}));
      await t.pumpAndSettle();
      expect(find.text('等待航班'), findsNothing);
      expect(calls, 1);
      await finish(t, app);
    },
  );
}
