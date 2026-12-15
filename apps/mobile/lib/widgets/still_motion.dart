import 'dart:async';
import 'dart:typed_data';
import 'package:http/http.dart' as http;

import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import '../core/experience_focus.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

String pickStillLiveUrl(String? liveCoverWide, String? liveCover) {
  final wide = (liveCoverWide ?? '').trim();
  if (wide.isNotEmpty) return wide;
  return (liveCover ?? '').trim();
}

/// Same spacing as HarmonyOS `StillMotion.ets`. Signed URLs are opaque.
List<String> spacedStillMotion(List<String> urls, List<String> workKeys) {
  final result = List<String>.filled(urls.length, '', growable: false);
  var first = -1;
  for (var i = 0; i < urls.length; i++) {
    if (urls[i].isNotEmpty && first <= 0) {
      first = i;
    }
  }
  if (first < 0) {
    return result;
  }
  result[first] = urls[first];
  if (urls.length < 4) {
    return result;
  }
  String keyAt(int index) =>
      index >= 0 && index < workKeys.length ? workKeys[index] : '';
  final firstUrl = urls[first];
  final firstKey = keyAt(first);
  for (var gap = 3; gap >= 2; gap--) {
    for (var i = first + gap; i < urls.length; i++) {
      if (urls[i].isNotEmpty &&
          urls[i] != firstUrl &&
          keyAt(i) != firstKey) {
        result[i] = urls[i];
        return result;
      }
    }
  }
  if (first >= 2 &&
      urls[0].isNotEmpty &&
      urls[0] != firstUrl &&
      keyAt(0) != firstKey) {
    result[0] = urls[0];
  }
  return result;
}

/// Advance in reading order. Never show the same clip twice in one beat.
/// Phones have room for one clip. Tablets can start a second, non-adjacent
/// work midway through the first clip. A single clip rests before replay.
List<String> actorMotionBeat(List<String> urls, List<String> works, int beat,
    {required bool wide}) {
  final result = List.filled(urls.length, '');
  final seen = <String>{};
  final keys = <String>{};
  final pool = <int>[];
  for (var i = 0; i < urls.length; i++) {
    final url = urls[i];
    final key = i < works.length ? works[i] : '';
    if (url.isEmpty || seen.contains(url) || (key.isNotEmpty && !keys.add(key))) continue;
    seen.add(url);
    pool.add(i);
  }
  if (pool.isEmpty) return result;
  if (pool.length == 1) {
    if (beat % 3 != 2) result[pool.first] = urls[pool.first];
    return result;
  }
  final first = pool[(beat ~/ 2) % pool.length];
  result[first] = urls[first];
  if (wide && pool.length > 3 && beat > 0) {
    final start = (beat - 1) ~/ 2;
    final a = pool[start % pool.length], b = pool[(start + 1) % pool.length];
    final other = pool[(start + 3) % pool.length];
    if ((other - a).abs() >= 2 && (other - b).abs() >= 2) {
      result[other] = urls[other];
    }
  }
  return result;
}

/// Hold only compressed previews for this wall. A one-play image decoder
/// is disposed on its final frame, so each turn needs a new MemoryImage key.
class ActorPreviewCache {
  ActorPreviewCache({http.Client? client, this.maxBytes = 16 * 1024 * 1024})
      : _client = client ?? http.Client();

  final http.Client _client;
  final int maxBytes;
  final _images = <String, Uint8List>{};
  final _fetching = <String, Future<Uint8List>>{};
  int _size = 0;
  bool _closed = false;

  Future<Uint8List> _load(String url) async {
    const time = Duration(seconds: 8);
    final reply = await _client.send(http.Request('GET', Uri.parse(url))).timeout(time);
    final buffer = BytesBuilder(copy: false);
    await for (final part in reply.stream.timeout(time)) {
      if (_closed || reply.statusCode != 200 || buffer.length + part.length > maxBytes) {
        throw const FormatException('Preview unavailable');
      }
      buffer.add(part);
    }
    if (_closed || buffer.isEmpty) throw const FormatException('Empty preview');
    final data = buffer.takeBytes();
    while (_size + data.length > maxBytes && _images.isNotEmpty) {
      _size -= _images.remove(_images.keys.first)!.length;
    }
    _images[url] = data;
    _size += data.length;
    return data;
  }

  Future<Uint8List> replay(String url) async {
    if (_closed) throw StateError('Closed');
    final hit = _images.remove(url);
    if (hit != null) {
      _images[url] = hit;
      return Uint8List.sublistView(hit);
    }
    final bytes = await (_fetching[url] ??= _load(url).whenComplete(() {
      _fetching.remove(url);
    }));
    return Uint8List.sublistView(bytes);
  }

