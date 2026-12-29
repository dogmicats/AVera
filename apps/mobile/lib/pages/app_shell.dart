import 'dart:async';
import 'dart:ui';
import 'package:flutter/material.dart';
import 'package:media_kit_video/media_kit_video.dart';
import '../core/app_state.dart';
import '../core/experience_focus.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/edge_light.dart';
import 'actors_page.dart';
import 'advanced_filter_page.dart';
import 'collections_tier_stats_pages.dart';
import 'connection_page.dart';
import 'discover_page.dart';
import 'home_page.dart';
import 'library_page.dart';
import 'player_page.dart';
import 'profile_page.dart';
import 'shorts_page.dart';

/// Main 6-Domain Application Shell (pixel-for-pixel 1:1 from amane-hap Index.ets):
/// 首页 / 片库 / 演员 / 发现 / 刷一刷 / 我的
///
/// Exact amane-hap visual & motion baseline:
/// - Floating 58vp Frosted Glass Dock (`sideMargin: 12`, `bottomMargin: avoid the Android system buttons`)
/// - Auto-hide on scroll down (`NavBarWatch`: height -> 0 + horizontal shrink to center)
/// - Flowing EdgeLight spotlight (`spotW x 44`, `radius: 18`) gliding from old tab to new tab
///   with lagging radial trail (`travelTail`) and pure-white expanding press glow (`34 -> 88vp`)
/// - Minus-One Shorts slide-over drawer triggered from Home left edge
/// - Touch-passthrough In-App Floating Mini-Player overlay
class AveraAppShell extends StatefulWidget {
  const AveraAppShell({super.key, this.showLaunchVeil = false});

  final bool showLaunchVeil;

  // A gesture handle can share the translucent edge. Three-button navigation
  // cannot: Android lays out that entire area on top of the Flutter surface.
  static double dockGap(TargetPlatform platform, double inset) {
    if (platform == TargetPlatform.android && inset >= 36) {
      return inset + 6;
    }
    return (inset - 10).clamp(14.0, 36.0);
  }

  @override
  State<AveraAppShell> createState() => _AveraAppShellState();
}

class _AveraAppShellState extends State<AveraAppShell> {
  int _tab = 0;
  final Set<int> _mountedTabs = {0};
  String? _selectedLibKey;
  bool _navHidden = false;
  bool _minusOpen = false;
  double _scrollAcc = 0;

  // Flowing spotlight + press glow state (1:1 Index.ets:397-596)
  int _pressTab = -1;
  double _pressR = 0;
  double _pressA = 0;
  Timer? _pressTimer;

  // Cold-start single-take launch veil (1:1 Index.ets:885-937)
  bool _launchVeil = false;
  bool _launchOut = false;

  static const _tabs = [
    (Icons.home_rounded, '首页'),
    (Icons.video_library_rounded, '媒体库'),
    (Icons.people_alt_rounded, '演员'),
    (Icons.explore_rounded, '发现'),
    (Icons.bolt_rounded, '刷一刷'),
    (Icons.person_rounded, '我的'),
  ];

