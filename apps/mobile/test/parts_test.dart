import 'package:avera/core/models.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/saved_range.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

MediaDetail parts({bool online = true}) => MediaDetail.fromJson({
  'id': 71,
  'canonical_key': 'SCNE-036',
  'sources': [
    {
      'id': 56,
      'file_path': r'D:\folder\film-C-1.mp4',
      'source_title': '第 1 段',
      'part_number': 1,
      'part_count': 2,
      'part_group': 1,
      'duration_sec': 64,
      'is_online': true,
    },
    {
      'id': 32,
      'filename': 'film-C-2.mp4',
      'source_title': '第 2 段',
      'part_number': 2,
      'part_group': 1,
      'part_count': 2,
      'is_online': online,
    },
  ],
  'history': {
    'resume_file_key': 'f32',
    'resume_status': 'matched',
    'position': 41.5,
    'duration': 88,
    'resume_versions': [
      {'file_key': 'f56', 'position': 14.25, 'duration': 64},
    ],
  },
});

void main() {
  test(
    'Display order and unknown length never reassign a part or its resume time',
    () {
      final d = parts();
      expect(d.hasPartSources, isTrue);
      expect(d.allSourcesAreParts, isTrue);
      expect(d.sourceByKey('f56')!.shortFileName, 'film-C-1.mp4');
      expect(d.sourceByKey('f32')!.shortFileName, 'film-C-2.mp4');
      expect(d.positionFor(d.sources.first), 14.25);
      final last = d.planPlayback(playable: (s) => s.isOnline);
      expect(last.directSource?.displaySourceTitle, '第 2 段');
      expect(last.resumeSec, 41.5);
      final off = parts(
        online: false,
      ).planPlayback(playable: (s) => s.isOnline);
      expect(off.directSource, isNull);
      expect(off.requireManualChoice, isTrue);
      final old = MediaSource.fromJson({
        'id': 2,
        'file_path': 'https://fixture.invalid/clip.mp4?test=1#x',
      });
      expect(old.displaySourceTitle, isEmpty);
      expect(old.shortFileName, 'clip.mp4');
      expect(mediaDisplayName('https://fixture.invalid'), isEmpty);
    },
  );

  testWidgets('Unmeasured online part remains selectable with a large font', (
    tester,
  ) async {
    final d = parts();
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(360, 740);
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final theme = AveraThemeController(initialKey: 'rose');
    SavedRangeSourceOption? chosen;
    await tester.pumpWidget(
      AveraThemeScope(
        controller: theme,
        child: MaterialApp(
          theme: theme.buildThemeData(),
          builder:
              (c, child) => MediaQuery(
                data: MediaQuery.of(
                  c,
                ).copyWith(textScaler: TextScaler.linear(1.65)),
                child: child!,
              ),
          home: Scaffold(
            body: Builder(
              builder:
                  (context) => TextButton(
                    onPressed: () async {
                      chosen = await showChapterVersionPickerSheet(
                        context: context,
                        chapterTitle: '列车进站',
                        startMs: 10125,
                        endMs: 16750,
                        isAlive: () => true,
                        options: [
                          for (final s in d.sources)
                            SavedRangeSourceOption(
                              source: s,
                              sourceId: s.id,
                              isCached: false,
                            ),
                        ],
                      );
                    },
                    child: const Text('选择'),
                  ),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('选择'));
    await tester.pumpAndSettle();
    final button = find.text('第 2 段');
    await tester.ensureVisible(button);
    await tester.pumpAndSettle();
    expect(find.textContaining('时长未知'), findsOneWidget);
    expect(find.textContaining('folder'), findsNothing);
    await tester.tap(button);
    await tester.pumpAndSettle();
    expect(chosen?.sourceId, 32);
    expect(tester.takeException(), isNull);
  });
}
