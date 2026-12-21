import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../core/app_state.dart';
import '../core/formatters.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/local_copies.dart';
import '../widgets/media_warmup.dart';
import '../widgets/recent_preview.dart';
import '../widgets/vision_engine.dart';
import '../widgets/server_update_card.dart';
import '../widgets/phone_update_card.dart';
import '../widgets/glass_kit.dart';
import 'player_page.dart';

/// Online Subtitle Workbench Page (1:1 from amane-hap SubtitleManagerPage.ets).
class SubtitleWorkbenchPage extends StatefulWidget {
  const SubtitleWorkbenchPage({super.key});

  @override
  State<SubtitleWorkbenchPage> createState() => _SubtitleWorkbenchPageState();
}

class _SubtitleWorkbenchPageState extends State<SubtitleWorkbenchPage> {
  bool _loading = true;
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
            const NavHeader(title: '在线字幕工作台', subtitle: '健康度巡检 · 双源补全 · 已有外挂字幕'),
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
                          child: Text(
                            '库内影片：${_health['total'] ?? 0} 部 · 已有外挂字幕：${_owned.length} 份 · 最近任务：${_tasks.length} 次',
                            style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary),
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
                      Container(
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
                                  Text(
                                    '${t.number} · ${t.title}',
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                                  ),
                                  const SizedBox(height: 4),
                                  Text(
                                    '状态：${t.status} · ${sizeText(t.doneBytes)}${t.totalBytes > 0 ? " / ${sizeText(t.totalBytes)}" : ""}',
                                    style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                                  ),
                                  if (t.status == 'run') ...[
                                    const SizedBox(height: 6),
                                    LinearProgressIndicator(value: t.ratio, color: pal.accent, backgroundColor: pal.cardHi),
                                  ],
                                ],
                              ),
                            ),
                            if (t.status == 'done' && t.localPath.isNotEmpty)
                              IconButton(
                                icon: Icon(Icons.play_circle_fill_rounded, color: pal.accent),
                                onPressed: () => Navigator.of(context).push(
                                  MaterialPageRoute(
                                    builder: (_) => AveraPlayerPage(
                                      canonicalKey: t.canonicalKey,
                                      number: t.number,
                                      title: t.title,
                                      streamUrl: t.localPath,
                                      fileKey: t.fileKey,
                                    ),
                                  ),
                                ),
                              )
                            else if (t.status == 'run')
                              IconButton(
                                icon: const Icon(Icons.pause_rounded, color: AveraTokens.textDim),
                                onPressed: () => app.pauseOfflineTask(t),
                              ),
                            IconButton(
                              icon: const Icon(Icons.delete_outline_rounded, color: AveraTokens.danger),
                              onPressed: () => app.removeOfflineTask(t),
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

/// Appearance, Card Title Template, Playback Continuity & User Changelog Settings Page.
class SettingsPage extends StatefulWidget {
  const SettingsPage({super.key});

  @override
  State<SettingsPage> createState() => _SettingsPageState();
}

class _SettingsPageState extends State<SettingsPage> {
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
                            subtitle: const Text('默认关闭；开启后与后台音频自动互斥', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                            value: app.playerPipAuto,
                            activeThumbColor: pal.accent,
                            onChanged: (v) => app.setPlayerPipAuto(v),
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

                  if (app.isAdmin) ...[
                    const SizedBox(height: 18),
                    const VisionEngineCard(),
                    const SizedBox(height: 12),
                    const MediaWarmupCard(),
                    const SizedBox(height: 12),
                    const LocalCopiesEntryCard(),
                    const SizedBox(height: 12),
                    const ServerUpdateCard(),
                  ],

                  PhoneUpdateCard(
                    margin: EdgeInsets.only(top: app.isAdmin ? 12 : 18),
                  ),

                  // 6. Dual-Track User Changelog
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
