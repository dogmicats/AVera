import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/library_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/personal_tags.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets('only personal tag IDs reach the library, even after changing account', (tester) async {
    var labels = <String>['雨后散步'];
    final writes = <Map<String, dynamic>>[];
    final waitForOld = Completer<void>();
    Map<String, String>? query;
    http.Response response(Object data, [int status = 200]) =>
        http.Response.bytes(utf8.encode(jsonEncode(data)), status,
            headers: {'content-type': 'application/json'});
    final uris = <Uri>[];
    final client = MockClient((req) async {
      uris.add(req.url);
      if (req.url.path == '/api/v1/catalog/items') {
        query = req.url.queryParameters;
        return response({'total': 0, 'items': []});
      }
      if (req.url.path == '/api/v1/memories/4/tags') {
        return response({'detail': 'denied'}, 403);
      }
      if (req.url.path == '/api/v1/memories/2/tags') {
        await waitForOld.future;
        return response({'items': [{'id': 3, 'name': '另一个人的标签'}]});
      }
      if (req.method == 'POST') {
        final data = jsonDecode(utf8.decode(req.bodyBytes)) as Map<String, dynamic>;
        writes.add(data);
        if (data['present'] == true) {
          labels.add(data['name'] as String);
        } else {
          labels.remove(data['name']);
        }
      }
      return response({
        'items': [for (var i = 0; i < labels.length; i++) {'id': i + 1, 'name': labels[i]}],
        'common': ['慢镜头', '雨后散步'],
      });
    });
    SharedPreferences.setMockInitialValues({});
    final storage = AveraStorage();
    await storage.init();
    final api = AveraApiClient(httpClient: client)
      ..lanUrl = 'http://fixture.invalid'
      ..activeBase = 'http://fixture.invalid'
      ..token = 'fixture';
    final theme = AveraThemeController(initialKey: 'rose');
    final app = AveraAppState(storage: storage, api: api, theme: theme)
      ..initialized = true
      ..connected = true
      ..username = 'fixture';
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(320, 1024);
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    PersonalTagItem? chosen;
    Future<void> pump(int id, [double scale = 1.0]) async {
      await tester.pumpWidget(AveraAppScope(
        state: app,
        child: AveraThemeScope(
          controller: theme,
          child: MaterialApp(
            theme: theme.buildThemeData(),
            home: MediaQuery(
              data: MediaQueryData(size: tester.view.physicalSize, textScaler: TextScaler.linear(scale)),
              child: id == 0
                  ? const LibraryPage(userTagId: 21, userTagName: '雨后散步')
                  : Scaffold(body: SingleChildScrollView(child: PersonalTagsSection(
                      itemId: id, onOpenTag: (tag) => chosen = tag,
                    ))),
            ),
          ),
        ),
      ));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
    }

    await pump(1, 1.8);
    expect(find.text('雨后散步'), findsOneWidget);
    await tester.tap(find.text('雨后散步'));
    expect(chosen?.id, 1);
    await tester.tap(find.text('我的标签 ＋'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('＋ 慢镜头'));
    await tester.pumpAndSettle();
    expect(writes.single, {'name': '慢镜头', 'present': true});
    await tester.enterText(find.byType(TextField), '半日闲');
    await tester.pump();
    await tester.tap(find.text('添加'));
    await tester.pumpAndSettle();
    expect(writes.last, {'name': '半日闲', 'present': true});
    await tester.tap(find.byIcon(Icons.close_rounded).last);
    await tester.pumpAndSettle();
    await tester.tap(find.text('确认移除'));
    await tester.pumpAndSettle();
    expect(writes.last, {'name': '半日闲', 'present': false});
    expect(tester.takeException(), isNull);

    await pump(2);
    labels = ['散场'];
    api.token = 'new-fixture';
    await pump(3);
    waitForOld.complete();
    await tester.pumpAndSettle();
    expect(find.text('另一个人的标签'), findsNothing);
    expect(find.text('散场'), findsOneWidget);
    await pump(4);
    expect(find.text('我的标签 ＋'), findsNothing);
    expect(find.text('散场'), findsNothing);

    await pump(0, 1.8);
    expect(query?['facet_kind'], 'user_tag_id');
    expect(query?['facet_name'], '21');
    for (final uri in uris) {
      expect(Uri.decodeFull(uri.toString()), isNot(contains('雨后散步')));
    }
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });
}
