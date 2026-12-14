import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';
import '../core/app_state.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/fx.dart';
import '../widgets/glass_kit.dart';
import '../widgets/mark_badges.dart';
import '../widgets/poster_card.dart';
import '../widgets/stills_wall.dart';
import 'image_viewer_page.dart';
import 'player_page.dart';

/// Core Page #3: Film Detail Page (1:1 fidelity to amane-hap DetailPage.ets + DESIGN_UI_RULES §2.1).
///
/// Strict invariants enforced:
/// 1. Dynamic Ambient Glass (450ms transition using `detail.palette.dominant/secondary`).
/// 2. Two-line Resume CTA (`继续播放` + `MM:SS 起`) + secondary `⏮ 从头` glass button when resumable.
/// 3. `_startAt` single-consumption intent: cleared once consumed AND cleared when closing version sheet!
/// 4. NO anti-spoiler collapse on Plot Chapters Timeline!
/// 5. Trailers hidden by default unless `capabilities.trailersEnabled && detail.trailers.isNotEmpty`.
/// 6. Annotations / highlights jump directly with `file_key` for multi-version accuracy.
class DetailPage extends StatefulWidget {
  const DetailPage({
    super.key,
    required this.canonicalKey,
    this.previewItem,
    this.initialStartSec = -1,
    this.initialFileKey = '',
    this.autoPlayOnEnter = false,
  });

  final String canonicalKey;
  final MediaItem? previewItem;
  final double initialStartSec;
  final String initialFileKey;
  final bool autoPlayOnEnter;

  @override
  State<DetailPage> createState() => _DetailPageState();
}

class _DetailPageState extends State<DetailPage> {
  MediaDetail? _detail;
  List<PlotChapter> _chapters = const [];
  List<MediaItem> _similar = const [];
  String _defaultFileKey = '';
  bool _loading = true;
  bool _plotExpanded = false;
  bool _rescraping = false;
  bool _autoPlayConsumed = false;
  bool _userPickedVersion = false;
  String _error = '';
  int _loadSeq = 0;
  String _loadedScopeKey = '';

