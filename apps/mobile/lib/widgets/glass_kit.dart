import 'dart:ui';
import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'edge_light.dart';

const List<Shadow> kPillTextShadows = [
  Shadow(color: Color(0x80000000), blurRadius: 8, offset: Offset(0, 1)),
];

const Color kPillBase = Color(0x21FFFFFF);
const Color kPillEdge = Color(0x38FFFFFF);
const BoxShadow kPillFloatShadow = BoxShadow(
  color: Color(0x4D000000),
  blurRadius: 12,
  offset: Offset(0, 3),
);

/// Standard 20fp Bold white title with dark shadow (1:1 from amane-hap GlassKit.ets `PageTitle`).
class PageTitle extends StatelessWidget {
  const PageTitle({super.key, required this.text, this.fs = 20});
  final String text;
  final double fs;

  @override
  Widget build(BuildContext context) {
    return Text(
      text,
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
      style: TextStyle(
        fontSize: fs,
        fontWeight: FontWeight.w700,
        color: Colors.white,
        shadows: kPillTextShadows,
      ),
    );
  }
}

/// Arbitrary-content frosted glass pill container (1:1 from amane-hap GlassKit.ets `GlassBox`).
class GlassBox extends StatelessWidget {
  const GlassBox({
    super.key,
    required this.child,
    this.radius = 23,
    this.padH = 14,
    this.padV = 9,
    this.height,
    this.tint,
    this.onTap,
  });

  final Widget child;
  final double radius;
  final double padH;
  final double padV;
  final double? height;
  final Color? tint;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final inner = Container(
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(radius),
        boxShadow: const [kPillFloatShadow],
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(radius),
        child: BackdropFilter(
          filter: ImageFilter.blur(sigmaX: 20, sigmaY: 20),
          child: EdgeLight(
            radius: radius,
            level: 0.72,
            bloomW: 3,
            child: Container(
              height: height,
              padding: EdgeInsets.symmetric(horizontal: padH, vertical: height != null ? 0 : padV),
              decoration: BoxDecoration(
                color: tint ?? kPillBase,
                borderRadius: BorderRadius.circular(radius),
                border: Border.all(color: kPillEdge, width: 0.75),
              ),
              child: height != null ? Center(widthFactor: 1.0, child: child) : child,
            ),
          ),
        ),
      ),
    );
    if (onTap == null) return inner;
    return GestureDetector(onTap: onTap, behavior: HitTestBehavior.opaque, child: inner);
  }
}

/// Frosted liquid-glass text capsule (1:1 from amane-hap GlassKit.ets `GlassCapsule`).
class GlassCapsule extends StatelessWidget {
  const GlassCapsule({
    super.key,
    required this.label,
    this.active = false,
    this.dim = false,
    this.fontSize = 13,
    this.padH = 9,
    this.padV = 7,
    this.radius = 16,
    this.width,
    this.maxWidth,
    this.badgeCount = 0,
    this.tint,
    this.icon,
    this.onTap,
  });

  final String label;
  final bool active;
  final bool dim;
  final double fontSize;
  final double padH;
  final double padV;
  final double radius;
  final double? width;
  final double? maxWidth;
  final int badgeCount;
  final Color? tint;
  final IconData? icon;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final fillColor = tint ?? (active ? pal.accent.withValues(alpha: 0.22) : kPillBase);
    final borderColor = active ? pal.ink.withValues(alpha: 0.48) : kPillEdge;
    final fgColor = active ? pal.ink : (dim ? AveraTokens.textDim : Colors.white);

