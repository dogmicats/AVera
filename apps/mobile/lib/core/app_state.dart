import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:flutter/foundation.dart' show ChangeNotifier;
import 'package:flutter/widgets.dart' show BuildContext, InheritedNotifier;
import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';
import '../theme/avera_theme.dart';
import 'api_client.dart';
import 'lan_discovery.dart';
import 'models.dart';
import 'playback_bridge.dart';
import 'storage.dart';
import 'tonight.dart';

/// Central reactive application state shared across all pages.
class AveraAppState extends ChangeNotifier {
  AveraAppState({
    required this.storage,
    required this.api,
    required this.theme,
  });

  // Only the current account's in-memory shortlist survives navigation.
  final TonightQueue tonight = TonightQueue();

  @override
  void notifyListeners() {
    tonight.sync(isLoggedIn ? api.sessionKey : '');
    super.notifyListeners();
  }

  @override
  void dispose() {
    tonight.dispose();
    super.dispose();
  }

  final AveraStorage storage;
  final AveraApiClient api;
  final AveraThemeController theme;
  final FloatPlayerController floatPlayer = FloatPlayerController();

  bool initialized = false;
  bool connected = false;
  bool connecting = false;
  String connectionError = '';
  String username = '';
  String role = 'viewer';
  UserAccount currentUser = const UserAccount();
  String lastServerId = '';
  String lastSessionNotice = '';

  CapabilitiesInfo capabilities = const CapabilitiesInfo();
  UserPreferences preferences = const UserPreferences();
  List<LibraryInfo> libraries = const [];
  final Set<String> favoriteKeys = <String>{};

  // Playback continuity settings (BOTH DEFAULT OFF per DESIGN_CLIENTS_PARITY §4.4)
  bool playerPipAuto = false;
  bool pipSupported = false;
  bool playerBgPlay = false;
  bool shortsPosterBg = true;
  SubStyleConfig subStyle = const SubStyleConfig();

  // Shorts likes (separate from film favorites)
  final Set<String> shortsLikes = <String>{};
  // Shorts prefetch cache for 0ms entry
  List<ShortClip> prefetchedShorts = const [];
  DateTime? shortsFetchedAt;

  // Offline download manager state
  bool offlineWifiOnly = true;
  int offlineMaxGb = 8;
  List<OfflineTask> offlineTasks = const [];
  final Map<String, bool> _cancelDownloads = <String, bool>{};
  final Map<String, int> _runningBytes = <String, int>{};
  final Map<String, String> _activeRuns = <String, String>{};
  final Set<String> _removedRuns = <String>{};
  int _downloadRunSeq = 0;
  final Map<String, String> _offlineErrors = <String, String>{};
  int _sessionGen = 0;
  String _localScope = '';
  String get localScope => _localScope;

  // Global refresh epoch so tabs re-fetch after edits/favorites
  int refreshEpoch = 0;

  bool get isAdmin => role == 'admin' || currentUser.isAdmin;
  bool get isLoggedIn => api.hasAuth && connected;
  bool get canDownload => isAdmin || currentUser.canDownload;
  bool get canUseAi => isAdmin || currentUser.canUseAi;
  bool get canCast => isAdmin || currentUser.canCast;
  bool get canEditMeta => isAdmin || currentUser.canEditMeta;
  String get displayName => currentUser.shownName.isNotEmpty ? currentUser.shownName : username;

  Future<void> bootstrap() async {
    await storage.init();
    api.lanUrl = storage.lanUrl;
    api.wanUrl = storage.wanUrl;
    api.mode = storage.netMode;
    lastServerId = storage.serverId;
    api.token = await storage.readToken();
    username = await storage.readUsername();
    role = await storage.readRole();
    currentUser = UserAccount(username: username, role: role);

    theme.setTheme(storage.themeKey);
    preferences = UserPreferences(
      cardTitleFields: storage.cardTitleFields,
      cardTitleSeparator: storage.cardTitleSeparator,
      theme: storage.themeKey,
      homeModules: storage.homeModules,
      gridColumns: storage.gridColumns,
      stillColumns: storage.stillColumns,
    );

    pipSupported = await PlaybackPlatformBridge.instance.isPipSupported();
    playerPipAuto = pipSupported && storage.playerPipAuto;
    playerBgPlay = storage.playerBgPlay;
    shortsPosterBg = storage.shortsPosterBg;
    subStyle = storage.subStyle;
    offlineWifiOnly = storage.offlineWifiOnly;
    offlineMaxGb = storage.offlineMaxGb;
    if (api.hasAuth || username.isNotEmpty) {
      _applyScope(storage.localScope.isNotEmpty ? storage.localScope : _deriveFallbackScope(), bumpGen: false);
    }

    initialized = true;
    notifyListeners();

    if (api.isConfigured) {
      await connect();
    }
  }

