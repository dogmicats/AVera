import 'dart:async';
import 'dart:ui';
import 'package:flutter/material.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';
import '../core/app_state.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../core/playback_bridge.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/glass_kit.dart';
import 'detail_page.dart';
import 'my_dramas.dart';

class _ShortsDramaVer {
  const _ShortsDramaVer({
    required this.itemId,
    required this.sourceId,
    required this.fileKey,
    required this.canonicalKey,
    required this.online,
    required this.position,
    required this.duration,
    required this.finished,
    required this.episodeLabel,
  });

  final int itemId;
  final int sourceId;
  final String fileKey;
  final String canonicalKey;
  final bool online;
  final double position;
  final double duration;
  final bool finished;
  final String episodeLabel;

  static _ShortsDramaVer? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final itemId = (raw['item_id'] as num?)?.toInt() ?? 0;
    final sourceId = (raw['source_id'] as num?)?.toInt() ?? 0;
    if (itemId <= 0 || sourceId <= 0) return null;
    final fk = '${raw['file_key'] ?? ''}'.trim();
    return _ShortsDramaVer(
      itemId: itemId,
      sourceId: sourceId,
      fileKey: fk.isNotEmpty ? fk : 'f$sourceId',
      canonicalKey: '${raw['canonical_key'] ?? ''}'.trim(),
      online: raw['online'] == true,
      position: (raw['position'] as num?)?.toDouble() ?? 0,
      duration: (raw['duration'] as num?)?.toDouble() ?? 0,
      finished: raw['finished'] == true,
      episodeLabel: '${raw['episode_label'] ?? ''}'.trim(),
    );
  }
}

class _ShortsDramaSummary {
  const _ShortsDramaSummary({
    required this.key,
    required this.title,
    required this.posterUrl,
    required this.following,
    required this.available,
    required this.resume,
    required this.next,
    required this.first,
    required this.episodes,
  });

  final String key;
  final String title;
  final String posterUrl;
  final bool following;
  final int available;
  final _ShortsDramaVer? resume;
  final _ShortsDramaVer? next;
  final _ShortsDramaVer? first;
  final List<ShortClip> episodes;
}

/// Unified 3-Mode Shorts Streaming Theater:
/// 1. `highlights` (长片高光): 0ms dual-slot preload highlight slicer + inline bilingual subtitles.
/// 2. `cn_clips` (国产小片): full-play short clips (<=5min or play_full), creator lock, single-clip loop.
/// 3. `drama` (短剧连刷): sequential binge player with live history sync & episode/drama switcher sheet.
class ShortsPage extends StatefulWidget {
  const ShortsPage({
    super.key,
    this.active = true,
    this.onClose,
    this.initialMode,
    this.initialDramaKey,
    this.initialCreatorId = 0,
    this.initialCreatorName = '',
  });

  final bool active;
  final VoidCallback? onClose;
  final String? initialMode;
  final String? initialDramaKey;
  final int initialCreatorId;
  final String initialCreatorName;

  @override
  State<ShortsPage> createState() => _ShortsPageState();
}

class _ShortsPageState extends State<ShortsPage> {
  final PageController _pageCtrl = PageController();
  late final List<Player> _players;
  late final List<VideoController> _controllers;
  final List<int> _slotClipIndex = [-1, -1];
  int _activeSlot = 0;

  String _mode = 'highlights'; // 'highlights' | 'cn_clips' | 'drama'
  bool _allowCloudHighlights = false;
  bool _cnAllowCloud = true;
  bool _loopSingle = false;
  bool _playFullCn = false;
  int _clipDurSec = 25;
  int _lockedCreatorId = 0;
  String _lockedCreatorName = '';

  List<_ShortsDramaSummary> _dramas = const [];
  String _activeDramaKey = '';
  final Set<String> _localFinishedKeys = <String>{};
  final Map<String, String> _resolvedStreamCache = <String, String>{};
  double _lastHistoryPosSec = -1;

  List<ShortClip> _clips = const [];
  int _currentIndex = 0;
  bool _loading = true;
  bool _muted = true;
  String _error = '';

  int _clipElapsedMs = 0;
  int _actualDurMs = 0;
  Timer? _tickTimer;
  bool _advancing = false;
  bool _heartBurst = false;

  @override
  void initState() {
    super.initState();
    final m = widget.initialMode;
    if (m == 'highlights' || m == 'cn_clips' || m == 'drama') {
      _mode = m!;
    }
    _activeDramaKey = widget.initialDramaKey ?? '';
    _lockedCreatorId = widget.initialCreatorId;
    _lockedCreatorName = widget.initialCreatorName;
    _players = [
      Player(configuration: const PlayerConfiguration(bufferSize: 16 * 1024 * 1024)),
      Player(configuration: const PlayerConfiguration(bufferSize: 16 * 1024 * 1024)),
    ];
    _controllers = [VideoController(_players[0]), VideoController(_players[1])];
    WidgetsBinding.instance.addPostFrameCallback((_) => _boot());
  }

