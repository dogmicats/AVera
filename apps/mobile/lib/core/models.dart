/// Strongly-typed data models matching AVera `/api/v1/*` contracts.

class MediaUrls {
  const MediaUrls({
    this.thumbSm = '',
    this.thumbMd = '',
    this.thumbLg = '',
    this.playDirect = '',
    this.playRemux = '',
  });

  final String thumbSm;
  final String thumbMd;
  final String thumbLg;
  final String playDirect;
  final String playRemux;

  factory MediaUrls.fromJson(Map<String, dynamic>? json) {
    if (json == null) return const MediaUrls();
    return MediaUrls(
      thumbSm: '${json['thumb_sm'] ?? ''}',
      thumbMd: '${json['thumb_md'] ?? ''}',
      thumbLg: '${json['thumb_lg'] ?? ''}',
      playDirect: '${json['play_direct'] ?? ''}',
      playRemux: '${json['play_remux'] ?? ''}',
    );
  }
}

String normalizeMediaFileKey(String? raw) {
  final s = (raw ?? '').trim();
  if (s.isEmpty) return '';
  if (RegExp(r'^\d+$').hasMatch(s)) return 'f$s';
  return s;
}

class ResumeVersion {
  const ResumeVersion({
    required this.fileKey,
    this.position = 0,
    this.duration = 0,
    this.finished = false,
    this.label = '',
  });

  final String fileKey;
  final double position;
  final double duration;
  final bool finished;
  final String label;

  bool get resumable =>
      position.isFinite && position > 5;

  factory ResumeVersion.fromJson(Map<String, dynamic> json) {
    return ResumeVersion(
      fileKey: normalizeMediaFileKey('${json['file_key'] ?? ''}'),
      position: _parseFiniteNum(json['position']) ?? 0,
      duration: _parseFiniteNum(json['duration']) ?? 0,
      finished: json['finished'] == true || json['finished'] == 1,
      label: '${json['label'] ?? ''}',
    );
  }
}

class MediaHistory {
  const MediaHistory({
    this.position = 0,
    this.duration = 0,
    this.finished = false,
    this.plays = 0,
    this.playedAt = '',
    this.resumeStatus = '',
    this.resumeFileKey = '',
    this.resumeLabel = '',
    this.resumeVersions = const [],
  });

  final double position;
  final double duration;
  final bool finished;
  final int plays;
  final String playedAt;
  final String resumeStatus;
  final String resumeFileKey;
  final String resumeLabel;
  final List<ResumeVersion> resumeVersions;

  double get progressRatio {
    if (duration <= 0 || position <= 0) return 0;
    return (position / duration).clamp(0.0, 1.0);
  }

  bool get hasResumableProgress =>
      position.isFinite && position > 5;

  bool get hasContinueProgress =>
      !finished &&
      position.isFinite &&
      position > 0 &&
      !(duration > 0 && position >= duration);

  ResumeVersion? versionFor(String fileKey) {
    final fk = normalizeMediaFileKey(fileKey);
    if (fk.isEmpty) return null;
    for (final v in resumeVersions) {
      if (v.fileKey == fk) return v;
    }
    return null;
  }

  factory MediaHistory.fromJson(Map<String, dynamic>? json) {
    if (json == null) return const MediaHistory();
    final rawVersions = (json['resume_versions'] as List?) ?? const [];
    return MediaHistory(
      position: _parseFiniteNum(json['position']) ?? 0,
      duration: _parseFiniteNum(json['duration']) ?? 0,
      finished: json['finished'] == true || json['finished'] == 1,
      plays: (json['plays'] as num?)?.toInt() ?? 0,
      playedAt: '${json['played_at'] ?? ''}',
      resumeStatus: '${json['resume_status'] ?? ''}'.trim(),
      resumeFileKey: normalizeMediaFileKey(
        '${json['resume_file_key'] ?? json['file_key'] ?? ''}',
      ),
      resumeLabel: '${json['resume_label'] ?? ''}',
      resumeVersions: rawVersions
          .whereType<Map>()
          .map((e) => ResumeVersion.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
    );
  }
}

class CoverHint {
  const CoverHint({
    this.creator = '',
    this.title = '',
    this.group = '',
    this.detail = '',
    this.caption,
    this.variant = 0,
    this.cloud = false,
  });
  final String creator, title, group, detail;
  final String? caption;
  final int variant;
  final bool cloud;
  static CoverHint? fromJson(dynamic raw) {
    if (raw is! Map) return null;
    String field(String key) {
      final value = raw[key];
      return value is String ? value.trim() : '';
    }

    final v = _parseFiniteNum(raw['variant'])?.toInt() ?? 0;
    final hint = CoverHint(
      creator: field('creator'),
      title: field('title'),
      group: field('group'),
      detail: field('detail'),
      caption: raw['caption'] is String ? field('caption') : null,
      variant: v % 6,
      cloud: raw['cloud'] == true || raw['cloud'] == 1,
    );
    if (hint.title.isEmpty && hint.creator.isEmpty && hint.group.isEmpty) {
      return null;
    }
    return hint;
  }
}

class MetadataOrigin {
  const MetadataOrigin({
    this.via = '',
    this.titleSource = '',
    this.sites = const [],
    this.label = '',
  });

  final String via;
  final String titleSource;
  final List<String> sites;
  final String label;

  bool get isEmpty =>
      via.isEmpty && titleSource.isEmpty && sites.isEmpty && label.isEmpty;
  bool get isNotEmpty => !isEmpty;

  /// Short server-provided badge text for list cards.
  String get badgeLabel => label;

  /// Human-readable origin summary for detail view & confirmation dialog.
  String get readableSummary {
    final parts = <String>[];
    bool overlapsAny(String candidate) {
      final low = candidate.toLowerCase();
      return parts.any((existing) {
        final e = existing.toLowerCase();
        return e == low || e.contains(low) || low.contains(e);
      });
    }

    if (label.isNotEmpty) {
      parts.add(label);
    }
    final viaText = _readableOriginCode(via);
    if (viaText.isNotEmpty && !overlapsAny(viaText)) {
      parts.add(viaText);
    }
    final uniqueSites = sites.where((s) => s.isNotEmpty && !overlapsAny(s)).toList();
    if (uniqueSites.isNotEmpty) {
      parts.add('来源站点：${uniqueSites.join('、')}');
    }
    final tsText = _readableOriginCode(titleSource, isTitleSource: true);
    final sameAsSingleSite =
        uniqueSites.length == 1 && uniqueSites.first.toLowerCase() == tsText.toLowerCase();
    if (tsText.isNotEmpty && !sameAsSingleSite && !overlapsAny(tsText)) {
      parts.add('标题来源：$tsText');
    }
    return parts.join(' · ');
  }

  static MetadataOrigin? fromJson(dynamic raw) {
    if (raw is! Map) return null;
    final via = _sanitizeOriginText(raw['via']);
    final titleSource = _sanitizeOriginText(raw['title_source']);
    final label = _sanitizeOriginText(raw['label']);
    final rawSites = raw['sites'];
    final sites = <String>[];
    if (rawSites is List) {
      for (final entry in rawSites) {
        final cleaned = _sanitizeOriginText(entry);
        if (cleaned.isNotEmpty &&
            !sites.any((s) => s.toLowerCase() == cleaned.toLowerCase())) {
          sites.add(cleaned);
        }
      }
    }
    final origin = MetadataOrigin(
      via: via,
      titleSource: titleSource,
      sites: List.unmodifiable(sites),
      label: label,
    );
    return origin.isEmpty ? null : origin;
  }
}

class FileFact {
  const FileFact({
    this.sourceId = 0,
    this.label = '',
    this.online = true,
    this.library = '',
    this.bytes,
    this.seconds,
    this.parts = 0,
    this.resolution = '',
    this.measured = false,
    this.evidence = '',
    this.format = '',
    this.codec = '',
    this.addedAt = '',
    this.missing = false,
    this.groupParts,
    this.groupBytes,
    this.groupSeconds,
  });

