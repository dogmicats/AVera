import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../core/experience_focus.dart';
import '../widgets/tonight.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/fx.dart';
import '../widgets/glass_kit.dart';
import '../widgets/local_copies.dart';
import '../widgets/poster_card.dart';
import '../widgets/transfer_tray.dart';
import '../widgets/writing_activity.dart';
import 'account_workbench_page.dart';
import 'collections_tier_stats_pages.dart';
import 'connection_page.dart';
import 'detail_page.dart';
import 'my_memories_page.dart';
import 'my_ratings_page.dart';
import 'downloads_center_page.dart';
import 'radar_catalogue_page.dart';
import 'tools_settings_pages.dart';

/// Top-Level Tab #6: Profile, Assets & Autonomous Caretaker Digest (1:1 from amane-hap ProfileTab.ets).
class ProfilePage extends StatefulWidget {
  const ProfilePage({super.key});

  @override
  State<ProfilePage> createState() => _ProfilePageState();
}

class _ProfilePageState extends State<ProfilePage> {
  Map<String, dynamic> _stats = const {};
  Map<String, dynamic> _digest = const {};
  int _loadSeq = 0;
  int _writingRefreshToken = 0;
  String _loadedScopeKey = '';

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.currentUser.id}|${app.api.sessionKey}';

  bool _visible = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKey(app);
    final active = !ExperienceFocusBoundary.isOccludedOf(context);
    final refresh = active && (!_visible || _loadedScopeKey != nextScope);
    _visible = active;
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _loadSeq++;
      _stats = const {};
      _digest = const {};
    }
    if (refresh && app.isLoggedIn) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _visible && nextScope == _loadedScopeKey) _load();
      });
    }
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    _loadedScopeKey = reqScope;
    if (!app.isLoggedIn) {
      _loadSeq++;
      if (mounted) {
        setState(() {
          _stats = const {};
          _digest = const {};
        });
      }
      return;
    }
    final seq = ++_loadSeq;
    try {
      final res = await Future.wait([
        app.api.getJson('/api/v1/stats').catchError((_) => <String, dynamic>{}),
        if (app.capabilities.caretakerEnabled && app.isAdmin)
          app.api.getJson('/api/v1/caretaker/digest').catchError((_) => <String, dynamic>{})
        else
          Future.value(<String, dynamic>{}),
        app.refreshMe().catchError((_) {}),
      ]);
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq ||
          _scopeKey(currentApp) != reqScope ||
          !currentApp.isLoggedIn) {
        return;
      }
      setState(() {
        _stats = res[0] as Map<String, dynamic>;
        _digest = res[1] as Map<String, dynamic>;
        _writingRefreshToken++;
      });
    } catch (_) {}
  }

  void _openSimpleMediaList(
    String title,
    Map<String, String> query, {
    bool useUserHistory = false,
  }) {
    Navigator.of(context)
        .push(
          MaterialPageRoute(
            builder: (_) => _FilteredListPage(
              title: title,
              query: query,
              useUserHistory: useUserHistory,
            ),
          ),
        )
        .then((_) {
      if (mounted) _load();
    });
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final top = MediaQuery.paddingOf(context).top;
    final host = app.api.activeBase.replaceFirst('http://', '').replaceFirst('https://', '');

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: Stack(
        children: [
          const SettingsAmbientGlow(glowHeight: 220),
          RefreshIndicator(
            color: pal.accent,
            edgeOffset: top + 56,
            onRefresh: _load,
            child: ListView(
              padding: EdgeInsets.fromLTRB(
                AveraTokens.pagePad,
                top + 60,
                AveraTokens.pagePad,
                AveraTokens.bottomSafe + 12,
              ),
              children: [
                // Dual-Zone Identity & Server Card: top -> Account, bottom -> Connection
                Container(
                  decoration: BoxDecoration(
                    color: pal.card,
                    gradient: LinearGradient(
                      begin: Alignment.topLeft,
                      end: Alignment.bottomRight,
                      colors: [pal.accent.withValues(alpha: 0.12), Colors.transparent],
                      stops: const [0.0, 0.65],
                    ),
                    borderRadius: BorderRadius.circular(18),
                    border: Border.all(color: AveraTokens.stroke, width: 0.75),
                  ),
                  clipBehavior: Clip.antiAlias,
                  child: Column(
                    children: [
                      InkWell(
                        onTap: () => Navigator.of(context).push(
                          MaterialPageRoute(
                            builder: (_) => app.isLoggedIn
                                ? const AccountSelfServicePage()
                                : const ConnectionPage(),
                          ),
                        ),
                        child: Padding(
                          padding: const EdgeInsets.fromLTRB(14, 14, 14, 12),
                          child: Row(
                            children: [
                              Container(
                                width: 46,
                                height: 46,
                                decoration: BoxDecoration(
                                  color: pal.accent.withValues(alpha: 0.10),
                                  borderRadius: BorderRadius.circular(13),
                                  border: Border.all(color: pal.ink.withValues(alpha: 0.32), width: 0.75),
                                ),
                                clipBehavior: Clip.antiAlias,
                                child: Image.asset('assets/icon/avera-icon-1024.png', width: 46, height: 46),
                              ),
                              const SizedBox(width: 12),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Row(
                                      children: [
                                        Flexible(
                                          child: Text(
                                            app.displayName.isNotEmpty
                                                ? app.displayName
                                                : 'AVera 私人影音库',
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: const TextStyle(
                                              fontSize: 16,
                                              fontWeight: FontWeight.bold,
                                              color: AveraTokens.textPrimary,
                                            ),
                                          ),
                                        ),
                                        if (app.isLoggedIn) ...[
                                          const SizedBox(width: 6),
                                          Container(
                                            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1.5),
                                            decoration: BoxDecoration(
                                              color: app.isAdmin
                                                  ? pal.accent.withValues(alpha: 0.22)
                                                  : const Color(0x16FFFFFF),
                                              borderRadius: BorderRadius.circular(999),
                                              border: Border.all(
                                                color: app.isAdmin
                                                    ? pal.ink.withValues(alpha: 0.35)
                                                    : AveraTokens.stroke,
                                                width: 0.5,
                                              ),
                                            ),
                                            child: Text(
                                              app.isAdmin ? '管理员' : '成员',
                                              style: TextStyle(
                                                fontSize: 9.5,
                                                fontWeight: FontWeight.w600,
                                                color: app.isAdmin ? pal.ink : AveraTokens.textDim,
                                              ),
                                            ),
                                          ),
                                        ],
                                      ],
                                    ),
                                    const SizedBox(height: 3),
                                    Text(
                                      app.isLoggedIn
                                          ? '@${app.username} · 账号资料、密码与在线设备'
                                          : '点此登录或配置服务端连接',
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: const TextStyle(
                                        fontSize: 11,
                                        color: AveraTokens.textFaint,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                              Row(
                                mainAxisSize: MainAxisSize.min,
                                children: const [
                                  Text('账号', style: TextStyle(fontSize: 11, color: AveraTokens.textDim)),
                                  SizedBox(width: 2),
                                  Icon(Icons.chevron_right_rounded, size: 15, color: AveraTokens.textFaint),
                                ],
                              ),
                            ],
                          ),
                        ),
                      ),
                      const SettingsRowDivider(indent: 14),
                      InkWell(
                        onTap: () => Navigator.of(context).push(
                          MaterialPageRoute(builder: (_) => const ConnectionPage()),
                        ),
                        child: Padding(
                          padding: const EdgeInsets.fromLTRB(14, 10, 12, 11),
                          child: Row(
                            children: [
                              Container(
                                width: 7,
                                height: 7,
                                decoration: BoxDecoration(
                                  shape: BoxShape.circle,
                                  color: app.isLoggedIn
                                      ? (app.api.onWan ? const Color(0xFFF4C97E) : const Color(0xFF45B075))
                                      : AveraTokens.danger,
                                ),
                              ),
                              const SizedBox(width: 8),
                              Expanded(
                                child: Text(
                                  app.isLoggedIn
                                      ? '${app.api.onWan ? "外网已连接" : "局域网已连接"} · $host'
                                      : '未连接服务器，点此配置',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 11.5,
                                    color: AveraTokens.textDim,
                                    fontFeatures: [FontFeature.tabularFigures()],
                                  ),
                                ),
                              ),
                              Container(
                                padding: const EdgeInsets.fromLTRB(9, 4, 6, 4),
                                decoration: BoxDecoration(
                                  color: pal.accent.withValues(alpha: 0.14),
                                  borderRadius: BorderRadius.circular(999),
                                  border: Border.all(color: pal.ink.withValues(alpha: 0.32), width: 0.5),
                                ),
                                child: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Text(
                                      '连接与切服',
                                      style: TextStyle(fontSize: 11, fontWeight: FontWeight.w500, color: pal.ink),
                                    ),
                                    Icon(Icons.chevron_right_rounded, size: 14, color: pal.ink),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 14),

              // Bento Dual Tiles (Watch History & Watch Later)
              Row(
                children: [
                  Expanded(
                    child: _bentoTile(
                      pal,
                      icon: Icons.history_rounded,
                      title: '观看记录',
                      subtitle: _stats['history'] is int ? '${_stats['history']} 条 · 可续播' : '查看并续播',
                      onTap: () => _openSimpleMediaList(
                        '观看记录',
                        const {},
                        useUserHistory: true,
                      ),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: _bentoTile(
                      pal,
                      icon: Icons.watch_later_outlined,
                      title: '稍后再看',
                      subtitle: '想看的先记下来',
                      onTap: () => _openSimpleMediaList('稍后再看', const {'watchlater': '1'}),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 12),

              // Autonomous Caretaker Restrained Digest Card (Admin / Enabled)
              if (app.capabilities.caretakerEnabled && _digest.isNotEmpty) ...[
                GestureDetector(
                  onTap: () => Navigator.of(context).push(
                    MaterialPageRoute(builder: (_) => const CaretakerDetailPage()),
                  ),
                  child: Container(
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: pal.card,
                      borderRadius: BorderRadius.circular(16),
                      border: Border.all(color: pal.ink.withValues(alpha: 0.35)),
                    ),
                    child: Row(
                      children: [
                        Container(
                          width: 38,
                          height: 38,
                          decoration: BoxDecoration(
                            color: pal.accent.withValues(alpha: 0.18),
                            borderRadius: BorderRadius.circular(11),
                          ),
                          child: Icon(Icons.shield_outlined, color: pal.ink, size: 20),
                        ),
                        const SizedBox(width: 12),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              const Text(
                                '片库管家',
                                style: TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                              ),
                              const SizedBox(height: 2),
                              Text(
                                '${_digest['headline'] ?? "查看后台任务"}',
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(fontSize: 11.5, color: AveraTokens.textDim),
                              ),
                            ],
                          ),
                        ),
                        const Icon(Icons.chevron_right_rounded, color: AveraTokens.textFaint),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 12),
              ],

              // Grouped Obsidian Cards
              _groupCard(pal, [
                _row(
                  Icons.favorite_outline_rounded,
                  '六类收藏',
                  '影片 / 剧照 / 演员 / 导演 / 标签 / 系列',
                  () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const FavoritesPage())),
                ),
                _row(
                  Icons.bookmark_border_rounded,
                  '我的观影记录',
                  '搜个人片段、台词、评价或批注',
                  () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const MyMemoriesPage())),
                ),
                if (app.isLoggedIn)
                  WritingActivityProfileRow(refreshToken: _writingRefreshToken),
                _row(
                  Icons.star_outline_rounded,
                  '我的评分',
                  '查看全部已评分影片与星级',
                  () => Navigator.of(context)
                      .push(MaterialPageRoute(builder: (_) => const MyRatingsPage()))
                      .then((_) {
                    if (mounted) _load();
                  }),
                ),
                _row(
                  Icons.auto_awesome_mosaic_outlined,
                  '动态智能片单 & 片段精选',
                  '按规则自动刷新 · 片段连播',
                  () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const PlaylistsPage())),
                ),
                _row(
                  Icons.leaderboard_outlined,
                  '个人天梯榜',
                  'S/A/B/C 五档分级与快照管理',
                  () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const TierPage())),
                ),
                _row(
                  Icons.bar_chart_rounded,
                  '观影统计与年度报告',
                  '14 项统计引擎 · 趋势与双维口味',
                  () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const StatsPage())),
                ),
              ]),
              const SizedBox(height: 12),

              if (app.canDownload || (app.isLoggedIn && app.isAdmin)) ...[
                _groupCard(pal, [
                  if (app.canDownload)
                    _row(
                      Icons.download_for_offline_outlined,
                      '离线缓存',
                      '仅 Wi-Fi 开关 · ${app.offlineTasks.length} 个任务',
                      () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const OfflinePage())),
                    ),
                  if (app.isLoggedIn && app.isAdmin)
                    _row(
                      Icons.storage_rounded,
                      '本地保存',
                      '网盘转存到 NAS · 进度与暂停',
                      () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const LocalCopiesPage())),
                    ),
                  if (app.isLoggedIn && app.isAdmin)
                    _row(
                      Icons.downloading_rounded,
                      '下载中心',
                      '进行中 / 待核对 · 失败转备用与批量核对',
                      () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const DownloadsCenterPage())),
                    ),
                  if (app.isLoggedIn)
                    _row(
                      Icons.radar_rounded,
                      '追更雷达 · 全员目录',
                      '全员已有/缺片数与完整作品清单',
                      () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const RadarCataloguePage())),
                    ),
                ]),
                const SizedBox(height: 12),
              ],

              // Unified single entry point for all system settings & management
              _groupCard(pal, [
                _row(
                  Icons.settings_outlined,
                  '设置',
                  '连接、外观、播放、字幕、片库管理与更新',
                  () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const SettingsHubPage())),
                  badge: '${pal.name} · v${app.capabilities.version.isNotEmpty ? app.capabilities.version : "0.4.0"}',
                ),
              ]),
            ],
          ),
        ),
        // Floating `我的` GlassBox header + TonightLauncher + TransferTrayButton
        Positioned(
          top: top + 4,
          left: AveraTokens.pagePad,
          right: AveraTokens.pagePad,
          height: 46,
          child: const Row(
            children: [
              GlassBox(
                height: 46,
                radius: 23,
                padH: 15,
                child: PageTitle(text: '我的', fs: 20),
              ),
              SizedBox(width: 8),
              Expanded(
                child: Align(
                  alignment: Alignment.centerRight,
                  child: TonightLauncher(),
                ),
              ),
              SizedBox(width: 8),
              TransferTrayButton(),
            ],
          ),
        ),
      ],
      ),
    );
  }

  Widget _bentoTile(
    AveraPalette pal, {
    required IconData icon,
    required String title,
    required String subtitle,
    required VoidCallback onTap,
  }) =>
      GestureDetector(
        onTap: onTap,
        child: Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: pal.card,
            gradient: LinearGradient(
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
              colors: [pal.accent.withValues(alpha: 0.08), Colors.transparent],
              stops: const [0.0, 0.62],
            ),
            borderRadius: BorderRadius.circular(18),
            border: Border.all(color: AveraTokens.stroke, width: 0.75),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  SettingsIconTile(icon: icon, tileSize: 36, iconSize: 17),
                  const Spacer(),
                  const Icon(Icons.chevron_right_rounded, size: 15, color: AveraTokens.textFaint),
                ],
              ),
              const SizedBox(height: 12),
              Text(title, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w500, color: AveraTokens.textPrimary)),
              const SizedBox(height: 3),
              Text(
                subtitle,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 11,
                  color: AveraTokens.textFaint,
                  fontFeatures: [FontFeature.tabularFigures()],
                ),
              ),
            ],
          ),
        ),
      );

  Widget _groupCard(AveraPalette pal, List<Widget> children) => Material(
        color: pal.card,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(18),
          side: const BorderSide(color: AveraTokens.stroke, width: 0.75),
        ),
        clipBehavior: Clip.antiAlias,
        child: Column(
          children: [
            for (int i = 0; i < children.length; i++) ...[
              if (i > 0) const SettingsRowDivider(indent: 62),
              children[i],
            ],
          ],
        ),
      );

  Widget _row(IconData icon, String title, String desc, VoidCallback onTap, {String? badge}) {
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
          if (badge != null && badge.isNotEmpty) ...[
            Text(
              badge,
              style: TextStyle(fontSize: 11, fontWeight: FontWeight.w500, color: pal.ink),
            ),
            const SizedBox(width: 4),
          ],
          const Icon(Icons.chevron_right_rounded, size: 18, color: AveraTokens.textFaint),
        ],
      ),
      onTap: onTap,
    );
  }
}

