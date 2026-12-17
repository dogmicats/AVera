import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart' show SchedulerPhase;

import '../core/api_client.dart';
import '../core/app_state.dart';
import '../theme/avera_theme.dart';
import '../theme/avera_tokens.dart';
import 'download_services.dart';

final RegExp _kConnectRawUriRe = RegExp(r'(https?|magnet|ed2k):', caseSensitive: false);
final RegExp _kConnectUnsafeRe = RegExp(
  r'([\\/]|https?://|magnet:|ed2k:|@|traceback|exception|stack\s*trace|socket|bearer|token|password|secret)',
  caseSensitive: false,
);

AveraPalette _connectPaletteOf(BuildContext context) =>
    context.dependOnInheritedWidgetOfExactType<AveraThemeScope>()?.notifier?.palette ??
    AveraTokens.paletteOf(AveraTokens.defaultThemeKey);

String _connectSessionKeyOf(AveraAppState app) {
  final authed = app.isLoggedIn && app.api.hasAuth;
  return '${app.api.sessionKey}|${app.currentUser.id}|${app.username}|${app.role}|${app.isAdmin ? 1 : 0}|${app.canDownload ? 1 : 0}|${authed ? 1 : 0}';
}

String _safeShortText(Object? raw, {int maxLen = 180}) {
  final s = '${raw ?? ''}'.trim().replaceAll(RegExp(r'[\r\n\t]+'), ' ');
  if (s.isEmpty || _kConnectRawUriRe.hasMatch(s)) return '';
  return s.length > maxLen ? '${s.substring(0, maxLen)}…' : s;
}

String _safeInstructionsText(Object? raw) {
  final s = '${raw ?? ''}'.trim();
  if (s.isEmpty) return '';
  final lines = s
      .split(RegExp(r'\r?\n'))
      .map((line) => line.trim())
      .where((line) => line.isNotEmpty && !_kConnectRawUriRe.hasMatch(line))
      .toList(growable: false);
  final joined = lines.join('\n');
  return joined.length > 600 ? '${joined.substring(0, 600)}…' : joined;
}

bool isValidHttpsEndpoint(String raw) {
  final trimmed = raw.trim();
  if (trimmed.isEmpty || trimmed.contains(RegExp(r'\s'))) return false;
  final uri = Uri.tryParse(trimmed);
  if (uri == null) return false;
  return uri.scheme.toLowerCase() == 'https' &&
      uri.host.isNotEmpty &&
      uri.userInfo.isEmpty &&
      (uri.path.isEmpty || uri.path == '/') &&
      !uri.hasQuery && !uri.hasFragment &&
      (!uri.hasPort || uri.port > 0 && uri.port <= 65535);
}

class DownloadInstallableReceiver {
  const DownloadInstallableReceiver({
    required this.id,
    required this.name,
    this.description = '',
  });

  final String id;
  final String name;
  final String description;

  String get displayName => name.isNotEmpty ? name : id;

  static DownloadInstallableReceiver? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final id = '${raw['id'] ?? ''}'.trim();
    if (id.isEmpty) return null;
    final name = _safeShortText(raw['name'], maxLen: 64);
    final desc = _safeShortText(raw['description'], maxLen: 180);
    return DownloadInstallableReceiver(
      id: id,
      name: name.isNotEmpty ? name : id,
      description: desc,
    );
  }
}

List<DownloadInstallableReceiver> parseInstallableReceivers(Object? raw) {
  if (raw is! List) return const [];
  final out = <DownloadInstallableReceiver>[];
  final seen = <String>{};
  for (final item in raw) {
    final parsed = DownloadInstallableReceiver.fromJson(item);
    if (parsed != null && seen.add(parsed.id)) out.add(parsed);
  }
  return List<DownloadInstallableReceiver>.unmodifiable(out);
}

class DownloadAccountSetup {
  const DownloadAccountSetup({
    required this.drivers,
    required this.instructions,
    required this.revision,
  });

  final List<String> drivers;
  final String instructions;
  final String revision;

