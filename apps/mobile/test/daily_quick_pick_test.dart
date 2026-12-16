import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:avera/core/app_state.dart';
import 'package:avera/core/models.dart';
import 'package:avera/widgets/daily_quick_pick.dart';
import 'package:avera/widgets/poster_card.dart';
import 'package:avera/widgets/tonight.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/testing.dart';

import 'tonight_test.dart' as tonight;

MediaItem film(int id) => MediaItem(id: id, canonicalKey: 'TEST-$id', number: 'TEST-$id', title: '第 $id 部');

int top(WidgetTester t) => t.widget<PosterCard>(find.byType(PosterCard)).item.id;

Future<void> step(WidgetTester t, Offset change) async {
  await t.drag(find.byType(PosterCard), change);
  await t.pumpAndSettle();
  expect(t.takeException(), isNull);
}

Future<void> undo(WidgetTester t) async {
  final icon = find.byTooltip('撤回上一部');
  await t.tap(icon.evaluate().isNotEmpty ? icon : find.text('撤回上一部'));
  await t.pumpAndSettle();
}

Future<AveraAppState> show(
  WidgetTester t, {
  double scale = 1,
  bool wide = false,
  List<int> selected = const [],
  bool openCover = false,
}) async {
  final calls = <http.Request>[];
  addTearDown(() {
    // A visible poster participates in foreground priority. No action on this
    // deck may save a title, signal dislike or initiate playback.
    for (final request in calls) {
      expect(request.url.path, '/api/v1/experience/focus');
      final window = jsonDecode(request.body) as Map<String, dynamic>;
      expect(window['playing'], isNot(true));
      expect(window['visible_ids'], everyElement(isIn([12, 13, 14])));
    }
  });
  final app = await tonight.stage(
    t,
    MockClient((r) async {
      calls.add(r);
      return http.Response('{"ok":true}', 200);
    }),
    scale: scale,
  );
  if (wide) t.view.physicalSize = const Size(640, 320);
  final ctx = t.element(find.byType(TonightButton).first);
  for (final id in selected) {
    expect(app.tonight.add(id), isTrue);
  }
  showDailyQuickPick(ctx, [film(0), film(12), film(12), film(13), film(14)], (item) {
    if (openCover) {
      Navigator.of(
        ctx,
      ).push(MaterialPageRoute<void>(builder: (_) => const Scaffold(body: Text('SAFE NEXT PAGE'))));
    }
  });
  await t.pumpAndSettle();
  expect(t.takeException(), isNull);
  expect(top(t), 12);
  return app;
}

void main() {
  testWidgets('Daily accepts a single left swipe, skips right and restores only the new choice', (t) async {
    final app = await show(t);
    await step(t, const Offset(-190, 5));
    expect(top(t), 13);
    expect(app.tonight.ids, [12]);
    await step(t, const Offset(190, 2));
    expect(top(t), 14);
    expect(app.tonight.ids, [12]);
    await undo(t);
    expect(top(t), 13);
    expect(app.tonight.ids, [12]);
    await undo(t);
    expect(top(t), 12);
    expect(app.tonight.isEmpty, isTrue);
    await t.pumpWidget(const SizedBox());
    // Deliver the 450 ms visibility event after the last card is detached.
    await t.pump(const Duration(milliseconds: 450));
    await t.pumpAndSettle();
  });
  testWidgets('Undo does not delete a previous choice or a selection added again', (t) async {
    final app = await show(t, selected: [12], scale: 1.35);
    await step(t, const Offset(-167, 7));
    await undo(t);
    expect(app.tonight.ids, [12]);
    await step(t, const Offset(-167, 7));
    await step(t, const Offset(-167, 7));
    expect(app.tonight.ids, [12, 13]);
    app.tonight.remove(13);
    app.tonight.add(13);
    await t.pumpAndSettle();
    await undo(t);
    expect(top(t), 13);
    expect(app.tonight.ids, [12, 13]);
    await t.pumpWidget(const SizedBox());
    // Deliver the 450 ms visibility event after the last card is detached.
    await t.pump(const Duration(milliseconds: 450));
    await t.pumpAndSettle();
  });
  testWidgets('Vertical glance never submits a decision and stops at each boundary', (t) async {
    final app = await show(t, wide: true, scale: 1.4);
    for (final y in [152, -136, -136, -148, 148]) {
      await step(t, Offset(0, y.toDouble()));
      expect(app.tonight.isEmpty, isTrue);
    }
    expect(top(t), 13);
    await step(t, const Offset(-171, 0));
    expect(top(t), 14);
    expect(app.tonight.ids, [13]);
    await undo(t);
    expect(top(t), 13);
    expect(app.tonight.isEmpty, isTrue);
    await t.pumpWidget(const SizedBox());
    // Deliver the 450 ms visibility event after the last card is detached.
    await t.pump(const Duration(milliseconds: 450));
    await t.pumpAndSettle();
  });
  testWidgets('Capacity keeps card in place, finishing the deck offers a real undo', (t) async {
    final app = await show(t, selected: List.generate(24, (i) => i + 41));
    await step(t, const Offset(-177, 0));
    expect(top(t), 12);
    expect(app.tonight.count, 24);
    for (var n = 0; n < 3; n++) {
      await step(t, const Offset(177, 0));
    }
    expect(find.byType(PosterCard), findsNothing);
    await undo(t);
    expect(top(t), 14);
    expect(app.tonight.count, 24);
    await t.pumpWidget(const SizedBox());
    // Deliver the 450 ms visibility event after the last card is detached.
    await t.pump(const Duration(milliseconds: 450));
    await t.pumpAndSettle();
  });
  testWidgets('Switching identity when no film is selected clears the deck', (t) async {
    final app = await show(t);
    app.api.token = 'new-fixture-session';
    app.bumpRefresh();
    await t.pumpAndSettle();
    expect(find.byType(PosterCard), findsNothing);
    expect(find.byType(TonightButton), findsNWidgets(2));
    expect(t.takeException(), isNull);
  });
  testWidgets('Switching while covered removes only the chooser', (t) async {
    final app = await show(t, openCover: true, selected: [12]);
    await t.tap(find.byType(PosterCard));
    await t.pumpAndSettle();
    expect(find.text('SAFE NEXT PAGE'), findsOneWidget);
    app.connected = false;
    app.bumpRefresh();
    await t.pumpAndSettle();
    expect(app.tonight.isEmpty, isTrue);
    expect(find.text('SAFE NEXT PAGE'), findsOneWidget);
    Navigator.of(t.element(find.text('SAFE NEXT PAGE'))).pop();
    await t.pumpAndSettle();
    expect(find.byType(PosterCard), findsNothing);
    expect(find.byType(TonightButton), findsNWidgets(2));
    expect(t.takeException(), isNull);
  });
}