  final int sourceId;
  final String label;
  final bool online;
  final String library;
  final int? bytes;
  final int? seconds;
  final int parts;
  final String resolution;
  final bool measured;
  final String evidence;
  final String format;
  final String codec;
  final String addedAt;
  final bool missing;
  final int? groupParts;
  final int? groupBytes;
  final int? groupSeconds;

  int? get displayBytes => (groupBytes != null && groupBytes! > 0)
      ? groupBytes
      : ((bytes != null && bytes! > 0) ? bytes : null);

  int? get displaySeconds => (groupSeconds != null && groupSeconds! > 0)
      ? groupSeconds
      : ((seconds != null && seconds! > 0) ? seconds : null);

  int get displayParts =>
      (groupParts != null && groupParts! > 0) ? groupParts! : parts;

  static int? _optNonNeg(dynamic raw) {
    final n = _parseFiniteNum(raw);
    if (n == null || n < 0) return null;
    return n.toInt();
  }

  static FileFact? fromJson(dynamic raw) {
    if (raw is! Map) return null;
    return FileFact(
      sourceId: _optNonNeg(raw['source_id']) ?? 0,
      label: _optTrimmedString(raw['label']),
      online: raw['online'] != false && raw['online'] != 0,
      library: _optTrimmedString(raw['library']),
      bytes: _optNonNeg(raw['bytes']),
      seconds: _optNonNeg(raw['seconds']),
      parts: _optNonNeg(raw['parts']) ?? 0,
      resolution: _optTrimmedString(raw['resolution']),
      measured: raw['measured'] == true || raw['measured'] == 1,
      evidence: _optTrimmedString(raw['evidence']),
      format: _optTrimmedString(raw['format']),
      codec: _optTrimmedString(raw['codec']),
      addedAt: _optTrimmedString(raw['added_at']),
      missing: raw['missing'] == true || raw['missing'] == 1,
      groupParts: _optNonNeg(raw['group_parts']),
      groupBytes: _optNonNeg(raw['group_bytes']),
      groupSeconds: _optNonNeg(raw['group_seconds']),
    );
  }
}

class MediaItem {
  const MediaItem({
    required this.id,
    required this.canonicalKey,
    required this.number,
    required this.title,
    this.displayTitle = '',
    this.originalTitle = '',
    this.plot = '',
    this.actors = const [],
    this.tags = const [],
    this.studio = '',
    this.series = '',
    this.director = '',
    this.releaseDate = '',
    this.runtimeSec = 0,
    this.score = 0,
    this.myRating = 0,
    this.marks = const [],
    this.poster = '',
    this.fanart = '',
    this.liveCoverWide = '',
    this.coverHint,
    this.metadataOrigin,
    this.removalRevision = '',
    this.isOnline = true,
    this.favorite = false,
    this.sourceCount = 1,
    this.mood = '',
    this.history = const MediaHistory(),
    this.urls = const MediaUrls(),
    this.matchedChapterTitle = '',
    this.matchedChapterMs = 0,
    this.fileFact,
    this.catalogLengthSec = 0,
    this.firstSourceAt = '',
    this.latestSourceAt = '',
    this.metadataUpdatedAt = '',
  });

  final int id;
  final String canonicalKey;
  final String number;
  final String title;
  final String displayTitle;
  final String originalTitle;
  final String plot;
  final List<String> actors;
  final List<String> tags;
  final String studio;
  final String series;
  final String director;
  final String releaseDate;
  final int runtimeSec;
  final double score;
  final int myRating;
  final List<String> marks;
  final String poster;
  final String fanart;
  final String liveCoverWide;
  final CoverHint? coverHint;
  final MetadataOrigin? metadataOrigin;
  final String removalRevision;
  final bool isOnline;
  final bool favorite;
  final int sourceCount;
  final String mood;
  final MediaHistory history;
  final MediaUrls urls;
  final String matchedChapterTitle;
  final int matchedChapterMs;
  final FileFact? fileFact;
  final int catalogLengthSec;
  final String firstSourceAt;
  final String latestSourceAt;
  final String metadataUpdatedAt;

  String get effectiveTitle {
    final dt = displayTitle.trim();
    if (dt.isNotEmpty) return dt;
    final t = title.trim();
    if (t.isNotEmpty) return t;
    final n = number.trim();
    if (n.isNotEmpty) return n;
    return canonicalKey;
  }

  String get bestPoster {
    if (urls.thumbMd.isNotEmpty) return urls.thumbMd;
    if (urls.thumbSm.isNotEmpty) return urls.thumbSm;
    if (poster.isNotEmpty) return poster;
    return fanart;
  }

  String get bestBanner {
    if (fanart.isNotEmpty) return fanart;
    if (urls.thumbLg.isNotEmpty) return urls.thumbLg;
    return bestPoster;
  }

