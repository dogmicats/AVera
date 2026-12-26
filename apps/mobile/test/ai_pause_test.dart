import 'dart:convert';
import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/tools_settings_pages.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

http.Response _json(Map<String, dynamic> body, {int status = 200}) =>
    http.Response(jsonEncode(body), status, headers: const {'content-type': 'application/json; charset=utf-8'});

Future<void> _pumpFrames(WidgetTester tester, [int count = 6]) async {
  for (var i = 0; i < count; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

void main() {
  testWidgets('AI pause switch sends query parameter and reflects server state', (tester) async {
    tester.view.physicalSize = const Size(390, 920);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    SharedPreferences.setMockInitialValues(<String, Object>{});
    FlutterSecureStorage.setMockInitialValues(<String, String>{});

    const base = 'http://127.0.0.1:18080';
    final cfg = <String, dynamic>{'base_url': '', 'model': 'sample', 'daily_backfill_item_limit': 12, 'paused': false, 'window_start_hour': 0, 'window_end_hour': 24};
    final pauseQueries = <String?>[];
    var rejectPause = false;

    final api = AveraApiClient(
      httpClient: MockClient((r) async {
        if (r.url.path == '/api/user/ai/config') {
          if (r.method == 'PUT') {
            cfg.addAll(jsonDecode(r.body) as Map<String, dynamic>);
          }
          return _json({'ok': true, 'config': Map<String, dynamic>.from(cfg)});
        }
        if (r.method == 'POST' && r.url.path == '/api/v1/llm/pause') {
          final q = r.url.queryParameters['paused'];
          pauseQueries.add(q);
          if (rejectPause) {
            return _json({'ok': false, 'error': 'forbidden'}, status: 403);
          }
          final nextPaused = q == null ? true : q.toLowerCase() == 'true';
          cfg['paused'] = nextPaused;
          return _json({'ok': true, 'paused': nextPaused});
        }
        return _json(const <String, dynamic>{});
      }),
    )
      ..lanUrl = base
      ..activeBase = base
      ..token = 'tok-admin';

    final store = AveraStorage();
    await store.init();
    final theme = AveraThemeController(initialKey: 'rose');
    final app = AveraAppState(storage: store, api: api, theme: theme)
      ..initialized = true
      ..connected = true
      ..role = 'admin';

    Future<void> mountPage() async {
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      await tester.pumpWidget(
        AveraAppScope(
          state: app,
          child: AveraThemeScope(
            controller: theme,
            child: MaterialApp(theme: theme.buildThemeData(), home: const AiWarmupSettingsPage()),
          ),
        ),
      );
      await _pumpFrames(tester);
    }

    Future<void> tapControl(Finder target) async {
      await tester.ensureVisible(target);
      await tester.pump();
      await tester.tap(target);
      await _pumpFrames(tester);
    }

    final pauseTile = find.widgetWithText(SwitchListTile, '全局紧急暂停 AI 自动任务');
    final saveBtn = find.text('保存 AI 配置');
    const okTip = 'AI 配置与暂停状态已保存并核验生效';

    Future<void> saveAndVerify(bool wantPaused, String wantQuery) async {
      await tapControl(saveBtn);
      expect(pauseQueries.last, wantQuery);
      expect(cfg['paused'], wantPaused);
      expect(find.text(okTip), findsOneWidget);
      await mountPage();
      expect(tester.widget<SwitchListTile>(pauseTile).value, wantPaused);
    }

    await mountPage();
    expect(tester.widget<SwitchListTile>(pauseTile).value, isFalse);
    await saveAndVerify(false, 'false');

    await tapControl(pauseTile);
    await saveAndVerify(true, 'true');

    await tapControl(pauseTile);
    await saveAndVerify(false, 'false');

    rejectPause = true;
    await tapControl(pauseTile);
    await tapControl(saveBtn);
    expect(pauseQueries, ['false', 'true', 'false', 'true']);
    expect(cfg['paused'], isFalse);
    expect(find.text(okTip), findsNothing);
    expect(find.textContaining('保存配置失败'), findsOneWidget);

    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    app.dispose();
    theme.dispose();
  });
}
