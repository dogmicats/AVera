import 'dart:async';
import 'dart:math' as math;
import 'package:flutter/material.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

/// Shared scroll-budget throttle for ParticleField (1:1 from amane-hap Fx.ets):
/// Pauses dust-mote redraws while scrolling and resumes 420ms after scroll stops.
class FxBudget {
  static final ValueNotifier<bool> scrollBusy = ValueNotifier<bool>(false);
  static Timer? _scrollTimer;

  static void markScroll() {
    if (!scrollBusy.value) scrollBusy.value = true;
    _scrollTimer?.cancel();
    _scrollTimer = Timer(const Duration(milliseconds: 420), () {
      scrollBusy.value = false;
    });
  }
}

/// Breathing radial glow orb (1:1 from amane-hap Fx.ets `GlowOrb`).
/// Four radial stops: 1.0*a @ 0.0 -> 0.55*a @ 0.35 -> 0.16*a @ 0.68 -> 0.0 @ 1.0.
class GlowOrb extends StatefulWidget {
  const GlowOrb({
    super.key,
    required this.color,
    this.diameter = 220,
    this.alpha = 0.32,
    this.breath = true,
    this.periodMs = 3200,
  });

  final Color color;
  final double diameter;
  final double alpha;
  final bool breath;
  final int periodMs;

  @override
  State<GlowOrb> createState() => _GlowOrbState();
}

class _GlowOrbState extends State<GlowOrb> {
  double _phase = 1.0;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    if (widget.breath) {
      _timer = Timer.periodic(Duration(milliseconds: widget.periodMs), (_) {
        if (!mounted) return;
        setState(() => _phase = _phase > 0.9 ? 0.62 : 1.0);
      });
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final a = widget.alpha.clamp(0.0, 1.0);
    return IgnorePointer(
      child: AnimatedOpacity(
        opacity: _phase,
        duration: Duration(milliseconds: widget.periodMs),
        curve: Curves.easeInOut,
        child: Container(
          width: widget.diameter,
          height: widget.diameter,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            gradient: RadialGradient(
              colors: [
                widget.color.withValues(alpha: a),
                widget.color.withValues(alpha: a * 0.55),
                widget.color.withValues(alpha: a * 0.16),
                widget.color.withValues(alpha: 0),
              ],
              stops: const [0.0, 0.35, 0.68, 1.0],
            ),
          ),
        ),
      ),
    );
  }
}

class _Mote {
  double x;
  double y;
  final double r;
  final double vx;
  final double vy;
  final double a;
  final double ph;
  _Mote(this.x, this.y, this.r, this.vx, this.vy, this.a, this.ph);
}

/// Floating cinema projector dust motes (1:1 from amane-hap Fx.ets `ParticleField`).
/// Drifts upward with sine horizontal sway at ~25fps, auto-pauses during scroll.
class ParticleField extends StatefulWidget {
  const ParticleField({
    super.key,
    this.count = 18,
    this.color = Colors.white,
    this.alpha = 0.34,
    this.drift = 1.0,
  });

  final int count;
  final Color color;
  final double alpha;
  final double drift;

  @override
  State<ParticleField> createState() => _ParticleFieldState();
}

class _ParticleFieldState extends State<ParticleField> {
  final List<_Mote> _motes = [];
  final math.Random _rng = math.Random(42);
  Timer? _timer;
  Size _size = Size.zero;

  void _spawn(Size sz) {
    final w = sz.width > 4 ? sz.width : 360.0;
    final h = sz.height > 4 ? sz.height : 430.0;
    _motes
      ..clear()
      ..addAll(List.generate(widget.count.clamp(0, 40), (_) {
        return _Mote(
          _rng.nextDouble() * w,
          _rng.nextDouble() * h,
          1.1 + _rng.nextDouble() * 2.1,
          0.04 + _rng.nextDouble() * 0.10,
          (0.18 + _rng.nextDouble() * 0.42) * widget.drift,
          0.35 + _rng.nextDouble() * 0.65,
          _rng.nextDouble() * 360.0,
        );
      }));
  }