  factory MediaItem.fromJson(Map<String, dynamic> json) {
    final urlsRaw = json['urls'];
    final urls = MediaUrls.fromJson(
      urlsRaw is Map ? Map<String, dynamic>.from(urlsRaw) : null,
    );
    final histRaw = json['history'];
    final histJson = histRaw is Map ? Map<String, dynamic>.from(histRaw) : null;
    final MediaHistory history;
    if (histJson != null) {
      history = MediaHistory.fromJson(histJson);
    } else if (json.containsKey('history')) {
      history = const MediaHistory();
    } else {
      final pos = _parseFiniteNum(json['position']) ?? 0;
      final dur = _parseFiniteNum(json['duration']) ?? 0;
      final fin = json['finished'] == true || json['finished'] == 1;
      history = MediaHistory(
        position: pos,
        duration: dur,
        finished: fin,
        plays: (json['plays'] as num?)?.toInt() ?? 0,
        playedAt: '${json['played_at'] ?? ''}',
        resumeStatus: '${json['resume_status'] ?? ''}'.trim(),
        resumeFileKey: normalizeMediaFileKey(
          '${json['resume_file_key'] ?? ((pos > 0 || fin) ? (json['file_key'] ?? '') : '')}',
        ),
        resumeLabel: '${json['resume_label'] ?? ''}',
      );
    }
    double score = (json['score'] as num?)?.toDouble() ?? 0;
    if (score <= 0 && json['scores'] is Map) {
      for (final v in (json['scores'] as Map).values) {
        if (v is num && v > 0) {
          score = v.toDouble();
          break;
        }
      }
    }
    final mchRaw = json['matched_chapter'];
    final mch = mchRaw is Map ? Map<String, dynamic>.from(mchRaw) : null;
    return MediaItem(
      id: (json['id'] as num?)?.toInt() ?? 0,
      canonicalKey: '${json['canonical_key'] ?? json['number'] ?? json['id'] ?? ''}',
      number: '${json['number'] ?? ''}',
      title: '${json['title'] ?? ''}',
      displayTitle: _optTrimmedString(json['display_title']),
      originalTitle: '${json['original_title'] ?? ''}',
      plot: '${json['plot'] ?? ''}',
      actors: _strList(json['actors']),
      tags: _strList(json['tags']),
      studio: '${json['studio'] ?? ''}',
      series: '${json['series'] ?? ''}',
      director: '${json['director'] ?? ''}',
      releaseDate: '${json['release_date'] ?? json['release'] ?? ''}',
      runtimeSec: _parseRuntimeSec(json),
      score: score,
      myRating: (json['my_rating'] as num?)?.toInt() ??
          (json['rating'] as num?)?.toInt() ??
          0,
      marks: _strList(json['marks']),
      poster: '${json['poster'] ?? json['poster_path'] ?? ''}',
      fanart: '${json['fanart'] ?? json['fanart_path'] ?? ''}',
      liveCoverWide: '${json['live_cover_wide'] ?? ''}'.trim(),
      coverHint: CoverHint.fromJson(json['cover_hint']),
      metadataOrigin: MetadataOrigin.fromJson(json['metadata_origin']),
      removalRevision: _optTrimmedString(json['removal_revision']),
      isOnline: json['is_online'] != false && json['is_online'] != 0,
      favorite: json['favorite'] == true || json['favorite'] == 1,
      sourceCount: (json['source_count'] as num?)?.toInt() ?? 1,
      mood: '${json['mood'] ?? ''}',
      history: history,
      urls: urls,
      matchedChapterTitle: '${mch?['title'] ?? ''}',
      matchedChapterMs: (mch?['jump_ms'] as num?)?.toInt() ?? 0,
      fileFact: FileFact.fromJson(json['file_fact']),
      catalogLengthSec: _parseFiniteNum(json['catalog_length_sec'])?.toInt() ?? 0,
      firstSourceAt: _optTrimmedString(json['first_source_at']),
      latestSourceAt: _optTrimmedString(json['latest_source_at']),
      metadataUpdatedAt: _optTrimmedString(json['metadata_updated_at']),
    );
  }
}

class MediaSource {
  const MediaSource({
    required this.id,
    required this.fileKey,
    required this.fileName,
    required this.filePath,
    required this.libraryKey,
    this.libraryName = '',
    this.fileSize = 0,
    this.durationSec = 0,
    this.isOnline = true,
    this.versionTags = const [],
    this.playDirect = '',
    this.playRemux = '',
    this.hasExternalSub = false,
    this.sourceTitle = '',
    this.partNumber,
    this.partGroup,
    this.partCount,
    this.fileFact,
  });

  final int id;
  final String fileKey;
  final String fileName;
  final String filePath;
  final String libraryKey;
  final String libraryName;
  final int fileSize;
  final int durationSec;
  final bool isOnline;
  final List<String> versionTags;
  final String playDirect;
  final String playRemux;
  final bool hasExternalSub;
  final String sourceTitle;
  final int? partNumber;
  final int? partGroup;
  final int? partCount;
  final FileFact? fileFact;

  bool get isPart => partNumber != null;

  String get displaySourceTitle {
    final trimmed = sourceTitle.trim();
    if (trimmed.isNotEmpty) return trimmed;
    final p = partNumber;
    if (p != null && p > 0) {
      final g = partGroup;
      if (g != null && g > 1) return '第 $g 组 · 第 $p 段';
      return '第 $p 段';
    }
    return '';
  }

  String get shortFileName {
    final leaf = mediaDisplayName(fileName);
    return leaf.isEmpty ? mediaDisplayName(filePath) : leaf;
  }

  bool matchesSourceId(int targetId) {
    if (targetId <= 0) return false;
    if (id > 0) return id == targetId;
    return normalizeMediaFileKey(fileKey) == 'f$targetId';
  }

  factory MediaSource.fromJson(Map<String, dynamic> json) {
    final id = (json['id'] as num?)?.toInt() ?? 0;
    final path = '${json['file_path'] ?? json['path'] ?? ''}';
    final seg = mediaDisplayName(path);
    final rawFk = normalizeMediaFileKey('${json['file_key'] ?? json['key'] ?? ''}');
    final fileKey = rawFk.isNotEmpty ? rawFk : (id > 0 ? 'f$id' : '');
    final rawName = mediaDisplayName(_optTrimmedString(json['name'] ?? json['filename']));
    return MediaSource(
      id: id,
      fileKey: fileKey,
      fileName: rawName.isNotEmpty ? rawName : (seg.isNotEmpty ? seg : '文件 #$id'),
      filePath: path,
      libraryKey: '${json['library_key'] ?? ''}',
      libraryName: '${json['library_name'] ?? ''}'.trim(),
      fileSize: (json['file_size'] as num?)?.toInt() ?? (json['size'] as num?)?.toInt() ?? 0,
      durationSec: (json['duration_sec'] as num?)?.toInt() ?? (json['duration'] as num?)?.toInt() ?? 0,
      isOnline: json['is_online'] != false && json['is_online'] != 0 && json['available'] != false,
      versionTags: _strList(json['version_tags']),
      playDirect: '${json['play_direct'] ?? ''}',
      playRemux: '${json['play_remux'] ?? ''}',
      hasExternalSub: json['has_external_sub'] == true || json['has_external_sub'] == 1,
      sourceTitle: _optTrimmedString(json['source_title']),
      partNumber: _optPositiveInt(json['part_number']),
      partGroup: _optPositiveInt(json['part_group']),
      partCount: _optPositiveInt(json['part_count']),
      fileFact: FileFact.fromJson(json['file_fact']),
    );
  }
}

class ItemPalette {
  const ItemPalette({
    this.dominant = '',
    this.secondary = '',
    this.mutedBg = '',
    this.glow = '',
    this.onDominant = '',
  });

  final String dominant;
  final String secondary;
  final String mutedBg;
  final String glow;
  final String onDominant;

  bool get isValid => dominant.isNotEmpty;

  factory ItemPalette.fromJson(Map<String, dynamic>? json) {
    if (json == null) return const ItemPalette();
    return ItemPalette(
      dominant: '${json['dominant'] ?? ''}',
      secondary: '${json['secondary'] ?? ''}',
      mutedBg: '${json['muted_bg'] ?? ''}',
      glow: '${json['glow'] ?? ''}',
      onDominant: '${json['on_dominant'] ?? ''}',
    );
  }
}

class MediaComment {
  const MediaComment({
    required this.id,
    required this.body,
    this.createdAt = '',
    this.mine = false,
    this.source = '',
  });

  final int id;
  final String body;
  final String createdAt;
  final bool mine;
  final String source;

  factory MediaComment.fromJson(Map<String, dynamic> json) => MediaComment(
        id: (json['id'] as num?)?.toInt() ?? 0,
        body: '${json['body'] ?? ''}',
        createdAt: '${json['created_at'] ?? ''}',
        mine: json['mine'] == true,
        source: '${json['source'] ?? ''}',
      );
}

class MediaAnnotation {
  const MediaAnnotation({
    required this.id,
    required this.tMs,
    required this.body,
    this.fileKey = '',
    this.canonicalKey = '',
    this.createdAt = '',
  });

  final int id;
  final int tMs;
  final String body;
  final String fileKey;
  final String canonicalKey;
  final String createdAt;