  static DownloadAccountSetup? fromJson(Object? raw) {
    if (raw is! Map) return null;
    final rev = '${raw['revision'] ?? ''}'.trim();
    if (rev.isEmpty) return null;
    final drivers = <String>[];
    if (raw['drivers'] is List) {
      for (final d in raw['drivers'] as List) {
        final s = '${d ?? ''}'.trim();
        if (s.isNotEmpty && !drivers.contains(s)) drivers.add(s);
      }
    }
    if (drivers.isEmpty) return null;
    return DownloadAccountSetup(
      drivers: List<String>.unmodifiable(drivers),
      instructions: _safeInstructionsText(raw['instructions']),
      revision: rev,
    );
  }
}

class DownloadConnectResult {
  const DownloadConnectResult({
    required this.connected,
    this.provider,
  });

  final bool connected;
  final DownloadProviderInfo? provider;
}

Future<({bool enabled, String? error})> confirmAndEnableReceiver({
  required BuildContext context,
  required DownloadInstallableReceiver receiver,
  required bool Function() beforeSend,
}) async {
  final app = AveraAppScope.of(context);
  final captured = _connectSessionKeyOf(app);
  if (!app.isLoggedIn || !app.api.hasAuth || !app.isAdmin) {
    return (enabled: false, error: '仅管理员可启用接收插件');
  }
  final pal = _connectPaletteOf(context);
  final confirmed = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      backgroundColor: pal.bgRaised,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AveraTokens.rCard),
        side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
      ),
      title: Text(
        '启用「${receiver.displayName}」？',
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
      content: const SingleChildScrollView(
        child: Text(
          '给整个服务启用插件，每位管理员需单独连接，收藏的链接不会自动发送。',
          style: TextStyle(
            fontSize: 13,
            height: 1.5,
            color: AveraTokens.textDim,
          ),
        ),
      ),
      actions: [
        TextButton(
          style: TextButton.styleFrom(foregroundColor: AveraTokens.textDim),
          onPressed: () => Navigator.of(ctx).pop(false),
          child: const Text('取消'),
        ),
        FilledButton(
          style: FilledButton.styleFrom(
            backgroundColor: pal.accent,
            foregroundColor: pal.onAccent,
          ),
          onPressed: () => Navigator.of(ctx).pop(true),
          child: const Text('确认启用'),
        ),
      ],
    ),
  );
  if (confirmed != true || !context.mounted) {
    return (enabled: false, error: null);
  }
  final currentApp = AveraAppScope.of(context);
  if (!currentApp.isLoggedIn ||
      !currentApp.api.hasAuth ||
      !currentApp.isAdmin ||
      _connectSessionKeyOf(currentApp) != captured ||
      !beforeSend()) {
    return (enabled: false, error: '账号或会话已变化，未启用插件');
  }
  try {
    final res = await currentApp.api.postJson(
      '/api/v1/downloads/receivers/${Uri.encodeComponent(receiver.id)}/enable',
      body: const <String, dynamic>{},
    );
    if (!context.mounted ||
        _connectSessionKeyOf(AveraAppScope.of(context)) != captured) {
      return (enabled: false, error: null);
    }
    if (res['ok'] == true) {
      return (enabled: true, error: null);
    }
    return (enabled: false, error: '未能确认启用结果，请刷新后核对');
  } catch (e) {
    final code = e is ApiException ? e.statusCode : 0;
    if (code == 401) return (enabled: false, error: '登录状态已失效，请重新登录');
    if (code == 403) return (enabled: false, error: '仅管理员可启用接收插件');
    if (code == 404 || code == 405 || code == 501) {
      return (enabled: false, error: '当前服务端暂不支持启用此接收插件');
    }
    return (enabled: false, error: '启用接收插件失败，请稍后重试');
  }
}

class InstallableReceiversSection extends StatelessWidget {
  const InstallableReceiversSection({
    super.key,
    required this.receivers,
    required this.onEnable,
    this.busyId,
    this.disabled = false,
    this.title = '可选接收插件',
  });

  final List<DownloadInstallableReceiver> receivers;
  final ValueChanged<DownloadInstallableReceiver> onEnable;
  final String? busyId;
  final bool disabled;
  final String title;

