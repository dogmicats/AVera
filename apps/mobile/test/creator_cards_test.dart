import 'dart:convert';
import 'dart:ui' as ui;
import 'package:flutter/foundation.dart';
import 'package:avera/theme/avera_tokens.dart';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/creators_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final admin in [false, true]) {
    testWidgets(
      'Creator collages, library and offsite sources stay separate (admin $admin)',
      (tester) async {
        final paths = <String>[];
        final queries = <Map<String, String>>[];
        final client = MockClient((req) async {
          paths.add(req.url.path);
          queries.add(req.url.queryParameters);
          expect(req.url.host, 'fixture.invalid');
          expect(req.method, 'GET');
          const root = '/api/v1/creators';
          final Object content;
          switch (req.url.path) {
            case '/api/v1/auth/me':
              content = {'role': admin ? 'admin' : 'member'};
            case root:
              expect(req.url.queryParameters['owned_only'], 'true');
              content = {
                'items': [
                  {
                    'id': 7,
                    'name': '主创甲',
                    'creator_kind': 'onlyfans',
                    'aliases': ['主创别名'],
                    'item_count': 2,
                    'platform': '摄影周刊',
                    'preview_images': [
                      '/api/first',
                      'https://other.invalid/a',
                      '/api/first',
                      '/api/second',
                      '/api/third',
                      '/api/extra',
                    ],
                    'preview_posters': ['/api/unverified'],
                    'avatar_url': '/api/last',
                  },
                ],
              };
            case '$root/7':
              expect(req.url.queryParameters['owned_only'], 'true');
              content = {
                'creator': {
                  'id': 7,
                  'name': '主创甲',
                  'display_bio': '关于海边的日常记录',
                  'bio': '旧资料占位',
                  'style_tags': ['手持摄影'],
                  'signature_works': ['海边纪行'],
                  'profile_label': '样例周榜',
                },
                'works': [
                  {
                    'id': 1,
                    'canonical_key': 'demo-one',
                    'title': '雨中漫步',
                    'number': 'DEMO-001',
                    'source_summary': '场景 2 · 1:31 · 2 份片源',
                    'latest_source_at': '2026-12-02T11:00:00Z',
                    'release_date': '2021-05-06',
                  },
                ],
              };
            case '$root/subscriptions':
              expect(admin, true);
              content = {
                'creator_ids': [7],
              };
            case '$root/discover':
              expect(req.url.queryParameters['scope'], 'unowned');
              final loadMore = req.url.queryParameters['offset'] == '1';
              content = {
                'total': 2,
                'items': [
                  if (loadMore)
                    {
                      'canonical_name': 'creator-c',
                      'kind': 'cn_studio',
                      'display_name': '主创丙',
                      'owned_count': 0,
                    }
                  else
                    {
                      'canonical_name': 'creator-b',
                      'kind': 'cn_selfie',
                      'display_name': '主创乙',
                      'owned_count': 0,
                      'trend_badge': '春日活动周榜前十',
                      'preview_images': ['//other.invalid/a', 'data:,ignored'],
                      'avatar_url': 'https://external.invalid/ignored',
                    },
                ],
              };
            default:
              fail('unexpected ${req.url.path}');
          }
          return http.Response.bytes(
            utf8.encode(jsonEncode(content)),
            200,
            headers: {'content-type': 'application/json'},
          );
        });
        SharedPreferences.setMockInitialValues({});
        final storage = AveraStorage();
        await storage.init();
        final api =
            AveraApiClient(httpClient: client)
              ..lanUrl = 'http://fixture.invalid'
              ..activeBase = 'http://fixture.invalid'
              ..token = 'fixture';
        final theme = AveraThemeController(initialKey: 'rose');
        final app =
            AveraAppState(storage: storage, api: api, theme: theme)
              ..initialized = true
              ..connected = true
              ..username = 'fixture';
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = const Size(320, 1024);
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        Future<void> pump(double scale) async {
          await tester.pumpWidget(
            AveraAppScope(
              state: app,
              child: AveraThemeScope(
                controller: theme,
                child: MaterialApp(
                  theme: theme.buildThemeData(),
                  home: MediaQuery(
                    data: MediaQueryData(
                      size: tester.view.physicalSize,
                      textScaler: TextScaler.linear(scale),
                    ),
                    child: const CreatorsPage(),
                  ),
                ),
              ),
            ),
          );
          await tester.pump();
          await tester.pump();
        }

        Future<void> press(Finder finder) async {
          await tester.ensureVisible(finder);
          await tester.pumpAndSettle();
          await tester.tap(finder);
          await tester.pumpAndSettle();
        }

        // The first preview really fails in the widget harness while the remaining
        // images have decoded frames. The next poster must move in, ahead of avatar.
        final cache = PaintingBinding.instance.imageCache;
        for (final name in ['second', 'third', 'extra', 'last']) {
          final rec = ui.PictureRecorder();
          Canvas(rec).drawColor(AveraTokens.gold, BlendMode.src);
          final pic = rec.endRecording();
          final frame = pic.toImageSync(120, 72);
          pic.dispose();
          final key = NetworkImage(api.resolveUrl('/api/$name'));
          cache.putIfAbsent(
            key,
            () => OneFrameImageStreamCompleter(
              SynchronousFuture(ImageInfo(image: frame)),
            ),
          );
          addTearDown(() {
            cache.evict(key);
          });
        }
        await pump(1);
        expect(find.text('主创甲'), findsOneWidget);
        expect(paths, isNot(contains('/api/v1/creators/discover')));
        expect(find.text('嗅探'), findsNothing);
        expect(find.text('已追更'), admin ? findsOneWidget : findsNothing);
        List<String> urls() =>
            tester
                .widgetList<Image>(find.byType(Image))
                .map(
                  (img) => (img.image as NetworkImage).url.replaceFirst(
                    'http://fixture.invalid',
                    '',
                  ),
                )
                .toList();
        expect(urls(), ['/api/first', '/api/second', '/api/third']);
        await tester.pumpAndSettle();
        expect(urls(), ['/api/second', '/api/third', '/api/extra']);
        await press(find.text('查看作品 ▾'));
        expect(paths.last, '/api/v1/creators/7');
        expect(find.textContaining('关于海边的日常记录'), findsWidgets);
        expect(find.textContaining('旧资料占位'), findsNothing);
        expect(find.textContaining('海边纪行'), findsWidgets);
        expect(find.textContaining('手持摄影'), findsWidgets);
        expect(find.textContaining('场景 2'), findsOneWidget);
        await press(find.text('新到片源'));
        expect(queries.last['order'], 'latest_source');
        expect(find.textContaining('2026-12-02'), findsOneWidget);
        await press(find.text('发行时间'));
        expect(queries.last['order'], 'release');
        expect(find.textContaining('2021-05-06'), findsOneWidget);
        await tester.enterText(find.byType(TextField), '主创');
        await tester.pump(const Duration(milliseconds: 127));
        await tester.enterText(find.byType(TextField), '主创别名');
        await tester.pump(const Duration(milliseconds: 410));
        await tester.pumpAndSettle();
        expect(queries.last['q'], '主创别名');
        expect(queries.where((e) => e['q'] == '主创'), isEmpty);
        await press(find.text('新增片源'));
        expect(queries.last['sort'], 'latest_source');
        expect(queries.last['q'], '主创别名');
        expect(find.textContaining('主创别名'), findsWidgets);
        await pump(1.8);
        expect(tester.takeException(), isNull);
        await press(find.text('站外热榜'));
        expect(find.text('主创甲'), findsNothing);
        expect(find.text('主创乙'), findsOneWidget);
        expect(find.text('嗅探'), findsNothing);
        await press(find.text('加载更多'));
        expect(find.text('主创乙'), findsOneWidget);
        expect(find.text('主创丙'), findsOneWidget);
        expect(find.text('加载更多'), findsNothing);
        expect(find.textContaining('未收录'), findsWidgets);
        expect(find.byType(Image), findsNothing);
        expect(find.text('嗅探'), admin ? findsOneWidget : findsNothing);
        expect(tester.takeException(), isNull);
      },
    );
  }
}