  factory MediaAnnotation.fromJson(Map<String, dynamic> json) => MediaAnnotation(
        id: (json['id'] as num?)?.toInt() ?? 0,
        tMs: (json['t_ms'] as num?)?.toInt() ?? 0,
        body: '${json['body'] ?? ''}',
        fileKey: '${json['file_key'] ?? ''}',
        canonicalKey: '${json['canonical_key'] ?? ''}',
        createdAt: '${json['created_at'] ?? ''}',
      );
}

class PlotChapter {
  const PlotChapter({
    required this.idx,
    required this.kind,
    required this.title,
    this.detail = '',
    this.startMs = 0,
    this.endMs = 0,
    this.quoteMs = 0,
    this.quoteText = '',
  });

  final int idx;
  /// `plot` (剧情) vs `action` (正戏/动作)
  final String kind;
  final String title;
  final String detail;
  final int startMs;
  final int endMs;
  final int quoteMs;
  final String quoteText;

  bool get isPlot => kind == 'plot';

  factory PlotChapter.fromJson(Map<String, dynamic> json) => PlotChapter(
        idx: (json['idx'] as num?)?.toInt() ?? 0,
        kind: '${json['kind'] ?? 'plot'}',
        title: '${json['title'] ?? ''}',
        detail: '${json['detail'] ?? ''}',
        startMs: (json['start_ms'] as num?)?.toInt() ?? 0,
        endMs: (json['end_ms'] as num?)?.toInt() ?? 0,
        quoteMs: (json['quote_ms'] as num?)?.toInt() ?? 0,
        quoteText: '${json['quote_text'] ?? ''}',
      );
}

/// The source and its position are selected together. A missing source never
/// transfers its last edit point to a different cut.
class PlaybackPlan {
  const PlaybackPlan({this.directSource, this.resumeSec = 0, this.notice = '',
    this.requireManualChoice = false});

  final MediaSource? directSource;
  final double resumeSec;
  final String notice;
  final bool requireManualChoice;
  bool get showResumeCta => directSource != null && resumeSec > 5;
}

class MediaDetail {
  const MediaDetail({
    required this.item,
    this.contentType = '',
    this.sourcesReported = false,
    this.reportedSourceCount,
    this.removalRevision = '',
    this.publisher = '',
    this.stills = const [],
    this.stillRatios = const [],
    this.trailers = const [],
    this.sources = const [],
    this.comments = const [],
    this.annotations = const [],
    this.lockedFields = const [],
    this.palette = const ItemPalette(),
    this.watchLater = false,
  });

  final MediaItem item;
  final String publisher;
  final List<String> stills;
  final List<double> stillRatios;
  final String contentType;
  final bool sourcesReported;
  final int? reportedSourceCount;
  final String removalRevision;
  final List<String> trailers;
  final List<MediaSource> sources;
  final List<MediaComment> comments;
  final List<MediaAnnotation> annotations;
  final List<String> lockedFields;
  final ItemPalette palette;
  final bool watchLater;

  bool get hasNoPhysicalSources =>
      sourcesReported &&
      sources.isEmpty &&
      (reportedSourceCount == null || reportedSourceCount == 0);

  bool get hasPartSources =>
      sources.any((s) => s.isPart || s.sourceTitle.trim().isNotEmpty);

  bool get allSourcesAreParts =>
      sources.isNotEmpty && sources.every((s) => s.isPart);

  MediaSource? sourceByKey(String key) {
    final target = normalizeMediaFileKey(key);
    if (target.isEmpty) return null;
    for (final source in sources) {
      if (normalizeMediaFileKey(source.fileKey) == target) return source;
    }
    return null;
  }

  // Finishing affects the home shelf. The work retains its last exit point.
  double positionFor(MediaSource source) {
    final h = item.history;
    final key = normalizeMediaFileKey(source.fileKey);
    if (key.isEmpty) return 0;
    final version = h.versionFor(key);
    if (version != null) return version.resumable ? version.position : 0;
    if (!h.hasResumableProgress || h.resumeStatus == 'unmatched') return 0;
    if (h.resumeFileKey.isNotEmpty) {
      return h.resumeFileKey == key ? h.position : 0;
    }
    if (h.resumeStatus.isNotEmpty && h.resumeStatus != 'unassigned') return 0;
    return sources.length == 1 && source.isOnline ? h.position : 0;
  }

  PlaybackPlan planPlayback({
    String requested = '',
    String defaultKey = '',
    bool pickedHere = false,
    required bool Function(MediaSource) playable,
  }) {
    if (sources.isEmpty) {
      return const PlaybackPlan(notice: '这部作品还没有可播放的版本。');
    }
    final any = sources.any(playable);
    PlaybackPlan choose(String message) => PlaybackPlan(
      requireManualChoice: any,
      notice: any ? message : '片源暂时都不可用。请检查存储连接后重试，原进度已保留。',
    );
    PlaybackPlan direct(MediaSource source) =>
        PlaybackPlan(directSource: source, resumeSec: positionFor(source));

    if (requested.isNotEmpty) {
      final target = sourceByKey(requested);
      if (target == null || !playable(target)) {
        return choose(
          hasPartSources
              ? '指定的分段或版本暂不可用。可改选其他文件，原位置不会带过去。'
              : '指定的版本暂不可用。可改选其他版本，原位置不会带过去。',
        );
      }
      return direct(target);
    }
    final preferred = sourceByKey(defaultKey);
    if (pickedHere && preferred != null && playable(preferred)) {
      return direct(preferred);
    }
    final h = item.history;
    if (h.resumeStatus == 'unmatched') {
      return choose(
        hasPartSources
            ? '上次看的分段或版本暂不可用，进度已保留。请选择这次要看的文件。'
            : '上次看的版本暂不可用，进度已保留。请选择这次要看的版本。',
      );
    }
    if (h.hasResumableProgress) {
      if (h.resumeFileKey.isNotEmpty || h.resumeStatus == 'matched') {
        final last = sourceByKey(h.resumeFileKey);
        if (last == null || !playable(last)) {
          final lastTitle = last?.displaySourceTitle ?? '';
          return choose(
            hasPartSources
                ? (lastTitle.isNotEmpty
                    ? '上次看的「$lastTitle」暂不可用，进度已保留。请选择这次要看的文件。'
                    : '上次看的分段或版本暂不可用，进度已保留。请选择这次要看的文件。')
                : '上次看的版本暂不可用，进度已保留。请选择这次要看的版本。',
          );
        }
        return direct(last);
      }
      if (sources.length != 1) {
        return choose(
          hasPartSources
              ? '旧进度没有记录分段或版本。请选择这次要看的文件，各文件单独续看。'
              : '旧进度没有记录版本。请选择这次要看的版本，各版单独续看。',
        );
      }
    }
    if (defaultKey.isNotEmpty) {
      if (preferred == null || !playable(preferred)) {
        final prefTitle = preferred?.displaySourceTitle ?? '';
        return choose(
          hasPartSources
              ? (prefTitle.isNotEmpty
                  ? '上次选的「$prefTitle」暂不可用，请重新选择。'
                  : '上次选的分段或版本暂不可用，请重新选择。')
              : '上次选的版本暂不可用，请重新选择。',
        );
      }
      return direct(preferred);
    }
    if (sources.length == 1 && playable(sources.first)) return direct(sources.first);
    return choose('');
  }

  bool get resumable => planPlayback(playable: (s) => s.isOnline).showResumeCta;

