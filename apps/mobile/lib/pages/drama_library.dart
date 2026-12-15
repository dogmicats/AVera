part of 'short_drama_page.dart';

final RegExp _kSingleLineWsRe = RegExp(r'\s+');

String _sanitizeSingleLine(dynamic raw) {
  final cleaned = _sanitizeNotice(raw);
  if (cleaned.isEmpty) return '';
  return cleaned.replaceAll(_kSingleLineWsRe, ' ').trim();
}

String _safeDramaPosterUrl(AveraApiClient api, dynamic raw) {
  if (raw is! String) return '';
  final ref = Uri.tryParse(raw.trim());
  if (ref == null ||
      ref.hasScheme ||
      ref.hasAuthority ||
      ref.hasFragment ||
      !RegExp(r'^/api/v1/media/(asset|thumb/[1-9]\d*)$').hasMatch(ref.path) ||
      (ref.queryParameters['sig'] ?? '').isEmpty ||
      (ref.queryParameters['exp'] ?? '').isEmpty) {
    return '';
  }
  return api.resolveUrl(ref.toString());
}

class _DramaVersion {
  const _DramaVersion({
    required this.canonicalKey,
    required this.fileKey,
    required this.label,
    required this.online,
  });

  final String canonicalKey;
  final String fileKey;
  final String label;
  final bool online;
}

class _DramaLibraryEpisode {
  const _DramaLibraryEpisode({
    required this.number,
    required this.season,
    required this.label,
    required this.listed,
    required this.versions,
  });

  final int number;
  final int season;
  final String label;
  final bool listed;
  final List<_DramaVersion> versions;

  bool get hasLocal => versions.isNotEmpty;
  bool get hasOnline => versions.any((v) => v.online);
}

class _DramaLibrary {
  const _DramaLibrary({
    required this.state,
    required this.summary,
    required this.missing,
    required this.note,
    required this.episodes,
  });

  final String state;
  final String summary;
  final String missing;
  final String note;
  final List<_DramaLibraryEpisode> episodes;

  bool get isReady => state == 'ready';

  int get localCount => episodes.where((ep) => ep.hasLocal).length;

  int get missingCount =>
      isReady ? episodes.where((ep) => ep.listed && !ep.hasLocal).length : 0;

  bool isEpisodeMissing(_DramaLibraryEpisode ep) =>
      isReady && ep.listed && !ep.hasLocal;

  String get safeMissing => isReady ? missing : '';

  String get displaySummary {
    if (summary.isNotEmpty) return summary;
    if (isReady && localCount > 0) return '本地 $localCount 集';
    return '';
  }
}

_DramaLibrary? _parseDramaLibrary(dynamic raw) {
  if (raw is! Map) return null;
  final map = Map<String, dynamic>.from(raw);
  final rawState =
      map['state'] is String ? (map['state'] as String).trim() : '';
  const validStates = {'ready', 'unconfigured', 'ambiguous', 'pending'};
  final state = validStates.contains(rawState) ? rawState : '';
  final summary = _sanitizeSingleLine(map['summary']);
  final missing = _sanitizeSingleLine(map['missing']);
  final note = _sanitizeNotice(map['note']);

  final episodes = <_DramaLibraryEpisode>[];
  final rawEps = map['episodes'];
  if (rawEps is List) {
    for (final entry in rawEps) {
      if (entry is! Map) continue;
      final ep = Map<String, dynamic>.from(entry);
      final number = _toSafeInt(ep['number']);
      final season = _toSafeInt(ep['season']);
      if (number <= 0) continue;
      final safeNum = number;
      final safeSeason = season > 0 ? season : 0;
      final rawLabel = _sanitizeSingleLine(ep['label']);
      final label =
          rawLabel.isNotEmpty
              ? rawLabel
              : safeNum > 0
              ? (safeSeason > 0
                  ? '第 $safeSeason 季 第 $safeNum 集'
                  : '第 $safeNum 集')
              : '分集';
      final versions = <_DramaVersion>[];
      final rawVersions = ep['versions'];
      if (rawVersions is List) {
        for (final vEntry in rawVersions) {
          if (vEntry is! Map) continue;
          final v = Map<String, dynamic>.from(vEntry);
          final itemId = _toSafeInt(v['item_id']);
          final sourceId = _toSafeInt(v['source_id']);
          final ck =
              v['canonical_key'] is String
                  ? (v['canonical_key'] as String).trim()
                  : '';
          final fk =
              v['file_key'] is String ? (v['file_key'] as String).trim() : '';
          if (sourceId <= 0 ||
              itemId <= 0 ||
              ck.isEmpty ||
              fk != 'f$sourceId') {
            continue;
          }
          versions.add(
            _DramaVersion(
              canonicalKey: ck,
              fileKey: fk,
              label: _sanitizeSingleLine(v['label']),
              online: v['online'] == true,
            ),
          );
        }
      }
      episodes.add(
        _DramaLibraryEpisode(
          number: safeNum,
          season: safeSeason,
          label: label,
          listed: ep['listed'] == true,
          versions: versions,
        ),
      );
    }
  }

  if (state.isEmpty && summary.isEmpty && note.isEmpty && episodes.isEmpty) {
    return null;
  }

  return _DramaLibrary(
    state: state,
    summary: summary,
    missing: state == 'ready' ? missing : '',
    note: note,
    episodes: episodes,
  );
}

