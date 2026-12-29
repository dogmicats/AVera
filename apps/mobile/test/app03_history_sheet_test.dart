import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/stored_links.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets('history requires explicit review and double tap submits once', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final storage = AveraStorage();
    await storage.init();
    final submitted = <Map<String, dynamic>>[];
    final receipt = Completer<void>();
    var preflight = true;
    var failNext = false;
    http.Response reply(Object value) => http.Response.bytes(
          utf8.encode(jsonEncode(value)), 200,
          headers: {'content-type': 'application/json'},
        );
    final client = MockClient((request) async {
      switch (request.url.path) {
        case '/api/v1/downloads/choices':
          return reply({
            'services': [{'id': 'service', 'name': '测试服务'}],
            'link_shelf': true,
          });
        case '/api/v1/downloads/links/list':
          return reply({
            'items': [{'id': 'fixture-link', 'title': '测试记录', 'protocol': 'magnet', 'submitted': false}],
            'total': 1,
          });
        case '/api/v1/downloads/preview':
          return reply({
            'items': [{
              'title': '测试记录', 'provider': 'service', 'service': '测试服务',
              'folder': '测试目录', 'folder_key': 'folder-a', 'revision': 'revision-a',
              'can_confirm': false, 'existing': false,
              'note': '旧记录无法证明是否已发送',
              'history_review': {'stage': 'queued', 'observed_at': '2026-01-01T00:00:00Z'},
            }],
          });
        case '/api/v1/downloads/selections':
          if (preflight) {
            preflight = false;
            return http.Response('server error', 500);
          }
          if (failNext) {
            failNext = false;
            return http.Response('server error', 500);
          }
          submitted.add(jsonDecode(utf8.decode(request.bodyBytes)) as Map<String, dynamic>);
          await receipt.future;
          return reply({'created': true, 'task': {'state': 'queued'}});
        default:
          fail('Unexpected request: ${request.url.path}');
      }
    });
    final api = AveraApiClient(httpClient: client)
      ..activeBase = 'http://fixture.invalid'
      ..token = 'fixture';
    await expectLater(api.confirmDownloadSelection(const SelectionDraft(linkId: 'fixture-link', provider: 'service', useRoute: false), 'revision-a'), throwsA(anything));
    final theme = AveraThemeController(initialKey: 'rose');
    final app = AveraAppState(storage: storage, api: api, theme: theme)
      ..initialized = true
      ..connected = true
      ..role = 'admin'
      ..username = 'fixture';
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 844);
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(AveraAppScope(
      state: app,
      child: AveraThemeScope(controller: theme, child: MaterialApp(
        theme: theme.buildThemeData(), home: const StoredLinksPage(),
      )),
    ));
    await tester.pumpAndSettle();
    await tester.tap(find.text('预览下载'));
    await tester.pumpAndSettle();
    expect(find.textContaining('上次提交结果未明'), findsOneWidget);
    await tester.tap(find.text('我已核对，解除限制'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('取消').last);
    await tester.pumpAndSettle();
    expect(await api.isUncertainDownloadLink('fixture-link'), isTrue);
    expect(submitted, isEmpty);
    await tester.tap(find.text('我已核对，解除限制'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('已核对，解除限制'));
    await tester.pumpAndSettle();
    expect(await api.isUncertainDownloadLink('fixture-link'), isFalse);
    expect(submitted, isEmpty);
    expect(find.textContaining('旧记录观察时间'), findsOneWidget);
    expect(find.textContaining('旧记录服务及目录：未知'), findsOneWidget);
    final confirm = find.widgetWithText(FilledButton, '确认重新加入这一条');
    expect(tester.widget<FilledButton>(confirm).onPressed, isNull);
    expect(submitted, isEmpty);
    await tester.ensureVisible(find.text('我已核对旧记录，需要重新发送这一条'));
    await tester.tap(find.text('我已核对旧记录，需要重新发送这一条'));
    await tester.pump();
    expect(tester.widget<FilledButton>(confirm).onPressed, isNotNull);
    failNext = true;
    await tester.tap(confirm);
    await tester.pumpAndSettle();
    expect(find.textContaining('上次提交结果未明'), findsOneWidget);
    expect(await api.isUncertainDownloadLink('fixture-link'), isTrue);
    expect(submitted, isEmpty);
    await tester.tap(find.text('我已核对，解除限制'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('已核对，解除限制'));
    await tester.pumpAndSettle();
    expect(await api.isUncertainDownloadLink('fixture-link'), isFalse);
    expect(submitted, isEmpty);
    final location = tester.getCenter(confirm);
    await tester.tapAt(location);
    await tester.tapAt(location);
    for (var i = 0; i < 10 && submitted.isEmpty; i++) {
      await tester.pump(const Duration(milliseconds: 20));
    }
    expect(submitted, hasLength(1));
    expect(submitted.single['link_id'], 'fixture-link');
    expect(submitted.single['plan_revision'], 'revision-a');
    expect(submitted.single['folder_key'], 'folder-a');
    expect(submitted.single['confirm_history'], true);
    receipt.complete();
    await tester.pumpAndSettle();
    expect(submitted, hasLength(1));
    expect(tester.takeException(), isNull);
  });
}