  factory MediaDetail.fromJson(Map<String, dynamic> json) {
    final item = MediaItem.fromJson(json);
    final rawSources = (json['sources'] as List?) ?? const [];
    final rawComments = (json['comments'] as List?) ?? const [];
    final rawAnnos = (json['annotations'] as List?) ?? const [];
    final stills = _strList(json['stills'] ?? json['extrafanart']);
    final ratios = ((json['still_ratios'] as List?) ?? const [])
        .map((e) => (e as num?)?.toDouble() ?? 1.5)
        .toList();
    final rawSourceCount = _parseFiniteNum(json['source_count'])?.toInt();
    final nestedItem = json['item'] is Map ? json['item'] as Map : null;
    final removalRev = item.removalRevision.isNotEmpty
        ? item.removalRevision
        : _optTrimmedString(nestedItem?['removal_revision']);
    return MediaDetail(
      item: item,
      contentType: json['content_type'] is String ? (json['content_type'] as String).trim() : '',
      sourcesReported: json['sources'] is List && rawSources.length == rawSources.whereType<Map<String, dynamic>>().length,
      reportedSourceCount: rawSourceCount,
      removalRevision: removalRev,
      publisher: '${json['publisher'] ?? ''}',
      stills: stills,
      stillRatios: ratios,
      trailers: _strList(json['trailers']),
      sources: rawSources
          .whereType<Map<String, dynamic>>()
          .map(MediaSource.fromJson)
          .toList(),
      comments: rawComments
          .whereType<Map<String, dynamic>>()
          .map(MediaComment.fromJson)
          .toList(),
      annotations: rawAnnos
          .whereType<Map<String, dynamic>>()
          .map(MediaAnnotation.fromJson)
          .toList(),
      lockedFields: _strList(json['locked_fields']),
      palette: ItemPalette.fromJson(json['palette'] as Map<String, dynamic>?),
      watchLater: json['watch_later'] == true,
    );
  }
}

class ShortCue {
  const ShortCue({required this.startMs, required this.endMs, required this.text});
  final int startMs;
  final int endMs;
  final String text;

  factory ShortCue.fromJson(Map<String, dynamic> json) => ShortCue(
        startMs: (json['s'] as num?)?.toInt() ?? 0,
        endMs: (json['e'] as num?)?.toInt() ?? 0,
        text: '${json['t'] ?? ''}',
      );
}

class ShortClip {
  const ShortClip({
    required this.id,
    required this.canonicalKey,
    required this.number,
    required this.title,
    this.actor = '',
    this.actorId = 0,
    this.actorImg = '',
    this.sourceId = 0,
    this.startMs = 0,
    this.endMs = 15000,
    this.durationMs = 15000,
    this.runtimeSec = 0,
    this.playDirect = '',
    this.playRemux = '',
    this.poster = '',
    this.cover = '',
    this.chapterTitle = '',
    this.hardsub = false,
    this.cues = const [],
    this.palette = const ItemPalette(),
    this.fileKey = '',
    this.fullPlay = false,
    this.contentType = '',
    this.episodeLabel = '',
    this.dramaKey = '',
    this.dramaTitle = '',
    this.finished = false,
  });

  final int id;
  final String canonicalKey;
  final String number;
  final String title;
  final String actor;
  final int actorId;
  final String actorImg;
  final int sourceId;
  final int startMs;
  final int endMs;
  final int durationMs;
  final int runtimeSec;
  final String playDirect;
  final String playRemux;
  final String poster;
  final String cover;
  final String chapterTitle;
  /// When true, suppress inline subtitles to prevent double-text ghosting!
  final bool hardsub;
  final List<ShortCue> cues;
  final ItemPalette palette;
  final String fileKey;
  final bool fullPlay;
  final String contentType;
  final String episodeLabel;
  final String dramaKey;
  final String dramaTitle;
  final bool finished;

  double get startSec => startMs / 1000.0;
  double get durationSec => durationMs > 0 ? durationMs / 1000.0 : (fullPlay ? 0.0 : 15.0);

  factory ShortClip.fromJson(Map<String, dynamic> json) {
    final sMs = (json['start_ms'] as num?)?.toInt() ??
        (((json['start_sec'] as num?)?.toInt() ?? 0) * 1000);
    final rawDurMs = (json['duration_ms'] as num?)?.toInt();
    final rawDurSec = (json['duration_sec'] as num?)?.toInt();
    final isFull = json['full_play'] == true;
    final dMs = rawDurMs ?? (rawDurSec != null ? rawDurSec * 1000 : (isFull ? 0 : 15000));
    final rawCues = (json['cues'] as List?) ?? const [];
    return ShortClip(
      id: (json['id'] as num?)?.toInt() ?? 0,
      canonicalKey: '${json['canonical_key'] ?? ''}',
      number: '${json['number'] ?? ''}',
      title: '${json['title'] ?? ''}',
      actor: '${json['actor'] ?? ''}',
      actorId: (json['actor_id'] as num?)?.toInt() ?? 0,
      actorImg: '${json['actor_img'] ?? ''}',
      sourceId: (json['source_id'] as num?)?.toInt() ?? 0,
      startMs: sMs,
      endMs: (json['end_ms'] as num?)?.toInt() ?? (sMs + dMs),
      durationMs: isFull ? (dMs > 0 ? dMs : 0) : (dMs > 0 ? dMs : 15000),
      runtimeSec: (json['runtime_sec'] as num?)?.toInt() ?? 0,
      playDirect: '${json['play_direct'] ?? ''}',
      playRemux: '${json['play_remux'] ?? ''}',
      poster: '${json['poster'] ?? ''}',
      cover: '${json['cover'] ?? ''}',
      chapterTitle: '${json['chapter_title'] ?? ''}',
      hardsub: json['hardsub'] == true,
      cues: rawCues
          .whereType<Map<String, dynamic>>()
          .map(ShortCue.fromJson)
          .toList(),
      palette: ItemPalette.fromJson(json['palette'] as Map<String, dynamic>?),
      fileKey: '${json['file_key'] ?? ''}',
      fullPlay: isFull,
      contentType: '${json['content_type'] ?? ''}',
      episodeLabel: '${json['episode_label'] ?? ''}',
      dramaKey: '${json['drama_key'] ?? ''}',
      dramaTitle: '${json['drama_title'] ?? ''}',
      finished: json['finished'] == true,
    );
  }
}

class ContrastPair {
  const ContrastPair({
    required this.id,
    required this.canonicalKey,
    required this.number,
    required this.title,
    required this.actor,
    required this.aspectRatio,
    required this.frontUrl,
    required this.frontKind,
    required this.backUrl,
    this.liveCoverWide = '',
    this.liveCover = '',
  });

  final int id;
  final String canonicalKey;
  final String number;
  final String title;
  final String actor;
  final double aspectRatio;
  final String frontUrl;
  final String frontKind;
  final String backUrl;
  final String liveCoverWide;
  final String liveCover;

  factory ContrastPair.fromJson(Map<String, dynamic> json) {
    final front = json['front'] is Map ? json['front'] as Map : const {};
    final back = json['back'] is Map ? json['back'] as Map : const {};
    final rawAr = _parseFiniteNum(json['aspect_ratio']);
    final ar = (rawAr != null && rawAr > 0 ? rawAr : 1.5).clamp(0.45, 2.4);
    return ContrastPair(
      id: _parseFiniteNum(json['id'])?.toInt() ?? 0,
      canonicalKey: '${json['canonical_key'] ?? ''}'.trim(),
      number: '${json['number'] ?? ''}'.trim(),
      title: '${json['title'] ?? ''}',
      actor: '${json['actor'] ?? ''}',
      aspectRatio: ar,
      frontUrl: _optTrimmedString(front['url']),
      frontKind: '${front['kind'] ?? 'sfw_photo'}',
      backUrl: _optTrimmedString(back['url']),
      liveCoverWide: _optTrimmedString(json['live_cover_wide']),
      liveCover: _optTrimmedString(json['live_cover']),
    );
  }
}

class ActorStill {
  const ActorStill({
    required this.id,
    this.canonicalKey = '',
    this.number = '',
    required this.url,
    this.ratio = 1.5,
    this.liveCoverWide = '',
    this.liveCover = '',
  });

