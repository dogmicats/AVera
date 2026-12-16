import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../core/experience_focus.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'glass_kit.dart';
import 'mark_badges.dart';

/// Unified media poster card (1:1 from amane-hap PosterCard.ets + DESIGN_UI_RULES.md §2).
///
/// Features:
/// - Adaptive width with strict `0.704` poster aspectRatio (zero hardcoded cardWidth in grids)
/// - `1px` subtle hairline border on obsidian canvas
/// - Top-right stack: `MarkBadges` (server-only) + gold score + personal rating badge
/// - Bottom progress gradient + `3px` accent progress bar when playback position > 0
/// - Clear offline indicator when `!item.isOnline`
/// - Unified `formatDisplayTitle(item, template)` across every list page
/// - Spring press scale feedback (`0.96`)
class PosterCard extends StatefulWidget {
  const PosterCard({
    super.key,
    required this.item,
    this.fixedWidth,
    this.showDate = false,
    this.showMyStars = false,
    this.onTap,
  });

  final MediaItem item;
  final double? fixedWidth;
  final bool showDate;
  final bool showMyStars;
  final VoidCallback? onTap;

  @override
  State<PosterCard> createState() => _PosterCardState();
}

class _PosterCardState extends State<PosterCard> {
  bool _pressed = false;

  Widget _maybeScaleDown({required bool enabled, required Widget child}) {
    if (!enabled) return child;
    return FittedBox(
      fit: BoxFit.scaleDown,
      alignment: Alignment.centerRight,
      child: child,
    );
  }

