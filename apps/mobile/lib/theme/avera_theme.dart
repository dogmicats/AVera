import 'dart:math' as math;
import 'package:flutter/material.dart';
import 'avera_tokens.dart';

/// Reactive theme controller backed 100% by auto-generated [AveraTokens].
class AveraThemeController extends ChangeNotifier {
  AveraThemeController({String initialKey = AveraTokens.defaultThemeKey})
      : _palette = AveraTokens.paletteOf(initialKey);

  AveraPalette _palette;

  AveraPalette get palette => _palette;
  String get themeKey => _palette.key;

  void setTheme(String key) {
    final next = AveraTokens.paletteOf(key);
    if (next.key == _palette.key) return;
    _palette = next;
    notifyListeners();
  }

  /// Primary CTA linear gradient (132 deg) matching tokens.json.
  LinearGradient ctaGradient({Color? start, Color? end}) {
    final rad = AveraTokens.ctaGradientAngleDeg * math.pi / 180.0;
    final dx = math.sin(rad);
    final dy = -math.cos(rad);
    return LinearGradient(
      begin: Alignment(-dx, -dy),
      end: Alignment(dx, dy),
      colors: [start ?? _palette.accent, end ?? _palette.accent2],
    );
  }

  /// Dynamic contrast text color on any dynamic/accent background.
  Color onColorFor(Color bg) {
    if (bg.toARGB32() == _palette.accent.toARGB32()) {
      return _palette.onAccent;
    }
    return bg.computeLuminance() > 0.42
        ? AveraTokens.bgRoot
        : AveraTokens.textPrimary;
  }

  ThemeData buildThemeData() {
    final p = _palette;
    return ThemeData(
      useMaterial3: true,
      brightness: Brightness.dark,
      scaffoldBackgroundColor: AveraTokens.bgRoot,
      canvasColor: AveraTokens.bgRoot,
      cardColor: p.card,
      dividerColor: AveraTokens.stroke,
      colorScheme: ColorScheme.dark(
        primary: p.accent,
        onPrimary: p.onAccent,
        secondary: p.accent2,
        onSecondary: p.onAccent,
        surface: p.bgRaised,
        onSurface: AveraTokens.textPrimary,
        error: AveraTokens.danger,
        onError: AveraTokens.textPrimary,
      ),
      appBarTheme: const AppBarTheme(
        backgroundColor: Colors.transparent,
        elevation: 0,
        scrolledUnderElevation: 0,
        foregroundColor: AveraTokens.textPrimary,
      ),
      textTheme: const TextTheme(
        titleLarge: TextStyle(
          fontSize: 20,
          fontWeight: FontWeight.bold,
          color: AveraTokens.textPrimary,
        ),
        titleMedium: TextStyle(
          fontSize: AveraTokens.tTitle,
          fontWeight: FontWeight.w600,
          color: AveraTokens.textPrimary,
        ),
        bodyMedium: TextStyle(
          fontSize: AveraTokens.tBody,
          color: AveraTokens.textPrimary,
        ),
        bodySmall: TextStyle(
          fontSize: 12,
          color: AveraTokens.textDim,
        ),
        labelSmall: TextStyle(
          fontSize: AveraTokens.tMeta,
          color: AveraTokens.textFaint,
        ),
      ),
      snackBarTheme: SnackBarThemeData(
        backgroundColor: p.cardHi,
        contentTextStyle: const TextStyle(color: AveraTokens.textPrimary, fontSize: 13),
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AveraTokens.rDefault),
          side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
        ),
      ),
    );
  }
}

/// Inherited accessor so every widget reacts instantly on palette switch.
class AveraThemeScope extends InheritedNotifier<AveraThemeController> {
  const AveraThemeScope({
    super.key,
    required AveraThemeController controller,
    required super.child,
  }) : super(notifier: controller);

  static AveraThemeController of(BuildContext context) {
    final scope = context.dependOnInheritedWidgetOfExactType<AveraThemeScope>();
    assert(scope != null, 'AveraThemeScope not found in widget tree');
    return scope!.notifier!;
  }

  static AveraPalette paletteOf(BuildContext context) => of(context).palette;
}

/// Parse `#RRGGBB` or `#AARRGGBB` safely into a [Color].
Color? parseHexColor(String? hex) {
  if (hex == null || hex.isEmpty) return null;
  final clean = hex.trim().replaceFirst('#', '');
  if (clean.length == 6) {
    final v = int.tryParse('FF$clean', radix: 16);
    return v != null ? Color(v) : null;
  }
  if (clean.length == 8) {
    final v = int.tryParse(clean, radix: 16);
    return v != null ? Color(v) : null;
  }
  return null;
}