  final int id;
  final String canonicalKey;
  final String number;
  final String url;
  final double ratio;
  final String liveCoverWide;
  final String liveCover;

  String get workKey {
    if (id > 0) return 'm:$id';
    if (canonicalKey.isNotEmpty) return 'k:$canonicalKey';
    if (number.isNotEmpty) return 'n:$number';
    return 'u:$url';
  }

  static ActorStill? tryFromJson(Map<String, dynamic> json) {
    final url = _optTrimmedString(json['url']);
    if (url.isEmpty) return null;
    final rawRatio = _parseFiniteNum(json['ratio']);
    final ratio = (rawRatio != null && rawRatio > 0) ? rawRatio : 1.5;
    return ActorStill(
      id: _parseFiniteNum(json['id'])?.toInt() ?? 0,
      canonicalKey: _optTrimmedString(json['canonical_key']),
      number: _optTrimmedString(json['number']),
      url: url,
      ratio: ratio,
      liveCoverWide: _optTrimmedString(json['live_cover_wide']),
      liveCover: _optTrimmedString(json['live_cover']),
    );
  }
}

class LibraryInfo {
  const LibraryInfo({
    required this.id,
    required this.libraryKey,
    required this.name,
    this.provider = 'local',
    this.count = 0,
    this.cover = '',
    this.posters = const [],
    this.isCloudMount = false,
  });

  final int id;
  final String libraryKey;
  final String name;
  final String provider;
  final int count;
  final String cover;
  final List<String> posters;
  final bool isCloudMount;

  factory LibraryInfo.fromJson(Map<String, dynamic> json) => LibraryInfo(
        id: (json['id'] as num?)?.toInt() ?? 0,
        libraryKey: '${json['library_key'] ?? json['id'] ?? ''}',
        name: '${json['name'] ?? ''}',
        provider: '${json['provider'] ?? 'local'}',
        count: (json['count'] as num?)?.toInt() ?? (json['item_count'] as num?)?.toInt() ?? 0,
        cover: '${json['cover'] ?? ''}',
        posters: _strList(json['posters']),
        isCloudMount: json['is_cloud_mount'] == true || json['is_cloud_mount'] == 1,
      );
}

class ActorSummary {
  const ActorSummary({
    required this.id,
    required this.name,
    this.count = 0,
    this.gender = '',
    this.image = '',
    this.favorite = false,
    this.myRating = 0,
    this.aliases = const [],
  });

  final int id;
  final String name;
  final int count;
  final String gender;
  final String image;
  final bool favorite;
  final int myRating;
  final List<String> aliases;

  factory ActorSummary.fromJson(Map<String, dynamic> json) => ActorSummary(
        id: (json['id'] as num?)?.toInt() ?? 0,
        name: '${json['name'] ?? json['canonical_name'] ?? ''}',
        count: (json['count'] as num?)?.toInt() ?? (json['film_count'] as num?)?.toInt() ?? 0,
        gender: '${json['gender'] ?? ''}',
        image: '${json['image'] ?? json['avatar'] ?? json['avatar_path'] ?? ''}',
        favorite: json['is_favorite'] == true || json['favorite'] == true,
        myRating: (json['my_rating'] as num?)?.toInt() ?? 0,
        aliases: _strList(json['aliases']),
      );
}

class FacetItem {
  const FacetItem({
    required this.id,
    required this.kind,
    required this.name,
    this.count = 0,
    this.poster = '',
    this.favorite = false,
    this.hidden = false,
    this.myRating = 0,
  });

  final int id;
  final String kind;
  final String name;
  final int count;
  final String poster;
  final bool favorite;
  final bool hidden;
  final int myRating;

  factory FacetItem.fromJson(Map<String, dynamic> json, {String fallbackKind = 'tag'}) =>
      FacetItem(
        id: (json['id'] as num?)?.toInt() ?? 0,
        kind: '${json['kind'] ?? fallbackKind}',
        name: '${json['name'] ?? ''}',
        count: (json['count'] as num?)?.toInt() ?? 0,
        poster: '${json['poster'] ?? json['cover'] ?? ''}',
        favorite: json['is_favorite'] == true || json['favorite'] == true,
        hidden: json['hidden'] == true || json['is_hidden'] == true,
        myRating: (json['my_rating'] as num?)?.toInt() ?? 0,
      );
}

class UserPreferences {
  const UserPreferences({
    this.cardTitleFields = const ['number', 'title', 'actors'],
    this.cardTitleSeparator = ' · ',
    this.theme = 'rose',
    this.homeModules = const ['hero', 'continue', 'banners', 'libraries', 'recommend'],
    this.dailyPreset = 'balanced',
    this.exploreRatio = 0.25,
    this.gridColumns = 3,
    this.stillColumns = 2,
  });

  final List<String> cardTitleFields;
  final String cardTitleSeparator;
  final String theme;
  final List<String> homeModules;
  final String dailyPreset;
  final double exploreRatio;
  final int gridColumns;
  final int stillColumns;

  UserPreferences copyWith({
    List<String>? cardTitleFields,
    String? cardTitleSeparator,
    String? theme,
    List<String>? homeModules,
    String? dailyPreset,
    double? exploreRatio,
    int? gridColumns,
    int? stillColumns,
  }) =>
      UserPreferences(
        cardTitleFields: cardTitleFields ?? this.cardTitleFields,
        cardTitleSeparator: cardTitleSeparator ?? this.cardTitleSeparator,
        theme: theme ?? this.theme,
        homeModules: homeModules ?? this.homeModules,
        dailyPreset: dailyPreset ?? this.dailyPreset,
        exploreRatio: exploreRatio ?? this.exploreRatio,
        gridColumns: gridColumns ?? this.gridColumns,
        stillColumns: stillColumns ?? this.stillColumns,
      );

  factory UserPreferences.fromJson(Map<String, dynamic>? json) {
    if (json == null) return const UserPreferences();
    final fields = _strList(json['card_title_fields']);
    final mods = _strList(json['home_modules']);
    return UserPreferences(
      cardTitleFields: fields.isNotEmpty ? fields : const ['number', 'title', 'actors'],
      cardTitleSeparator: '${json['card_title_separator'] ?? ' · '}',
      theme: '${json['theme'] ?? 'rose'}',
      homeModules: mods.isNotEmpty
          ? mods
          : const ['hero', 'continue', 'banners', 'libraries', 'recommend'],
      dailyPreset: '${json['daily_preset'] ?? 'balanced'}',
      exploreRatio: ((json['explore_ratio'] as num?)?.toDouble() ?? 0.25).clamp(0.0, 0.5),
      gridColumns: ((json['grid_columns'] as num?)?.toInt() ?? 3).clamp(2, 4),
      stillColumns: ((json['still_columns'] as num?)?.toInt() ?? 2).clamp(1, 4),
    );
  }

