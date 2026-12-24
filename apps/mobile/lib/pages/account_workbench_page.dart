import 'package:flutter/material.dart';
import '../core/app_state.dart';
import '../core/models.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/fx.dart';
import '../widgets/glass_kit.dart';
import 'connection_page.dart';

/// User Self-Service Account, Password & Active Device Sessions Page.
///
/// Wired to:
/// - `PUT /api/v1/users/me/profile`
/// - `POST /api/v1/users/me/password`
/// - `GET /api/v1/auth/sessions`
/// - `DELETE /api/v1/auth/sessions/{id}`
class AccountSelfServicePage extends StatefulWidget {
  const AccountSelfServicePage({super.key});

  @override
  State<AccountSelfServicePage> createState() => _AccountSelfServicePageState();
}

class _AccountSelfServicePageState extends State<AccountSelfServicePage> {
  final _displayNameCtrl = TextEditingController();
  final _avatarCtrl = TextEditingController();
  final _oldPwdCtrl = TextEditingController();
  final _newPwdCtrl = TextEditingController();
  bool _loading = true;
  bool _savingProfile = false;
  bool _savingPwd = false;
  bool _editProfileOpen = false;
  bool _editPwdOpen = false;
  List<Map<String, dynamic>> _sessions = const [];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void dispose() {
    _displayNameCtrl.dispose();
    _avatarCtrl.dispose();
    _oldPwdCtrl.dispose();
    _newPwdCtrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final app = AveraAppScope.of(context);
    setState(() => _loading = true);
    await app.refreshMe();
    _displayNameCtrl.text = app.currentUser.displayName;
    _avatarCtrl.text = app.currentUser.avatarUrl;
    try {
      final res = await app.api.getJson('/api/v1/auth/sessions');
      final items = ((res['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
      if (mounted) {
        setState(() {
          _sessions = items;
          _loading = false;
        });
      }
    } catch (_) {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _saveProfile() async {
    final app = AveraAppScope.of(context);
    setState(() => _savingProfile = true);
    try {
      await app.api.putJson('/api/v1/users/me/profile', body: {
        'display_name': _displayNameCtrl.text.trim(),
        'avatar_url': _avatarCtrl.text.trim(),
      });
      await app.refreshMe();
      if (mounted) {
        setState(() => _editProfileOpen = false);
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('个人资料已更新')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('更新失败：$e')));
      }
    } finally {
      if (mounted) setState(() => _savingProfile = false);
    }
  }

  Future<void> _changePassword() async {
    final app = AveraAppScope.of(context);
    final oldPwd = _oldPwdCtrl.text;
    final newPwd = _newPwdCtrl.text;
    if (newPwd.length < 6) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('新密码至少需要 6 位')));
      return;
    }
    setState(() => _savingPwd = true);
    try {
      await app.api.postJson('/api/v1/users/me/password', body: {
        'old_password': oldPwd,
        'new_password': newPwd,
      });
      _oldPwdCtrl.clear();
      _newPwdCtrl.clear();
      if (mounted) {
        setState(() => _editPwdOpen = false);
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('密码已修改，其他旧设备会话将失效')));
      }
      await _load();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('修改密码失败：$e')));
      }
    } finally {
      if (mounted) setState(() => _savingPwd = false);
    }
  }

  Future<void> _revokeSession(int sid) async {
    final app = AveraAppScope.of(context);
    try {
      await app.api.deleteJson('/api/v1/auth/sessions/$sid');
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('已将该设备下线')));
      }
      await _load();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('操作失败：$e')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final me = app.currentUser;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        title: const Text('账号与在线设备'),
      ),
      body: Stack(
        children: [
          const SettingsAmbientGlow(glowHeight: 200),
          RefreshIndicator(
            color: pal.accent,
            onRefresh: _load,
            child: ListView(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 40),
              children: [
                // Identity & RBAC permission summary
                Container(
                  padding: const EdgeInsets.all(14),
                  decoration: BoxDecoration(
                    color: pal.card,
                    borderRadius: BorderRadius.circular(18),
                    border: Border.all(color: pal.ink.withValues(alpha: 0.25), width: 0.75),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          _userAvatar(pal, me.shownName, me.avatarUrl, app),
                          const SizedBox(width: 12),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Row(
                                  children: [
                                    Flexible(
                                      child: Text(
                                        me.shownName.isNotEmpty ? me.shownName : app.username,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(
                                          fontSize: 16,
                                          fontWeight: FontWeight.bold,
                                          color: AveraTokens.textPrimary,
                                        ),
                                      ),
                                    ),
                                    const SizedBox(width: 8),
                                    _rolePill(pal, me.isAdmin),
                                  ],
                                ),
                                const SizedBox(height: 3),
                                Text(
                                  '@${app.username} · ${me.allowedLibraryIds == null ? "可访问全部片库" : "授权 ${me.allowedLibraryIds!.length} 个片库"}',
                                  style: const TextStyle(fontSize: 11.5, color: AveraTokens.textFaint),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 12),
                      Wrap(
                        spacing: 6,
                        runSpacing: 6,
                        children: [
                          _capTag(pal, '离线下载', me.canDownload),
                          _capTag(pal, 'AI 体验', me.canUseAi),
                          _capTag(pal, '投屏直链', me.canCast),
                          _capTag(pal, '元数据编辑', me.canEditMeta),
                          if (me.maxConcurrentSessions > 0)
                            _capTag(pal, '最多 ${me.maxConcurrentSessions} 台并发', true),
                        ],
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 16),

                const SectionHead(title: '资料与安全'),
                const SizedBox(height: 8),
                Material(
                  color: pal.card,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(18),
                    side: const BorderSide(color: AveraTokens.stroke, width: 0.75),
                  ),
                  clipBehavior: Clip.antiAlias,
                  child: Column(
                    children: [
                      ListTile(
                        leading: Icon(Icons.badge_outlined, color: pal.ink, size: 20),
                        title: const Text('昵称与头像', style: TextStyle(fontSize: 14, color: AveraTokens.textPrimary)),
                        subtitle: Text(
                          me.shownName.isNotEmpty ? me.shownName : '点击设置显示昵称与头像',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                        ),
                        trailing: Icon(
                          _editProfileOpen ? Icons.expand_less_rounded : Icons.expand_more_rounded,
                          color: AveraTokens.textFaint,
                        ),
                        onTap: () => setState(() {
                          _editProfileOpen = !_editProfileOpen;
                          if (_editProfileOpen) _editPwdOpen = false;
                        }),
                      ),
                      if (_editProfileOpen)
                        Padding(
                          padding: const EdgeInsets.fromLTRB(14, 0, 14, 14),
                          child: Column(
                            children: [
                              _inputField(_displayNameCtrl, '显示昵称（留空则显示用户名）'),
                              const SizedBox(height: 10),
                              _inputField(_avatarCtrl, '头像地址 URL（可选）'),
                              const SizedBox(height: 12),
                              GlassPrimaryButton(
                                label: _savingProfile ? '保存中…' : '保存资料',
                                height: 40,
                                onTap: _savingProfile ? null : _saveProfile,
                              ),
                            ],
                          ),
                        ),
                      const SettingsRowDivider(indent: 56),
                      ListTile(
                        leading: Icon(Icons.lock_outline_rounded, color: pal.ink, size: 20),
                        title: const Text('修改登录密码', style: TextStyle(fontSize: 14, color: AveraTokens.textPrimary)),
                        subtitle: const Text('修改后其他设备需重新登录', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                        trailing: Icon(
                          _editPwdOpen ? Icons.expand_less_rounded : Icons.expand_more_rounded,
                          color: AveraTokens.textFaint,
                        ),
                        onTap: () => setState(() {
                          _editPwdOpen = !_editPwdOpen;
                          if (_editPwdOpen) _editProfileOpen = false;
                        }),
                      ),
                      if (_editPwdOpen)
                        Padding(
                          padding: const EdgeInsets.fromLTRB(14, 0, 14, 14),
                          child: Column(
                            children: [
                              _inputField(_oldPwdCtrl, '当前密码', obscure: true),
                              const SizedBox(height: 10),
                              _inputField(_newPwdCtrl, '新密码（至少 6 位）', obscure: true),
                              const SizedBox(height: 12),
                              GlassPrimaryButton(
                                label: _savingPwd ? '提交中…' : '更新密码',
                                height: 40,
                                onTap: _savingPwd ? null : _changePassword,
                              ),
                            ],
                          ),
                        ),
                    ],
                  ),
                ),
                const SizedBox(height: 16),

                SectionHead(title: '我的在线设备', count: '${_sessions.length} 台'),
                const SizedBox(height: 8),
                if (_loading)
                  const Padding(
                    padding: EdgeInsets.all(20),
                    child: Center(child: CircularProgressIndicator(strokeWidth: 2)),
                  )
                else if (_sessions.isEmpty)
                  const AveraEmptyState(
                    icon: Icons.devices_other_rounded,
                    title: '暂无活跃设备记录',
                    subtitle: '当前会话在线，下拉可刷新最新设备状态。',
                  )
                else
                  for (final s in _sessions) _sessionCard(pal, s, showUser: false),

                const SizedBox(height: 16),
                Row(
                  children: [
                    Expanded(
                      child: GlassCapsule(
                        label: '切换账号',
                        icon: Icons.switch_account_rounded,
                        onTap: () => Navigator.of(context).push(
                          MaterialPageRoute(builder: (_) => const ConnectionPage()),
                        ),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: GlassCapsule(
                        label: '退出登录',
                        icon: Icons.logout_rounded,
                        onTap: () async {
                          await app.logout();
                          if (context.mounted) Navigator.of(context).pop();
                        },
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _sessionCard(AveraPalette pal, Map<String, dynamic> s, {required bool showUser}) {
    final id = (s['id'] as num?)?.toInt() ?? 0;
    final dev = '${s['device_name'] ?? s['client_type'] ?? '未知设备'}';
    final ip = '${s['ip_address'] ?? ''}';
    final current = s['is_current'] == true;
    final seen = '${s['last_seen_at'] ?? s['created_at'] ?? ''}';
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(
          color: current ? pal.ink.withValues(alpha: 0.45) : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: Row(
        children: [
          Icon(
            current ? Icons.smartphone_rounded : Icons.devices_rounded,
            size: 18,
            color: current ? pal.ink : AveraTokens.textDim,
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Flexible(
                      child: Text(
                        dev,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                          color: AveraTokens.textPrimary,
                        ),
                      ),
                    ),
                    if (current) ...[
                      const SizedBox(width: 6),
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                        decoration: BoxDecoration(
                          color: pal.accent.withValues(alpha: 0.2),
                          borderRadius: BorderRadius.circular(999),
                        ),
                        child: Text('本机', style: TextStyle(fontSize: 10, color: pal.ink)),
                      ),
                    ],
                  ],
                ),
                const SizedBox(height: 2),
                Text(
                  [if (ip.isNotEmpty) ip, if (seen.isNotEmpty) seen.split('.').first.replaceAll('T', ' ')]
                      .join(' · '),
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
          if (!current && id > 0)
            GlassCapsule(
              label: '下线',
              fontSize: 11,
              padH: 10,
              padV: 5,
              onTap: () => _revokeSession(id),
            ),
        ],
      ),
    );
  }
}

/// Admin-Only Emby-Grade Multi-User, Sessions, Security & LAN Discovery Workbench.
///
/// 3 Segments:
/// 0: 用户管理 (`GET/POST /api/v1/users`, `PATCH/DELETE /api/v1/users/{id}`, reset-password, disable)
/// 1: 在线设备 (`GET /api/v1/admin/sessions?active_only=true`, `DELETE /api/v1/auth/sessions/{id}`)
/// 2: 安全与发现 (`GET/PUT /api/v1/admin/auth-settings`, `GET/PUT /api/v1/network/discovery`)
class AdminWorkbenchPage extends StatefulWidget {
  const AdminWorkbenchPage({super.key, this.initialTab = 0});
  final int initialTab;

  @override
  State<AdminWorkbenchPage> createState() => _AdminWorkbenchPageState();
}

class _AdminWorkbenchPageState extends State<AdminWorkbenchPage> {
  late int _seg;
  bool _loading = true;
  String _error = '';

  // Tab 0: Users & Libraries
  List<UserAccount> _users = const [];
  List<Map<String, dynamic>> _libraries = const [];

  // Tab 1: Admin active sessions
  List<Map<String, dynamic>> _adminSessions = const [];

  // Tab 2: Auth settings + LAN discovery
  bool _hideUsersOnWan = true;
  bool _hideAllPublicUsers = false;
  String _sessionLimitPolicy = 'evict_oldest';
  bool _savingAuthSettings = false;

  bool _discEnabled = true;
  bool _discShareWan = false;
  final _discNameCtrl = TextEditingController();
  final _discAdvertiseCtrl = TextEditingController();
  final _discWanCtrl = TextEditingController();
  Map<String, dynamic> _discRuntime = const {};
  bool _savingDiscovery = false;

  @override
  void initState() {
    super.initState();
    _seg = widget.initialTab.clamp(0, 2);
    WidgetsBinding.instance.addPostFrameCallback((_) => _loadAll());
  }

  @override
  void dispose() {
    _discNameCtrl.dispose();
    _discAdvertiseCtrl.dispose();
    _discWanCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadAll() async {
    final app = AveraAppScope.of(context);
    if (!app.isAdmin) {
      setState(() {
        _loading = false;
        _error = '仅管理员账号可进入多用户与系统工作台';
      });
      return;
    }
    setState(() {
      _loading = true;
      _error = '';
    });
    try {
      final results = await Future.wait([
        app.api.getJson('/api/v1/users').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/libraries').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/admin/sessions', query: {'active_only': 'true'}).catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/admin/auth-settings').catchError((_) => <String, dynamic>{}),
        app.api.getJson('/api/v1/network/discovery').catchError((_) => <String, dynamic>{}),
      ]);
      if (!mounted) return;
      final usersRaw = ((results[0]['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
      final libsRaw = ((results[1]['items'] ?? results[1]['libraries'] ?? const []) as List)
          .whereType<Map<String, dynamic>>()
          .toList();
      final sessionsRaw = ((results[2]['items'] as List?) ?? const []).whereType<Map<String, dynamic>>().toList();
      final authSet = results[3];
      final disc = results[4];
      final discCfg = (disc['config'] as Map<String, dynamic>?) ?? disc;

      setState(() {
        _users = usersRaw.map(UserAccount.fromJson).toList();
        _libraries = libsRaw;
        _adminSessions = sessionsRaw;
        _hideUsersOnWan = authSet['hide_users_on_wan'] != false;
        _hideAllPublicUsers = authSet['hide_all_public_users'] == true;
        _sessionLimitPolicy = '${authSet['session_limit_policy'] ?? 'evict_oldest'}';
        _discEnabled = discCfg['enabled'] != false;
        _discShareWan = discCfg['share_wan_url'] == true;
        _discNameCtrl.text = '${discCfg['server_name'] ?? ''}';
        _discAdvertiseCtrl.text = '${discCfg['advertise_url'] ?? ''}';
        _discWanCtrl.text = '${discCfg['wan_url'] ?? ''}';
        _discRuntime = disc;
        _loading = false;
      });
    } catch (e) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = '加载工作台数据失败：$e';
        });
      }
    }
  }

  Future<void> _openUserEditorSheet({UserAccount? existing}) async {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final isCreate = existing == null;
    final userCtrl = TextEditingController(text: existing?.username ?? '');
    final pwdCtrl = TextEditingController();
    final nameCtrl = TextEditingController(text: existing?.displayName ?? '');
    final avatarCtrl = TextEditingController(text: existing?.avatarUrl ?? '');
    final budgetCtrl = TextEditingController(
      text: existing?.aiDailyBudgetUsd != null ? '${existing!.aiDailyBudgetUsd}' : '',
    );
    final maxSessCtrl = TextEditingController(
      text: '${existing?.maxConcurrentSessions ?? 0}',
    );
    String role = existing?.role ?? 'viewer';
    bool hiddenOnLogin = existing?.hiddenOnLogin ?? false;
    bool canDownload = existing?.canDownload ?? true;
    bool canUseAi = existing?.canUseAi ?? true;
    bool canCast = existing?.canCast ?? true;
    bool canEditMeta = existing?.canEditMeta ?? false;
    bool restrictLibs = existing != null && existing.allowedLibraryIds != null;
    final selectedLibs = <String>{...?existing?.allowedLibraryIds};
    bool saving = false;

    await showModalBottomSheet<void>(
      context: context,
      backgroundColor: pal.card,
      isScrollControlled: true,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(22)),
      ),
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setSheet) => Padding(
          padding: EdgeInsets.fromLTRB(18, 12, 18, MediaQuery.viewInsetsOf(ctx).bottom + 20),
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Center(
                  child: Container(
                    width: 36,
                    height: 4,
                    decoration: BoxDecoration(
                      color: AveraTokens.strokeHi,
                      borderRadius: BorderRadius.circular(2),
                    ),
                  ),
                ),
                const SizedBox(height: 12),
                Text(
                  isCreate ? '新建片库成员' : '编辑成员 · ${existing.shownName}',
                  style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                ),
                const SizedBox(height: 12),
                if (isCreate) ...[
                  _inputField(userCtrl, '登录用户名（必填，2-64 位）'),
                  const SizedBox(height: 8),
                  _inputField(pwdCtrl, '初始密码（至少 6 位）', obscure: true),
                  const SizedBox(height: 8),
                ],
                _inputField(nameCtrl, '显示昵称（可选）'),
                const SizedBox(height: 8),
                _inputField(avatarCtrl, '头像 URL（可选）'),
                const SizedBox(height: 12),
                const Text('账号角色', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: AveraTokens.textDim)),
                const SizedBox(height: 6),
                Row(
                  children: [
                    Expanded(
                      child: GlassCapsule(
                        label: '普通成员',
                        active: role == 'viewer',
                        fontSize: 12,
                        onTap: () => setSheet(() => role = 'viewer'),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: GlassCapsule(
                        label: '管理员',
                        active: role == 'admin',
                        fontSize: 12,
                        onTap: () => setSheet(() => role = 'admin'),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                Material(
                  color: pal.cardHi,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(14),
                    side: const BorderSide(color: AveraTokens.stroke),
                  ),
                  clipBehavior: Clip.antiAlias,
                  child: Column(
                    children: [
                      SwitchListTile(
                        dense: true,
                        activeThumbColor: pal.accent,
                        title: const Text('在登录头像墙隐藏此账号', style: TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
                        subtitle: const Text('需手动输入用户名登录，类似 Emby 隐藏账号', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                        value: hiddenOnLogin,
                        onChanged: (v) => setSheet(() => hiddenOnLogin = v),
                      ),
                      if (role != 'admin') ...[
                        const Divider(color: AveraTokens.stroke, height: 1),
                        SwitchListTile(
                          dense: true,
                          activeThumbColor: pal.accent,
                          title: const Text('允许离线下载', style: TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
                          value: canDownload,
                          onChanged: (v) => setSheet(() => canDownload = v),
                        ),
                        const Divider(color: AveraTokens.stroke, height: 1),
                        SwitchListTile(
                          dense: true,
                          activeThumbColor: pal.accent,
                          title: const Text('允许使用 AI 能力（搜片/拆解/翻译）', style: TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
                          value: canUseAi,
                          onChanged: (v) => setSheet(() => canUseAi = v),
                        ),
                        const Divider(color: AveraTokens.stroke, height: 1),
                        SwitchListTile(
                          dense: true,
                          activeThumbColor: pal.accent,
                          title: const Text('允许投屏与生成临时直链', style: TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
                          value: canCast,
                          onChanged: (v) => setSheet(() => canCast = v),
                        ),
                        const Divider(color: AveraTokens.stroke, height: 1),
                        SwitchListTile(
                          dense: true,
                          activeThumbColor: pal.accent,
                          title: const Text('允许编辑影片元数据', style: TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
                          value: canEditMeta,
                          onChanged: (v) => setSheet(() => canEditMeta = v),
                        ),
                      ],
                    ],
                  ),
                ),
                if (role != 'admin') ...[
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      Expanded(
                        child: _inputField(
                          maxSessCtrl,
                          '最大并发设备（0不限）',
                          keyboardType: TextInputType.number,
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: _inputField(
                          budgetCtrl,
                          'AI 日预算 USD（留空不限）',
                          keyboardType: const TextInputType.numberWithOptions(decimal: true),
                        ),
                      ),
                    ],
                  ),
                  if (_libraries.isNotEmpty) ...[
                    const SizedBox(height: 12),
                    Material(
                      color: pal.cardHi,
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(14),
                        side: const BorderSide(color: AveraTokens.stroke),
                      ),
                      clipBehavior: Clip.antiAlias,
                      child: SwitchListTile(
                        dense: true,
                        activeThumbColor: pal.accent,
                        title: const Text('按片库粒度授权', style: TextStyle(fontSize: 13, color: AveraTokens.textPrimary)),
                        subtitle: Text(
                          restrictLibs ? '仅开放下方勾选的片库' : '默认开放全部片库',
                          style: const TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                        ),
                        value: restrictLibs,
                        onChanged: (v) => setSheet(() => restrictLibs = v),
                      ),
                    ),
                    if (restrictLibs) ...[
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 6,
                        runSpacing: 6,
                        children: _libraries.map((lib) {
                          final lid = '${lib['id'] ?? lib['slug'] ?? lib['name'] ?? ''}';
                          final lname = '${lib['name'] ?? lid}';
                          final active = selectedLibs.contains(lid);
                          return GlassCapsule(
                            label: lname,
                            active: active,
                            fontSize: 11.5,
                            padH: 10,
                            padV: 5,
                            onTap: () => setSheet(() {
                              if (active) {
                                selectedLibs.remove(lid);
                              } else {
                                selectedLibs.add(lid);
                              }
                            }),
                          );
                        }).toList(),
                      ),
                    ],
                  ],
                ],
                const SizedBox(height: 16),
                GlassPrimaryButton(
                  label: saving ? '提交中…' : (isCreate ? '创建成员账号' : '保存权限配置'),
                  onTap: saving
                      ? null
                      : () async {
                    if (isCreate) {
                      if (userCtrl.text.trim().length < 2 || pwdCtrl.text.length < 6) {
                        ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(content: Text('用户名至少 2 位，初始密码至少 6 位')),
                        );
                        return;
                      }
                    }
                    setSheet(() => saving = true);
                    final budgetVal = double.tryParse(budgetCtrl.text.trim());
                    final maxSess = int.tryParse(maxSessCtrl.text.trim()) ?? 0;
                    final body = <String, dynamic>{
                      if (isCreate) 'username': userCtrl.text.trim(),
                      if (isCreate) 'password': pwdCtrl.text,
                      'display_name': nameCtrl.text.trim(),
                      'avatar_url': avatarCtrl.text.trim(),
                      'role': role,
                      'hidden_on_login': hiddenOnLogin,
                      'allowed_library_ids': (role == 'admin' || !restrictLibs) ? null : selectedLibs.toList(),
                      'can_download': role == 'admin' ? true : canDownload,
                      'can_use_ai': role == 'admin' ? true : canUseAi,
                      'ai_daily_budget_usd': role == 'admin' ? null : budgetVal,
                      'can_cast': role == 'admin' ? true : canCast,
                      'can_edit_meta': role == 'admin' ? true : canEditMeta,
                      'max_concurrent_sessions': maxSess < 0 ? 0 : maxSess,
                    };
                    try {
                      if (isCreate) {
                        await app.api.postJson('/api/v1/users', body: body);
                      } else {
                        await app.api.patchJson('/api/v1/users/${existing.id}', body: body);
                      }
                      if (!ctx.mounted) return;
                      Navigator.of(ctx).pop();
                      await _loadAll();
                    } catch (e) {
                      setSheet(() => saving = false);
                      if (mounted) {
                        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('保存失败：$e')));
                      }
                    }
                  },
                ),
              ],
            ),
          ),
        ),
      ),
    );
    userCtrl.dispose();
    pwdCtrl.dispose();
    nameCtrl.dispose();
    avatarCtrl.dispose();
    budgetCtrl.dispose();
    maxSessCtrl.dispose();
  }

  Future<void> _resetUserPassword(UserAccount user) async {
    final app = AveraAppScope.of(context);
    final pwdCtrl = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: AveraThemeScope.paletteOf(context).card,
        title: Text('重置 ${user.shownName} 的密码', style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 16)),
        content: _inputField(pwdCtrl, '输入新密码（至少 6 位）', obscure: true),
        actions: [
          TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: const Text('取消')),
          TextButton(onPressed: () => Navigator.of(ctx).pop(true), child: const Text('确认重置并踢出旧设备')),
        ],
      ),
    );
    final newPwd = pwdCtrl.text;
    pwdCtrl.dispose();
    if (ok != true || newPwd.length < 6) return;
    try {
      await app.api.postJson('/api/v1/users/${user.id}/reset-password', body: {
        'new_password': newPwd,
        'revoke_sessions': true,
      });
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('已重置 ${user.shownName} 的密码')));
      }
      await _loadAll();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('重置失败：$e')));
      }
    }
  }

  Future<void> _toggleUserDisabled(UserAccount user) async {
    final app = AveraAppScope.of(context);
    try {
      await app.api.postJson('/api/v1/users/${user.id}/disable', body: {'disabled': !user.isDisabled});
      await _loadAll();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('操作失败：$e')));
      }
    }
  }

  Future<void> _deleteUser(UserAccount user) async {
    final app = AveraAppScope.of(context);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: AveraThemeScope.paletteOf(context).card,
        title: Text('删除成员 ${user.shownName}？', style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 16)),
        content: const Text(
          '删除后该账号的全部会话将立即失效，不可撤销。',
          style: TextStyle(color: AveraTokens.textDim, fontSize: 13),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: const Text('取消')),
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('确认删除', style: TextStyle(color: AveraTokens.danger)),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await app.api.deleteJson('/api/v1/users/${user.id}');
      await _loadAll();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('删除失败：$e')));
      }
    }
  }

  Future<void> _revokeAdminSession(int sid) async {
    final app = AveraAppScope.of(context);
    try {
      await app.api.deleteJson('/api/v1/auth/sessions/$sid');
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('已强制踢出该设备')));
      }
      await _loadAll();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('踢出失败：$e')));
      }
    }
  }

  Future<void> _saveAuthSettings() async {
    final app = AveraAppScope.of(context);
    setState(() => _savingAuthSettings = true);
    try {
      await app.api.putJson('/api/v1/admin/auth-settings', body: {
        'hide_users_on_wan': _hideUsersOnWan,
        'hide_all_public_users': _hideAllPublicUsers,
        'session_limit_policy': _sessionLimitPolicy,
      });
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('多用户登录安全策略已保存')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('保存失败：$e')));
      }
    } finally {
      if (mounted) setState(() => _savingAuthSettings = false);
    }
  }

  Future<void> _saveDiscoverySettings() async {
    final app = AveraAppScope.of(context);
    setState(() => _savingDiscovery = true);
    try {
      await app.api.putJson('/api/v1/network/discovery', body: {
        'enabled': _discEnabled,
        'server_name': _discNameCtrl.text.trim(),
        'advertise_url': _discAdvertiseCtrl.text.trim(),
        'wan_url': _discWanCtrl.text.trim(),
        'share_wan_url': _discShareWan,
      });
      await _loadAll();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('局域网自动发现配置已热更新')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('保存失败：$e')));
      }
    } finally {
      if (mounted) setState(() => _savingDiscovery = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final pal = AveraThemeScope.paletteOf(context);
    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        title: const Text('多用户与发现工作台'),
        actions: [
          if (_seg == 0 && AveraAppScope.of(context).isAdmin)
            IconButton(
              icon: Icon(Icons.person_add_alt_1_rounded, color: pal.ink),
              tooltip: '新建成员',
              onPressed: () => _openUserEditorSheet(),
            ),
        ],
      ),
      body: Stack(
        children: [
          const SettingsAmbientGlow(glowHeight: 220),
          Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 4, 16, 10),
                child: Row(
                  children: [
                    Expanded(
                      child: GlassCapsule(
                        label: '用户管理 (${_users.length})',
                        active: _seg == 0,
                        fontSize: 12,
                        padV: 8,
                        onTap: () => setState(() => _seg = 0),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: GlassCapsule(
                        label: '在线设备 (${_adminSessions.length})',
                        active: _seg == 1,
                        fontSize: 12,
                        padV: 8,
                        onTap: () => setState(() => _seg = 1),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: GlassCapsule(
                        label: '安全与发现',
                        active: _seg == 2,
                        fontSize: 12,
                        padV: 8,
                        onTap: () => setState(() => _seg = 2),
                      ),
                    ),
                  ],
                ),
              ),
              Expanded(
                child: _loading
                    ? const Center(child: CircularProgressIndicator(strokeWidth: 2))
                    : _error.isNotEmpty
                        ? AveraEmptyState(icon: Icons.lock_outline_rounded, title: _error)
                        : RefreshIndicator(
                            color: pal.accent,
                            onRefresh: _loadAll,
                            child: switch (_seg) {
                              0 => _buildUsersTab(pal),
                              1 => _buildSessionsTab(pal),
                              _ => _buildSecurityAndDiscoveryTab(pal),
                            },
                          ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildUsersTab(AveraPalette pal) {
    final app = AveraAppScope.of(context);
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, 40),
      children: [
        Row(
          children: [
            Expanded(
              child: SectionHead(title: 'Emby 级多用户权限目录', count: '${_users.length} 位'),
            ),
            GlassCapsule(
              label: '新建成员',
              icon: Icons.add_rounded,
              active: true,
              fontSize: 11.5,
              padH: 10,
              padV: 5,
              onTap: () => _openUserEditorSheet(),
            ),
          ],
        ),
        const SizedBox(height: 10),
        if (_users.isEmpty)
          const AveraEmptyState(
            icon: Icons.people_outline_rounded,
            title: '暂无成员账号',
            subtitle: '点击右上角“新建成员”为家人或副设备分配独立账号与片库权限。',
          )
        else
          for (final u in _users) _buildUserCard(pal, u, app),
      ],
    );
  }

  Widget _buildUserCard(AveraPalette pal, UserAccount u, AveraAppState app) {
    final isSelf = u.username == app.username;
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(13),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(
          color: u.isDisabled ? AveraTokens.danger.withValues(alpha: 0.4) : AveraTokens.stroke,
          width: 0.75,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              _userAvatar(pal, u.shownName, u.avatarUrl, app, size: 40),
              const SizedBox(width: 11),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Flexible(
                          child: Text(
                            u.shownName,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 14,
                              fontWeight: FontWeight.w600,
                              color: u.isDisabled ? AveraTokens.textFaint : AveraTokens.textPrimary,
                            ),
                          ),
                        ),
                        const SizedBox(width: 6),
                        _rolePill(pal, u.isAdmin),
                        if (u.hiddenOnLogin) ...[
                          const SizedBox(width: 5),
                          const Icon(Icons.visibility_off_rounded, size: 13, color: AveraTokens.textFaint),
                        ],
                        if (u.isDisabled) ...[
                          const SizedBox(width: 5),
                          const Text('已停用', style: TextStyle(fontSize: 10, color: AveraTokens.danger)),
                        ],
                      ],
                    ),
                    const SizedBox(height: 2),
                    Text(
                      '@${u.username} · ${u.allowedLibraryIds == null ? "全部片库" : "限定 ${u.allowedLibraryIds!.length} 库"} · 在线 ${u.activeSessions} 台',
                      style: const TextStyle(
                        fontSize: 11,
                        color: AveraTokens.textFaint,
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                  ],
                ),
              ),
              GlassCapsule(
                label: '权限',
                icon: Icons.tune_rounded,
                fontSize: 11,
                padH: 9,
                padV: 5,
                onTap: () => _openUserEditorSheet(existing: u),
              ),
            ],
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              _capTag(pal, '下载', u.canDownload),
              _capTag(pal, 'AI', u.canUseAi),
              _capTag(pal, '投屏', u.canCast),
              _capTag(pal, '编辑', u.canEditMeta),
              if (u.aiDailyBudgetUsd != null)
                _capTag(pal, 'AI \$${u.aiDailyBudgetUsd!.toStringAsFixed(1)}/日', true),
              if (u.maxConcurrentSessions > 0) _capTag(pal, '限 ${u.maxConcurrentSessions} 设备', true),
            ],
          ),
          if (!isSelf) ...[
            const SizedBox(height: 10),
            Row(
              children: [
                GlassCapsule(
                  label: '重置密码',
                  fontSize: 11,
                  padH: 9,
                  padV: 4,
                  onTap: () => _resetUserPassword(u),
                ),
                const SizedBox(width: 6),
                GlassCapsule(
                  label: u.isDisabled ? '重新启用' : '停用账号',
                  fontSize: 11,
                  padH: 9,
                  padV: 4,
                  onTap: () => _toggleUserDisabled(u),
                ),
                const Spacer(),
                GestureDetector(
                  onTap: () => _deleteUser(u),
                  child: const Text('删除', style: TextStyle(fontSize: 11.5, color: AveraTokens.danger)),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildSessionsTab(AveraPalette pal) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, 40),
      children: [
        SectionHead(title: '全站实时在线设备', count: '${_adminSessions.length} 台'),
        const SizedBox(height: 10),
        if (_adminSessions.isEmpty)
          const AveraEmptyState(
            icon: Icons.devices_other_rounded,
            title: '暂无其他在线设备',
            subtitle: '多端登录后的活跃设备会话将在此实时汇总，支持一键踢下线。',
          )
        else
          for (final s in _adminSessions) ...[
            Container(
              margin: const EdgeInsets.only(bottom: 8),
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: pal.card,
                borderRadius: BorderRadius.circular(14),
                border: Border.all(color: AveraTokens.stroke, width: 0.75),
              ),
              child: Row(
                children: [
                  SettingsIconTile(icon: Icons.devices_rounded, tileSize: 36, iconSize: 17),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '${s['display_name'] ?? s['username'] ?? '成员'} · ${s['device_name'] ?? s['client_type'] ?? '客户端'}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 13,
                            fontWeight: FontWeight.w600,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          '${s['ip_address'] ?? '-'} · 活跃于 ${'${s['last_seen_at'] ?? s['created_at'] ?? ''}'.split('.').first.replaceAll('T', ' ')}',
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
                  const SizedBox(width: 8),
                  GlassCapsule(
                    label: '踢下线',
                    fontSize: 11,
                    padH: 10,
                    padV: 5,
                    onTap: () => _revokeAdminSession((s['id'] as num?)?.toInt() ?? 0),
                  ),
                ],
              ),
            ),
          ],
      ],
    );
  }

  Widget _buildSecurityAndDiscoveryTab(AveraPalette pal) {
    final udpActive = _discRuntime['udp_active'] == true;
    final mdnsActive = _discRuntime['mdns_active'] == true;
    final serverId = '${_discRuntime['server_id'] ?? ''}';

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 4, 16, 40),
      children: [
        const SectionHead(title: '多用户登录隐私与并发策略'),
        const SizedBox(height: 8),
        Material(
          color: pal.card,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(18),
            side: const BorderSide(color: AveraTokens.stroke, width: 0.75),
          ),
          clipBehavior: Clip.antiAlias,
          child: Column(
            children: [
              SwitchListTile(
                activeThumbColor: pal.accent,
                title: const Text('外网访问自动隐藏用户头像墙', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                subtitle: const Text('仅局域网显示 Emby 风格头像墙，公网需手动输入用户名', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                value: _hideUsersOnWan,
                onChanged: (v) => setState(() => _hideUsersOnWan = v),
              ),
              const SettingsRowDivider(indent: 16),
              SwitchListTile(
                activeThumbColor: pal.accent,
                title: const Text('全局隐藏登录页用户头像墙', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                subtitle: const Text('内网外网均隐藏成员列表，提高共享环境隐私度', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                value: _hideAllPublicUsers,
                onChanged: (v) => setState(() => _hideAllPublicUsers = v),
              ),
            ],
          ),
        ),
        const SizedBox(height: 10),
        _obsidianFieldCard(
          pal,
          children: [
            const Text('超出并发设备上限时的处理', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: AveraTokens.textDim)),
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: GlassCapsule(
                    label: '顶掉最早登录设备',
                    active: _sessionLimitPolicy == 'evict_oldest',
                    fontSize: 11.5,
                    onTap: () => setState(() => _sessionLimitPolicy = 'evict_oldest'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: GlassCapsule(
                    label: '拒绝新设备登录',
                    active: _sessionLimitPolicy == 'reject',
                    fontSize: 11.5,
                    onTap: () => setState(() => _sessionLimitPolicy = 'reject'),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 12),
            GlassPrimaryButton(
              label: _savingAuthSettings ? '保存中…' : '保存登录安全策略',
              height: 42,
              onTap: _savingAuthSettings ? null : _saveAuthSettings,
            ),
          ],
        ),
        const SizedBox(height: 18),

        const SectionHead(title: '局域网自动发现广播（UDP :8781 + mDNS）'),
        const SizedBox(height: 8),
        Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: pal.card,
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: pal.ink.withValues(alpha: 0.25), width: 0.75),
          ),
          child: Row(
            children: [
              Icon(
                udpActive ? Icons.radar_rounded : Icons.portable_wifi_off_rounded,
                size: 18,
                color: udpActive ? const Color(0xFF45B075) : AveraTokens.textFaint,
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'UDP :8781 ${udpActive ? "广播在线" : "未启动"} · mDNS ${mdnsActive ? "在线" : "未启用"}',
                      style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: AveraTokens.textPrimary),
                    ),
                    if (serverId.isNotEmpty)
                      Text(
                        '永久实例 ID: ${serverId.length > 16 ? "${serverId.substring(0, 16)}…" : serverId}',
                        style: const TextStyle(
                          fontSize: 11,
                          color: AveraTokens.textFaint,
                          fontFeatures: [FontFeature.tabularFigures()],
                        ),
                      ),
                  ],
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 10),
        Material(
          color: pal.card,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(18),
            side: const BorderSide(color: AveraTokens.stroke, width: 0.75),
          ),
          clipBehavior: Clip.antiAlias,
          child: Column(
            children: [
              SwitchListTile(
                activeThumbColor: pal.accent,
                title: const Text('开启局域网自动发现响应', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                subtitle: const Text('手机/桌面/鸿蒙客户端零配置自动搜服与 IP 变更自愈', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                value: _discEnabled,
                onChanged: (v) => setState(() => _discEnabled = v),
              ),
              const SettingsRowDivider(indent: 16),
              SwitchListTile(
                activeThumbColor: pal.accent,
                title: const Text('发现响应中自动下发外网地址', style: TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary)),
                subtitle: const Text('局域网首次连接时顺带记住外网域名，出门自动切线', style: TextStyle(fontSize: 11, color: AveraTokens.textFaint)),
                value: _discShareWan,
                onChanged: (v) => setState(() => _discShareWan = v),
              ),
            ],
          ),
        ),
        const SizedBox(height: 10),
        _obsidianFieldCard(
          pal,
          children: [
            _inputField(_discNameCtrl, '服务器广播名称（如 客厅 NAS）'),
            const SizedBox(height: 8),
            _inputField(_discAdvertiseCtrl, '广播局域网地址（可选，Docker bridge 推荐填写）'),
            const SizedBox(height: 8),
            _inputField(_discWanCtrl, '外网备用域名（可选，如 https://media.example.com）'),
            const SizedBox(height: 12),
            GlassPrimaryButton(
              label: _savingDiscovery ? '保存中…' : '保存局域网发现设置',
              height: 42,
              onTap: _savingDiscovery ? null : _saveDiscoverySettings,
            ),
          ],
        ),
      ],
    );
  }
}

