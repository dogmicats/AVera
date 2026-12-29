import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:avera/core/api_client.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() => SharedPreferences.setMockInitialValues({}));
  const draft = SelectionDraft(
    linkId: 'link-one',
    provider: 'service',
    folderKey: 'folder',
  );
  test('history review is distinct from ordinary confirmation', () {
    final item =
        SelectionPreviewItem.fromJson({
          'history_review': {
            'stage': 'queued',
            'observed_at': '2026-01-01T00:00:00Z',
          },
          'can_confirm': false,
        })!;
    expect(item.historyObservedAt, '2026-01-01T00:00:00Z');
    expect(item.canConfirm, false);
    expect(SelectionPreviewItem.fromJson({})!.historyObservedAt, isNull);
  });
  test('history confirm sends link and exact preview revision', () async {
    late Map body;
    final api = AveraApiClient(
      httpClient: MockClient((req) async {
        body = jsonDecode(req.body) as Map;
        return http.Response('{"created":true,"task":{"state":"queued"}}', 200);
      }),
    )..activeBase = 'http://localhost';
    await api.confirmDownloadSelection(draft, 'revision', confirmHistory: true);
    expect(body['link_id'], 'link-one');
    expect(body['folder_key'], 'folder');
    expect(body['plan_revision'], 'revision');
    expect(body['confirm_history'], true);
  });
  test(
    'unknown result is not replayed on WAN or after new client and folder',
    () async {
      var count = 0;
      final mock = MockClient((req) async {
        count++;
        throw const SocketException('lost reply');
      });
      AveraApiClient client() =>
          AveraApiClient(httpClient: mock)
            ..activeBase = 'http://lan'
            ..lanUrl = 'http://lan'
            ..wanUrl = 'http://wan'
            ..mode = 'auto';
      await expectLater(
        client().confirmDownloadSelection(draft, 'rev', confirmHistory: true),
        throwsA(anything),
      );
      const changed = SelectionDraft(
        linkId: 'link-one',
        provider: 'other',
        folderKey: 'new-folder',
      );
      await expectLater(
        client().confirmDownloadSelection(
          changed,
          'new-rev',
          confirmHistory: true,
        ),
        throwsA(anything),
      );
      expect(count, 1);
    },
  );
  test('concurrent confirmation of the same link sends once', () async {
    var count = 0;
    final gate = Completer<void>();
    final api = AveraApiClient(
      httpClient: MockClient((req) async {
        count++;
        await gate.future;
        return http.Response('{"created":true,"task":{"state":"queued"}}', 200);
      }),
    )..activeBase = 'http://localhost';
    final first = api.confirmDownloadSelection(
      draft,
      'revision',
      confirmHistory: true,
    );
    final second = api.confirmDownloadSelection(
      draft,
      'revision',
      confirmHistory: true,
    );
    await expectLater(second, throwsStateError);
    gate.complete();
    await first;
    expect(count, 1);
  });
  test('uncertain lock is isolated by account and clearable after manual check', () async {
    var count = 0;
    final mock = MockClient((req) async {
      count++;
      if (count == 1) throw const SocketException('lost reply');
      return http.Response('{"created":true,"task":{"state":"queued"}}', 200);
    });
    final userA = AveraApiClient(httpClient: mock)
      ..activeBase = 'http://localhost'
      ..token = 'tok-a';
    final userB = AveraApiClient(httpClient: mock)
      ..activeBase = 'http://localhost'
      ..token = 'tok-b';
    await expectLater(userA.confirmDownloadSelection(draft, 'rev-1'), throwsA(anything));
    // Account B is unaffected by Account A's uncertain lock.
    await userB.confirmDownloadSelection(draft, 'rev-b');
    expect(count, 2);
    // Account A remains blocked until explicitly cleared after verifying download center.
    await expectLater(userA.confirmDownloadSelection(draft, 'rev-2'), throwsStateError);
    await userA.clearUncertainDownloadLink('link-one');
    await userA.confirmDownloadSelection(draft, 'rev-2');
    expect(count, 3);
  });
}
