import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

const MethodChannel kRecentPreviewChannel = MethodChannel('io.github.dogmicats.avera/recents');

/// Optional Android 13+ recents thumbnail privacy toggle.
class RecentPreviewTile extends StatefulWidget {
  const RecentPreviewTile({super.key, this.channel = kRecentPreviewChannel});
  final MethodChannel channel;

  @override
  State<RecentPreviewTile> createState() => _RecentPreviewTileState();
}

class _RecentPreviewTileState extends State<RecentPreviewTile> with WidgetsBindingObserver {
  static const String _summary = '默认关闭。开启后隐藏本机任务缩略图，并在全屏窗口失去焦点时遮挡内容。切换瞬间、分屏和画中画仍可能显示画面。对本机所有账号生效。';

  bool _supported = false;
  bool _enabled = false;
  bool _writing = false;
  String? _error;
  int _seq = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _load();
  }

  @override
  void didUpdateWidget(covariant RecentPreviewTile oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.channel == widget.channel) return;
    _writing = false;
    _load();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && !_writing) _load();
  }

  @override
  void dispose() {
    _seq++;
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void _apply(int seq, bool? confirmed) {
    if (!mounted || seq != _seq) return;
    setState(() {
      _supported = confirmed != null;
      _enabled = confirmed ?? false;
      _error = null;
    });
  }

  void _fail(int seq, String msg, {bool reset = false, bool show = false}) {
    if (!mounted || seq != _seq) return;
    setState(() {
      if (show) _supported = true;
      if (reset) _enabled = false;
      if (_supported) _error = msg;
    });
  }

  Future<void> _load() async {
    final seq = ++_seq;
    try {
      _apply(seq, await widget.channel.invokeMethod<bool>('getEnabled'));
    } on MissingPluginException {
      _apply(seq, null);
    } on PlatformException {
      _fail(seq, '未能读取当前状态，请重试', reset: true, show: true);
    } catch (_) {
      _fail(seq, '未能读取当前状态，请重试', reset: true);
    }
  }

  Future<void> _toggle(bool next) async {
    if (_writing) return;
    final seq = ++_seq;
    _writing = true;
    try {
      _apply(seq, await widget.channel.invokeMethod<bool>('setEnabled', next));
    } on MissingPluginException {
      _apply(seq, null);
    } catch (_) {
      _fail(seq, '设置未生效，请重试');
    } finally {
      if (seq == _seq) _writing = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    if (!_supported) return const SizedBox.shrink();
    final pal = AveraThemeScope.paletteOf(context);
    const summary = Text(_summary, style: TextStyle(fontSize: 11, color: AveraTokens.textFaint));
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        const Divider(color: AveraTokens.stroke, height: 1),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('隐藏最近任务预览', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
          subtitle: _error == null ? summary : Column(crossAxisAlignment: CrossAxisAlignment.start, children: [summary, const SizedBox(height: 2), Text(_error!, style: const TextStyle(fontSize: 11, color: AveraTokens.danger))]),
          value: _enabled,
          activeThumbColor: pal.accent,
          onChanged: _toggle,
        ),
      ],
    );
  }
}
