import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../core/app_state.dart';
import '../core/lan_discovery.dart';
import '../core/models.dart';
import 'tools_settings_pages.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import '../widgets/ambient_backdrop.dart';
import '../widgets/edge_light.dart';
import '../widgets/fx.dart';
import '../widgets/glass_kit.dart';

/// Server Connection + Zero-Config LAN Auto-Discovery + Emby-Grade Multi-User Picker + QR Login
/// (DESIGN_CLIENTS_PARITY §4.1–4.3.1 & §4.2.1).
class ConnectionPage extends StatefulWidget {
  const ConnectionPage({super.key, this.embedded = false});
  final bool embedded;

  @override
  State<ConnectionPage> createState() => _ConnectionPageState();
}

class _ConnectionPageState extends State<ConnectionPage> {
  final _lanCtrl = TextEditingController();
  final _wanCtrl = TextEditingController();
  final _userCtrl = TextEditingController(text: 'admin');
  final _passCtrl = TextEditingController();
  final _approveCodeCtrl = TextEditingController();

  String _mode = 'auto';
  String _selectedServerId = '';
  bool _busy = false;
  String _statusMsg = '';
  bool _statusOk = false;

  // LAN Auto-Discovery state (UDP 8781 + HTTP /api/v1/discover)
  bool _scanningLan = false;
  bool _scannedOnce = false;
  List<DiscoveredServer> _discovered = const [];

  // Emby-grade public user picker state (GET /api/v1/auth/public-users)
  bool _loadingUsers = false;
  int _previewRequest = 0;
  bool _setupRequired = false;
  bool _manualAccount = false;
  String _usersHiddenReason = '';
  List<PublicUserCard> _publicUsers = const [];
  String _pickedUsername = '';