  Map<String, dynamic> toJson() => {
        'card_title_fields': cardTitleFields,
        'card_title_separator': cardTitleSeparator,
        'theme': theme,
        'home_modules': homeModules,
        'daily_preset': dailyPreset,
        'explore_ratio': exploreRatio,
        'grid_columns': gridColumns,
        'still_columns': stillColumns,
      };
}

class CapabilitiesInfo {
  const CapabilitiesInfo({
    this.version = '',
    this.setupRequired = false,
    this.trailersEnabled = false,
    this.aiEnabled = true,
    this.caretakerEnabled = true,
    this.subscriptionPoolEnabled = true,
    this.pluginActions = const [],
  });

  final String version;
  final bool setupRequired;
  final bool trailersEnabled;
  final bool aiEnabled;
  final bool caretakerEnabled;
  final bool subscriptionPoolEnabled;
  final List<Map<String, dynamic>> pluginActions;

  factory CapabilitiesInfo.fromJson(Map<String, dynamic>? json) {
    if (json == null) return const CapabilitiesInfo();
    final featsRaw = json['features'];
    final feats = featsRaw is Map ? Map<String, dynamic>.from(featsRaw) : const <String, dynamic>{};
    final trRaw = feats['trailers'];
    final tr = trRaw is Map ? Map<String, dynamic>.from(trRaw) : null;
    final plRaw = json['plugins'];
    final pl = plRaw is Map ? Map<String, dynamic>.from(plRaw) : const <String, dynamic>{};
    final actsRaw = pl['actions'];
    final acts = (actsRaw is List ? actsRaw : const [])
        .whereType<Map>()
        .map((e) => Map<String, dynamic>.from(e))
        .toList();
    return CapabilitiesInfo(
      version: '${json['version'] ?? ''}',
      setupRequired: json['setup_required'] == true,
      trailersEnabled: tr?['enabled'] == true,
      aiEnabled: feats['ai_experience'] != false,
      caretakerEnabled: feats['caretaker_sla_watchdog'] != false,
      subscriptionPoolEnabled: feats['subscription_pool'] != false,
      pluginActions: acts,
    );
  }
}

class SubStyleConfig {
  const SubStyleConfig({
    this.sizePercent = 100,
    this.outline = 3,
    this.pos = 100,
    this.bgMode = 0,
    this.delaySec = 0.0,
  });

  /// 85 / 100 / 125 / 150 (100 = libass font size 50)
  final int sizePercent;
  /// 0 / 2 / 3 / 5
  final int outline;
  /// 100 (贴底) / 88 (略高) / 55 (中间) / 15 (顶部)
  final int pos;
  /// 0 (无) / 1 (半透明) / 2 (实底)
  final int bgMode;
  /// Subtitle sync delay in seconds
  final double delaySec;

  int get libassFontSize => (50 * sizePercent / 100).round();

  SubStyleConfig copyWith({
    int? sizePercent,
    int? outline,
    int? pos,
    int? bgMode,
    double? delaySec,
  }) =>
      SubStyleConfig(
        sizePercent: sizePercent ?? this.sizePercent,
        outline: outline ?? this.outline,
        pos: pos ?? this.pos,
        bgMode: bgMode ?? this.bgMode,
        delaySec: delaySec ?? this.delaySec,
      );
}

class OfflineTask {
  const OfflineTask({
    required this.canonicalKey,
    required this.fileKey,
    required this.title,
    required this.number,
    required this.url,
    this.poster = '',
    this.localPath = '',
    this.status = 'waiting', // waiting | run | pause | done | fail
    this.doneBytes = 0,
    this.totalBytes = 0,
  });

  final String canonicalKey;
  final String fileKey;
  final String title;
  final String number;
  final String url;
  final String poster;
  final String localPath;
  final String status;
  final int doneBytes;
  final int totalBytes;

  double get ratio => totalBytes > 0 ? (doneBytes / totalBytes).clamp(0.0, 1.0) : 0;

  OfflineTask copyWith({
    String? localPath,
    String? status,
    int? doneBytes,
    int? totalBytes,
  }) =>
      OfflineTask(
        canonicalKey: canonicalKey,
        fileKey: fileKey,
        title: title,
        number: number,
        url: url,
        poster: poster,
        localPath: localPath ?? this.localPath,
        status: status ?? this.status,
        doneBytes: doneBytes ?? this.doneBytes,
        totalBytes: totalBytes ?? this.totalBytes,
      );

  Map<String, dynamic> toJson() => {
        'canonical_key': canonicalKey,
        'file_key': fileKey,
        'title': title,
        'number': number,
        'url': url,
        'poster': poster,
        'local_path': localPath,
        'status': status,
        'done_bytes': doneBytes,
        'total_bytes': totalBytes,
      };

  factory OfflineTask.fromJson(Map<String, dynamic> json) => OfflineTask(
        canonicalKey: '${json['canonical_key'] ?? ''}',
        fileKey: '${json['file_key'] ?? ''}',
        title: '${json['title'] ?? ''}',
        number: '${json['number'] ?? ''}',
        url: '${json['url'] ?? ''}',
        poster: '${json['poster'] ?? ''}',
        localPath: '${json['local_path'] ?? ''}',
        status: '${json['status'] ?? 'waiting'}',
        doneBytes: (json['done_bytes'] as num?)?.toInt() ?? 0,
        totalBytes: (json['total_bytes'] as num?)?.toInt() ?? 0,
      );
}

double? _parseFiniteNum(dynamic raw) {
  if (raw is num) {
    final d = raw.toDouble();
    return d.isFinite ? d : null;
  }
  if (raw is String) {
    final d = double.tryParse(raw.trim());
    return (d != null && d.isFinite) ? d : null;
  }
  return null;
}

int _parseRuntimeSec(Map<String, dynamic> json) {
  final explicitSec = _parseFiniteNum(json['runtime_sec']);
  if (explicitSec != null && explicitSec > 0) {
    final sec = explicitSec.round();
    return sec > 0 ? sec : 1;
  }
  final rawRuntime = _parseFiniteNum(json['runtime']);
  if (rawRuntime == null || rawRuntime <= 0) {
    return 0;
  }
  final rawKey = json['canonical_key'];
  final hasCanonical = rawKey is String && rawKey.trim().isNotEmpty;
  final sec = hasCanonical ? rawRuntime.round() : (rawRuntime * 60).round();
  return sec > 0 ? sec : 1;
}

String _optTrimmedString(dynamic raw) => raw is String ? raw.trim() : '';

/// Strip private filesystem paths and URLs before surfacing origin metadata.
String _sanitizeOriginText(dynamic raw) {
  if (raw is! String) return '';
  final text = raw.replaceAll(RegExp(r'[\r\n\t]+'), ' ').trim();
  if (text.isEmpty) return '';
  if (text.contains('://') ||
      text.contains('\\') ||
      RegExp(r'^[A-Za-z]:').hasMatch(text) ||
      RegExp(r'(^|\s)[~.]?/\S').hasMatch(text) ||
      RegExp(r'\S+/\S+/\S+').hasMatch(text) ||
      RegExp(r'\bwww\.\S+', caseSensitive: false).hasMatch(text)) {
    return '';
  }
  return text;
}

String _readableOriginCode(String raw, {bool isTitleSource = false}) {
  final s = _sanitizeOriginText(raw);
  if (s.isEmpty) return '';
  switch (s.toLowerCase()) {
    case 'pool':
    case 'subscription':
    case 'subscription_pool':
      return '订阅池';
    case 'scrape':
    case 'scraper':
    case 'scraped':
    case 'online':
    case 'online_scrape':
      return isTitleSource ? '在线刮削' : '刮削入库';
    case 'nfo':
    case 'local_nfo':
      return 'NFO 资料';
    case 'manual':
    case 'user':
    case 'user_edit':
      return '手动录入';
    case 'watchlist':
    case 'watch_later':
      return '稍后再看';
    case 'import':
    case 'imported':
      return '导入资料';
    case 'legacy':
    case 'amane':
    case 'legacy_amane':
    case 'migration':
    case 'migrated':
      return '旧库迁移';
    case 'plugin':
      return '插件同步';
    case 'filename':
    case 'file':
      return '文件名解析';
    case 'number':
    case 'code':
      return '番号';
    case 'metadata':
    case 'catalog':
      return '片库资料';
    case 'unknown':
    case 'none':
      return '';
    default:
      return s;
  }
}

/// Only the leaf belongs in a source picker, including for signed links.
String mediaDisplayName(String raw) {
  final path = raw.trim().replaceAll('\\', '/').split(RegExp(r'[?#]')).first;
  if (path.contains('://') && !path.split('://').last.contains('/')) return '';
  return path.split('/').last.trim();
}

int? _optPositiveInt(dynamic raw) {
  if (raw is int) return raw > 0 ? raw : null;
  if (raw is num && raw.isFinite && raw.toInt() == raw) {
    final v = raw.toInt();
    return v > 0 ? v : null;
  }
  return null;
}

List<String> _strList(dynamic raw) {
  if (raw is List) {
    return raw.map((e) => '$e').where((s) => s.trim().isNotEmpty).toList();
  }
  return const [];
}

/// Minimal zero-login public user card returned by `GET /api/v1/auth/public-users`.
class PublicUserCard {
  const PublicUserCard({
    required this.id,
    required this.username,
    required this.displayName,
    this.avatarUrl = '',
  });

