import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/models.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/glass_kit.dart';
import 'package:avera/widgets/poster_card.dart';
import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  test('A malformed or missing cover hint cannot replace older artwork', () {
    for (final raw in [
      null,
      0,
      'N/A',
      {},
      {'title': [], 'cloud': true},
    ]) {
      final item = MediaItem.fromJson({
        'poster': '/cover.jpg',
        'cover_hint': raw,
      });
      expect(item.coverHint, isNull);
      expect(item.bestPoster, '/cover.jpg');
    }
    final hint =
        CoverHint.fromJson({
          'title': ' 风向 ',
          'creator': 44,
          'variant': double.nan,
          'cloud': 'false',
        })!;
    expect(hint.title, '风向');
    expect(hint.creator, isEmpty);
    expect(hint.variant, 0);
    expect(hint.cloud, isFalse);
  });

  testWidgets(
    'Cloud cards stay readable and never request a generated thumbnail',
    (tester) async {
      SharedPreferences.setMockInitialValues({});
      FlutterSecureStorage.setMockInitialValues({});
      final storage = AveraStorage();
      await storage.init();
      final theme = AveraThemeController(initialKey: 'rose');
      final app = AveraAppState(
        storage: storage,
        api: AveraApiClient(),
        theme: theme,
      );
      Future<void> show(
        String title,
        double width, {
        bool legacy = false, bool measured = false,
      }) async {
        final item = MediaItem.fromJson({
          'id': 6,
          'title': title,
          'number': 'AB-9',
          'actors': ['白昼港口'],
          if(measured) 'file_fact': {'seconds': 31,'bytes':55574528,'online':true,'source_id':1,'parts':1},
          if (!legacy) ...{
            'urls': {'thumb_md': '/preview/6'},
            'cover_hint': {
              'title': title,
              'creator': '白昼港口',
              'group': '海岸',
              'detail': '53 MB · 2026',
              if (measured) 'caption': '2026',
              'variant': -1,
              'cloud': true,
            },
          },
        });
        if (!legacy) expect(item.bestPoster, '/preview/6');
        await tester.pumpWidget(
          AveraAppScope(
            state: app,
            child: AveraThemeScope(
              controller: theme,
              child: MaterialApp(
                theme: theme.buildThemeData(),
                home: Scaffold(
                  body: MediaQuery(
                    data: const MediaQueryData(
                      textScaler: TextScaler.linear(1.5),
                    ),
                    child: Align(
                      alignment: Alignment.topLeft,
                      child: PosterCard(item: item, fixedWidth: width, showFileFact: measured),
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
      }

      for (final width in <double>[165, 90, 64]) {
        await show('最后一班渡轮', width);
        expect(find.byType(AveraCachedImage), findsNothing);
        expect(find.text('最后一班渡轮'), findsOneWidget);
        expect(find.text('白昼港口'), findsOneWidget);
        expect(find.text('53 MB · 2026'), findsOneWidget);
        expect(find.byIcon(Icons.cloud_outlined), findsOneWidget);
      }
      await show('海岛来信', 165, measured:true);
      expect(find.text('53 MB · 2026'), findsNothing);
      expect(find.textContaining('53 MB'), findsOneWidget);
      expect(find.textContaining('31秒'), findsOneWidget);
      expect(find.text('2026'), findsOneWidget);
      expect(find.byIcon(Icons.cloud_outlined), findsOneWidget);
      await show('旧片', 108, legacy: true);
      expect(find.byType(AveraCachedImage), findsOneWidget);
      expect(find.text('最后一班渡轮'), findsNothing);
      expect(find.byIcon(Icons.cloud_outlined), findsNothing);
      await show('晴空', 108);
      expect(find.text('晴空'), findsOneWidget);
      expect(find.byType(AveraCachedImage), findsNothing);
      // Exercise the image package's actual error builder without network I/O.
      final context = tester.element(find.byType(PosterCard));
      const image = AveraCachedImage(
        url: '/assets/missing.jpg',
        errorWidget: Text('海岸'),
      );
      final cached = image.build(context) as CachedNetworkImage;
      final fallback = cached.errorWidget!(
        context,
        image.url,
        StateError('missing'),
      );
      expect(fallback, same(image.errorWidget));
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );
}