  Future<bool> connect() async {
    connecting = true;
    connectionError = '';
    notifyListeners();
    try {
      await api.resolveEndpoint();
      capabilities = await api.capabilities();
      if (api.hasAuth) {
        try {
          await refreshMe();
          connected = true;
          await _syncAfterLogin();
        } on ApiException catch (e) {
          if (e.statusCode == 401 || e.statusCode == 403) {
            await _clearLocalSession();
            if (e.statusCode == 403) {
              connectionError = e.message;
            }
          } else {
            connectionError = e.message;
          }
        }
      } else {
        connected = false;
        if (username.isEmpty && _localScope.isNotEmpty) {
          _applyScope('');
        }
      }
      // Record permanent server_id silently for future LAN IP-change self-healing
      unawaited(_captureServerId());
      connecting = false;
      notifyListeners();
      return connected;
    } catch (e) {
      // A public server ID cannot authorize moving credentials to a new address.
      if (!api.hasAuth && api.mode != 'wan' && lastServerId.isNotEmpty) {
        try {
          final found = await LanDiscoveryScanner.scan(
            timeout: const Duration(milliseconds: 900),
            automatic: true,
          );
          for (final srv in found) {
            if (srv.serverId == lastServerId && srv.baseUrl != api.lanUrl) {
              await storage.saveConnection(
                lanUrl: srv.baseUrl,
                wanUrl: api.wanUrl.isNotEmpty ? api.wanUrl : srv.wanUrl,
                mode: api.mode,
                serverId: srv.serverId,
              );
              api.lanUrl = storage.lanUrl;
              api.wanUrl = storage.wanUrl;
              api.activeBase = api.lanUrl;
              api.onWan = false;
              capabilities = await api.capabilities();
              connecting = false;
              notifyListeners();
              return connected;
            }
          }
        } catch (_) {}
      }
      // Auto-mode fallback from LAN to WAN on data fetch error
      if (api.mode == 'auto' && !api.onWan && api.wanUrl.isNotEmpty) {
        api.activeBase = api.wanUrl;
        api.onWan = true;
        try {
          capabilities = await api.capabilities();
          if (api.hasAuth) {
            await refreshMe();
            connected = true;
            await _syncAfterLogin();
          }
          connecting = false;
          notifyListeners();
          return connected;
        } on ApiException catch (e2) {
          if (e2.statusCode == 401 || e2.statusCode == 403) {
            await _clearLocalSession();
            if (e2.statusCode == 403) connectionError = e2.message;
          } else {
            connectionError = '无法连接服务器（已尝试局域网与公网地址）：$e2';
          }
        } catch (e2) {
          connectionError = '无法连接服务器（已尝试局域网与公网地址）：$e2';
        }
      } else {
        connectionError = '无法连接服务器：${api.activeBase.isEmpty ? "未配置地址" : api.activeBase}';
      }
      connected = false;
      connecting = false;
      notifyListeners();
      return false;
    }
  }

  Future<void> _captureServerId() async {
    try {
      final d = await api.discoverPublic();
      final sid = '${d['server_id'] ?? ''}'.trim();
      if (sid.isNotEmpty && sid != lastServerId) {
        lastServerId = sid;
        await storage.setServerId(sid);
      }
    } catch (_) {}
  }

  String _taskKey(String ck, String fk) => '$ck::$fk';
  String _encodeScope(String raw) =>
      raw.trim().isEmpty ? '' : base64Url.encode(utf8.encode(raw.trim())).replaceAll('=', '');

  String _deriveFallbackScope() {
    final raw = api.activeBase.isNotEmpty
        ? api.activeBase
        : (api.mode == 'wan'
            ? (api.wanUrl.isNotEmpty ? api.wanUrl : api.lanUrl)
            : (api.lanUrl.isNotEmpty ? api.lanUrl : api.wanUrl));
    final base = raw.trim().replaceAll(RegExp(r'/+$'), '').toLowerCase();
    final uname = (currentUser.username.isNotEmpty ? currentUser.username : username).trim().toLowerCase();
    if (base.isEmpty || (currentUser.id <= 0 && uname.isEmpty)) return '';
    final libs = currentUser.allowedLibraryIds == null
        ? '*'
        : (List<String>.from(currentUser.allowedLibraryIds!)..sort()).join(',');
    return _encodeScope('fb|$base|${currentUser.id}|$uname|$libs');
  }

  bool _isCurrentSession(int gen, String scope, String account) =>
      gen == _sessionGen && scope == _localScope && account == username;

  void _resetScopedState({bool clearSession = false}) {
    _cancelDownloads.updateAll((_, _) => true);
    _activeRuns.clear();
    _runningBytes.clear();
    _offlineErrors.clear();
    _localScope = '';
    prefetchedShorts = const [];
    shortsFetchedAt = null;
    shortsLikes.clear();
    offlineTasks = const [];
    if (clearSession) {
      libraries = const [];
      favoriteKeys.clear();
    }
  }