Widget _obsidianFieldCard(AveraPalette pal, {required List<Widget> children}) => Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: children,
      ),
    );

Widget _inputField(
  TextEditingController ctrl,
  String hint, {
  bool obscure = false,
  TextInputType? keyboardType,
}) =>
    TextField(
      controller: ctrl,
      obscureText: obscure,
      keyboardType: keyboardType,
      style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 13.5),
      decoration: InputDecoration(
        hintText: hint,
        hintStyle: const TextStyle(color: AveraTokens.textFaint, fontSize: 12.5),
        filled: true,
        fillColor: AveraTokens.bgRoot,
        contentPadding: const EdgeInsets.symmetric(horizontal: 13, vertical: 11),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: AveraTokens.stroke),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: AveraTokens.stroke),
        ),
      ),
    );

Widget _userAvatar(
  AveraPalette pal,
  String name,
  String avatarUrl,
  AveraAppState app, {
  double size = 44,
}) {
  final initials = name.isNotEmpty ? name.characters.first.toUpperCase() : 'A';
  return Container(
    width: size,
    height: size,
    decoration: BoxDecoration(
      shape: BoxShape.circle,
      gradient: LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: [pal.accent.withValues(alpha: 0.35), pal.cardHi],
      ),
      border: Border.all(color: pal.ink.withValues(alpha: 0.35), width: 0.9),
    ),
    clipBehavior: Clip.antiAlias,
    alignment: Alignment.center,
    child: avatarUrl.isNotEmpty
        ? Image.network(
            app.api.resolveUrl(avatarUrl),
            width: size,
            height: size,
            fit: BoxFit.cover,
            errorBuilder: (_, __, ___) => Text(
              initials,
              style: TextStyle(fontSize: size * 0.4, fontWeight: FontWeight.bold, color: pal.ink),
            ),
          )
        : Text(
            initials,
            style: TextStyle(fontSize: size * 0.4, fontWeight: FontWeight.bold, color: pal.ink),
          ),
  );
}

Widget _rolePill(AveraPalette pal, bool isAdmin) => Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
      decoration: BoxDecoration(
        color: isAdmin ? pal.accent.withValues(alpha: 0.22) : const Color(0x16FFFFFF),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(
          color: isAdmin ? pal.ink.withValues(alpha: 0.38) : AveraTokens.stroke,
          width: 0.5,
        ),
      ),
      child: Text(
        isAdmin ? '管理员' : '成员',
        style: TextStyle(
          fontSize: 10,
          fontWeight: FontWeight.w600,
          color: isAdmin ? pal.ink : AveraTokens.textDim,
        ),
      ),
    );

Widget _capTag(AveraPalette pal, String label, bool enabled) => Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: enabled ? pal.accent.withValues(alpha: 0.14) : const Color(0x0DFFFFFF),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(
          color: enabled ? pal.ink.withValues(alpha: 0.25) : AveraTokens.stroke,
          width: 0.5,
        ),
      ),
      child: Text(
        enabled ? label : '禁$label',
        style: TextStyle(
          fontSize: 10.5,
          color: enabled ? pal.ink : AveraTokens.textFaint,
        ),
      ),
    );