  @override
  Widget build(BuildContext context) {
    if (receivers.isEmpty) return const SizedBox.shrink();
    final pal = _connectPaletteOf(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: Text(
            title,
            style: const TextStyle(
              fontSize: 13.5,
              fontWeight: FontWeight.w600,
              color: AveraTokens.textPrimary,
            ),
          ),
        ),
        for (var i = 0; i < receivers.length; i++) ...[
          if (i > 0) const SizedBox(height: 8),
          _itemCard(pal, receivers[i]),
        ],
      ],
    );
  }

  Widget _itemCard(AveraPalette pal, DownloadInstallableReceiver item) {
    final isBusy = busyId == item.id;
    final locked = disabled || busyId != null;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: pal.card,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AveraTokens.stroke, width: 0.75),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                item.displayName,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 14,
                  fontWeight: FontWeight.w600,
                  color: AveraTokens.textPrimary,
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                decoration: BoxDecoration(
                  color: pal.cardHi,
                  borderRadius: BorderRadius.circular(6),
                  border: Border.all(color: AveraTokens.stroke, width: 0.75),
                ),
                child: const Text(
                  '可选插件',
                  style: TextStyle(fontSize: 11, color: AveraTokens.textDim),
                ),
              ),
            ],
          ),
          if (item.description.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              item.description,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 12,
                height: 1.4,
                color: AveraTokens.textDim,
              ),
            ),
          ],
          const SizedBox(height: 10),
          OutlinedButton.icon(
            style: OutlinedButton.styleFrom(
              visualDensity: VisualDensity.compact,
              backgroundColor: pal.soft,
              foregroundColor: pal.ink,
              side: BorderSide(color: pal.ink.withValues(alpha: 0.35), width: 0.75),
            ),
            onPressed: locked ? null : () => onEnable(item),
            icon: isBusy
                ? SizedBox(
                    width: 14,
                    height: 14,
                    child: CircularProgressIndicator(strokeWidth: 2, color: pal.ink),
                  )
                : const Icon(Icons.extension_outlined, size: 16),
            label: Text(isBusy ? '启用中' : '启用'),
          ),
        ],
      ),
    );
  }
}

class DownloadConnectPage extends StatefulWidget {
  const DownloadConnectPage({super.key, required this.provider});

  final DownloadProviderInfo provider;

  @override
  State<DownloadConnectPage> createState() => _DownloadConnectPageState();
}