  void _applyScope(String nextScope, {bool bumpGen = true}) {
    if (nextScope == _localScope) return;
    if (bumpGen && _localScope.isNotEmpty) _sessionGen++;
    _resetScopedState();
    _localScope = nextScope;
    unawaited(storage.setLocalScope(nextScope));
    if (nextScope.isEmpty) return;
    shortsLikes.addAll(storage.readShortsLikes(scope: nextScope));
    offlineTasks = storage
        .readOfflineTasks(scope: nextScope)
        .map((t) => t.status == 'run' ? t.copyWith(status: 'pause') : t)
        .toList();
  }

  Future<void> refreshMe() async {
    final gen = _sessionGen;
    final meRes = await api.me();
    if (gen != _sessionGen) return;
    final u = (meRes['user'] as Map<String, dynamic>?) ?? meRes;
    currentUser = UserAccount.fromJson(u);
    username = currentUser.username.isNotEmpty ? currentUser.username : username;
    role = currentUser.role;
    final rawScope = meRes['local_scope'] is String ? (meRes['local_scope'] as String).trim() : '';
    _applyScope(rawScope.isNotEmpty ? _encodeScope('s|$rawScope') : _deriveFallbackScope());
    unawaited(storage.writeUserMeta(username, role));
    notifyListeners();
  }

  Future<void> _syncAfterLogin() async {
    final gen = _sessionGen;
    final scope = _localScope;
    try {
      final results = await Future.wait([
        api.listLibraries(),
        api.getPreferences(),
      ]);
      if (gen != _sessionGen || scope != _localScope) return;
      libraries = results[0] as List<LibraryInfo>;
      final cloudPrefs = results[1] as UserPreferences;
      preferences = cloudPrefs;
      theme.setTheme(cloudPrefs.theme);
      await storage.setThemeKey(cloudPrefs.theme);
      await storage.setGridColumns(cloudPrefs.gridColumns);
      await storage.setStillColumns(cloudPrefs.stillColumns);
      await storage.setCardTitleFields(cloudPrefs.cardTitleFields);
      await storage.setCardTitleSeparator(cloudPrefs.cardTitleSeparator);
      await storage.setHomeModules(cloudPrefs.homeModules);
    } catch (_) {}
    if (gen != _sessionGen || scope != _localScope) return;
    // Warm shorts feed in background for 0ms entry
    unawaited(prefetchShorts());
  }

  Future<void> saveConnectionAndConnect({
    required String lanUrl,
    required String wanUrl,
    required String mode,
    String? serverId,
  }) async {
    String clean(String url) => url.trim().replaceAll(RegExp(r'/+$'), '');
    final serverChanged = clean(lanUrl) != clean(api.lanUrl) ||
        clean(wanUrl) != clean(api.wanUrl) ||
        (serverId != null && serverId.isNotEmpty && lastServerId.isNotEmpty && serverId != lastServerId);
    if (serverChanged) await _clearLocalSession();
    await storage.saveConnection(lanUrl: lanUrl, wanUrl: wanUrl, mode: mode, serverId: serverId);
    api.lanUrl = storage.lanUrl;
    api.wanUrl = storage.wanUrl;
    api.mode = storage.netMode;
    if (serverId != null && serverId.isNotEmpty) {
      lastServerId = serverId;
    }
    await connect();
  }

  Future<void> setupAdminAndLogin(String user, String pass) async {
    await api.resolveEndpoint();
    await api.setupInitialAdmin(username: user, password: pass);
    await loginWithPassword(user, pass);
  }

  Future<void> loginWithPassword(String user, String pass) async {
    await api.resolveEndpoint();
    final res = await api.login(username: user, password: pass);
    final bearer = '${res['bearer_token'] ?? ''}';
    if (bearer.isEmpty) {
      throw ApiException(500, '登录响应缺少令牌');
    }
    lastSessionNotice = '${res['session_notice'] ?? ''}';
    final u = (res['user'] as Map<String, dynamic>?) ?? const {};
    currentUser = UserAccount.fromJson(u);
    await completeTokenLogin(
      bearerToken: bearer,
      user: '${u['username'] ?? user}',
      userRole: '${u['role'] ?? 'admin'}',
    );
  }

  Future<void> completeTokenLogin({
    required String bearerToken,
    String user = '',
    String userRole = 'admin',
  }) async {
    _sessionGen++;
    _resetScopedState(clearSession: true);
    if (user.isEmpty || currentUser.username != user) {
      currentUser = UserAccount(username: user, role: userRole);
    }
    api.token = bearerToken;
    username = user;
    role = userRole;
    await storage.setLocalScope('');
    await storage.writeToken(bearerToken);
    await storage.writeUserMeta(username, role);
    connected = true;
    final gen = _sessionGen;
    try {
      await refreshMe();
    } catch (_) {}
    if (gen != _sessionGen) return;
    if (_localScope.isEmpty) _applyScope(_deriveFallbackScope(), bumpGen: false);
    await _syncAfterLogin();
    unawaited(_captureServerId());
    bumpRefresh();
    notifyListeners();
  }