  @override
  void initState() {
    super.initState();
    if (widget.showLaunchVeil) {
      _launchVeil = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        Future.delayed(const Duration(milliseconds: 16), () {
          if (mounted) setState(() => _launchOut = true);
        });
        Future.delayed(const Duration(milliseconds: 420), () {
          if (mounted) setState(() => _launchVeil = false);
        });
      });
    }
  }

  @override
  void dispose() {
    _pressTimer?.cancel();
    super.dispose();
  }

  void _onScrollDelta(double delta) {
    if (delta <= -900) {
      _scrollAcc = 0;
      if (_navHidden) setState(() => _navHidden = false);
      return;
    }
    if ((delta > 0 && _scrollAcc < 0) || (delta < 0 && _scrollAcc > 0)) {
      _scrollAcc = 0;
    }
    _scrollAcc += delta;
    if (_scrollAcc > 54 && !_navHidden) {
      _scrollAcc = 0;
      setState(() => _navHidden = true);
    } else if (_scrollAcc < -24 && _navHidden) {
      _scrollAcc = 0;
      setState(() => _navHidden = false);
    }
  }

  void _selectTab(int i) {
    setState(() {
      _mountedTabs.add(i);
      _tab = i;
      _navHidden = false;
      _minusOpen = false;
      _scrollAcc = 0;
    });
    ExperienceFocusCoordinator.instance.notifyViewChanged();
  }

  void _startPressGlow(int idx) {
    _pressTimer?.cancel();
    setState(() {
      _pressTab = idx;
      _pressR = 34;
      _pressA = 0.50;
    });
    _pressTimer = Timer.periodic(const Duration(milliseconds: 50), (_) {
      if (!mounted) return;
      if (_pressR < 88) {
        setState(() => _pressR = (_pressR + 4.0).clamp(34, 88));
      }
    });
  }

  void _endPressGlow() {
    _pressTimer?.cancel();
    if (_pressTab < 0) return;
    setState(() => _pressA = 0);
    Future.delayed(const Duration(milliseconds: 220), () {
      if (mounted && _pressA <= 0.01) {
        setState(() {
          _pressTab = -1;
          _pressR = 0;
        });
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    ExperienceFocusCoordinator.instance.syncSession(
      api: app.api,
      loggedIn: app.isLoggedIn,
    );

    if (!app.initialized) {
      return Scaffold(
        backgroundColor: AveraTokens.bgRoot,
        body: Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ClipRRect(
                borderRadius: BorderRadius.circular(22),
                child: Image.asset('assets/icon/avera-icon-1024.png', width: 72, height: 72),
              ),
              const SizedBox(height: 16),
              CircularProgressIndicator(color: pal.accent, strokeWidth: 2.5),
            ],
          ),
        ),
      );
    }

    if (!app.api.isConfigured || !app.isLoggedIn) {
      return const ConnectionPage(embedded: true);
    }

    final bottomInset = MediaQuery.paddingOf(context).bottom;
    final screenW = MediaQuery.sizeOf(context).width;
    final barBottomGap = AveraAppShell.dockGap(Theme.of(context).platform, bottomInset);
    final hideDock = _navHidden || _minusOpen || _tab == 4;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: Stack(
        children: [
          IndexedStack(
            index: _tab,
            children: [
              ExperienceFocusBoundary(
                occluded: _minusOpen || _tab != 0,
                child: HomePage(
                  onOpenLibrary: (libKey) {
                    setState(() {
                      _mountedTabs.add(1);
                      _selectedLibKey = libKey;
                      _tab = 1;
                      _navHidden = false;
                    });
                    ExperienceFocusCoordinator.instance.notifyViewChanged();
                  },
                  onOpenSearch: () => _selectTab(3),
                  onOpenShorts: () {
                    setState(() => _minusOpen = true);
                    ExperienceFocusCoordinator.instance.notifyViewChanged();
                  },
                  onScrollDelta: _onScrollDelta,
                ),
              ),
              ExperienceFocusBoundary(
                occluded: _minusOpen || _tab != 1,
                child: _mountedTabs.contains(1)
                    ? LibraryPage(
                        initialLibraryKey: _selectedLibKey,
                        onOpenAdvancedFilter: () => Navigator.of(context).push(
                          MaterialPageRoute(builder: (_) => const AdvancedFilterPage()),
                        ),
                        onOpenPlaylists: () => Navigator.of(context).push(
                          MaterialPageRoute(builder: (_) => const PlaylistsPage()),
                        ),
                        onScrollDelta: _onScrollDelta,
                      )
                    : const SizedBox.shrink(),
              ),
              ExperienceFocusBoundary(
                occluded: _minusOpen || _tab != 2,
                child: _mountedTabs.contains(2) ? const ActorsPage() : const SizedBox.shrink(),
              ),
              ExperienceFocusBoundary(
                occluded: _minusOpen || _tab != 3,
                child: _mountedTabs.contains(3) ? const DiscoverPage() : const SizedBox.shrink(),
              ),
              ExperienceFocusBoundary(
                occluded: true,
                child: _mountedTabs.contains(4)
                    ? ShortsPage(active: _tab == 4 && !_minusOpen)
                    : const SizedBox.shrink(),
              ),
              ExperienceFocusBoundary(
                occluded: _minusOpen || _tab != 5,
                child: _mountedTabs.contains(5) ? const ProfilePage() : const SizedBox.shrink(),
              ),
            ],
          ),

          // Floating 58vp Frosted Glass Bottom Dock with Flowing EdgeLight Spotlight + Press Glow
          // (1:1 from amane-hap Index.ets:375-596, 680-695)
          AnimatedPositioned(
            duration: const Duration(milliseconds: 260),
            curve: Curves.easeOutCubic,
            left: hideDock ? (screenW * 0.36).clamp(80.0, 140.0) : 12,
            right: hideDock ? (screenW * 0.36).clamp(80.0, 140.0) : 12,
            bottom: hideDock ? 0 : barBottomGap,
            height: hideDock ? 0 : 58,
            child: AnimatedOpacity(
              duration: const Duration(milliseconds: 200),
              opacity: hideDock ? 0 : 1,
              child: IgnorePointer(
                ignoring: hideDock,
                child: _buildFloatingDock(pal),
              ),
            ),
          ),

          // Minus-One Shorts Slide-Over Layer (1:1 Index.ets:991-1017)
          if (_minusOpen)
            Positioned.fill(
              child: GestureDetector(
                onHorizontalDragEnd: (d) {
                  if ((d.primaryVelocity ?? 0) < -240) {
                    setState(() => _minusOpen = false);
                    ExperienceFocusCoordinator.instance.notifyViewChanged();
                  }
                },
                child: Stack(
                  children: [
                    ShortsPage(
                      active: true,
                      onClose: () {
                        setState(() => _minusOpen = false);
                        ExperienceFocusCoordinator.instance.notifyViewChanged();
                      },
                    ),
                  ],
                ),
              ),
            ),

          // In-App Floating Mini-Player (outer Stack passes all touches through!)
          ListenableBuilder(
            listenable: app.floatPlayer,
            builder: (ctx, _) {
              final fp = app.floatPlayer;
              if (!fp.isActive) return const SizedBox.shrink();
              final screen = MediaQuery.sizeOf(ctx);
              return Positioned(
                left: fp.offset.dx,
                top: fp.offset.dy,
                child: GestureDetector(
                  onPanUpdate: (d) => fp.moveBy(d.delta, screen),
                  onTap: () {
                    final ck = fp.canonicalKey;
                    final num = fp.number;
                    final title = fp.title;
                    final url = fp.streamUrl;
                    final fileKey = fp.fileKey;
                    final itemId = fp.itemId;
                    final handoff = fp.detachForExpand();
                    if (handoff != null) {
                      Navigator.of(context).push(
                        MaterialPageRoute(
                          builder: (_) => AveraPlayerPage(
                            canonicalKey: ck,
                            number: num,
                            title: title,
                            streamUrl: url,
                            fileKey: fileKey,
                            itemId: itemId,
                            reusedPlayer: handoff.player,
                            reusedController: handoff.controller,
                          ),
                        ),
                      );
                    }
                  },
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(14),
                    child: EdgeLight(
                      radius: 14,
                      tint: pal.accent2,
                      level: 0.85,
                      child: SizedBox(
                        width: 200,
                        height: 118,
                        child: Stack(
                          fit: StackFit.expand,
                          children: [
                            Video(
                              controller: fp.videoController!,
                              controls: NoVideoControls,
                              fit: BoxFit.cover,
                            ),
                            Positioned(
                              top: 4,
                              right: 4,
                              child: GestureDetector(
                                onTap: () => fp.closeAndDispose(),
                                child: Container(
                                  width: 24,
                                  height: 24,
                                  decoration: const BoxDecoration(
                                    color: Color(0xB3000000),
                                    shape: BoxShape.circle,
                                  ),
                                  child: const Icon(Icons.close_rounded, size: 14, color: Colors.white),
                                ),
                              ),
                            ),
                            Positioned(
                              left: 6,
                              bottom: 4,
                              right: 6,
                              child: Text(
                                fp.number,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 10,
                                  color: Colors.white,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                ),
              );
            },
          ),

          // Cold-Start Single-Take Relay Veil (1:1 Index.ets:885-937)
          if (_launchVeil)
            Positioned.fill(
              child: IgnorePointer(
                child: AnimatedOpacity(
                  duration: const Duration(milliseconds: 380),
                  curve: Curves.easeOutCubic,
                  opacity: _launchOut ? 0 : 1,
                  child: Container(
                    color: AveraTokens.bgRoot,
                    alignment: Alignment.center,
                    child: Stack(
                      alignment: Alignment.center,
                      children: [
                        AnimatedScale(
                          duration: const Duration(milliseconds: 380),
                          scale: _launchOut ? 1.45 : 0.92,
                          child: Container(
                            width: 260,
                            height: 260,
                            decoration: BoxDecoration(
                              shape: BoxShape.circle,
                              gradient: RadialGradient(
                                colors: [
                                  pal.accent.withValues(alpha: 0.18),
                                  pal.accent.withValues(alpha: 0.06),
                                  Colors.transparent,
                                ],
                                stops: const [0.0, 0.52, 1.0],
                              ),
                            ),
                          ),
                        ),
                        AnimatedScale(
                          duration: const Duration(milliseconds: 380),
                          scale: _launchOut ? 1.32 : 1.0,
                          child: ClipRRect(
                            borderRadius: BorderRadius.circular(36),
                            child: Image.asset('assets/icon/avera-icon-1024.png', width: 144, height: 144),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildFloatingDock(AveraPalette pal) {
    return Container(
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(29),
        boxShadow: const [
          BoxShadow(color: Color(0x66000000), blurRadius: 20, offset: Offset(0, 6)),
        ],
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(29),
        child: BackdropFilter(
          filter: ImageFilter.blur(sigmaX: 26, sigmaY: 26),
          child: EdgeLight(
            radius: 29,
            tint: Colors.white,
            level: 0.78,
            bloomW: 3.0,
            child: Container(
              height: 58,
              padding: const EdgeInsets.symmetric(horizontal: 4),
              color: pal.bgRaised.withValues(alpha: 0.72),
              child: LayoutBuilder(
                builder: (_, constraints) {
                  final totalW = constraints.maxWidth;
                  final cellW = totalW / _tabs.length;
                  final spotW = (cellW - 6).clamp(46.0, 56.0);
                  final spotLeft = _tab * cellW + (cellW - spotW) / 2;
                  return Stack(
                    alignment: Alignment.centerLeft,
                    children: [
                      // Lagging radial flow trail (1:1 Index.ets `travelTail`: 610ms slower follow)
                      AnimatedPositioned(
                        duration: const Duration(milliseconds: 520),
                        curve: Curves.easeOutCubic,
                        left: spotLeft - 10,
                        top: 3,
                        width: spotW + 20,
                        height: 52,
                        child: IgnorePointer(
                          child: Container(
                            decoration: BoxDecoration(
                              borderRadius: BorderRadius.circular(26),
                              gradient: RadialGradient(
                                colors: [
                                  pal.accent.withValues(alpha: 0),
                                  pal.accent.withValues(alpha: 0.08),
                                  pal.accent.withValues(alpha: 0.14),
                                  pal.accent.withValues(alpha: 0),
                                ],
                                stops: const [0.0, 0.55, 0.82, 1.0],
                              ),
                            ),
                          ),
                        ),
                      ),

                      // Pure-white expanding press glow under finger (1:1 Index.ets:397-414)
                      if (_pressTab >= 0)
                        Positioned(
                          left: _pressTab * cellW + cellW / 2 - _pressR / 2,
                          top: 29 - _pressR / 2,
                          width: _pressR,
                          height: _pressR,
                          child: IgnorePointer(
                            child: AnimatedOpacity(
                              duration: const Duration(milliseconds: 180),
                              opacity: _pressA,
                              child: Container(
                                decoration: const BoxDecoration(
                                  shape: BoxShape.circle,
                                  gradient: RadialGradient(
                                    colors: [
                                      Color(0xFFFFFFFF),
                                      Color(0xB3FFFFFF),
                                      Color(0x40FFFFFF),
                                      Color(0x00FFFFFF),
                                    ],
                                    stops: [0.0, 0.42, 0.72, 1.0],
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ),

                      // Main flowing EdgeLight accent glass spotlight (1:1 Index.ets:423-477)
                      AnimatedPositioned(
                        duration: const Duration(milliseconds: 340),
                        curve: Curves.easeOutCubic,
                        left: spotLeft,
                        top: 7,
                        width: spotW,
                        height: 44,
                        child: IgnorePointer(
                          child: ClipRRect(
                            borderRadius: BorderRadius.circular(18),
                            child: EdgeLight(
                              radius: 18,
                              tint: pal.accent,
                              level: 1.0,
                              ring: 0.55,
                              bloom: 0.14,
                              bloomW: 3.0,
                              sheen: 0.26,
                              child: Container(
                                color: pal.accent.withValues(alpha: 0.18),
                              ),
                            ),
                          ),
                        ),
                      ),

                      // Foreground Icons (20vp) + Labels (10fp)
                      Row(
                        children: List.generate(_tabs.length, (i) {
                          final active = _tab == i;
                          return Expanded(
                            child: GestureDetector(
                              behavior: HitTestBehavior.opaque,
                              onTapDown: (_) => _startPressGlow(i),
                              onTapUp: (_) => _endPressGlow(),
                              onTapCancel: _endPressGlow,
                              onTap: () => _selectTab(i),
                              child: SizedBox(
                                height: 52,
                                child: Column(
                                  mainAxisAlignment: MainAxisAlignment.center,
                                  children: [
                                    Icon(
                                      _tabs[i].$1,
                                      size: 20,
                                      color: active ? pal.ink : AveraTokens.tabIdle,
                                    ),
                                    const SizedBox(height: 2),
                                    Text(
                                      _tabs[i].$2,
                                      maxLines: 1,
                                      style: TextStyle(
                                        fontSize: 10,
                                        fontWeight: active ? FontWeight.w500 : FontWeight.w400,
                                        color: active ? AveraTokens.textPrimary : AveraTokens.tabIdle,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          );
                        }),
                      ),
                    ],
                  );
                },
              ),
            ),
          ),
        ),
      ),
    );
  }
}