  @override
  void initState() {
    super.initState();
    _spawn(const Size(390, 430));
    _timer = Timer.periodic(const Duration(milliseconds: 40), (_) {
      if (!mounted || FxBudget.scrollBusy.value || _size.width < 4) return;
      final w = _size.width;
      final h = _size.height;
      for (final m in _motes) {
        m.y -= m.vy;
        m.x += math.sin((m.y + m.ph) / 34.0) * m.vx;
        if (m.y < -14) {
          m.y = h + 10;
          m.x = _rng.nextDouble() * w;
        }
        if (m.x < -14) {
          m.x = w + 8;
        } else if (m.x > w + 14) {
          m.x = -8;
        }
      }
      setState(() {});
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return IgnorePointer(
      child: LayoutBuilder(
        builder: (_, c) {
          final sz = Size(c.maxWidth, c.maxHeight);
          if ((sz.width - _size.width).abs() > 8 || (sz.height - _size.height).abs() > 8) {
            _size = sz;
            _spawn(sz);
          }
          return CustomPaint(
            size: Size.infinite,
            painter: _ParticlePainter(_motes, widget.color, widget.alpha),
          );
        },
      ),
    );
  }
}

class _ParticlePainter extends CustomPainter {
  _ParticlePainter(this.motes, this.color, this.alpha);
  final List<_Mote> motes;
  final Color color;
  final double alpha;

  @override
  void paint(Canvas canvas, Size size) {
    for (final m in motes) {
      final wave = 0.4 + 0.6 * math.sin((m.y + m.ph) / 74.0).abs();
      final a = (alpha * m.a * wave).clamp(0.0, 1.0);
      final rad = m.r * 2.4;
      final paint = Paint()
        ..shader = RadialGradient(
          colors: [color.withValues(alpha: a), color.withValues(alpha: 0)],
        ).createShader(Rect.fromCircle(center: Offset(m.x, m.y), radius: rad));
      canvas.drawCircle(Offset(m.x, m.y), rad, paint);
    }
  }

  @override
  bool shouldRepaint(covariant _ParticlePainter oldDelegate) => true;
}

/// Top soft ambient glow for Profile & Settings (1:1 from amane-hap SettingsKit.ets).
class SettingsAmbientGlow extends StatelessWidget {
  const SettingsAmbientGlow({super.key, this.glowHeight = 220});
  final double glowHeight;

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return IgnorePointer(
      child: Container(
        width: double.infinity,
        height: glowHeight,
        decoration: BoxDecoration(
          gradient: RadialGradient(
            center: const Alignment(-0.08, -1.0),
            radius: 1.15,
            colors: [
              pal.accent.withValues(alpha: 0.22),
              pal.accent.withValues(alpha: 0.09),
              Colors.transparent,
            ],
            stops: const [0.0, 0.46, 1.0],
          ),
        ),
      ),
    );
  }
}

/// 36x36 velvet semi-transparent icon tile (1:1 from amane-hap SettingsKit.ets).
class SettingsIconTile extends StatelessWidget {
  const SettingsIconTile({
    super.key,
    required this.icon,
    this.tileSize = 36,
    this.iconSize = 17,
    this.danger = false,
  });

  final IconData icon;
  final double tileSize;
  final double iconSize;
  final bool danger;

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final base = danger ? AveraTokens.danger : pal.accent;
    final fg = danger ? AveraTokens.danger : pal.ink;
    return Container(
      width: tileSize,
      height: tileSize,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: base.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(11),
        border: Border.all(
          color: (danger ? AveraTokens.danger : pal.ink).withValues(alpha: danger ? 0.34 : 0.28),
          width: 0.5,
        ),
      ),
      child: Icon(icon, size: iconSize, color: fg),
    );
  }
}

/// Indented thin divider inside grouped obsidian cards (1:1 from SettingsKit.ets).
class SettingsRowDivider extends StatelessWidget {
  const SettingsRowDivider({super.key, this.indent = 62});
  final double indent;

  @override
  Widget build(BuildContext context) {
    return Container(
      height: 0.5,
      margin: EdgeInsets.only(left: indent, right: 14),
      color: const Color(0x12FFFFFF),
    );
  }
}

/// Section title with 3x13 gemstone gradient vertical accent bar (1:1 from SettingsKit.ets).
class SettingsBarSectionTitle extends StatelessWidget {
  const SettingsBarSectionTitle({super.key, required this.title, this.count = ''});
  final String title;
  final String count;

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return Row(
      children: [
        Container(
          width: 3,
          height: 13,
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(1.5),
            gradient: LinearGradient(
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
              colors: [pal.accent, pal.accent2],
            ),
          ),
        ),
        const SizedBox(width: 8),
        Text(
          title,
          style: const TextStyle(
            fontSize: 13.5,
            fontWeight: FontWeight.w700,
            color: AveraTokens.textPrimary,
          ),
        ),
        if (count.isNotEmpty) ...[
          const SizedBox(width: 6),
          Text(
            count,
            style: const TextStyle(
              fontSize: 12,
              color: AveraTokens.textFaint,
              fontFeatures: [FontFeature.tabularFigures()],
            ),
          ),
        ],
      ],
    );
  }
}

/// Velvet semi-transparent pill chip (1:1 from SettingsKit.ets `VelvetChip`).
class VelvetChip extends StatelessWidget {
  const VelvetChip({
    super.key,
    required this.label,
    this.active = false,
    this.padH = 14,
    this.padV = 7,
    this.fontSize = 12,
    this.onTap,
  });

  final String label;
  final bool active;
  final double padH;
  final double padV;
  final double fontSize;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return GestureDetector(
      onTap: onTap,
      behavior: HitTestBehavior.opaque,
      child: Container(
        padding: EdgeInsets.symmetric(horizontal: padH, vertical: padV),
        decoration: BoxDecoration(
          color: active ? pal.accent.withValues(alpha: 0.20) : pal.cardHi,
          borderRadius: BorderRadius.circular(AveraTokens.rPill),
          border: Border.all(
            color: active ? pal.ink.withValues(alpha: 0.50) : const Color(0x14FFFFFF),
            width: active ? 0.75 : 0.5,
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: fontSize,
            fontWeight: active ? FontWeight.w500 : FontWeight.w400,
            color: active ? pal.ink : AveraTokens.textDim,
          ),
        ),
      ),
    );
  }
}