  Future<void> logout() async {
    try {
      await api.postJson('/api/v1/auth/logout');
    } catch (_) {}
    await _clearLocalSession();
  }

  Future<void> _clearLocalSession() async {
    _sessionGen++;
    _resetScopedState(clearSession: true);
    api.token = '';
    connected = false;
    username = '';
    role = 'viewer';
    currentUser = const UserAccount();
    lastSessionNotice = '';
    floatPlayer.closeAndDispose();
    await storage.clearAuth();
    notifyListeners();
  }

  // --- Cloud-Synced UI Preferences ---

  Future<void> setTheme(String key) async {
    theme.setTheme(key);
    preferences = preferences.copyWith(theme: key);
    await storage.setThemeKey(key);
    notifyListeners();
    if (isLoggedIn) {
      unawaited(api.updatePreferences({'theme': key}).catchError((_) => preferences));
    }
  }

  Future<void> setGridColumns(int cols) async {
    final c = cols.clamp(2, 4);
    if (c == preferences.gridColumns) return;
    preferences = preferences.copyWith(gridColumns: c);
    await storage.setGridColumns(c);
    notifyListeners();
    if (isLoggedIn) {
      unawaited(api.updatePreferences({'grid_columns': c}).catchError((_) => preferences));
    }
  }

  Future<void> zoomGridColumns(double scale) async {
    if (scale > 1.18) {
      await setGridColumns(preferences.gridColumns - 1);
    } else if (scale < 0.84) {
      await setGridColumns(preferences.gridColumns + 1);
    }
  }

  Future<void> setStillColumns(int cols) async {
    final c = cols.clamp(1, 4);
    if (c == preferences.stillColumns) return;
    preferences = preferences.copyWith(stillColumns: c);
    await storage.setStillColumns(c);
    notifyListeners();
    if (isLoggedIn) {
      unawaited(api.updatePreferences({'still_columns': c}).catchError((_) => preferences));
    }
  }

  Future<void> zoomStillColumns(double scale) async {
    if (scale > 1.18) {
      await setStillColumns(preferences.stillColumns - 1);
    } else if (scale < 0.84) {
      await setStillColumns(preferences.stillColumns + 1);
    }
  }

  Future<void> setCardTitleTemplate(List<String> fields, String sep) async {
    final clean = fields.isEmpty ? const ['number', 'title', 'actors'] : fields;
    preferences = preferences.copyWith(cardTitleFields: clean, cardTitleSeparator: sep);
    await storage.setCardTitleFields(clean);
    await storage.setCardTitleSeparator(sep);
    notifyListeners();
    if (isLoggedIn) {
      unawaited(api.updatePreferences({
        'card_title_fields': clean,
        'card_title_separator': sep,
      }).catchError((_) => preferences));
    }
  }

  Future<void> setHomeModules(List<String> modules) async {
    preferences = preferences.copyWith(homeModules: modules);
    await storage.setHomeModules(modules);
    notifyListeners();
    if (isLoggedIn) {
      unawaited(api.updatePreferences({'home_modules': modules}).catchError((_) => preferences));
    }
  }

  // --- Playback Continuity (Mutual exclusion: PiP priority when both toggled) ---

  Future<void> setPlayerPipAuto(bool enabled) async {
    playerPipAuto = enabled && pipSupported;
    enabled = playerPipAuto;
    if (enabled && playerBgPlay) {
      playerBgPlay = false;
      await storage.setPlayerBgPlay(false);
    }
    await storage.setPlayerPipAuto(enabled);
    notifyListeners();
  }

  Future<void> setPlayerBgPlay(bool enabled) async {
    playerBgPlay = enabled;
    if (enabled && playerPipAuto) {
      playerPipAuto = false;
      await storage.setPlayerPipAuto(false);
    }
    await storage.setPlayerBgPlay(enabled);
    notifyListeners();
  }

  Future<void> setShortsPosterBg(bool enabled) async {
    shortsPosterBg = enabled;
    await storage.setShortsPosterBg(enabled);
    notifyListeners();
  }

  Future<void> updateSubStyle(SubStyleConfig next) async {
    subStyle = next;
    await storage.saveSubStyle(next);
    notifyListeners();
  }

  Future<void> toggleShortsLike(String canonicalKey) async {
    if (_localScope.isEmpty) return;
    if (shortsLikes.contains(canonicalKey)) {
      shortsLikes.remove(canonicalKey);
    } else {
      shortsLikes.add(canonicalKey);
    }
    await storage.setShortsLikes(shortsLikes.toList(), scope: _localScope);
    notifyListeners();
  }

