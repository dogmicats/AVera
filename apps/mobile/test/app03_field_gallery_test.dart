import 'dart:convert';
import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/field_refresh_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/visual_gallery.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  Future<Widget> setup(
    http.Client client,
    Widget child, {
    String role = 'admin',
  }) async {
    SharedPreferences.setMockInitialValues({});
    final storage = AveraStorage();
    await storage.init();
    final api =
        AveraApiClient(httpClient: client)
          ..activeBase = 'http://fixture.invalid'
          ..token = 'fixture';
    final theme = AveraThemeController(initialKey: 'rose');
    final app =
        AveraAppState(storage: storage, api: api, theme: theme)
          ..connected = true
          ..initialized = true
          ..role = role
          ..username = 'fixture';
    return AveraAppScope(
      state: app,
      child: AveraThemeScope(
        controller: theme,
        child: MaterialApp(theme: theme.buildThemeData(), home: child),
      ),
    );
  }

  http.Response reply(Object value, [int status = 200]) => http.Response.bytes(
    utf8.encode(jsonEncode(value)),
    status,
    headers: {'content-type': 'application/json'},
  );

  testWidgets(
    'field preview does not write; only selected candidate is committed',
    (t) async {
      final writes = <Map>[];
      final client = MockClient((req) async {
        final body = jsonDecode(req.body) as Map;
        if (req.url.path.endsWith('scrape-preview'))
          return reply({
            'preview_id': 'token',
            'lines': [
              {
                'field': 'title',
                'current': '旧标题',
                'candidate': '新标题',
                'source': '样本',
                'reason': '',
              },
            ],
          });
        writes.add(body);
        return reply({
          'ok': true,
          'changed': ['title'],
        });
      });
      await t.pumpWidget(
        await setup(client, const FieldRefreshPage(itemId: 7)),
      );
      await t.tap(find.text('标题'));
      await t.pump();
      await t.ensureVisible(find.text('查询并预览'));
      await t.tap(find.text('查询并预览'));
      await t.pumpAndSettle();
      expect(find.text('新标题'), findsOneWidget);
      expect(writes, isEmpty);
      await t.ensureVisible(find.text('应用此字段'));
      await t.tap(find.text('应用此字段'));
      await t.pump();
      await t.ensureVisible(find.text('确认保存所选 1 项'));
      await t.tap(find.text('确认保存所选 1 项'));
      await t.pumpAndSettle();
      expect(writes.single, {
        'fields': ['title'],
        'preview_id': 'token',
      });
    },
  );

  testWidgets('empty preview and non-admin never show saved', (t) async {
    var calls = 0;
    final client = MockClient((req) async {
      calls++;
      return reply({'preview_id': '', 'lines': []});
    });
    await t.pumpWidget(await setup(client, const FieldRefreshPage(itemId: 7)));
    await t.tap(find.text('标题'));
    await t.pump();
    await t.ensureVisible(find.text('查询并预览'));
    await t.tap(find.text('查询并预览'));
    await t.pumpAndSettle();
    expect(find.textContaining('现有资料未更改'), findsOneWidget);
    expect(find.textContaining('已保存'), findsNothing);
    await t.pumpWidget(
      await setup(client, const FieldRefreshPage(itemId: 7), role: 'viewer'),
    );
    await t.pumpAndSettle();
    expect(find.textContaining('没有管理权限'), findsOneWidget);
    expect(calls, 1);
  });

  testWidgets('gallery falls back only for 404', (t) async {
    for (final status in [404, 500]) {
      final client = MockClient(
        (_) async => reply({'detail': 'unavailable'}, status),
      );
      await t.pumpWidget(
        await setup(
          client,
          Scaffold(body: VisualGallery(legacy: () => const Text('经典频道'))),
        ),
      );
      await t.pumpAndSettle();
      expect(find.text('经典频道'), status == 404 ? findsOneWidget : findsNothing);
      if (status == 500) {
        expect(find.textContaining('画廊加载失败'), findsOneWidget);
        await t.tap(find.text('打开原视觉频道'));
        await t.pumpAndSettle();
        expect(find.text('经典频道'), findsOneWidget);
      }
      await t.pumpWidget(const SizedBox.shrink());
    }
  });

  testWidgets('gallery combines included and excluded terms', (t) async {
    final requests = <Map>[];
    final client = MockClient((req) async {
      requests.add(jsonDecode(req.body) as Map);
      return reply({
        'sections': [],
        'photos': [],
        'terms': [
          {'id': 'rain', 'name': '雨天', 'group': 'scene'},
          {'id': 'sun', 'name': '晴天', 'group': 'scene'},
          {'id': 'coat', 'name': '外套', 'group': 'outfit'},
        ],
        'message': '暂无',
        'total': 0,
        'more': false,
      });
    });
    await t.pumpWidget(
      await setup(
        client,
        Scaffold(body: VisualGallery(legacy: () => const Text('经典频道'))),
      ),
    );
    await t.pumpAndSettle();
    for (final label in ['精选', '我的', '场景', '穿搭', '外观', '状态', '动作', '视角']) {
      expect(find.text(label), findsOneWidget);
    }
    await t.ensureVisible(find.text('雨天'));
    await t.tap(find.text('雨天'));
    await t.pump();
    await t.ensureVisible(find.text('外套'));
    await t.tap(find.text('外套'));
    await t.pump();
    await t.ensureVisible(find.text('晴天'));
    await t.longPress(find.text('晴天'));
    await t.pump();
    await t.ensureVisible(find.text('查看结果'));
    await t.tap(find.text('查看结果'));
    await t.pumpAndSettle();
    final q = requests.last['query'] as Map;
    expect(
      q['groups'],
      containsAll([
        ['rain'],
        ['coat'],
      ]),
    );
    expect(q['exclude'], ['sun']);
  });

  testWidgets('gallery resolves photo tags for feedback', (t) async {
    final actions = <Map>[];
    final client = MockClient((req) async {
      final body = jsonDecode(req.body) as Map;
      if (req.url.path.endsWith('/manage')) {
        actions.add(body);
        return reply({'ok': true, 'message': '已更新'});
      }
      return reply({
        'sections': [],
        'photos': [
          {
            'id': 'photo-1',
            'url': '',
            'tags': ['rain'],
            'marks': [],
            'liked': false,
          },
        ],
        'terms': [
          {
            'id': 'rain',
            'name': '雨天',
            'group': 'scene',
            'markable': true,
            'person': false,
          },
        ],
        'message': '',
        'total': 1,
        'more': false,
      });
    });
    await t.pumpWidget(
      await setup(
        client,
        Scaffold(body: VisualGallery(legacy: () => const Text('经典频道'))),
      ),
    );
    await t.pumpAndSettle();
    await t.tap(find.text('查看结果'));
    await t.pumpAndSettle();
    await t.ensureVisible(find.byKey(const ValueKey('gallery-photo-photo-1')));
    await t.longPress(find.byKey(const ValueKey('gallery-photo-photo-1')));
    await t.pumpAndSettle();
    expect(find.text('雨天：识别不对'), findsOneWidget);
    await t.tap(find.text('雨天：以后少推荐'));
    await t.pumpAndSettle();
    expect(actions.single['op'], 'reduce');
    expect(actions.single['term'], 'rain');
    expect(actions.single['value'], true);
  });
}