    Widget box = Container(
      width: width,
      constraints: maxWidth != null ? BoxConstraints(maxWidth: maxWidth!) : null,
      padding: EdgeInsets.only(
        left: padH,
        right: badgeCount > 0 ? (padH - 2).clamp(4, 24) : padH,
        top: padV,
        bottom: padV,
      ),
      decoration: BoxDecoration(
        color: fillColor,
        borderRadius: BorderRadius.circular(radius),
        border: Border.all(color: borderColor, width: 0.75),
      ),
      child: Row(
        mainAxisSize: width != null ? MainAxisSize.max : MainAxisSize.min,
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          if (icon != null) ...[
            Icon(icon, size: fontSize + 2, color: fgColor),
            const SizedBox(width: 4),
          ],
          Flexible(
            child: Text(
              label,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              textAlign: TextAlign.center,
              style: TextStyle(
                fontSize: fontSize,
                fontWeight: FontWeight.w500,
                color: fgColor,
                shadows: kPillTextShadows,
              ),
            ),
          ),
          if (badgeCount > 0) ...[
            const SizedBox(width: 4),
            Container(
              constraints: const BoxConstraints(minWidth: 16),
              height: 16,
              padding: const EdgeInsets.symmetric(horizontal: 4),
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: pal.accent,
                borderRadius: BorderRadius.circular(8),
              ),
              child: Text(
                '$badgeCount',
                style: TextStyle(
                  fontSize: 10,
                  fontWeight: FontWeight.w700,
                  color: pal.onAccent,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
            ),
          ],
        ],
      ),
    );

    return GestureDetector(
      onTap: onTap,
      behavior: HitTestBehavior.opaque,
      child: Container(
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(radius),
          boxShadow: const [kPillFloatShadow],
        ),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(radius),
          child: BackdropFilter(
            filter: ImageFilter.blur(sigmaX: 18, sigmaY: 18),
            child: box,
          ),
        ),
      ),
    );
  }
}

/// Morphing Glass Search Bar (1:1 from amane-hap GlassKit.ets `GlassSearchBar`):
/// Collapsed = 42x42 circular search sphere aligned right;
/// Tapped = spring-morphs width in place into full frosted search bar with dual-duty X.
class GlassSearchBar extends StatefulWidget {
  const GlassSearchBar({
    super.key,
    this.placeholder = '搜索',
    this.boxH = 42,
    this.radius = 21,
    this.iconSize = 18,
    this.forceOpen = false,
    required this.onCommit,
    this.onClosed,
  });

  final String placeholder;
  final double boxH;
  final double radius;
  final double iconSize;
  final bool forceOpen;
  final ValueChanged<String> onCommit;
  final VoidCallback? onClosed;

  @override
  State<GlassSearchBar> createState() => _GlassSearchBarState();
}

class _GlassSearchBarState extends State<GlassSearchBar> {
  final TextEditingController _ctrl = TextEditingController();
  late bool _open;

  @override
  void initState() {
    super.initState();
    _open = widget.forceOpen;
  }

  @override
  void didUpdateWidget(covariant GlassSearchBar oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.forceOpen != widget.forceOpen) {
      _open = widget.forceOpen;
      if (!_open) _ctrl.clear();
    }
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  void _toggle() {
    if (_open) {
      _close();
    } else {
      setState(() => _open = true);
    }
  }

  void _close() {
    _ctrl.clear();
    setState(() => _open = false);
    widget.onCommit('');
    widget.onClosed?.call();
  }

