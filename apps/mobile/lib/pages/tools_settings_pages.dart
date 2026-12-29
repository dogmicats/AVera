import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../core/app_state.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/fx.dart';
import '../widgets/local_copies.dart';
import '../widgets/media_warmup.dart';
import '../widgets/recent_preview.dart';
import '../widgets/vision_engine.dart';
import '../widgets/server_update_card.dart';
import '../widgets/phone_update_card.dart';
import '../widgets/glass_kit.dart';
import 'account_workbench_page.dart';
import 'connection_page.dart';
import 'player_page.dart';
import 'site_rules.dart';
import 'storage_usage_page.dart';

/// Online Subtitle Workbench Page (1:1 from amane-hap SubtitleManagerPage.ets).
class SubtitleWorkbenchPage extends StatefulWidget {
  const SubtitleWorkbenchPage({super.key});

  @override
  State<SubtitleWorkbenchPage> createState() => _SubtitleWorkbenchPageState();
}

class _SubtitleWorkbenchPageState extends State<SubtitleWorkbenchPage> {
  bool _loading = true;
  bool _clearing = false;
  Map<String, dynamic> _health = const {};
  List<Map<String, dynamic>> _owned = const [];
  List<Map<String, dynamic>> _tasks = const [];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    setState(() => _loading = true);
    try {
      final res = await Future.wait([
        app.api.getJson('/api/v1/subtitles/health').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/subtitles/owned').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/subtitles/auto/tasks').catchError((_) => <String, dynamic>{}),
      ]);
      if (!mounted) return;
      setState(() {
        _health = res[0];
        _owned = ((res[1]['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
        _tasks = ((res[2]['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
        _loading = false;
      });
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            const NavHeader(title: '字幕管理', subtitle: '健康度巡检 · 自动补全 · 已有外挂字幕'),
            Expanded(
              child: _loading
                  ? Center(child: CircularProgressIndicator(color: pal.accent))
                  : ListView(
                      padding: const EdgeInsets.fromLTRB(16, 4, 16, 36),
                      children: [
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
                              Text(
                                '库内影片：${_health['total'] ?? 0} 部 · 已有外挂字幕：${_owned.length} 份 · 最近任务：${_tasks.length} 次',
                                style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                              ),
                              if (_tasks.isNotEmpty && AveraAppScope.of(context).isAdmin) ...[
                                const SizedBox(height: 10),
                                Row(
                                  children: [
                                    OutlinedButton.icon(
                                      icon: const Icon(Icons.cleaning_services_outlined, size: 15),
                                      label: Text(_clearing ? '清理中…' : '清理全部已结束记录'),
                                      onPressed: _clearing
                                          ? null
                                          : () async {
                                              final confirmed = await showDialog<bool>(
                                                context: context,
                                                builder: (ctx) => AlertDialog(
                                                  title: const Text('清理全部已结束任务记录'),
                                                  content: const Text('将移除全库所有已完成、已失败或已取消的历史字幕任务记录（进行中/排队任务保留）。确定继续？'),
                                                  actions: [
                                                    TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: const Text('取消')),
                                                    FilledButton(onPressed: () => Navigator.of(ctx).pop(true), child: const Text('确认清理')),
                                                  ],
                                                ),
                                              );
                                              if (confirmed != true || !mounted) return;
                                              final app = AveraAppScope.of(context);
                                              setState(() => _clearing = true);
                                              try {
                                                final res = await app.api.postJson('/api/v1/subtitles/auto/tasks/clear', body: const {});
                                                final removed = (res['removed'] as num?)?.toInt() ?? 0;
                                                if (mounted) {
                                                  ScaffoldMessenger.of(context).showSnackBar(
                                                    SnackBar(
                                                      content: Text(
                                                        removed > 0
                                                            ? '已清理 $removed 条已结束的字幕任务记录'
                                                            : '当前没有可清理的已结束任务记录',
                                                      ),
                                                    ),
                                                  );
                                                }
                                                await _load();
                                              } catch (_) {
                                                if (mounted) {
                                                  ScaffoldMessenger.of(context).showSnackBar(
                                                    const SnackBar(content: Text('清理失败，请检查管理员权限')),
                                                  );
                                                }
                                              } finally {
                                                if (mounted) setState(() => _clearing = false);
                                              }
                                            },
                                    ),
                                    const SizedBox(width: 8),
                                    TextButton(onPressed: _load, child: const Text('刷新')),
                                  ],
                                ),
                              ],
                            ],
                          ),
                        ),
                        const SizedBox(height: 16),
                        SectionHead(title: '已缓存字幕', count: '${_owned.length}'),
                        const SizedBox(height: 8),
                        if (_owned.isEmpty)
                          const AveraEmptyState(icon: Icons.subtitles_off_outlined, title: '暂无已缓存外挂字幕')
                        else
                          for (final s in _owned.take(30))
                            ListTile(
                              dense: true,
                              tileColor: pal.card,
                              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                              title: Text(
                                '${s['filename'] ?? s['canonical_key'] ?? ''}',
                                style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                              ),
                              subtitle: Text(
                                '${s['canonical_key'] ?? ''} · ${s['source'] ?? 'local'}',
                                style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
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

/// Offline Downloads & Storage Quota Page (1:1 from amane-hap OfflinePage.ets).
class OfflinePage extends StatelessWidget {
  const OfflinePage({super.key});

  static const _statusText = {'done': '已完成', 'run': '下载中', 'pause': '已暂停', 'fail': '下载失败'};

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(
              title: '离线下载与缓存配额',
              subtitle: '已用 ${sizeText(app.offlineTotalBytes)} / ${app.offlineMaxGb <= 0 ? "不限" : "${app.offlineMaxGb} GB"}',
              trailing: app.offlineTasks.isNotEmpty
                  ? GlassCapsule(
                      label: '全部清理',
                      fontSize: 11,
                      onTap: () => app.clearAllOfflineTasks(),
                    )
                  : null,
            ),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(16, 4, 16, 36),
                children: [
                  Material(
                    color: pal.card,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(14),
                      side: const BorderSide(color: AveraTokens.stroke),
                    ),
                    clipBehavior: Clip.antiAlias,
                    child: Padding(
                      padding: const EdgeInsets.all(14),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          SwitchListTile(
                            contentPadding: EdgeInsets.zero,
                            title: const Text('仅 Wi-Fi 下载', style: TextStyle(fontSize: 14, color: AveraTokens.textPrimary)),
                            subtitle: const Text('避免消耗移动蜂窝流量', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                            value: app.offlineWifiOnly,
                            activeThumbColor: pal.accent,
                            onChanged: (v) => app.setOfflineWifiOnly(v),
                          ),
                          const Divider(color: AveraTokens.stroke),
                          const Text('离线空间配额上限', style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                          const SizedBox(height: 8),
                          DiscretePillSelector<int>(
                            options: const [4, 8, 16, 0],
                            current: app.offlineMaxGb,
                            labelBuilder: (g) => g <= 0 ? '不限' : '$g GB',
                            onSelected: (g) => app.setOfflineMaxGb(g),
                          ),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),
                  SectionHead(title: '缓存队列', count: '${app.offlineTasks.length}'),
                  const SizedBox(height: 8),
                  if (app.offlineTasks.isEmpty)
                    const AveraEmptyState(
                      icon: Icons.download_for_offline_outlined,
                      title: '还没有离线缓存影片',
                      subtitle: '在任意影片详情页点「下载」即可缓存至本机离线播放。',
                    )
                  else
                    for (final t in app.offlineTasks)
                      Builder(
                        builder: (context) {
                          final playable = app.hasValidOfflineFile(t);
                          final err = app.offlineTaskError(t);
                          final showErr = t.status == 'fail' || (t.status == 'pause' && err.isNotEmpty) || (t.status == 'done' && !playable);
                          final progress = app.offlineProgress(t.canonicalKey, t.fileKey);
                          final label = t.status == 'done' && !playable ? '文件失效' : (_statusText[t.status] ?? '等待中');
                          return Container(
                            margin: const EdgeInsets.only(bottom: 10),
                            padding: const EdgeInsets.all(12),
                            decoration: BoxDecoration(
                              color: pal.card,
                              borderRadius: BorderRadius.circular(12),
                              border: Border.all(color: AveraTokens.stroke),
                            ),
                            child: Row(
                              children: [
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Text('${t.number} · ${t.title}', maxLines: 1, overflow: TextOverflow.ellipsis,
                                          style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary)),
                                      const SizedBox(height: 4),
                                      Text('状态：$label · ${sizeText(t.doneBytes)}${t.totalBytes > 0 ? " / ${sizeText(t.totalBytes)}" : ""}',
                                          style: const TextStyle(fontSize: 11, color: AveraTokens.textDim)),
                                      if (playable && progress != null)
                                        Text('本机观看进度：${Duration(seconds: progress['position']!.floor()).toString().split('.').first}',
                                            style: const TextStyle(fontSize: 11, color: AveraTokens.textDim)),
                                      if (showErr) ...[
                                        const SizedBox(height: 3),
                                        Text(err.isNotEmpty ? err : (t.status == 'done' ? '本地文件已丢失或无效，请重新下载' : '下载未完成，请点击重试'),
                                            maxLines: 2, overflow: TextOverflow.ellipsis,
                                            style: const TextStyle(fontSize: 11, color: AveraTokens.danger)),
                                      ],
                                      if (t.status == 'run') ...[
                                        const SizedBox(height: 6),
                                        LinearProgressIndicator(value: t.totalBytes > 0 ? t.ratio : null, color: pal.accent, backgroundColor: pal.cardHi),
                                      ],
                                    ],
                                  ),
                                ),
                                if (playable)
                                  IconButton(
                                    icon: Icon(Icons.play_circle_fill_rounded, color: pal.accent),
                                    onPressed: () => Navigator.of(context).push(
                                      MaterialPageRoute(
                                        builder: (_) => AveraPlayerPage(
                                          canonicalKey: t.canonicalKey, number: t.number, title: t.title, streamUrl: t.localPath, fileKey: t.fileKey, offline: true,
                                        ),
                                      ),
                                    ),
                                  )
                                else if (t.status == 'run')
                                  IconButton(icon: const Icon(Icons.pause_rounded, color: AveraTokens.textDim), onPressed: () => app.pauseOfflineTask(t))
                                else
                                  IconButton(
                                    icon: Icon(t.status == 'pause' ? Icons.play_arrow_rounded : Icons.refresh_rounded, color: pal.accent),
                                    onPressed: () async {
                                      final msg = await app.enqueueOfflineDownload(
                                        canonicalKey: t.canonicalKey, fileKey: t.fileKey, number: t.number, title: t.title, streamUrl: t.url, poster: t.poster,
                                      );
                                      if (context.mounted && msg.isNotEmpty) {
                                        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
                                      }
                                    },
                                  ),
                                IconButton(icon: const Icon(Icons.delete_outline_rounded, color: AveraTokens.danger), onPressed: () => app.removeOfflineTask(t)),
                              ],
                            ),
                          );
                        },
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

/// Cast & Temporary Read-Only CastToken Management Page.
class CastTokenPage extends StatefulWidget {
  const CastTokenPage({super.key});

  @override
  State<CastTokenPage> createState() => _CastTokenPageState();
}

class _CastTokenPageState extends State<CastTokenPage> {
  List<Map<String, dynamic>> _tokens = const [];
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    setState(() => _loading = true);
    try {
      final res = await app.api.getJson('/api/v1/cast/tokens');
      if (mounted) {
        setState(() {
          _tokens = ((res['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
          _loading = false;
        });
      }
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _createToken() async {
    final app = AveraAppScope.of(context);
    try {
      final res = await app.api.postJson('/api/v1/cast/tokens', body: {'label': 'Mobile Cast', 'ttl_hours': 12});
      final tok = '${res['token'] ?? ''}';
      if (tok.isNotEmpty) {
        await Clipboard.setData(ClipboardData(text: tok));
      }
      await _load();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('已签发只读投屏口令并复制到剪贴板')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('签发失败：$e')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            NavHeader(
              title: '投屏与只读口令',
              subtitle: '支持外部播放器与局域网电视临时直链',
              trailing: GlassPrimaryButton(label: '+ 新口令', height: 34, onTap: _createToken),
            ),
            Expanded(
              child: _loading
                  ? Center(child: CircularProgressIndicator(color: pal.accent))
                  : _tokens.isEmpty
                      ? AveraEmptyState(
                          icon: Icons.cast_connected_rounded,
                          title: '暂无生效中的投屏口令',
                          actionLabel: '签发临时投屏口令',
                          onAction: _createToken,
                        )
                      : ListView.separated(
                          padding: const EdgeInsets.all(16),
                          itemCount: _tokens.length,
                          separatorBuilder: (_, _) => const SizedBox(height: 8),
                          itemBuilder: (_, i) {
                            final t = _tokens[i];
                            final tok = '${t['token'] ?? ''}';
                            return ListTile(
                              tileColor: pal.card,
                              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                              title: Text(
                                '${t['label'] ?? '投屏口令'} · ${tok.length > 10 ? tok.substring(0, 10) : tok}…',
                                style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 13.5),
                              ),
                              subtitle: Text(
                                '到期：${t['expires_at'] ?? ''}',
                                style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                              ),
                              trailing: IconButton(
                                icon: const Icon(Icons.delete_outline_rounded, color: AveraTokens.danger),
                                onPressed: () async {
                                  await app.api.deleteJson('/api/v1/cast/tokens/${Uri.encodeComponent(tok)}');
                                  _load();
                                },
                              ),
                            );
                          },
                        ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Unified Mobile Settings Hub (aligned 1:1 with HarmonyOS SettingsPage.ets).
class SettingsHubPage extends StatelessWidget {
  const SettingsHubPage({super.key});

  Widget _group(AveraPalette pal, List<Widget> rows) => Material(
        color: pal.card,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(18),
          side: const BorderSide(color: AveraTokens.stroke, width: 0.75),
        ),
        clipBehavior: Clip.antiAlias,
        child: Column(
          children: [
            for (int i = 0; i < rows.length; i++) ...[
              if (i > 0) const SettingsRowDivider(indent: 62),
              rows[i],
            ],
          ],
        ),
      );

  Widget _item(
    BuildContext context,
    IconData icon,
    String title,
    String desc,
    VoidCallback onTap, {
    String? summary,
  }) {
    final pal = AveraThemeScope.paletteOf(context);
    return ListTile(
      leading: Container(
        width: 34,
        height: 34,
        decoration: BoxDecoration(
          color: pal.accent.withValues(alpha: 0.14),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Icon(icon, size: 18, color: pal.ink),
      ),
      title: Text(title, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w500, color: AveraTokens.textPrimary)),
      subtitle: Text(desc, maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (summary != null && summary.isNotEmpty) ...[
            Text(summary, style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim)),
            const SizedBox(width: 4),
          ],
          const Icon(Icons.chevron_right_rounded, size: 18, color: AveraTokens.textFaint),
        ],
      ),
      onTap: onTap,
    );
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final ver = app.capabilities.version.isNotEmpty ? app.capabilities.version : '1.0.1';

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            const NavHeader(title: '设置', subtitle: '账号连接 · 外观播放 · 片库管理 · 更新'),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(16, 6, 16, 40),
                children: [
                  const SectionHead(title: '账号与连接'),
                  const SizedBox(height: 8),
                  _group(pal, [
                    _item(
                      context,
                      Icons.wifi_rounded,
                      '服务器与连接',
                      '局域网 / 外网切换、搜服与换服',
                      () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const ConnectionPage())),
                      summary: app.isLoggedIn ? (app.api.onWan ? '外网' : '局域网') : '未连接',
                    ),
                    if (app.isLoggedIn)
                      _item(
                        context,
                        Icons.manage_accounts_outlined,
                        '账号与在线设备',
                        '昵称头像、修改密码、在线设备与切号',
                        () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const AccountSelfServicePage())),
                        summary: app.displayName.isNotEmpty ? app.displayName : app.username,
                      ),
                    if (app.canCast)
                      _item(
                        context,
                        Icons.cast_rounded,
                        '投屏口令',
                        '局域网电视与外部播放器只读直链',
                        () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const CastTokenPage())),
                      ),
                  ]),
                  const SizedBox(height: 16),

                  const SectionHead(title: '外观与播放'),
                  const SizedBox(height: 8),
                  _group(pal, [
                    _item(
                      context,
                      Icons.palette_outlined,
                      '外观、标题与播放设置',
                      '8 套宝石色、列数、卡片标题与画中画',
                      () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const SettingsPage())),
                      summary: '${pal.name} · ${app.preferences.gridColumns}列',
                    ),
                  ]),
                  const SizedBox(height: 16),

                  const SectionHead(title: '片库与管理'),
                  const SizedBox(height: 8),
                  _group(pal, [
                    _item(
                      context,
                      Icons.subtitles_outlined,
                      '字幕管理',
                      '全库字幕体检与批量补齐',
                      () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const SubtitleWorkbenchPage())),
                    ),
                    if (app.isLoggedIn && app.isAdmin) ...[
                      _item(
                        context,
                        Icons.pie_chart_outline_rounded,
                        '空间占用与数据表',
                        '缓存安全清理与数据库 180 张表中文明细',
                        () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const StorageUsagePage())),
                      ),
                      _item(
                        context,
                        Icons.auto_awesome_outlined,
                        'AI 模型配置与空闲补齐',
                        '大模型 API 接口、15 分钟空闲自动补齐与视觉引擎',
                        () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const AiWarmupSettingsPage())),
                      ),
                      _item(
                        context,
                        Icons.admin_panel_settings_outlined,
                        '用户与权限',
                        '多用户片库授权、能力配额与发现设置',
                        () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const AdminWorkbenchPage())),
                      ),
                      _item(
                        context,
                        Icons.public_outlined,
                        '站点网址修复',
                        '站点换址、检查更新和撤回',
                        () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const SiteRulesPage())),
                      ),
                    ],
                  ]),
                  const SizedBox(height: 16),

                  const SectionHead(title: '更新与关于'),
                  const SizedBox(height: 8),
                  _group(pal, [
                    _item(
                      context,
                      Icons.system_update_outlined,
                      '版本更新与日志',
                      '检查手机端与服务端更新并查看更新日志',
                      () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const UpdateAndChangelogPage())),
                      summary: 'v$ver',
                    ),
                  ]),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Dedicated Admin AI Model Config, 15-min Idle Auto-Fill & Vision/Media Warmup Subpage.
