import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../core/api_client.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/glass_kit.dart';
import '../widgets/stored_links.dart';
import 'detail_page.dart';
import 'shorts_page.dart';

class _LibCreator {
  const _LibCreator({
    required this.id,
    required this.name,
    required this.hasRealName,
    required this.creatorKind,
    required this.itemCount,
    required this.platform,
    required this.bio,
    required this.styleTags,
    required this.signatureWorks,
    required this.profileLabel,
    required this.aliases,
    required this.handles,
    required this.searchTerm,
    required this.previews,
  });
  final int id, itemCount;
  final bool hasRealName;
  final String name, creatorKind, platform, bio, profileLabel, searchTerm;
  final List<String> styleTags, signatureWorks, aliases, handles, previews;
}

class _CreatorWork {
  const _CreatorWork({
    required this.id,
    required this.canonicalKey,
    required this.number,
    required this.title,
    this.coverHint,
    this.hasExplicitCover = false,
    this.sourceSummary = '',
    this.firstSourceAt = '',
    this.latestSourceAt = '',
    this.releaseDate = '',
  });
  final int id;
  final String canonicalKey,
      number,
      title,
      sourceSummary,
      firstSourceAt,
      latestSourceAt,
      releaseDate;
  final CoverHint? coverHint;
  final bool hasExplicitCover;
}

class _DiscoverCreator {
  const _DiscoverCreator({
    required this.key,
    required this.canonicalName,
    required this.displayName,
    required this.platform,
    required this.previews,
    required this.aliases,
    required this.handles,
    required this.styleTags,
    required this.signatureWorks,
    required this.kind,
    required this.subscribed,
    required this.profileLabel,
    required this.bio,
    required this.searchTerm,
  });
  final String key,
      canonicalName,
      displayName,
      platform,
      kind,
      profileLabel,
      bio,
      searchTerm;
  final List<String> previews, aliases, handles, styleTags, signatureWorks;
  final bool subscribed;
}

class _SniffItem {
  const _SniffItem(
    this.uri,
    this.title,
    this.label,
    this.sizeText,
    this.source,
  );
  final String uri, title, label, sizeText, source;
}

final RegExp _kHttpRe = RegExp(r'https?://\S+', caseSensitive: false);
final RegExp _kMagRe = RegExp(r'magnet:\S+', caseSensitive: false);
final RegExp _kEd2kRe = RegExp(r'ed2k:\S+', caseSensitive: false);
final RegExp _kCredRe = RegExp(
  r'[a-z0-9._%+-]+:[^@\s]+@',
  caseSensitive: false,
);

bool _isDownloadableUri(String raw) {
  final s = raw.trim();
  if (s.isEmpty || RegExp(r'[\x00-\x1f\x7f]').hasMatch(s)) return false;
  final lower = s.toLowerCase();
  return lower.startsWith('magnet:?') || lower.startsWith('ed2k://|file|');
}

String _cleanText(dynamic raw) =>
    raw is! String
        ? ''
        : raw
            .replaceAll(_kHttpRe, '外部来源')
            .replaceAll(_kMagRe, '磁力线索')
            .replaceAll(_kEd2kRe, '电驴线索')
            .replaceAll(_kCredRe, '')
            .trim();

int _safeInt(dynamic raw) {
  if (raw is int) return raw;
  if (raw is num && raw.isFinite) return raw.toInt();
  return raw is String ? (int.tryParse(raw) ?? 0) : 0;
}

List<String> _strList(dynamic raw, {required bool clean}) {
  if (raw is! List) return const [];
  final out = <String>[];
  for (final e in raw) {
    if (e is! String) continue;
    final v = clean ? _cleanText(e) : e.trim();
    if (v.isNotEmpty && !out.contains(v)) out.add(v);
  }
  return out;
}

String _originOf(String raw) {
  final u = Uri.tryParse(raw.trim());
  if (u == null ||
      (u.scheme != 'http' && u.scheme != 'https') ||
      u.host.isEmpty) {
    return '';
  }
  return '${u.scheme.toLowerCase()}://${u.authority.toLowerCase()}';
}

String _safeMediaUrl(AveraApiClient api, String raw) {
  final s = raw.trim();
  if (s.isEmpty || s.startsWith('//') || s.contains('\\')) return '';
  if (s.startsWith('/api/')) {
    final r = api.resolveUrl(s);
    return (r.startsWith('http://') || r.startsWith('https://')) ? r : '';
  }
  final target = _originOf(s);
  if (target.isEmpty || !Uri.parse(s).path.startsWith('/api/')) return '';
  for (final base in [api.activeBase, api.lanUrl, api.wanUrl]) {
    if (_originOf(base) == target) return s;
  }
  return '';
}

String _firstNonEmpty(List<String> values) {
  for (final v in values) {
    if (v.isNotEmpty) return v;
  }
  return '';
}

List<String> _firstNonEmptyList(List<List<String>> lists) {
  for (final list in lists) {
    if (list.isNotEmpty) return list;
  }
  return const [];
}

String _safeSearchCandidate(dynamic raw) {
  if (raw is! String) return '';
  final s = raw.trim();
  if (s.isEmpty) return '';
  if (_kHttpRe.hasMatch(s) ||
      _kMagRe.hasMatch(s) ||
      _kEd2kRe.hasMatch(s) ||
      _kCredRe.hasMatch(s)) {
    return '';
  }
  return s;
}

String _pickSearchTerm(
  Map<String, dynamic> m, {
  required List<String> handles,
  required String canonicalName,
  String fallback = '',
}) {
  final q = _safeSearchCandidate(m['search_query']);
  if (q.isNotEmpty) return q;
  if (m['search_terms'] is List) {
    for (final e in m['search_terms'] as List) {
      final c = _safeSearchCandidate(e);
      if (c.isNotEmpty) return c;
    }
  }
  for (final h in handles) {
    final c = _safeSearchCandidate(h);
    if (c.isNotEmpty) return c;
  }
  final cn = _safeSearchCandidate(canonicalName);
  if (cn.isNotEmpty) return cn;
  return fallback;
}

bool _isConfusingProfileLabel(String text) {
  final s = text.trim();
  if (s.isEmpty) return true;
  if (s == '站内精选' || s == '站外未收录' || s == '站外热榜') return true;
  if (s.contains('站外未收录') && s.contains('站内精选')) return true;
  return false;
}

String _normalizeProfileLabel({
  required String profileLabel,
  required String sourceKind,
  required String sourceLabel,
  required String trendBadge,
  String fallback = '',
}) {
  final kind = sourceKind.trim().toLowerCase();
  if (kind == 'curated') return '内置资料';
  if (kind == 'plugin') {
    for (final cand in [profileLabel, sourceLabel, trendBadge]) {
      if (cand.isNotEmpty && !_isConfusingProfileLabel(cand)) return cand;
    }
    return '外部榜单';
  }
  for (final cand in [profileLabel, sourceLabel, trendBadge]) {
    if (cand.isEmpty) continue;
    if (cand == '站内精选' || (cand.contains('站外未收录') && cand.contains('站内精选'))) {
      return '内置资料';
    }
    if (!_isConfusingProfileLabel(cand)) return cand;
  }
  return fallback;
}

List<String> _collectSafeUrls(AveraApiClient api, List<String> raw) {
  final out = <String>[];
  for (final entry in raw) {
    final u = _safeMediaUrl(api, entry);
    if (u.isNotEmpty && !out.contains(u)) out.add(u);
  }
  return out;
}

List<String> _collectLibPreviews(
  AveraApiClient api,
  Map<String, dynamic> m, {
  List<String> fallback = const [],
}) {
  if (m['preview_images'] is List) {
    return _collectSafeUrls(api, _strList(m['preview_images'], clean: false));
  }
  final legacy = _collectSafeUrls(api, [
    ..._strList(m['preview_posters'], clean: false),
    if (m['avatar_url'] is String &&
        (m['avatar_url'] as String).trim().isNotEmpty)
      (m['avatar_url'] as String).trim(),
  ]);
  return legacy.isNotEmpty ? legacy : fallback;
}

List<String> _collectDiscPreviews(AveraApiClient api, Map<String, dynamic> m) {
  if (m['preview_images'] is List) {
    return _collectSafeUrls(api, _strList(m['preview_images'], clean: false));
  }
  return _collectSafeUrls(api, [
    if (m['avatar_url'] is String &&
        (m['avatar_url'] as String).trim().isNotEmpty)
      (m['avatar_url'] as String).trim(),
  ]);
}

_LibCreator? _parseLibCreator(
  AveraApiClient api,
  Map<String, dynamic> m, {
  _LibCreator? fallback,
}) {
  final parsedId = _safeInt(m['id']);
  final id = parsedId > 0 ? parsedId : (fallback?.id ?? 0);
  if (id <= 0) return null;
  final rawName = _cleanText(m['name']);
  final hasRealName = rawName.isNotEmpty || (fallback?.hasRealName ?? false);
  final name = rawName.isNotEmpty ? rawName : (fallback?.name ?? '创作者 #$id');
  final rawCnt =
      m.containsKey('item_count')
          ? _safeInt(m['item_count'])
          : (fallback?.itemCount ?? 0);
  final aliases = _firstNonEmptyList([
    _strList(m['aliases'], clean: true),
    fallback?.aliases ?? const [],
  ]);
  final handles = _firstNonEmptyList([
    _strList(m['handles'], clean: true),
    fallback?.handles ?? const [],
  ]);
  return _LibCreator(
    id: id,
    name: name,
    hasRealName: hasRealName,
    creatorKind: _firstNonEmpty([
      _cleanText(m['creator_kind']),
      _cleanText(m['kind']),
      fallback?.creatorKind ?? '',
    ]),
    itemCount: rawCnt < 0 ? 0 : rawCnt,
    platform: _firstNonEmpty([
      _cleanText(m['display_platform']),
      _cleanText(m['platform']),
      fallback?.platform ?? '',
    ]),
    bio: _firstNonEmpty([
      _cleanText(m['display_bio']),
      _cleanText(m['bio']),
      fallback?.bio ?? '',
    ]),
    styleTags: _firstNonEmptyList([
      _strList(m['style_tags'], clean: true),
      _strList(m['tags'], clean: true),
      fallback?.styleTags ?? const [],
    ]),
    signatureWorks: _firstNonEmptyList([
      _strList(m['signature_works'], clean: true),
      fallback?.signatureWorks ?? const [],
    ]),
    profileLabel: _normalizeProfileLabel(
      profileLabel: _cleanText(m['profile_label']),
      sourceKind: _cleanText(m['source_kind']),
      sourceLabel: _firstNonEmpty([
        _cleanText(m['source_label']),
        _cleanText(m['board_name']),
        _cleanText(m['source_name']),
      ]),
      trendBadge: '',
      fallback: fallback?.profileLabel ?? '',
    ),
    aliases: aliases,
    handles: handles,
    searchTerm: _pickSearchTerm(
      m,
      handles: handles,
      canonicalName: rawName.isNotEmpty ? rawName : (hasRealName ? name : ''),
      fallback: fallback?.searchTerm ?? '',
    ),
    previews: _collectLibPreviews(
      api,
      m,
      fallback: fallback?.previews ?? const [],
    ),
  );
}

List<_LibCreator> _parseLib(AveraApiClient api, Map<String, dynamic> obj) {
  final raw = obj['items'];
  if (raw is! List) return const [];
  final out = <_LibCreator>[];
  for (final e in raw) {
    if (e is! Map) continue;
    final item = _parseLibCreator(api, Map<String, dynamic>.from(e));
    if (item != null) out.add(item);
  }
  return out;
}

bool _shouldShowNumber(String number, String title) {
  final n = number.trim();
  final t = title.trim();
  if (n.isEmpty || n.toLowerCase() == t.toLowerCase()) return false;
  if (n.length > 28 || n.contains('/') || n.contains('\\')) return false;
  if (n.length >= 4 && t.toLowerCase().startsWith(n.toLowerCase())) {
    return false;
  }
  return true;
}