  void _onX() {
    if (_ctrl.text.isNotEmpty) {
      _ctrl.clear();
      setState(() {});
      widget.onCommit('');
      return;
    }
    _close();
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (_, constraints) {
        final maxW = constraints.maxWidth.isFinite && constraints.maxWidth > widget.boxH
            ? constraints.maxWidth
            : 200.0;
        final curW = _open ? maxW : widget.boxH;
        return Align(
          alignment: Alignment.centerRight,
          child: AnimatedContainer(
            duration: Duration(milliseconds: _open ? 260 : 220),
            curve: Curves.easeOutCubic,
            width: curW,
            height: widget.boxH,
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(_open ? widget.radius : widget.boxH / 2),
              boxShadow: const [kPillFloatShadow],
            ),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(_open ? widget.radius : widget.boxH / 2),
              child: BackdropFilter(
                filter: ImageFilter.blur(sigmaX: 18, sigmaY: 18),
                child: Container(
                  padding: EdgeInsets.only(left: _open ? 12 : 0, right: _open ? 6 : 0),
                  decoration: BoxDecoration(
                    color: kPillBase,
                    borderRadius: BorderRadius.circular(_open ? widget.radius : widget.boxH / 2),
                    border: Border.all(color: kPillEdge, width: 0.75),
                  ),
                  child: Row(
                    mainAxisAlignment: _open ? MainAxisAlignment.start : MainAxisAlignment.center,
                    children: [
                      GestureDetector(
                        onTap: _toggle,
                        behavior: HitTestBehavior.opaque,
                        child: SizedBox(
                          width: _open ? 26 : widget.boxH - 2,
                          height: widget.boxH - 2,
                          child: Icon(Icons.search_rounded, size: widget.iconSize, color: Colors.white),
                        ),
                      ),
                      if (_open) ...[
                        Expanded(
                          child: TextField(
                            controller: _ctrl,
                            onChanged: (v) {
                              setState(() {});
                              widget.onCommit(v.trim());
                            },
                            onSubmitted: (v) => widget.onCommit(v.trim()),
                            style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                            decoration: InputDecoration(
                              isDense: true,
                              border: InputBorder.none,
                              hintText: widget.placeholder,
                              hintStyle: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                              contentPadding: const EdgeInsets.symmetric(horizontal: 6, vertical: 8),
                            ),
                          ),
                        ),
                        GestureDetector(
                          onTap: _onX,
                          behavior: HitTestBehavior.opaque,
                          child: const SizedBox(
                            width: 24,
                            height: 24,
                            child: Icon(Icons.close_rounded, size: 14, color: Color(0xCCFFFFFF)),
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}

/// Circular/rounded glass icon button (GlassBack / GlassGlyph).
class GlassIconButton extends StatelessWidget {
  const GlassIconButton({
    super.key,
    required this.icon,
    this.size = 36,
    this.iconSize = 18,
    this.radius = 18,
    this.active = false,
    this.scrim = false,
    this.onTap,
  });

  final IconData icon;
  final double size;
  final double iconSize;
  final double radius;
  final bool active;
  final bool scrim;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final bg = active
        ? pal.accent.withValues(alpha: 0.22)
        : (scrim ? const Color(0x47000000) : kPillBase);
    return GestureDetector(
      onTap: onTap,
      behavior: HitTestBehavior.opaque,
      child: Container(
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(radius),
          boxShadow: const [kPillFloatShadow],
        ),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(radius),
          child: BackdropFilter(
            filter: ImageFilter.blur(sigmaX: 18, sigmaY: 18),
            child: EdgeLight(
              radius: radius,
              level: 0.65,
              bloomW: 2.5,
              child: Container(
                width: size,
                height: size,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: bg,
                  borderRadius: BorderRadius.circular(radius),
                  border: Border.all(color: active ? pal.ink.withValues(alpha: 0.50) : kPillEdge, width: 0.75),
                ),
                child: Icon(
                  icon,
                  size: iconSize,
                  color: active ? pal.ink : Colors.white,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class GlassBack extends StatelessWidget {
  const GlassBack({super.key, this.scrim = true, this.onTap});
  final bool scrim;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return GlassIconButton(
      icon: Icons.arrow_back_ios_new_rounded,
      size: 34,
      iconSize: 16,
      radius: 17,
      scrim: scrim,
      onTap: onTap ?? () => Navigator.of(context).maybePop(),
    );
  }
}

/// Primary CTA gradient button: 132 deg `accent -> accent2` + `onAccent` auto-contrast text.
class GlassPrimaryButton extends StatelessWidget {
  const GlassPrimaryButton({
    super.key,
    required this.label,
    this.subLabel,
    this.icon,
    this.height = 44,
    this.startColor,
    this.endColor,
    this.onTap,
    this.busy = false,
  });

  final String label;
  final String? subLabel;
  final IconData? icon;
  final double height;
  final Color? startColor;
  final Color? endColor;
  final VoidCallback? onTap;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    final theme = AveraThemeScope.of(context);
    final pal = theme.palette;
    final c1 = startColor ?? pal.accent;
    final c2 = endColor ?? pal.accent2;
    final fg = startColor != null ? theme.onColorFor(c1) : pal.onAccent;

    return GestureDetector(
      onTap: busy ? null : onTap,
      child: Container(
        height: height,
        padding: const EdgeInsets.symmetric(horizontal: 18),
        decoration: BoxDecoration(
          gradient: theme.ctaGradient(start: c1, end: c2),
          borderRadius: BorderRadius.circular(height / 2),
          border: Border.all(color: Colors.white.withValues(alpha: 0.24), width: 0.75),
          boxShadow: [
            BoxShadow(
              color: c1.withValues(alpha: 0.34),
              blurRadius: 16,
              offset: const Offset(0, 5),
            ),
          ],
        ),
        child: Row(
          mainAxisAlignment: MainAxisAlignment.center,
          mainAxisSize: MainAxisSize.min,
          children: [
            if (busy) ...[
              SizedBox(
                width: 15,
                height: 15,
                child: CircularProgressIndicator(strokeWidth: 2, color: fg),
              ),
              const SizedBox(width: 8),
            ] else if (icon != null) ...[
              Icon(icon, size: 17, color: fg),
              const SizedBox(width: 6),
            ],
            if (subLabel != null && subLabel!.isNotEmpty)
              Column(
                mainAxisAlignment: MainAxisAlignment.center,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    label,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 13.5,
                      height: 1.1,
                      fontWeight: FontWeight.w600,
                      color: fg,
                    ),
                  ),
                  Text(
                    subLabel!,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 10.5,
                      height: 1.15,
                      fontWeight: FontWeight.w500,
                      color: fg.withValues(alpha: 0.85),
                    ),
                  ),
                ],
              )
            else
              Flexible(
                child: Text(
                  label,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w600,
                    color: fg,
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

/// Standard secondary-page navigation header (`GlassBack` + title + trailing slot).
class NavHeader extends StatelessWidget {
  const NavHeader({
    super.key,
    required this.title,
    this.subtitle = '',
    this.trailing,
    this.onBack,
  });

  final String title;
  final String subtitle;
  final Widget? trailing;
  final VoidCallback? onBack;

  @override
  Widget build(BuildContext context) {
    final top = MediaQuery.paddingOf(context).top;
    return Padding(
      padding: EdgeInsets.fromLTRB(12, top + 6, AveraTokens.pagePad, 10),
      child: Row(
        children: [
          GlassBack(scrim: false, onTap: onBack),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 18,
                    fontWeight: FontWeight.bold,
                    color: AveraTokens.textPrimary,
                    shadows: kPillTextShadows,
                  ),
                ),
                if (subtitle.isNotEmpty)
                  Text(
                    subtitle,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 11,
                      color: AveraTokens.textFaint,
                    ),
                  ),
              ],
            ),
          ),
          if (trailing != null) trailing!,
        ],
      ),
    );
  }
}

class SectionHead extends StatelessWidget {
  const SectionHead({
    super.key,
    required this.title,
    this.count = '',
    this.trailing,
  });

  final String title;
  final String count;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        Expanded(
          child: Row(
            children: [
              Flexible(
                child: Text(
                  title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: AveraTokens.tTitle - 1,
                    fontWeight: FontWeight.bold,
                    color: AveraTokens.textPrimary,
                  ),
                ),
              ),
              if (count.isNotEmpty) ...[
                const SizedBox(width: 6),
                Text(
                  count,
                  style: const TextStyle(
                    fontSize: 11,
                    color: AveraTokens.textFaint,
                  ),
                ),
              ],
            ],
          ),
        ),
        if (trailing != null) ...[
          const SizedBox(width: 8),
          trailing!,
        ],
      ],
    );
  }
}

/// Discrete capsule selector replacing continuous `Slider` inside scrollable pages
/// (DESIGN_UI_RULES.md §2.5: prevents gesture conflict in vertical scroll views).
class DiscretePillSelector<T> extends StatelessWidget {
  const DiscretePillSelector({
    super.key,
    required this.options,
    required this.current,
    required this.labelBuilder,
    required this.onSelected,
  });

  final List<T> options;
  final T current;
  final String Function(T) labelBuilder;
  final ValueChanged<T> onSelected;

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      children: options.map((opt) {
        final picked = opt == current;
        return GestureDetector(
          onTap: () => onSelected(opt),
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
            decoration: BoxDecoration(
              color: picked ? pal.accent.withValues(alpha: 0.22) : pal.cardHi,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(
                color: picked ? pal.ink.withValues(alpha: 0.55) : AveraTokens.stroke,
                width: picked ? 1.0 : 0.6,
              ),
            ),
            child: Text(
              labelBuilder(opt),
              style: TextStyle(
                fontSize: 12,
                fontWeight: picked ? FontWeight.w600 : FontWeight.normal,
                color: picked ? pal.ink : AveraTokens.textDim,
              ),
            ),
          ),
        );
      }).toList(),
    );
  }
}

/// Clean boundary-state placeholder (empty / offline / unauthorized / first-run).
class AveraEmptyState extends StatelessWidget {
  const AveraEmptyState({
    super.key,
    required this.icon,
    required this.title,
    this.subtitle = '',
    this.actionLabel,
    this.onAction,
  });

  final IconData icon;
  final String title;
  final String subtitle;
  final String? actionLabel;
  final VoidCallback? onAction;

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return Center(
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 58,
              height: 58,
              decoration: BoxDecoration(
                color: pal.card,
                shape: BoxShape.circle,
                border: Border.all(color: AveraTokens.stroke),
              ),
              child: Icon(icon, size: 26, color: pal.ink),
            ),
            const SizedBox(height: 14),
            Text(
              title,
              textAlign: TextAlign.center,
              style: const TextStyle(
                fontSize: 15,
                fontWeight: FontWeight.w600,
                color: AveraTokens.textPrimary,
              ),
            ),
            if (subtitle.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text(
                subtitle,
                textAlign: TextAlign.center,
                style: const TextStyle(
                  fontSize: 12,
                  color: AveraTokens.textDim,
                  height: 1.45,
                ),
              ),
            ],
            if (actionLabel != null && onAction != null) ...[
              const SizedBox(height: 16),
              GlassPrimaryButton(
                label: actionLabel!,
                height: 38,
                onTap: onAction,
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Unified cached image with obsidian placeholder & graceful fallback.
class AveraCachedImage extends StatelessWidget {
  const AveraCachedImage({
    super.key,
    required this.url,
    this.fit = BoxFit.cover,
    this.width,
    this.height,
    this.borderRadius,
    this.errorWidget,
  });

  final String url;
  final BoxFit fit;
  final double? width;
  final double? height;
  final BorderRadius? borderRadius;
  final Widget? errorWidget;

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    Widget img;
    if (url.isEmpty) {
      img = errorWidget ?? _placeholder(pal);
    } else {
      img = CachedNetworkImage(
        imageUrl: url,
        width: width,
        height: height,
        fit: fit,
        fadeInDuration: const Duration(milliseconds: 180),
        placeholder: (_, _) => _placeholder(pal),
        errorWidget: (_, _, _) => errorWidget ?? _placeholder(pal),
      );
    }
    if (borderRadius != null) {
      return ClipRRect(borderRadius: borderRadius!, child: img);
    }
    return img;
  }

  Widget _placeholder(AveraPalette pal) => Container(
        width: width,
        height: height,
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [pal.cardHi, pal.card],
          ),
        ),
        alignment: Alignment.center,
        child: Icon(
          Icons.movie_outlined,
          size: 24,
          color: AveraTokens.textFaint.withValues(alpha: 0.45),
        ),
      );
}
