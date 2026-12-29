import 'dart:convert';
import 'package:flutter/material.dart';
import '../core/app_state.dart';

/// Explicit online field preview; a preview never changes the catalogue.
class FieldRefreshPage extends StatefulWidget {
  const FieldRefreshPage({super.key, required this.itemId});
  final int itemId;

  @override
  State<FieldRefreshPage> createState() => _FieldRefreshPageState();
}

class _FieldRefreshPageState extends State<FieldRefreshPage> {
  static const fields = <String, String>{
    'title': '标题',
    'original_title': '原名',
    'plot': '简介',
    'studio': '片商',
    'series': '系列',
    'publisher': '发行商',
    'director': '导演',
    'release_date': '发行日期',
    'runtime_sec': '时长',
    'actors': '演员',
    'tags': '标签',
    'poster': '封面',
    'fanart': '横图',
    'extrafanart': '剧照',
  };
  final Set<String> requested = {};
  final Set<String> selected = {};
  List<Map<String, dynamic>> lines = [];
  String previewId = '';
  String message = '';
  String owner = '';
  bool busy = false;
  bool outcomeUnknown = false;
  int seq = 0;

  String scope(AveraAppState app) =>
      '${app.api.sessionKey}|${app.currentUser.id}|${app.role}';
  bool valid(AveraAppState app) =>
      app.isLoggedIn && app.api.hasAuth && app.isAdmin && scope(app) == owner;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    if (owner.isEmpty) owner = scope(app);
    if (!valid(app)) {
      seq++;
      previewId = '';
      lines = [];
      selected.clear();
      busy = false;
    }
  }

  Future<void> preview() async {
    final app = AveraAppScope.of(context);
    if (busy || requested.isEmpty || !valid(app)) return;
    final requestSeq = ++seq;
    setState(() {
      busy = true;
      message = '';
      previewId = '';
      lines = [];
      selected.clear();
    });
    try {
      final result = await app.api.postJson(
        '/api/v1/items/${widget.itemId}/scrape-preview',
        body: {'fields': requested.toList()},
      );
      if (!mounted || requestSeq != seq || !valid(AveraAppScope.of(context)))
        return;
      final raw = result['lines'];
      setState(() {
        lines =
            raw is List
                ? raw
                    .whereType<Map>()
                    .map((e) => Map<String, dynamic>.from(e))
                    .toList()
                : [];
        previewId = '${result['preview_id'] ?? ''}'.trim();
        message = previewId.isEmpty ? '没有可应用的候选，现有资料未更改。' : '预览未保存。请选择要应用的候选。';
      });
    } catch (_) {
      if (mounted && requestSeq == seq && valid(AveraAppScope.of(context))) {
        setState(() => message = '预览失败或服务版本不支持，现有资料未更改。');
      }
    } finally {
      if (mounted && requestSeq == seq) setState(() => busy = false);
    }
  }

  Future<void> apply() async {
    final app = AveraAppScope.of(context);
    if (busy ||
        outcomeUnknown ||
        selected.isEmpty ||
        previewId.isEmpty ||
        !valid(app))
      return;
    final requestSeq = ++seq;
    final chosen = selected.toList();
    final token = previewId;
    setState(() {
      busy = true;
      previewId = '';
    });
    try {
      final result = await app.api.postJsonOnce(
        '/api/v1/items/${widget.itemId}/scrape-apply',
        body: {'fields': chosen, 'preview_id': token},
      );
      if (!mounted || requestSeq != seq || !valid(AveraAppScope.of(context)))
        return;
      final changed = result['changed'];
      if (result['ok'] == true &&
          changed is List &&
          chosen.every(changed.contains)) {
        Navigator.of(context).pop(true);
      } else {
        setState(() => message = '未收到明确保存回执，请返回影片详情核对。');
      }
    } catch (_) {
      if (mounted && requestSeq == seq && valid(AveraAppScope.of(context))) {
        setState(() {
          outcomeUnknown = true;
          message = '保存结果未明，请返回影片详情核对，再决定是否重新预览。';
        });
      }
    } finally {
      if (mounted && requestSeq == seq) setState(() => busy = false);
    }
  }

  Widget value(String text) {
    if (text.startsWith('data:image/') && text.contains(',')) {
      try {
        return Image.memory(
          base64Decode(text.split(',').last),
          height: 120,
          fit: BoxFit.contain,
        );
      } catch (_) {
        return const Text('图片预览不可用');
      }
    }
    return Text(text.isEmpty ? '无' : text);
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    if (!valid(app))
      return const Scaffold(body: Center(child: Text('账号已切换或没有管理权限，请返回。')));
    return Scaffold(
      appBar: AppBar(title: const Text('按字段更新资料')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          const Text('选择要查询的资料。预览会查询已启用的来源；只有再次选择并确认才会保存。'),
          Wrap(
            spacing: 8,
            children: [
              for (final field in fields.entries)
                FilterChip(
                  label: Text(field.value),
                  selected: requested.contains(field.key),
                  onSelected:
                      busy
                          ? null
                          : (v) => setState(() {
                            v
                                ? requested.add(field.key)
                                : requested.remove(field.key);
                            previewId = '';
                            lines = [];
                            selected.clear();
                            message = '';
                          }),
                ),
            ],
          ),
          FilledButton(
            onPressed:
                busy || requested.isEmpty || outcomeUnknown ? null : preview,
            child: Text(busy ? '处理中…' : '查询并预览'),
          ),
          if (message.isNotEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 12),
              child: Text(message),
            ),
          for (final line in lines) ...[
            const Divider(),
            Text(
              fields['${line['field']}'] ?? '${line['field']}',
              style: Theme.of(context).textTheme.titleMedium,
            ),
            const Text('当前'),
            value('${line['current'] ?? ''}'),
            const Text('候选'),
            value('${line['candidate'] ?? ''}'),
            Text('来源：${line['source'] ?? ''} ${line['reason'] ?? ''}'),
            if (previewId.isNotEmpty &&
                '${line['candidate'] ?? ''}'.isNotEmpty &&
                '${line['reason'] ?? ''}'.isEmpty)
              CheckboxListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('应用此字段'),
                value: selected.contains('${line['field']}'),
                onChanged:
                    busy
                        ? null
                        : (v) => setState(() {
                          final key = '${line['field']}';
                          v == true ? selected.add(key) : selected.remove(key);
                        }),
              ),
          ],
          if (previewId.isNotEmpty)
            FilledButton(
              onPressed: busy || selected.isEmpty ? null : apply,
              child: Text('确认保存所选 ${selected.length} 项'),
            ),
        ],
      ),
    );
  }
}
