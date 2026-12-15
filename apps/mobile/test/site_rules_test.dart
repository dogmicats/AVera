import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/site_rules.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

http.Response _json(Map<String, dynamic> input) => http.Response.bytes(
  utf8.encode(jsonEncode(input)),
  200,
  headers: {'content-type': 'application/json'},
);

Future<AveraAppState> _boot(
  WidgetTester tester,
  Future<http.Response> Function(http.Request) reply, {
  bool admin = true,
  String group = '短剧',
  String focus = 'drama.recent',
}) async {
  SharedPreferences.setMockInitialValues({});
  final storage = AveraStorage();
  await storage.init();
  final api =
      AveraApiClient(httpClient: MockClient(reply))
        ..lanUrl = 'http://fixture.invalid'
        ..activeBase = 'http://fixture.invalid'
        ..token = 'fixture';
  final theme = AveraThemeController(initialKey: 'rose');
  final app =
      AveraAppState(storage: storage, api: api, theme: theme)
        ..initialized = true
        ..connected = true
        ..username = 'sample'
        ..role = admin ? 'admin' : 'viewer';
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(320, 1080);
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  await tester.pumpWidget(
    AveraAppScope(
      state: app,
      child: AveraThemeScope(
        controller: theme,
        child: MaterialApp(
          theme: ThemeData.dark(),
          home: MediaQuery(
            data: MediaQueryData(
              size: tester.view.physicalSize,
              textScaler: TextScaler.linear(1.4),
            ),
            child: SiteRulesPage(group: group, focus: focus),
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return app;
}

Map<String, dynamic> _reply({bool installed = false, bool offer = false}) {
  final row = {
    'id': 'drama.recent',
    'name': '示例剧场',
    'uses': ['短剧追更'],
    'base': installed ? 'installed' : 'builtin',
    'origin': installed ? 'https://new.example' : 'https://old.example',
    'version': installed ? 2 : 1,
    'installed': installed,
    'previous_version': 1,
    'previous_origin': 'https://old.example',
    'bundled': true,
    'can_rollback': installed,
    'builtin_origin': 'https://old.example',
    'note': '修复站点迁址后的选集和翻页。',
    'author': '一位维护者',
    'fingerprint': 'a' * 64,
  };
  return {
    'items': [row],
    'pending': [
      if (offer && !installed)
        {
          ...row,
          'from_origin': 'https://old.example',
          'from_version': 1,
          'origin': 'https://new.example',
          'digest': 'b' * 64,
          'version': 2,
          'via': '离线包',
          'probe': '/series/',
          'changes': ['访问路径', '页面识别'],
          'routes': {'/archives/': '/recent/'},
          'markers': {'old-grid': 'updated-grid'},
        },
    ],
    'message': '',
    'feeds': [],
    'offers': [],
    'issues': [],
  };
}

Future<void> _press(WidgetTester tester, String text) async {
  final finder = find.text(text).first;
  await tester.ensureVisible(finder);
  await tester.pumpAndSettle();
  await tester.tap(finder);
  await tester.pumpAndSettle();
  expect(tester.takeException(), isNull);
}

void main() {
  testWidgets('Last active filter remains visible after proposals disappear', (
    tester,
  ) async {
    await tester.binding.setSurfaceSize(const Size(320, 800));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    await _boot(
      tester,
      (req) async => _json(_reply(offer: true)),
      group: '全部',
      focus: '',
    );
    await _press(tester, '已调整');
    expect(find.text('查看修订'), findsNothing);
    expect(find.text('没有符合条件的站点。'), findsOneWidget);
    expect(find.text('已调整').hitTestable(), findsOneWidget);
    expect(find.text('全部').hitTestable(), findsOneWidget);
    await _press(tester, '全部');
    expect(find.text('查看修订'), findsOneWidget);
  });

  testWidgets(
    'Adjusted shows earlier decisions and hides untouched proposals',
    (tester) async {
      final data = _reply(offer: true);
      final items = data['items'] as List;
      final pending = data['pending'] as List;
      items.add({
        ...items.first as Map<String, Object>,
        'id': 'drama.returning',
        'name': '刚刚退回',
        'can_rollback': true,
      });
      pending.add({
        ...pending.first as Map<String, Object>,
        'id': 'drama.returning',
        'name': '刚刚退回',
        'digest': 'd' * 64,
      });
      await _boot(tester, (req) async => _json(data), group: '已调整', focus: '');
      expect(find.textContaining('示例剧场'), findsNothing);
      expect(find.textContaining('刚刚退回'), findsNWidgets(2));
      expect(find.text('查看修订'), findsOneWidget);
    },
  );

  testWidgets('A viewer cannot use site management or trigger checks', (
    tester,
  ) async {
    var calls = 0;
    await _boot(tester, (req) async {
      calls++;
      return _json(_reply());
    }, admin: false);
    expect(calls, 0);
    expect(find.text('检查更新'), findsNothing);
    expect(find.text('请用管理员账号登录。'), findsOneWidget);
  });
  testWidgets(
    'Preview, explicit signed decision and offline undo use separate requests',
    (tester) async {
      final actions = <String>[];
      await _boot(tester, (req) async {
        if (req.method == 'GET') return _json(_reply());
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        if (req.url.path.endsWith('/check')) {
          actions.add('check');
          return _json(_reply(offer: true));
        }
        expect(req.url.path, '/api/v1/site-rules/decide');
        final action = body['action'] as String;
        actions.add(action);
        expect(body['site'], 'drama.recent');
        if (action == 'rollback') {
          expect(body['base'], 'installed');
          return _json(_reply());
        }
        expect(body['digest'], 'b' * 64);
        expect(body['fingerprint'], 'a' * 64);
        return _json(_reply(offer: true, installed: action == 'apply'));
      });
      await _press(tester, '检查更新');
      await _press(tester, '查看修订');
      expect(actions, ['check']);
      expect(find.text('访问路径 · /archives/ → /recent/'), findsOneWidget);
      expect(find.text('页面标记 · old-grid → updated-grid'), findsOneWidget);
      await _press(tester, '仅试读');
      await _press(tester, '试读并更新');
      await _press(tester, '退回 v1');
      expect(actions, ['check', 'test', 'apply']);
      await _press(tester, '确认退回 v1');
      expect(actions, ['check', 'test', 'apply', 'rollback']);
      expect(find.text('内置'), findsOneWidget);
    },
  );
  testWidgets(
    'Changed input and a late response from the previous account cannot confirm a new address',
    (tester) async {
      final delayed = Completer<http.Response>();
      int previews = 0;
      final app = await _boot(tester, (req) async {
        if (req.method == 'GET') return _json(_reply());
        final input = jsonDecode(req.body);
        expect(input.containsKey('receipt'), isFalse);
        if (++previews == 2) return delayed.future;
        return _json({
          ..._reply(),
          'trial': {
            'id': 'drama.recent',
            'origin': input['origin'],
            'base': 'builtin',
            'message': '读到 5 条',
            'receipt': 'c' * 32,
          },
        });
      });
      await _press(tester, '更换域名');
      await tester.enterText(find.byType(TextField), 'good.example');
      await tester.pumpAndSettle();
      await _press(tester, '试读新地址');
      expect(find.text('确认换址'), findsOneWidget);
      await tester.enterText(find.byType(TextField), 'later.example');
      await tester.pumpAndSettle();
      expect(find.text('确认换址'), findsNothing);
      await _press(tester, '试读新地址');
      app.role = 'viewer';
      app.bumpRefresh();
      await tester.pumpAndSettle();
      delayed.complete(_json(_reply()));
      await tester.pumpAndSettle();
      expect(find.text('示例剧场'), findsNothing);
      expect(find.text('检查更新'), findsNothing);
    },
  );
}