/// Secondary Caretaker & Triage Detail Page (DESIGN_CLIENTS_PARITY §5).
class CaretakerDetailPage extends StatefulWidget {
  const CaretakerDetailPage({super.key});

  @override
  State<CaretakerDetailPage> createState() => _CaretakerDetailPageState();
}

class _CaretakerDetailPageState extends State<CaretakerDetailPage> {
  bool _loading = true;
  bool _failed = false;
  String? _running;
  String _account = '';
  List<Map<String, dynamic>> _incidents = const [];

  String _scope(AveraAppState app) =>
      '${app.isLoggedIn}|${app.currentUser.id}|${app.api.sessionKey}';
  List<Map<String, dynamic>> _jobs = const [];
  List<Map<String, dynamic>> _triage = const [];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    if (!mounted) return;
    final app = AveraAppScope.of(context);
    final scope = _scope(app);
    setState(() {
      _loading = true;
      _account = scope;
      _jobs = _incidents = _triage = const [];
    });
    try {
      final res = await Future.wait([
        app.api.getJson('/api/v1/caretaker/digest').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/triage/inbox').catchError((_) => <String, dynamic>{}),
      ]);
      if (mounted && _scope(AveraAppScope.of(context)) == scope) {
        setState(() {
          _failed = res[0]['jobs'] is! List || res[1]['items'] is! List;
          _incidents = ((res[0]['open_incidents'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
          _jobs = ((res[0]['jobs'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
          _triage = ((res[1]['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
          _loading = false;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _failed = true;
          _loading = false;
        });
      }
    }
  }

  Future<void> _run(String id) async {
    final app = AveraAppScope.of(context);
    if (_running != null || _account != _scope(app) || !app.isAdmin) return;
    setState(() => _running = id);
    String result;
    try {
      final reply = await app.api.postJson('/api/v1/caretaker/jobs/${Uri.encodeComponent(id)}/run');
      result = '${reply['summary'] ?? (reply['ok'] == false ? '任务未完成' : '任务已完成')}';
    } catch (_) {
      result = '没收到结果，请先刷新查看';
    }
    if (!mounted || _account != _scope(AveraAppScope.of(context))) return;
    setState(() => _running = null);
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(result)));
    await _load();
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
            const NavHeader(title: '片库管家'),
            Expanded(
              child: !app.isAdmin || (_account.isNotEmpty && _account != _scope(app))
                  ? const Center(child: Text('请用管理员账号重新打开管家'))
                  : _loading
                  ? Center(child: CircularProgressIndicator(color: pal.accent))
                  : ListView(
                      padding: const EdgeInsets.fromLTRB(16, 4, 16, 36),
                      children: [
                        if (_failed)
                          TextButton(onPressed: _load, child: const Text('部分内容未能加载，点此重试')),
                        for (final issue in _incidents)
                          ListTile(
                            title: Text('${issue['title'] ?? '需要处理'}'),
                            subtitle: Text([issue['reason'] ?? issue['reason_human'], issue['impact'] ?? issue['impact_scope'], issue['fix_hint']]
                                .whereType<String>().where((line) => line.isNotEmpty).join('\n')),
                          ),
                        if (_jobs.isNotEmpty)
                          SectionHead(title: '后台任务', count: '${_jobs.length} 项'),
                        if (!_failed && _jobs.isEmpty && _incidents.isEmpty && _triage.isEmpty)
                          const Center(child: Text('暂无后台任务')),
                        const SizedBox(height: 8),
                        for (final j in _jobs)
                          Container(
                            margin: const EdgeInsets.only(bottom: 10),
                            padding: const EdgeInsets.all(12),
                            decoration: BoxDecoration(
                              color: pal.card,
                              borderRadius: BorderRadius.circular(12),
                              border: Border.all(color: AveraTokens.stroke),
                            ),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Row(
                                  children: [
                                    Expanded(
                                      child: Text(
                                        '${j['name'] ?? j['job_id']}',
                                        style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                                      ),
                                    ),
                                    if (j['can_run'] != false && j['category'] != 'external')
                                      GlassCapsule(
                                        label: _running == j['job_id'] ? '运行中' : '${j['run_label'] ?? '运行一次'}',
                                        fontSize: 11,
                                        padH: 9,
                                        padV: 4,
                                        onTap: _running == null ? () => _run('${j['job_id']}') : null,
                                      ),
                                  ],
                                ),
                                for (final line in [j['schedule_label'], j['last_summary']].whereType<String>().where((s) => s.isNotEmpty))
                                  Padding(
                                    padding: const EdgeInsets.only(top: 4),
                                    child: Text(line, style: const TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                                  ),
                                if ('${j['description'] ?? ''}'.isNotEmpty)
                                  ExpansionTile(
                                    tilePadding: EdgeInsets.zero,
                                    dense: true,
                                    title: const Text('查看用途', style: TextStyle(fontSize: 12, color: AveraTokens.textDim)),
                                    children: [Text('${j['description']}', style: const TextStyle(fontSize: 12, color: AveraTokens.textDim))],
                                  ),
                              ],
                            ),
                          ),
                        if (_triage.isNotEmpty) ...[
                          const SizedBox(height: 14),
                          SectionHead(title: '待确认文件', count: '${_triage.length} 条'),
                          const SizedBox(height: 8),
                          for (final t in _triage.take(20))
                            ListTile(
                              tileColor: pal.card,
                              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                              title: Text('${t['raw_filename'] ?? t['canonical_key'] ?? ''}', style: const TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
                              subtitle: Text('${t['reason'] ?? ''}', style: const TextStyle(fontSize: 11, color: AveraTokens.textDim)),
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

class _FilteredListPage extends StatefulWidget {
  const _FilteredListPage({
    required this.title,
    required this.query,
    this.useUserHistory = false,
  });
  final String title;
  final Map<String, String> query;
  final bool useUserHistory;

  @override
  State<_FilteredListPage> createState() => _FilteredListPageState();
}

class _FilteredListPageState extends State<_FilteredListPage> {
  List<MediaItem> _items = const [];
  bool _loading = true;
  bool _moreBusy = false;
  int _next = 0;
  int _total = 0;
  String _error = '';
  int _loadSeq = 0;
  String _loadedScopeKey = '';

  String _scopeKey(AveraAppState app) =>
      '${app.isLoggedIn ? 1 : 0}|${app.displayName}|${app.api.sessionKey}';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextScope = _scopeKey(app);
    if (_loadedScopeKey.isEmpty) {
      _loadedScopeKey = nextScope;
      return;
    }
    if (_loadedScopeKey != nextScope) {
      _loadedScopeKey = nextScope;
      _loadSeq++;
      _next = _total = 0;
      _moreBusy = false;
      _items = const [];
      _error = '';
      _loading = app.isLoggedIn;
      if (app.isLoggedIn) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _load();
        });
      }
    }
  }

  Future<void> _load({bool append = false}) async {
    if (append && (_moreBusy || _loading || _next >= _total)) return;
    final offset = append ? _next : 0;
    final limit = append || _next < 60 ? 60 : _next.clamp(60, 180).toInt();
    final app = AveraAppScope.of(context);
    final reqScope = _scopeKey(app);
    _loadedScopeKey = reqScope;
    if (!app.isLoggedIn) {
      _loadSeq++;
      if (mounted) {
        setState(() {
          _items = const [];
          _error = '';
          _loading = false;
        });
      }
      return;
    }
    final seq = ++_loadSeq;
    setState(() {
      _loading = _items.isEmpty;
      _moreBusy = true;
      _error = '';
    });
    try {
      final page = widget.useUserHistory
          ? await app.api.userHistoryPage(limit: limit, offset: offset)
          : await app.api.listCatalogItems({...widget.query, 'limit': '$limit', 'offset': '$offset'});
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq ||
          _scopeKey(currentApp) != reqScope ||
          !currentApp.isLoggedIn) {
        return;
      }
      setState(() {
        _next = offset + limit;
        _total = page.total;
        _moreBusy = false;
        _items = {
          if (append) for (final item in _items) item.canonicalKey: item,
          for (final item in page.items) item.canonicalKey: item,
        }.values.toList();
        _error = '';
        _loading = false;
      });
    } catch (_) {
      if (!mounted) return;
      final currentApp = AveraAppScope.of(context);
      if (seq != _loadSeq || _scopeKey(currentApp) != reqScope) return;
      setState(() {
        _moreBusy = false;
        _error = '请检查网络连接后重试';
        _loading = false;
      });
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
            NavHeader(title: widget.title, subtitle: '$_total 部'),
            Expanded(
              child: _loading
                  ? Center(child: CircularProgressIndicator(color: pal.accent))
                  : _error.isNotEmpty && _items.isEmpty
                      ? AveraEmptyState(
                          icon: Icons.cloud_off_rounded,
                          title: '暂时无法加载列表',
                          subtitle: _error,
                          actionLabel: '重试',
                          onAction: _load,
                        )
                      : _items.isEmpty
                          ? const AveraEmptyState(icon: Icons.inbox_outlined, title: '当前列表为空')
                          : GridView.builder(
                              padding: const EdgeInsets.fromLTRB(16, 4, 16, 28),
                              itemCount: _items.length + (_next < _total ? 1 : 0),
                              gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                                crossAxisCount: 3,
                                crossAxisSpacing: 10,
                                mainAxisSpacing: 12,
                                childAspectRatio: 0.49,
                              ),
                              itemBuilder: (_, i) => i == _items.length
                                  ? Center(child: TextButton(
                                      onPressed: _moreBusy ? null : () => _load(append: true),
                                      child: Text(_moreBusy ? '加载中…' : _error.isEmpty ? '加载更多' : '重试加载'),
                                    ))
                                  : PosterCard(
                                item: _items[i],
                                onTap: () => Navigator.of(context)
                                    .push(
                                      MaterialPageRoute(
                                        builder: (_) => DetailPage(
                                          canonicalKey: _items[i].canonicalKey,
                                          previewItem: _items[i],
                                        ),
                                      ),
                                    )
                                    .then((_) {
                                  if (mounted) _load();
                                }),
                              ),
                            ),
            ),
          ],
        ),
      ),
    );
  }
}
