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

  static bool _measureInViewport(BuildContext context) {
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

    return (visible.width * visible.height) >= fullArea * 0.15;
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
            child: Image.network(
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
