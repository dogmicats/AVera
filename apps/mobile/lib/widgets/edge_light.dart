import 'package:flutter/material.dart';
import '../theme/avera_tokens.dart';

/// Four-layer optical EdgeLight border (1:1 translation of amane-hap EdgeLight.ets).
///
/// Layers:
/// 1. Top vertical sheen gradient (sheen 18% -> 32% at 0.16 -> 0 at 0.46)
/// 2. Inner bloom border (4px width, 8% tint)
/// 3. Inner dark edge section (2px width, 20% black — preserves contrast on bright covers)
/// 4. Outer hairline ring (1px width, 30% tint)
class EdgeLight extends StatelessWidget {
  const EdgeLight({
    super.key,
    this.radius = AveraTokens.rCapsule,
    this.tint = Colors.white,
    this.level = 1.0,
    this.sheen = AveraTokens.edgeSheen,
    this.bloom = AveraTokens.edgeBloom,
    this.bloomW = AveraTokens.edgeBloomW,
    this.dark = AveraTokens.edgeDark,
    this.darkW = AveraTokens.edgeDarkW,
    this.ring = AveraTokens.edgeRing,
    this.ringW = AveraTokens.edgeRingW,
    this.child,
  });

  final double radius;
  final Color tint;
  final double level;
  final double sheen;
  final double bloom;
  final double bloomW;
  final double dark;
  final double darkW;
  final double ring;
  final double ringW;
  final Widget? child;

  @override
  Widget build(BuildContext context) {
    return Stack(
      fit: StackFit.passthrough,
      children: [
        if (child != null) child!,
        Positioned.fill(
          child: IgnorePointer(
            child: CustomPaint(
              painter: _EdgeLightPainter(
                radius: radius,
                tint: tint,
                level: level,
                sheen: sheen,
                bloom: bloom,
                bloomW: bloomW,
                dark: dark,
                darkW: darkW,
                ring: ring,
                ringW: ringW,
              ),
            ),
          ),
        ),
      ],
    );
  }
}

class _EdgeLightPainter extends CustomPainter {
  _EdgeLightPainter({
    required this.radius,
    required this.tint,
    required this.level,
    required this.sheen,
    required this.bloom,
    required this.bloomW,
    required this.dark,
    required this.darkW,
    required this.ring,
    required this.ringW,
  });

  final double radius;
  final Color tint;
  final double level;
  final double sheen;
  final double bloom;
  final double bloomW;
  final double dark;
  final double darkW;
  final double ring;
  final double ringW;

  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty) return;
    final rect = Offset.zero & size;
    final clampedR = radius.clamp(0.0, size.shortestSide / 2);
    final rrect = RRect.fromRectAndRadius(rect, Radius.circular(clampedR));

    // Layer 1: Top sheen linear gradient (0 -> 0.16 -> 0.46 -> 1.0)
    final sheenPaint = Paint()
      ..shader = LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        stops: const [0.0, 0.16, 0.46, 1.0],
        colors: [
          tint.withValues(alpha: (sheen * level).clamp(0.0, 1.0)),
          tint.withValues(alpha: (sheen * 0.32 * level).clamp(0.0, 1.0)),
          tint.withValues(alpha: 0.0),
          tint.withValues(alpha: 0.0),
        ],
      ).createShader(rect);
    canvas.drawRRect(rrect, sheenPaint);

    // Layer 2: Inner bloom stroke
    final bloomInset = bloomW / 2;
    final bloomPaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = bloomW
      ..color = tint.withValues(alpha: (bloom * level).clamp(0.0, 1.0));
    canvas.drawRRect(rrect.deflate(bloomInset), bloomPaint);

    // Layer 3: Inner dark section (2px black 20%, outermost 1px covered by hairline)
    final darkInset = darkW / 2;
    final darkPaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = darkW
      ..color = Colors.black.withValues(alpha: (dark * level).clamp(0.0, 1.0));
    canvas.drawRRect(rrect.deflate(darkInset), darkPaint);

    // Layer 4: Outer 1px hairline bright ring
    final ringInset = ringW / 2;
    final ringPaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = ringW
      ..color = tint.withValues(alpha: (ring * level).clamp(0.0, 1.0));
    canvas.drawRRect(rrect.deflate(ringInset), ringPaint);
  }

  @override
  bool shouldRepaint(covariant _EdgeLightPainter old) =>
      old.radius != radius ||
      old.tint != tint ||
      old.level != level ||
      old.sheen != sheen ||
      old.bloom != bloom ||
      old.ring != ring;
}
