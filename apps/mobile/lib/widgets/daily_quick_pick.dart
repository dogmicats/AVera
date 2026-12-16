import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';

import '../core/app_state.dart';
import '../core/models.dart';
import '../core/tonight.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'poster_card.dart';
import 'tonight.dart';

enum _SwipeSide { left, right }

class _QuickPickUndo {
  const _QuickPickUndo({
    required this.item,
    required this.side,
    required this.atIndex,
    required this.tonightStamp,
  });

  final MediaItem item;
  final _SwipeSide side;
  final int atIndex;
  final int tonightStamp;
}

Future<void> showDailyQuickPick(
  BuildContext context,
  List<MediaItem> films,
  ValueChanged<MediaItem> onDetail,
) async {
  final app = AveraAppScope.of(context);
  final apiKey = app.api.sessionKey.trim();
  final tonightKey = app.tonight.sessionKey.trim();
  if (!app.isLoggedIn || apiKey.isEmpty || apiKey != tonightKey) {
    return;
  }

  final deduped = <MediaItem>[];
  final seenIds = <int>{};
  for (final item in films) {
    if (item.id > 0 && seenIds.add(item.id)) {
      deduped.add(item);
    }
  }

  if (deduped.isEmpty) return;
  late final PageRoute<void> route;
  route = PageRouteBuilder<void>(
    fullscreenDialog: true,
    transitionDuration: const Duration(milliseconds: 220),
    reverseTransitionDuration: const Duration(milliseconds: 180),
    pageBuilder:
        (routeContext, animation, secondaryAnimation) =>
            _DailyQuickPickPage(films: deduped, onDetail: onDetail, initialApiKey: apiKey, route: route),
    transitionsBuilder: (routeContext, animation, secondaryAnimation, child) {
      return FadeTransition(opacity: animation.drive(CurveTween(curve: Curves.easeOutCubic)), child: child);
    },
  );

  await Navigator.of(context).push<void>(route);
}

class _DailyQuickPickPage extends StatefulWidget {
  const _DailyQuickPickPage({
    required this.films,
    required this.onDetail,
    required this.initialApiKey,
    required this.route,
  });

  final List<MediaItem> films;
  final ValueChanged<MediaItem> onDetail;
  final String initialApiKey;
  final PageRoute<void> route;

  @override
  State<_DailyQuickPickPage> createState() => _DailyQuickPickPageState();
}

class _DailyQuickPickPageState extends State<_DailyQuickPickPage> with SingleTickerProviderStateMixin {
  late final List<MediaItem> _deck;
  late final int _initialTotal;
  final List<_QuickPickUndo> _undoStack = <_QuickPickUndo>[];

  late final AnimationController _animController;
  double _animFromX = 0;
  double _animToX = 0;
  double _animFromOpacity = 1;
  double _animToOpacity = 1;
  double _animFromScale = 1;
  double _animToScale = 1;
  Curve _animCurve = Curves.easeOutCubic;
  VoidCallback? _onAnimComplete;

  TonightQueue? _tonight;
  Timer? _toastTimer;

  int _curIndex = 0;
  int _leftCount = 0;
  int _rightCount = 0;
  double _dragX = 0;
  double _dragY = 0;
  String _dragAxis = '';
  double _cardOpacity = 1;
  double _cardScale = 1;
  double _stageWidth = 320;
  bool _dragging = false;
  bool _animating = false;
  bool _invalidated = false;
  bool _routeClosed = false;
  String? _toast;

  @override
  void initState() {
    super.initState();
    _deck = List<MediaItem>.of(widget.films);
    _initialTotal = _deck.length;
    _animController =
        AnimationController(vsync: this, duration: const Duration(milliseconds: 180))
          ..addListener(_handleAnimTick)
          ..addStatusListener(_handleAnimStatus);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextTonight = app.tonight;
    if (!identical(_tonight, nextTonight)) {
      _tonight?.removeListener(_onTonightChanged);
      _tonight = nextTonight;
      _tonight?.addListener(_onTonightChanged);
    }
    if (!_invalidated && !_isSessionValid(app)) {
      _invalidateAndClose(inBuildPhase: true);
    }
  }