List<int> _extractEpisodeNumbers(dynamic rawEpisodes) {
  if (rawEpisodes is! List) return const [];
  final out = <int>[];
  final seen = <int>{};
  for (final entry in rawEpisodes) {
    if (entry is! Map) continue;
    final n = _toSafeInt(entry['number']);
    if (n > 0 && seen.add(n)) {
      out.add(n);
    }
  }
  return out;
}

List<int> _sortedFreshNumbers(dynamic raw) {
  if (raw is! List) return const [];
  final out = <int>{};
  for (final entry in raw) {
    final n = _toSafeInt(entry);
    if (n > 0) out.add(n);
  }
  final list = out.toList()..sort();
  return list;
}

String _formatSourceProgress(_Record item) {
  final status = _sanitizeSingleLine(item['status']);
  if (status.isNotEmpty) return status;
  final reported = _toSafeInt(item['reported']);
  if (reported > 0) {
    return item['complete'] == true ? '全 $reported 集' : '已列 $reported 集';
  }
  return '';
}

void _openDramaVersion(BuildContext context, _DramaVersion version) {
  Navigator.of(context).push<void>(
    MaterialPageRoute(
      builder:
          (_) => DetailPage(
            canonicalKey: version.canonicalKey,
            initialFileKey: version.fileKey,
            autoPlayOnEnter: version.online,
          ),
    ),
  );
}

class _DramaPoster extends StatefulWidget {
  const _DramaPoster({
    required this.url,
    required this.title,
    this.width = 74,
    this.height = 104,
  });

  final String url;
  final String title;
  final double width;
  final double height;

  @override
  State<_DramaPoster> createState() => _DramaPosterState();
}

class _DramaPosterState extends State<_DramaPoster> {
  String _failedUrl = '';