  /// Single-consumption play start intent (`-1` = resume position, `>= 0` = explicit start).
  double _startAt = -1;

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  @override
  void initState() {
    super.initState();
    _startAt = widget.initialStartSec;
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _loadSeq++;
      _detail = null;
      _chapters = const [];
      _similar = const [];
      _defaultFileKey = '';
      _userPickedVersion = false;
      _error = '';
      _loading = app.isLoggedIn;
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _load();
        });
      }
    }
  }

  String _resolvePlayableUrl(AveraAppState app, MediaDetail d, MediaSource src) {
    final offline = app.findOfflineTask(d.item.canonicalKey, src.fileKey);
    if (offline != null &&
        offline.status == 'done' &&
        offline.localPath.isNotEmpty) {
      return offline.localPath;
    }
    if (!src.isOnline) return '';
    return src.playDirect.isNotEmpty ? src.playDirect : src.playRemux;
  }

  bool _isSourcePlayable(AveraAppState app, MediaDetail d, MediaSource src) =>
      _resolvePlayableUrl(app, d, src).isNotEmpty;

  PlaybackPlan _resolvePrimaryPlayPlan(
    AveraAppState app, MediaDetail d, {String requested = ''}
  ) => d.planPlayback(
    requested: requested,
    defaultKey: _defaultFileKey,
    pickedHere: _userPickedVersion,
    playable: (source) => _isSourcePlayable(app, d, source),
  );

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    _loadedScopeKey = reqScope;
    if (!app.isLoggedIn) {
      _loadSeq++;
      setState(() {
        _loading = false;
        _error = '';
      });
      return;
    }
    final seq = ++_loadSeq;
    setState(() {
      _loading = _detail == null;
      _error = '';
    });
    try {
      final results = await Future.wait<dynamic>([
        app.api.getItemDetail(widget.canonicalKey),
        app.api.getChapters(widget.canonicalKey).catchError((_) => <PlotChapter>[]),
        app.api.getSimilarItems(widget.canonicalKey).catchError((_) => <MediaItem>[]),
        app.api.getStreamChoice(widget.canonicalKey).catchError((_) => ''),
      ]);
      final d = results[0] as MediaDetail;
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq ||
          _scopeKey(currentApp) != reqScope ||
          !currentApp.isLoggedIn) {
        return;
      }
      final choice = normalizeMediaFileKey(results[3] as String);
      setState(() {
        _detail = d;
        _chapters = results[1] as List<PlotChapter>;
        _similar = results[2] as List<MediaItem>;
        _defaultFileKey = choice.isNotEmpty
            ? choice
            : (d.sourceByKey(_defaultFileKey)?.fileKey ?? '');
        _loading = false;
      });
      if (widget.autoPlayOnEnter && !_autoPlayConsumed) {
        _autoPlayConsumed = true;
        if (widget.initialFileKey.isNotEmpty) {
          _playExplicitTarget(
            sec: _startAt >= 0 ? _startAt : null,
            fileKey: widget.initialFileKey,
          );
        } else if (_startAt >= 0) {
          _playAt(_startAt);
        } else {
          _triggerPlay(fromStart: false);
        }
      }
    } catch (_) {
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq || _scopeKey(currentApp) != reqScope) return;
      setState(() {
        _loading = false;
        _error = '请检查网络连接后重试';
      });
    }
  }

  void _triggerPlay({required bool fromStart}) =>
      _playExplicitTarget(sec: fromStart ? 0 : null);

  void _playAt(double sec, {String fileKey = ''}) =>
      _playExplicitTarget(sec: sec, fileKey: fileKey);

  void _playExplicitTarget({double? sec, String fileKey = ''}) {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    if (!app.isLoggedIn || _loadedScopeKey != _scopeKey(app)) return;
    final plan = _resolvePrimaryPlayPlan(app, d, requested: fileKey);
    final target = plan.directSource;
    _startAt = sec != null && sec.isFinite && sec >= 0 ? sec : -1;
    if (target != null) {
      _playSource(target);
      return;
    }
    // An explicit start belongs to its original cut. A replacement can only
    // use its own history. A deliberate restart still starts at zero.
    if (fileKey.isNotEmpty || !plan.requireManualChoice) _startAt = -1;
    if (plan.requireManualChoice) {
      _showVersionSheet(notice: plan.notice);
      return;
    }
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(plan.notice)),
    );
  }

  void _playSource(MediaSource src) {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    // Single-consumption intent: read & clear immediately so next tap never reuses old startAt!
    final explicitStart = _startAt;
    _startAt = -1;

    final startPos =
        explicitStart >= 0 ? explicitStart : d.positionFor(src);

    // Prefer local offline cached file if downloaded!
    final url = _resolvePlayableUrl(app, d, src);

    if (url.isEmpty) {
      final hasSaved = d.positionFor(src) > 5;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            hasSaved
                ? '该版本文件当前处于离线状态（观看进度已保留），无法直接起播'
                : '该版本文件当前处于冷盘离线状态，无法直接起播',
          ),
        ),
      );
      return;
    }

    Navigator.of(context)
        .push(
          MaterialPageRoute(
            builder: (_) => AveraPlayerPage(
              canonicalKey: d.item.canonicalKey,
              number: d.item.number,
              title: d.item.title,
              streamUrl: url,
              fileKey: src.fileKey,
              fileName: src.fileName,
              startPositionSec: startPos,
              chapters: _chapters,
            ),
          ),
        )
        .then((_) {
      if (mounted) _load();
    });
  }

  void _showVersionSheet({String? notice}) {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    final plan = _resolvePrimaryPlayPlan(app, d);
    final openedScope = _scopeKey(app);
    final sheetNotice =
        (notice != null && notice.isNotEmpty) ? notice : plan.notice;
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      builder: (ctx) {
        final pal = AveraThemeScope.paletteOf(ctx);
        return Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: pal.bgRaised,
            borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
          ),
          child: SafeArea(
            top: false,
            child: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '选择播放版本（共 ${d.sources.length} 个文件）',
                    style: const TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                  ),
                  if (sheetNotice.isNotEmpty) ...[
                    const SizedBox(height: 8),
                    Container(
                      width: double.infinity,
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                      decoration: BoxDecoration(
                        color: pal.card,
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(color: pal.ink.withValues(alpha: 0.35), width: 0.75),
                      ),
                      child: Text(
                        sheetNotice,
                        style: const TextStyle(
                          fontSize: 11.5,
                          height: 1.4,
                          color: AveraTokens.textDim,
                        ),
                      ),
                    ),
                  ],
                  const SizedBox(height: 10),
                  for (final src in d.sources)
                    Builder(
                      builder: (_) {
                        final offline = app.findOfflineTask(d.item.canonicalKey, src.fileKey);
                        final hasOffline = offline != null &&
                            offline.status == 'done' &&
                            offline.localPath.isNotEmpty;
                        final playable = _isSourcePlayable(app, d, src);
                        final verPos = d.positionFor(src);
                        final rv = d.item.history.versionFor(src.fileKey);
                        final isMatchedKey =
                            normalizeMediaFileKey(src.fileKey) == d.item.history.resumeFileKey &&
                                d.item.history.resumeFileKey.isNotEmpty;
                        final isFinished = rv?.finished == true ||
                            (rv == null && isMatchedKey && d.item.history.finished);
                        final statusLabel = src.isOnline
                            ? '在线'
                            : (hasOffline ? '已缓存' : '离线');
                        final progressLabel = verPos > 5
                            ? (playable
                                ? ' · 续播 ${clock(verPos)}'
                                : ' · 进度 ${clock(verPos)} 已保留')
                            : (isFinished ? ' · 已看完' : '');
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 8),
                          child: Material(
                            color: pal.card,
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(12),
                              side: BorderSide(
                                color: _defaultFileKey.isNotEmpty &&
                                        normalizeMediaFileKey(src.fileKey) ==
                                            normalizeMediaFileKey(_defaultFileKey)
                                    ? pal.ink
                                    : AveraTokens.stroke,
                              ),
                            ),
                            clipBehavior: Clip.antiAlias,
                            child: ListTile(
                              dense: true,
                              title: Text(
                                src.fileName,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                              ),
                              subtitle: Text(
                                '$statusLabel · ${sizeText(src.fileSize)} ${src.versionTags.join(" ")}$progressLabel',
                                style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                              ),
                              trailing: Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  IconButton(
                                    icon: const Icon(Icons.download_rounded, size: 18, color: AveraTokens.textDim),
                                    onPressed: () async {
                                      final msg = await app.enqueueOfflineDownload(
                                        canonicalKey: d.item.canonicalKey,
                                        fileKey: src.fileKey,
                                        number: d.item.number,
                                        title: d.item.title,
                                        streamUrl: src.playDirect,
                                        poster: d.item.bestPoster,
                                      );
                                      if (ctx.mounted) {
                                        ScaffoldMessenger.of(ctx).showSnackBar(SnackBar(content: Text(msg)));
                                      }
                                    },
                                  ),
                                  Icon(
                                    Icons.play_circle_fill_rounded,
                                    color: playable ? pal.accent : AveraTokens.textFaint,
                                    size: 28,
                                  ),
                                ],
                              ),
                              onTap: () {
                                if (!playable) {
                                  ScaffoldMessenger.of(ctx).showSnackBar(
                                    SnackBar(
                                      content: Text(
                                        verPos > 5
                                            ? '该版本当前处于离线状态（观看进度已保留），无法起播'
                                            : '该版本当前处于离线状态，无法起播',
                                      ),
                                    ),
                                  );
                                  return;
                                }
                                Navigator.of(ctx).pop();
                                if (!mounted || !app.isLoggedIn ||
                                    openedScope != _scopeKey(app) ||
                                    !identical(d, _detail)) {
                                  return;
                                }
                                setState(() {
                                  _defaultFileKey = src.fileKey;
                                  _userPickedVersion = true;
                                });
                                unawaited(app.api.saveStreamChoice(d.item.canonicalKey, src.fileKey).catchError((_) {}));
                                _playSource(src);
                              },
                            ),
                          ),
                        );
                      },
                    ),
                ],
              ),
            ),
          ),
        );
      },
    ).whenComplete(() {
      // CRITICAL INVARIANT: Dismissing version sheet clears pending startAt!
      _startAt = -1;
    });
  }

  Future<void> _toggleFav() async {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    final want = !d.item.favorite;
    try {
      await app.api.setFavorite(d.item.canonicalKey, want);
      await _load();
      app.bumpRefresh();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('操作失败：$e')));
      }
    }
  }

  Future<void> _toggleWatchLater() async {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    try {
      await app.api.setWatchLater(d.item.canonicalKey, !d.watchLater);
      await _load();
    } catch (_) {}
  }

  Future<void> _rateItem(int score) async {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    final next = d.item.myRating == score ? 0 : score;
    try {
      await app.api.setRating(d.item.canonicalKey, next);
      await _load();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(next > 0 ? '已评 $next 星 · ${rateLabel(next)}' : '已清除评分')),
        );
      }
    } catch (_) {}
  }

  Future<void> _quickRescrape() async {
    final d = _detail;
    if (d == null || _rescraping) return;
    final app = AveraAppScope.of(context);
    setState(() => _rescraping = true);
    try {
      await app.api.postJson(
        '/api/v1/scraper/recompute/${Uri.encodeComponent(d.item.canonicalKey)}',
      );
      await _load();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('3 秒快速重刮完成，已保留锁定字段')),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('重刮失败：$e')));
      }
    } finally {
      if (mounted) setState(() => _rescraping = false);
    }
  }

  Future<void> _pickAndUploadCover() async {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    final picker = ImagePicker();
    final picked = await picker.pickImage(source: ImageSource.gallery, imageQuality: 90);
    if (picked == null) return;
    final bytes = await picked.readAsBytes();
    final ext = picked.path.toLowerCase().endsWith('.png') ? 'png' : 'jpg';
    try {
      await app.api.postJson(
        '/api/v1/cover/${Uri.encodeComponent(d.item.canonicalKey)}',
        body: {'data': base64Encode(bytes), 'ext': ext},
      );
      await _load();
      app.bumpRefresh();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('封面已更新并自动加锁')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('更换封面失败：$e')));
      }
    }
  }

  Future<void> _openStoryMode() async {
    final d = _detail;
    if (d == null) return;
    final app = AveraAppScope.of(context);
    showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (_) => const Center(child: CircularProgressIndicator()),
    );
    try {
      final res = await app.api.getStoryMode(d.item.canonicalKey);
      if (!mounted) return;
      Navigator.of(context).pop();
      final scenes = ((res['scenes'] ?? res['data']?['scenes'] ?? const []) as List)
          .whereType<Map<String, dynamic>>()
          .toList();
      final summary = '${res['summary'] ?? res['data']?['summary'] ?? '暂无视觉轻小说剧情脚本'}';
      Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) => _StoryModeReaderPage(
            title: d.item.title.isNotEmpty ? d.item.title : d.item.number,
            summary: summary,
            scenes: scenes,
            stills: d.stills,
            onJumpMs: (ms) {
              Navigator.of(context).pop();
              _playAt(ms / 1000.0);
            },
          ),
        ),
      );
    } catch (e) {
      if (mounted) {
        Navigator.of(context).pop();
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('故事模式暂不可用：$e')));
      }
    }
  }

  Future<void> _showCommentDialog() async {
    final d = _detail;
    if (d == null) return;
    final ctrl = TextEditingController();
    final app = AveraAppScope.of(context);
    await showDialog<void>(
      context: context,
      builder: (ctx) {
        final pal = AveraThemeScope.paletteOf(ctx);
        return AlertDialog(
          backgroundColor: pal.bgRaised,
          title: const Text('写一条观影笔记', style: TextStyle(color: AveraTokens.textPrimary, fontSize: 16)),
          content: TextField(
            controller: ctrl,
            maxLines: 4,
            style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 13.5),
            decoration: const InputDecoration(
              hintText: '记录观影感受或看点…',
              hintStyle: TextStyle(color: AveraTokens.textFaint),
            ),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.of(ctx).pop(), child: const Text('取消')),
            TextButton(
              onPressed: () async {
                final text = ctrl.text.trim();
                if (text.isEmpty) return;
                Navigator.of(ctx).pop();
                await app.api.addComment(d.item.canonicalKey, text);
                _load();
              },
              child: const Text('保存'),
            ),
          ],
        );
      },
    );
    ctrl.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final d = _detail;
    final item = d?.item ?? widget.previewItem;
    final dom = parseHexColor(d?.palette.dominant);
    final sec = parseHexColor(d?.palette.secondary);
    final top = MediaQuery.paddingOf(context).top;
    final playPlan = d != null ? _resolvePrimaryPlayPlan(app, d) : null;
    final showResume = playPlan?.showResumeCta == true;
    final resumeSec = playPlan?.resumeSec ?? 0.0;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        dominant: dom,
        secondary: sec,
        child: _loading && item == null
            ? Center(child: CircularProgressIndicator(color: pal.accent))
            : _error.isNotEmpty && d == null
                ? AveraEmptyState(
                    icon: Icons.error_outline_rounded,
                    title: '加载失败',
                    subtitle: _error,
                    actionLabel: '重试',
                    onAction: _load,
                  )
                : Stack(
                    children: [
                      ListView(
                        padding: const EdgeInsets.only(bottom: 42),
                        children: [
                          // 16:9 Top Cinema PosterPlay Hero (1:1 DetailPage.ets:3076-3150)
                          GestureDetector(
                            onTap: () => _triggerPlay(fromStart: false),
                            child: AspectRatio(
                              aspectRatio: 16 / 9,
                              child: Stack(
                                fit: StackFit.expand,
                                children: [
                                  AveraCachedImage(
                                    url: app.api.resolveUrl(item?.bestBanner ?? ''),
                                    fit: BoxFit.cover,
                                  ),
                                  DecoratedBox(
                                    decoration: BoxDecoration(
                                      gradient: LinearGradient(
                                        begin: Alignment.topCenter,
                                        end: Alignment.bottomCenter,
                                        stops: const [0.0, 0.30, 0.74, 1.0],
                                        colors: [
                                          const Color(0x47000000),
                                          Colors.transparent,
                                          (dom ?? pal.accent).withValues(alpha: 0.30),
                                          const Color(0xB80B0B0F),
                                        ],
                                      ),
                                    ),
                                  ),
                                  // Projector GlowOrb behind play circle
                                  Center(
                                    child: GlowOrb(
                                      color: dom ?? pal.accent,
                                      diameter: 210,
                                      alpha: 0.30,
                                      periodMs: 3000,
                                    ),
                                  ),
                                  // Outer 74px ring + inner 54px frosted glowing play button + caption
                                  Center(
                                    child: Column(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        SizedBox(
                                          width: 74,
                                          height: 74,
                                          child: Stack(
                                            alignment: Alignment.center,
                                            children: [
                                              Container(
                                                width: 74,
                                                height: 74,
                                                decoration: BoxDecoration(
                                                  shape: BoxShape.circle,
                                                  border: Border.all(
                                                    color: (dom ?? pal.accent).withValues(alpha: 0.58),
                                                    width: 1,
                                                  ),
                                                ),
                                              ),
                                              Container(
                                                width: 54,
                                                height: 54,
                                                alignment: Alignment.center,
                                                decoration: BoxDecoration(
                                                  color: const Color(0x59000000),
                                                  shape: BoxShape.circle,
                                                  border: Border.all(
                                                    color: (dom ?? pal.accent).withValues(alpha: 0.95),
                                                    width: 1,
                                                  ),
                                                  boxShadow: [
                                                    BoxShadow(
                                                      color: (dom ?? pal.accent).withValues(alpha: 0.85),
                                                      blurRadius: 28,
                                                    ),
                                                  ],
                                                ),
                                                child: const Icon(
                                                  Icons.play_arrow_rounded,
                                                  size: 28,
                                                  color: Colors.white,
                                                ),
                                              ),
                                            ],
                                          ),
                                        ),
                                        const SizedBox(height: 7),
                                        Text(
                                          showResume
                                              ? '继续播放 ${clock(resumeSec)}'
                                              : '播放',
                                          style: const TextStyle(
                                            fontSize: 11,
                                            color: Color(0xF2FFFFFF),
                                            fontFeatures: [FontFeature.tabularFigures()],
                                            shadows: kPillTextShadows,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                  const Positioned.fill(
                                    child: ParticleField(count: 12, color: Colors.white, alpha: 0.22, drift: 0.8),
                                  ),
                                ],
                              ),
                            ),
                          ),

                          Padding(
                            padding: const EdgeInsets.symmetric(horizontal: AveraTokens.pagePad),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                // Header row: 104x148 Poster + metadata
                                Row(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    GestureDetector(
                                      onLongPress: app.canEditMeta ? _pickAndUploadCover : null,
                                      child: Stack(
                                        children: [
                                          ClipRRect(
                                            borderRadius: BorderRadius.circular(12),
                                            child: AveraCachedImage(
                                              url: app.api.resolveUrl(item?.bestPoster ?? ''),
                                              width: 104,
                                              height: 148,
                                            ),
                                          ),
                                          if (app.canEditMeta)
                                            Positioned(
                                              top: 4,
                                              right: 4,
                                              child: GestureDetector(
                                                onTap: _pickAndUploadCover,
                                                child: Container(
                                                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                                  decoration: BoxDecoration(
                                                    color: const Color(0xB3000000),
                                                    borderRadius: BorderRadius.circular(6),
                                                  ),
                                                  child: const Text(
                                                    '换',
                                                    style: TextStyle(fontSize: 9.5, color: Colors.white),
                                                  ),
                                                ),
                                              ),
                                            ),
                                        ],
                                      ),
                                    ),
                                    const SizedBox(width: 14),
                                    Expanded(
                                      child: Column(
                                        crossAxisAlignment: CrossAxisAlignment.start,
                                        children: [
                                          Row(
                                            children: [
                                              Container(
                                                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2.5),
                                                decoration: BoxDecoration(
                                                  color: (dom ?? pal.accent).withValues(alpha: 0.2),
                                                  borderRadius: BorderRadius.circular(8),
                                                  border: Border.all(
                                                    color: (dom ?? pal.accent).withValues(alpha: 0.45),
                                                    width: 0.5,
                                                  ),
                                                ),
                                                child: Text(
                                                  item?.number ?? widget.canonicalKey,
                                                  style: TextStyle(
                                                    fontSize: 11,
                                                    fontWeight: FontWeight.w600,
                                                    color: dom ?? pal.ink,
                                                  ),
                                                ),
                                              ),
                                              const Spacer(),
                                              GlassCapsule(
                                                label: _rescraping ? '重刮中…' : '3秒重刮',
                                                fontSize: 10.5,
                                                padH: 9,
                                                padV: 4,
                                                onTap: _quickRescrape,
                                              ),
                                            ],
                                          ),
                                          const SizedBox(height: 6),
                                          Text(
                                            item?.title.isNotEmpty == true
                                                ? item!.title
                                                : (item?.number ?? widget.canonicalKey),
                                            maxLines: 3,
                                            overflow: TextOverflow.ellipsis,
                                            style: const TextStyle(
                                              fontSize: 17.5,
                                              height: 1.3,
                                              fontWeight: FontWeight.bold,
                                              color: AveraTokens.textPrimary,
                                            ),
                                          ),
                                          const SizedBox(height: 5),
                                          Text(
                                            [
                                              if ((item?.releaseDate ?? '').isNotEmpty) dateText(item!.releaseDate),
                                              if ((item?.runtimeSec ?? 0) > 0) runtimeText(item!.runtimeSec),
                                              if ((item?.studio ?? '').isNotEmpty) item!.studio,
                                              if ((d?.sources.length ?? 0) > 1) '${d!.sources.length} 个版本',
                                            ].join(' · '),
                                            style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                                          ),
                                          const SizedBox(height: 6),
                                          Row(
                                            children: [
                                              if ((item?.score ?? 0) > 0) ...[
                                                const Icon(Icons.star_rounded, size: 14, color: AveraTokens.gold),
                                                const SizedBox(width: 2),
                                                Text(
                                                  scoreText(item!.score),
                                                  style: const TextStyle(
                                                    fontSize: 12,
                                                    fontWeight: FontWeight.w600,
                                                    color: AveraTokens.gold,
                                                  ),
                                                ),
                                                const SizedBox(width: 8),
                                              ],
                                              Expanded(
                                                child: MarkBadges(
                                                  marks: item?.marks ?? const [],
                                                  max: 4,
                                                  badgeSize: 9.5,
                                                  onDark: false,
                                                ),
                                              ),
                                            ],
                                          ),
                                        ],
                                      ),
                                    ),
                                  ],
                                ),

                                const SizedBox(height: 16),

                                // Primary Play CTA row:
                                // STRICT CONTRACT (DESIGN_UI_RULES §2.1):
                                // When resumable, main play button MUST be two-line (`继续播放` + `MM:SS 起`)
                                // paired with secondary `⏮ 从头` button!
                                Row(
                                  children: [
                                    Expanded(
                                      child: GlassPrimaryButton(
                                        label: showResume ? '继续播放' : '立即播放',
                                        subLabel: showResume
                                            ? '${clock(resumeSec)} 起'
                                            : null,
                                        icon: Icons.play_arrow_rounded,
                                        height: 46,
                                        startColor: dom,
                                        endColor: sec,
                                        onTap: () => _triggerPlay(fromStart: false),
                                      ),
                                    ),
                                    if (showResume) ...[
                                      const SizedBox(width: 10),
                                      GlassCapsule(
                                        icon: Icons.skip_previous_rounded,
                                        label: '从头',
                                        padH: 14,
                                        padV: 13,
                                        onTap: () => _triggerPlay(fromStart: true),
                                      ),
                                    ],
                                    if ((d?.sources.length ?? 0) > 1) ...[
                                      const SizedBox(width: 8),
                                      GlassIconButton(
                                        icon: Icons.layers_outlined,
                                        size: 46,
                                        radius: 23,
                                        onTap: () => _showVersionSheet(),
                                      ),
                                    ],
                                  ],
                                ),

                                const SizedBox(height: 10),

                                // Secondary Action Row: Favorite / Download / WatchLater / Story Mode
                                Row(
                                  children: [
                                    Expanded(
                                      child: GlassCapsule(
                                        label: d?.item.favorite == true ? '已收藏' : '收藏',
                                        icon: d?.item.favorite == true
                                            ? Icons.favorite_rounded
                                            : Icons.favorite_border_rounded,
                                        active: d?.item.favorite == true,
                                        onTap: _toggleFav,
                                      ),
                                    ),
                                    if (app.canDownload) ...[
                                      const SizedBox(width: 8),
                                      Expanded(
                                        child: GlassCapsule(
                                          label: app.findOfflineTask(widget.canonicalKey)?.status == 'done'
                                              ? '已缓存'
                                              : '下载',
                                          icon: Icons.download_rounded,
                                          active: app.findOfflineTask(widget.canonicalKey)?.status == 'done',
                                          onTap: () {
                                            if (d == null || d.sources.isEmpty) return;
                                            if (d.sources.length > 1) {
                                              _showVersionSheet();
                                            } else {
                                              final s = d.sources.first;
                                              app
                                                  .enqueueOfflineDownload(
                                                    canonicalKey: d.item.canonicalKey,
                                                    fileKey: s.fileKey,
                                                    number: d.item.number,
                                                    title: d.item.title,
                                                    streamUrl: s.playDirect,
                                                    poster: d.item.bestPoster,
                                                  )
                                                  .then((msg) {
                                                if (mounted) {
                                                  ScaffoldMessenger.of(this.context)
                                                      .showSnackBar(SnackBar(content: Text(msg)));
                                                }
                                              });
                                            }
                                          },
                                        ),
                                      ),
                                    ],
                                    const SizedBox(width: 8),
                                    Expanded(
                                      child: GlassCapsule(
                                        label: d?.watchLater == true ? '已记稍后' : '稍后再看',
                                        icon: Icons.watch_later_outlined,
                                        active: d?.watchLater == true,
                                        onTap: _toggleWatchLater,
                                      ),
                                    ),
                                  ],
                                ),

                                if (app.canUseAi ||
                                    (app.capabilities.trailersEnabled &&
                                        (d?.trailers.isNotEmpty ?? false))) ...[
                                  const SizedBox(height: 10),
                                  Row(
                                    children: [
                                      if (app.canUseAi)
                                        GlassCapsule(
                                          label: '视觉轻小说故事模式',
                                          icon: Icons.auto_stories_outlined,
                                          fontSize: 11.5,
                                          onTap: _openStoryMode,
                                        ),
                                      if (app.capabilities.trailersEnabled &&
                                          (d?.trailers.isNotEmpty ?? false)) ...[
                                        if (app.canUseAi) const SizedBox(width: 8),
                                        GlassCapsule(
                                          label: '预告片 (${d!.trailers.length})',
                                          icon: Icons.movie_creation_outlined,
                                          fontSize: 11.5,
                                          onTap: () => Navigator.of(context).push(
                                            MaterialPageRoute(
                                              builder: (_) => AveraPlayerPage(
                                                canonicalKey: d.item.canonicalKey,
                                                number: '${d.item.number} · 预告片',
                                                title: d.item.title,
                                                streamUrl: d.trailers.first,
                                              ),
                                            ),
                                          ),
                                        ),
                                      ],
                                    ],
                                  ),
                                ],

                                // Personal 5-star rating card
                                const SizedBox(height: 16),
                                Container(
                                  padding: const EdgeInsets.all(14),
                                  decoration: BoxDecoration(
                                    color: pal.card,
                                    borderRadius: BorderRadius.circular(14),
                                    border: Border.all(color: AveraTokens.stroke),
                                  ),
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Row(
                                        children: [
                                          const Text(
                                            '我的评分',
                                            style: TextStyle(
                                              fontSize: 13.5,
                                              fontWeight: FontWeight.w600,
                                              color: AveraTokens.textPrimary,
                                            ),
                                          ),
                                          const Spacer(),
                                          Text(
                                            (d?.item.myRating ?? 0) > 0
                                                ? '${d!.item.myRating} 星 · ${rateLabel(d.item.myRating)}'
                                                : '点星星打分',
                                            style: TextStyle(
                                              fontSize: 11.5,
                                              color: (d?.item.myRating ?? 0) > 0
                                                  ? rateColor(d!.item.myRating)
                                                  : AveraTokens.textFaint,
                                            ),
                                          ),
                                        ],
                                      ),
                                      const SizedBox(height: 8),
                                      Row(
                                        children: List.generate(5, (i) {
                                          final star = i + 1;
                                          final filled = star <= (d?.item.myRating ?? 0);
                                          return GestureDetector(
                                            onTap: () => _rateItem(star),
                                            child: Padding(
                                              padding: const EdgeInsets.only(right: 10),
                                              child: Icon(
                                                filled ? Icons.star_rounded : Icons.star_border_rounded,
                                                size: 28,
                                                color: filled
                                                    ? rateColor(d!.item.myRating)
                                                    : AveraTokens.textFaint,
                                              ),
                                            ),
                                          );
                                        }),
                                      ),
                                    ],
                                  ),
                                ),

                                // Full Plot Chapters Timeline (NO anti-spoiler collapse!)
                                if (_chapters.isNotEmpty) ...[
                                  const SizedBox(height: 18),
                                  SectionHead(
                                    title: '完整剧情时间线',
                                    count: '${_chapters.length} 幕 · 点击空降',
                                  ),
                                  const SizedBox(height: 8),
                                  for (final ch in _chapters)
                                    GestureDetector(
                                      onTap: () => _playAt(ch.startMs / 1000.0),
                                      child: Container(
                                        margin: const EdgeInsets.only(bottom: 8),
                                        padding: const EdgeInsets.all(12),
                                        decoration: BoxDecoration(
                                          color: pal.card,
                                          borderRadius: BorderRadius.circular(12),
                                          border: Border.all(color: AveraTokens.stroke),
                                        ),
                                        child: Column(
                                          crossAxisAlignment: CrossAxisAlignment.start,
                                          children: [
                                            Row(
                                              children: [
                                                Container(
                                                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                                  decoration: BoxDecoration(
                                                    color: (ch.isPlot ? AveraTokens.gold : pal.accent)
                                                        .withValues(alpha: 0.2),
                                                    borderRadius: BorderRadius.circular(5),
                                                  ),
                                                  child: Text(
                                                    ch.isPlot ? '剧情' : '正片',
                                                    style: TextStyle(
                                                      fontSize: 10,
                                                      color: ch.isPlot ? AveraTokens.gold : pal.ink,
                                                    ),
                                                  ),
                                                ),
                                                const SizedBox(width: 8),
                                                Expanded(
                                                  child: Text(
                                                    ch.title,
                                                    style: const TextStyle(
                                                      fontSize: 13,
                                                      fontWeight: FontWeight.w600,
                                                      color: AveraTokens.textPrimary,
                                                    ),
                                                  ),
                                                ),
                                                Text(
                                                  clock(ch.startMs / 1000.0),
                                                  style: const TextStyle(
                                                    fontSize: 11,
                                                    color: AveraTokens.textFaint,
                                                  ),
                                                ),
                                              ],
                                            ),
                                            if (ch.detail.isNotEmpty) ...[
                                              const SizedBox(height: 4),
                                              Text(
                                                ch.detail,
                                                style: const TextStyle(
                                                  fontSize: 12,
                                                  color: AveraTokens.textDim,
                                                  height: 1.4,
                                                ),
                                              ),
                                            ],
                                            if (ch.quoteText.isNotEmpty) ...[
                                              const SizedBox(height: 4),
                                              Text(
                                                '“${ch.quoteText}”',
                                                style: TextStyle(
                                                  fontSize: 11.5,
                                                  fontStyle: FontStyle.italic,
                                                  color: pal.ink,
                                                ),
                                              ),
                                            ],
                                          ],
                                        ),
                                      ),
                                    ),
                                ],

                                // Actors chips
                                if ((item?.actors.isNotEmpty ?? false)) ...[
                                  const SizedBox(height: 16),
                                  const SectionHead(title: '出演'),
                                  const SizedBox(height: 8),
                                  Wrap(
                                    spacing: 8,
                                    runSpacing: 8,
                                    children: item!.actors
                                        .map((a) => GlassCapsule(
                                              label: a,
                                              fontSize: 12,
                                              padH: 11,
                                              padV: 6,
                                            ))
                                        .toList(),
                                  ),
                                ],

                                // Tags chips
                                if ((item?.tags.isNotEmpty ?? false)) ...[
                                  const SizedBox(height: 16),
                                  const SectionHead(title: '标签与属性'),
                                  const SizedBox(height: 8),
                                  Wrap(
                                    spacing: 6,
                                    runSpacing: 6,
                                    children: item!.tags
                                        .map((t) => Container(
                                              padding: const EdgeInsets.symmetric(
                                                horizontal: 9,
                                                vertical: 4,
                                              ),
                                              decoration: BoxDecoration(
                                                color: pal.cardHi,
                                                borderRadius: BorderRadius.circular(10),
                                                border: Border.all(color: AveraTokens.stroke),
                                              ),
                                              child: Text(
                                                t,
                                                style: const TextStyle(
                                                  fontSize: 11,
                                                  color: AveraTokens.textDim,
                                                ),
                                              ),
                                            ))
                                        .toList(),
                                  ),
                                ],

                                // Plot synopsis
                                if ((item?.plot.isNotEmpty ?? false)) ...[
                                  const SizedBox(height: 16),
                                  const SectionHead(title: '简介'),
                                  const SizedBox(height: 6),
                                  Text(
                                    item!.plot,
                                    maxLines: _plotExpanded ? 40 : 4,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(
                                      fontSize: 12.5,
                                      height: 1.55,
                                      color: AveraTokens.textDim,
                                    ),
                                  ),
                                  GestureDetector(
                                    onTap: () => setState(() => _plotExpanded = !_plotExpanded),
                                    child: Padding(
                                      padding: const EdgeInsets.only(top: 4),
                                      child: Text(
                                        _plotExpanded ? '收起' : '展开全部',
                                        style: TextStyle(fontSize: 11.5, color: pal.ink),
                                      ),
                                    ),
                                  ),
                                ],

                                // Timeline Annotations (jump with file_key!)
                                if ((d?.annotations.isNotEmpty ?? false)) ...[
                                  const SizedBox(height: 16),
                                  SectionHead(title: '时间轴亮点批注', count: '${d!.annotations.length}'),
                                  const SizedBox(height: 8),
                                  for (final a in d.annotations)
                                    ListTile(
                                      dense: true,
                                      tileColor: pal.card,
                                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                                      leading: Text(
                                        clock(a.tMs / 1000.0),
                                        style: TextStyle(
                                          fontSize: 12,
                                          fontWeight: FontWeight.w600,
                                          color: pal.ink,
                                        ),
                                      ),
                                      title: Text(
                                        a.body,
                                        style: const TextStyle(fontSize: 12.5, color: AveraTokens.textPrimary),
                                      ),
                                      onTap: () => _playAt(a.tMs / 1000.0, fileKey: a.fileKey),
                                    ),
                                ],

                                // Stills Waterfall Wall
                                if ((d?.stills.isNotEmpty ?? false)) ...[
                                  const SizedBox(height: 18),
                                  SectionHead(title: '剧照', count: '${d!.stills.length} 张'),
                                  const SizedBox(height: 8),
                                  StillsWall(
                                    urls: d.stills,
                                    ratios: d.stillRatios,
                                    onPick: (idx) => Navigator.of(context).push(
                                      MaterialPageRoute(
                                        builder: (_) => ImageViewerPage(
                                          urls: d.stills.map(app.api.resolveUrl).toList(),
                                          initialIndex: idx,
                                          title: d.item.number,
                                        ),
                                      ),
                                    ),
                                  ),
                                ],

                                // User Comments
                                const SizedBox(height: 18),
                                SectionHead(
                                  title: '观影笔记与评价',
                                  count: '${d?.comments.length ?? 0} 条',
                                  trailing: GlassCapsule(
                                    label: '写笔记',
                                    fontSize: 11,
                                    padH: 10,
                                    padV: 4,
                                    onTap: _showCommentDialog,
                                  ),
                                ),
                                const SizedBox(height: 8),
                                if ((d?.comments.isEmpty ?? true))
                                  const Text(
                                    '还没有评价或笔记，点右上角记录第一条。',
                                    style: TextStyle(fontSize: 12, color: AveraTokens.textFaint),
                                  )
                                else
                                  for (final c in d!.comments.take(6))
                                    Container(
                                      margin: const EdgeInsets.only(bottom: 8),
                                      padding: const EdgeInsets.all(12),
                                      decoration: BoxDecoration(
                                        color: pal.card,
                                        borderRadius: BorderRadius.circular(12),
                                        border: Border.all(color: AveraTokens.stroke),
                                      ),
                                      child: Column(
                                        crossAxisAlignment: CrossAxisAlignment.start,
                                        children: [
                                          Text(
                                            c.body,
                                            style: const TextStyle(
                                              fontSize: 12.5,
                                              color: AveraTokens.textDim,
                                              height: 1.45,
                                            ),
                                          ),
                                          const SizedBox(height: 6),
                                          Row(
                                            children: [
                                              Text(
                                                dateText(c.createdAt),
                                                style: const TextStyle(fontSize: 10, color: AveraTokens.textFaint),
                                              ),
                                              const Spacer(),
                                              if (c.mine)
                                                GestureDetector(
                                                  onTap: () async {
                                                    await app.api.deleteComment(d.item.canonicalKey, c.id);
                                                    _load();
                                                  },
                                                  child: const Text(
                                                    '删除',
                                                    style: TextStyle(fontSize: 10.5, color: AveraTokens.danger),
                                                  ),
                                                ),
                                            ],
                                          ),
                                        ],
                                      ),
                                    ),

                                // Similar Films Row
                                if (_similar.isNotEmpty) ...[
                                  const SizedBox(height: 18),
                                  const SectionHead(title: '相似推荐'),
                                  const SizedBox(height: 10),
                                  SizedBox(
                                    height: 214,
                                    child: ListView.separated(
                                      scrollDirection: Axis.horizontal,
                                      itemCount: _similar.length,
                                      separatorBuilder: (_, _) => const SizedBox(width: 10),
                                      itemBuilder: (_, i) => PosterCard(
                                        item: _similar[i],
                                        fixedWidth: 112,
                                        onTap: () => Navigator.of(context).push(
                                          MaterialPageRoute(
                                            builder: (_) => DetailPage(
                                              canonicalKey: _similar[i].canonicalKey,
                                              previewItem: _similar[i],
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                ],
                              ],
                            ),
                          ),
                        ],
                      ),

                      // Floating GlassBack over hero banner
                      Positioned(
                        top: top + 8,
                        left: 12,
                        child: const GlassBack(scrim: true),
                      ),
                    ],
                  ),
      ),
    );
  }
}