  Future<void> prefetchShorts({bool force = false}) async {
    if (!isLoggedIn || _localScope.isEmpty) return;
    if (!force &&
        prefetchedShorts.isNotEmpty &&
        shortsFetchedAt != null &&
        DateTime.now().difference(shortsFetchedAt!).inSeconds < 120) {
      return;
    }
    final gen = _sessionGen;
    final scope = _localScope;
    try {
      final clips = await api.getShortsFeed(limit: 16);
      if (gen != _sessionGen || scope != _localScope || !isLoggedIn) return;
      prefetchedShorts = clips;
      shortsFetchedAt = DateTime.now();
    } catch (_) {}
  }

  // --- Offline Downloads with Wi-Fi Guard & Quota ---

  Future<void> setOfflineWifiOnly(bool v) async {
    offlineWifiOnly = v;
    await storage.setOfflineWifiOnly(v);
    notifyListeners();
  }

  Future<void> setOfflineMaxGb(int gb) async {
    offlineMaxGb = gb;
    await storage.setOfflineMaxGb(gb);
    notifyListeners();
  }

  int get _offlineQuotaBytes => offlineMaxGb <= 0 ? 0 : offlineMaxGb * 1024 * 1024 * 1024;
  int _taskFootprint(OfflineTask t) {
    final runId = _activeRuns['$_sessionGen::${_taskKey(t.canonicalKey, t.fileKey)}'];
    return (runId != null ? _runningBytes[runId] : null) ?? (t.status == 'done' ? t.totalBytes : t.doneBytes);
  }
  int get offlineTotalBytes => offlineTasks.fold<int>(0, (acc, t) => acc + _taskFootprint(t));
  int _quotaUsedExcluding(String key) => offlineTasks.fold<int>(
      0, (acc, t) => _taskKey(t.canonicalKey, t.fileKey) == key ? acc : acc + _taskFootprint(t));
  String offlineTaskError(OfflineTask task) => _offlineErrors[_taskKey(task.canonicalKey, task.fileKey)] ?? '';

  Map<String, double>? offlineProgress(String canonicalKey, String fileKey) =>
      storage.readOfflineProgress(scope: _localScope, canonicalKey: canonicalKey, fileKey: fileKey);

  Future<void> saveOfflineProgress(String scope, String canonicalKey, String fileKey, double position, double duration) async {
    await storage.saveOfflineProgress(scope: scope, canonicalKey: canonicalKey, fileKey: fileKey, position: position, duration: duration);
    if (_localScope == scope) notifyListeners();
  }

  bool hasValidOfflineFile(OfflineTask t) {
    if (t.status != 'done' || t.localPath.isEmpty || t.doneBytes <= 0) return false;
    try {
      final f = File(t.localPath);
      return f.existsSync() && f.lengthSync() > 0;
    } catch (_) {
      return false;
    }
  }

  OfflineTask? findOfflineTask(String canonicalKey, [String? fileKey]) {
    for (final t in offlineTasks) {
      if (t.canonicalKey == canonicalKey && (fileKey == null || t.fileKey == fileKey)) return t;
    }
    return null;
  }

  Future<String> enqueueOfflineDownload({
    required String canonicalKey,
    required String fileKey,
    required String number,
    required String title,
    required String streamUrl,
    String poster = '',
  }) async {
    final gen = _sessionGen, scope = _localScope;
    if (scope.isEmpty) return '请先登录账号后再下载';
    if (offlineWifiOnly && !await PlaybackPlatformBridge.instance.isOnWifi()) {
      return '已开启「仅 Wi-Fi 下载」，请连接 Wi-Fi 后再试';
    }
    if (_sessionGen != gen || _localScope != scope) return '账号状态已变更，请重试';
    final existing = findOfflineTask(canonicalKey, fileKey);
    if (existing != null) {
      if (existing.status == 'run') return '正在下载中';
      if (existing.status == 'done' && hasValidOfflineFile(existing)) return '该版本已缓存到本机';
    }
    final limit = _offlineQuotaBytes;
    if (limit > 0 && offlineTotalBytes >= limit) {
      return '离线空间已达配额上限（$offlineMaxGb GB），请先清理旧缓存';
    }
    final keep = existing != null && existing.status != 'done';
    final task = OfflineTask(
      canonicalKey: canonicalKey,
      fileKey: fileKey,
      title: title,
      number: number,
      url: api.resolveUrl(streamUrl),
      poster: poster,
      localPath: keep ? existing.localPath : '',
      status: 'run',
      doneBytes: keep ? existing.doneBytes : 0,
      totalBytes: keep ? existing.totalBytes : 0,
    );
    _offlineErrors.remove(_taskKey(canonicalKey, fileKey));
    offlineTasks = [...offlineTasks.where((t) => !(t.canonicalKey == canonicalKey && t.fileKey == fileKey)), task];
    await storage.saveOfflineTasks(offlineTasks, scope: scope);
    if (_sessionGen != gen || _localScope != scope) return '账号状态已变更，请重试';
    if (!offlineTasks.any((t) => identical(t, task))) return '下载任务已取消';
    notifyListeners();
    unawaited(_runOfflineDownload(task));
    return '已加入离线下载队列';
  }

