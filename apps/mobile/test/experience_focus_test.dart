import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/experience_focus.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

void main() {
  testWidgets(
    'playing, hide, return and switch account keep distinct focus order',
    (tester) async {
      final paths = <String>[];
      final sent = <Map<String, dynamic>>[];
      final first = Completer<http.Response>();
      final httpClient = MockClient((request) async {
        paths.add(request.url.path);
        sent.add(jsonDecode(request.body) as Map<String, dynamic>);
        if (sent.length == 1) return first.future;
        return http.Response('{"ok":true}', 200);
      });
      final api =
          AveraApiClient(httpClient: httpClient)
            ..lanUrl = 'http://fixture.invalid'
            ..activeBase = 'http://fixture.invalid'
            ..token = 'first';
      final focus = ExperienceFocusCoordinator.instance;
      final player = Object();
      final detail = Object();
      Future<void> settle() async {
        await tester.pump(const Duration(milliseconds: 500));
        await tester.pump();
      }

      await tester.pumpWidget(const SizedBox.shrink());
      focus.syncSession(api: api, loggedIn: true);
      focus.didChangeAppLifecycleState(AppLifecycleState.resumed);
      try {
        focus.setDetailFocus(
          token: detail,
          itemId: 7,
          sessionKey: api.sessionKey,
        );
        focus.setPlayerFocus(
          token: player,
          activeId: 9,
          sessionKey: api.sessionKey,
        );
        await settle();
        expect(sent.single['active_id'], 9);
        expect(sent.single['playing'], true);
        final view = sent.single['view_id'];
        focus.didChangeAppLifecycleState(AppLifecycleState.paused);
        focus.didChangeAppLifecycleState(AppLifecycleState.hidden);
        await settle();
        expect(sent.length, 2);
        expect(sent.last['active_id'], isNull);
        expect(sent.last['visible_ids'], isEmpty);
        expect(paths, everyElement('/api/v1/experience/focus'));
        focus.didChangeAppLifecycleState(AppLifecycleState.resumed);
        await settle();
        expect(sent.last['playing'], true);
        expect(sent.last['active_id'], 9);
        first.complete(http.Response('{"ok":true}', 200));
        await tester.pump();
        focus.clearPlayerFocus(player);
        await settle();
        expect(sent.last['active_id'], 7);
        expect(sent.last['playing'], false);
        expect(sent.length, 4);
        expect(sent.map((r) => r['view_id']).toSet(), {view});
        final seq = sent.map((r) => r['sequence'] as int).toList();
        expect(seq.first, greaterThan(0));
        for (var i = 1; i < seq.length; i++) {
          expect(seq[i], greaterThan(seq[i - 1]));
        }
        api.token = 'second';
        focus.syncSession(api: api, loggedIn: true);
        await settle();
        expect(sent.length, 4);
        focus.setDetailFocus(
          token: Object(),
          itemId: 11,
          sessionKey: api.sessionKey,
        );
        await settle();
        expect(sent.last['view_id'], isNot(view));
        expect(sent.last['active_id'], 11);
        expect(sent.last['visible_ids'], isEmpty);
        expect(paths, everyElement('/api/v1/experience/focus'));
      } finally {
        if (!first.isCompleted) first.complete(http.Response('{}', 200));
        focus.syncSession(api: api, loggedIn: false);
        focus.didChangeAppLifecycleState(AppLifecycleState.resumed);
        await tester.pump();
        httpClient.close();
      }
    },
  );
}
