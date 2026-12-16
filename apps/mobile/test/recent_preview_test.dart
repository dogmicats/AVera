import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:avera/widgets/recent_preview.dart';
import 'package:avera/theme/avera_theme.dart';

void main() {
  for (final mode in [
    'unsupported',
    'supported',
    'rejected',
    'resume',
    'unavailable',
  ]) {
    testWidgets('recents privacy · $mode', (tester) async {
      final codec =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      var enabled = false;
      var writes = 0;
      codec.setMockMethodCallHandler(kRecentPreviewChannel, (call) async {
        if (mode == 'unavailable') throw MissingPluginException();
        if (mode == 'unsupported') return null;
        if (call.method == 'getEnabled') return enabled;
        if (call.method == 'setEnabled') {
          writes++;
          if (mode == 'rejected') throw PlatformException(code: 'refused');
          enabled = call.arguments as bool;
          return enabled;
        }
        fail('unexpected method');
      });
      addTearDown(
        () => codec.setMockMethodCallHandler(kRecentPreviewChannel, null),
      );
      final theme = AveraThemeController(initialKey: 'rose');
      await tester.pumpWidget(
        AveraThemeScope(
          controller: theme,
          child: MaterialApp(
            theme: theme.buildThemeData(),
            home: const Scaffold(body: RecentPreviewTile()),
          ),
        ),
      );
      await tester.pumpAndSettle();
      final tile = find.byType(SwitchListTile);
      expect(writes, 0);
      if (mode == 'unsupported' || mode == 'unavailable') {
        expect(tile, findsNothing);
        return;
      }
      bool current() => tester.widget<SwitchListTile>(tile).value;
      expect(current(), isFalse);
      if (mode == 'resume') {
        enabled = true;
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
        tester.binding.handleAppLifecycleStateChanged(
          AppLifecycleState.resumed,
        );
        await tester.pumpAndSettle();
        expect(current(), isTrue);
        expect(writes, 0);
        return;
      }
      await tester.tap(tile);
      await tester.pumpAndSettle();
      expect(writes, 1);
      expect(current(), mode != 'rejected');
      expect(
        find.text('设置未生效，请重试'),
        mode == 'rejected' ? findsOneWidget : findsNothing,
      );
      if (mode == 'supported') {
        await tester.tap(tile);
        await tester.pumpAndSettle();
        expect(enabled, isFalse);
        expect(writes, 2);
      }
    });
  }
}