  @override
  void didUpdateWidget(covariant _DramaPoster oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.url != widget.url) {
      _failedUrl = '';
    }
  }

  void _markFailed(String url) {
    if (!mounted || url.isEmpty || _failedUrl == url) return;
    setState(() => _failedUrl = url);
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.of(context).palette;
    final cleanTitle =
        widget.title.trim().isNotEmpty ? widget.title.trim() : '短剧';
    final showImage = widget.url.isNotEmpty && _failedUrl != widget.url;

    final fallback = Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 8),
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [pal.accent.withValues(alpha: 0.16), pal.cardHi, pal.card],
        ),
      ),
      alignment: Alignment.center,
      child: Text(
        cleanTitle,
        maxLines: 3,
        overflow: TextOverflow.ellipsis,
        textAlign: TextAlign.center,
        style: const TextStyle(
          fontSize: 11.5,
          fontWeight: FontWeight.w700,
          height: 1.3,
          color: AveraTokens.textPrimary,
        ),
      ),
    );

    return ClipRRect(
      borderRadius: BorderRadius.circular(AveraTokens.rImg),
      child: Container(
        width: widget.width,
        height: widget.height,
        decoration: BoxDecoration(
          color: pal.cardHi,
          borderRadius: BorderRadius.circular(AveraTokens.rImg),
          border: Border.all(color: AveraTokens.stroke, width: 0.6),
        ),
        child: Stack(
          fit: StackFit.expand,
          children: [
            fallback,
            if (showImage)
              Image.network(
                widget.url,
                key: ValueKey<String>(widget.url),
                fit: BoxFit.cover,
                width: widget.width,
                height: widget.height,
                gaplessPlayback: true,
                frameBuilder: (_, child, frame, wasSynchronouslyLoaded) {
                  if (wasSynchronouslyLoaded || frame != null) {
                    return ColoredBox(color: pal.cardHi, child: child);
                  }
                  return const SizedBox.shrink();
                },
                errorBuilder: (_, __, ___) {
                  WidgetsBinding.instance.addPostFrameCallback(
                    (_) => _markFailed(widget.url),
                  );
                  return const SizedBox.shrink();
                },
              ),
          ],
        ),
      ),
    );
  }
}

class _DramaBadge extends StatelessWidget {
  const _DramaBadge({
    required this.label,
    required this.fillColor,
    required this.borderColor,
    required this.textColor,
    this.bold = false,
  });

  final String label;
  final Color fillColor;
  final Color borderColor;
  final Color textColor;
  final bool bold;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: fillColor,
        borderRadius: BorderRadius.circular(AveraTokens.rPill),
        border: Border.all(color: borderColor, width: 0.6),
      ),
      child: Text(
        label,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          fontSize: 11,
          height: 1.25,
          fontWeight: bold ? FontWeight.w600 : FontWeight.normal,
          color: textColor,
        ),
      ),
    );
  }
}

class _DramaStatusSummary extends StatelessWidget {
  const _DramaStatusSummary({
    required this.pal,
    this.library,
    this.following = false,
    this.freshNumbers = const [],
    this.savedPoolCount = 0,
  });

  final AveraPalette pal;
  final _DramaLibrary? library;
  final bool following;
  final List<int> freshNumbers;
  final int savedPoolCount;