  // QR short-code login state
  String _qrCode = '';
  String _qrState = '';
  Timer? _qrPollTimer;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      if (!mounted) return;
      final app = AveraAppScope.of(context);
      _lanCtrl.text = app.api.lanUrl.isNotEmpty ? app.api.lanUrl : 'http://127.0.0.1:8780';
      _wanCtrl.text = app.api.wanUrl;
      _selectedServerId = app.lastServerId;
      setState(() => _mode = app.api.mode);
      // Discover on entry. Never change the selected host or send credentials on discovery.
      if (_mode != 'wan') unawaited(_scanLan(automatic: true));
      await _loadPublicUsersForBase(
        app.api.activeBase.isNotEmpty ? app.api.activeBase : _lanCtrl.text.trim(),
      );
    });
  }

  @override
  void dispose() {
    _qrPollTimer?.cancel();
    _lanCtrl.dispose();
    _wanCtrl.dispose();
    _userCtrl.dispose();
    _passCtrl.dispose();
    _approveCodeCtrl.dispose();
    super.dispose();
  }

  Future<void> _scanLan({bool subnetFallback = false, bool automatic = false}) async {
    if (_scanningLan) return;
    final app = AveraAppScope.of(context);
    setState(() {
      _scanningLan = true;
      _statusMsg = subnetFallback ? '正在进行局域网 UDP + 网段深度发现…' : '正在扫描局域网内的 AVera 服务器…';
      _statusOk = false;
    });
    try {
      final extra = <String>[
        if (_lanCtrl.text.trim().isNotEmpty) _lanCtrl.text.trim(),
        if (app.api.lanUrl.isNotEmpty) app.api.lanUrl,
      ];
      final found = await LanDiscoveryScanner.scan(
        timeout: const Duration(milliseconds: 1400),
        extraHttpCandidates: extra,
        enableSubnetFallback: subnetFallback,
        automatic: automatic,
      );
      if (!mounted) return;
      setState(() {
        _discovered = found;
        _scanningLan = false;
        _scannedOnce = true;
        if (_busy) return;
        _statusOk = found.isNotEmpty;
        _statusMsg = found.isNotEmpty
            ? '发现 ${found.length} 台局域网服务器，轻点卡片一键填充地址'
            : '未发现服务器。请检查同一 Wi-Fi、手机本地网络权限和电脑的局域网共享，或手动填入地址。';
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _scanningLan = false;
        _scannedOnce = true;
        _statusOk = false;
        _statusMsg = '局域网扫描失败：$e';
      });
    }
  }

  Future<void> _pickDiscoveredServer(DiscoveredServer srv) async {
    if (_busy) return;
    if (_mode == 'wan') _mode = 'lan';
    _lanCtrl.text = srv.baseUrl;
    if (srv.wanUrl.isNotEmpty && _wanCtrl.text.trim().isEmpty) {
      _wanCtrl.text = srv.wanUrl;
    }
    _selectedServerId = srv.serverId;
    setState(() {
      _setupRequired = srv.setupRequired;
      _statusOk = true;
      _statusMsg = '已选中 ${srv.serverName} (${srv.baseUrl})';
    });
    await _saveAndProbe();
  }

  Future<void> _loadPublicUsersForBase(String baseUrl) async {
    final clean = baseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (clean.isEmpty) return;
    final app = AveraAppScope.of(context);
    final request = ++_previewRequest;
    setState(() => _loadingUsers = true);
    try {
      // Preview must not switch the active endpoint or forward a session.
      bool needSetup = _setupRequired;
      try {
        final info = await app.api.discoverPublic(baseOverride: clean);
        needSetup = info['setup_required'] == true;
      } catch (_) {}

      final res = await app.api.getPublicUsers(baseOverride: clean);
      if (!mounted || request != _previewRequest) return;
      setState(() {
        _setupRequired = needSetup;
        _publicUsers = res.users;
        _usersHiddenReason = res.hiddenReason;
        _loadingUsers = false;
        if (res.users.isNotEmpty && _pickedUsername.isEmpty && !_manualAccount) {
          _pickedUsername = res.users.first.username;
          _userCtrl.text = res.users.first.username;
        }
      });
    } catch (_) {
      if (mounted && request == _previewRequest) setState(() => _loadingUsers = false);
    }
  }

  Future<void> _saveAndProbe() async {
    final app = AveraAppScope.of(context);
    setState(() {
      _busy = true;
      _statusMsg = '正在探测服务器连通性…';
      _statusOk = false;
    });
    await app.saveConnectionAndConnect(
      lanUrl: _lanCtrl.text.trim(),
      wanUrl: _wanCtrl.text.trim(),
      mode: _mode,
      serverId: _selectedServerId.isNotEmpty ? _selectedServerId : null,
    );
    final ok = await app.api.probeHealth(app.api.activeBase);
    if (!mounted) return;
    setState(() {
      _busy = false;
      _statusOk = ok;
      _statusMsg = ok
          ? '已连通 ${app.api.onWan ? "公网" : "局域网"} · ${app.api.activeBase}'
          : '无法连通 ${app.api.activeBase}，请检查地址与端口';
    });
    if (ok) {
      await _loadPublicUsersForBase(app.api.activeBase);
    }
  }

  Future<void> _submitAuth() async {
    final app = AveraAppScope.of(context);
    final uname = _userCtrl.text.trim();
    final pwd = _passCtrl.text;
    if (uname.isEmpty || pwd.isEmpty) {
      setState(() {
        _statusOk = false;
        _statusMsg = '请输入用户名和密码';
      });
      return;
    }
    setState(() {
      _busy = true;
      _statusMsg = _setupRequired ? '正在初始化管理员账号…' : '正在验证凭据…';
      _statusOk = false;
    });
    try {
      await app.saveConnectionAndConnect(
        lanUrl: _lanCtrl.text.trim(),
        wanUrl: _wanCtrl.text.trim(),
        mode: _mode,
        serverId: _selectedServerId.isNotEmpty ? _selectedServerId : null,
      );
      if (_setupRequired) {
        await app.setupAdminAndLogin(uname, pwd);
      } else {
        await app.loginWithPassword(uname, pwd);
      }
      if (!mounted) return;
      final notice = app.lastSessionNotice;
      setState(() {
        _busy = false;
        _statusOk = true;
        _statusMsg = notice.isNotEmpty ? notice : '登录成功，凭据已存入系统安全钥匙串';
      });
      if (!widget.embedded && Navigator.of(context).canPop()) {
        Navigator.of(context).pop();
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _statusOk = false;
        _statusMsg = '${_setupRequired ? "初始化" : "登录"}失败：$e';
      });
    }
  }

  Future<void> _startQrLogin() async {
    final app = AveraAppScope.of(context);
    _qrPollTimer?.cancel();
    setState(() {
      _busy = true;
      _qrCode = '';
      _qrState = 'creating';
    });
    try {
      await app.saveConnectionAndConnect(
        lanUrl: _lanCtrl.text.trim(),
        wanUrl: _wanCtrl.text.trim(),
        mode: _mode,
        serverId: _selectedServerId.isNotEmpty ? _selectedServerId : null,
      );
      final res = await app.api.createQrSession(deviceName: 'AVera Mobile');
      final code = '${res['code'] ?? ''}';
      if (!mounted) return;
      setState(() {
        _busy = false;
        _qrCode = code;
        _qrState = 'pending';
        _statusOk = true;
        _statusMsg = '已生成短码，请在已登录的桌面/Web 端授权批准';
      });
      _qrPollTimer = Timer.periodic(const Duration(seconds: 2), (_) async {
        if (!mounted || _qrCode.isEmpty) return;
        try {
          final p = await app.api.pollQrSession(_qrCode);
          final st = '${p['status'] ?? ''}';
          if (st == 'approved' && '${p['bearer_token'] ?? ''}'.isNotEmpty) {
            _qrPollTimer?.cancel();
            final u = (p['user'] as Map<String, dynamic>?) ?? const {};
            await app.completeTokenLogin(
              bearerToken: '${p['bearer_token']}',
              user: '${u['username'] ?? 'admin'}',
              userRole: '${u['role'] ?? 'admin'}',
            );
            if (!mounted) return;
            setState(() {
              _qrState = 'approved';
              _statusOk = true;
              _statusMsg = '扫码授权成功！';
            });
            if (!widget.embedded && Navigator.of(context).canPop()) {
              Navigator.of(context).pop();
            }
          } else if (st == 'expired') {
            _qrPollTimer?.cancel();
            if (mounted) {
              setState(() {
                _qrState = 'expired';
                _statusOk = false;
                _statusMsg = '短码已过期，请重新生成';
              });
            }
          }
        } catch (_) {}
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _qrState = 'error';
        _statusOk = false;
        _statusMsg = '生成授权短码失败：$e';
      });
    }
  }

  Future<void> _approveOtherDevice() async {
    final app = AveraAppScope.of(context);
    final code = _approveCodeCtrl.text.trim().toUpperCase();
    if (code.isEmpty) return;
    setState(() => _busy = true);
    try {
      await app.api.approveQrSession(code);
      if (!mounted) return;
      _approveCodeCtrl.clear();
      setState(() {
        _busy = false;
        _statusOk = true;
        _statusMsg = '已批准设备 $code 登录';
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _statusOk = false;
        _statusMsg = '批准失败：$e';
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = AveraThemeScope.paletteOf(context);
    final top = MediaQuery.paddingOf(context).top;

    return Scaffold(
      backgroundColor: AveraTokens.bgRoot,
      body: DynamicAmbientBackdrop(
        intensity: 0.9,
        child: ListView(
          padding: EdgeInsets.fromLTRB(
            AveraTokens.pagePad,
            widget.embedded ? top + 20 : top + 8,
            AveraTokens.pagePad,
            40,
          ),
          children: [
            if (!widget.embedded)
              Row(
                children: [
                  const GlassBack(scrim: false),
                  const SizedBox(width: 10),
                  const Text(
                    '连接与账号登录',
                    style: TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.bold,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                ],
              )
            else
              Column(
                children: [
                  const SizedBox(height: 6),
                  ClipRRect(
                    borderRadius: BorderRadius.circular(20),
                    child: Image.asset(
                      'assets/icon/avera-icon-1024.png',
                      width: 68,
                      height: 68,
                      errorBuilder: (_, __, ___) =>
                          Icon(Icons.play_circle_filled_rounded, size: 60, color: pal.accent),
                    ),
                  ),
                  const SizedBox(height: 10),
                  const Text(
                    'AVera 私人影音库',
                    style: TextStyle(
                      fontSize: 21,
                      fontWeight: FontWeight.bold,
                      color: AveraTokens.textPrimary,
                    ),
                  ),
                  const SizedBox(height: 3),
                  const Text(
                    '自动发现局域网服务器，或选择账号安全登录',
                    style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                  ),
                ],
              ),
            const SizedBox(height: 16),

            if (widget.embedded && app.api.hasAuth && app.localScope.isNotEmpty && app.offlineTasks.isNotEmpty)
              TextButton.icon(
                onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const OfflinePage())),
                icon: const Icon(Icons.download_for_offline_outlined),
                label: const Text('查看本账号的离线缓存'),
              ),
            // 1. Emby-Grade Zero-Config LAN Auto-Discovery Card (UDP 8781 + HTTP /api/v1/discover)
            _card(
              pal,
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      const SettingsIconTile(icon: Icons.radar_rounded, tileSize: 32, iconSize: 16),
                      const SizedBox(width: 10),
                      const Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              '局域网自动发现',
                              style: TextStyle(
                                fontSize: 14.5,
                                fontWeight: FontWeight.bold,
                                color: AveraTokens.textPrimary,
                              ),
                            ),
                            Text(
                              'UDP 8781 广播 · Bonjour · 换 IP 自动自愈',
                              style: TextStyle(fontSize: 10.5, color: AveraTokens.textFaint),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(width: 10),
                      GlassCapsule(
                        label: _scanningLan ? '扫描中…' : '扫描局域网',
                        icon: Icons.wifi_tethering_rounded,
                        active: true,
                        fontSize: 11.5,
                        padH: 10,
                        padV: 6,
                        onTap: _scanningLan ? null : () => _scanLan(subnetFallback: false),
                      ),
                    ],
                  ),
                  if (_discovered.isNotEmpty) ...[
                    const SizedBox(height: 12),
                    for (final srv in _discovered) ...[
                      GestureDetector(
                        onTap: () => _pickDiscoveredServer(srv),
                        child: Container(
                          margin: const EdgeInsets.only(bottom: 8),
                          padding: const EdgeInsets.all(11),
                          decoration: BoxDecoration(
                            color: _selectedServerId == srv.serverId
                                ? pal.accent.withValues(alpha: 0.16)
                                : pal.cardHi,
                            borderRadius: BorderRadius.circular(13),
                            border: Border.all(
                              color: _selectedServerId == srv.serverId
                                  ? pal.ink.withValues(alpha: 0.55)
                                  : AveraTokens.stroke,
                              width: 0.75,
                            ),
                          ),
                          child: Row(
                            children: [
                              Container(
                                width: 36,
                                height: 36,
                                alignment: Alignment.center,
                                decoration: BoxDecoration(
                                  color: pal.accent.withValues(alpha: 0.18),
                                  borderRadius: BorderRadius.circular(10),
                                ),
                                child: Icon(Icons.dns_rounded, size: 18, color: pal.ink),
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
                                            srv.serverName,
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: const TextStyle(
                                              fontSize: 13.5,
                                              fontWeight: FontWeight.w600,
                                              color: AveraTokens.textPrimary,
                                            ),
                                          ),
                                        ),
                                        if (srv.version.isNotEmpty) ...[
                                          const SizedBox(width: 6),
                                          Text(
                                            'v${srv.version}',
                                            style: const TextStyle(
                                              fontSize: 10,
                                              color: AveraTokens.textFaint,
                                            ),
                                          ),
                                        ],
                                      ],
                                    ),
                                    const SizedBox(height: 2),
                                    Text(
                                      '${srv.baseUrl} · ${srv.latencyMs.toStringAsFixed(0)}ms · ${srv.via.toUpperCase()}'
                                      '${srv.wanUrl.isNotEmpty ? " · 含公网地址" : ""}',
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: const TextStyle(
                                        fontSize: 10.5,
                                        color: AveraTokens.textDim,
                                        fontFeatures: [FontFeature.tabularFigures()],
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                              const SizedBox(width: 6),
                              if (srv.setupRequired)
                                Container(
                                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                  decoration: BoxDecoration(
                                    color: AveraTokens.gold.withValues(alpha: 0.2),
                                    borderRadius: BorderRadius.circular(6),
                                  ),
                                  child: const Text(
                                    '待初始化',
                                    style: TextStyle(fontSize: 9.5, color: AveraTokens.gold),
                                  ),
                                )
                              else
                                Icon(Icons.chevron_right_rounded, size: 18, color: pal.ink),
                            ],
                          ),
                        ),
                      ),
                    ],
                  ] else if (_scannedOnce && !_scanningLan) ...[
                    const SizedBox(height: 10),
                    Row(
                      children: [
                        const Expanded(
                          child: Text(
                            '未发现 UDP 广播节点？Docker 桥接网络可尝试网段扫描',
                            style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                          ),
                        ),
                        const SizedBox(width: 8),
                        VelvetChip(
                          label: '深度网段扫描',
                          fontSize: 11,
                          padH: 10,
                          padV: 5,
                          onTap: () => _scanLan(subnetFallback: true),
                        ),
                      ],
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(height: 12),

            // 2. Dual-Line Connection Card
            _card(
              pal,
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    '双线连接地址',
                    style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                  ),
                  const SizedBox(height: 10),
                  _field(_lanCtrl, '局域网直连地址', 'http://192.168.1.100:8780', pal),
                  const SizedBox(height: 10),
                  _field(_wanCtrl, '公网域名地址（可选）', 'https://media.example.com', pal),
                  const SizedBox(height: 12),
                  const Text('选路策略', style: TextStyle(fontSize: 11.5, color: AveraTokens.textFaint)),
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    children: [
                      for (final opt in const [
                        ('auto', '智能自动切换'),
                        ('lan', '仅局域网'),
                        ('wan', '仅公网'),
                      ])
                        GlassCapsule(
                          label: opt.$2,
                          active: _mode == opt.$1,
                          fontSize: 12,
                          padH: 12,
                          padV: 7,
                          onTap: () => setState(() => _mode = opt.$1),
                        ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  SizedBox(
                    width: double.infinity,
                    child: GlassCapsule(
                      label: '保存并测通连接（刷新用户列表）',
                      icon: Icons.wifi_tethering_rounded,
                      active: true,
                      padV: 10,
                      onTap: _busy ? null : _saveAndProbe,
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 12),

            // 3. Emby-Grade Multi-User Login Picker & Credential Form
            _card(
              pal,
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          _setupRequired ? '首次初始化管理员账号' : '选择账号或密码登录',
                          style: const TextStyle(
                            fontSize: 14.5,
                            fontWeight: FontWeight.bold,
                            color: AveraTokens.textPrimary,
                          ),
                        ),
                      ),
                      if (_publicUsers.isNotEmpty && !_setupRequired)
                        VelvetChip(
                          label: _manualAccount ? '返回头像选择' : '手动输入账号',
                          fontSize: 11,
                          padH: 10,
                          padV: 4,
                          onTap: () => setState(() => _manualAccount = !_manualAccount),
                        ),
                    ],
                  ),
                  if (_loadingUsers) ...[
                    const SizedBox(height: 10),
                    const LinearProgressIndicator(minHeight: 2),
                  ],

                  // Emby-grade Avatar User Picker Grid (when LAN public users are returned)
                  if (!_setupRequired && !_manualAccount && _publicUsers.isNotEmpty) ...[
                    const SizedBox(height: 12),
                    SizedBox(
                      height: 92,
                      child: ListView.separated(
                        scrollDirection: Axis.horizontal,
                        itemCount: _publicUsers.length,
                        separatorBuilder: (_, __) => const SizedBox(width: 12),
                        itemBuilder: (_, idx) {
                          final u = _publicUsers[idx];
                          final picked = _pickedUsername == u.username;
                          final initial = u.displayName.isNotEmpty
                              ? u.displayName.substring(0, 1).toUpperCase()
                              : 'U';
                          return GestureDetector(
                            onTap: () {
                              setState(() {
                                _pickedUsername = u.username;
                                _userCtrl.text = u.username;
                              });
                            },
                            child: SizedBox(
                              width: 72,
                              child: Column(
                                children: [
                                  AnimatedContainer(
                                    duration: const Duration(milliseconds: 180),
                                    width: 56,
                                    height: 56,
                                    padding: const EdgeInsets.all(2),
                                    decoration: BoxDecoration(
                                      shape: BoxShape.circle,
                                      border: Border.all(
                                        color: picked ? pal.ink : AveraTokens.strokeHi,
                                        width: picked ? 2 : 0.75,
                                      ),
                                      boxShadow: picked
                                          ? [
                                              BoxShadow(
                                                color: pal.accent.withValues(alpha: 0.45),
                                                blurRadius: 12,
                                              ),
                                            ]
                                          : null,
                                    ),
                                    child: ClipOval(
                                      child: u.avatarUrl.isNotEmpty
                                          ? AveraCachedImage(
                                              url: app.api.resolveUrl(u.avatarUrl),
                                              fit: BoxFit.cover,
                                            )
                                          : Container(
                                              color: picked
                                                  ? pal.accent.withValues(alpha: 0.28)
                                                  : pal.cardHi,
                                              alignment: Alignment.center,
                                              child: Text(
                                                initial,
                                                style: TextStyle(
                                                  fontSize: 20,
                                                  fontWeight: FontWeight.bold,
                                                  color: picked ? pal.ink : AveraTokens.textPrimary,
                                                ),
                                              ),
                                            ),
                                    ),
                                  ),
                                  const SizedBox(height: 6),
                                  Text(
                                    u.displayName,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontSize: 11.5,
                                      fontWeight: picked ? FontWeight.w600 : FontWeight.w400,
                                      color: picked ? pal.ink : AveraTokens.textDim,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          );
                        },
                      ),
                    ),
                    const SizedBox(height: 8),
                  ] else if (!_setupRequired && _usersHiddenReason.isNotEmpty) ...[
                    const SizedBox(height: 10),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                      decoration: BoxDecoration(
                        color: pal.cardHi,
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(color: AveraTokens.stroke, width: 0.5),
                      ),
                      child: Row(
                        children: [
                          const Icon(Icons.privacy_tip_outlined, size: 15, color: AveraTokens.textDim),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Text(
                              _usersHiddenReason == 'wan_auto_hidden'
                                  ? '公网访问已自动隐藏用户头像列表，请手动输入账号密码登录。'
                                  : '管理员已隐藏公开用户列表，请手动输入账号密码登录。',
                              style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                            ),
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 10),
                  ] else
                    const SizedBox(height: 10),

                  if (_setupRequired || _manualAccount || _publicUsers.isEmpty) ...[
                    _field(_userCtrl, '用户名', 'admin', pal),
                    const SizedBox(height: 10),
                  ] else ...[
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: Text(
                        '正在以 @${_userCtrl.text} 登录',
                        style: TextStyle(fontSize: 12, color: pal.ink, fontWeight: FontWeight.w500),
                      ),
                    ),
                  ],

                  _field(
                    _passCtrl,
                    _setupRequired ? '设置管理员密码（至少 6 位）' : '密码',
                    '请输入登录密码',
                    pal,
                    obscure: true,
                  ),
                  const SizedBox(height: 14),
                  SizedBox(
                    width: double.infinity,
                    child: GlassPrimaryButton(
                      label: _setupRequired ? '创建管理员并登录' : '安全登录',
                      icon: Icons.lock_open_rounded,
                      busy: _busy,
                      onTap: _submitAuth,
                    ),
                  ),
                  const SizedBox(height: 8),
                  const Text(
                    '凭据仅加密保存在 Android Keystore / iOS Keychain，绝不明文落盘或出现在 URL 中。',
                    style: TextStyle(fontSize: 11, color: AveraTokens.textFaint),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 12),

            // 4. QR Short-Code Login & Cross-Device Approval
            _card(
              pal,
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      const Expanded(
                        child: Text(
                          '扫码 / 短码一键授权登录',
                          style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.bold, color: AveraTokens.textPrimary),
                        ),
                      ),
                      GlassCapsule(
                        label: '生成授权码',
                        icon: Icons.qr_code_2_rounded,
                        fontSize: 12,
                        padH: 10,
                        padV: 6,
                        onTap: _busy ? null : _startQrLogin,
                      ),
                    ],
                  ),
                  if (_qrCode.isNotEmpty) ...[
                    const SizedBox(height: 12),
                    Container(
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: pal.cardHi,
                        borderRadius: BorderRadius.circular(14),
                        border: Border.all(color: pal.ink.withValues(alpha: 0.4)),
                      ),
                      child: Row(
                        children: [
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  _qrCode,
                                  style: TextStyle(
                                    fontSize: 24,
                                    fontWeight: FontWeight.bold,
                                    letterSpacing: 3,
                                    color: pal.ink,
                                    fontFeatures: const [FontFeature.tabularFigures()],
                                  ),
                                ),
                                const SizedBox(height: 4),
                                Text(
                                  _qrState == 'pending'
                                      ? '等待已登录端批准（每 2 秒自动轮询）…'
                                      : (_qrState == 'approved' ? '已授权成功' : '短码已过期'),
                                  style: const TextStyle(fontSize: 11, color: AveraTokens.textDim),
                                ),
                              ],
                            ),
                          ),
                          GlassIconButton(
                            icon: Icons.copy_rounded,
                            onTap: () {
                              Clipboard.setData(ClipboardData(text: _qrCode));
                              ScaffoldMessenger.of(context).showSnackBar(
                                const SnackBar(content: Text('已复制授权短码')),
                              );
                            },
                          ),
                        ],
                      ),
                    ),
                  ],
                  if (app.isLoggedIn) ...[
                    const SizedBox(height: 12),
                    const Text(
                      '授权其他设备（桌面 / Web 端扫码短码）',
                      style: TextStyle(fontSize: 12, color: AveraTokens.textDim),
                    ),
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        Expanded(child: _field(_approveCodeCtrl, '', '输入 8 位短码', pal)),
                        const SizedBox(width: 8),
                        GlassPrimaryButton(
                          label: '批准',
                          height: 42,
                          busy: _busy,
                          onTap: _approveOtherDevice,
                        ),
                      ],
                    ),
                  ],
                ],
              ),
            ),

            if (_statusMsg.isNotEmpty) ...[
              const SizedBox(height: 12),
              Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: (_statusOk ? const Color(0xFF45B075) : AveraTokens.danger).withValues(alpha: 0.16),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(
                    color: (_statusOk ? const Color(0xFF45B075) : AveraTokens.danger).withValues(alpha: 0.5),
                  ),
                ),
                child: Text(
                  _statusMsg,
                  style: TextStyle(
                    fontSize: 12.5,
                    color: _statusOk ? const Color(0xFF8EE6B4) : AveraTokens.danger,
                  ),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _card(AveraPalette pal, Widget child) {
    return ClipRRect(
      borderRadius: BorderRadius.circular(18),
      child: EdgeLight(
        radius: 18,
        level: 0.55,
        bloomW: 2.5,
        child: Container(
          padding: const EdgeInsets.all(16),
          color: pal.card,
          child: child,
        ),
      ),
    );
  }

  Widget _field(
    TextEditingController ctrl,
    String label,
    String hint,
    AveraPalette pal, {
    bool obscure = false,
  }) {
    return TextField(
      controller: ctrl,
      obscureText: obscure,
      style: const TextStyle(fontSize: 13.5, color: AveraTokens.textPrimary),
      decoration: InputDecoration(
        labelText: label.isEmpty ? null : label,
        labelStyle: const TextStyle(fontSize: 12, color: AveraTokens.textDim),
        hintText: hint,
        hintStyle: const TextStyle(fontSize: 12.5, color: AveraTokens.textFaint),
        filled: true,
        fillColor: pal.bgRaised,
        isDense: true,
        contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 11),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: AveraTokens.stroke),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: const BorderSide(color: AveraTokens.stroke),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: BorderSide(color: pal.ink, width: 1),
        ),
      ),
    );
  }
}
