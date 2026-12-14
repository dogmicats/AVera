import 'package:flutter/material.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

/// Dynamic Ambient Glass backdrop (DESIGN_CLIENTS_PARITY §2.2).
///
/// Renders upper-half dual OKLCH-inspired radial glows with 450ms smooth transition
/// over the obsidian root `#0B0B0F`. Zero flash on palette switch.
class DynamicAmbientBackdrop extends StatelessWidget {
  const DynamicAmbientBackdrop({
    super.key,
    this.dominant,
    this.secondary,
    this.intensity = 1.0,
    required this.child,
  });

  final Color? dominant;
  final Color? secondary;
  final double intensity;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final c1 = dominant ?? pal.accent;
    final c2 = secondary ?? pal.accent2;

    return Stack(
      children: [
        const Positioned.fill(
          child: ColoredBox(color: AveraTokens.bgRoot),
        ),
        Positioned(
          top: -90,
          left: -70,
          right: -70,
          height: 360,
          child: IgnorePointer(
            child: TweenAnimationBuilder<Color?>(
              tween: ColorTween(end: c1),
              duration: const Duration(milliseconds: AveraTokens.ambientTransitionMs),
              curve: Curves.easeOutCubic,
              builder: (_, animatedC1, _) {
                final col = animatedC1 ?? c1;
                return DecoratedBox(
                  decoration: BoxDecoration(
                    gradient: RadialGradient(
                      center: const Alignment(-0.45, -0.35),
                      radius: 0.92,
                      colors: [
                        col.withValues(alpha: (0.30 * intensity).clamp(0.0, 0.55)),
                        col.withValues(alpha: (0.10 * intensity).clamp(0.0, 0.25)),
                        Colors.transparent,
                      ],
                      stops: const [0.0, 0.52, 1.0],
                    ),
                  ),
                );
              },
            ),
          ),
        ),
        Positioned(
          top: -60,
          right: -80,
          width: 280,
          height: 280,
          child: IgnorePointer(
            child: TweenAnimationBuilder<Color?>(
              tween: ColorTween(end: c2),
              duration: const Duration(milliseconds: AveraTokens.ambientTransitionMs),
              curve: Curves.easeOutCubic,
              builder: (_, animatedC2, _) {
                final col = animatedC2 ?? c2;
                return DecoratedBox(
                  decoration: BoxDecoration(
                    gradient: RadialGradient(
                      center: Alignment.center,
                      radius: 0.78,
                      colors: [
                        col.withValues(alpha: (0.18 * intensity).clamp(0.0, 0.4)),
                        Colors.transparent,
                      ],
                    ),
                  ),
                );
              },
            ),
          ),
        ),
        child,
      ],
    );
  }
}
