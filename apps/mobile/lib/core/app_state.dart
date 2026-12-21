import 'dart:async';
import 'dart:io';
import 'package:flutter/material.dart';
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

    playerPipAuto = storage.playerPipAuto;
    playerBgPlay = storage.playerBgPlay;
    shortsPosterBg = storage.shortsPosterBg;
    subStyle = storage.subStyle;
    shortsLikes
      ..clear()
      ..addAll(storage.shortsLikes);
    offlineWifiOnly = storage.offlineWifiOnly;
    offlineMaxGb = storage.offlineMaxGb;
    offlineTasks = storage.readOfflineTasks();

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
            connected = false;
            api.token = '';
            currentUser = const UserAccount();
            await storage.clearAuth();
            if (e.statusCode == 403) {
              connectionError = e.message;
            }
          } else {
            connectionError = e.message;
          }
        }
      } else {
        connected = false;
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

  Future<void> refreshMe() async {
    final meRes = await api.me();
    final u = (meRes['user'] as Map<String, dynamic>?) ?? meRes;
    currentUser = UserAccount.fromJson(u);
    username = currentUser.username.isNotEmpty ? currentUser.username : username;
    role = currentUser.role;
    unawaited(storage.writeUserMeta(username, role));
    notifyListeners();
  }

  Future<void> _syncAfterLogin() async {
    try {
      final results = await Future.wait([
        api.listLibraries(),
        api.getPreferences(),
      ]);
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
    if (api.hasAuth && (clean(lanUrl) != clean(api.lanUrl) ||
        clean(wanUrl) != clean(api.wanUrl))) {
      await _clearLocalSession();
    }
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
    api.token = bearerToken;
    username = user;
    role = userRole;
    await storage.writeToken(bearerToken);
    await storage.writeUserMeta(username, role);
    connected = true;
    try {
      await refreshMe();
    } catch (_) {}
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
    playerPipAuto = enabled;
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
    if (shortsLikes.contains(canonicalKey)) {
      shortsLikes.remove(canonicalKey);
    } else {
      shortsLikes.add(canonicalKey);
    }
    await storage.setShortsLikes(shortsLikes.toList());
    notifyListeners();
  }

  Future<void> prefetchShorts({bool force = false}) async {
    if (!isLoggedIn) return;
    if (!force &&
        prefetchedShorts.isNotEmpty &&
        shortsFetchedAt != null &&
        DateTime.now().difference(shortsFetchedAt!).inSeconds < 120) {
      return;
    }
    try {
      prefetchedShorts = await api.getShortsFeed(limit: 16);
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

  int get offlineTotalBytes =>
      offlineTasks.fold<int>(0, (acc, t) => acc + (t.status == 'done' ? t.totalBytes : t.doneBytes));

  OfflineTask? findOfflineTask(String canonicalKey, [String? fileKey]) {
    for (final t in offlineTasks) {
      if (t.canonicalKey == canonicalKey && (fileKey == null || t.fileKey == fileKey)) {
        return t;
      }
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
    if (offlineWifiOnly) {
      final onWifi = await PlaybackPlatformBridge.instance.isOnWifi();
      if (!onWifi) {
        return '已开启「仅 Wi-Fi 下载」，请连接 Wi-Fi 后再试';
      }
    }
    if (offlineMaxGb > 0 && offlineTotalBytes > offlineMaxGb * 1024 * 1024 * 1024) {
      return '离线空间已达配额上限（$offlineMaxGb GB），请先清理旧缓存';
    }
    final existing = findOfflineTask(canonicalKey, fileKey);
    if (existing != null && (existing.status == 'done' || existing.status == 'run')) {
      return existing.status == 'done' ? '该版本已缓存到本机' : '正在下载中';
    }
    final task = OfflineTask(
      canonicalKey: canonicalKey,
      fileKey: fileKey,
      title: title,
      number: number,
      url: api.resolveUrl(streamUrl),
      poster: poster,
      status: 'run',
    );
    offlineTasks = [
      ...offlineTasks.where((t) => !(t.canonicalKey == canonicalKey && t.fileKey == fileKey)),
      task,
    ];
    await storage.saveOfflineTasks(offlineTasks);
    notifyListeners();
    unawaited(_runOfflineDownload(task));
    return '已加入离线下载队列';
  }

  Future<void> _runOfflineDownload(OfflineTask task) async {
    final key = '${task.canonicalKey}::${task.fileKey}';
    _cancelDownloads[key] = false;
    try {
      final dir = await getApplicationDocumentsDirectory();
      final dlDir = Directory('${dir.path}/avera_offline');
      if (!await dlDir.exists()) await dlDir.create(recursive: true);
      final safeName = '${task.canonicalKey}_${task.fileKey}'.replaceAll(RegExp(r'[^A-Za-z0-9_\-]'), '_');
      final file = File('${dlDir.path}/$safeName.mp4');
      int startByte = await file.exists() ? await file.length() : 0;

      final req = http.Request('GET', Uri.parse(task.url));
      if (api.token.isNotEmpty) {
        req.headers['Authorization'] = 'Bearer ${api.token}';
      }
      if (startByte > 0) {
        req.headers['Range'] = 'bytes=$startByte-';
      }
      final resp = await http.Client().send(req);
      final contentLen = resp.contentLength ?? 0;
      final total = resp.statusCode == 206 ? startByte + contentLen : contentLen;
      final sink = file.openWrite(mode: resp.statusCode == 206 ? FileMode.append : FileMode.write);
      int received = resp.statusCode == 206 ? startByte : 0;
      DateTime lastNotify = DateTime.now();

      await for (final chunk in resp.stream) {
        if (_cancelDownloads[key] == true) {
          await sink.close();
          _updateTask(task.canonicalKey, task.fileKey, (t) => t.copyWith(status: 'pause', doneBytes: received, totalBytes: total));
          return;
        }
        sink.add(chunk);
        received += chunk.length;
        if (DateTime.now().difference(lastNotify).inMilliseconds > 350) {
          lastNotify = DateTime.now();
          _updateTask(
            task.canonicalKey,
            task.fileKey,
            (t) => t.copyWith(status: 'run', doneBytes: received, totalBytes: total, localPath: file.path),
          );
        }
      }
      await sink.close();
      _updateTask(
        task.canonicalKey,
        task.fileKey,
        (t) => t.copyWith(status: 'done', doneBytes: received, totalBytes: received, localPath: file.path),
      );
    } catch (_) {
      _updateTask(task.canonicalKey, task.fileKey, (t) => t.copyWith(status: 'fail'));
    }
  }

  void pauseOfflineTask(OfflineTask task) {
    _cancelDownloads['${task.canonicalKey}::${task.fileKey}'] = true;
  }

  Future<void> removeOfflineTask(OfflineTask task) async {
    _cancelDownloads['${task.canonicalKey}::${task.fileKey}'] = true;
    if (task.localPath.isNotEmpty) {
      try {
        final f = File(task.localPath);
        if (await f.exists()) await f.delete();
      } catch (_) {}
    }
    offlineTasks = offlineTasks
        .where((t) => !(t.canonicalKey == task.canonicalKey && t.fileKey == task.fileKey))
        .toList();
    await storage.saveOfflineTasks(offlineTasks);
    notifyListeners();
  }

  Future<void> clearAllOfflineTasks() async {
    for (final t in List<OfflineTask>.from(offlineTasks)) {
      await removeOfflineTask(t);
    }
  }

  void _updateTask(String ck, String fk, OfflineTask Function(OfflineTask) fn) {
    offlineTasks = offlineTasks
        .map((t) => (t.canonicalKey == ck && t.fileKey == fk) ? fn(t) : t)
        .toList();
    unawaited(storage.saveOfflineTasks(offlineTasks));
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