  @override
  void didUpdateWidget(covariant ShortsPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.active != widget.active) {
      if (widget.active) {
        if (_clips.isNotEmpty) _players[_activeSlot].play();
      } else {
        _flushCurrentDramaProgress(finished: false);
        for (final p in _players) {
          p.pause();
        }
      }
    }
  }

  bool _isFullPlay(ShortClip clip) => clip.fullPlay || _mode == 'drama';

  String _doneKeyOf(ShortClip clip) => '${clip.id}:${clip.fileKey}';

  bool _isEpisodeDone(ShortClip clip) =>
      clip.finished || _localFinishedKeys.contains(_doneKeyOf(clip));

  _ShortsDramaSummary? get _activeDrama {
    for (final d in _dramas) {
      if (d.key == _activeDramaKey) return d;
    }
    return _dramas.isNotEmpty ? _dramas.first : null;
  }

  Future<void> _boot() async {
    final app = AveraAppScope.of(context);
    for (final p in _players) {
      await FrozenMpvConfig.applyTo(p);
      if (!mounted) return;
      await p.setVolume(0);
    }
    if (!mounted) return;

    if (_mode == 'highlights' && app.prefetchedShorts.isNotEmpty && !_allowCloudHighlights) {
      _clips = List<ShortClip>.from(app.prefetchedShorts);
      if (!mounted) return;
      setState(() => _loading = false);
      if (widget.active) await _activateIndex(0);
    } else {
      await _loadForMode();
    }
    if (!mounted) return;

    _tickTimer?.cancel();
    _tickTimer = Timer.periodic(const Duration(milliseconds: 200), (_) {
      if (!mounted) {
        _tickTimer?.cancel();
        return;
      }
      _onTick();
    });
  }

  void _flushCurrentDramaProgress({required bool finished}) {
    if (_mode != 'drama' || !mounted || _clips.isEmpty || _currentIndex >= _clips.length) {
      return;
    }
    final clip = _clips[_currentIndex];
    final app = AveraAppScope.of(context);
    final durSec = (_actualDurMs > 0 ? _actualDurMs : clip.durationMs) / 1000.0;
    final posSec = finished && durSec > 0 ? durSec : (_clipElapsedMs / 1000.0);
    if (!finished && posSec < 2.0) return;
    _lastHistoryPosSec = posSec;
    if (finished) {
      _localFinishedKeys.add(_doneKeyOf(clip));
    }
    unawaited(
      app.api
          .upsertHistory(
            canonicalKey: clip.canonicalKey,
            position: posSec,
            duration: durSec > 0 ? durSec : posSec,
            finished: finished,
            fileKey: clip.fileKey,
          )
          .catchError((_) {}),
    );
  }

  Future<void> _switchMode(String nextMode) async {
    if (nextMode == _mode) return;
    _flushCurrentDramaProgress(finished: false);
    for (final p in _players) {
      await p.pause();
    }
    if (!mounted) return;
    _slotClipIndex[0] = -1;
    _slotClipIndex[1] = -1;
    setState(() {
      _mode = nextMode;
      _loopSingle = false;
      _currentIndex = 0;
      _clips = const [];
      _error = '';
    });
    await _loadForMode();
  }

  Future<void> _loadForMode({bool append = false}) async {
    if (_mode == 'drama') {
      await _loadDramas();
      return;
    }
    await _loadFeed(append: append);
  }

  Future<void> _loadFeed({bool append = false}) async {
    final app = AveraAppScope.of(context);
    if (!append) {
      for (final p in _players) {
        await p.pause();
      }
      _slotClipIndex[0] = -1;
      _slotClipIndex[1] = -1;
      setState(() {
        _loading = true;
        _error = '';
      });
    }
    try {
      final extra = <String, String>{};
      if (_mode == 'cn_clips') {
        extra['mode'] = 'cn_clips';
        extra['allow_cloud'] = _cnAllowCloud ? 'true' : 'false';
        if (_lockedCreatorId > 0) extra['creator_id'] = '$_lockedCreatorId';
        if (_playFullCn) extra['play_full'] = 'true';
      } else {
        if (_allowCloudHighlights) extra['allow_cloud'] = 'true';
      }
      final fetched = await app.api.getShortsFeed(
        limit: _mode == 'cn_clips' ? 30 : 12,
        dur: _clipDurSec,
        extra: extra,
      );
      if (!mounted) return;
      setState(() {
        _clips = append ? [..._clips, ...fetched] : fetched;
        _loading = false;
        _error = fetched.isEmpty && _clips.isEmpty
            ? (_mode == 'cn_clips'
                ? (_lockedCreatorId > 0 ? '该创作者暂无可刷短片' : '当前范围下暂无国产小片')
                : '当前范围下暂无可刷片段')
            : '';
      });
      if (!append && _clips.isNotEmpty) {
        if (_pageCtrl.hasClients) _pageCtrl.jumpToPage(0);
        if (widget.active) await _activateIndex(0);
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = '加载片段流失败：$e';
      });
    }
  }

  Future<void> _loadDramas() async {
    final app = AveraAppScope.of(context);
    for (final p in _players) {
      await p.pause();
    }
    if (!mounted) return;
    _slotClipIndex[0] = -1;
    _slotClipIndex[1] = -1;
    setState(() {
      _loading = true;
      _error = '';
    });
    try {
      final raw = await app.api.getJson('/api/v1/short-dramas/library');
      if (!mounted || _mode != 'drama') return;
      final list = (raw['items'] as List?) ?? const [];
      final parsed = <_ShortsDramaSummary>[];
      for (final entry in list) {
        if (entry is! Map) continue;
        final key = '${entry['key'] ?? ''}'.trim();
        if (key.isEmpty) continue;
        final title = '${entry['title'] ?? ''}'.trim();
        final posterUrl = '${entry['poster_url'] ?? ''}'.trim();
        final resume = _ShortsDramaVer.fromJson(entry['resume']);
        final next = _ShortsDramaVer.fromJson(entry['next']);
        final first = _ShortsDramaVer.fromJson(entry['first']);
        final eps = <ShortClip>[];
        final rawEps = (entry['episodes'] as List?) ?? const [];
        for (final er in rawEps) {
          if (er is! Map) continue;
          final numVal = (er['number'] as num?)?.toInt() ?? 0;
          final label = '${er['label'] ?? ''}'.trim();
          final rawVers = (er['versions'] as List?) ?? const [];
          _ShortsDramaVer? chosen;
          for (final vr in rawVers) {
            final v = _ShortsDramaVer.fromJson(vr);
            if (v != null && v.online) {
              if (resume != null && v.itemId == resume.itemId && v.sourceId == resume.sourceId) {
                chosen = v;
                break;
              }
              chosen ??= v;
            }
          }
          if (chosen == null) continue;
          final epLabel = label.isNotEmpty
              ? label
              : (chosen.episodeLabel.isNotEmpty ? chosen.episodeLabel : '第 $numVal 集');
          eps.add(ShortClip(
            id: chosen.itemId,
            canonicalKey: chosen.canonicalKey.isNotEmpty ? chosen.canonicalKey : key,
            number: epLabel,
            title: '${title.isNotEmpty ? title : '未命名短剧'} · $epLabel',
            actor: title,
            sourceId: chosen.sourceId,
            startMs: chosen.position > 0 && !chosen.finished ? (chosen.position * 1000).round() : 0,
            durationMs: chosen.duration > 0 ? (chosen.duration * 1000).round() : 0,
            poster: posterUrl,
            cover: posterUrl,
            fileKey: chosen.fileKey,
            fullPlay: true,
            contentType: 'comic_3d',
            episodeLabel: epLabel,
            dramaKey: key,
            dramaTitle: title.isNotEmpty ? title : '未命名短剧',
            finished: chosen.finished,
          ));
        }
        if (eps.isEmpty) continue;
        parsed.add(_ShortsDramaSummary(
          key: key,
          title: title.isNotEmpty ? title : '未命名短剧',
          posterUrl: posterUrl,
          following: entry['following'] == true,
          available: (entry['available'] as num?)?.toInt() ?? eps.length,
          resume: resume,
          next: next,
          first: first,
          episodes: eps,
        ));
      }
      _dramas = parsed;
      if (parsed.isEmpty) {
        setState(() {
          _clips = const [];
          _loading = false;
          _error = '暂无可连刷的本地/云盘短剧';
        });
        return;
      }
      _ShortsDramaSummary picked = parsed.first;
      if (_activeDramaKey.isNotEmpty) {
        for (final d in parsed) {
          if (d.key == _activeDramaKey) {
            picked = d;
            break;
          }
        }
      } else {
        picked = parsed.firstWhere(
          (d) => d.resume != null && d.resume!.online,
          orElse: () => parsed.firstWhere(
            (d) => d.following,
            orElse: () => parsed.first,
          ),
        );
      }
      await _activateDrama(picked);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _clips = const [];
        _loading = false;
        _error = '加载短剧库失败：$e';
      });
    }
  }

  Future<void> _activateDrama(_ShortsDramaSummary drama) async {
    _flushCurrentDramaProgress(finished: false);
    for (final p in _players) {
      await p.pause();
    }
    _slotClipIndex[0] = -1;
    _slotClipIndex[1] = -1;
    int initIdx = 0;
    for (final target in [drama.resume, drama.next, drama.first]) {
      if (target == null) continue;
      final hit = drama.episodes.indexWhere(
        (e) => e.id == target.itemId && (e.fileKey.isEmpty || e.fileKey == target.fileKey),
      );
      if (hit >= 0) {
        initIdx = hit;
        break;
      }
    }
    setState(() {
      _activeDramaKey = drama.key;
      _clips = drama.episodes;
      _currentIndex = initIdx;
      _loading = false;
      _error = '';
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && _pageCtrl.hasClients) {
        _pageCtrl.jumpToPage(initIdx);
      }
    });
    if (widget.active && drama.episodes.isNotEmpty) {
      await _activateIndex(initIdx);
    }
  }

  Future<String> _resolveClipStreamUrl(AveraAppState app, ShortClip clip) async {
    final direct = clip.playDirect.isNotEmpty ? clip.playDirect : clip.playRemux;
    if (direct.isNotEmpty) return app.api.resolveUrl(direct);
    final cacheKey = '${clip.canonicalKey}:${clip.fileKey}:${clip.sourceId}';
    final cached = _resolvedStreamCache[cacheKey];
    if (cached != null && cached.isNotEmpty) return cached;
    if (clip.canonicalKey.isEmpty) return '';
    try {
      final detail = await app.api.getItemDetail(clip.canonicalKey);
      MediaSource? chosen;
      for (final s in detail.sources) {
        if ((clip.fileKey.isNotEmpty && s.fileKey == clip.fileKey) ||
            (clip.sourceId > 0 && s.id == clip.sourceId)) {
          chosen = s;
          break;
        }
      }
      chosen ??= detail.sources.isNotEmpty ? detail.sources.first : null;
      final rawUrl = chosen == null
          ? ''
          : (chosen.playDirect.isNotEmpty ? chosen.playDirect : chosen.playRemux);
      final resolved = rawUrl.isNotEmpty ? app.api.resolveUrl(rawUrl) : '';
      if (resolved.isNotEmpty) _resolvedStreamCache[cacheKey] = resolved;
      return resolved;
    } catch (_) {
      return '';
    }
  }

  Future<void> _activateIndex(int index) async {
    if (index < 0 || index >= _clips.length) return;
    final app = AveraAppScope.of(context);
    if (_mode == 'drama' && index != _currentIndex) {
      _flushCurrentDramaProgress(finished: false);
    }
    _advancing = false;
    final clip = _clips[index];
    _actualDurMs = clip.durationMs;
    _clipElapsedMs = _isFullPlay(clip) ? clip.startMs : 0;
    _lastHistoryPosSec = -1;

    final standby = _activeSlot ^ 1;
    if (_slotClipIndex[standby] == index) {
      await _players[_activeSlot].pause();
      if (!mounted) return;
      setState(() {
        _activeSlot = standby;
        _currentIndex = index;
      });
      await _players[_activeSlot].setVolume(_muted ? 0 : 100);
      await _players[_activeSlot].play();
    } else {
      await _players[standby].pause();
      if (!mounted) return;
      setState(() => _currentIndex = index);
      await _openIntoSlot(_activeSlot, index, autoPlay: widget.active);
    }

    if (index + 1 < _clips.length) {
      unawaited(_openIntoSlot(_activeSlot ^ 1, index + 1, autoPlay: false));
    }
    if (_mode != 'drama' && _lockedCreatorId == 0 && _clips.length - index <= 3) {
      unawaited(_loadFeed(append: true));
    }

    if (_mode != 'drama') {
      unawaited(
        app.api.sendShortsFeedback(clip.canonicalKey, 'view').catchError((_) {}),
      );
    }
  }

  Future<void> _openIntoSlot(int slot, int clipIndex, {required bool autoPlay}) async {
    final app = AveraAppScope.of(context);
    final clip = _clips[clipIndex];
    final url = await _resolveClipStreamUrl(app, clip);
    if (url.isEmpty || !mounted) return;
    _slotClipIndex[slot] = clipIndex;
    final headers = <String, String>{
      if (app.api.token.isNotEmpty) 'Authorization': 'Bearer ${app.api.token}',
    };
    await _players[slot].setVolume(autoPlay && !_muted ? 100 : 0);
    await _players[slot].open(
      Media(
        url,
        httpHeaders: headers,
        start: Duration(milliseconds: clip.startMs),
      ),
      play: autoPlay,
    );
  }

  void _onTick() {
    if (!mounted || !widget.active || _clips.isEmpty || _currentIndex >= _clips.length) return;
    final clip = _clips[_currentIndex];
    final p = _players[_activeSlot];
    final playerDurMs = p.state.duration.inMilliseconds;
    if (playerDurMs > 0 && (playerDurMs - _actualDurMs).abs() > 500) {
      _actualDurMs = playerDurMs;
    }

    final fullPlay = _isFullPlay(clip);
    final effectiveDurMs = fullPlay
        ? (_actualDurMs > 0 ? _actualDurMs : clip.durationMs)
        : (clip.durationMs > 0 ? clip.durationMs : 15000);

    if (fullPlay) {
      final posMs = p.state.position.inMilliseconds;
      if (p.state.playing && !p.state.buffering) {
        final nextPos = posMs >= 0 ? posMs : (_clipElapsedMs + 200);
        setState(() => _clipElapsedMs = effectiveDurMs > 0 ? nextPos.clamp(0, effectiveDurMs) : nextPos);
        if (_mode == 'drama' && nextPos >= 3000) {
          final posSec = nextPos / 1000.0;
          if (_lastHistoryPosSec < 0 || (posSec - _lastHistoryPosSec).abs() >= 8.0) {
            _flushCurrentDramaProgress(finished: false);
          }
        }
      }
      final reachedEnd = p.state.completed ||
          (effectiveDurMs > 2000 && posMs >= effectiveDurMs - 600 && !_advancing);
      if (reachedEnd && !_advancing) {
        if (_mode == 'cn_clips' && _loopSingle) {
          _clipElapsedMs = 0;
          p.seek(Duration.zero);
          p.play();
          return;
        }
        _advancing = true;
        if (_mode == 'drama') {
          _flushCurrentDramaProgress(finished: true);
          if (_currentIndex + 1 < _clips.length) {
            _pageCtrl.nextPage(
              duration: const Duration(milliseconds: 300),
              curve: Curves.easeOutCubic,
            );
          } else {
            _advancing = false;
            ScaffoldMessenger.of(context)
              ..hideCurrentSnackBar()
              ..showSnackBar(SnackBar(content: Text('《${_activeDrama?.title ?? '本剧'}》全集已刷完')));
          }
          return;
        }
        if (_currentIndex + 1 < _clips.length) {
          _pageCtrl.nextPage(
            duration: const Duration(milliseconds: 300),
            curve: Curves.easeOutCubic,
          );
        } else {
          _advancing = false;
          p.seek(Duration.zero);
        }
      }
      return;
    }

    if (!p.state.playing || p.state.buffering) return;
    final relMs = p.state.position.inMilliseconds - clip.startMs;
    final nextElapsed = relMs >= 0 ? relMs : (_clipElapsedMs + 200);
    setState(() => _clipElapsedMs = nextElapsed.clamp(0, effectiveDurMs));

    if (nextElapsed >= effectiveDurMs && !_advancing) {
      _advancing = true;
      if (_currentIndex + 1 < _clips.length) {
        _pageCtrl.nextPage(
          duration: const Duration(milliseconds: 300),
          curve: Curves.easeOutCubic,
        );
      } else {
        p.seek(Duration(milliseconds: clip.startMs));
        _clipElapsedMs = 0;
        _advancing = false;
      }
    }
  }

  String _activeCueText(ShortClip clip) {
    if (clip.hardsub || clip.cues.isEmpty) return '';
    final relMs = _isFullPlay(clip) ? (_clipElapsedMs - clip.startMs).clamp(0, 1 << 30) : _clipElapsedMs;
    for (final c in clip.cues) {
      if (relMs >= c.startMs && relMs <= c.endMs) {
        return c.text;
      }
    }
    return '';
  }

  @override
  void dispose() {
    _flushCurrentDramaProgress(finished: false);
    _tickTimer?.cancel();
    _pageCtrl.dispose();
    for (final p in _players) {
      p.stop();
      p.dispose();
    }
    super.dispose();
  }

  Widget _buildModeSwitcher(AveraPalette pal) {
    const tabs = [('highlights', '高光'), ('cn_clips', '小片'), ('drama', '短剧')];
    return Container(
      padding: const EdgeInsets.all(3),
      decoration: BoxDecoration(
        color: const Color(0x880B0B0F),
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: const Color(0x3DFFFFFF), width: 0.75),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          for (final (key, label) in tabs)
            GestureDetector(
              onTap: () => unawaited(_switchMode(key)),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                decoration: BoxDecoration(
                  color: _mode == key ? pal.accent.withValues(alpha: 0.34) : Colors.transparent,
                  borderRadius: BorderRadius.circular(14),
                ),
                child: Text(
                  label,
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: _mode == key ? FontWeight.w700 : FontWeight.w500,
                    color: _mode == key ? pal.ink : const Color(0xCCFFFFFF),
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }

  void _openEpisodesSheet(AveraPalette pal) {
    final drama = _activeDrama;
    if (drama == null) return;
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      isScrollControlled: true,
      builder: (ctx) => Container(
        constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(ctx).height * 0.68),
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 24),
        decoration: BoxDecoration(
          color: pal.bgRaised,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
          border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        drama.title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.bold,
                          color: AveraTokens.textPrimary,
                        ),
                      ),
                      Text(
                        '共 ${_clips.length} 集可连刷 · 播完自动连下一集',
                        style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                      ),
                    ],
                  ),
                ),
                IconButton(
                  onPressed: () => Navigator.of(ctx).pop(),
                  icon: const Icon(Icons.close_rounded, color: AveraTokens.textDim),
                ),
              ],
            ),
            const SizedBox(height: 12),
            Flexible(
              child: SingleChildScrollView(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        for (int i = 0; i < _clips.length; i++)
                          GestureDetector(
                            onTap: () {
                              Navigator.of(ctx).pop();
                              if (i != _currentIndex) {
                                _pageCtrl.jumpToPage(i);
                                unawaited(_activateIndex(i));
                              }
                            },
                            child: Container(
                              width: 78,
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
                              decoration: BoxDecoration(
                                color: i == _currentIndex
                                    ? pal.accent
                                    : (_isEpisodeDone(_clips[i])
                                        ? const Color(0x2618442C)
                                        : pal.card),
                                borderRadius: BorderRadius.circular(10),
                                border: Border.all(
                                  color: i == _currentIndex
                                      ? pal.ink
                                      : (_isEpisodeDone(_clips[i])
                                          ? const Color(0x558CE6B0)
                                          : AveraTokens.stroke),
                                  width: 0.75,
                                ),
                              ),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    _clips[i].episodeLabel.isNotEmpty
                                        ? _clips[i].episodeLabel
                                        : '第${i + 1}集',
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontSize: 11.5,
                                      fontWeight: FontWeight.w600,
                                      color: i == _currentIndex
                                          ? pal.onAccent
                                          : (_isEpisodeDone(_clips[i])
                                              ? const Color(0xFF8CE6B0)
                                              : AveraTokens.textPrimary),
                                    ),
                                  ),
                                  const SizedBox(height: 2),
                                  Text(
                                    i == _currentIndex
                                        ? '正在播'
                                        : (_isEpisodeDone(_clips[i])
                                            ? '已看'
                                            : (_clips[i].startMs > 0
                                                ? '续 ${clock(_clips[i].startSec)}'
                                                : '未看')),
                                    style: TextStyle(
                                      fontSize: 9.5,
                                      color: i == _currentIndex
                                          ? const Color(0xE6FFFFFF)
                                          : AveraTokens.textFaint,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                      ],
                    ),
                    if (_dramas.length > 1) ...[
                      const SizedBox(height: 16),
                      Text(
                        '切换其他短剧（${_dramas.length} 部）',
                        style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                          color: AveraTokens.textDim,
                        ),
                      ),
                      const SizedBox(height: 8),
                      for (final d in _dramas)
                        Padding(
                          padding: const EdgeInsets.only(bottom: 6),
                          child: ListTile(
                            dense: true,
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(12),
                              side: BorderSide(
                                color: d.key == _activeDramaKey
                                    ? pal.ink.withValues(alpha: 0.5)
                                    : AveraTokens.stroke,
                                width: 0.75,
                              ),
                            ),
                            tileColor: d.key == _activeDramaKey ? pal.soft : pal.card,
                            title: Text(
                              d.title,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.w600,
                                color: d.key == _activeDramaKey
                                    ? pal.ink
                                    : AveraTokens.textPrimary,
                              ),
                            ),
                            trailing: Text(
                              '${d.available} 集',
                              style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                            ),
                            onTap: () {
                              Navigator.of(ctx).pop();
                              if (d.key != _activeDramaKey) {
                                unawaited(_activateDrama(d));
                              }
                            },
                          ),
                        ),
                    ],
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final topPad = MediaQuery.paddingOf(context).top + 10;

    return Scaffold(
      backgroundColor: Colors.black,
      body: Stack(
        children: [
          if (_loading)
            Center(child: CircularProgressIndicator(color: pal.accent))
          else if (_clips.isEmpty)
            Center(
              child: AveraEmptyState(
                icon: _mode == 'drama' ? Icons.live_tv_rounded : Icons.bolt_rounded,
                title: _error.isNotEmpty
                    ? _error
                    : (_mode == 'drama'
                        ? '暂无可连刷短剧'
                        : (_mode == 'cn_clips' ? '暂无可刷国产小片' : '还没有可刷的片段')),
                subtitle: _mode == 'drama'
                    ? '已入库并在线的短剧会自动按集连播。'
                    : (_mode == 'cn_clips'
                        ? '可在范围设置开启云盘片源，或取消创作者锁定。'
                        : '点击左上角 ⋯ 可开启「包含云盘片源」或刷新。'),
                actionLabel: _mode == 'drama'
                    ? '去我的短剧'
                    : (_mode == 'cn_clips' && _lockedCreatorId > 0 ? '取消创作者锁定' : '重新加载'),
                onAction: () {
                  if (_mode == 'drama') {
                    Navigator.of(context).push(
                      MaterialPageRoute(builder: (_) => const MyDramasPage()),
                    );
                  } else if (_mode == 'cn_clips' && _lockedCreatorId > 0) {
                    setState(() {
                      _lockedCreatorId = 0;
                      _lockedCreatorName = '';
                    });
                    unawaited(_loadFeed());
                  } else {
                    unawaited(_loadForMode());
                  }
                },
              ),
            )
          else
            PageView.builder(
              controller: _pageCtrl,
              scrollDirection: Axis.vertical,
              itemCount: _clips.length,
              onPageChanged: (i) => _activateIndex(i),
              itemBuilder: (ctx, i) => _buildClipPage(ctx, app, pal, _clips[i], i),
            ),

          // Top floating bar: Back / Scope / 3-Mode Switcher / Mode-specific quick action
          Positioned(
            top: topPad,
            left: 14,
            right: 14,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  children: [
                    if (widget.onClose != null) ...[
                      GlassBack(scrim: true, onTap: widget.onClose),
                      const SizedBox(width: 6),
                    ],
                    GlassCapsule(
                      label: '⋯',
                      fontSize: 16,
                      padH: 12,
                      padV: 5,
                      radius: 17,
                      tint: const Color(0x550B0B0F),
                      onTap: () {
                        if (_mode == 'drama') {
                          _openEpisodesSheet(pal);
                        } else {
                          _openShortsScopeSheet(app);
                        }
                      },
                    ),
                    const SizedBox(width: 8),
                    _buildModeSwitcher(pal),
                    const Spacer(),
                    if (_mode == 'cn_clips')
                      GlassCapsule(
                        label: _loopSingle ? '循环中' : '循环',
                        active: _loopSingle,
                        fontSize: 11.5,
                        padH: 10,
                        padV: 6,
                        radius: 16,
                        tint: const Color(0x550B0B0F),
                        onTap: () => setState(() => _loopSingle = !_loopSingle),
                      )
                    else if (_mode == 'drama' && _dramas.length > 1)
                      GlassCapsule(
                        label: '换剧',
                        active: true,
                        fontSize: 11.5,
                        padH: 10,
                        padV: 6,
                        radius: 16,
                        tint: const Color(0x550B0B0F),
                        onTap: () {
                          final idx = _dramas.indexWhere((d) => d.key == _activeDramaKey);
                          final next = _dramas[(idx + 1) % _dramas.length];
                          unawaited(_activateDrama(next));
                        },
                      ),
                  ],
                ),
                if (_mode == 'cn_clips') ...[
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      if (_lockedCreatorId > 0)
                        GlassCapsule(
                          label: '只刷: ${_lockedCreatorName.isNotEmpty ? _lockedCreatorName : '创作者'} ×',
                          active: true,
                          fontSize: 11,
                          padH: 10,
                          padV: 4,
                          radius: 14,
                          onTap: () {
                            setState(() {
                              _lockedCreatorId = 0;
                              _lockedCreatorName = '';
                            });
                            unawaited(_loadFeed());
                          },
                        ),
                      GlassCapsule(
                        label: _playFullCn ? '超5分也完整播' : '超5分高光切',
                        active: _playFullCn,
                        fontSize: 11,
                        padH: 10,
                        padV: 4,
                        radius: 14,
                        tint: const Color(0x550B0B0F),
                        onTap: () {
                          setState(() => _playFullCn = !_playFullCn);
                          unawaited(_loadFeed());
                        },
                      ),
                    ],
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }

  void _openShortsScopeSheet(AveraAppState app) {
    final pal = AveraThemeScope.paletteOf(context);
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.transparent,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setSheetState) => Container(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          decoration: BoxDecoration(
            color: pal.bgRaised,
            borderRadius: const BorderRadius.vertical(top: Radius.circular(18)),
            border: Border.all(color: AveraTokens.strokeHi, width: 0.75),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                _mode == 'cn_clips' ? '国产小片范围与外观' : '刷一刷范围与外观',
                style: const TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.bold,
                  color: AveraTokens.textPrimary,
                ),
              ),
              const SizedBox(height: 10),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                activeThumbColor: pal.accent,
                title: const Text('包含云盘片源', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                subtitle: Text(
                  _mode == 'cn_clips' ? '国产小片推荐开启，关闭则仅刷本地' : '关闭时仅刷本地极速片源',
                  style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                ),
                value: _mode == 'cn_clips' ? _cnAllowCloud : _allowCloudHighlights,
                onChanged: (v) {
                  setSheetState(() {});
                  setState(() {
                    if (_mode == 'cn_clips') {
                      _cnAllowCloud = v;
                    } else {
                      _allowCloudHighlights = v;
                    }
                  });
                  Navigator.of(ctx).pop();
                  unawaited(_loadFeed());
                },
              ),
              if (_mode == 'highlights') ...[
                const SizedBox(height: 4),
                Row(
                  children: [
                    const Text('每段试刷时长', style: TextStyle(fontSize: 12.5, color: AveraTokens.textDim)),
                    const Spacer(),
                    for (final sec in [15, 25, 45]) ...[
                      GlassCapsule(
                        label: '${sec}s',
                        active: _clipDurSec == sec,
                        fontSize: 11.5,
                        padH: 10,
                        padV: 5,
                        onTap: () {
                          setState(() => _clipDurSec = sec);
                          Navigator.of(ctx).pop();
                          unawaited(_loadFeed());
                        },
                      ),
                      const SizedBox(width: 6),
                    ],
                  ],
                ),
                const SizedBox(height: 8),
              ],
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                activeThumbColor: pal.accent,
                title: const Text('海报微模糊底图', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                subtitle: const Text('关闭则使用纯黑影院背景', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                value: app.shortsPosterBg,
                onChanged: (v) {
                  app.setShortsPosterBg(v);
                  Navigator.of(ctx).pop();
                },
              ),
              const SizedBox(height: 6),
              GlassCapsule(
                label: '换一批片段',
                active: true,
                onTap: () {
                  Navigator.of(ctx).pop();
                  unawaited(_loadFeed());
                },
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildClipPage(
    BuildContext context,
    AveraAppState app,
    AveraPalette pal,
    ShortClip clip,
    int index,
  ) {
    final isCurrent = index == _currentIndex;
    final slot = isCurrent ? _activeSlot : (_slotClipIndex[_activeSlot ^ 1] == index ? (_activeSlot ^ 1) : -1);
    final liked = app.shortsLikes.contains(clip.canonicalKey);
    final cueText = isCurrent ? _activeCueText(clip) : '';
    final coverUrl = app.api.resolveUrl(clip.cover.isNotEmpty ? clip.cover : clip.poster);
    final fullPlay = _isFullPlay(clip);
    final effectiveDurMs = fullPlay
        ? (isCurrent && _actualDurMs > 0 ? _actualDurMs : clip.durationMs)
        : (clip.durationMs > 0 ? clip.durationMs : 15000);
    final progress = effectiveDurMs > 0 ? (_clipElapsedMs / effectiveDurMs).clamp(0.0, 1.0) : 0.0;

    return GestureDetector(
      onDoubleTap: () {
        if (!liked) app.toggleShortsLike(clip.canonicalKey);
        setState(() => _heartBurst = true);
        Timer(const Duration(milliseconds: 650), () {
          if (mounted) setState(() => _heartBurst = false);
        });
      },
      onTap: () {
        if (isCurrent) _players[_activeSlot].playOrPause();
      },
      child: Stack(
        fit: StackFit.expand,
        children: [
          if (app.shortsPosterBg && coverUrl.isNotEmpty)
            Positioned.fill(
              child: ImageFiltered(
                imageFilter: ImageFilter.blur(sigmaX: 28, sigmaY: 28),
                child: Opacity(
                  opacity: 0.34,
                  child: AveraCachedImage(url: coverUrl, fit: BoxFit.cover),
                ),
              ),
            )
          else
            const ColoredBox(color: Colors.black),

          Center(
            child: AspectRatio(
              aspectRatio: 16 / 9,
              child: slot >= 0
                  ? Video(
                      controller: _controllers[slot],
                      controls: NoVideoControls,
                      fit: BoxFit.contain,
                    )
                  : AveraCachedImage(url: coverUrl, fit: BoxFit.cover),
            ),
          ),

          if (cueText.isNotEmpty)
            Positioned(
              left: 20,
              right: 76,
              bottom: 196,
              child: Center(
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                  decoration: BoxDecoration(
                    color: const Color(0x990B0B0F),
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Text(
                    cueText,
                    textAlign: TextAlign.center,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 14,
                      height: 1.35,
                      color: Colors.white,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                ),
              ),
            ),

          if (_heartBurst && isCurrent)
            Center(
              child: Icon(
                Icons.favorite_rounded,
                size: 84,
                color: pal.accent.withValues(alpha: 0.9),
              ),
            ),

          Positioned(
            right: 12,
            bottom: 112,
            child: Column(
              children: [
                if (_mode != 'drama' && clip.actor.isNotEmpty) ...[
                  Container(
                    width: 50,
                    height: 50,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: const Color(0x40FFFFFF),
                      border: Border.all(color: const Color(0xE6FFFFFF), width: 1.5),
                      boxShadow: const [
                        BoxShadow(color: Color(0x80000000), blurRadius: 12, offset: Offset(0, 3)),
                      ],
                    ),
                    clipBehavior: Clip.antiAlias,
                    child: clip.actorImg.isNotEmpty
                        ? AveraCachedImage(url: app.api.resolveUrl(clip.actorImg))
                        : Center(
                            child: Text(
                              clip.actor.substring(0, 1),
                              style: const TextStyle(
                                fontSize: 20,
                                fontWeight: FontWeight.w500,
                                color: Colors.white,
                              ),
                            ),
                          ),
                  ),
                  const SizedBox(height: 16),
                ],
                if (_mode != 'drama') ...[
                  GestureDetector(
                    onTap: () {
                      app.toggleShortsLike(clip.canonicalKey);
                      unawaited(
                        app.api
                            .sendShortsFeedback(clip.canonicalKey, liked ? 'unlike' : 'like')
                            .catchError((_) {}),
                      );
                    },
                    child: Container(
                      width: 46,
                      height: 46,
                      alignment: Alignment.center,
                      decoration: BoxDecoration(
                        shape: BoxShape.circle,
                        color: liked ? const Color(0x33FF5E8A) : const Color(0x2E000000),
                        border: Border.all(
                          color: liked ? const Color(0x80FF6B94) : const Color(0x3DFFFFFF),
                          width: 0.75,
                        ),
                        boxShadow: [
                          BoxShadow(
                            color: liked ? const Color(0x66FF4D7D) : const Color(0x66000000),
                            blurRadius: 14,
                            offset: const Offset(0, 3),
                          ),
                        ],
                      ),
                      child: AnimatedScale(
                        scale: liked ? 1.15 : 1.0,
                        duration: const Duration(milliseconds: 220),
                        curve: Curves.easeOutBack,
                        child: Icon(
                          liked ? Icons.favorite_rounded : Icons.favorite_border_rounded,
                          size: 26,
                          color: liked ? const Color(0xFFFF5E8A) : Colors.white,
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(height: 14),
                ],
                GlassIconButton(
                  icon: _muted ? Icons.volume_off_rounded : Icons.volume_up_rounded,
                  active: !_muted,
                  size: 42,
                  iconSize: 20,
                  radius: 21,
                  scrim: true,
                  onTap: () {
                    setState(() => _muted = !_muted);
                    _players[_activeSlot].setVolume(_muted ? 0 : 100);
                  },
                ),
                const SizedBox(height: 14),
                if (_mode == 'drama')
                  GlassIconButton(
                    icon: Icons.format_list_numbered_rounded,
                    size: 42,
                    iconSize: 21,
                    radius: 21,
                    scrim: true,
                    onTap: () => _openEpisodesSheet(pal),
                  )
                else
                  GlassIconButton(
                    icon: Icons.play_circle_outline_rounded,
                    size: 42,
                    iconSize: 21,
                    radius: 21,
                    scrim: true,
                    onTap: () {
                      _players[_activeSlot].pause();
                      Navigator.of(context).push(
                        MaterialPageRoute(
                          builder: (_) => DetailPage(
                            canonicalKey: clip.canonicalKey,
                            initialStartSec: fullPlay ? (_clipElapsedMs / 1000.0) : clip.startSec,
                            autoPlayOnEnter: true,
                          ),
                        ),
                      );
                    },
                  ),
              ],
            ),
          ),

          Positioned(
            left: 16,
            right: 74,
            bottom: 92,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Wrap(
                  spacing: 6,
                  runSpacing: 4,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2.5),
                      decoration: BoxDecoration(
                        color: pal.accent.withValues(alpha: 0.28),
                        borderRadius: BorderRadius.circular(6),
                      ),
                      child: Text(
                        _mode == 'drama'
                            ? (clip.episodeLabel.isNotEmpty ? clip.episodeLabel : '第${index + 1}集')
                            : (clip.number.isNotEmpty ? clip.number : clip.canonicalKey),
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                          color: pal.ink,
                        ),
                      ),
                    ),
                    if (fullPlay && _mode != 'drama')
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2.5),
                        decoration: BoxDecoration(
                          color: const Color(0x33103824),
                          borderRadius: BorderRadius.circular(6),
                          border: Border.all(color: const Color(0x668CE6B0), width: 0.6),
                        ),
                        child: const Text(
                          '完整播',
                          style: TextStyle(fontSize: 10, color: Color(0xFF8CE6B0)),
                        ),
                      ),
                    if (_mode == 'cn_clips' && clip.actorId > 0)
                      GestureDetector(
                        onTap: () {
                          setState(() {
                            if (_lockedCreatorId == clip.actorId) {
                              _lockedCreatorId = 0;
                              _lockedCreatorName = '';
                            } else {
                              _lockedCreatorId = clip.actorId;
                              _lockedCreatorName = clip.actor;
                            }
                          });
                          unawaited(_loadFeed());
                        },
                        child: Container(
                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2.5),
                          decoration: BoxDecoration(
                            color: _lockedCreatorId == clip.actorId
                                ? pal.accent
                                : pal.accent.withValues(alpha: 0.22),
                            borderRadius: BorderRadius.circular(10),
                          ),
                          child: Text(
                            _lockedCreatorId == clip.actorId ? '取消只刷她' : '只刷她',
                            style: TextStyle(
                              fontSize: 10.5,
                              fontWeight: FontWeight.w600,
                              color: _lockedCreatorId == clip.actorId ? pal.onAccent : pal.ink,
                            ),
                          ),
                        ),
                      ),
                    if (_mode == 'drama')
                      GestureDetector(
                        onTap: () => _openEpisodesSheet(pal),
                        child: Container(
                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2.5),
                          decoration: BoxDecoration(
                            color: pal.accent.withValues(alpha: 0.25),
                            borderRadius: BorderRadius.circular(10),
                          ),
                          child: Text(
                            '选集 ${index + 1}/${_clips.length}',
                            style: TextStyle(
                              fontSize: 10.5,
                              fontWeight: FontWeight.w600,
                              color: pal.ink,
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
                const SizedBox(height: 6),
                Text(
                  clip.title.isNotEmpty ? clip.title : clip.number,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.bold,
                    color: AveraTokens.textPrimary,
                    shadows: kPillTextShadows,
                  ),
                ),
                if (clip.chapterTitle.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(
                    clip.chapterTitle,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                  ),
                ],
                const SizedBox(height: 10),
                Row(
                  children: [
                    Text(
                      '${clock((isCurrent ? _clipElapsedMs : 0) / 1000.0)} / ${effectiveDurMs > 0 ? clock(effectiveDurMs / 1000.0) : '完整播'}',
                      style: const TextStyle(
                        fontSize: 11,
                        color: Color(0xE6FFFFFF),
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                    const Spacer(),
                    Text(
                      fullPlay
                          ? (_mode == 'drama' ? '播完自动下一集' : (_loopSingle ? '单条循环中' : '完整连播'))
                          : '原片 ${clock(clip.startSec)}',
                      style: const TextStyle(
                        fontSize: 10,
                        color: Color(0x8CFFFFFF),
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 5),
                ClipRRect(
                  borderRadius: BorderRadius.circular(2),
                  child: LinearProgressIndicator(
                    value: isCurrent ? progress : 0,
                    minHeight: 3,
                    color: AveraTokens.gold,
                    backgroundColor: const Color(0x4DFFFFFF),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