final RegExp _kDateOnlyRe = RegExp(r'^\d{4}-\d{2}-\d{2}$');
final RegExp _kDatePrefixRe = RegExp(r'^\d{4}-\d{2}-\d{2}');

String _formatWorkDate(String raw) {
  final s = raw.trim();
  if (s.isEmpty) return '';
  if (_kDateOnlyRe.hasMatch(s)) return s;
  final dt = DateTime.tryParse(s);
  if (dt != null) {
    final l = dt.toLocal();
    return '${l.year}-${l.month.toString().padLeft(2, '0')}-${l.day.toString().padLeft(2, '0')}';
  }
  return _kDatePrefixRe.firstMatch(s)?.group(0) ?? '';
}

List<_CreatorWork> _parseWorks(AveraApiClient api, Map<String, dynamic> obj) {
  final raw = obj['works'];
  if (raw is! List) return const [];
  final out = <_CreatorWork>[];
  for (final e in raw) {
    if (e is! Map) continue;
    final m = Map<String, dynamic>.from(e);
    final numStr = _cleanText(m['number']);
    final title = _cleanText(m['title']);
    final id = _safeInt(m['id']);
    final rawHint = CoverHint.fromJson(m['cover_hint']);
    final hint =
        rawHint == null
            ? null
            : CoverHint(
              creator: _cleanText(rawHint.creator),
              title: _cleanText(rawHint.title),
              group: _cleanText(rawHint.group),
              detail: _cleanText(rawHint.detail),
              variant: rawHint.variant,
              cloud: rawHint.cloud,
            );
    final hasExplicitCover =
        _safeMediaUrl(
          api,
          '${m['poster'] ?? m['poster_path'] ?? ''}',
        ).isNotEmpty ||
        _safeMediaUrl(
          api,
          '${m['fanart'] ?? m['fanart_path'] ?? ''}',
        ).isNotEmpty;
    out.add(
      _CreatorWork(
        id: id < 0 ? 0 : id,
        canonicalKey:
            m['canonical_key'] is String
                ? (m['canonical_key'] as String).trim()
                : '',
        number: numStr,
        title: title.isNotEmpty ? title : (numStr.isNotEmpty ? numStr : '未命名作品'),
        coverHint: hint,
        hasExplicitCover: hasExplicitCover,
        sourceSummary: _cleanText(m['source_summary']),
        firstSourceAt:
            m['first_source_at'] is String
                ? (m['first_source_at'] as String).trim()
                : '',
        latestSourceAt:
            m['latest_source_at'] is String
                ? (m['latest_source_at'] as String).trim()
                : '',
        releaseDate: _cleanText(m['release_date']),
      ),
    );
  }
  return out;
}

List<_DiscoverCreator> _parseDiscover(
  AveraApiClient api,
  Map<String, dynamic> obj,
) {
  final raw = obj['items'];
  if (raw is! List) return const [];
  final out = <_DiscoverCreator>[];
  for (var i = 0; i < raw.length; i++) {
    final e = raw[i];
    if (e is! Map) continue;
    final m = Map<String, dynamic>.from(e);
    if (_safeInt(m['owned_count']) > 0) continue;
    final cname = _cleanText(m['canonical_name']);
    final dname = _cleanText(m['display_name']);
    final name = dname.isNotEmpty ? dname : cname;
    if (name.isEmpty) continue;
    final canonical = cname.isNotEmpty ? cname : name;
    final handles = _strList(m['handles'], clean: true);
    out.add(
      _DiscoverCreator(
        key: canonical,
        canonicalName: canonical,
        displayName: name,
        platform: _firstNonEmpty([
          _cleanText(m['display_platform']),
          _cleanText(m['platform']),
        ]),
        previews: _collectDiscPreviews(api, m),
        aliases: _strList(m['aliases'], clean: true),
        handles: handles,
        styleTags: _firstNonEmptyList([
          _strList(m['style_tags'], clean: true),
          _strList(m['tags'], clean: true),
        ]),
        signatureWorks: _strList(m['signature_works'], clean: true),
        kind: _cleanText(m['kind']),
        subscribed: m['subscribed'] == true,
        profileLabel: _normalizeProfileLabel(
          profileLabel: _cleanText(m['profile_label']),
          sourceKind: _cleanText(m['source_kind']),
          sourceLabel: _firstNonEmpty([
            _cleanText(m['source_label']),
            _cleanText(m['board_name']),
            _cleanText(m['source_name']),
            _cleanText(m['source']),
          ]),
          trendBadge: _cleanText(m['trend_badge']),
        ),
        bio: _firstNonEmpty([
          _cleanText(m['display_bio']),
          _cleanText(m['bio']),
        ]),
        searchTerm: _pickSearchTerm(
          m,
          handles: handles,
          canonicalName: canonical,
        ),
      ),
    );
  }
  return out;
}

List<_SniffItem> _parseSniff(Map<String, dynamic> obj) {
  final raw = obj['items'];
  if (raw is! List) return const [];
  final out = <_SniffItem>[];
  for (final e in raw) {
    if (e is! Map) continue;
    final m = Map<String, dynamic>.from(e);
    final title = _cleanText(m['title']);
    final label = _cleanText(m['label']);
    out.add(
      _SniffItem(
        m['uri'] is String ? (m['uri'] as String).trim() : '',
        title.isNotEmpty ? title : (label.isNotEmpty ? label : '未命名资源'),
        label,
        _cleanText(m['size_text']),
        _cleanText(m['source']),
      ),
    );
  }
  return out;
}

String _safeError(Object err, String fallback) {
  if (err is ApiException) {
    final c = err.statusCode;
    if (c == 401) return '登录状态已失效，请重新登录后再试。';
    if (c == 403) return '当前账号暂无该操作权限。';
    if (c == 404) return '当前服务端暂未开启该接口。';
    if (c == 408 || c == 504) return '请求超时，请稍后重试。';
    if (c == 429) return '操作过于频繁，请稍后再试。';
    if (c >= 500) return '服务暂时繁忙，请稍后重试。';
  }
  return fallback;
}

class _CreatorCollageStage extends StatefulWidget {
  const _CreatorCollageStage({
    required this.urls,
    required this.title,
    required this.subline,
    required this.badge,
    required this.subBadge,
    this.subBadgeAccent = true,
    this.fallbackTags = const [],
    this.fallbackBio = '',
  });
  final List<String> urls;
  final String title, subline, badge, subBadge, fallbackBio;
  final bool subBadgeAccent;
  final List<String> fallbackTags;

  @override
  State<_CreatorCollageStage> createState() => _CreatorCollageStageState();
}

class _CreatorCollageStageState extends State<_CreatorCollageStage> {
  final Set<String> _failed = <String>{};

