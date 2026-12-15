import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/saved_range.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

void main() {
  test(
    'The server must echo the precise cut, both times and a valid playlist',
    () async {
      final posts = <Map<String, dynamic>>[];
      final api =
          AveraApiClient(
              httpClient: MockClient((r) async {
                expect(r.method, 'POST');
                expect(r.url.path, '/api/v1/memories/12/bookmarks');
                posts.add(jsonDecode(r.body) as Map<String, dynamic>);
                return http.Response.bytes(
                  utf8.encode(
                    jsonEncode({
                      'ok': true,
                      'created': false,
                      'kind': 'segment',
                      'id': 31,
                      'playlist_id': posts.length == 1 ? 0 : 76,
                      'name': '晚间片段',
                      'source_id': posts.length == 2 ? 53 : 52,
                      'ms': 12450,
                      'end_ms': posts.length == 3 ? 24124 : 24125,
                    }),
                  ),
                  200,
                  headers: {'content-type': 'application/json'},
                );
              }),
            )
            ..activeBase = 'http://fixture.invalid'
            ..token = 'fixture';
      Future<SavedRangeOutcome> save() => saveRangeBookmark(
        api: api,
        itemId: 12,
        kind: 'segment',
        sourceId: 52,
        startMs: 12450,
        endMs: 24125,
        isAlive: () => true,
      );
      for (var i = 1; i <= 3; i++) {
        expect((await save()).isOk, isFalse);
      }
      final last = await save();
      expect(last.result?.created, isFalse);
      expect(last.result?.confirmationMessage, contains('晚间片段'));
      expect(posts.length, 4);
      expect(posts.first, {
        'kind': 'segment',
        'source_id': 52,
        'start_ms': 12450,
        'end_ms': 24125,
      });
      expect(parseSavedRangeSourceId('f01'), isNull);
      expect(parseSavedRangeSourceId('52'), isNull);
      expect(parseSavedRangeSourceId('f52'), 52);
      expect(parseClockInputToMs('1:03:54'), 3834000);
      expect(parseClockInputToMs('00:61'), isNull);
      expect(parseClockInputToMs('9000000000000000:10'), isNull);
    },
  );

  for (final scale in [1.0, 1.7]) {
    testWidgets(
      'Segment editor keeps precise time, rejects overflow and repeated taps at $scale',
      (tester) async {
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = const Size(360, 735);
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.view.resetPhysicalSize);
        final theme = AveraThemeController(initialKey: 'rose');
        final calls = <(int, int)>[];
        final response = Completer<SavedRangeOutcome>();
        await tester.pumpWidget(
          AveraThemeScope(
            controller: theme,
            child: MaterialApp(
              theme: theme.buildThemeData(),
              builder:
                  (context, child) => MediaQuery(
                    data: MediaQuery.of(
                      context,
                    ).copyWith(textScaler: TextScaler.linear(scale)),
                    child: child!,
                  ),
              home: Builder(
                builder:
                    (context) => Scaffold(
                      body: TextButton(
                        onPressed:
                            () => showSegmentBookmarkSheet(
                              context: context,
                              initialStartMs: 12450,
                              initialEndMs: 15250,
                              durationMs: 64000,
                              versionLabel: '加长版 · 一次非常遥远的远足',
                              readCurrentMs: () => 28000,
                              isAlive: () => true,
                              onSubmit: (a, b) {
                                calls.add((a, b));
                                return response.future;
                              },
                            ),
                        child: const Text('选择'),
                      ),
                    ),
              ),
            ),
          ),
        );
        await tester.tap(find.text('选择'));
        await tester.pumpAndSettle();
        expect(find.byType(TextField), findsNWidgets(2));
        await tester.enterText(find.byType(TextField).last, '02:03');
        await tester.pumpAndSettle();
        expect(find.textContaining('超过'), findsOneWidget);
        expect(calls, isEmpty);
        await tester.enterText(find.byType(TextField).last, '00:24');
        await tester.pumpAndSettle();
        final submit = find.text('确认收藏');
        await tester.ensureVisible(submit);
        await tester.pumpAndSettle();
        await tester.tap(submit);
        await tester.tap(submit);
        await tester.pump();
        expect(calls, [(12450, 24000)]);
        response.complete(const SavedRangeOutcome.error('请核对版本'));
        await tester.pumpAndSettle();
        expect(find.text('请核对版本'), findsOneWidget);
        expect(find.text('重试收藏'), findsOneWidget);
        expect(tester.takeException(), isNull);
        await tester.pumpWidget(const SizedBox.shrink());
      },
    );
  }
}