  Widget _buildMyRatingBadge(int rating) {
    final label = rateLabel(rating);
    final style = TextStyle(
      fontSize: 8.5,
      fontWeight: FontWeight.w600,
      color: rateColor(rating),
    );
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 2),
      decoration: BoxDecoration(
        color: const Color(0xBF0B0B0F),
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: const Color(0x26FFFFFF), width: 0.5),
      ),
      child: !widget.showMyStars
          ? Text(label, style: style)
          : LayoutBuilder(
              builder: (context, bounds) {
                final stars = '$rating星';
                final full = '$stars $label'.trim();
                final fit = TextPainter(
                  text: TextSpan(
                    text: full,
                    style: DefaultTextStyle.of(context).style.merge(style),
                  ),
                  textDirection: Directionality.of(context),
                  textScaler: MediaQuery.textScalerOf(context),
                  maxLines: 1,
                )..layout(maxWidth: bounds.maxWidth);
                final compact = fit.didExceedMaxLines;
                fit.dispose();
                return FittedBox(
                  fit: BoxFit.scaleDown,
                  alignment: Alignment.centerRight,
                  child: Text(
                    compact ? stars : full,
                    semanticsLabel: full,
                    maxLines: 1,
                    softWrap: false,
                    style: style,
                  ),
                );
              },
            ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final item = widget.item;
    final posterUrl = app.api.resolveUrl(item.bestPoster);
    final displayTitle = formatDisplayTitle(
      item,
      fields: app.preferences.cardTitleFields,
      separator: app.preferences.cardTitleSeparator,
    );
    final ratio = item.history.progressRatio;
    final sc = scoreText(item.score);

    final posterBox = Container(
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(AveraTokens.rImg),
        border: Border.all(color: AveraTokens.stroke, width: 1),
        color: pal.card,
      ),
      clipBehavior: Clip.antiAlias,
      child: Stack(
        children: [
          AspectRatio(
            aspectRatio: 0.704,
            child: AveraCachedImage(url: posterUrl, fit: BoxFit.cover),
          ),

          // Offline cold-drive indicator (top-left)
          if (!item.isOnline)
            Positioned(
              bottom: ratio > 0 ? 8 : 6,
              left: 6,
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 2),
                decoration: BoxDecoration(
                  color: const Color(0xCC0B0B0F),
                  borderRadius: BorderRadius.circular(5),
                  border: Border.all(color: AveraTokens.strokeHi, width: 0.5),
                ),
                child: const Text(
                  '离线',
                  style: TextStyle(
                    fontSize: 8.5,
                    fontWeight: FontWeight.w600,
                    color: AveraTokens.textDim,
                  ),
                ),
              ),
            ),

          // Top-right stack: MarkBadges + upstream score + personal rating
          if (sc.isNotEmpty || item.marks.isNotEmpty || item.myRating > 0)
            Positioned(
              top: 6,
              left: widget.showMyStars ? 6.0 : null,
              right: 6,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  _maybeScaleDown(
                    enabled: widget.showMyStars,
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        if (item.marks.isNotEmpty)
                          MarkBadges(
                            marks: item.marks,
                            max: 2,
                            badgeSize: 8,
                            onDark: true,
                          ),
                        if (sc.isNotEmpty) ...[
                          if (item.marks.isNotEmpty) const SizedBox(width: 3),
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 2),
                            decoration: BoxDecoration(
                              color: const Color(0xBF0B0B0F),
                              borderRadius: BorderRadius.circular(6),
                              border: Border.all(color: const Color(0x26FFFFFF), width: 0.5),
                            ),
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                const Icon(Icons.star_rounded, size: 10, color: AveraTokens.gold),
                                const SizedBox(width: 2),
                                Text(
                                  sc,
                                  style: const TextStyle(
                                    fontSize: 10,
                                    fontWeight: FontWeight.w500,
                                    color: AveraTokens.gold,
                                    fontFeatures: [FontFeature.tabularFigures()],
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                  if (item.myRating > 0) ...[
                    const SizedBox(height: 3),
                    _buildMyRatingBadge(item.myRating),
                  ],
                ],
              ),
            ),

          // Bottom playback progress bar (never full-height overlay!)
          if (ratio > 0)
            Positioned(
              left: 0,
              right: 0,
              bottom: 0,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Container(
                    height: 20,
                    decoration: const BoxDecoration(
                      gradient: LinearGradient(
                        begin: Alignment.topCenter,
                        end: Alignment.bottomCenter,
                        colors: [Colors.transparent, Color(0x99000000)],
                      ),
                    ),
                  ),
                  LinearProgressIndicator(
                    value: ratio.clamp(0.02, 1.0),
                    minHeight: 3,
                    color: pal.accent,
                    backgroundColor: const Color(0x4DFFFFFF),
                  ),
                ],
              ),
            ),
        ],
      ),
    );

    final content = AnimatedScale(
      scale: _pressed ? 0.96 : 1.0,
      duration: const Duration(milliseconds: 140),
      curve: Curves.easeOutCubic,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          posterBox,
          const SizedBox(height: 6),
          Text(
            item.number.isNotEmpty ? item.number : displayTitle,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w500,
              color: AveraTokens.textPrimary,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            item.number.isNotEmpty
                ? (displayTitle.startsWith(item.number)
                    ? displayTitle.replaceFirst(RegExp('^${RegExp.escape(item.number)}\\s*[·\\-]?\\s*'), '').trim()
                    : displayTitle)
                : (item.actors.isNotEmpty ? item.actors.join(' / ') : ' '),
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 10.5,
              color: AveraTokens.textDim,
            ),
          ),
          if (widget.showDate && item.releaseDate.length >= 4) ...[
            const SizedBox(height: 2),
            Text(
              dateText(item.releaseDate),
              maxLines: 1,
              style: const TextStyle(
                fontSize: 9.5,
                color: AveraTokens.textFaint,
                fontFeatures: [FontFeature.tabularFigures()],
              ),
            ),
          ],
        ],
      ),
    );

    final interactive = GestureDetector(
      onTapDown: (_) => setState(() => _pressed = true),
      onTapUp: (_) => setState(() => _pressed = false),
      onTapCancel: () => setState(() => _pressed = false),
      onTap: widget.onTap,
      behavior: HitTestBehavior.opaque,
      child: content,
    );

    final card = widget.fixedWidth != null
        ? SizedBox(width: widget.fixedWidth, child: interactive)
        : interactive;
    return ExperienceFocusItem(
      itemId: item.id,
      api: app.api,
      loggedIn: app.isLoggedIn,
      child: card,
    );
  }
}