  bool _looksLikeNonMedia(List<int> b) {
    int i = (b.length >= 3 && b[0] == 0xEF && b[1] == 0xBB && b[2] == 0xBF) ? 3 : 0;
    while (i < b.length && (b[i] == 32 || b[i] == 9 || b[i] == 10 || b[i] == 13)) {
      i++;
    }
    if (i >= b.length) return false;
    final h = String.fromCharCodes(b.sublist(i, i + 24 < b.length ? i + 24 : b.length)).toLowerCase();
    return h.startsWith('<!doctype') || h.startsWith('<html') || h.startsWith('<head') ||
        h.startsWith('<body') || h.startsWith('<?xml') ||
        (h.startsWith('{') && (h.contains('"error"') || h.contains('"detail"')));
  }

  Future<void> _runOfflineDownload(OfflineTask task) async {
    final gen = _sessionGen, scope = _localScope, account = username, token = api.token;
    if (scope.isEmpty) return;
    final taskKey = _taskKey(task.canonicalKey, task.fileKey), slotKey = '$gen::$taskKey';
    final runSeq = ++_downloadRunSeq, runId = '$slotKey::$runSeq';
    bool isActive() => _isCurrentSession(gen, scope, account) && _activeRuns[slotKey] == runId;
    final client = http.Client();
    IOSink? sink;
    Timer? wifiTimer;
    bool wifiInterrupted = false, wifiCheckInFlight = false;
    bool sinkOpened = false;
    int startByte = 0, received = 0, total = 0;
    String filePath = '';

    Future<void> stop(String st, int bytes, {int? tot, String? err}) async {
      final s = sink;
      sink = null;
      var diskErr = false;
      if (s != null) {
        try { await s.flush(); } catch (_) { diskErr = true; }
        try { await s.close(); } catch (_) { diskErr = true; }
      }
      if (diskErr || st == 'done') {
        var actual = 0;
        try { final f = filePath.isEmpty ? null : File(filePath); if (f != null && await f.exists()) actual = await f.length(); } catch (_) { diskErr = true; }
        if (diskErr || (st == 'done' && (actual != bytes || actual <= 0))) { st = 'fail'; err = '本地写入失败，请检查存储空间后重试'; bytes = actual; tot = total; }
      }
      if (!isActive()) return;
      _activeRuns.remove(slotKey);
      _runningBytes.remove(runId);
      if (err != null) {
        _offlineErrors[taskKey] = err;
      } else if (st != 'fail') {
        _offlineErrors.remove(taskKey);
      }
      _updateTask(task.canonicalKey, task.fileKey,
          (t) => t.copyWith(status: st, doneBytes: bytes, totalBytes: tot ?? total, localPath: bytes > 0 ? filePath : ''),
          gen, scope, account);
    }

    final prevRunId = _activeRuns[slotKey];
    if (prevRunId != null) {
      _cancelDownloads[prevRunId] = true;
      _runningBytes.remove(prevRunId);
      _removedRuns.add(prevRunId);
    }
    _activeRuns[slotKey] = runId;
    _cancelDownloads[runId] = false;
    Future<bool> wifiAllowed() async {
      if (!offlineWifiOnly) return true;
      final onWifi = await PlaybackPlatformBridge.instance.isOnWifi();
      return !offlineWifiOnly || onWifi;
    }
    wifiTimer = Timer.periodic(const Duration(seconds: 1), (_) async {
      if (wifiCheckInFlight || !isActive()) return;
      wifiCheckInFlight = true;
      try {
        if (!await wifiAllowed() && isActive()) {
          wifiInterrupted = true;
          client.close();
        }
      } finally { wifiCheckInFlight = false; }
    });
    try {
      final dir = await getApplicationDocumentsDirectory();
      final dlDir = Directory('${dir.path}/avera_offline/$scope');
      if (!await dlDir.exists()) await dlDir.create(recursive: true);
      final safeName = '${task.canonicalKey}_${task.fileKey}'.replaceAll(RegExp(r'[^A-Za-z0-9_\-]'), '_');
      final file = task.localPath.isNotEmpty
          ? File(task.localPath)
          : File('${dlDir.path}/${safeName}_${DateTime.now().microsecondsSinceEpoch}_$runSeq.mp4');
      filePath = file.path;
      startByte = await file.exists() ? await file.length() : 0;
      if (!isActive()) return;
      if (_cancelDownloads[runId] == true) { await stop('pause', startByte); return; }
      if (!await wifiAllowed()) { await stop('pause', startByte, err: 'Wi-Fi 已断开，下载已暂停；已保存的部分会保留，请连接 Wi-Fi 后继续'); return; }
      if (!isActive()) return;
      _runningBytes[runId] = startByte;

      final req = http.Request('GET', Uri.parse(task.url));
      if (token.isNotEmpty) req.headers['Authorization'] = 'Bearer $token';
      if (startByte > 0) req.headers['Range'] = 'bytes=$startByte-';
      final resp = await client.send(req);
      if (!isActive()) return;
      if (_cancelDownloads[runId] == true) { await stop('pause', startByte); return; }

      final code = resp.statusCode;
      if (code != 200 && code != 206) {
        final msg = (code == 401 || code == 403) ? '登录已失效或无下载权限（HTTP $code）'
            : code == 404 ? '片源不存在（HTTP 404）' : code == 503 ? '服务暂不可用（HTTP 503）'
            : code == 416 ? '断点区间无效（HTTP 416）' : '下载失败（HTTP $code）';
        await stop('fail', startByte, err: msg);
        return;
      }
      final ct = (resp.headers['content-type'] ?? '').toLowerCase().split(';').first.trim();
      if (ct.startsWith('text/') || ct == 'application/json' || ct.endsWith('+json') ||
          ct == 'application/xml' || ct == 'application/xhtml+xml') {
        await stop('fail', startByte, err: '服务端返回非媒体内容，请检查登录后重试');
        return;
      }

      final bool isAppend;
      int? expectedBodyLen;
      if (code == 206) {
        final m = RegExp(r'^bytes\s+(\d+)-(\d+)/(\d+)$', caseSensitive: false)
            .firstMatch((resp.headers['content-range'] ?? '').trim());
        if (m == null) { await stop('fail', startByte, err: '服务端返回无效断点区间，请重试'); return; }
        final rStart = int.parse(m.group(1)!), rEnd = int.parse(m.group(2)!), rTotal = int.parse(m.group(3)!);
        expectedBodyLen = rEnd - rStart + 1;
        if (rStart != startByte || rEnd < rStart || rEnd + 1 != rTotal ||
            (resp.contentLength != null && resp.contentLength != expectedBodyLen)) {
          await stop('fail', startByte, err: '断点区间校验失败，请重试');
          return;
        }
        isAppend = true; total = rTotal; received = startByte;
      } else {
        if (resp.contentLength == 0) { await stop('fail', startByte, err: '下载响应为空，请重试'); return; }
        isAppend = false;
        expectedBodyLen = (resp.contentLength != null && resp.contentLength! > 0) ? resp.contentLength : null;
        total = expectedBodyLen ?? 0; received = 0;
      }

      final initLimit = _offlineQuotaBytes;
      if (initLimit > 0 && total > 0 && _quotaUsedExcluding(taskKey) + total > initLimit) {
        await stop('fail', startByte, err: '超出离线空间配额（$offlineMaxGb GB），请先清理旧缓存');
        return;
      }
      if (!isActive()) return;
      if (total > 0) _runningBytes[runId] = total;

      int bodyReceived = 0;
      DateTime lastNotify = DateTime.now();
      DateTime lastWifiCheck = DateTime.now();
      int bytesSinceWifiCheck = 0;
      await for (final chunk in resp.stream) {
        if (!isActive()) return;
        if (_cancelDownloads[runId] == true) { await stop('pause', sinkOpened ? received : startByte); return; }
        final checkWifi = offlineWifiOnly && (bytesSinceWifiCheck + chunk.length >= 2 * 1024 * 1024 ||
            DateTime.now().difference(lastWifiCheck) >= const Duration(seconds: 2));
        if (wifiInterrupted || (checkWifi && !await wifiAllowed())) {
          await stop('pause', sinkOpened ? received : startByte, err: 'Wi-Fi 已断开，下载已暂停；已保存的部分会保留，请连接 Wi-Fi 后继续');
          return;
        }
        if (checkWifi) {
          bytesSinceWifiCheck = 0;
          lastWifiCheck = DateTime.now();
        }
        if (!isActive()) return;
        if (wifiInterrupted) { await stop('pause', sinkOpened ? received : startByte, err: 'Wi-Fi 已断开，下载已暂停；已保存的部分会保留，请连接 Wi-Fi 后继续'); return; }
        if (chunk.isEmpty) continue;
        if (sink == null && _looksLikeNonMedia(chunk)) {
          await stop('fail', startByte, err: '服务端返回登录页或错误内容，请重试');
          return;
        }
        if (expectedBodyLen != null && bodyReceived + chunk.length > expectedBodyLen) {
          await stop('fail', sinkOpened ? received : startByte, err: '响应长度异常，请重试');
          return;
        }
        final nextReceived = received + chunk.length;
        final curLimit = _offlineQuotaBytes;
        if (curLimit > 0 && _quotaUsedExcluding(taskKey) + nextReceived > curLimit) {
          await stop('fail', sinkOpened ? received : startByte, err: '超出离线空间配额（$offlineMaxGb GB），请先清理旧缓存');
          return;
        }
        if (!isActive()) return;
        final activeSink = sink ??= file.openWrite(mode: isAppend ? FileMode.append : FileMode.write);
        sinkOpened = true;
        received = nextReceived;
        bodyReceived += chunk.length;
        bytesSinceWifiCheck += chunk.length;
        if (total == 0 || received > total) _runningBytes[runId] = received;
        activeSink.add(chunk);
        if (bodyReceived == chunk.length || DateTime.now().difference(lastNotify).inMilliseconds > 350) {
          lastNotify = DateTime.now();
          _updateTask(task.canonicalKey, task.fileKey,
              (t) => t.copyWith(status: 'run', doneBytes: received, totalBytes: total, localPath: filePath),
              gen, scope, account);
        }
      }

      if (!isActive()) return;
      if (wifiInterrupted || !await wifiAllowed()) {
        await stop('pause', sinkOpened ? received : startByte, err: 'Wi-Fi 已断开，下载已暂停；已保存的部分会保留，请连接 Wi-Fi 后继续');
        return;
      }
      if (!isActive()) return;
      if (_cancelDownloads[runId] == true) { await stop('pause', sinkOpened ? received : startByte); return; }
      if (bodyReceived <= 0) { await stop('fail', startByte, err: '下载响应为空，请重试'); return; }
      if ((expectedBodyLen != null && bodyReceived != expectedBodyLen) || (total > 0 && received != total)) {
        await stop('fail', received, err: '下载未完整结束，请重试');
        return;
      }
      await stop('done', received, tot: received);
    } catch (_) {
      final saved = sinkOpened ? received : startByte;
      await stop(wifiInterrupted || _cancelDownloads[runId] == true ? 'pause' : 'fail', saved,
          err: wifiInterrupted ? 'Wi-Fi 已断开，下载已暂停；已保存的部分会保留，请连接 Wi-Fi 后继续' : (_cancelDownloads[runId] == true ? null : '网络中断或下载失败，请重试'));
    } finally {
      wifiTimer.cancel();
      final s = sink; sink = null;
      if (s != null) {
        try { await s.flush(); } catch (_) {}
        try { await s.close(); } catch (_) {}
      }
      client.close();
      if (_activeRuns[slotKey] == runId) _activeRuns.remove(slotKey);
      _runningBytes.remove(runId);
      _cancelDownloads.remove(runId);
      if (_removedRuns.remove(runId) &&
          filePath.isNotEmpty &&
          !offlineTasks.any((t) => t.localPath == filePath)) {
        try {
          final f = File(filePath);
          if (await f.exists()) await f.delete();
        } catch (_) {}
      }
    }
  }