  @override
  void dispose() {
    _onAnimComplete = null;
    _toastTimer?.cancel();
    _tonight?.removeListener(_onTonightChanged);
    _animController.dispose();
    super.dispose();
  }

  bool _isSessionValid(AveraAppState app) =>
      app.isLoggedIn &&
      app.api.sessionKey == widget.initialApiKey &&
      app.tonight.sessionKey == widget.initialApiKey;

  void _onTonightChanged() {
    if (!mounted || _invalidated) return;
    final app = AveraAppScope.of(context);
    if (!_isSessionValid(app)) {
      _invalidateAndClose(inBuildPhase: false);
      return;
    }
    if (WidgetsBinding.instance.schedulerPhase == SchedulerPhase.persistentCallbacks) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && !_invalidated) {
          setState(() {});
        }
      });
    } else {
      setState(() {});
    }
  }

  void _invalidateAndClose({required bool inBuildPhase}) {
    if (_invalidated) return;
    _invalidated = true;
    _onAnimComplete = null;
    _animController.stop();
    _toastTimer?.cancel();
    _deck.clear();
    _undoStack.clear();
    _curIndex = 0;
    _leftCount = 0;
    _rightCount = 0;
    _dragX = 0;
    _cardOpacity = 1;
    _cardScale = 1;
    _dragging = false;
    _animating = false;
    _toast = null;

    if (!mounted) return;
    final isPersistent = WidgetsBinding.instance.schedulerPhase == SchedulerPhase.persistentCallbacks;
    if (!inBuildPhase && !isPersistent) {
      setState(() {});
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _removeOwnRoute();
    });
  }

  void _removeOwnRoute() {
    if (_routeClosed || !mounted) return;
    final route = widget.route;
    if (!route.isActive) {
      _routeClosed = true;
      return;
    }
    final navigator = route.navigator ?? Navigator.maybeOf(context);
    if (navigator == null) return;
    _routeClosed = true;
    if (route.isCurrent && !_invalidated) {
      navigator.pop();
    } else {
      navigator.removeRoute(route);
    }
  }

  void _handleAnimTick() {
    if (!mounted || _invalidated) return;
    final t = _animCurve.transform(_animController.value);
    setState(() {
      _dragX = _animFromX + (_animToX - _animFromX) * t;
      _cardOpacity = (_animFromOpacity + (_animToOpacity - _animFromOpacity) * t).clamp(0.0, 1.0);
      _cardScale = _animFromScale + (_animToScale - _animFromScale) * t;
    });
  }

  void _handleAnimStatus(AnimationStatus status) {
    if (status == AnimationStatus.completed) {
      final cb = _onAnimComplete;
      _onAnimComplete = null;
      cb?.call();
    }
  }

  void _runAnim({
    required Duration duration,
    required double toX,
    required double toOpacity,
    required double toScale,
    Curve curve = Curves.easeOutCubic,
    VoidCallback? onComplete,
  }) {
    _onAnimComplete = null;
    _animController.stop();
    _animFromX = _dragX;
    _animToX = toX;
    _animFromOpacity = _cardOpacity;
    _animToOpacity = toOpacity;
    _animFromScale = _cardScale;
    _animToScale = toScale;
    _animCurve = curve;
    _onAnimComplete = onComplete;
    _animController.duration = duration;
    _animController.forward(from: 0);
  }

  void _showToast(String message) {
    _toastTimer?.cancel();
    if (!mounted || _invalidated) return;
    setState(() {
      _toast = message;
    });
    _toastTimer = Timer(const Duration(milliseconds: 1600), () {
      if (mounted && _toast == message) {
        setState(() {
          _toast = null;
        });
      }
    });
  }

  MediaItem? get _currentItem {
    if (_curIndex >= 0 && _curIndex < _deck.length) {
      return _deck[_curIndex];
    }
    return null;
  }

  void _springBack() {
    _runAnim(
      duration: const Duration(milliseconds: 180),
      toX: 0,
      toOpacity: 1,
      toScale: 1,
      curve: Curves.easeOutCubic,
    );
  }

  void _commitSwipe(_SwipeSide side) {
    if (_animating || _invalidated) return;
    final cur = _currentItem;
    if (cur == null) return;

    final app = AveraAppScope.of(context);
    if (!_isSessionValid(app)) {
      _invalidateAndClose(inBuildPhase: false);
      return;
    }

    final tonight = app.tonight;
    var stamp = 0;
    String? feedback;

    if (side == _SwipeSide.left) {
      final alreadyInTonight = tonight.contains(cur.id);
      if (!alreadyInTonight && tonight.isFull) {
        _springBack();
        _showToast('今晚已有 ${TonightQueue.maxItems} 部，请先移出一部');
        return;
      }
      if (!alreadyInTonight) {
        if (!tonight.add(cur.id)) {
          _springBack();
          _showToast(tonight.isFull ? '今晚已有 ${TonightQueue.maxItems} 部，请先移出一部' : '无法加入，请先检查今晚候选');
          return;
        }
        stamp = tonight.revision;
        feedback = '已加入今晚（${tonight.count}）';
      } else {
        feedback = '已在今晚候选（${tonight.count}）';
      }
      HapticFeedback.lightImpact();
    } else {
      HapticFeedback.selectionClick();
    }

    final removeIdx = _curIndex;
    final flyX = side == _SwipeSide.left ? -(_stageWidth + 120) : (_stageWidth + 120);

    _animating = true;
    _dragging = false;
    _runAnim(
      duration: const Duration(milliseconds: 180),
      toX: flyX,
      toOpacity: 0,
      toScale: 0.96,
      curve: Curves.easeOutCubic,
      onComplete: () {
        if (!mounted || _invalidated) return;
        setState(() {
          if (removeIdx >= 0 && removeIdx < _deck.length) {
            _deck.removeAt(removeIdx);
          }
          if (_curIndex >= _deck.length && _deck.isNotEmpty) {
            _curIndex = _deck.length - 1;
          }
          if (side == _SwipeSide.left) {
            _leftCount++;
          } else {
            _rightCount++;
          }
          _undoStack.add(_QuickPickUndo(item: cur, side: side, atIndex: removeIdx, tonightStamp: stamp));
          _dragX = 0;
          _cardOpacity = _deck.isNotEmpty ? 0.72 : 1;
          _cardScale = _deck.isNotEmpty ? 0.94 : 1;
          _animating = false;
        });
        if (feedback != null) {
          _showToast(feedback);
        }
        if (_deck.isNotEmpty) {
          _runAnim(
            duration: const Duration(milliseconds: 140),
            toX: 0,
            toOpacity: 1,
            toScale: 1,
            curve: Curves.easeOutCubic,
          );
        }
      },
    );
  }

  void _undoLast() {
    if (_animating || _invalidated || _undoStack.isEmpty) return;
    final app = AveraAppScope.of(context);
    if (!_isSessionValid(app)) {
      _invalidateAndClose(inBuildPhase: false);
      return;
    }

    final last = _undoStack.removeLast();
    var removedFromTonight = false;
    if (last.side == _SwipeSide.left) {
      removedFromTonight = app.tonight.undoAdd(last.item.id, last.tonightStamp);
    }

    final insertAt = last.atIndex.clamp(0, _deck.length);
    setState(() {
      _deck.insert(insertAt, last.item);
      _curIndex = insertAt;
      if (last.side == _SwipeSide.left && _leftCount > 0) {
        _leftCount--;
      } else if (last.side == _SwipeSide.right && _rightCount > 0) {
        _rightCount--;
      }
      _dragX = last.side == _SwipeSide.left ? -110 : 110;
      _cardOpacity = 0.28;
      _cardScale = 0.96;
    });

    HapticFeedback.selectionClick();
    if (last.side == _SwipeSide.left) {
      _showToast(removedFromTonight ? '已撤回并移出今晚' : '已撤回卡片（今晚候选未变动）');
    } else {
      _showToast('已撤回上一部');
    }

    _runAnim(
      duration: const Duration(milliseconds: 180),
      toX: 0,
      toOpacity: 1,
      toScale: 1,
      curve: Curves.easeOutCubic,
    );
  }

  void _openDetail(MediaItem item) {
    if (_animating || _dragging || _dragX.abs() >= 6 || _invalidated) return;
    final app = AveraAppScope.of(context);
    if (!_isSessionValid(app)) {
      _invalidateAndClose(inBuildPhase: false);
      return;
    }
    widget.onDetail(item);
  }

  void _openTonight() {
    if (_animating || _invalidated) return;
    final app = AveraAppScope.of(context);
    if (!_isSessionValid(app)) {
      _invalidateAndClose(inBuildPhase: false);
      return;
    }
    showTonight(context);
  }

  void _stepCard(int delta) {
    if (_animating || _invalidated || _deck.isEmpty) return;
    final target = _curIndex + delta;
    HapticFeedback.selectionClick();
    if (target < 0 || target >= _deck.length) {
      _showToast(target < 0 ? '已经是第一部了' : '已经是最后一部了');
      setState(() => _dragY = 0);
      return;
    }
    setState(() {
      _curIndex = target;
      _dragX = _dragY = 0;
      _cardOpacity = 0.35;
      _cardScale = 0.96;
    });
    _runAnim(duration: const Duration(milliseconds: 160), toX: 0, toOpacity: 1, toScale: 1);
  }

  void _onDragStart(DragStartDetails details) {
    if (_animating || _invalidated || _deck.isEmpty) return;
    _onAnimComplete = null;
    _animController.stop();
    setState(() {
      _dragging = true;
      _dragY = 0;
      _dragAxis = '';
      _cardOpacity = 1;
      _cardScale = 1;
    });
  }

  void _onDragUpdate(DragUpdateDetails details) {
    if (_animating || !_dragging || _invalidated) return;
    setState(() {
      if (_dragAxis != 'y') _dragX += details.delta.dx;
      if (_dragAxis != 'x') _dragY += details.delta.dy;
      if (_dragAxis.isEmpty && (_dragX.abs() >= 6 || _dragY.abs() >= 6)) {
        _dragAxis = _dragX.abs() >= _dragY.abs() ? 'x' : 'y';
        if (_dragAxis == 'x') _dragY = 0;
        if (_dragAxis == 'y') _dragX = 0;
      }
    });
  }

  void _onDragEnd(DragEndDetails details) {
    if (_animating || !_dragging || _invalidated) return;
    _dragging = false;
    final v = details.velocity.pixelsPerSecond;
    final axis = _dragAxis;
    _dragAxis = '';
    if (axis == 'y') {
      if (_dragY <= -75 || (v.dy < -600 && _dragY < -28)) {
        _stepCard(1);
      } else if (_dragY >= 75 || (v.dy > 600 && _dragY > 28)) {
        _stepCard(-1);
      } else {
        setState(() => _dragY = 0);
      }
      return;
    }
    if (_dragY != 0) setState(() => _dragY = 0);
    final vx = axis == 'x' ? v.dx : 0.0;
    final threshold = math.min(84.0, _stageWidth * 0.26).clamp(48.0, 84.0);
    if (_dragX <= -threshold || (vx < -550 && _dragX < -24)) {
      _commitSwipe(_SwipeSide.left);
    } else if (_dragX >= threshold || (vx > 550 && _dragX > 24)) {
      _commitSwipe(_SwipeSide.right);
    } else {
      _springBack();
    }
  }

  void _onDragCancel() {
    if (!_dragging) return;
    _dragging = false;
    _dragAxis = '';
    if (_dragY != 0) setState(() => _dragY = 0);
    if (!_animating && _dragX != 0) {
      _springBack();
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final tonight = app.tonight;
    if (_invalidated || !_isSessionValid(app)) {
      if (!_invalidated) {
        _invalidateAndClose(inBuildPhase: true);
      }
      return const SizedBox.shrink();
    }

    final palette = AveraThemeScope.paletteOf(context);
    final accent = palette.accent;
    final onAccent = palette.onAccent;
    final cur = _currentItem;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: SafeArea(
        child: LayoutBuilder(
          builder: (context, constraints) {
            final isCompactLandscape =
                constraints.maxWidth > constraints.maxHeight && constraints.maxHeight < 520;

            return Column(
              children: <Widget>[
                _buildHeader(tonight: tonight, accent: accent, compact: isCompactLandscape),
                Expanded(
                  child:
                      cur == null
                          ? _buildFinishedView(tonight: tonight, accent: accent, onAccent: onAccent)
                          : _buildDeck(
                            landscape: isCompactLandscape,
                            item: cur,
                            tonight: tonight,
                            accent: accent,
                            onAccent: onAccent,
                          ),
                ),
              ],
            );
          },
        ),
      ),
    );
  }

  Widget _buildHeader({required TonightQueue tonight, required Color accent, required bool compact}) {
    final doneCount = _leftCount + _rightCount;
    final subtitle =
        _deck.isNotEmpty
            ? '第 ${_curIndex + 1}/${_deck.length} 部 · 保留 $_leftCount · 换过 $_rightCount'
            : _initialTotal > 0
            ? '已挑完 $doneCount 部 · 保留 $_leftCount · 换过 $_rightCount'
            : '今日暂无可挑影片';

    return Padding(
      padding: EdgeInsets.fromLTRB(8, compact ? 4 : 8, 12, compact ? 4 : 6),
      child: Row(
        children: <Widget>[
          Semantics(
            button: true,
            label: '关闭每日快选',
            child: IconButton(
              onPressed: _removeOwnRoute,
              tooltip: '关闭',
              icon: const Icon(Icons.close_rounded),
              color: AveraTokens.textPrimary,
              constraints: const BoxConstraints(minWidth: 44, minHeight: 44),
            ),
          ),
          const SizedBox(width: 4),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                const Text(
                  '每日快选',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: AveraTokens.textPrimary),
                ),
                const SizedBox(height: 1),
                Text(
                  subtitle,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                ),
              ],
            ),
          ),
          const SizedBox(width: 8),
          _buildTonightButton(tonight: tonight, accent: accent),
        ],
      ),
    );
  }

  Widget _buildTonightButton({required TonightQueue tonight, required Color accent}) {
    final hasItems = tonight.isNotEmpty;
    return TextButton.icon(
      onPressed: _openTonight,
      style: TextButton.styleFrom(
        backgroundColor: hasItems ? accent.withAlpha(36) : AveraThemeScope.paletteOf(context).cardHi,
        foregroundColor: AveraTokens.textPrimary,
        side: BorderSide(color: hasItems ? accent.withAlpha(140) : AveraTokens.stroke),
        minimumSize: const Size(64, 44),
      ),
      icon: Icon(hasItems ? Icons.bookmark_rounded : Icons.bookmark_border_rounded, size: 16),
      label: Text('今晚 ${tonight.count}/${TonightQueue.maxItems}', style: const TextStyle(fontSize: 12)),
    );
  }

  Widget _buildDeck({
    required MediaItem item,
    required TonightQueue tonight,
    required Color accent,
    required Color onAccent,
    required bool landscape,
  }) {
    final inTonight = tonight.contains(item.id);
    final card = Expanded(
      child: _buildCardStage(item: item, inTonight: inTonight, accent: accent, onAccent: onAccent),
    );
    final choose = _choiceButton(
      label: inTonight ? '← 保留' : '← 加入今晚',
      background: accent,
      foreground: onAccent,
      side: _SwipeSide.left,
    );
    final skip = _choiceButton(
      label: '换一部 →',
      background: AveraThemeScope.paletteOf(context).cardHi,
      foreground: AveraTokens.textPrimary,
      side: _SwipeSide.right,
    );
    final undo = IconButton(
      tooltip: '撤回上一部',
      color: AveraTokens.textPrimary,
      disabledColor: AveraTokens.textDim,
      icon: const Icon(Icons.undo_rounded),
      onPressed: _undoStack.isNotEmpty ? _undoLast : null,
    );
    final detail = IconButton(
      tooltip: '查看影片资料',
      color: AveraTokens.textPrimary,
      icon: const Icon(Icons.info_outline_rounded),
      onPressed: () => _openDetail(item),
    );
    final hint = Text(
      '上下滑浏览 · 左滑${inTonight ? '保留' : '加入今晚'} · 右滑换一部',
      textAlign: TextAlign.center,
      style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
    );
    if (landscape) {
      return Row(
        children: [
          card,
          Expanded(
            child: SingleChildScrollView(
              padding: const EdgeInsets.fromLTRB(8, 6, 16, 10),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  hint,
                  const SizedBox(height: 10),
                  choose,
                  const SizedBox(height: 8),
                  skip,
                  Row(mainAxisAlignment: MainAxisAlignment.center, children: [undo, detail]),
                ],
              ),
            ),
          ),
        ],
      );
    }
    return Column(
      children: [
        card,
        Padding(
          padding: const EdgeInsets.fromLTRB(10, 4, 10, 8),
          child: Row(children: [Expanded(child: choose), undo, detail, Expanded(child: skip)]),
        ),
        hint,
        const SizedBox(height: 12),
      ],
    );
  }

  Widget _buildCardStage({
    required MediaItem item,
    required bool inTonight,
    required Color accent,
    required Color onAccent,
  }) {
    return LayoutBuilder(
      builder: (context, constraints) {
        _stageWidth = math.max(200.0, constraints.maxWidth);
        final availW = math.max(0.0, constraints.maxWidth - 24.0);
        final availH = math.max(0.0, constraints.maxHeight - 12.0);
        final maxCardW = math.max(80.0, availW - 16.0);
        final widthFromHeight = availH > 76.0 ? (availH - 76.0) / 1.55 : availH * 0.55;
        final cardWidth = math.min(maxCardW, math.max(80.0, widthFromHeight)).clamp(80.0, 260.0);

        final hasNext = _curIndex + 1 < _deck.length;
        final dragProgress = (_dragX.abs() / 110.0).clamp(0.0, 1.0);
        final leftAlpha = _dragX < -14 ? ((-_dragX - 14) / 76.0).clamp(0.0, 1.0) : 0.0;
        final rightAlpha = _dragX > 14 ? ((_dragX - 14) / 76.0).clamp(0.0, 1.0) : 0.0;
        final borderColor =
            leftAlpha > 0.15
                ? accent
                : rightAlpha > 0.15
                ? AveraTokens.textPrimary.withAlpha(150)
                : inTonight
                ? accent.withAlpha(160)
                : AveraTokens.stroke;

        return Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
          child: Stack(
            alignment: Alignment.center,
            clipBehavior: Clip.none,
            children: <Widget>[
              if (hasNext && availH > 24)
                ExcludeSemantics(
                  child: IgnorePointer(
                    child: Transform.translate(
                      offset: const Offset(0, 10),
                      child: Transform.scale(
                        scale: 0.93 + 0.05 * dragProgress,
                        child: Opacity(
                          opacity: 0.42 + 0.34 * dragProgress,
                          child: Container(
                            width: math.min(availW, cardWidth + 16),
                            height: math.max(0.0, math.min(availH - 12, cardWidth * 1.48)),
                            decoration: BoxDecoration(
                              color: AveraThemeScope.paletteOf(context).cardHi,
                              borderRadius: BorderRadius.circular(18),
                              border: Border.all(color: AveraTokens.stroke),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              GestureDetector(
                behavior: HitTestBehavior.opaque,
                onPanStart: _onDragStart,
                onPanUpdate: _onDragUpdate,
                onPanEnd: _onDragEnd,
                onPanCancel: _onDragCancel,
                child: Transform.translate(
                  offset: Offset(_dragX, _dragY != 0 ? _dragY : _dragX.abs() * 0.04),
                  child: Transform.rotate(
                    angle: (_dragX / 360.0).clamp(-0.22, 0.22),
                    child: Transform.scale(
                      scale: _cardScale,
                      child: Opacity(
                        opacity: _cardOpacity,
                        child: ConstrainedBox(
                          constraints: BoxConstraints(maxWidth: availW, maxHeight: availH),
                          child: FittedBox(
                            fit: BoxFit.scaleDown,
                            child: Container(
                              key: ValueKey<int>(item.id),
                              padding: const EdgeInsets.all(8),
                              decoration: BoxDecoration(
                                color: AveraThemeScope.paletteOf(context).cardHi,
                                borderRadius: BorderRadius.circular(18),
                                border: Border.all(
                                  color: borderColor,
                                  width: leftAlpha > 0.15 || inTonight ? 1.5 : 1.0,
                                ),
                              ),
                              child: Stack(
                                children: <Widget>[
                                  PosterCard(
                                    item: item,
                                    fixedWidth: cardWidth,
                                    allowTonight: false,
                                    onTap: () => _openDetail(item),
                                  ),
                                  if (inTonight)
                                    Positioned(
                                      top: 6,
                                      left: 6,
                                      child: IgnorePointer(
                                        child: Container(
                                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                                          decoration: BoxDecoration(
                                            color: accent,
                                            borderRadius: BorderRadius.circular(999),
                                          ),
                                          child: Text(
                                            '已在今晚',
                                            style: TextStyle(
                                              fontSize: 11,
                                              fontWeight: FontWeight.w700,
                                              color: onAccent,
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  if (leftAlpha > 0.02)
                                    Positioned(
                                      top: 16,
                                      right: 10,
                                      child: IgnorePointer(
                                        child: ExcludeSemantics(
                                          child: Opacity(
                                            opacity: leftAlpha,
                                            child: Transform.rotate(
                                              angle: 0.14,
                                              child: _buildStamp(
                                                label: inTonight ? '← 保留' : '← 加入今晚',
                                                background: accent,
                                                foreground: onAccent,
                                                borderColor: onAccent.withAlpha(180),
                                              ),
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  if (rightAlpha > 0.02)
                                    Positioned(
                                      top: 16,
                                      left: 10,
                                      child: IgnorePointer(
                                        child: ExcludeSemantics(
                                          child: Opacity(
                                            opacity: rightAlpha,
                                            child: Transform.rotate(
                                              angle: -0.14,
                                              child: _buildStamp(
                                                label: '换一部 →',
                                                background: AveraTokens.bgRoot.withAlpha(224),
                                                foreground: AveraTokens.textPrimary,
                                                borderColor: AveraTokens.textPrimary.withAlpha(180),
                                              ),
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
              if (_toast != null)
                Positioned(
                  top: 4,
                  left: 12,
                  right: 12,
                  child: IgnorePointer(
                    child: Center(
                      child: Semantics(
                        liveRegion: true,
                        child: Container(
                          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
                          decoration: BoxDecoration(
                            color: AveraThemeScope.paletteOf(context).cardHi.withAlpha(242),
                            borderRadius: BorderRadius.circular(999),
                            border: Border.all(color: AveraTokens.stroke),
                          ),
                          child: Text(
                            _toast!,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 12,
                              fontWeight: FontWeight.w600,
                              color: AveraTokens.textPrimary,
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
            ],
          ),
        );
      },
    );
  }

  Widget _buildStamp({
    required String label,
    required Color background,
    required Color foreground,
    required Color borderColor,
  }) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: borderColor, width: 1.5),
      ),
      child: Text(label, style: TextStyle(fontSize: 14, fontWeight: FontWeight.w800, color: foreground)),
    );
  }

  Widget _choiceButton({
    required String label,
    required Color background,
    required Color foreground,
    required _SwipeSide side,
  }) {
    return FilledButton(
      style: FilledButton.styleFrom(
        backgroundColor: background,
        foregroundColor: foreground,
        minimumSize: const Size(0, 46),
        padding: const EdgeInsets.symmetric(horizontal: 8),
      ),
      onPressed: () => _commitSwipe(side),
      child: FittedBox(fit: BoxFit.scaleDown, child: Text(label, maxLines: 1)),
    );
  }

  Widget _buildFinishedView({required TonightQueue tonight, required Color accent, required Color onAccent}) {
    final doneCount = _leftCount + _rightCount;
    final hasHistory = _initialTotal > 0;
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 360),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              Icon(
                hasHistory ? Icons.check_circle_outline_rounded : Icons.movie_filter_outlined,
                size: 46,
                color: hasHistory ? accent : AveraTokens.textDim,
              ),
              const SizedBox(height: 12),
              Text(
                hasHistory ? '今日推荐已全部挑完' : '今日暂无可挑影片',
                textAlign: TextAlign.center,
                style: const TextStyle(
                  fontSize: 17,
                  fontWeight: FontWeight.w700,
                  color: AveraTokens.textPrimary,
                ),
              ),
              const SizedBox(height: 6),
              Text(
                hasHistory ? '本次共挑 $doneCount 部 · 保留 $_leftCount · 换一部 $_rightCount' : '每日推荐更新后再来快选',
                textAlign: TextAlign.center,
                style: const TextStyle(fontSize: 12.5, color: AveraTokens.textDim),
              ),
              if (_toast != null) ...<Widget>[
                const SizedBox(height: 10),
                Semantics(
                  liveRegion: true,
                  child: Text(
                    _toast!,
                    textAlign: TextAlign.center,
                    style: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
                  ),
                ),
              ],
              const SizedBox(height: 18),
              Wrap(
                alignment: WrapAlignment.center,
                spacing: 10,
                runSpacing: 10,
                children: <Widget>[
                  if (_undoStack.isNotEmpty)
                    _buildFinishedPill(
                      label: '撤回上一部',
                      background: AveraThemeScope.paletteOf(context).cardHi,
                      foreground: AveraTokens.textPrimary,
                      borderColor: AveraTokens.stroke,
                      onTap: _undoLast,
                    ),
                  _buildFinishedPill(
                    label: '今晚候选 (${tonight.count})',
                    background: accent.withAlpha(36),
                    foreground: AveraTokens.textPrimary,
                    borderColor: accent.withAlpha(140),
                    onTap: _openTonight,
                  ),
                  _buildFinishedPill(
                    label: '完成',
                    background: accent,
                    foreground: onAccent,
                    borderColor: accent,
                    onTap: _removeOwnRoute,
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildFinishedPill({
    required String label,
    required Color background,
    required Color foreground,
    required Color borderColor,
    required VoidCallback onTap,
  }) {
    return Semantics(
      button: true,
      label: label,
      child: Material(
        color: background,
        shape: StadiumBorder(side: BorderSide(color: borderColor)),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: onTap,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 44),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 10),
              child: Text(
                label,
                style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700, color: foreground),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