class AiWarmupSettingsPage extends StatefulWidget {
  const AiWarmupSettingsPage({super.key});

  @override
  State<AiWarmupSettingsPage> createState() => _AiWarmupSettingsPageState();
}

class _AiWarmupSettingsPageState extends State<AiWarmupSettingsPage> {
  final TextEditingController _baseUrlCtrl = TextEditingController();
  final TextEditingController _modelCtrl = TextEditingController();
  final TextEditingController _apiKeyCtrl = TextEditingController();
  final TextEditingController _dailyMaxCtrl = TextEditingController(text: '30');
  bool _loading = true;
  bool _saving = false;
  bool _loadFailed = false;
  bool _paused = false;
  bool _offpeakOnly = false;
  String _keyHint = '';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadConfig();
    });
  }

  @override
  void dispose() {
    _baseUrlCtrl.dispose();
    _modelCtrl.dispose();
    _apiKeyCtrl.dispose();
    _dailyMaxCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadConfig() async {
    final app = AveraAppScope.of(context);
    setState(() {
      _loading = true;
      _loadFailed = false;
    });
    try {
      final res = await app.api.getJson('/api/user/ai/config');
      if (!mounted) return;
      final cfg = (res['config'] is Map ? Map<String, dynamic>.from(res['config'] as Map) : res);
      final wStart = (cfg['window_start_hour'] as num?)?.toInt() ?? 0;
      final wEnd = (cfg['window_end_hour'] as num?)?.toInt() ?? 24;
      final hasKey = cfg['api_key_set'] == true || cfg['llm_api_key_set'] == true || cfg['has_api_key'] == true;
      final hint = '${cfg['api_key_hint'] ?? cfg['llm_api_key_hint'] ?? cfg['api_key_masked'] ?? '***'}';
      setState(() {
        _baseUrlCtrl.text = '${cfg['base_url'] ?? cfg['llm_base_url'] ?? ''}';
        _modelCtrl.text = '${cfg['model'] ?? cfg['llm_model'] ?? ''}';
        _dailyMaxCtrl.text = '${cfg['daily_backfill_item_limit'] ?? cfg['daily_max_films'] ?? 20}';
        _paused = cfg['paused'] == true;
        _offpeakOnly = !(wStart == 0 && (wEnd == 24 || wEnd == 0));
        _keyHint = hasKey ? '已配置 ($hint)' : '未配置密钥';
        _loading = false;
        _loadFailed = false;
      });
    } catch (_) {
      if (mounted) {
        setState(() {
          _loading = false;
          _loadFailed = true;
        });
      }
    }
  }

  Future<void> _saveConfig() async {
    if (_saving || _loadFailed) return;
    final app = AveraAppScope.of(context);
    final wantUrl = _baseUrlCtrl.text.trim();
    final wantModel = _modelCtrl.text.trim();
    final wantDaily = int.tryParse(_dailyMaxCtrl.text.trim());
    if (wantDaily == null || wantDaily < 0) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('每日处理片数请输入非负整数')));
      return;
    }
    setState(() => _saving = true);
    try {
      final patch = <String, dynamic>{
        'base_url': wantUrl,
        if (wantModel.isNotEmpty) 'model': wantModel,
        'daily_backfill_item_limit': wantDaily,
        'window_start_hour': _offpeakOnly ? 1 : 0,
        'window_end_hour': _offpeakOnly ? 7 : 24,
        if (_apiKeyCtrl.text.trim().isNotEmpty) 'api_key': _apiKeyCtrl.text.trim(),
      };
      final putRes = await app.api.putJson('/api/user/ai/config', body: patch);
      if (putRes['ok'] == false) {
        throw Exception('${putRes['error'] ?? '配置写入被服务端拒绝'}');
      }
      final pauseRes = await app.api.postJson('/api/v1/llm/pause', query: {'paused': _paused ? 'true' : 'false'}, body: {'paused': _paused});
      if (pauseRes['ok'] == false) {
        throw Exception('${pauseRes['error'] ?? '暂停状态更新失败'}');
      }
      _apiKeyCtrl.clear();
      // 保存后立即回读校验真实持久化值
      final verify = await app.api.getJson('/api/user/ai/config');
      if (!mounted) return;
      final vcfg = (verify['config'] is Map ? Map<String, dynamic>.from(verify['config'] as Map) : verify);
      final actualPaused = vcfg['paused'] == true;
      final actualDaily = (vcfg['daily_backfill_item_limit'] as num?)?.toInt();
      final actualModel = '${vcfg['model'] ?? ''}'.trim();
      final mismatches = <String>[];
      if (actualPaused != _paused) mismatches.add('暂停状态');
      if (actualDaily != wantDaily) mismatches.add('每日上限');
      if (wantModel.isNotEmpty && actualModel != wantModel) mismatches.add('模型名称');
      await _loadConfig();
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            mismatches.isEmpty
                ? 'AI 配置与暂停状态已保存并核验生效'
                : '部分字段未生效（${mismatches.join('、')}），请检查服务端权限或版本',
          ),
        ),
      );
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('保存配置失败：$e')));
      }
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            const NavHeader(title: 'AI 模型配置与空闲补齐', subtitle: '接口密钥、15 分钟空闲自动补齐与视觉引擎'),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(16, 6, 16, 40),
                children: [
                  Container(
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: pal.card,
                      borderRadius: BorderRadius.circular(14),
                      border: Border.all(color: AveraTokens.stroke, width: 0.75),
                    ),
                    child: _loading
                        ? const SizedBox(height: 100, child: Center(child: CircularProgressIndicator()))
                        : Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              const Text('大模型接口配置',
                                  style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary)),
                              const SizedBox(height: 10),
                              TextField(
                                controller: _baseUrlCtrl,
                                style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                                decoration: const InputDecoration(
                                  labelText: '接口地址 (Base URL)',
                                  hintText: 'https://api.deepseek.com/v1',
                                  isDense: true,
                                ),
                              ),
                              const SizedBox(height: 8),
                              TextField(
                                controller: _modelCtrl,
                                style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                                decoration: const InputDecoration(
                                  labelText: '模型名称',
                                  hintText: 'deepseek-chat',
                                  isDense: true,
                                ),
                              ),
                              const SizedBox(height: 8),
                              TextField(
                                controller: _apiKeyCtrl,
                                obscureText: true,
                                style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                                decoration: InputDecoration(
                                  labelText: 'API Key（留空保持不变）',
                                  hintText: _keyHint,
                                  isDense: true,
                                ),
                              ),
                              const SizedBox(height: 8),
                              TextField(
                                controller: _dailyMaxCtrl,
                                keyboardType: TextInputType.number,
                                style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                                decoration: const InputDecoration(
                                  labelText: '每日最多自动处理片数',
                                  isDense: true,
                                ),
                              ),
                              const SizedBox(height: 10),
                              Material(
                                type: MaterialType.transparency,
                                child: Column(mainAxisSize: MainAxisSize.min, children: [
                              SwitchListTile(
                                contentPadding: EdgeInsets.zero,
                                dense: true,
                                title: const Text('仅在夜间低谷期（01:00–07:00）批量补齐', style: TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
                                value: _offpeakOnly,
                                onChanged: (v) => setState(() => _offpeakOnly = v),
                              ),
                              SwitchListTile(
                                contentPadding: EdgeInsets.zero,
                                dense: true,
                                title: const Text('全局紧急暂停 AI 自动任务', style: TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
                                value: _paused,
                                onChanged: (v) => setState(() => _paused = v),
                              ),
                                ]),
                              ),
                              if (_loadFailed) ...[
                                const SizedBox(height: 6),
                                Row(
                                  children: [
                                    const Expanded(
                                      child: Text('读取当前 AI 配置失败，已禁止覆盖保存', style: TextStyle(fontSize: 12, color: Colors.orangeAccent)),
                                    ),
                                    TextButton(onPressed: _loadConfig, child: const Text('重新读取')),
                                  ],
                                ),
                              ],
                              const SizedBox(height: 8),
                              SizedBox(
                                width: double.infinity,
                                child: FilledButton(
                                  onPressed: (_saving || _loadFailed) ? null : _saveConfig,
                                  child: Text(_saving ? '保存并核验中…' : '保存 AI 配置'),
                                ),
                              ),
                            ],
                          ),
                  ),
                  const SizedBox(height: 12),
                  const VisionEngineCard(),
                  const SizedBox(height: 12),
                  const MediaWarmupCard(),
                  const SizedBox(height: 12),
                  const LocalCopiesEntryCard(),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Dedicated Updates & User Changelog Subpage.
