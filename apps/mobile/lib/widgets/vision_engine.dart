import 'dart:async';

import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';

/// Admin-only server controls. Opening preferences never starts inference or a download.
class VisionEngineCard extends StatefulWidget {
  const VisionEngineCard({super.key});

  @override
  State<VisionEngineCard> createState() => _VisionEngineCardState();
}

class _VisionEngineCardState extends State<VisionEngineCard> {
  static const _path = '/api/user/vision/engine';
  Map<String, dynamic> _status = {};
  bool _expanded = false;
  bool _busy = false;
  String _notice = '';
  Timer? _poll;

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  Future<void> _load([String action = '', Map<String, dynamic>? body]) async {
    if (!mounted || _busy) return;
    final app = AveraAppScope.of(context);
    if (!app.isAdmin) return;
    final endpoint = app.api;
    _poll?.cancel();
    setState(() => _busy = true);
    try {
      final result =
          action.isEmpty
              ? await endpoint.getJson(_path)
              : await endpoint.postJson('$_path/$action', body: body);
      if (!mounted || !app.isAdmin || app.api != endpoint) return;
      _status = result;
      _notice =
          result['ok'] == false
              ? (result['error'] ?? '设置没有保存，请刷新后重试').toString()
              : (result['nothing_to_do'] == true ? '已有剧照都已分析' : '');
      if (_expanded &&
          (_download['downloading'] == true || _batch['running'] == true)) {
        _poll = Timer(const Duration(seconds: 2), () => _load());
      }
    } catch (_) {
      if (mounted) _notice = '暂时无法读取服务器状态，请刷新后重试。';
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Map _part(String name) =>
      _status[name] is Map ? _status[name] as Map : const {};
  Map get _download => _part('download');
  Map get _batch => _part('backfill');
  int get _size => ((_download['bytes_total'] as num? ?? 0) / 1048576).ceil();

  Future<void> _confirm(bool install) async {
    final ok = await showDialog<bool>(
      context: context,
      builder:
          (context) => AlertDialog(
            title: Text(install ? '启用本地语义找图？' : '移除本地模型？'),
            content: Text(
              install
                  ? '将在运行 AVera 的设备上下载约 $_size MB。用文字找画面无需大模型密钥，已有剧照可以分批补齐。'
                  : '只移除 AVera 下载的模型，保留剧照和已有索引，仍可使用轻量找图。',
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(context, false),
                child: const Text('取消'),
              ),
              FilledButton(
                onPressed: () => Navigator.pop(context, true),
                child: Text(install ? '确认下载' : '确认移除'),
              ),
            ],
          ),
    );
    if (mounted && ok == true) await _load(install ? 'install' : 'uninstall');
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    final state = _status;
    final ready = state['ready'] == true;
    final files = state['files_ready'] == true;
    final downloading = _download['downloading'] == true;
    final batch = _batch['running'] == true;
    final error =
        _notice.isNotEmpty ? _notice : (_download['error'] ?? '').toString();
    final tiers = _part('hardware')['tiers'];
    final canDownload = tiers is List && tiers.isNotEmpty && _size > 0;
    return Material(
      color: pal.card,
      borderRadius: BorderRadius.circular(14),
      clipBehavior: Clip.antiAlias,
      child: ExpansionTile(
        title: const Text(
          '剧照分析与找图',
          style: TextStyle(fontSize: 14, color: AveraTokens.textPrimary),
        ),
        subtitle: Text(
          state.isEmpty
              ? '查看服务器能力与剧照分析进度'
              : state['external_configured'] == true
              ? '优先使用已连接的视觉服务'
              : ready
              ? '本地语义找图 · ${state['active_tier_label'] ?? ''}'
              : '轻量找图 · 光影与构图',
          style: const TextStyle(fontSize: 12, color: AveraTokens.textFaint),
        ),
        childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
        expandedCrossAxisAlignment: CrossAxisAlignment.start,
        onExpansionChanged: (value) {
          _expanded = value;
          if (value) {
            _load();
          } else {
            _poll?.cancel();
          }
        },
        children: [
          if (_busy && state.isEmpty) const LinearProgressIndicator(),
          if (state.isNotEmpty) ...[
            Text(
              '当前可用 ${state['indexed_stills'] ?? 0} 张 · 语义匹配 ${state['linked_sem_stills'] ?? state['sem_stills'] ?? 0} 张',
            ),
            if (state['model_source'] == 'existing') const Text('只读使用已有模型'),
            if (ready && state['cpu_faster'] == true)
              const Text('实测 CPU 更快，已自动切换'),
            if (state['reason']?.toString().isNotEmpty == true)
              Text(state['reason'].toString()),
            if (downloading) ...[
              LinearProgressIndicator(
                value: ((_download['pct'] as num? ?? 0) / 100).clamp(0.0, 1.0),
              ),
              TextButton(
                onPressed: _busy ? null : () => _load('stop-download'),
                child: Text('取消下载 · ${_download['pct']}%'),
              ),
            ] else if (files) ...[
              SwitchListTile.adaptive(
                contentPadding: EdgeInsets.zero,
                title: const Text('使用本地语义找图'),
                value: state['enabled'] == true,
                onChanged:
                    _busy || batch
                        ? null
                        : (v) => _load(v ? 'enable' : 'disable'),
              ),
              if (state['model_source'] == 'managed')
                TextButton(
                  onPressed: _busy || batch ? null : () => _confirm(false),
                  child: const Text('移除本地模型'),
                ),
            ] else if (canDownload)
              TextButton(
                onPressed: _busy ? null : () => _confirm(true),
                child: Text('启用本地语义找图 · $_size MB'),
              ),
            SwitchListTile.adaptive(
              contentPadding: EdgeInsets.zero,
              title: const Text('空闲时预热剧照'),
              subtitle: const Text('只分析剧照，不读取网盘正片'),
              value: state['idle_warmup'] == true,
              onChanged:
                  _busy ? null : (v) => _load('idle-warmup', {'enabled': v}),
            ),
            if (batch) Text('本批 ${_batch['done']} / ${_batch['total']} 部'),
            TextButton(
              onPressed:
                  _busy
                      ? null
                      : () =>
                          batch
                              ? _load('backfill/stop')
                              : _load('backfill', {'limit': 100}),
              child: Text(batch ? '暂停补齐' : '补齐 100 部'),
            ),
          ],
          if (error.isNotEmpty) ...[
            Text(error),
            TextButton(
              onPressed: _busy ? null : () => _load(),
              child: const Text('刷新状态'),
            ),
          ],
        ],
      ),
    );
  }
}
