import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../core/experience_focus.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'glass_kit.dart';
import 'mark_badges.dart';
import 'tonight.dart';

BoxDecoration coverHintDecoration(CoverHint h, AveraPalette pal) {
  final v = h.variant % 6;
  const b = [Alignment.topLeft, Alignment.topCenter, Alignment.topRight];
  const e = [
    Alignment.bottomRight,
    Alignment.bottomCenter,
    Alignment.bottomLeft,
  ];
  final highlight = Color.alphaBlend(pal.soft, pal.cardHi);
  return BoxDecoration(
    gradient: LinearGradient(
      begin: b[v % 3],
      end: e[v % 3],
      colors: v.isEven ? [highlight, pal.card] : [pal.card, highlight],
    ),
  );
}

Widget coverHintAccentBar(CoverHint h, AveraPalette pal, {bool compact = false}) {
  final v = h.variant % 6;
  return Row(
    mainAxisSize: MainAxisSize.min,
    children: [
      Container(
        width: compact ? 18 : 24,
        height: 3,
        decoration: BoxDecoration(
          color: v.isEven ? pal.accent : pal.accent2,
          borderRadius: BorderRadius.circular(2),
        ),
      ),
      if (h.cloud) ...[
        const SizedBox(width: 4),
        Container(
          width: 6,
          height: 3,
          decoration: BoxDecoration(
            color: v.isEven ? pal.accent2 : pal.accent,
            borderRadius: BorderRadius.circular(2),
          ),
        ),
      ],
    ],
  );
}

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
    this.allowTonight = true,
    this.showAvailability = true,
    this.showFileFact = false,
    this.sortKey = '',
    this.onTap,
  });

  final MediaItem item;
  final double? fixedWidth;
  final bool showDate;
  final bool showMyStars;
  final bool allowTonight;
  // In the comparison sheet the full source state is already shown next to the cover.
  final bool showAvailability;
  final bool showFileFact;
  final String sortKey;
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

  Widget _coverHintBox(
    CoverHint h,
    AveraPalette pal, {
    bool hasCaption = false,
    String? detailOverride,
  }) {
    final detail = detailOverride ?? h.detail;
    return MediaQuery.withClampedTextScaling(
      maxScaleFactor: 1.25,
      child: LayoutBuilder(
        builder: (_, c) {
          final compact = c.maxWidth < 110 || c.maxHeight < 155;
          final sub =
              hasCaption || compact
                  ? h.creator
                  : [
                    h.creator,
                    h.group,
                  ].where((s) => s.isNotEmpty).toSet().join(' · ');
          final tiny = c.maxHeight < 100 || c.maxWidth < 72;
          return Container(
            padding: EdgeInsets.fromLTRB(
              compact ? 7 : 10,
              tiny ? 6 : 24,
              compact ? 7 : 10,
              widget.showAvailability &&
                      (widget.item.sourceCount == 0 || !widget.item.isOnline) &&
                      !tiny
                  ? 29
                  : (compact ? 10 : 14),
            ),
            decoration: coverHintDecoration(h, pal),
            child: Column(
              mainAxisAlignment: MainAxisAlignment.end,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (!tiny) coverHintAccentBar(h, pal, compact: compact),
                if (sub.isNotEmpty && (c.maxHeight >= 80 || h.title.isEmpty)) ...[
                  const SizedBox(height: 5),
                  Text(
                    sub,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: compact ? 9.5 : 10.5,
                      color: pal.ink,
                    ),
                  ),
                ],
                if (h.title.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Flexible(
                    child: Text(
                      h.title,
                      maxLines: compact ? 3 : 4,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: compact ? 11.5 : 13,
                        fontWeight: FontWeight.w700,
                        height: 1.25,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                  ),
                ],
                if (!hasCaption && !compact && detail.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(
                    detail,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 10.5,
                      color: AveraTokens.textFaint,
                    ),
                  ),
                ],
              ],
            ),
          );
        },
      ),
    );
  }

  String _formatFileFactLine(
    MediaItem item,
    bool simpleCaption,
    String hintDetail,
    String displayTitle,
  ) {
    final f = item.fileFact;
    if (!widget.showFileFact) return '';
    if (widget.sortKey == 'length') {
      final measured = f?.displaySeconds;
      if (measured != null && measured > 0 && f != null) {
        final label = f.missing || !f.online
            ? '离线记录'
            : (f.displayParts > 1 ? '分段合计' : '实测');
        return '$label ${clock(measured)}';
      }
      return item.catalogLengthSec > 0
          ? '资料标注 ${clock(item.catalogLengthSec)}'
          : '时长未知';
    }
    if (f == null || f.missing) return '';
    final b = f.displayBytes;
    final s = f.displaySeconds;
    final p = f.displayParts;
    final validBytes = (b != null && b > 0) ? b : null;
    final validSec = (s != null && s > 0) ? s : null;
    final sizeSeg = validBytes == null ? '' : validBytes >= 1048576 && validBytes < 10485760
        ? '${double.parse((validBytes / 1048576).toStringAsFixed(2))} MiB'
        : sizeText(validBytes);
    final dur =
        validSec == null
            ? ''
            : (validSec >= 60 ? '${(validSec / 60).round()}分' : '$validSec秒');
    final parts = <String>[];
    if (validBytes == null && validSec == null) {
      parts.add('大小/时长未知');
    } else {
      parts.add(validBytes != null ? sizeSeg : '大小未知');
      parts.add(validSec != null ? dur : '时长未知');
    }
    if (p > 1) {
      parts.add('$p段合');
    } else if (f.label.isNotEmpty &&
        f.label != item.number &&
        !displayTitle.contains(f.label)) {
      parts.add(f.label);
    }
    if (!f.online && item.isOnline) {
      parts.add('离线');
    }
    if (simpleCaption && hintDetail.isNotEmpty) {
      final detailSegs = hintDetail
          .split(RegExp(r'\s*·\s*'))
          .map((seg) => seg.trim())
          .where((seg) => seg.isNotEmpty)
          .toSet();
      parts.removeWhere((seg) => seg != sizeSeg && detailSegs.contains(seg));
    }
    return parts.join(' · ');
  }

  String _formatDateLine(
    MediaItem item,
    bool simpleCaption,
    String hintDetail,
  ) {
    if (!widget.showDate) return '';
    if (widget.sortKey == 'first_source' && item.firstSourceAt.length >= 4) {
      return '首次文件 ${dateText(item.firstSourceAt)}';
    }
    if (widget.sortKey == 'latest_source' && item.latestSourceAt.length >= 4) {
      return '新增片源 ${dateText(item.latestSourceAt)}';
    }
    if (widget.sortKey == 'metadata_updated' &&
        item.metadataUpdatedAt.length >= 4) {
      return '资料更新 ${dateText(item.metadataUpdatedAt)}';
    }
    if (item.releaseDate.length >= 4 &&
        (!simpleCaption || !hintDetail.contains(dateText(item.releaseDate)))) {
      return dateText(item.releaseDate);
    }
    return '';
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final item = widget.item;
    final hint = item.coverHint;
    final explicit =
        item.poster.trim().isNotEmpty ? item.poster.trim() : item.fanart.trim();
    final posterUrl =
        hint != null
            ? (explicit.isEmpty ? '' : app.api.resolveUrl(explicit))
            : app.api.resolveUrl(item.bestPoster);
    final rawDisplayTitle = formatDisplayTitle(
      item,
      fields: app.preferences.cardTitleFields,
      separator: app.preferences.cardTitleSeparator,
    );
    final serverTitle = item.displayTitle.trim();
    final cleanedServerTitle =
        item.number.isNotEmpty && serverTitle.startsWith(item.number)
            ? serverTitle
                .replaceFirst(
                  RegExp('^${RegExp.escape(item.number)}\\s*[·\\-]?\\s*'),
                  '',
                )
                .trim()
            : serverTitle;
    final displayTitle = (() {
      if (serverTitle.isEmpty) return rawDisplayTitle;
      if (!app.preferences.cardTitleFields.contains('title')) {
        return rawDisplayTitle.isNotEmpty ? rawDisplayTitle : serverTitle;
      }
      final rawTitle = item.title.trim();
      if (rawTitle.isNotEmpty && rawDisplayTitle.contains(rawTitle)) {
        final replacement =
            cleanedServerTitle.isNotEmpty ? cleanedServerTitle : serverTitle;
        return rawDisplayTitle.replaceFirst(rawTitle, replacement);
      }
      if (rawTitle.isEmpty) {
        final parts = <String>[];
        for (final f in app.preferences.cardTitleFields) {
          switch (f) {
            case 'number':
              if (item.number.trim().isNotEmpty) parts.add(item.number.trim());
              break;
            case 'title':
              final t = cleanedServerTitle.isNotEmpty
                  ? cleanedServerTitle
                  : serverTitle;
              if (t.isNotEmpty && !parts.contains(t)) parts.add(t);
              break;
            case 'actors':
              if (item.actors.isNotEmpty) parts.add(item.actors.join(' / '));
              break;
            default:
              break;
          }
        }
        if (parts.isNotEmpty) {
          return parts.join(app.preferences.cardTitleSeparator);
        }
      }
      return rawDisplayTitle.isNotEmpty ? rawDisplayTitle : serverTitle;
    })();
    final isMetadataOnly = item.sourceCount == 0;
    final originBadge = item.metadataOrigin?.badgeLabel ?? '';
    final availabilityLabel = isMetadataOnly
        ? (originBadge.isNotEmpty ? originBadge : '只有资料')
        : '离线';
    final simpleCaption =
        hint != null &&
        posterUrl.isEmpty &&
        app.preferences.cardTitleFields.join(',') == 'number,title,actors';
    final coverCaption =
        simpleCaption
            ? [
              if (item.number != hint.title) item.number,
              hint.group,
            ].where((part) => part.isNotEmpty).toSet().join(' · ')
            : '';
    final ratio = item.history.progressRatio;
    final sc = scoreText(item.score);
    final hintDetail = widget.showFileFact && item.fileFact?.missing == false
        ? (hint?.caption ?? hint?.detail ?? '')
        : (hint?.detail ?? '');
    final factLine = _formatFileFactLine(
      item,
      simpleCaption,
      hintDetail,
      displayTitle,
    );
    final dateLine = _formatDateLine(item, simpleCaption, hintDetail);
    final hintCloud = hint?.cloud ?? false;
    final showDetailRow =
        simpleCaption &&
        (hintDetail.isNotEmpty || (hintCloud && factLine.isEmpty));
    final showCloudOnFact =
        simpleCaption && hintCloud && !showDetailRow && factLine.isNotEmpty;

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
            child:
                hint != null && posterUrl.isEmpty
                    ? _coverHintBox(
                      hint,
                      pal,
                      hasCaption: simpleCaption,
                      detailOverride: hintDetail,
                    )
                    : AveraCachedImage(
                      url: posterUrl,
                      fit: BoxFit.cover,
                      errorWidget:
                          hint != null
                              ? _coverHintBox(
                                hint,
                                pal,
                                detailOverride: hintDetail,
                              )
                              : null,
                    ),
          ),

          if (widget.showAvailability && (isMetadataOnly || !item.isOnline))
            Positioned(
              bottom: ratio > 0 ? 8 : 6,
              left: 6,
              right: 6,
              child: Align(
                alignment: Alignment.bottomLeft,
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 2),
                  decoration: BoxDecoration(
                    color: const Color(0xCC0B0B0F),
                    borderRadius: BorderRadius.circular(5),
                    border: Border.all(color: AveraTokens.strokeHi, width: 0.5),
                  ),
                  child: Text(
                    availabilityLabel,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 8.5,
                      fontWeight: FontWeight.w600,
                      color: AveraTokens.textDim,
                    ),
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

          if (widget.allowTonight && widget.onTap != null && app.isLoggedIn && item.id > 0)
            Positioned.fill(
              child: IgnorePointer(
                child: ListenableBuilder(
                  listenable: app.tonight,
                  builder: (_, __) => app.tonight.contains(item.id)
                      ? DecoratedBox(
                          decoration: BoxDecoration(
                            border: Border.all(color: pal.accent, width: 2),
                            borderRadius: BorderRadius.circular(AveraTokens.rImg),
                          ),
                        )
                      : const SizedBox.shrink(),
                ),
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
          if (simpleCaption) ...[
            if (coverCaption.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text(
                coverCaption,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w500,
                  color: AveraTokens.textPrimary,
                ),
              ),
            ],
            if (showDetailRow) ...[
              const SizedBox(height: 3),
              Row(
                children: [
                  if (hintCloud) ...[
                    const Icon(
                      Icons.cloud_outlined,
                      size: 12,
                      color: AveraTokens.textDim,
                    ),
                    const SizedBox(width: 4),
                  ],
                  Flexible(
                    child: Text(
                      hintDetail,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 10.5,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  ),
                ],
              ),
            ],
          ] else ...[
            const SizedBox(height: 6),
            Text(
              item.number.isNotEmpty
                  ? item.number
                  : (serverTitle.isNotEmpty ? serverTitle : displayTitle),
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
                      ? displayTitle
                          .replaceFirst(
                            RegExp(
                              '^${RegExp.escape(item.number)}\\s*[·\\-]?\\s*',
                            ),
                            '',
                          )
                          .trim()
                      : displayTitle)
                  : (item.actors.isNotEmpty ? item.actors.join(' / ') : ' '),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 10.5,
                color: AveraTokens.textDim,
              ),
            ),
          ],
          if (factLine.isNotEmpty) ...[
            SizedBox(
              height:
                  (simpleCaption && coverCaption.isEmpty && !showDetailRow)
                      ? 4
                      : 2,
            ),
            if (showCloudOnFact)
              Row(
                children: [
                  Icon(
                    Icons.cloud_outlined,
                    size: 12,
                    color: (item.fileFact?.online ?? true)
                        ? AveraTokens.textDim
                        : AveraTokens.textFaint,
                  ),
                  const SizedBox(width: 4),
                  Flexible(
                    child: Text(
                      factLine,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 9.5,
                        color: (item.fileFact?.online ?? true)
                            ? AveraTokens.textDim
                            : AveraTokens.textFaint,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  ),
                ],
              )
            else
              Text(
                factLine,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 9.5,
                  color: (item.fileFact?.online ?? true)
                      ? AveraTokens.textDim
                      : AveraTokens.textFaint,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
          ],
          if (dateLine.isNotEmpty) ...[
            const SizedBox(height: 2),
            Text(
              dateLine,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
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
      onLongPress: widget.allowTonight && widget.onTap != null && app.isLoggedIn && item.id > 0
          ? () => toggleTonight(context, item.id)
          : null,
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