  void close() {
    _closed = true;
    _client.close();
    _images.clear();
    _size = 0;
  }
}

class _WallClip extends StatefulWidget {
  const _WallClip({super.key, required this.cache, required this.url, required this.fit, required this.onError});

  final ActorPreviewCache cache;
  final String url;
  final BoxFit fit;
  final VoidCallback onError;

  @override
  State<_WallClip> createState() => _WallClipState();
}

class _WallClipState extends State<_WallClip> {
  MemoryImage? _provider;

  @override
  void initState() {
    super.initState();
    _open();
  }

  Future<void> _open() async {
    try {
      final data = await widget.cache.replay(widget.url);
      if (mounted) setState(() => _provider = MemoryImage(data));
    } catch (_) {
      if (mounted) widget.onError();
    }
  }

  @override
  void dispose() {
    if (_provider != null) PaintingBinding.instance.imageCache.evict(_provider!);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final src = _provider;
    if (src == null) return const SizedBox.shrink();
    return Image(
      image: src, fit: widget.fit,
      errorBuilder: (_, _, _) {
        widget.onError();
        return const SizedBox.shrink();
      },
    );
  }
}

class ActorWallMotion extends StatefulWidget {
  const ActorWallMotion({
    super.key,
    required this.urls,
    required this.works,
    required this.enabled,
    required this.builder,
  });

  final List<String> urls;
  final List<String> works;
  final bool enabled;
  final Widget Function(List<String>) builder;

  @override
  State<ActorWallMotion> createState() => _ActorWallMotionState();
}

class _ActorWallMotionState extends State<ActorWallMotion> with WidgetsBindingObserver {
  final previews = ActorPreviewCache();
  Timer? _timer;
  int _beat = 0;
  bool _foreground = true;
  bool _enabled = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _foreground = isAppLifecycleForeground(WidgetsBinding.instance.lifecycleState);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (!mounted) return;
    setState(() {
      _foreground = isAppLifecycleForeground(state);
      _sync();
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
  }

  @override
  void didUpdateWidget(covariant ActorWallMotion oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.urls != widget.urls) _beat = 0;
    _sync();
  }