class UpdateAndChangelogPage extends StatefulWidget {
  const UpdateAndChangelogPage({super.key});

  @override
  State<UpdateAndChangelogPage> createState() => _UpdateAndChangelogPageState();
}

class _UpdateAndChangelogPageState extends State<UpdateAndChangelogPage> {
  String _changelogText = '';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _loadManifest());
  }

  Future<void> _loadManifest() async {
    final app = AveraAppScope.of(context);
    try {
      final res = await app.api.getJson('/api/v1/update/manifest');
      if (mounted) {
        setState(() => _changelogText = '${res['changelog_user'] ?? res['notes'] ?? ''}');
      }
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            const NavHeader(title: '版本更新与日志', subtitle: '客户端与服务端版本检查'),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(16, 6, 16, 40),
                children: [
                  const PhoneUpdateCard(margin: EdgeInsets.zero),
                  if (app.isAdmin) ...[
                    const SizedBox(height: 12),
                    const ServerUpdateCard(),
                  ],
                  if (_changelogText.isNotEmpty) ...[
                    const SizedBox(height: 18),
                    const SectionHead(title: '版本更新日志'),
                    const SizedBox(height: 8),
                    Container(
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: pal.card,
                        borderRadius: BorderRadius.circular(14),
                        border: Border.all(color: AveraTokens.stroke),
                      ),
                      child: Text(
                        _changelogText,
                        style: const TextStyle(fontSize: 12, height: 1.55, color: AveraTokens.textDim),
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Appearance, Card Title Template & Playback Continuity Settings Page.
class SettingsPage extends StatefulWidget {
  const SettingsPage({super.key});

  @override
  State<SettingsPage> createState() => _SettingsPageState();
}

class _SettingsPageState extends State<SettingsPage> {
  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final prefs = app.preferences;

    const demoItem = MediaItem(
      id: 0,
      canonicalKey: 'DEMO-001',
      number: 'DEMO-001',
      title: '午夜星海与城市微光',
      originalTitle: 'Midnight Starlight',
      actors: ['林初夏', '浅川璃', '白石葵'],
      studio: 'AVera Studio',
      series: '暗夜精选',
      releaseDate: '2026-06-15',
    );
    final previewTitle = formatDisplayTitle(
      demoItem,
      fields: prefs.cardTitleFields,
      separator: prefs.cardTitleSeparator,
    );

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        child: Column(
          children: [
            const NavHeader(title: '外观、播放与偏好设置', subtitle: '自动同步云端偏好 · 8 套官方宝石色'),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.fromLTRB(16, 4, 16, 40),
                children: [
                  // 1. Live Theme Preview Card (verifies onAccent readability on Amber/Graphite/Teal/Mint!)
                  Container(
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: pal.card,
                      borderRadius: BorderRadius.circular(16),
                      border: Border.all(color: AveraTokens.stroke),
                    ),
                    child: Row(
                      children: [
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                '实时预览 · ${pal.name}（${pal.hint}）',
                                style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: pal.ink),
                              ),
                              const SizedBox(height: 6),
                              Text(
                                previewTitle,
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(width: 10),
                        GlassPrimaryButton(
                          label: '立即播放',
                          icon: Icons.play_arrow_rounded,
                          height: 36,
                          onTap: () {},
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 16),

                  // 2. 8 Official Gemstone Palettes Grid
                  const SectionHead(title: '8 套受控宝石色系'),
                  const SizedBox(height: 10),
                  GridView.builder(
                    shrinkWrap: true,
                    physics: const NeverScrollableScrollPhysics(),
                    itemCount: AveraTokens.palettes.length,
                    gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                      crossAxisCount: 4,
                      crossAxisSpacing: 8,
                      mainAxisSpacing: 10,
                      childAspectRatio: 0.92,
                    ),
                    itemBuilder: (_, i) {
                      final p = AveraTokens.palettes[i];
                      final picked = p.key == pal.key;
                      return GestureDetector(
                        onTap: () => app.setTheme(p.key),
                        child: Column(
                          children: [
                            Container(
                              width: 44,
                              height: 44,
                              decoration: BoxDecoration(
                                shape: BoxShape.circle,
                                gradient: LinearGradient(
                                  begin: Alignment.topLeft,
                                  end: Alignment.bottomRight,
                                  colors: [p.accent, p.accent2],
                                ),
                                border: Border.all(
                                  color: picked ? p.ink : AveraTokens.stroke,
                                  width: picked ? 2 : 0.75,
                                ),
                              ),
                              alignment: Alignment.center,
                              child: picked
                                  ? Icon(Icons.check_rounded, size: 20, color: p.onAccent)
                                  : null,
                            ),
                            const SizedBox(height: 4),
                            Text(
                              p.name,
                              style: TextStyle(
                                fontSize: 11.5,
                                fontWeight: picked ? FontWeight.bold : FontWeight.normal,
                                color: picked ? p.ink : AveraTokens.textDim,
                              ),
                            ),
                          ],
                        ),
                      );
                    },
                  ),
                  const SizedBox(height: 18),

                  // 3. Card Display Title Template (DESIGN_UI_RULES §2.1)
                  SectionHead(
                    title: '片库卡片展示标题模板',
                    trailing: GestureDetector(
                      onTap: () => app.setCardTitleTemplate(kDefaultCardTitleFields, ' · '),
                      child: Text('恢复默认', style: TextStyle(fontSize: 11.5, color: pal.ink)),
                    ),
                  ),
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: kCardTitleFieldLabels.entries.map((e) {
                      final enabled = prefs.cardTitleFields.contains(e.key);
                      return GlassCapsule(
                        label: enabled
                            ? '${prefs.cardTitleFields.indexOf(e.key) + 1}. ${e.value}'
                            : e.value,
                        active: enabled,
                        fontSize: 11.5,
                        onTap: () {
                          final next = List<String>.from(prefs.cardTitleFields);
                          if (enabled) {
                            next.remove(e.key);
                          } else {
                            next.add(e.key);
                          }
                          app.setCardTitleTemplate(next, prefs.cardTitleSeparator);
                        },
                      );
                    }).toList(),
                  ),
                  const SizedBox(height: 18),

                  // 4. Layout Density (Discrete Pills — NO Slider inside scrollable page!)
                  const SectionHead(title: '列表密度（支持双指捏合）'),
                  const SizedBox(height: 8),
                  const Text('海报网格列数（2–4 列）', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                  const SizedBox(height: 6),
                  DiscretePillSelector<int>(
                    options: const [2, 3, 4],
                    current: prefs.gridColumns,
                    labelBuilder: (n) => '$n 列',
                    onSelected: (n) => app.setGridColumns(n),
                  ),
                  const SizedBox(height: 10),
                  const Text('剧照瀑布流列数（1–4 列，独立持久化）', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                  const SizedBox(height: 6),
                  DiscretePillSelector<int>(
                    options: const [1, 2, 3, 4],
                    current: prefs.stillColumns,
                    labelBuilder: (n) => '$n 列',
                    onSelected: (n) => app.setStillColumns(n),
                  ),
                  const SizedBox(height: 18),

                  // 5. Playback Continuity Settings (Default OFF, Mutually Exclusive, Screen Lock Stops)
                  const SectionHead(title: '播放连续性与隐私保护'),
                  const SizedBox(height: 8),
                  Material(
                    color: pal.card,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(14),
                      side: const BorderSide(color: AveraTokens.stroke),
                    ),
                    clipBehavior: Clip.antiAlias,
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
                      child: Column(
                        children: [
                          SwitchListTile(
                            contentPadding: EdgeInsets.zero,
                            title: const Text('退后台自动系统画中画（PiP）', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                            subtitle: Text(app.pipSupported ? '默认关闭；开启后与后台音频自动互斥' : '当前系统暂不支持系统画中画，已保留后台音频播放', style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                            value: app.pipSupported && app.playerPipAuto,
                            activeThumbColor: pal.accent,
                            onChanged: app.pipSupported ? (v) => app.setPlayerPipAuto(v) : null,
                          ),
                          const Divider(color: AveraTokens.stroke, height: 1),
                          SwitchListTile(
                            contentPadding: EdgeInsets.zero,
                            title: const Text('退后台继续音频播放', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                            subtitle: const Text('默认关闭；无论是否开启，锁屏立刻停止播放', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                            value: app.playerBgPlay,
                            activeThumbColor: pal.accent,
                            onChanged: (v) => app.setPlayerBgPlay(v),
                          ),
                          const Divider(color: AveraTokens.stroke, height: 1),
                          SwitchListTile(
                            contentPadding: EdgeInsets.zero,
                            title: const Text('刷一刷上下留白铺模糊封面', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                            subtitle: const Text('关闭则使用纯黑曜石留白', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                            value: app.shortsPosterBg,
                            activeThumbColor: pal.accent,
                            onChanged: (v) => app.setShortsPosterBg(v),
                          ),
                          const RecentPreviewTile(),
                        ],
                      ),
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