  @override
  Widget build(BuildContext context) {
    final lib = library;
    final libSummary = lib?.displaySummary ?? '';
    final libMissing = lib?.safeMissing ?? '';
    final missingFallback =
        lib != null && lib.isReady && libMissing.isEmpty && lib.missingCount > 0
            ? '本地缺 ${lib.missingCount} 集'
            : '';
    final missingText = libMissing.isNotEmpty ? libMissing : missingFallback;
    final hasLocalReady = lib != null && lib.isReady && lib.localCount > 0;
    final hasAnyChip =
        libSummary.isNotEmpty ||
        following ||
        savedPoolCount > 0 ||
        missingText.isNotEmpty ||
        freshNumbers.isNotEmpty;

    if (!hasAnyChip) return const SizedBox.shrink();

    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(top: 7),
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 7),
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(AveraTokens.rImg),
        border: Border.all(color: AveraTokens.stroke, width: 0.5),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (libSummary.isNotEmpty || following || savedPoolCount > 0)
            Wrap(
              spacing: 6,
              runSpacing: 5,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                if (libSummary.isNotEmpty)
                  _DramaBadge(
                    label: libSummary,
                    fillColor:
                        hasLocalReady
                            ? pal.accent.withValues(alpha: 0.18)
                            : pal.card,
                    borderColor:
                        hasLocalReady
                            ? pal.ink.withValues(alpha: 0.45)
                            : AveraTokens.stroke,
                    textColor: hasLocalReady ? pal.ink : AveraTokens.textDim,
                    bold: hasLocalReady,
                  ),
                if (following)
                  _DramaBadge(
                    label: '已追更',
                    fillColor: pal.accent.withValues(alpha: 0.14),
                    borderColor: pal.ink.withValues(alpha: 0.36),
                    textColor: pal.ink,
                    bold: true,
                  ),
                if (savedPoolCount > 0)
                  _DramaBadge(
                    label: '$savedPoolCount 条已留在订阅池',
                    fillColor: pal.accent.withValues(alpha: 0.14),
                    borderColor: pal.ink.withValues(alpha: 0.36),
                    textColor: pal.ink,
                  ),
              ],
            ),
          if (missingText.isNotEmpty) ...[
            if (libSummary.isNotEmpty || following || savedPoolCount > 0)
              const SizedBox(height: 5),
            Text(
              missingText,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w600,
                height: 1.35,
                color: AveraTokens.gold,
              ),
            ),
          ],
          if (freshNumbers.isNotEmpty) ...[
            if (libSummary.isNotEmpty ||
                following ||
                savedPoolCount > 0 ||
                missingText.isNotEmpty)
              const SizedBox(height: 5),
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Padding(
                  padding: const EdgeInsets.only(top: 5, right: 6),
                  child: Container(
                    width: 6,
                    height: 6,
                    decoration: BoxDecoration(
                      color: pal.ink,
                      shape: BoxShape.circle,
                    ),
                  ),
                ),
                Expanded(
                  child: Text(
                    '新集提醒：第 ${freshNumbers.take(8).join("、")} 集${freshNumbers.length > 8 ? " 等" : ""}',
                    maxLines: 3,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w600,
                      height: 1.35,
                      color: pal.ink,
                    ),
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _DramaLibraryPanel extends StatefulWidget {
  const _DramaLibraryPanel({
    super.key,
    required this.pal,
    required this.library,
    required this.legacyEpisodeNumbers,
    required this.freshNumbers,
    required this.checkedAt,
    required this.disabled,
    required this.checking,
    required this.active,
    required this.manage,
    required this.following,
    required this.reference,
    required this.onOpenVersion,
  });

  final AveraPalette pal;
  final _DramaLibrary? library;
  final List<int> legacyEpisodeNumbers;
  final Set<int> freshNumbers;
  final String checkedAt;
  final bool disabled;
  final bool checking;
  final bool active;
  final bool manage;
  final bool following;
  final bool reference;
  final void Function(_DramaVersion version) onOpenVersion;

  @override
  State<_DramaLibraryPanel> createState() => _DramaLibraryPanelState();
}

class _DramaLibraryPanelState extends State<_DramaLibraryPanel> {
  static const int _initialOverviewLimit = 24;

  bool _showAllOverview = false;
  String _overviewFilter = 'all';

  @override
  void didUpdateWidget(covariant _DramaLibraryPanel oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.key != widget.key) {
      _showAllOverview = false;
      _overviewFilter = 'all';
    }
  }

  Widget _filterChip(String id, String label, String effectiveFilter) {
    final active = effectiveFilter == id;
    return GestureDetector(
      onTap:
          () => setState(() {
            _overviewFilter = id;
            _showAllOverview = false;
          }),
      behavior: HitTestBehavior.opaque,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
        decoration: BoxDecoration(
          color: active ? widget.pal.soft : widget.pal.cardHi,
          borderRadius: BorderRadius.circular(AveraTokens.rPill),
          border: Border.all(
            color:
                active
                    ? widget.pal.ink.withValues(alpha: 0.45)
                    : AveraTokens.stroke,
            width: 0.6,
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 11,
            fontWeight: active ? FontWeight.w600 : FontWeight.normal,
            color: active ? widget.pal.ink : AveraTokens.textDim,
          ),
        ),
      ),
    );
  }

  Widget _versionButton(_DramaVersion version, int index, int total) {
    final pal = widget.pal;
    final hasLabel = version.label.isNotEmpty;
    final title =
        version.online
            ? (hasLabel
                ? '播放 · ${version.label}'
                : total > 1
                ? '播放 · 版本 ${index + 1}'
                : '播放')
            : (hasLabel
                ? '${version.label} · 离线详情'
                : total > 1
                ? '版本 ${index + 1} · 离线详情'
                : '离线 · 查看详情');

    return TextButton(
      onPressed: () => widget.onOpenVersion(version),
      style: TextButton.styleFrom(
        foregroundColor: version.online ? pal.ink : AveraTokens.textDim,
        backgroundColor: version.online ? pal.soft : pal.card,
        minimumSize: const Size(0, 34),
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AveraTokens.rCapsule),
          side: BorderSide(
            color:
                version.online
                    ? pal.ink.withValues(alpha: 0.42)
                    : AveraTokens.stroke,
            width: 0.7,
          ),
        ),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(
            version.online
                ? Icons.play_arrow_rounded
                : Icons.info_outline_rounded,
            size: 14,
            color: version.online ? pal.ink : AveraTokens.textDim,
          ),
          const SizedBox(width: 4),
          Flexible(
            child: Text(
              title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11.5,
                fontWeight:
                    version.online ? FontWeight.w600 : FontWeight.normal,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _localEpisodeRow(_DramaLibraryEpisode ep) {
    final pal = widget.pal;
    final isFresh =
        ep.listed && ep.number > 0 && widget.freshNumbers.contains(ep.number);
    return Container(
      margin: const EdgeInsets.only(bottom: 7),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: pal.cardHi,
        borderRadius: BorderRadius.circular(AveraTokens.rImg),
        border: Border.all(
          color: isFresh ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
          width: 0.6,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                ep.label,
                style: const TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w600,
                  color: AveraTokens.textPrimary,
                ),
              ),
              _DramaBadge(
                label: ep.hasOnline ? '本地可播' : '本地离线',
                fillColor:
                    ep.hasOnline
                        ? pal.accent.withValues(alpha: 0.16)
                        : pal.card,
                borderColor:
                    ep.hasOnline
                        ? pal.ink.withValues(alpha: 0.40)
                        : AveraTokens.stroke,
                textColor: ep.hasOnline ? pal.ink : AveraTokens.textDim,
              ),
              if (isFresh)
                _DramaBadge(
                  label: '新提醒',
                  fillColor: pal.soft,
                  borderColor: pal.ink.withValues(alpha: 0.45),
                  textColor: pal.ink,
                  bold: true,
                ),
              if (!ep.listed)
                _DramaBadge(
                  label: '仅本地',
                  fillColor: pal.card,
                  borderColor: AveraTokens.stroke,
                  textColor: AveraTokens.textFaint,
                ),
            ],
          ),
          const SizedBox(height: 7),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (var i = 0; i < ep.versions.length; i++)
                _versionButton(ep.versions[i], i, ep.versions.length),
            ],
          ),
        ],
      ),
    );
  }

  Widget _episodeOverviewPill(_DramaLibrary lib, _DramaLibraryEpisode ep) {
    final pal = widget.pal;
    final isFresh =
        ep.listed && ep.number > 0 && widget.freshNumbers.contains(ep.number);
    final isMissing = lib.isEpisodeMissing(ep);
    final singleVersion = ep.versions.length == 1 ? ep.versions.first : null;

    String suffix = '';
    Color fill = pal.cardHi;
    Color border = AveraTokens.stroke;
    Color text = AveraTokens.textDim;
    bool bold = false;

    if (ep.hasLocal) {
      suffix = ep.hasOnline ? ' · 播放' : ' · 离线';
      if (singleVersion != null &&
          singleVersion.label.isNotEmpty &&
          singleVersion.label != '本地正片') {
        suffix += ' · ${singleVersion.label}';
      }
      fill = ep.hasOnline ? pal.accent.withValues(alpha: 0.16) : pal.cardHi;
      border =
          ep.hasOnline ? pal.ink.withValues(alpha: 0.44) : AveraTokens.stroke;
      text = ep.hasOnline ? pal.ink : AveraTokens.textPrimary;
      bold = ep.hasOnline;
    } else if (isMissing) {
      suffix = ' · 缺';
      fill = AveraTokens.gold.withValues(alpha: 0.12);
      border = AveraTokens.gold.withValues(alpha: 0.45);
      text = AveraTokens.gold;
      bold = true;
    } else if (isFresh) {
      border = pal.ink.withValues(alpha: 0.45);
      text = AveraTokens.textPrimary;
    }

    if (isFresh) {
      suffix = '$suffix · 新';
    }

    final pill = Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 5),
      decoration: BoxDecoration(
        color: fill,
        borderRadius: BorderRadius.circular(AveraTokens.rPill),
        border: Border.all(color: border, width: 0.65),
      ),
      child: Text(
        '${ep.label}$suffix',
        style: TextStyle(
          fontSize: 11.5,
          height: 1.25,
          fontWeight: bold ? FontWeight.w600 : FontWeight.normal,
          color: text,
        ),
      ),
    );

    if (singleVersion != null) {
      return GestureDetector(
        onTap: () => widget.onOpenVersion(singleVersion),
        behavior: HitTestBehavior.opaque,
        child: pill,
      );
    }
    return pill;
  }

  Widget _legacyEpisodePill(int number) {
    final pal = widget.pal;
    final isFresh = widget.freshNumbers.contains(number);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 5),
      decoration: BoxDecoration(
        color: isFresh ? pal.soft : pal.cardHi,
        borderRadius: BorderRadius.circular(AveraTokens.rPill),
        border: Border.all(
          color: isFresh ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
          width: 0.65,
        ),
      ),
      child: Text(
        '第 $number 集${isFresh ? ' · 新提醒' : ''}',
        style: TextStyle(
          fontSize: 11.5,
          height: 1.25,
          fontWeight: isFresh ? FontWeight.w600 : FontWeight.normal,
          color: isFresh ? pal.ink : AveraTokens.textDim,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final pal = widget.pal;
    final lib = widget.library;
    final children = <Widget>[];

    if (widget.checkedAt.isNotEmpty) {
      children.add(
        Padding(
          padding: const EdgeInsets.only(bottom: 4),
          child: Text(
            '上次核对 ${widget.checkedAt}',
            style: const TextStyle(
              fontSize: 11.5,
              color: AveraTokens.textDim,
              height: 1.35,
            ),
          ),
        ),
      );
    }

    if (widget.disabled) {
      children.add(
        Padding(
          padding: const EdgeInsets.only(bottom: 6),
          child: Text(
            lib != null && lib.localCount > 0
                ? '该来源已停用，保留已记录分集，本地片源可继续播放。'
                : '该来源已停用，仅保留已记录分集。',
            style: const TextStyle(
              fontSize: 11.5,
              color: AveraTokens.gold,
              height: 1.4,
            ),
          ),
        ),
      );
    }

    if (lib != null) {
      if (lib.note.isNotEmpty) {
        children.add(
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Text(
              lib.note,
              style: const TextStyle(
                fontSize: 12,
                color: AveraTokens.textDim,
                height: 1.45,
              ),
            ),
          ),
        );
      }

      if (lib.episodes.isNotEmpty) {
        final freshMatches =
            lib.episodes
                .where(
                  (ep) =>
                      ep.listed &&
                      ep.number > 0 &&
                      widget.freshNumbers.contains(ep.number),
                )
                .length;
        final canFilter =
            lib.episodes.length > 6 &&
            ((lib.isReady && lib.missingCount > 0) ||
                freshMatches > 0 ||
                (lib.localCount > 0 && lib.localCount < lib.episodes.length));
        final effectiveFilter =
            !canFilter || (_overviewFilter == 'local' && lib.localCount == 0)
                ? 'all'
                : (_overviewFilter == 'missing' &&
                    (!lib.isReady || lib.missingCount == 0))
                ? 'all'
                : (_overviewFilter == 'fresh' && freshMatches == 0)
                ? 'all'
                : _overviewFilter;

        final filtered =
            lib.episodes.where((ep) {
              if (effectiveFilter == 'local') return ep.hasLocal;
              if (effectiveFilter == 'missing') {
                return lib.isEpisodeMissing(ep);
              }
              if (effectiveFilter == 'fresh') {
                return ep.listed &&
                    ep.number > 0 &&
                    widget.freshNumbers.contains(ep.number);
              }
              return true;
            }).toList();

        final visibleOverview =
            _showAllOverview
                ? filtered
                : filtered.take(_initialOverviewLimit).toList();

        children.add(
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Text(
              lib.isReady
                  ? '分集状态（已收 ${lib.localCount} · 缺 ${lib.missingCount}）'
                  : '来源已列分集（${lib.episodes.length} 集）',
              style: const TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w600,
                color: AveraTokens.textPrimary,
              ),
            ),
          ),
        );
        if (canFilter) {
          children.add(
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  _filterChip(
                    'all',
                    '全部 (${lib.episodes.length})',
                    effectiveFilter,
                  ),
                  if (lib.localCount > 0 &&
                      lib.localCount < lib.episodes.length)
                    _filterChip(
                      'local',
                      '本地已收 (${lib.localCount})',
                      effectiveFilter,
                    ),
                  if (lib.isReady && lib.missingCount > 0)
                    _filterChip(
                      'missing',
                      '本地缺 (${lib.missingCount})',
                      effectiveFilter,
                    ),
                  if (freshMatches > 0)
                    _filterChip(
                      'fresh',
                      '新提醒 ($freshMatches)',
                      effectiveFilter,
                    ),
                ],
              ),
            ),
          );
        }
        children.add(
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (final ep in visibleOverview)
                if (ep.versions.length > 1)
                  _localEpisodeRow(ep)
                else
                  _episodeOverviewPill(lib, ep),
            ],
          ),
        );
        if (filtered.length > _initialOverviewLimit) {
          children.add(
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                onPressed:
                    () => setState(() => _showAllOverview = !_showAllOverview),
                style: TextButton.styleFrom(
                  foregroundColor: pal.ink,
                  minimumSize: const Size(0, 32),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 4,
                  ),
                ),
                child: Text(
                  _showAllOverview ? '收起多余分集' : '展开全部 ${filtered.length} 集',
                  style: const TextStyle(fontSize: 11.5),
                ),
              ),
            ),
          );
        }
      } else if (lib.episodes.isEmpty &&
          widget.legacyEpisodeNumbers.isNotEmpty) {
        children.add(
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Text(
              '已列分集（${widget.legacyEpisodeNumbers.length} 集）',
              style: const TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w600,
                color: AveraTokens.textPrimary,
              ),
            ),
          ),
        );
        children.add(
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (final n in widget.legacyEpisodeNumbers)
                _legacyEpisodePill(n),
            ],
          ),
        );
      } else if (lib.episodes.isEmpty && lib.note.isEmpty) {
        children.add(
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Text(
              widget.checking
                  ? '正在核对最新分集…'
                  : !widget.active && !widget.reference
                  ? '已暂停站外核对'
                  : '暂未列出具体分集',
              style: const TextStyle(
                fontSize: 12,
                color: AveraTokens.textDim,
                height: 1.4,
              ),
            ),
          ),
        );
      }
    } else if (widget.legacyEpisodeNumbers.isNotEmpty) {
      children.add(
        Padding(
          padding: const EdgeInsets.only(bottom: 6),
          child: Text(
            '已列分集（${widget.legacyEpisodeNumbers.length} 集）',
            style: const TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w600,
              color: AveraTokens.textPrimary,
            ),
          ),
        ),
      );
      children.add(
        Wrap(
          spacing: 6,
          runSpacing: 6,
          children: [
            for (final n in widget.legacyEpisodeNumbers) _legacyEpisodePill(n),
          ],
        ),
      );
    } else {
      children.add(
        Padding(
          padding: const EdgeInsets.only(bottom: 6),
          child: Text(
            widget.checking
                ? '正在核对最新分集…'
                : !widget.active && !widget.reference
                ? '已暂停站外核对'
                : !widget.manage && !widget.reference
                ? (widget.following ? '已追更，将定时核对更新。' : '追更后将定时核对更新。')
                : '暂未列出具体分集',
            style: const TextStyle(
              fontSize: 12,
              color: AveraTokens.textDim,
              height: 1.4,
            ),
          ),
        ),
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: children,
    );
  }
}