/// Visual Light-Novel Story Mode Reader (DESIGN_AI_EXPERIENCE.md §2).
class _StoryModeReaderPage extends StatelessWidget {
  const _StoryModeReaderPage({
    required this.title,
    required this.summary,
    required this.scenes,
    required this.stills,
    required this.onJumpMs,
  });

  final String title;
  final String summary;
  final List<Map<String, dynamic>> scenes;
  final List<String> stills;
  final ValueChanged<int> onJumpMs;

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(title: '视觉轻小说故事模式', subtitle: title),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(16, 4, 16, 36),
                children: [
                  Container(
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: pal.card,
                      borderRadius: BorderRadius.circular(14),
                      border: Border.all(color: AveraTokens.stroke),
                    ),
                    child: Text(
                      summary,
                      style: const TextStyle(fontSize: 13.5, height: 1.6, color: AveraTokens.textPrimary),
                    ),
                  ),
                  const SizedBox(height: 14),
                  if (scenes.isEmpty)
                    const AveraEmptyState(
                      icon: Icons.menu_book_outlined,
                      title: '暂无分幕剧本',
                      subtitle: '请先为本片生成字幕剧情章节。',
                    )
                  else
                    for (int i = 0; i < scenes.length; i++)
                      Container(
                        margin: const EdgeInsets.only(bottom: 14),
                        decoration: BoxDecoration(
                          color: pal.card,
                          borderRadius: BorderRadius.circular(16),
                          border: Border.all(color: AveraTokens.stroke),
                        ),
                        clipBehavior: Clip.antiAlias,
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            if (stills.isNotEmpty)
                              AspectRatio(
                                aspectRatio: 16 / 9,
                                child: AveraCachedImage(
                                  url: app.api.resolveUrl(stills[i % stills.length]),
                                ),
                              ),
                            Padding(
                              padding: const EdgeInsets.all(14),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      Expanded(
                                        child: Text(
                                          '${scenes[i]['title'] ?? "第 ${i + 1} 幕"}',
                                          style: TextStyle(
                                            fontSize: 14.5,
                                            fontWeight: FontWeight.bold,
                                            color: pal.ink,
                                          ),
                                        ),
                                      ),
                                      GlassCapsule(
                                        label: '空降 ${clock(((scenes[i]['start_ms'] as num?)?.toInt() ?? 0) / 1000)}',
                                        fontSize: 11,
                                        padH: 9,
                                        padV: 4,
                                        onTap: () => onJumpMs((scenes[i]['start_ms'] as num?)?.toInt() ?? 0),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(height: 6),
                                  Text(
                                    '${scenes[i]['narrative'] ?? scenes[i]['detail'] ?? ''}',
                                    style: const TextStyle(
                                      fontSize: 13,
                                      height: 1.55,
                                      color: AveraTokens.textPrimary,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ],
                        ),
                      ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
