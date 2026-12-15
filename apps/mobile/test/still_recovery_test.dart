import 'dart:async';
import 'dart:convert';
import 'dart:ui' as ui;

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/detail_page.dart';
import 'package:avera/pages/library_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/theme/avera_tokens.dart';
import 'package:avera/widgets/stills_wall.dart';
import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets(
    'stills keep their film, retry, and ignore old library and session replies',
    (tester) async {
      http.Response response(Object data, [int status = 200]) =>
          http.Response.bytes(
            utf8.encode(jsonEncode(data)),
            status,
            headers: {'content-type': 'application/json'},
          );
      const first = {
        'id': 11,
        'url': '/a.jpg',
        'number': 'SAME',
        'canonical_key': 'first',
        'ratio': 0,
      };
      const second = {
        'id': 22,
        'url': '/b.jpg',
        'number': 'SAME',
        'canonical_key': 'second',
        'ratio': 1.8,
      };
      const legacy = {'id': 33, 'url': '/c.jpg', 'number': 'SAME', 'ratio': 1};
      final waitForOld = Completer<void>();
      final waitForAccount = Completer<void>();
      final calls = <Uri>[];
      var status = 200;
      var rows = <Object>[first, second];
      final client = MockClient((req) async {
        if (req.url.path == '/api/v1/stills') {
          calls.add(req.url);
          final library = req.url.queryParameters['name'];
          if (library == 'old') {
            await waitForOld.future;
            return response({
              'items': [legacy],
            });
          }
          if (library == 'former') {
            await waitForAccount.future;
            return response({
              'items': [second],
            });
          }
          return response({'items': rows}, status);
        }
        if (req.url.path == '/api/user/item/33') {
          return response({'id': 33, 'canonical_key': 'from-old-service'});
        }
        if (req.url.path == '/api/v1/catalog/items') {
          return response({'total': 0, 'items': []});
        }
        return response({'detail': 'fixture'}, 404);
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

      final cache = PaintingBinding.instance.imageCache;
      for (final path in ['/a.jpg', '/b.jpg', '/c.jpg']) {
        final recorder = ui.PictureRecorder();
        Canvas(recorder).drawColor(AveraTokens.bgRoot, BlendMode.src);
        final picture = recorder.endRecording();
        final frame = picture.toImageSync(32, 18);
        picture.dispose();
        final key = CachedNetworkImageProvider(api.resolveUrl(path));
        cache.putIfAbsent(
          key,
          () => OneFrameImageStreamCompleter(
            Future.value(ImageInfo(image: frame)),
          ),
        );
        addTearDown(() => cache.evict(key));
      }
      Future<void> render(String library) async {
        await tester.pumpWidget(
          AveraAppScope(
            state: app,
            child: AveraThemeScope(
              controller: theme,
              child: MaterialApp(
                theme: theme.buildThemeData(),
                home: Scaffold(body: LibraryPage(initialLibraryKey: library)),
              ),
            ),
          ),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
      }

      StillsWall wall() => tester.widget<StillsWall>(find.byType(StillsWall));
      Future<void> refresh() async {
        await tester
            .widget<RefreshIndicator>(find.byType(RefreshIndicator))
            .onRefresh();
        await tester.pump();
      }

      Future<void> openCard(String expected) async {
        wall().onPick!(0);
        await tester.pumpAndSettle();
        expect(find.byType(DetailPage), findsOneWidget);
        expect(
          tester.widget<DetailPage>(find.byType(DetailPage)).canonicalKey,
          expected,
        );
        Navigator.pop(tester.element(find.byType(DetailPage)));
        await tester.pumpAndSettle();
        expect(find.byType(DetailPage, skipOffstage: false), findsNothing);
      }

      await render('old');
      await tester.tap(find.text('抽卡'));
      await tester.pump();
      expect(calls.single.queryParameters, {
        'scope': 'library',
        'name': 'old',
        'limit': '30',
      });
      await render('archive + A');
      expect(calls.last.queryParameters['name'], 'archive + A');
      expect(wall().ratios, [1.5, 1.8]);
      waitForOld.complete();
      await tester.pump();
      expect(wall().urls, ['/a.jpg', '/b.jpg']);
      wall().onImageError!(0, '/a.jpg');
      await tester.pump();
      expect(wall().urls, ['/b.jpg']);
      await openCard('second');
      status = 503;
      await refresh();
      expect(wall().urls, ['/b.jpg']);
      expect(find.textContaining('已保留原来的剧照'), findsOneWidget);
      status = 200;
      wall().onImageError!(0, '/b.jpg');
      await tester.pump();
      expect(find.text('重新抽取'), findsOneWidget);
      await tester.tap(find.text('重新抽取'));
      await tester.pump();
      await tester.pump();
      expect(wall().urls, ['/a.jpg', '/b.jpg']);
      status = 403;
      await refresh();
      expect(find.byType(StillsWall), findsNothing);
      expect(find.textContaining('当前账号'), findsOneWidget);
      status = 200;
      rows = [legacy];
      await render('');
      expect(calls.last.queryParameters, {'scope': 'all', 'limit': '30'});
      await openCard('from-old-service');
      rows = [];
      await refresh();
      expect(find.text('暂无可抽取的剧照'), findsOneWidget);
      await render('former');
      api.token = '';
      app.connected = false;
      await render('');
      waitForAccount.complete();
      await tester.pump();
      expect(find.byType(StillsWall), findsNothing);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
    },
  );
}