  @override
  void didUpdateWidget(covariant _CreatorCollageStage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.urls.join('\n') != widget.urls.join('\n')) _failed.clear();
  }

  void _markFailed(String url) {
    if (!mounted || url.isEmpty || _failed.contains(url)) return;
    setState(() => _failed.add(url));
  }

  Widget _tile(String url) => Image.network(
    url,
    key: ValueKey<String>(url),
    fit: BoxFit.cover,
    width: double.infinity,
    height: double.infinity,
    gaplessPlayback: true,
    errorBuilder: (_, __, ___) {
      WidgetsBinding.instance.addPostFrameCallback((_) => _markFailed(url));
      return const SizedBox.shrink();
    },
  );

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final vis =
        widget.urls
            .where((u) => u.isNotEmpty && !_failed.contains(u))
            .take(3)
            .toList();
    final trimmedTitle = widget.title.trim();
    final initial =
        trimmedTitle.runes.isNotEmpty
            ? String.fromCharCode(trimmedTitle.runes.first).toUpperCase()
            : '?';
    Widget stage;
    if (vis.length >= 3) {
      stage = Row(
        children: [
          Expanded(flex: 7, child: ClipRect(child: _tile(vis[0]))),
          const SizedBox(width: 2),
          Expanded(
            flex: 5,
            child: Column(
              children: [
                Expanded(child: ClipRect(child: _tile(vis[1]))),
                const SizedBox(height: 2),
                Expanded(child: ClipRect(child: _tile(vis[2]))),
              ],
            ),
          ),
        ],
      );
    } else if (vis.length == 2) {
      stage = Row(
        children: [
          Expanded(child: ClipRect(child: _tile(vis[0]))),
          const SizedBox(width: 2),
          Expanded(child: ClipRect(child: _tile(vis[1]))),
        ],
      );
    } else if (vis.length == 1) {
      stage = _tile(vis[0]);
    } else {
      final tags = widget.fallbackTags.take(2).toList();
      stage = Container(
        padding: const EdgeInsets.fromLTRB(12, 34, 12, 48),
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [pal.accent.withValues(alpha: 0.18), pal.cardHi, pal.card],
          ),
        ),
        alignment: Alignment.center,
        child: LayoutBuilder(
          builder:
              (_, box) => FittedBox(
                fit: BoxFit.scaleDown,
                alignment: Alignment.center,
                child: ConstrainedBox(
                  constraints: BoxConstraints(
                    maxWidth: box.maxWidth > 0 ? box.maxWidth : 240,
                  ),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        initial,
                        maxLines: 1,
                        overflow: TextOverflow.clip,
                        style: TextStyle(
                          fontSize: 22,
                          fontWeight: FontWeight.w700,
                          color: pal.ink,
                        ),
                      ),
                      const SizedBox(height: 5),
                      if (tags.isNotEmpty)
                        Wrap(
                          alignment: WrapAlignment.center,
                          spacing: 6,
                          runSpacing: 4,
                          children: [
                            for (final tag in tags)
                              ConstrainedBox(
                                constraints: const BoxConstraints(
                                  maxWidth: 112,
                                ),
                                child: Container(
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: 7,
                                    vertical: 2,
                                  ),
                                  decoration: BoxDecoration(
                                    color: pal.cardHi,
                                    borderRadius: BorderRadius.circular(
                                      AveraTokens.rPill,
                                    ),
                                    border: Border.all(
                                      color: AveraTokens.stroke,
                                      width: 0.6,
                                    ),
                                  ),
                                  child: Text(
                                    tag,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(
                                      fontSize: 10.5,
                                      color: AveraTokens.textDim,
                                    ),
                                  ),
                                ),
                              ),
                          ],
                        )
                      else if (widget.fallbackBio.isNotEmpty)
                        Text(
                          widget.fallbackBio,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          textAlign: TextAlign.center,
                          style: const TextStyle(
                            fontSize: 11,
                            color: AveraTokens.textDim,
                          ),
                        )
                      else
                        const Text(
                          '暂无图片',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 11,
                            color: AveraTokens.textFaint,
                          ),
                        ),
                    ],
                  ),
                ),
              ),
        ),
      );
    }
    return AspectRatio(
      aspectRatio: 16 / 10,
      child: ColoredBox(
        color: pal.cardHi,
        child: Stack(
          fit: StackFit.expand,
          children: [
            stage,
            IgnorePointer(
              child: DecoratedBox(
                decoration: BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topCenter,
                    end: Alignment.bottomCenter,
                    stops: const [0.32, 0.70, 1.0],
                    colors: [
                      AveraTokens.bgRoot.withValues(alpha: 0.0),
                      AveraTokens.bgRoot.withValues(alpha: 0.52),
                      AveraTokens.bgRoot.withValues(alpha: 0.90),
                    ],
                  ),
                ),
              ),
            ),
            if (widget.badge.isNotEmpty || widget.subBadge.isNotEmpty)
              Positioned(
                left: 10,
                top: 10,
                right: 10,
                child: IgnorePointer(
                  child: Wrap(
                    spacing: 6,
                    runSpacing: 4,
                    children: [
                      if (widget.badge.isNotEmpty)
                        ConstrainedBox(
                          constraints: const BoxConstraints(maxWidth: 160),
                          child: Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 3,
                            ),
                            decoration: BoxDecoration(
                              color: AveraTokens.bgRoot.withValues(alpha: 0.72),
                              borderRadius: BorderRadius.circular(
                                AveraTokens.rPill,
                              ),
                              border: Border.all(
                                color: AveraTokens.stroke,
                                width: 0.6,
                              ),
                            ),
                            child: Text(
                              widget.badge,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                fontSize: 10.5,
                                fontWeight: FontWeight.w500,
                                color: AveraTokens.textPrimary,
                              ),
                            ),
                          ),
                        ),
                      if (widget.subBadge.isNotEmpty)
                        ConstrainedBox(
                          constraints: const BoxConstraints(maxWidth: 160),
                          child: Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 3,
                            ),
                            decoration: BoxDecoration(
                              color:
                                  widget.subBadgeAccent
                                      ? pal.accent.withValues(alpha: 0.24)
                                      : AveraTokens.bgRoot.withValues(
                                        alpha: 0.72,
                                      ),
                              borderRadius: BorderRadius.circular(
                                AveraTokens.rPill,
                              ),
                              border: Border.all(
                                color:
                                    widget.subBadgeAccent
                                        ? pal.ink.withValues(alpha: 0.45)
                                        : AveraTokens.stroke,
                                width: 0.6,
                              ),
                            ),
                            child: Text(
                              widget.subBadge,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 10.5,
                                fontWeight: FontWeight.w500,
                                color:
                                    widget.subBadgeAccent
                                        ? pal.ink
                                        : AveraTokens.textDim,
                              ),
                            ),
                          ),
                        ),
                    ],
                  ),
                ),
              ),
            Positioned(
              left: 12,
              right: 12,
              bottom: 10,
              child: IgnorePointer(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      widget.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w700,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                    if (widget.subline.isNotEmpty)
                      Text(
                        widget.subline,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 11,
                          color: AveraTokens.textDim,
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class CreatorsPage extends StatefulWidget {
  const CreatorsPage({super.key});
  @override
  State<CreatorsPage> createState() => _CreatorsPageState();
}

class _CreatorsPageState extends State<CreatorsPage>
    with WidgetsBindingObserver {
  static const int _kWorksPageSize = 120;
  String _sniffTitle = '',
      _sniffError = '',
      _sniffNote = '',
      _sniffFeedback = '';
  bool _sniffOpen = false,
      _sniffLoading = false,
      _sniffFeedbackCanViewSaved = false;
  int _sniffSeq = 0, _choicesSeq = 0, _saveSeq = 0;
  DownloadChoices? _downloadChoices;
  final Set<String> _clueBusyUris = <String>{},
      _clueDoneUris = <String>{},
      _saveBusyUris = <String>{},
      _saveDoneUris = <String>{};
  List<_SniffItem> _sniffItems = const [];
  final TextEditingController _libSearchCtrl = TextEditingController();
  final ScrollController _libScrollCtrl = ScrollController();
  Timer? _libSearchTimer;
  String _activeTab = 'library',
      _libQuery = '',
      _libSort = 'count_desc',
      _worksOrder = 'default',
      _libError = '',
      _worksError = '',
      _worksMoreError = '',
      _discError = '',
      _expandedDiscKey = '',
      _busyKey = '',
      _feedbackText = '',
      _loadedScopeKey = '';
  bool _isAdmin = false,
      _libLoading = false,
      _libLoaded = false,
      _worksLoading = false,
      _worksLoadingMore = false,
      _worksLoaded = false,
      _worksHasMore = false,
      _worksHasTotal = false,
      _discLoading = false,
      _discLoaded = false;
  int _expandedLibId = -1,
      _worksTotal = 0,
      _worksOffset = 0,
      _epoch = 0,
      _tabEpoch = 0,
      _libSeq = 0,
      _discSeq = 0,
      _worksSeq = 0,
      _adminSeq = 0;
  _LibCreator? _expandedLibDetail;
  List<_LibCreator> _libItems = const [];
  List<_CreatorWork> _worksList = const [];
  List<_DiscoverCreator> _discItems = const [];
  List<Map<String, dynamic>> _feedItems = const [];
  bool _feedLoading = false;
  bool _feedLoaded = false;
  int _feedTotal = 0;
  int _feedOffset = 0;
  String _feedScope = 'all';
  String _feedLength = 'all';
  final Set<int> _subscribedIds = <int>{};
  final Set<String> _subscribedDiscKeys = <String>{};

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.api.hasAuth ? 1 : 0}|${app.currentUser.id}|${app.role}|${app.canDownload ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';
  bool _reqAlive(int e, String scope) {
    if (!mounted || e != _epoch) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn && app.api.hasAuth && _scopeKey(app) == scope;
  }

  bool _hasDownloadPerm(AveraAppState app) =>
      app.isLoggedIn &&
      app.api.hasAuth &&
      app.canDownload &&
      app.role.trim().toLowerCase() != 'demo';

  bool _canSaveToCenter(AveraAppState app) =>
      _hasDownloadPerm(app) && _downloadChoices?.linkShelf == true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      _libSearchTimer?.cancel();
      _choicesSeq++;
      _saveSeq++;
      _downloadChoices = null;
      _closeSniff();
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _bootSession();
        });
      }
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _resetState();
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _bootSession();
        });
      }
    }
  }

  @override
  void dispose() {
    _epoch++;
    _choicesSeq++;
    _saveSeq++;
    _libSearchTimer?.cancel();
    _libSearchCtrl.dispose();
    _libScrollCtrl.dispose();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  int _libTotal = 0, _discTotal = 0, _libOffset = 0, _discOffset = 0;
  void _closeSniff({bool notify = true}) {
    _sniffSeq++;
    _saveSeq++;
    void clear() {
      _sniffOpen = false;
      _sniffTitle = '';
      _sniffLoading = false;
      _sniffError = '';
      _sniffNote = '';
      _sniffFeedback = '';
      _sniffFeedbackCanViewSaved = false;
      _sniffItems = const [];
      _clueBusyUris.clear();
      _clueDoneUris.clear();
      _saveBusyUris.clear();
      _saveDoneUris.clear();
    }

    if (notify && mounted) {
      setState(clear);
    } else {
      clear();
    }
  }

  void _clearWorksState() {
    _worksSeq++;
    _expandedLibId = -1;
    _expandedLibDetail = null;
    _worksOrder = 'default';
    _worksList = const [];
    _worksLoading = false;
    _worksLoadingMore = false;
    _worksLoaded = false;
    _worksHasMore = false;
    _worksHasTotal = false;
    _worksTotal = 0;
    _worksOffset = 0;
    _worksError = '';
    _worksMoreError = '';
  }

  void _resetState() {
    _libSearchTimer?.cancel();
    _closeSniff(notify: false);
    _clearWorksState();
    _libTotal = _discTotal = _libOffset = _discOffset = 0;
    _libQuery = '';
    _libSort = 'count_desc';
    _libSearchCtrl.clear();
    _epoch++;
    _tabEpoch++;
    _choicesSeq++;
    _saveSeq++;
    _downloadChoices = null;
    _isAdmin = false;
    _libItems = const [];
    _libLoading = false;
    _libError = '';
    _libLoaded = false;
    _subscribedIds.clear();
    _discItems = const [];
    _subscribedDiscKeys.clear();
    _discLoading = false;
    _discError = '';
    _discLoaded = false;
    _feedItems = const [];
    _feedLoading = false;
    _feedLoaded = false;
    _feedOffset = 0;
    _feedTotal = 0;
    _feedSeq++;
    _expandedDiscKey = '';
    _busyKey = '';
    _feedbackText = '';
  }

  void _bootSession() {
    _confirmAdmin();
    _loadTab(_activeTab);
  }

  void _switchTab(String next) {
    if (_activeTab == next) return;
    final pendingSearch = _libSearchTimer?.isActive == true;
    _libSearchTimer?.cancel();
    setState(() {
      _closeSniff(notify: false);
      if (pendingSearch) {
        _libQuery = _libSearchCtrl.text.trim();
        _libLoaded = false;
      }
      _activeTab = next;
      _tabEpoch++;
      _feedbackText = '';
      _libLoading = false;
      _discLoading = false;
      if (_expandedLibId != -1 && !_worksLoaded) {
        _clearWorksState();
      } else {
        _worksSeq++;
        _worksLoading = false;
        _worksLoadingMore = false;
      }
    });
    if ((next == 'library' && !_libLoaded) ||
        (next == 'discover' && !_discLoaded) ||
        (next == 'feed' && !_feedLoaded)) {
      _loadTab(next);
    }
  }

  Future<void> _confirmAdmin() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final e = _epoch, scope = _scopeKey(app), seq = ++_adminSeq;
    try {
      final res = await app.api.getJson('/api/v1/auth/me');
      if (!_reqAlive(e, scope) || seq != _adminSeq) return;
      final role = '${res['role'] ?? ''}'.trim().toLowerCase();
      setState(() => _isAdmin = role == 'admin');
      if (_isAdmin) _loadSubscriptions();
    } catch (_) {
      if (_reqAlive(e, scope) && seq == _adminSeq) {
        setState(() => _isAdmin = false);
      }
    }
  }

  Future<void> _loadSubscriptions() async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || !_isAdmin) return;
    final e = _epoch, scope = _scopeKey(app);
    try {
      final res = await app.api.getJson('/api/v1/creators/subscriptions');
      if (!_reqAlive(e, scope) || !_isAdmin) return;
      final raw = res['creator_ids'];
      final ids = <int>{};
      if (raw is List) {
        for (final v in raw) {
          final n = _safeInt(v);
          if (n > 0) ids.add(n);
        }
      }
      setState(() {
        _subscribedIds
          ..clear()
          ..addAll(ids);
      });
    } catch (_) {}
  }

  int _feedSeq = 0;

  Future<void> _loadCnFeed({bool append = false}) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final e = _epoch, scope = _scopeKey(app), seq = ++_feedSeq;
    setState(() => _feedLoading = true);
    final offset = append ? _feedOffset : 0;
    try {
      final res = await app.api.getJson(
        '/api/v1/creators/cn-feed',
        query: {
          'scope': _feedScope,
          'length': _feedLength,
          'sort': 'latest',
          'limit': '36',
          'offset': '$offset',
        },
      );
      if (!_reqAlive(e, scope) || seq != _feedSeq) return;
      final list = ((res['items'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      final total = (res['total'] as num?)?.toInt() ?? (offset + list.length);
      setState(() {
        _feedItems = append ? [..._feedItems, ...list] : list;
        _feedOffset = offset + list.length;
        _feedTotal = total;
        _feedLoaded = true;
        _feedLoading = false;
      });
    } catch (_) {
      if (_reqAlive(e, scope) && seq == _feedSeq) {
        setState(() {
          _feedLoading = false;
          _feedbackText = '加载国产/网黄动态流失败，请稍后重试';
        });
      }
    }
  }

  Future<void> _loadTab(String tab, {bool append = false}) async {
    if (tab == 'feed') {
      await _loadCnFeed(append: append);
      return;
    }
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    final e = _epoch,
        t = _tabEpoch,
        scope = _scopeKey(app),
        isLib = tab == 'library';
    final seq = isLib ? ++_libSeq : ++_discSeq;
    final offset = append ? (isLib ? _libOffset : _discOffset) : 0;
    setState(() {
      if (isLib) {
        _libLoading = true;
        _libError = '';
      } else {
        _discLoading = true;
        _discError = '';
      }
    });
    try {
      final res =
          isLib
              ? await app.api.getJson(
                '/api/v1/creators',
                query: {
                  'limit': '48',
                  'offset': '$offset',
                  'owned_only': 'true',
                  'sort': _libSort,
                  if (_libQuery.isNotEmpty) 'q': _libQuery,
                },
              )
              : await app.api.getJson(
                '/api/v1/creators/discover',
                query: {'scope': 'unowned', 'limit': '36', 'offset': '$offset'},
              );
      if (!_reqAlive(e, scope) ||
          t != _tabEpoch ||
          seq != (isLib ? _libSeq : _discSeq)) {
        return;
      }
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      final count = res['items'] is List ? (res['items'] as List).length : 0;
      final consumed = offset + count;
      final declared = _safeInt(res['total']);
      final total = count == 0 || declared < consumed ? consumed : declared;
      setState(() {
        _feedbackText = '';
        if (isLib) {
          final items = _parseLib(curApp.api, res);
          final listed = _libItems.map((item) => item.id).toSet();
          _libItems =
              append
                  ? [
                    ..._libItems,
                    ...items.where((item) => !listed.contains(item.id)),
                  ]
                  : items;
          if (!append &&
              _expandedLibId != -1 &&
              !_libItems.any((item) => item.id == _expandedLibId)) {
            _clearWorksState();
          }
          _libTotal = total;
          _libOffset = consumed;
          _libLoaded = true;
          _libLoading = false;
        } else {
          final items = _parseDiscover(curApp.api, res);
          final listed = _discItems.map((item) => item.key).toSet();
          _discItems =
              append
                  ? [
                    ..._discItems,
                    ...items.where((item) => !listed.contains(item.key)),
                  ]
                  : items;
          if (!append) {
            _subscribedDiscKeys.clear();
            if (_expandedDiscKey.isNotEmpty &&
                !_discItems.any((item) => item.key == _expandedDiscKey)) {
              _expandedDiscKey = '';
            }
          }
          _subscribedDiscKeys.addAll(
            items.where((it) => it.subscribed).map((it) => it.key),
          );
          _discTotal = total;
          _discOffset = consumed;
          _discLoaded = true;
          _discLoading = false;
        }
      });
    } catch (err) {
      if (!_reqAlive(e, scope) ||
          t != _tabEpoch ||
          seq != (isLib ? _libSeq : _discSeq)) {
        return;
      }
      final msg = _safeError(
        err,
        isLib ? '片库创作者加载失败，请稍后重试。' : '未收录创作者加载失败，请稍后重试。',
      );
      setState(() {
        if (isLib) {
          _libError = msg;
          _libLoading = false;
          if (_libItems.isNotEmpty) _feedbackText = msg;
        } else {
          _discError = msg;
          _discLoading = false;
          if (_discItems.isNotEmpty) _feedbackText = msg;
        }
      });
    }
  }

  String _workKey(_CreatorWork w) {
    if (w.id > 0) return 'id:${w.id}';
    if (w.canonicalKey.isNotEmpty) return 'ck:${w.canonicalKey}';
    return 'nt:${w.number}|${w.title}';
  }

  void _onLibSearchChanged(String raw) {
    setState(() {});
    _libSearchTimer?.cancel();
    final next = raw.trim();
    if (next == _libQuery) return;
    _libSearchTimer = Timer(const Duration(milliseconds: 320), () {
      if (!mounted || _activeTab != 'library') return;
      _applyLibFilter(query: next);
    });
  }

  void _applyLibFilter({String? query, String? sort, bool force = false}) {
    _libSearchTimer?.cancel();
    final nextQ = query ?? _libSearchCtrl.text.trim();
    final nextSort = sort ?? _libSort;
    final changed = nextQ != _libQuery || nextSort != _libSort;
    if (!force && !changed && _libLoaded && _libError.isEmpty) return;
    setState(() {
      _libQuery = nextQ;
      _libSort = nextSort;
    });
    if (changed && _libScrollCtrl.hasClients) {
      _libScrollCtrl.jumpTo(0);
    }
    _loadTab('library');
  }

  Future<void> _loadWorks(
    _LibCreator item, {
    bool append = false,
    String? order,
  }) async {
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn) return;
    if (append) {
      if (_expandedLibId != item.id ||
          _worksLoading ||
          _worksLoadingMore ||
          !_worksHasMore) {
        return;
      }
    }
    final reqOrder =
        order ??
        (append || _expandedLibId == item.id ? _worksOrder : 'default');
    final e = _epoch,
        t = _tabEpoch,
        scope = _scopeKey(app),
        seq = ++_worksSeq,
        targetId = item.id,
        offset = append ? _worksOffset : 0;
    setState(() {
      if (append) {
        _worksLoadingMore = true;
        _worksMoreError = '';
      } else {
        _expandedLibId = targetId;
        _expandedLibDetail = item;
        _worksOrder = reqOrder;
        _worksList = const [];
        _worksLoading = true;
        _worksLoadingMore = false;
        _worksLoaded = false;
        _worksHasMore = false;
        _worksHasTotal = false;
        _worksTotal = 0;
        _worksOffset = 0;
        _worksError = '';
        _worksMoreError = '';
      }
    });
    try {
      final res = await app.api.getJson(
        '/api/v1/creators/$targetId',
        query: {
          'owned_only': 'true',
          'limit': '$_kWorksPageSize',
          'offset': '$offset',
          'order': reqOrder,
        },
      );
      if (!_reqAlive(e, scope) ||
          t != _tabEpoch ||
          seq != _worksSeq ||
          _expandedLibId != targetId ||
          _worksOrder != reqOrder) {
        return;
      }
      if (!mounted) return;
      final curApp = AveraAppScope.of(context);
      final rawCreator = res['creator'];
      final baseCreator = _expandedLibDetail ?? item;
      final detailCreator =
          rawCreator is Map
              ? _parseLibCreator(
                curApp.api,
                Map<String, dynamic>.from(rawCreator),
                fallback: baseCreator,
              )
              : baseCreator;
      final rawWorks = res['works'];
      final batchCount = rawWorks is List ? rawWorks.length : 0;
      final parsed = _parseWorks(curApp.api, res);
      final seen = append ? _worksList.map(_workKey).toSet() : <String>{};
      final added = parsed.where((w) => seen.add(_workKey(w))).toList();
      final nextList = append ? [..._worksList, ...added] : added;
      final nextOffset = offset + batchCount;
      final rawTotalVal = res['total'];
      final int? parsedTotal =
          rawTotalVal is int
              ? rawTotalVal
              : (rawTotalVal is num && rawTotalVal.isFinite
                  ? rawTotalVal.toInt()
                  : (rawTotalVal is String
                      ? int.tryParse(rawTotalVal.trim())
                      : null));
      final int? declaredTotal =
          parsedTotal != null && parsedTotal >= 0 ? parsedTotal : null;
      final hasMore =
          res['has_more'] == true &&
          batchCount > 0 &&
          (!append || added.isNotEmpty) &&
          (declaredTotal == null || nextOffset < declaredTotal);
      final nextTotal =
          declaredTotal != null
              ? (declaredTotal < nextList.length
                  ? nextList.length
                  : declaredTotal)
              : nextList.length;
      setState(() {
        _expandedLibDetail = detailCreator ?? baseCreator;
        _worksList = nextList;
        _worksOffset = nextOffset;
        _worksHasTotal = declaredTotal != null;
        _worksTotal = nextTotal;
        _worksHasMore = hasMore;
        _worksLoaded = true;
        _worksLoading = false;
        _worksLoadingMore = false;
        _worksError = '';
        _worksMoreError = '';
      });
    } catch (err) {
      if (!_reqAlive(e, scope) ||
          t != _tabEpoch ||
          seq != _worksSeq ||
          _expandedLibId != targetId ||
          _worksOrder != reqOrder) {
        return;
      }
      final msg = _safeError(
        err,
        append ? '更多作品加载失败，请稍后重试。' : '作品列表加载失败，请稍后重试。',
      );
      setState(() {
        if (append) {
          _worksMoreError = msg;
          _worksLoadingMore = false;
        } else {
          _worksError = msg;
          _worksLoading = false;
        }
      });
    }
  }

  Future<void> _toggleLibExpand(_LibCreator item) async {
    if (_expandedLibId == item.id) {
      setState(_clearWorksState);
      return;
    }
    await _loadWorks(item);
  }

  void _openWork(_CreatorWork work) {
    final ck =
        work.canonicalKey.isNotEmpty
            ? work.canonicalKey
            : (work.id > 0 ? '${work.id}' : work.number);
    if (ck.isEmpty) return;
    Navigator.of(
      context,
    ).push(MaterialPageRoute(builder: (_) => DetailPage(canonicalKey: ck)));
  }

  Future<void> _copySearchTerm(String term) async {
    final clean = term.trim();
    if (clean.isEmpty) return;
    try {
      await Clipboard.setData(ClipboardData(text: clean));
      if (!mounted) return;
      setState(() => _feedbackText = '已复制搜词「$clean」');
    } catch (_) {
      if (!mounted) return;
      setState(() => _feedbackText = '复制失败，请稍后重试。');
    }
  }

  bool _isLibSub(int id) => _isAdmin && _subscribedIds.contains(id);
  bool _isDiscSub(String key) => _isAdmin && _subscribedDiscKeys.contains(key);

  Future<void> _postSub(
    String key,
    String path,
    Map<String, dynamic> body,
    bool nextSub,
    String label,
    ValueChanged<bool> onApply,
  ) async {
    final app = AveraAppScope.of(context);
    if (!_isAdmin || !app.isLoggedIn || _busyKey.isNotEmpty) return;
    final e = _epoch, scope = _scopeKey(app);
    setState(() => _busyKey = key);
    try {
      final res = await app.api.postJson(path, body: body);
      if (!_reqAlive(e, scope)) return;
      final okSub =
          res.containsKey('subscribed') ? res['subscribed'] == true : nextSub;
      setState(() {
        onApply(okSub);
        _feedbackText = okSub ? '已追更「$label」' : '已取消追更「$label」';
        if (_busyKey == key) _busyKey = '';
      });
    } catch (err) {
      if (!_reqAlive(e, scope)) return;
      setState(() {
        _feedbackText = _safeError(err, '追更操作失败，请稍后重试。');
        if (_busyKey == key) _busyKey = '';
      });
    }
  }

  Future<void> _loadDownloadChoices() async {
    final app = AveraAppScope.of(context);
    if (!_hasDownloadPerm(app)) return;
    final e = _epoch, scope = _scopeKey(app), seq = ++_choicesSeq;
    try {
      final res = await app.api.getDownloadChoices();
      if (!_reqAlive(e, scope) || seq != _choicesSeq) return;
      setState(() => _downloadChoices = res);
    } catch (_) {}
  }

  void _openStoredLinks() {
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    if (!_canSaveToCenter(app)) return;
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => StoredLinksPage(initialChoices: _downloadChoices),
      ),
    );
  }

  Future<void> _copySniffUri(String uri) async {
    final clean = uri.trim();
    if (!_isDownloadableUri(clean)) return;
    final app = AveraAppScope.of(context);
    final e = _epoch, scope = _scopeKey(app), seq = _sniffSeq;
    if (!_reqAlive(e, scope)) return;
    try {
      await Clipboard.setData(ClipboardData(text: clean));
      if (!_reqAlive(e, scope) || seq != _sniffSeq) return;
      setState(() {
        _sniffFeedback = '已复制链接';
        _sniffFeedbackCanViewSaved = false;
      });
    } catch (_) {
      if (!_reqAlive(e, scope) || seq != _sniffSeq) return;
      setState(() {
        _sniffFeedback = '复制失败，请稍后重试。';
        _sniffFeedbackCanViewSaved = false;
      });
    }
  }

  Future<void> _saveSniffLink(_SniffItem item) async {
    final uri = item.uri.trim();
    final app = AveraAppScope.of(context);
    if (!_isDownloadableUri(uri) ||
        !_canSaveToCenter(app) ||
        _saveBusyUris.contains(uri)) {
      return;
    }
    final e = _epoch, scope = _scopeKey(app), sSeq = _sniffSeq, saveEpoch = _saveSeq;
    setState(() {
      _saveBusyUris.add(uri);
      _sniffFeedback = '';
      _sniffFeedbackCanViewSaved = false;
    });
    try {
      final candidateTitle =
          item.title.isNotEmpty && item.title != '未命名资源'
              ? item.title
              : (_sniffTitle.isNotEmpty ? _sniffTitle : item.label);
      final res = await app.api.saveDownloadLink(
        selectedUri: uri,
        title: candidateTitle,
        origin: 'discovery',
      );
      if (!_reqAlive(e, scope) || sSeq != _sniffSeq || saveEpoch != _saveSeq) {
        return;
      }
      setState(() {
        _saveBusyUris.remove(uri);
        _saveDoneUris.add(uri);
        _sniffFeedback = res.created ? '链接已保存，尚未下载' : '该链接已在下载中心已存链接中';
        _sniffFeedbackCanViewSaved = true;
      });
    } catch (_) {
      if (!_reqAlive(e, scope) || sSeq != _sniffSeq || saveEpoch != _saveSeq) {
        return;
      }
      setState(() {
        _saveBusyUris.remove(uri);
        _sniffFeedback = '保存链接失败，请稍后重试。';
        _sniffFeedbackCanViewSaved = false;
      });
    }
  }

  Future<void> _runSniff(
    String title,
    String path,
    Map<String, dynamic> body,
  ) async {
    final app = AveraAppScope.of(context);
    if (!_isAdmin || !app.isLoggedIn) return;
    final e = _epoch, t = _tabEpoch, scope = _scopeKey(app), seq = ++_sniffSeq;
    _saveSeq++;
    setState(() {
      _sniffOpen = true;
      _sniffTitle = title;
      _sniffLoading = true;
      _sniffError = '';
      _sniffNote = '';
      _sniffFeedback = '';
      _sniffFeedbackCanViewSaved = false;
      _sniffItems = const [];
      _clueBusyUris.clear();
      _clueDoneUris.clear();
      _saveBusyUris.clear();
      _saveDoneUris.clear();
    });
    if (_hasDownloadPerm(app) && _downloadChoices == null) {
      unawaited(_loadDownloadChoices());
    }
    try {
      final res = await app.api.postJson(
        path,
        body: body,
        timeout: const Duration(seconds: 45),
      );
      if (!_reqAlive(e, scope) || t != _tabEpoch || seq != _sniffSeq) return;
      setState(() {
        _sniffItems = _parseSniff(res);
        _sniffNote = _cleanText(res['note'] ?? res['message']);
        _sniffLoading = false;
      });
    } catch (err) {
      if (!_reqAlive(e, scope) || t != _tabEpoch || seq != _sniffSeq) return;
      setState(() {
        _sniffError = _safeError(err, '嗅探请求失败，请稍后重试。');
        _sniffLoading = false;
      });
    }
  }

  Future<void> _keepClue(_SniffItem item) async {
    final app = AveraAppScope.of(context);
    if (!_isAdmin ||
        !app.isLoggedIn ||
        item.uri.isEmpty ||
        _clueBusyUris.contains(item.uri) ||
        _clueDoneUris.contains(item.uri)) {
      return;
    }
    final e = _epoch, scope = _scopeKey(app), seq = _sniffSeq;
    setState(() => _clueBusyUris.add(item.uri));
    try {
      final res = await app.api.postJson(
        '/api/v1/pool/clues',
        body: {'title': item.title, 'uri': item.uri},
      );
      if (!_reqAlive(e, scope) || seq != _sniffSeq) return;
      final msg = _cleanText(res['message']);
      setState(() {
        _clueBusyUris.remove(item.uri);
        _clueDoneUris.add(item.uri);
        _feedbackText = msg.isNotEmpty ? msg : '已保留线索';
      });
    } catch (err) {
      if (!_reqAlive(e, scope) || seq != _sniffSeq) return;
      setState(() {
        _clueBusyUris.remove(item.uri);
        _feedbackText = _safeError(err, '保留线索失败，请稍后重试。');
      });
    }
  }

  String _subtitleText() =>
      _activeTab == 'library'
          ? (_libLoaded
              ? (_libQuery.isNotEmpty ? '匹配 $_libTotal 位' : '片库 $_libTotal 位')
              : '片库创作者与作品')
          : (_discLoaded ? '未收录 $_discTotal 位' : '发现未收录创作者');

  String _libSubline(_LibCreator item) {
    if (_libQuery.isNotEmpty) {
      final q = _libQuery.toLowerCase();
      if (!item.name.toLowerCase().contains(q)) {
        for (final a in [...item.aliases, ...item.handles]) {
          if (a.toLowerCase().contains(q)) return '别名：$a';
        }
      }
    }
    if (item.platform.isNotEmpty) return item.platform;
    if (item.styleTags.isNotEmpty) return item.styleTags.take(2).join(' · ');
    return '';
  }

  String _discSubline(_DiscoverCreator item) {
    if (item.platform.isNotEmpty && item.handles.isNotEmpty) {
      return '${item.platform} · ${item.handles.first}';
    }
    if (item.platform.isNotEmpty) return item.platform;
    if (item.handles.isNotEmpty) return item.handles.first;
    if (item.styleTags.isNotEmpty) return item.styleTags.take(2).join(' · ');
    return '';
  }

  Widget _pillBtn(
    String label,
    AveraPalette pal, {
    bool active = false,
    bool busy = false,
    required VoidCallback onTap,
  }) => Opacity(
    opacity: busy ? 0.5 : 1.0,
    child: GestureDetector(
      onTap: busy ? null : onTap,
      behavior: HitTestBehavior.opaque,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: active ? pal.accent.withValues(alpha: 0.20) : pal.cardHi,
          borderRadius: BorderRadius.circular(AveraTokens.rPill),
          border: Border.all(
            color:
                active ? pal.ink.withValues(alpha: 0.48) : AveraTokens.stroke,
            width: 0.75,
          ),
        ),
        child: Text(
          label,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            fontSize: 11.5,
            color: active ? pal.ink : AveraTokens.textPrimary,
          ),
        ),
      ),
    ),
  );

  Widget _metaChip(
    String label,
    AveraPalette pal, {
    Color? fillColor,
    Color? borderColor,
    Color? textColor,
    double maxWidth = 180,
  }) => ConstrainedBox(
    constraints: BoxConstraints(maxWidth: maxWidth),
    child: Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: fillColor ?? pal.cardHi,
        borderRadius: BorderRadius.circular(AveraTokens.rPill),
        border: Border.all(
          color: borderColor ?? AveraTokens.stroke,
          width: 0.6,
        ),
      ),
      child: Text(
        label,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(fontSize: 11, color: textColor ?? AveraTokens.textDim),
      ),
    ),
  );

  Widget _more(String tab, bool busy) => TextButton(
    onPressed: busy ? null : () => _loadTab(tab, append: true),
    child: Text(busy ? '加载中…' : '加载更多'),
  );

  Widget _cardShell(
    AveraPalette pal, {
    required _CreatorCollageStage stage,
    required VoidCallback onToggle,
    required String toggleLabel,
    required bool subbed,
    required bool subBusy,
    VoidCallback? onSniff,
    VoidCallback? onSwipeShorts,
    required VoidCallback onSub,
    Widget? expandedBody,
  }) => Container(
    decoration: BoxDecoration(
      color: pal.card,
      borderRadius: BorderRadius.circular(AveraTokens.rCard),
      border: Border.all(color: AveraTokens.stroke, width: 0.75),
    ),
    clipBehavior: Clip.antiAlias,
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        GestureDetector(onTap: onToggle, child: stage),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          child: Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 8,
            runSpacing: 8,
            children: [
              GestureDetector(
                onTap: onToggle,
                behavior: HitTestBehavior.opaque,
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 2),
                  child: Text(
                    toggleLabel,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontSize: 12, color: pal.ink),
                  ),
                ),
              ),
              if (onSwipeShorts != null)
                _pillBtn('刷短片', pal, active: true, onTap: onSwipeShorts),
              if (_isAdmin && onSniff != null)
                _pillBtn('嗅探', pal, onTap: onSniff),
              if (_isAdmin)
                _pillBtn(
                  subbed ? '已追更' : '追更',
                  pal,
                  active: subbed,
                  busy: subBusy,
                  onTap: onSub,
                ),
            ],
          ),
        ),
        if (expandedBody != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
            child: expandedBody,
          ),
      ],
    ),
  );

  Widget? _buildProfileBlock(
    AveraPalette pal, {
    required bool inLibrary,
    required int itemCount,
    required String profileLabel,
    required String displayName,
    required String canonicalName,
    required String platform,
    required String kind,
    required List<String> aliases,
    required List<String> handles,
    required List<String> styleTags,
    required List<String> signatureWorks,
    required String bio,
    required String searchTerm,
  }) {
    final hasCanonical =
        canonicalName.isNotEmpty && canonicalName != displayName;
    final hasDetails =
        hasCanonical ||
        platform.isNotEmpty ||
        kind.isNotEmpty ||
        aliases.isNotEmpty ||
        handles.isNotEmpty ||
        styleTags.isNotEmpty ||
        signatureWorks.isNotEmpty ||
        bio.isNotEmpty;
    if (inLibrary &&
        !hasDetails &&
        profileLabel.isEmpty &&
        searchTerm.isEmpty) {
      return null;
    }
    final statusText =
        inLibrary ? (itemCount > 0 ? '片库 $itemCount 部' : '片库已收录') : '未收录';
    final platformKindParts = <String>[
      if (platform.isNotEmpty) '平台：$platform',
      if (kind.isNotEmpty) '分类：$kind',
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Wrap(
          spacing: 6,
          runSpacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            _metaChip(
              statusText,
              pal,
              fillColor:
                  inLibrary
                      ? pal.accent.withValues(alpha: 0.16)
                      : AveraTokens.gold.withValues(alpha: 0.14),
              borderColor:
                  inLibrary
                      ? pal.ink.withValues(alpha: 0.40)
                      : AveraTokens.gold.withValues(alpha: 0.45),
              textColor: inLibrary ? pal.ink : AveraTokens.gold,
            ),
            if (profileLabel.isNotEmpty)
              _metaChip(profileLabel, pal, maxWidth: 180),
            if (searchTerm.isNotEmpty)
              _pillBtn('复制搜词', pal, onTap: () => _copySearchTerm(searchTerm)),
          ],
        ),
        if (styleTags.isNotEmpty) ...[
          const SizedBox(height: 8),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (final tag in styleTags.take(10))
                _metaChip(tag, pal, maxWidth: 160),
            ],
          ),
        ],
        if (bio.isNotEmpty) ...[
          const SizedBox(height: 8),
          Text(
            bio,
            style: const TextStyle(
              fontSize: 12,
              color: AveraTokens.textDim,
              height: 1.45,
            ),
          ),
        ],
        if (signatureWorks.isNotEmpty) ...[
          const SizedBox(height: 8),
          const Text(
            '代表作 · 资料参考',
            style: TextStyle(
              fontSize: 11,
              fontWeight: FontWeight.w500,
              color: AveraTokens.textFaint,
            ),
          ),
          const SizedBox(height: 5),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (final work in signatureWorks.take(8))
                _metaChip(
                  work,
                  pal,
                  textColor: AveraTokens.textPrimary,
                  maxWidth: 240,
                ),
            ],
          ),
        ],
        if (hasCanonical ||
            platformKindParts.isNotEmpty ||
            aliases.isNotEmpty ||
            handles.isNotEmpty) ...[
          const SizedBox(height: 8),
          if (hasCanonical)
            Text(
              '规范名：$canonicalName',
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          if (platformKindParts.isNotEmpty)
            Text(
              platformKindParts.join(' · '),
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          if (aliases.isNotEmpty)
            Text(
              '别名：${aliases.join(' / ')}',
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
          if (handles.isNotEmpty)
            Text(
              '账号：${handles.join(' · ')}',
              style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
            ),
        ],
        if (!inLibrary && !hasDetails) ...[
          const SizedBox(height: 8),
          const Text(
            '暂无更多公开资料',
            style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
          ),
        ],
      ],
    );
  }

  String _worksCountLabel() {
    if (_worksLoading && _worksList.isEmpty) return '';
    if (_worksError.isNotEmpty && _worksList.isEmpty) return '';
    if (!_worksLoaded && _worksList.isEmpty) return '';
    if (_worksHasTotal) {
      if (_worksHasMore || _worksTotal > _worksList.length) {
        return '已显示 ${_worksList.length} / $_worksTotal 部';
      }
      return _worksTotal > 0 ? '共 $_worksTotal 部' : '';
    }
    return _worksList.isNotEmpty ? '已显示 ${_worksList.length} 部' : '';
  }

  String _workDateLabel(_CreatorWork w) {
    final latest = _formatWorkDate(w.latestSourceAt);
    final first = _formatWorkDate(w.firstSourceAt);
    final rel = _formatWorkDate(w.releaseDate);
    if (_worksOrder == 'latest_source') {
      if (latest.isNotEmpty) return '新增 $latest';
      if (first.isNotEmpty) return '首次 $first';
      return '';
    }
    if (_worksOrder == 'release') return rel.isNotEmpty ? '发行 $rel' : '';
    if (rel.isNotEmpty) return '发行 $rel';
    if (latest.isNotEmpty) return '新增 $latest';
    if (first.isNotEmpty) return '首次 $first';
    return '';
  }

  Widget _buildWorkRow(AveraPalette pal, _CreatorWork w) {
    final hint = w.hasExplicitCover ? null : w.coverHint;
    final primaryTitle =
        hint != null && hint.title.isNotEmpty ? hint.title : w.title;
    final primaryNorm = primaryTitle.trim().toLowerCase();
    final groupText =
        hint != null &&
                hint.group.isNotEmpty &&
                hint.group.trim().toLowerCase() != primaryNorm
            ? hint.group
            : '';
    final detailText =
        hint != null &&
                hint.detail.isNotEmpty &&
                hint.detail.trim().toLowerCase() != primaryNorm &&
                hint.detail.trim().toLowerCase() !=
                    groupText.trim().toLowerCase()
            ? hint.detail.split(' · ').where((bit) =>
                bit != w.releaseDate && bit != w.sourceSummary).join(' · ')
            : '';
    final isCloud = hint?.cloud == true;
    final showCloudOnly =
        hint != null && isCloud && groupText.isEmpty && detailText.isEmpty;
    final showHintMeta =
        hint != null &&
        (groupText.isNotEmpty || detailText.isNotEmpty || showCloudOnly);
    final showNumber =
        hint == null && _shouldShowNumber(w.number, primaryTitle);
    final dateLabel = _workDateLabel(w);
    final summaryText =
        w.sourceSummary.isNotEmpty &&
                w.sourceSummary.trim().toLowerCase() !=
                    detailText.trim().toLowerCase()
            ? w.sourceSummary
            : '';
    final factLine = <String>[
      if (summaryText.isNotEmpty) summaryText,
      if (dateLabel.isNotEmpty) dateLabel,
    ].join(' · ');
    final accentBarColor =
        hint != null ? (hint.variant.isEven ? pal.accent : pal.accent2) : null;

    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: GestureDetector(
        onTap: () => _openWork(w),
        behavior: HitTestBehavior.opaque,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
          decoration: BoxDecoration(
            color: pal.cardHi,
            borderRadius: BorderRadius.circular(AveraTokens.rImg),
            border: Border.all(color: AveraTokens.stroke, width: 0.5),
          ),
          child: Row(
            children: [
              if (accentBarColor != null) ...[
                Container(
                  width: 3,
                  height: (showHintMeta || factLine.isNotEmpty) ? 30 : 18,
                  decoration: BoxDecoration(
                    color: accentBarColor,
                    borderRadius: BorderRadius.circular(2),
                  ),
                ),
                const SizedBox(width: 8),
              ],
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      primaryTitle,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w500,
                        color: AveraTokens.textPrimary,
                      ),
                    ),
                    if (showHintMeta) ...[
                      const SizedBox(height: 2),
                      LayoutBuilder(
                        builder: (_, box) {
                          final hasGroup = groupText.isNotEmpty;
                          final hasDetail = detailText.isNotEmpty;
                          final iconReserve = isCloud ? 16.0 : 0.0;
                          final sepReserve = hasGroup && hasDetail ? 24.0 : 0.0;
                          final avail =
                              (box.maxWidth - iconReserve - sepReserve).clamp(
                                0.0,
                                double.infinity,
                              );
                          final detailMax =
                              hasGroup
                                  ? (avail * 0.45).clamp(0.0, 120.0)
                                  : avail;
                          return Row(
                            children: [
                              if (isCloud) ...[
                                const Icon(
                                  Icons.cloud_outlined,
                                  size: 11.5,
                                  color: AveraTokens.textDim,
                                ),
                                const SizedBox(width: 4),
                              ],
                              if (hasGroup)
                                Flexible(
                                  child: Text(
                                    groupText,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontSize: 11,
                                      color: pal.ink,
                                    ),
                                  ),
                                ),
                              if (hasGroup && hasDetail)
                                const Text(
                                  ' · ',
                                  style: TextStyle(
                                    fontSize: 11,
                                    color: AveraTokens.textFaint,
                                  ),
                                ),
                              if (hasDetail)
                                hasGroup
                                    ? ConstrainedBox(
                                      constraints: BoxConstraints(
                                        maxWidth: detailMax,
                                      ),
                                      child: Text(
                                        detailText,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(
                                          fontSize: 10.5,
                                          color: AveraTokens.textFaint,
                                          fontFeatures: [
                                            FontFeature.tabularFigures(),
                                          ],
                                        ),
                                      ),
                                    )
                                    : Flexible(
                                      child: Text(
                                        detailText,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(
                                          fontSize: 10.5,
                                          color: AveraTokens.textFaint,
                                          fontFeatures: [
                                            FontFeature.tabularFigures(),
                                          ],
                                        ),
                                      ),
                                    ),
                              if (showCloudOnly)
                                const Flexible(
                                  child: Text(
                                    '网盘',
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontSize: 10.5,
                                      color: AveraTokens.textFaint,
                                    ),
                                  ),
                                ),
                            ],
                          );
                        },
                      ),
                    ] else if (showNumber) ...[
                      const SizedBox(height: 1),
                      Text(
                        w.number,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 10.5,
                          color: AveraTokens.textFaint,
                        ),
                      ),
                    ],
                    if (factLine.isNotEmpty) ...[
                      const SizedBox(height: 2),
                      Text(
                        factLine,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 10.5,
                          color: AveraTokens.textFaint,
                          fontFeatures: [FontFeature.tabularFigures()],
                        ),
                      ),
                    ],
                  ],
                ),
              ),
              const SizedBox(width: 6),
              const Text(
                '›',
                style: TextStyle(fontSize: 16, color: AveraTokens.textDim),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildLibCard(AveraPalette pal, Color danger, _LibCreator item) {
    final expanded = _expandedLibId == item.id, subbed = _isLibSub(item.id);
    final active =
        expanded &&
                _expandedLibDetail != null &&
                _expandedLibDetail!.id == item.id
            ? _expandedLibDetail!
            : item;
    final visibleCount =
        expanded && _worksHasTotal ? _worksTotal : active.itemCount;
    final worksCountLabel = expanded ? _worksCountLabel() : '';
    final remainingWorks =
        _worksHasTotal && _worksTotal > _worksList.length
            ? _worksTotal - _worksList.length
            : 0;
    final profileBlock =
        !expanded
            ? null
            : _buildProfileBlock(
              pal,
              inLibrary: true,
              itemCount: visibleCount,
              profileLabel: active.profileLabel,
              displayName: active.name,
              canonicalName: active.name,
              platform: active.platform,
              kind: active.creatorKind,
              aliases: active.aliases,
              handles: active.handles,
              styleTags: active.styleTags,
              signatureWorks: active.signatureWorks,
              bio: active.bio,
              searchTerm: active.searchTerm,
            );
    return _cardShell(
      pal,
      stage: _CreatorCollageStage(
        urls: active.previews,
        title: active.name,
        subline: _libSubline(active),
        badge: '$visibleCount 部',
        subBadge: subbed ? '追更中' : active.profileLabel,
        subBadgeAccent: subbed,
        fallbackTags: active.styleTags,
        fallbackBio: active.bio,
      ),
      onToggle: () => _toggleLibExpand(item),
      toggleLabel: expanded ? '收起作品 ▴' : '查看作品 ▾',
      onSwipeShorts:
          visibleCount > 0
              ? () {
                Navigator.of(context).push(
                  MaterialPageRoute(
                    builder: (_) => ShortsPage(
                      initialMode: 'cn_clips',
                      initialCreatorId: item.id,
                      initialCreatorName: item.name,
                      onClose: () => Navigator.of(context).pop(),
                    ),
                  ),
                );
              }
              : null,
      subbed: subbed,
      onSniff:
          const {
                'western_star',
                'western_performer',
                'comic_creator',
                '3d_artist',
                'fc2_seller',
                'cn_studio',
              }.contains(item.creatorKind)
              ? () => _runSniff(
                item.name,
                '/api/v1/creators/${item.id}/sniff',
                const {'limit': 20},
              )
              : null,
      subBusy: _busyKey == 'ls-${item.id}',
      onSub: () {
        final next = !subbed;
        _postSub(
          'ls-${item.id}',
          '/api/v1/creators/${item.id}/subscribe',
          {'subscribed': next},
          next,
          item.name,
          (ok) {
            if (ok) {
              _subscribedIds.add(item.id);
            } else {
              _subscribedIds.remove(item.id);
            }
          },
        );
      },
      expandedBody:
          !expanded
              ? null
              : Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Divider(
                    color: AveraTokens.stroke,
                    height: 12,
                    thickness: 0.5,
                  ),
                  if (profileBlock != null) ...[
                    profileBlock,
                    const SizedBox(height: 10),
                  ],
                  LayoutBuilder(
                    builder:
                        (_, box) => SizedBox(
                          width: double.infinity,
                          child: Wrap(
                            spacing: 8,
                            runSpacing: 4,
                            alignment: WrapAlignment.spaceBetween,
                            crossAxisAlignment: WrapCrossAlignment.center,
                            children: [
                              ConstrainedBox(
                                constraints: BoxConstraints(
                                  maxWidth: box.maxWidth,
                                ),
                                child: Text(
                                  '${active.name} · 片库作品',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 12,
                                    fontWeight: FontWeight.w500,
                                    color: AveraTokens.textDim,
                                  ),
                                ),
                              ),
                              if (worksCountLabel.isNotEmpty)
                                ConstrainedBox(
                                  constraints: BoxConstraints(
                                    maxWidth: box.maxWidth,
                                  ),
                                  child: Text(
                                    worksCountLabel,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(
                                      fontSize: 11,
                                      color: AveraTokens.textFaint,
                                      fontFeatures: [
                                        FontFeature.tabularFigures(),
                                      ],
                                    ),
                                  ),
                                ),
                            ],
                          ),
                        ),
                  ),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      for (final opt in const [
                        ('default', '默认'),
                        ('latest_source', '新到片源'),
                        ('release', '发行时间'),
                      ])
                        _pillBtn(
                          opt.$2,
                          pal,
                          active: _worksOrder == opt.$1,
                          onTap: () {
                            if (_worksOrder == opt.$1 && _worksError.isEmpty) {
                              return;
                            }
                            _loadWorks(active, order: opt.$1);
                          },
                        ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  if (_worksLoading && _worksList.isEmpty)
                    const Text(
                      '正在加载作品…',
                      style: TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textFaint,
                      ),
                    )
                  else if (_worksError.isNotEmpty && _worksList.isEmpty)
                    Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        Text(
                          _worksError,
                          style: TextStyle(fontSize: 12, color: danger),
                        ),
                        _pillBtn(
                          '重试',
                          pal,
                          onTap: () => _loadWorks(active),
                        ),
                      ],
                    )
                  else if (_worksList.isEmpty)
                    const Text(
                      '名下暂无可见作品',
                      style: TextStyle(
                        fontSize: 12,
                        color: AveraTokens.textFaint,
                      ),
                    )
                  else ...[
                    for (final w in _worksList) _buildWorkRow(pal, w),
                    if (_worksMoreError.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(top: 4),
                        child: Wrap(
                          spacing: 8,
                          runSpacing: 6,
                          crossAxisAlignment: WrapCrossAlignment.center,
                          children: [
                            Text(
                              _worksMoreError,
                              style: TextStyle(fontSize: 12, color: danger),
                            ),
                            _pillBtn(
                              '重试',
                              pal,
                              busy: _worksLoadingMore,
                              onTap: () => _loadWorks(active, append: true),
                            ),
                          ],
                        ),
                      )
                    else if (_worksHasMore)
                      Padding(
                        padding: const EdgeInsets.only(top: 4),
                        child: Center(
                          child: _pillBtn(
                            _worksLoadingMore
                                ? '加载中…'
                                : (remainingWorks > 0
                                    ? '加载更多（剩余 $remainingWorks 部）'
                                    : '加载更多'),
                            pal,
                            busy: _worksLoadingMore,
                            onTap: () => _loadWorks(active, append: true),
                          ),
                        ),
                      ),
                  ],
                ],
              ),
    );
  }

  Widget _buildDiscCard(AveraPalette pal, _DiscoverCreator item) {
    final expanded = _expandedDiscKey == item.key,
        subbed = _isDiscSub(item.key);
    final profileBlock =
        !expanded
            ? null
            : _buildProfileBlock(
              pal,
              inLibrary: false,
              itemCount: 0,
              profileLabel: item.profileLabel,
              displayName: item.displayName,
              canonicalName: item.canonicalName,
              platform: item.platform,
              kind: item.kind,
              aliases: item.aliases,
              handles: item.handles,
              styleTags: item.styleTags,
              signatureWorks: item.signatureWorks,
              bio: item.bio,
              searchTerm: item.searchTerm,
            );
    return _cardShell(
      pal,
      stage: _CreatorCollageStage(
        urls: item.previews,
        title: item.displayName,
        subline: _discSubline(item),
        badge: item.profileLabel,
        subBadge: subbed ? '追更中' : '未收录',
        subBadgeAccent: subbed,
        fallbackTags: item.styleTags,
        fallbackBio: item.bio,
      ),
      onToggle:
          () => setState(() => _expandedDiscKey = expanded ? '' : item.key),
      toggleLabel: expanded ? '收起资料 ▴' : '查看资料 ▾',
      subbed: subbed,
      onSniff:
          item.kind == 'cn_studio'
              ? () => _runSniff(
                item.displayName,
                '/api/v1/creators/discover/sniff',
                {'name': item.canonicalName, 'limit': 20},
              )
              : null,
      subBusy: _busyKey == 'ds-${item.key}',
      onSub: () {
        final next = !subbed;
        _postSub(
          'ds-${item.key}',
          '/api/v1/creators/discover/subscribe',
          {
            'canonical_name': item.canonicalName,
            'display_name': item.displayName,
            'kind': item.kind,
            'platform': item.platform,
            'subscribed': next,
          },
          next,
          item.displayName,
          (ok) {
            if (ok) {
              _subscribedDiscKeys.add(item.key);
            } else {
              _subscribedDiscKeys.remove(item.key);
            }
          },
        );
      },
      expandedBody:
          profileBlock == null
              ? null
              : Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Divider(
                    color: AveraTokens.stroke,
                    height: 12,
                    thickness: 0.5,
                  ),
                  profileBlock,
                ],
              ),
    );
  }

  Widget _buildSniffOverlay(
    AveraPalette pal,
    Color danger,
    AveraAppState app,
  ) {
    final canSaveCenter = _canSaveToCenter(app);
    return Positioned.fill(
      child: ColoredBox(
        color: AveraTokens.bgRoot.withValues(alpha: 0.78),
        child: Center(
          child: Padding(
            padding: const EdgeInsets.symmetric(
              horizontal: AveraTokens.pagePad,
            ),
            child: Container(
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(
                color: pal.card,
                borderRadius: BorderRadius.circular(AveraTokens.rCard),
                border: Border.all(color: AveraTokens.stroke, width: 0.75),
              ),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          '资源嗅探 · $_sniffTitle',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w700,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      _pillBtn('关闭', pal, onTap: _closeSniff),
                    ],
                  ),
                  if (_sniffFeedback.isNotEmpty) ...[
                    const SizedBox(height: 8),
                    Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 7,
                      ),
                      decoration: BoxDecoration(
                        color: pal.soft,
                        borderRadius: BorderRadius.circular(AveraTokens.rImg),
                        border: Border.all(
                          color: pal.ink.withValues(alpha: 0.28),
                          width: 0.6,
                        ),
                      ),
                      child: Row(
                        children: [
                          Expanded(
                            child: Wrap(
                              spacing: 8,
                              runSpacing: 4,
                              crossAxisAlignment: WrapCrossAlignment.center,
                              children: [
                                Text(
                                  _sniffFeedback,
                                  style: TextStyle(
                                    fontSize: 12,
                                    color: pal.ink,
                                  ),
                                ),
                                if (_sniffFeedbackCanViewSaved && canSaveCenter)
                                  GestureDetector(
                                    onTap: _openStoredLinks,
                                    behavior: HitTestBehavior.opaque,
                                    child: Text(
                                      '去查看',
                                      style: TextStyle(
                                        fontSize: 12,
                                        fontWeight: FontWeight.w700,
                                        color: pal.accent,
                                      ),
                                    ),
                                  ),
                              ],
                            ),
                          ),
                          const SizedBox(width: 6),
                          GestureDetector(
                            onTap:
                                () => setState(() {
                                  _sniffFeedback = '';
                                  _sniffFeedbackCanViewSaved = false;
                                }),
                            behavior: HitTestBehavior.opaque,
                            child: const Padding(
                              padding: EdgeInsets.all(2),
                              child: Text(
                                '✕',
                                style: TextStyle(
                                  fontSize: 12,
                                  color: AveraTokens.textFaint,
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],
                  const SizedBox(height: 10),
                  if (_sniffLoading)
                    const Padding(
                      padding: EdgeInsets.symmetric(vertical: 18),
                      child: Center(
                        child: Text(
                          '正在跨源嗅探资源…',
                          style: TextStyle(
                            fontSize: 12.5,
                            color: AveraTokens.textDim,
                          ),
                        ),
                      ),
                    )
                  else if (_sniffError.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 8),
                      child: Text(
                        _sniffError,
                        style: TextStyle(fontSize: 12.5, color: danger),
                      ),
                    )
                  else if (_sniffItems.isEmpty)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 14),
                      child: Text(
                        _sniffNote.isNotEmpty ? _sniffNote : '暂未嗅探到可用资源线索',
                        style: const TextStyle(
                          fontSize: 12.5,
                          color: AveraTokens.textDim,
                        ),
                      ),
                    )
                  else
                    ConstrainedBox(
                      constraints: const BoxConstraints(maxHeight: 360),
                      child: ListView.separated(
                        shrinkWrap: true,
                        itemCount: _sniffItems.length,
                        separatorBuilder: (_, __) => const SizedBox(height: 8),
                        itemBuilder: (_, idx) {
                          final si = _sniffItems[idx],
                              done = _clueDoneUris.contains(si.uri),
                              busy = _clueBusyUris.contains(si.uri),
                              canLink = _isDownloadableUri(si.uri),
                              saveBusy = _saveBusyUris.contains(si.uri),
                              saveDone = _saveDoneUris.contains(si.uri);
                          return Container(
                            padding: const EdgeInsets.all(10),
                            decoration: BoxDecoration(
                              color: pal.cardHi,
                              borderRadius: BorderRadius.circular(
                                AveraTokens.rImg,
                              ),
                              border: Border.all(
                                color: AveraTokens.stroke,
                                width: 0.5,
                              ),
                            ),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  si.title,
                                  maxLines: 2,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 12.5,
                                    color: AveraTokens.textPrimary,
                                  ),
                                ),
                                const SizedBox(height: 3),
                                Text(
                                  '${si.source.isNotEmpty ? si.source : '公开源'}${si.sizeText.isNotEmpty ? ' · ${si.sizeText}' : ''}',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 11,
                                    color: AveraTokens.textFaint,
                                  ),
                                ),
                                if (si.uri.isNotEmpty) ...[
                                  const SizedBox(height: 8),
                                  Wrap(
                                    spacing: 6,
                                    runSpacing: 6,
                                    children: [
                                      if (canLink && canSaveCenter)
                                        _pillBtn(
                                          saveBusy
                                              ? '保存中…'
                                              : (saveDone
                                                  ? '已存到下载中心'
                                                  : '保存链接到下载中心'),
                                          pal,
                                          active: true,
                                          busy: saveBusy,
                                          onTap: () => _saveSniffLink(si),
                                        ),
                                      if (canLink)
                                        _pillBtn(
                                          '复制',
                                          pal,
                                          onTap: () => _copySniffUri(si.uri),
                                        ),
                                      _pillBtn(
                                        done
                                            ? '已留存'
                                            : (busy ? '保存中…' : '留存线索'),
                                        pal,
                                        active: !done && !(canLink && canSaveCenter),
                                        busy: busy,
                                        onTap: () => _keepClue(si),
                                      ),
                                    ],
                                  ),
                                ],
                              ],
                            ),
                          );
                        },
                      ),
                    ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _tabPill(String label, String tab, AveraPalette pal) {
    final active = _activeTab == tab;
    return GestureDetector(
      onTap: () => _switchTab(tab),
      behavior: HitTestBehavior.opaque,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 7),
        decoration: BoxDecoration(
          color: active ? pal.accent.withValues(alpha: 0.22) : pal.card,
          borderRadius: BorderRadius.circular(AveraTokens.rPill),
          border: Border.all(
            color:
                active ? pal.ink.withValues(alpha: 0.48) : AveraTokens.stroke,
            width: 0.75,
          ),
        ),
        child: Text(
          label,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            fontSize: 13,
            fontWeight: active ? FontWeight.w700 : FontWeight.w500,
            color: active ? pal.ink : AveraTokens.textDim,
          ),
        ),
      ),
    );
  }

  Widget _buildLibControls(AveraPalette pal) => Padding(
    padding: const EdgeInsets.fromLTRB(
      AveraTokens.pagePad,
      0,
      AveraTokens.pagePad,
      8,
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 2),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(AveraTokens.rImg),
            border: Border.all(color: AveraTokens.stroke, width: 0.75),
          ),
          child: Row(
            children: [
              const Icon(
                Icons.search_rounded,
                size: 16,
                color: AveraTokens.textFaint,
              ),
              const SizedBox(width: 6),
              Expanded(
                child: TextField(
                  controller: _libSearchCtrl,
                  textInputAction: TextInputAction.search,
                  style: const TextStyle(
                    fontSize: 12.5,
                    color: AveraTokens.textPrimary,
                  ),
                  decoration: const InputDecoration(
                    isDense: true,
                    border: InputBorder.none,
                    hintText: '搜创作者名称或别名',
                    hintStyle: TextStyle(
                      fontSize: 12,
                      color: AveraTokens.textFaint,
                    ),
                  ),
                  onChanged: _onLibSearchChanged,
                  onSubmitted: (v) => _applyLibFilter(query: v.trim()),
                ),
              ),
              if (_libSearchCtrl.text.isNotEmpty || _libQuery.isNotEmpty)
                GestureDetector(
                  onTap: () {
                    _libSearchCtrl.clear();
                    _applyLibFilter(query: '');
                  },
                  behavior: HitTestBehavior.opaque,
                  child: const Padding(
                    padding: EdgeInsets.all(4),
                    child: Icon(
                      Icons.close_rounded,
                      size: 16,
                      color: AveraTokens.textFaint,
                    ),
                  ),
                ),
            ],
          ),
        ),
        const SizedBox(height: 6),
        Wrap(
          spacing: 6,
          runSpacing: 6,
          children: [
            _pillBtn(
              '按作品数',
              pal,
              active: _libSort == 'count_desc',
              onTap: () => _applyLibFilter(sort: 'count_desc'),
            ),
            _pillBtn(
              '新增片源',
              pal,
              active: _libSort == 'latest_source',
              onTap: () => _applyLibFilter(sort: 'latest_source'),
            ),
          ],
        ),
      ],
    ),
  );

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context),
        pal = AveraThemeScope.of(context).palette,
        danger = Theme.of(context).colorScheme.error;
    Widget body;
    if (!app.isLoggedIn) {
      body = const AveraEmptyState(
        icon: Icons.lock_outline_rounded,
        title: '请先登录账号',
        subtitle: '登录或切换有效账号后将自动读取创作者列表。',
      );
    } else if (_activeTab == 'library') {
      if (_libLoading && _libItems.isEmpty) {
        body = const Center(
          child: Text(
            '正在加载片库创作者…',
            style: TextStyle(fontSize: 13, color: AveraTokens.textDim),
          ),
        );
      } else if (_libError.isNotEmpty && _libItems.isEmpty) {
        body = AveraEmptyState(
          icon: Icons.cloud_off_rounded,
          title: '加载失败',
          subtitle: _libError,
          actionLabel: '重试',
          onAction: () => _loadTab('library'),
        );
      } else if (_libItems.isEmpty) {
        body =
            _libQuery.isNotEmpty
                ? AveraEmptyState(
                  icon: Icons.person_search_rounded,
                  title: '未找到匹配的片库创作者',
                  subtitle: '可换个名称或别名再试，或清空搜索查看全部已收录创作者。',
                  actionLabel: '清空搜索',
                  onAction: () {
                    _libSearchCtrl.clear();
                    _applyLibFilter(query: '');
                  },
                )
                : const AveraEmptyState(
                  icon: Icons.person_search_rounded,
                  title: '片库暂无创作者',
                  subtitle: '可切换至「站外热榜」浏览更多创作者资料。',
                );
      } else {
        body = ListView.separated(
          controller: _libScrollCtrl,
          padding: const EdgeInsets.fromLTRB(
            AveraTokens.pagePad,
            2,
            AveraTokens.pagePad,
            AveraTokens.bottomSafe,
          ),
          itemCount: _libItems.length + (_libOffset < _libTotal ? 1 : 0),
          separatorBuilder: (_, __) => const SizedBox(height: 12),
          itemBuilder:
              (_, idx) =>
                  idx == _libItems.length
                      ? _more('library', _libLoading)
                      : _buildLibCard(pal, danger, _libItems[idx]),
        );
      }
    } else if (_activeTab == 'feed') {
      final app = AveraAppScope.of(context);
      body = Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 0, AveraTokens.pagePad, 8),
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: [
                  for (final sc in const [('all', '全部'), ('unassigned', '待归属'), ('assigned', '已归属')])
                    Padding(
                      padding: const EdgeInsets.only(right: 6),
                      child: ChoiceChip(
                        label: Text(sc.$2, style: const TextStyle(fontSize: 11.5)),
                        selected: _feedScope == sc.$1,
                        onSelected: (_) {
                          setState(() => _feedScope = sc.$1);
                          _loadCnFeed();
                        },
                      ),
                    ),
                  const SizedBox(width: 8),
                  for (final ln in const [('all', '不限时长'), ('long', '长片'), ('short', '短片')])
                    Padding(
                      padding: const EdgeInsets.only(right: 6),
                      child: ChoiceChip(
                        label: Text(ln.$2, style: const TextStyle(fontSize: 11.5)),
                        selected: _feedLength == ln.$1,
                        onSelected: (_) {
                          setState(() => _feedLength = ln.$1);
                          _loadCnFeed();
                        },
                      ),
                    ),
                ],
              ),
            ),
          ),
          Expanded(
            child: _feedLoading && _feedItems.isEmpty
                ? const Center(child: CircularProgressIndicator())
                : _feedItems.isEmpty
                    ? const AveraEmptyState(
                        icon: Icons.video_library_outlined,
                        title: '暂无符合条件的片源',
                        subtitle: '可切换归属或时长筛选查看。',
                      )
                    : ListView.separated(
                        padding: const EdgeInsets.fromLTRB(AveraTokens.pagePad, 2, AveraTokens.pagePad, AveraTokens.bottomSafe),
                        itemCount: _feedItems.length + (_feedOffset < _feedTotal ? 1 : 0),
                        separatorBuilder: (_, __) => const SizedBox(height: 10),
                        itemBuilder: (_, idx) {
                          if (idx == _feedItems.length) {
                            return _more('feed', _feedLoading);
                          }
                          final fi = _feedItems[idx];
                          final mid = (fi['id'] as num?)?.toInt() ?? 0;
                          final ck = '${fi['canonical_key'] ?? ''}'.trim();
                          final numStr = '${fi['number'] ?? ck}'.trim();
                          final key = ck.isNotEmpty ? ck : numStr;
                          final poster = '${fi['poster'] ?? ''}';
                          final resText = '${fi['resolution'] ?? ''}';
                          final hasCreator = fi['has_creator'] == true;
                          return GestureDetector(
                            onTap: (mid <= 0 || key.isEmpty)
                                ? null
                                : () => Navigator.of(context).push(
                                      MaterialPageRoute<void>(
                                        builder: (_) => DetailPage(
                                          canonicalKey: key,
                                          previewItem: MediaItem(
                                            id: mid,
                                            canonicalKey: key,
                                            number: numStr.isNotEmpty ? numStr : key,
                                            title: '${fi['title'] ?? ''}',
                                            poster: poster,
                                          ),
                                        ),
                                      ),
                                    ),
                            child: Container(
                              padding: const EdgeInsets.all(10),
                              decoration: BoxDecoration(
                                color: pal.card,
                                borderRadius: BorderRadius.circular(12),
                                border: Border.all(color: AveraTokens.stroke, width: 0.75),
                              ),
                              child: Row(
                                children: [
                                  if (poster.isNotEmpty) ...[
                                    ClipRRect(
                                      borderRadius: BorderRadius.circular(8),
                                      child: SizedBox(
                                        width: 88,
                                        height: 56,
                                        child: Image.network(app.api.resolveUrl(poster), fit: BoxFit.cover,
                                            errorBuilder: (_, __, ___) => Container(color: pal.bgRaised)),
                                      ),
                                    ),
                                    const SizedBox(width: 10),
                                  ],
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment: CrossAxisAlignment.start,
                                      children: [
                                        Text(
                                          '${fi['title'] ?? '未命名影片'}',
                                          maxLines: 2,
                                          overflow: TextOverflow.ellipsis,
                                          style: const TextStyle(
                                            fontSize: 13,
                                            fontWeight: FontWeight.w500,
                                            color: AveraTokens.textPrimary,
                                          ),
                                        ),
                                        const SizedBox(height: 3),
                                        Text(
                                          '${resText.isNotEmpty ? '$resText · ' : ''}${hasCreator ? '已归属博主' : '待归属'}',
                                          style: TextStyle(
                                            fontSize: 11,
                                            color: hasCreator ? pal.ink : AveraTokens.textFaint,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          );
                        },
                      ),
          ),
        ],
      );
    } else {
      if (_discLoading && _discItems.isEmpty) {
        body = const Center(
          child: Text(
            '正在加载创作者资料…',
            style: TextStyle(fontSize: 13, color: AveraTokens.textDim),
          ),
        );
      } else if (_discError.isNotEmpty && _discItems.isEmpty) {
        body = AveraEmptyState(
          icon: Icons.cloud_off_rounded,
          title: '加载失败',
          subtitle: _discError,
          actionLabel: '重试',
          onAction: () => _loadTab('discover'),
        );
      } else if (_discItems.isEmpty) {
        body = const AveraEmptyState(
          icon: Icons.explore_outlined,
          title: '暂时没有新的创作者',
          subtitle: '请稍后刷新查看。',
        );
      } else {
        body = ListView.separated(
          padding: const EdgeInsets.fromLTRB(
            AveraTokens.pagePad,
            2,
            AveraTokens.pagePad,
            AveraTokens.bottomSafe,
          ),
          itemCount: _discItems.length + (_discOffset < _discTotal ? 1 : 0),
          separatorBuilder: (_, __) => const SizedBox(height: 12),
          itemBuilder:
              (_, idx) =>
                  idx == _discItems.length
                      ? _more('discover', _discLoading)
                      : _buildDiscCard(pal, _discItems[idx]),
        );
      }
    }

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: Stack(
        children: [
          Column(
            children: [
              NavHeader(title: '国产/网黄', subtitle: _subtitleText()),
              Padding(
                padding: const EdgeInsets.fromLTRB(
                  AveraTokens.pagePad,
                  0,
                  AveraTokens.pagePad,
                  10,
                ),
                child: SizedBox(
                  width: double.infinity,
                  child: Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    alignment: WrapAlignment.spaceBetween,
                    children: [
                      Wrap(
                        spacing: 8,
                        runSpacing: 6,
                        children: [
                          _tabPill('片库', 'library', pal),
                          _tabPill('最新片源', 'feed', pal),
                          _tabPill('站外热榜', 'discover', pal),
                        ],
                      ),
                      _pillBtn(
                        '刷新',
                        pal,
                        onTap:
                            () =>
                                _activeTab == 'library'
                                    ? _applyLibFilter(force: true)
                                    : _loadTab(_activeTab),
                      ),
                    ],
                  ),
                ),
              ),
              if (app.isLoggedIn && _activeTab == 'library')
                _buildLibControls(pal),
              if (app.isLoggedIn &&
                  _activeTab == 'library' &&
                  _libLoading &&
                  _libItems.isNotEmpty)
                LinearProgressIndicator(
                  minHeight: 2,
                  backgroundColor: pal.cardHi,
                  valueColor: AlwaysStoppedAnimation<Color>(pal.accent),
                ),
              if (_feedbackText.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.fromLTRB(
                    AveraTokens.pagePad,
                    0,
                    AveraTokens.pagePad,
                    8,
                  ),
                  child: Row(
                    children: [
                      Expanded(
                        child: Text(
                          _feedbackText,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(fontSize: 12, color: pal.ink),
                        ),
                      ),
                      const SizedBox(width: 8),
                      GestureDetector(
                        onTap: () => setState(() => _feedbackText = ''),
                        behavior: HitTestBehavior.opaque,
                        child: const Padding(
                          padding: EdgeInsets.all(4),
                          child: Text(
                            '✕',
                            style: TextStyle(
                              fontSize: 12,
                              color: AveraTokens.textFaint,
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              Expanded(child: body),
            ],
          ),
          if (_sniffOpen && _isAdmin) _buildSniffOverlay(pal, danger, app),
        ],
      ),
    );
  }
}