  final int id;
  final String username;
  final String displayName;
  final String avatarUrl;

  factory PublicUserCard.fromJson(Map<String, dynamic> j) => PublicUserCard(
        id: (j['id'] as num?)?.toInt() ?? 0,
        username: '${j['username'] ?? ''}',
        displayName: '${j['display_name'] ?? j['username'] ?? ''}',
        avatarUrl: '${j['avatar_url'] ?? ''}',
      );
}

/// Full Emby-grade RBAC user account model (`GET /api/v1/auth/me` & `/api/v1/users`).
class UserAccount {
  const UserAccount({
    this.id = 0,
    this.username = '',
    this.displayName = '',
    this.avatarUrl = '',
    this.role = 'viewer',
    this.isDisabled = false,
    this.hiddenOnLogin = false,
    this.allowedLibraryIds,
    this.canDownload = true,
    this.canUseAi = true,
    this.aiDailyBudgetUsd,
    this.canCast = true,
    this.canEditMeta = false,
    this.maxConcurrentSessions = 0,
    this.activeSessions = 0,
  });

  final int id;
  final String username;
  final String displayName;
  final String avatarUrl;
  final String role;
  final bool isDisabled;
  final bool hiddenOnLogin;
  final List<String>? allowedLibraryIds; // null = unrestricted all libraries
  final bool canDownload;
  final bool canUseAi;
  final double? aiDailyBudgetUsd;
  final bool canCast;
  final bool canEditMeta;
  final int maxConcurrentSessions;
  final int activeSessions;

  bool get isAdmin => role == 'admin';
  String get shownName => displayName.isNotEmpty ? displayName : username;

  factory UserAccount.fromJson(Map<String, dynamic> j) {
    final caps = (j['capabilities'] as Map<String, dynamic>?) ?? j;
    final rawLibs = j['allowed_library_ids'];
    final List<String>? libs = rawLibs is List
        ? rawLibs.map((e) => '$e').where((s) => s.trim().isNotEmpty).toList()
        : null;
    final role = '${j['role'] ?? 'viewer'}';
    final admin = role == 'admin';
    return UserAccount(
      id: (j['id'] ?? j['user_id'] as num?) is num ? ((j['id'] ?? j['user_id']) as num).toInt() : 0,
      username: '${j['username'] ?? ''}',
      displayName: '${j['display_name'] ?? ''}',
      avatarUrl: '${j['avatar_url'] ?? ''}',
      role: role,
      isDisabled: j['is_disabled'] == true,
      hiddenOnLogin: j['hidden_on_login'] == true,
      allowedLibraryIds: admin ? null : libs,
      canDownload: admin || (caps['can_download'] ?? j['can_download']) != false,
      canUseAi: admin || (caps['can_use_ai'] ?? j['can_use_ai']) != false,
      aiDailyBudgetUsd: (caps['ai_daily_budget_usd'] ?? j['ai_daily_budget_usd']) is num
          ? ((caps['ai_daily_budget_usd'] ?? j['ai_daily_budget_usd']) as num).toDouble()
          : null,
      canCast: admin || (caps['can_cast'] ?? j['can_cast']) != false,
      canEditMeta: admin || (caps['can_edit_meta'] ?? j['can_edit_meta']) == true,
      maxConcurrentSessions:
          ((caps['max_concurrent_sessions'] ?? j['max_concurrent_sessions']) as num?)?.toInt() ?? 0,
      activeSessions: (j['active_sessions'] as num?)?.toInt() ?? 0,
    );
  }
}

/// Subscription pool bucket metadata returned by `GET /api/v1/pool/channels`.
class PoolChannelInfo {
  const PoolChannelInfo({
    required this.channel,
    required this.name,
    this.isBuiltin = true,
    this.readOnly = false,
    this.enabled = true,
    this.dispatchMode = 'manual_review',
    this.pollIntervalMinutes = 0,
    this.pendingCount = 0,
    this.wantedCount = 0,
    this.counts = const {},
    this.autoPushFilters = const {},
  });

  final String channel;
  final String name;
  final bool isBuiltin;
  final bool readOnly;
  final bool enabled;
  final String dispatchMode; // manual_review | auto_push
  final int pollIntervalMinutes;
  final int pendingCount;
  final int wantedCount;
  final Map<String, int> counts;
  final Map<String, dynamic> autoPushFilters;

  bool get isAutoPush => dispatchMode == 'auto_push';

  factory PoolChannelInfo.fromJson(Map<String, dynamic> j) {
    final rawCounts = (j['counts'] as Map?) ?? const {};
    final counts = <String, int>{};
    rawCounts.forEach((k, v) {
      if (v is num) counts['$k'] = v.toInt();
    });
    return PoolChannelInfo(
      channel: '${j['channel'] ?? ''}',
      name: '${j['name'] ?? j['channel'] ?? ''}',
      isBuiltin: j['is_builtin'] != false,
      readOnly: j['read_only'] == true,
      enabled: j['enabled'] != false,
      dispatchMode: '${j['dispatch_mode'] ?? 'manual_review'}',
      pollIntervalMinutes: (j['poll_interval_minutes'] as num?)?.toInt() ?? 0,
      pendingCount: (j['pending_count'] as num?)?.toInt() ?? 0,
      wantedCount: (j['wanted_count'] as num?)?.toInt() ?? 0,
      counts: counts,
      autoPushFilters: (j['auto_push_filters'] as Map<String, dynamic>?) ?? const {},
    );
  }
}
