import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/core/tonight.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/tonight.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

http.Response cards([int id = 17]) => http.Response.bytes(
  utf8.encode(
    jsonEncode({
      'items': [
        {
          'id': id,
          'title': '晨间车站',
          'number': 'TR-017',
          'actors': ['花园', '蓝色'],
          'tags': ['雨天', '傍晚'],
          'poster': '',
          'runtime': 5400,
          'source_count': 0,
          'is_online': false,
          'watch_later': false,
        },
        if (id == 17)
          {
            'id': 19,
            'title': '海岸线',
            'number': 'TR-019',
            'actors': [],
            'tags': [],
            'poster': '',
            'source_count': 1,
            'is_online': false,
            'watch_later': false,
          },
      ],
    }),
  ),
  200,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

Future<AveraAppState> stage(WidgetTester tester, MockClient client, {double scale = 1}) async {
  tester.view.physicalSize = const Size(320, 680);
  tester.view.devicePixelRatio = 1;
  addTearDown(() {
    tester.view.resetPhysicalSize();
    tester.view.resetDevicePixelRatio();
  });
  final api =
      AveraApiClient(httpClient: client)
        ..lanUrl = 'http://fixture.invalid'
        ..activeBase = 'http://fixture.invalid'
        ..token = 'synthetic';
  final theme = AveraThemeController(initialKey: 'rose');
  final app =
      AveraAppState(storage: AveraStorage(), api: api, theme: theme)
        ..connected = true
        ..bumpRefresh();
  await tester.pumpWidget(
    AveraAppScope(
      state: app,
      child: AveraThemeScope(
        controller: theme,
        child: MaterialApp(
          builder:
              (context, child) => MediaQuery(
                data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(scale)),
                child: child!,
              ),
          home: const Scaffold(
            body: Column(
              children: [TonightButton(itemId: 17), TonightButton(itemId: 19), TonightLauncher()],
            ),
          ),
        ),
      ),
    ),
  );
  return app;
}

void main() {
  test('ordered, ephemeral and guarded against late removals', () {
    final q = TonightQueue();
    expect(q.add(1), isFalse);
    q.sync('one');
    expect(q.toggle(0), TonightToggleResult.invalid);
    for (int i = 1; i <= 24; i++) {
      expect(q.toggle(i), TonightToggleResult.added);
    }
    final rev = q.revision;
    expect(q.add(3), isTrue);
    expect(q.toggle(25), TonightToggleResult.full);
    expect(q.revision, rev);
    final ids = q.ids;
    q.remove(17);
    q.add(17);
    expect(q.removeMissing(ids, ids.where((i) => i != 17 && i != 19).toSet(), maxRevision: rev), 1);
    expect(q.ids.last, 17);
    q.sync('one');
    expect(q.count, 23);
    q.sync('two');
    expect(q.isEmpty, isTrue);
    expect(q.toggle(17), TonightToggleResult.added);
    q.sync('');
    expect(q.isEmpty, isTrue);
    q.dispose();
  });
  for (final scale in <double>[1, 1.6]) {
    testWidgets('explicit later, lossless retry, hidden records and offline media at $scale', (
      tester,
    ) async {
      final calls = <String>[];
      final focus = <Map<String, dynamic>>[];
      final response = Completer<http.Response>();
      int tries = 0;
      final app = await stage(
        tester,
        MockClient((request) async {
          if (request.url.path == '/api/v1/experience/focus') {
            focus.add(jsonDecode(request.body) as Map<String, dynamic>);
            return http.Response('{"ok":true}', 200);
          }
          calls.add(request.url.path);
          if (request.url.path.endsWith('/discovery/tonight')) {
            expect(request.method, 'POST');
            expect(jsonDecode(request.body)['ids'], [17, 19, 25]);
            if (++tries == 1) return http.Response('{"items":[{}]}', 200);
            return cards();
          }
          if (request.url.path.endsWith('/watch_later/17')) {
            expect(request.method, 'POST');
            return response.future;
          }
          fail('Unexpected request to ${request.url.path}');
        }),
        scale: scale,
      );
      await tester.tap(find.byType(TonightButton).first);
      await tester.pump();
      expect(calls, isEmpty);
      expect(app.tonight.ids, [17]);
      await tester.pump(const Duration(milliseconds: 420));
      expect(find.text('打开候选'), findsOneWidget);
      // The outer SnackBar includes the transparent margin. Check the
      // interactive surface itself against the floating tab strip.
      expect(tester.getBottomRight(find.text('打开候选')).dy, lessThan(680 - 96));
      expect(tester.getBottomRight(find.textContaining('已加入今晚候选')).dy, lessThan(680 - 96));
      await tester.pump(const Duration(milliseconds: 3200));
      await tester.pumpAndSettle();
      expect(find.text('打开候选'), findsNothing);
      app.tonight.add(19);
      app.tonight.add(25);
      await tester.pump();
      await tester.tap(find.byType(TonightLauncher));
      await tester.pumpAndSettle();
      expect(app.tonight.ids, [17, 19, 25]);
      expect(find.text('重试'), findsOneWidget);
      await tester.tap(find.text('重试'));
      await tester.pumpAndSettle();
      expect(app.tonight.ids, [17, 19]);
      expect(find.text('只有资料'), findsOneWidget);
      expect(find.text('离线'), findsNothing, reason: '没有文件的条目不能叠一枚离线标记');
      expect(find.text('90 分钟'), findsOneWidget);
      expect(find.text('播放'), findsNothing);
      final save = find.text('留到以后').first;
      await tester.ensureVisible(save);
      await tester.tap(save);
      await tester.tap(save);
      await tester.pump();
      expect(calls.where((c) => c.endsWith('/watch_later/17')).length, 1);
      response.complete(http.Response('{"ok":true}', 200));
      await tester.pumpAndSettle();
      expect(find.text('已在稍后'), findsOneWidget);
      await tester.ensureVisible(find.text('暂时离线'));
      await tester.pumpAndSettle();
      expect(find.text('暂时离线'), findsOneWidget);
      expect(find.text('离线'), findsNothing, reason: '已在资料区标明状态，不能盖住封面上的片名');
      await tester.tap(find.text('清空'));
      await tester.pumpAndSettle();
      expect(app.tonight.ids, isEmpty);
      for (final window in focus) {
        expect(window['sequence'] as int, isPositive);
        expect(window['playing'], isNot(true));
        expect(window['visible_ids'] as List, everyElement(isIn([17, 19])));
      }
      expect(calls, [
        '/api/v1/discovery/tonight',
        '/api/v1/discovery/tonight',
        '/api/user/watch_later/17',
      ]);
      Navigator.of(tester.element(find.text('还没有今晚候选')), rootNavigator: true).pop();
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
      app.dispose();
    });
  }
  testWidgets('changing account during a delayed list hides the previous selection', (tester) async {
    final late = Completer<http.Response>();
    final app = await stage(tester, MockClient((req) async => late.future));
    app.tonight.add(17);
    await tester.pump();
    await tester.tap(find.byType(TonightLauncher));
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('今晚候选'), findsOneWidget);
    app.api.token = 'new-session';
    app.bumpRefresh();
    await tester.pump();
    late.complete(cards());
    await tester.pumpAndSettle();
    expect(app.tonight.isEmpty, isTrue);
    expect(find.text('今晚候选'), findsNothing);
    expect(find.textContaining('晨间车站'), findsNothing);
    expect(find.byType(TonightButton), findsNWidgets(2));
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    app.dispose();
  });
}