class _DownloadConnectPageState extends State<DownloadConnectPage>
    with WidgetsBindingObserver {
  final TextEditingController _endpointCtrl = TextEditingController();
  final TextEditingController _usernameCtrl = TextEditingController();
  final TextEditingController _passwordCtrl = TextEditingController();
  final TextEditingController _otpCtrl = TextEditingController();

  String _sessionKey = '';
  bool _appResumed = true;
  bool _sessionInvalid = false;
  bool _submitting = false;
  bool _confirmed = false;
  int _seq = 0;

  String _driver = '';
  String? _errorText;
  String? _bgNotice;

  DownloadAccountSetup? get _setup => widget.provider.accountSetup;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final app = AveraAppScope.of(context);
    final nextKey = _connectSessionKeyOf(app);
    final allowed =
        app.isLoggedIn &&
        app.api.hasAuth &&
        app.isAdmin &&
        widget.provider.canConnectAccount;
    if (_sessionKey.isEmpty) {
      _sessionKey = nextKey;
      if (!allowed) {
        _sessionInvalid = true;
        _clearInputs();
      } else if (!app.api.isSecureConnectTransport) {
        _clearInputs();
      }
      return;
    }
    if (nextKey != _sessionKey || !allowed) {
      _sessionKey = nextKey;
      _seq++;
      _sessionInvalid = true;
      _submitting = false;
      _clearInputs();
      _popSafely();
      return;
    }
    if (!app.api.isSecureConnectTransport) {
      _seq++;
      _submitting = false;
      _clearInputs();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    final backgrounded =
        state == AppLifecycleState.inactive ||
        state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached;
    _appResumed = resumed;
    if (backgrounded) {
      _seq++;
      _clearInputs();
      if (mounted) {
        setState(() {
          _submitting = false;
          _errorText = null;
          _bgNotice = '已清空账号信息，请重新填写。';
        });
      }
    }
  }

  @override
  void dispose() {
    _seq++;
    _clearInputs();
    WidgetsBinding.instance.removeObserver(this);
    _endpointCtrl.dispose();
    _usernameCtrl.dispose();
    _passwordCtrl.dispose();
    _otpCtrl.dispose();
    super.dispose();
  }

  void _clearInputs() {
    _endpointCtrl.clear();
    _usernameCtrl.clear();
    _passwordCtrl.clear();
    _otpCtrl.clear();
    _driver = '';
    _confirmed = false;
  }

  void _popSafely([DownloadConnectResult? result]) {
    if (!mounted) return;
    final route = ModalRoute.of(context);
    if (route == null || !route.isActive) return;
    void finish() {
      if (!mounted) return;
      final nav = Navigator.of(context);
      if (route.isCurrent) {
        nav.pop(result);
      } else if (route.isActive) {
        route.navigator?.removeRoute(route);
      }
    }

    if (WidgetsBinding.instance.schedulerPhase ==
        SchedulerPhase.persistentCallbacks) {
      WidgetsBinding.instance.addPostFrameCallback((_) => finish());
    } else {
      finish();
    }
  }

  bool _sameSession(String captured) {
    if (!mounted || _sessionInvalid) return false;
    final app = AveraAppScope.of(context);
    return app.isLoggedIn &&
        app.api.hasAuth &&
        app.isAdmin &&
        app.api.isSecureConnectTransport &&
        _connectSessionKeyOf(app) == captured;
  }

  bool get _canSubmit {
    final setup = _setup;
    if (_submitting || _sessionInvalid || !_appResumed || setup == null) {
      return false;
    }
    if (_driver.isEmpty || !setup.drivers.contains(_driver)) return false;
    if (!isValidHttpsEndpoint(_endpointCtrl.text)) return false;
    if (_usernameCtrl.text.trim().isEmpty) return false;
    if (_passwordCtrl.text.isEmpty) return false;
    if (!_confirmed) return false;
    return true;
  }

  String _mapConnectReason(
    Object? raw, {
    required String endpoint,
    required String username,
    required String password,
    required String otp,
  }) {
    final s = '${raw ?? ''}'.trim();
    if (s.isEmpty) {
      return '未能完成连接，请核对驱动、HTTPS 地址与账号凭据后重试。';
    }
    final lower = s.toLowerCase();
    final mapped = switch (lower) {
      'invalid_credentials' || 'auth_failed' || 'unauthorized' =>
        '账号或密码未通过校验，请核对后重试。',
      'otp_required' || 'need_otp' || '2fa_required' =>
        '该账号需要填写验证码，请补充验证码后重试。',
      'invalid_otp' || 'otp_invalid' =>
        '验证码无效或已过期，请核对后重试。',
      'invalid_endpoint' || 'unsafe_endpoint' || 'https_required' =>
        '服务地址未通过校验，请确认使用有效的 HTTPS 地址。',
      'invalid_driver' || 'unsupported_driver' =>
        '所选驱动不可用，请刷新服务状态后重新选择。',
      'revision_mismatch' || 'stale_revision' || 'conflict' =>
        '配置版本已变更，请返回刷新服务状态后重试。',
      'rate_limited' || 'too_many_requests' =>
        '尝试过于频繁，请稍后再试。',
      'redirect_blocked' =>
        '连接遇到重定向并已中止，请核对服务地址。',
      'timeout' =>
        '连接超时，未自动重试，请稍后手动重试。',
      'forbidden' =>
        '仅管理员可连接此下载服务。',
      _ => '',
    };
    if (mapped.isNotEmpty) return mapped;
    // Allow fixed short Chinese prompt from backend only if strictly safe and
    // never echoing user-entered sensitive values.
    final echoesInput =
        (endpoint.isNotEmpty && s.contains(endpoint)) ||
        (username.isNotEmpty && s.contains(username)) ||
        (password.isNotEmpty && s.contains(password)) ||
        (otp.isNotEmpty && s.contains(otp));
    if (!echoesInput &&
        s.length <= 80 &&
        !_kConnectUnsafeRe.hasMatch(s) &&
        RegExp(r'[\u4e00-\u9fff]').hasMatch(s)) {
      return s;
    }
    return '未能完成连接，请核对驱动、HTTPS 地址与账号凭据后重试。';
  }

  String _mapConnectException(Object err) {
    if (err is TimeoutException) {
      return '连接超时，未自动重试，请稍后手动重试。';
    }
    if (err is ApiException) {
      final code = err.statusCode;
      if (code == 401) return '登录状态已失效，请重新登录后再试。';
      if (code == 403) return '仅管理员可连接此下载服务。';
      if (code == 409) return '配置版本已变更，请返回刷新服务状态后重试。';
      if (code == 429) return '尝试过于频繁，请稍后再试。';
      if (code >= 300 && code < 400) return '请求遇到重定向并已中止，请核对服务地址。';
      if (code == 400 || code == 422) return '提交内容未通过校验，请核对驱动、HTTPS 地址与凭据。';
      if (code == 408 || code == 504) return '连接超时，未自动重试，请稍后手动重试。';
    }
    return '连接未能完成，请检查网络或服务状态后手动重试。';
  }

  Future<void> _submit() async {
    final setup = _setup;
    if (!_canSubmit || setup == null) return;
    final app = AveraAppScope.of(context);
    final captured = _sessionKey;
    final apiSession = app.api.sessionKey;
    if (!_sameSession(captured)) return;

    final driver = _driver;
    final endpoint = _endpointCtrl.text.trim();
    final username = _usernameCtrl.text.trim();
    final password = _passwordCtrl.text;
    final otp = _otpCtrl.text.trim();

    final seq = ++_seq;
    setState(() {
      _submitting = true;
      _errorText = null;
      _bgNotice = null;
    });

    try {
      final res = await app.api.connectDownloadProvider(
        providerId: widget.provider.id,
        expectedSessionKey: apiSession,
        driver: driver,
        endpoint: endpoint,
        username: username,
        password: password,
        otp: otp,
        revision: setup.revision,
        confirm: true,
      );
      if (!mounted || seq != _seq || !_sameSession(captured) || !_appResumed) {
        return;
      }
      if (res['connected'] == true) {
        final updated = DownloadProviderInfo.fromJson(res['provider']);
        _clearInputs();
        setState(() => _submitting = false);
        _popSafely(DownloadConnectResult(connected: true, provider: updated));
        return;
      }
      _otpCtrl.clear();
      setState(() {
        _submitting = false;
        _errorText = _mapConnectReason(
          res['reason'],
          endpoint: endpoint,
          username: username,
          password: password,
          otp: otp,
        );
      });
    } catch (err) {
      if (!mounted || seq != _seq || !_sameSession(captured)) return;
      _otpCtrl.clear();
      setState(() {
        _submitting = false;
        _errorText = _mapConnectException(err);
      });
    }
  }

  InputDecoration _fieldDecoration(AveraPalette pal, String label, String hint) =>
      InputDecoration(
        labelText: label,
        hintText: hint,
        isDense: true,
        filled: true,
        fillColor: pal.card,
        labelStyle: const TextStyle(color: AveraTokens.textDim, fontSize: 13),
        hintStyle: const TextStyle(color: AveraTokens.textFaint, fontSize: 12),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(10),
          borderSide: const BorderSide(color: AveraTokens.stroke, width: 0.75),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(10),
          borderSide: BorderSide(color: pal.ink, width: 1),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final app = AveraAppScope.of(context);
    final pal = _connectPaletteOf(context);
    final setup = _setup;
    final secureTransport = app.api.isSecureConnectTransport;
    final allowed =
        !_sessionInvalid &&
        app.isLoggedIn &&
        app.api.hasAuth &&
        app.isAdmin &&
        widget.provider.canConnectAccount &&
        setup != null;
    final titleText =
        widget.provider.isWaitingLogin ? '连接账号' : '重新连接';

    final localTheme = Theme.of(context).copyWith(
      scaffoldBackgroundColor: AveraTokens.bgRoot,
      dividerColor: AveraTokens.stroke,
      colorScheme: Theme.of(context).colorScheme.copyWith(
        primary: pal.accent,
        onPrimary: pal.onAccent,
        surface: pal.card,
        onSurface: AveraTokens.textPrimary,
        outline: AveraTokens.strokeHi,
        outlineVariant: AveraTokens.stroke,
      ),
    );

    return PopScope(
      onPopInvokedWithResult: (didPop, _) {
        if (didPop) {
          _seq++;
          _clearInputs();
        }
      },
      child: Theme(
        data: localTheme,
        child: Scaffold(
          backgroundColor: AveraTokens.bgRoot,
          appBar: AppBar(
            backgroundColor: AveraTokens.bgRoot,
            surfaceTintColor: Colors.transparent,
            title: Text(
              '$titleText · ${widget.provider.displayName}',
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            ),
          ),
          body: !allowed
              ? _blockedView(
                  pal,
                  '当前账号或服务状态不可进行连接配置，请返回下载服务刷新核对。',
                )
              : !secureTransport
                  ? _blockedView(
                      pal,
                      '请先用 HTTPS 地址连接 AVera，再输入账号信息。当前连接下仍能收藏和复制链接。',
                    )
                  : _formView(pal, setup, titleText),
        ),
      ),
    );
  }

  Widget _blockedView(AveraPalette pal, String message) => ListView(
        padding: const EdgeInsets.fromLTRB(20, 48, 20, 24),
        children: [
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: AveraTokens.gold.withValues(alpha: 0.14),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(
                color: AveraTokens.gold.withValues(alpha: 0.34),
                width: 0.75,
              ),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Padding(
                  padding: EdgeInsets.only(top: 1),
                  child: Icon(Icons.lock_outline, size: 18, color: AveraTokens.gold),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Text(
                    message,
                    style: const TextStyle(
                      fontSize: 13,
                      height: 1.5,
                      color: AveraTokens.gold,
                    ),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 16),
          Center(
            child: OutlinedButton(
              style: OutlinedButton.styleFrom(
                backgroundColor: pal.cardHi,
                foregroundColor: AveraTokens.textPrimary,
                side: const BorderSide(color: AveraTokens.strokeHi, width: 0.75),
              ),
              onPressed: () => _popSafely(),
              child: const Text('返回'),
            ),
          ),
        ],
      );

  Widget _formView(
    AveraPalette pal,
    DownloadAccountSetup setup,
    String actionLabel,
  ) {
    final endpointRaw = _endpointCtrl.text.trim();
    final showEndpointWarn =
        endpointRaw.isNotEmpty && !isValidHttpsEndpoint(endpointRaw);

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 10, 16, 28),
      children: [
        if (setup.instructions.isNotEmpty) ...[
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AveraTokens.stroke, width: 0.75),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Padding(
                  padding: EdgeInsets.only(top: 2),
                  child: Icon(Icons.info_outline, size: 16, color: AveraTokens.textDim),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    setup.instructions,
                    style: const TextStyle(
                      fontSize: 12.5,
                      height: 1.45,
                      color: AveraTokens.textDim,
                    ),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 12),
        ],
        if (_bgNotice != null) ...[
          _noticeCard(pal, _bgNotice!, isDanger: false),
          const SizedBox(height: 12),
        ],
        if (_errorText != null) ...[
          _noticeCard(pal, _errorText!, isDanger: true),
          const SizedBox(height: 12),
        ],
        const Text(
          '选择驱动',
          style: TextStyle(
            fontSize: 13,
            fontWeight: FontWeight.w600,
            color: AveraTokens.textPrimary,
          ),
        ),
        const SizedBox(height: 6),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final drv in setup.drivers)
              ChoiceChip(
                showCheckmark: false,
                label: Text(drv, maxLines: 1, overflow: TextOverflow.ellipsis),
                selected: _driver == drv,
                backgroundColor: pal.card,
                selectedColor: pal.soft,
                side: BorderSide(
                  color: _driver == drv
                      ? pal.ink.withValues(alpha: 0.45)
                      : AveraTokens.stroke,
                  width: 0.75,
                ),
                labelStyle: TextStyle(
                  color: _driver == drv ? pal.ink : AveraTokens.textPrimary,
                  fontSize: 12.5,
                  fontWeight: _driver == drv ? FontWeight.w600 : FontWeight.w500,
                ),
                onSelected: _submitting
                    ? null
                    : (sel) => setState(() {
                          _driver = sel ? drv : '';
                          _errorText = null;
                        }),
              ),
          ],
        ),
        const SizedBox(height: 14),
        TextField(
          controller: _endpointCtrl,
          enabled: !_submitting,
          keyboardType: TextInputType.url,
          autocorrect: false,
          enableSuggestions: false,
          enableIMEPersonalizedLearning: false,
          style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 13.5),
          decoration: _fieldDecoration(pal, 'HTTPS 服务地址', '以 https:// 开头'),
          onChanged: (_) => setState(() => _errorText = null),
        ),
        if (showEndpointWarn) ...[
          const SizedBox(height: 5),
          const Text(
            '请填写 HTTPS 服务根地址，去掉路径、参数和登录信息。',
            style: TextStyle(fontSize: 11.5, color: AveraTokens.gold),
          ),
        ],
        const SizedBox(height: 12),
        TextField(
          controller: _usernameCtrl,
          enabled: !_submitting,
          autocorrect: false,
          enableSuggestions: false,
          enableIMEPersonalizedLearning: false,
          style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 13.5),
          decoration: _fieldDecoration(pal, '专用普通用户名', '请使用权限受限的专用普通账号'),
          onChanged: (_) => setState(() => _errorText = null),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _passwordCtrl,
          enabled: !_submitting,
          obscureText: true,
          autocorrect: false,
          enableSuggestions: false,
          enableIMEPersonalizedLearning: false,
          style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 13.5),
          decoration: _fieldDecoration(pal, '密码', '请输入对应账号密码'),
          onChanged: (_) => setState(() => _errorText = null),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _otpCtrl,
          enabled: !_submitting,
          autocorrect: false,
          enableSuggestions: false,
          enableIMEPersonalizedLearning: false,
          style: const TextStyle(color: AveraTokens.textPrimary, fontSize: 13.5),
          decoration: _fieldDecoration(pal, '验证码（可选）', '如已开启二次验证请填写，否则留空'),
          onChanged: (_) => setState(() => _errorText = null),
        ),
        const SizedBox(height: 14),
        InkWell(
          borderRadius: BorderRadius.circular(10),
          onTap: _submitting
              ? null
              : () => setState(() => _confirmed = !_confirmed),
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
            decoration: BoxDecoration(
              color: pal.card,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(
                color: _confirmed
                    ? pal.ink.withValues(alpha: 0.4)
                    : AveraTokens.stroke,
                width: 0.75,
              ),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Checkbox(
                  value: _confirmed,
                  visualDensity: VisualDensity.compact,
                  activeColor: pal.accent,
                  checkColor: pal.onAccent,
                  onChanged: _submitting
                      ? null
                      : (v) => setState(() => _confirmed = v == true),
                ),
                const SizedBox(width: 4),
                const Expanded(
                  child: Padding(
                    padding: EdgeInsets.only(top: 6),
                    child: Text(
                      '已核对专用账号权限和重试设置。连接后由我选目录，不自动发送收藏的链接。',
                      style: TextStyle(
                        fontSize: 12,
                        height: 1.45,
                        color: AveraTokens.textDim,
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 16),
        SizedBox(
          width: double.infinity,
          child: FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: pal.accent,
              foregroundColor: pal.onAccent,
              padding: const EdgeInsets.symmetric(vertical: 12),
            ),
            onPressed: _canSubmit ? _submit : null,
            child: _submitting
                ? SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(
                      strokeWidth: 2,
                      color: pal.onAccent,
                    ),
                  )
                : Text('确认$actionLabel'),
          ),
        ),
      ],
    );
  }

  Widget _noticeCard(
    AveraPalette pal,
    String text, {
    required bool isDanger,
  }) {
    final color = isDanger ? AveraTokens.danger : AveraTokens.gold;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 9),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: color.withValues(alpha: 0.34), width: 0.75),
      ),
      child: Text(
        text,
        style: TextStyle(fontSize: 12.5, height: 1.45, color: color),
      ),
    );
  }
}