  void pauseOfflineTask(OfflineTask task) {
    final runId = _activeRuns['$_sessionGen::${_taskKey(task.canonicalKey, task.fileKey)}'];
    if (runId != null) _cancelDownloads[runId] = true;
  }

  Future<void> removeOfflineTask(OfflineTask task) async {
    final gen = _sessionGen, scope = _localScope, idx = offlineTasks.indexWhere((t) => identical(t, task));
    if (scope.isEmpty || idx < 0) return;
    final taskKey = _taskKey(task.canonicalKey, task.fileKey);
    final activeRunId = _activeRuns.remove('$gen::$taskKey');
    if (activeRunId != null) {
      _cancelDownloads[activeRunId] = true;
      _runningBytes.remove(activeRunId);
      _removedRuns.add(activeRunId);
    }
    _offlineErrors.remove(taskKey);
    final nextTasks = [...offlineTasks]..removeAt(idx);
    offlineTasks = nextTasks; notifyListeners();
    await storage.saveOfflineTasks(nextTasks, scope: scope);
    if (task.localPath.isNotEmpty && !offlineTasks.any((t) => t.localPath == task.localPath)) {
      try {
        final f = File(task.localPath);
        if (await f.exists()) await f.delete();
      } catch (_) {}
    }
  }

  Future<void> clearAllOfflineTasks() async {
    for (final t in List<OfflineTask>.from(offlineTasks)) {
      await removeOfflineTask(t);
    }
  }

  void _updateTask(String ck, String fk, OfflineTask Function(OfflineTask) fn,
      int gen, String scope, String account) {
    if (!_isCurrentSession(gen, scope, account)) return;
    offlineTasks = offlineTasks
        .map((t) => (t.canonicalKey == ck && t.fileKey == fk) ? fn(t) : t)
        .toList();
    unawaited(storage.saveOfflineTasks(offlineTasks, scope: scope));
    notifyListeners();
  }

  void bumpRefresh() {
    refreshEpoch++;
    notifyListeners();
  }
}

class AveraAppScope extends InheritedNotifier<AveraAppState> {
  const AveraAppScope({
    super.key,
    required AveraAppState state,
    required super.child,
  }) : super(notifier: state);

  static AveraAppState of(BuildContext context) {
    final scope = context.dependOnInheritedWidgetOfExactType<AveraAppScope>();
    assert(scope != null, 'AveraAppScope not found');
    return scope!.notifier!;
  }
}