  void _sync() {
    _enabled = widget.enabled && _foreground && TickerMode.of(context) &&
        !(MediaQuery.maybeDisableAnimationsOf(context) ?? false) &&
        widget.urls.any((url) => url.isNotEmpty);
    if (!_enabled) {
      _timer?.cancel();
      _timer = null;
      _beat = 0;
      return;
    }
    _timer ??= Timer.periodic(const Duration(milliseconds: 4400), (_) {
      if (!mounted || !_enabled || !_StillMotionImageState._measureInViewport(context, minFraction: .01)) return;
      setState(() => _beat++);
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    previews.close();
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.builder(_enabled
      ? actorMotionBeat(widget.urls, widget.works, _beat, wide: MediaQuery.sizeOf(context).width >= 768)
      : const []);
}

bool isAppLifecycleForeground(AppLifecycleState? state) =>
    state == null || state == AppLifecycleState.resumed;

/// Renders a cached static image with an optional uncached `Image.network` live
/// overlay that mounts only when static frame is ready, visible in viewport,
/// foregrounded, unobstructed, and motion is allowed.
class StillMotionImage extends StatefulWidget {
  const StillMotionImage({
    super.key,
    required this.staticUrl,
    this.liveUrl = '',
    this.liveActive = false,
    this.fit = BoxFit.cover,
    this.onStaticError,
    this.onLiveError,
    this.fallback,
  });

  final String staticUrl;
  final String liveUrl;
  final bool liveActive;
  final BoxFit fit;
  final VoidCallback? onStaticError;
  final ValueChanged<String>? onLiveError;
  // Actor portraits may exist without a photo. A monogram is a usable base layer.
  final Widget? fallback;

  @override
  State<StillMotionImage> createState() => _StillMotionImageState();
}

class _StillMotionImageState extends State<StillMotionImage>
    with WidgetsBindingObserver {
  bool _staticLoaded = false;
  bool _staticLoadedScheduled = false;
  bool _staticErrorReported = false;
  String _failedLiveUrl = '';
  bool _liveErrorScheduled = false;
  bool _inViewport = false;
  bool _viewportCheckScheduled = false;
  bool _observerAttached = false;
  AppLifecycleState? _lifecycleState;
  ScrollPosition? _scrollPosition;

  bool get _hasLive => widget.liveUrl.isNotEmpty;

  @override
  void initState() {
    super.initState();
    _syncObserver();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _syncScrollListener();
    if (_hasLive) {
      _scheduleViewportCheck();
    }
  }

  @override
  void didUpdateWidget(covariant StillMotionImage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.staticUrl != widget.staticUrl) {
      _staticLoaded = false;
      _staticLoadedScheduled = false;
      _staticErrorReported = false;
    }
    if (oldWidget.liveUrl != widget.liveUrl) {
      _failedLiveUrl = '';
      _liveErrorScheduled = false;
      if (!_hasLive) {
        _inViewport = false;
      }
      _syncObserver();
      _syncScrollListener();
    }
    if (_hasLive && (widget.liveActive || !oldWidget.liveActive)) {
      _scheduleViewportCheck();
    }
  }

  @override
  void dispose() {
    _detachScrollListener();
    _detachObserver();
    super.dispose();
  }

  void _syncObserver() {
    if (_hasLive) {
      if (!_observerAttached) {
        final binding = WidgetsBinding.instance;
        binding.addObserver(this);
        _lifecycleState = binding.lifecycleState;
        _observerAttached = true;
      }
    } else {
      _detachObserver();
    }
  }

  void _detachObserver() {
    if (!_observerAttached) return;
    WidgetsBinding.instance.removeObserver(this);
    _observerAttached = false;
  }

  void _syncScrollListener() {
    final nextPos = _hasLive ? Scrollable.maybeOf(context)?.position : null;
    if (identical(_scrollPosition, nextPos)) return;
    _scrollPosition?.removeListener(_onScroll);
    _scrollPosition = nextPos;
    _scrollPosition?.addListener(_onScroll);
  }

  void _detachScrollListener() {
    _scrollPosition?.removeListener(_onScroll);
    _scrollPosition = null;
  }

  void _onScroll() {
    if (_hasLive) {
      _scheduleViewportCheck();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (_lifecycleState == state) return;
    _lifecycleState = state;
    if (!mounted) return;
    setState(() {});
    if (_hasLive && isAppLifecycleForeground(state)) {
      _scheduleViewportCheck();
    }
  }

  @override
  void didChangeMetrics() {
    if (_hasLive) {
      _scheduleViewportCheck();
    }
  }

  void _scheduleViewportCheck() {
    if (_viewportCheckScheduled || !_hasLive) return;
    _viewportCheckScheduled = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _viewportCheckScheduled = false;
      if (!mounted || !_hasLive) return;
      final vis = _measureInViewport(context);
      if (vis != _inViewport) {
        setState(() => _inViewport = vis);
      }
    });
  }

  void _markStaticLoaded() {
    if (_staticLoaded || _staticLoadedScheduled) return;
    _staticLoadedScheduled = true;
    final currentUrl = widget.staticUrl;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _staticLoadedScheduled = false;
      if (!mounted || widget.staticUrl != currentUrl) return;
      setState(() => _staticLoaded = true);
      if (_hasLive) {
        _scheduleViewportCheck();
      }
    });
  }

  void _reportStaticError() {
    if (_staticErrorReported) return;
    _staticErrorReported = true;
    final currentUrl = widget.staticUrl;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || widget.staticUrl != currentUrl) return;
      if (_staticLoaded) {
        setState(() => _staticLoaded = false);
      }
      widget.onStaticError?.call();
    });
  }

  void _markLiveFailed(String url) {
    if (url.isEmpty || _failedLiveUrl == url || _liveErrorScheduled) return;
    _liveErrorScheduled = true;
    PaintingBinding.instance.imageCache.evict(NetworkImage(url));
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _liveErrorScheduled = false;
      if (!mounted || widget.liveUrl != url) return;
      setState(() => _failedLiveUrl = url);
      widget.onLiveError?.call(url);
    });
  }

  bool _canShowLive(BuildContext context) {
    if (!_hasLive) return false;
    final reduceMotion = MediaQuery.maybeDisableAnimationsOf(context) ??
        WidgetsBinding.instance.platformDispatcher.accessibilityFeatures.disableAnimations;
    final routeCurrent = ModalRoute.of(context)?.isCurrent ?? true;
    final occluded = ExperienceFocusBoundary.isOccludedOf(context);
    final tickerEnabled = TickerMode.of(context);
    if (!widget.liveActive ||
        (!_staticLoaded && widget.fallback == null) ||
        !_inViewport ||
        _failedLiveUrl == widget.liveUrl) {
      return false;
    }
    return isAppLifecycleForeground(_lifecycleState) &&
        !reduceMotion &&
        routeCurrent &&
        !occluded &&
        tickerEnabled;
  }

  static bool _measureInViewport(BuildContext context, {double minFraction = 0.15}) {
    if (!context.mounted) return false;
    final renderObj = context.findRenderObject();
    if (renderObj is! RenderBox || !renderObj.attached || !renderObj.hasSize) {
      return false;
    }
    final size = renderObj.size;
    if (size.width <= 1 || size.height <= 1) return false;
    final fullArea = size.width * size.height;

    final viewports = <RenderBox>[];
    RenderBox? rootBox;
    RenderObject? child = renderObj;
    RenderObject? ancestor = renderObj.parent;
    while (ancestor != null) {
      if (ancestor is RenderOffstage && ancestor.offstage) {
        return false;
      }
      if (ancestor is RenderIndexedStack) {
        final activeIndex = ancestor.index;
        if (activeIndex == null) return false;
        var idx = 0;
        RenderBox? cursor = ancestor.firstChild;
        RenderBox? activeChild;
        while (cursor != null) {
          if (idx == activeIndex) {
            activeChild = cursor;
            break;
          }
          cursor = ancestor.childAfter(cursor);
          idx++;
        }
        if (!identical(activeChild, child)) {
          return false;
        }
      }
      if (ancestor is RenderOpacity && ancestor.opacity <= 0.01) {
        return false;
      }
      if (ancestor is RenderSliverOpacity && ancestor.opacity <= 0.01) {
        return false;
      }
      if (ancestor is RenderAnimatedOpacity && ancestor.opacity.value <= 0.01) {
        return false;
      }
      if (ancestor is RenderSliverAnimatedOpacity &&
          ancestor.opacity.value <= 0.01) {
        return false;
      }
      if (ancestor is RenderBox && ancestor.attached && ancestor.hasSize) {
        rootBox = ancestor;
        if (ancestor is RenderAbstractViewport) {
          viewports.add(ancestor);
        }
      }
      child = ancestor;
      ancestor = ancestor.parent;
    }

    final topLeft = renderObj.localToGlobal(Offset.zero);
    final bottomRight = renderObj.localToGlobal(Offset(size.width, size.height));
    if (!topLeft.dx.isFinite ||
        !topLeft.dy.isFinite ||
        !bottomRight.dx.isFinite ||
        !bottomRight.dy.isFinite) {
      return false;
    }

    var visible = Rect.fromPoints(topLeft, bottomRight);
    if (visible.isEmpty) return false;

    for (final vp in viewports) {
      final vpOrigin = vp.localToGlobal(Offset.zero);
      if (vpOrigin.dx.isFinite && vpOrigin.dy.isFinite) {
        visible = visible.intersect(vpOrigin & vp.size);
        if (visible.isEmpty) return false;
      }
    }

    if (rootBox != null && !rootBox.size.isEmpty) {
      visible = visible.intersect(Offset.zero & rootBox.size);
      if (visible.isEmpty) return false;
    }

    return (visible.width * visible.height) >= fullArea * minFraction;
  }

  Widget _buildPlaceholder(AveraPalette pal) => widget.fallback ?? Container(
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

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final staticUrl = widget.staticUrl;
    final showLive = _canShowLive(context);
    final wall = showLive ? context.findAncestorStateOfType<_ActorWallMotionState>() : null;

    Widget staticImg;
    if (staticUrl.isEmpty) {
      _reportStaticError();
      staticImg = _buildPlaceholder(pal);
    } else {
      staticImg = CachedNetworkImage(
        key: ValueKey<String>(staticUrl),
        imageUrl: staticUrl,
        fit: widget.fit,
        fadeInDuration: const Duration(milliseconds: 180),
        imageBuilder: (context, imageProvider) {
          _markStaticLoaded();
          return Image(
            image: imageProvider,
            fit: widget.fit,
            gaplessPlayback: true,
            errorBuilder: (_, _, _) {
              _reportStaticError();
              return _buildPlaceholder(pal);
            },
          );
        },
        placeholder: (_, _) => _buildPlaceholder(pal),
        errorWidget: (_, _, _) {
          _reportStaticError();
          return _buildPlaceholder(pal);
        },
      );
    }

    return Stack(
      fit: StackFit.expand,
      children: [
        staticImg,
        if (showLive)
          Positioned.fill(
            child: wall != null
                ? _WallClip(
                    key: ValueKey<String>(widget.liveUrl),
                    cache: wall.previews, url: widget.liveUrl, fit: widget.fit,
                    onError: () => _markLiveFailed(widget.liveUrl),
                  )
                : Image.network(
                    widget.liveUrl,
                    key: ValueKey<String>(widget.liveUrl),
                    fit: widget.fit,
                    gaplessPlayback: false,
                    frameBuilder: (_, child, frame, wasSynchronouslyLoaded) {
                      if (wasSynchronouslyLoaded || frame != null) {
                        return child;
                      }
                      return const SizedBox.shrink();
                    },
                    errorBuilder: (_, _, _) {
                      _markLiveFailed(widget.liveUrl);
                      return const SizedBox.shrink();
                    },
                  ),
          ),
      ],
    );
  }
}
