import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/experience_focus.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/discover_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

http.Response _jsonResponse(
  Map<String, Object?> payload, {
  int statusCode = 200,
}) {
  return http.Response.bytes(
    utf8.encode(jsonEncode(payload)),
    statusCode,
    headers: <String, String>{
      'content-type': 'application/json; charset=utf-8',
    },
  );
}

http.Response _defaultStubResponse() {
  return _jsonResponse(<String, Object?>{
    'items': const <Object>[],
    'channels': const <Object>[],
    'tools': const <Object>[],
  });
}

String _ephemeralMarker(int index) {
  return <String>['placeholder', 'session', '$index'].join('-');
}

bool _isTombstonesGet(http.Request request) {
  return request.method.toUpperCase() == 'GET' &&
      request.url.path == '/api/v1/pool/tombstones';
}

class _TestHarness {
  _TestHarness({
    required this.api,
    required this.app,
  });

  final AveraApiClient api;
  final AveraAppState app;

  Future<void> dispose(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox.shrink());
    ExperienceFocusCoordinator.instance.syncSession(api: api, loggedIn: false);
    await tester.pump();
  }
}

Future<_TestHarness> _mountDiscover(
  WidgetTester tester,
  MockClientHandler handler,
) async {
  tester.view.physicalSize = const Size(390, 844);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);

  SharedPreferences.setMockInitialValues(<String, Object>{});
  final storage = AveraStorage();
  await storage.init();

  final client = MockClient(handler);
  final api = AveraApiClient(httpClient: client)
    ..lanUrl = 'https://example.invalid'
    ..activeBase = 'https://example.invalid'
    ..token = _ephemeralMarker(1);
  final theme = AveraThemeController(initialKey: 'rose');
  final app = AveraAppState(
    storage: storage,
    api: api,
    theme: theme,
  )
    ..initialized = true
    ..connected = true
    ..username = 'one'
    ..role = 'admin';

  await tester.pumpWidget(
    AveraAppScope(
      state: app,
      child: AveraThemeScope(
        controller: theme,
        child: MaterialApp(
          theme: theme.buildThemeData(),
          home: const DiscoverPage(initialTab: 5),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();

  return _TestHarness(api: api, app: app);
}

Future<void> _tapSkippedRecords(WidgetTester tester) async {
  final entry = find.text('已跳过记录');
  expect(entry, findsOneWidget);
  await tester.ensureVisible(entry);
  await tester.pumpAndSettle();
  await tester.tap(entry);
}

void main() {
  group('skipped records regression', () {
    testWidgets('shows empty state for valid empty items response', (
      WidgetTester tester,
    ) async {
      var tombstoneRequests = 0;
      final harness = await _mountDiscover(tester, (http.Request request) async {
        if (_isTombstonesGet(request)) {
          tombstoneRequests += 1;
          return _jsonResponse(<String, Object?>{
            'items': const <Object>[],
            'total': 0,
          });
        }
        return _defaultStubResponse();
      });

      try {
        tombstoneRequests = 0;
        await _tapSkippedRecords(tester);
        await tester.pumpAndSettle();

        expect(tombstoneRequests, 1);
        expect(find.textContaining('已跳过记录为空'), findsOneWidget);
        expect(find.textContaining('读取失败，请重试'), findsNothing);
        expect(find.textContaining('永久墓碑台账'), findsOneWidget);
      } finally {
        await harness.dispose(tester);
      }
    });

    testWidgets('shows retry error without fake empty state on 503', (
      WidgetTester tester,
    ) async {
      var tombstoneRequests = 0;
      final harness = await _mountDiscover(tester, (http.Request request) async {
        if (_isTombstonesGet(request)) {
          tombstoneRequests += 1;
          return _jsonResponse(
            <String, Object?>{'detail': 'service unavailable'},
            statusCode: 503,
          );
        }
        return _defaultStubResponse();
      });

      try {
        tombstoneRequests = 0;
        await _tapSkippedRecords(tester);
        await tester.pumpAndSettle();

        expect(tombstoneRequests, 1);
        expect(find.textContaining('读取失败，请重试'), findsAtLeastNWidgets(1));
        expect(find.textContaining('已跳过记录为空'), findsNothing);
        expect(find.textContaining('永久墓碑台账'), findsNothing);
      } finally {
        await harness.dispose(tester);
      }
    });

    testWidgets('renders synthetic canonical_key record on normal response', (
      WidgetTester tester,
    ) async {
      const syntheticKey = 'SYNTH-REC-001';
      var tombstoneRequests = 0;
      final harness = await _mountDiscover(tester, (http.Request request) async {
        if (_isTombstonesGet(request)) {
          tombstoneRequests += 1;
          return _jsonResponse(<String, Object?>{
            'items': <Map<String, Object?>>[
              <String, Object?>{
                'canonical_key': syntheticKey,
                'reason': 'manual_skip',
                'created_at': '2026-01-01T00:00:00Z',
              },
            ],
            'total': 1,
          });
        }
        return _defaultStubResponse();
      });

      try {
        tombstoneRequests = 0;
        await _tapSkippedRecords(tester);
        await tester.pumpAndSettle();

        expect(tombstoneRequests, 1);
        expect(find.textContaining(syntheticKey), findsAtLeastNWidgets(1));
        expect(find.textContaining('已跳过记录为空'), findsNothing);
        expect(find.textContaining('读取失败，请重试'), findsNothing);
        expect(find.textContaining('永久墓碑台账'), findsOneWidget);
      } finally {
        await harness.dispose(tester);
      }
    });

    testWidgets('ignores late response after session change', (
      WidgetTester tester,
    ) async {
      const staleKey = 'SYNTH-LATE-002';
      var armed = false;
      var tombstoneRequests = 0;
      final requestArrived = Completer<void>();
      final releaseResponse = Completer<http.Response>();

      final harness = await _mountDiscover(tester, (http.Request request) async {
        if (armed && _isTombstonesGet(request)) {
          tombstoneRequests += 1;
          if (tombstoneRequests == 1) {
            if (!requestArrived.isCompleted) {
              requestArrived.complete();
            }
            return releaseResponse.future;
          }
          return _jsonResponse(<String, Object?>{
            'items': const <Object>[],
            'total': 0,
          });
        }
        return _defaultStubResponse();
      });

      try {
        armed = true;
        await _tapSkippedRecords(tester);
        for (var i = 0; i < 10 && !requestArrived.isCompleted; i += 1) {
          await tester.pump(const Duration(milliseconds: 50));
        }
        expect(requestArrived.isCompleted, isTrue);
        await requestArrived.future;

        harness.api.token = _ephemeralMarker(2);
        harness.app.username = 'two';
        // ignore: invalid_use_of_protected_member
        harness.app.notifyListeners();
        await tester.pump();

        releaseResponse.complete(
          _jsonResponse(<String, Object?>{
            'items': <Map<String, Object?>>[
              <String, Object?>{
                'canonical_key': staleKey,
                'reason': 'manual_skip',
                'created_at': '2026-01-01T00:00:00Z',
              },
            ],
            'total': 1,
          }),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));

        expect(tombstoneRequests, greaterThanOrEqualTo(1));
        expect(find.textContaining(staleKey), findsNothing);
        expect(find.textContaining('永久墓碑台账'), findsNothing);
      } finally {
        if (!releaseResponse.isCompleted) {
          releaseResponse.complete(
            _jsonResponse(<String, Object?>{
              'items': const <Object>[],
              'total': 0,
            }),
          );
        }
        await harness.dispose(tester);
      }
    });
  });
}
