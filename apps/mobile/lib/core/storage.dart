import 'dart:convert';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'models.dart';

/// Secure credential + local preference storage.
///
/// Security invariant (DESIGN_CLIENTS_PARITY §4.2):
/// - Auth bearer token is stored EXCLUSIVELY in Android Keystore / iOS Keychain
///   via [FlutterSecureStorage], NEVER in plaintext SharedPreferences or URL query.
class AveraStorage {
  AveraStorage({
    FlutterSecureStorage? secure,
    SharedPreferences? prefs,
  })  : _secure = secure ??
            const FlutterSecureStorage(
              aOptions: AndroidOptions(encryptedSharedPreferences: true),
              iOptions: IOSOptions(accessibility: KeychainAccessibility.first_unlock),
            ),
        _prefs = prefs;

  static const _kToken = 'avera_bearer_token';
  static const _kUsername = 'avera_username';
  static const _kRole = 'avera_role';

  static const _kLanUrl = 'net_lan_url';
  static const _kWanUrl = 'net_wan_url';
  static const _kNetMode = 'net_mode'; // auto | lan | wan
  static const _kServerId = 'net_server_id';
  static const _kLocalScope = 'auth_local_scope';
  static const _kTheme = 'ui_theme_key';
  static const _kGridCols = 'ui_grid_cols';
  static const _kStillCols = 'ui_still_cols';
  static const _kTitleFields = 'ui_title_fields';
  static const _kTitleSep = 'ui_title_sep';
  static const _kHomeModules = 'ui_home_modules';
  static const _kPipAuto = 'player_pip_auto';
  static const _kBgPlay = 'player_bg_play';
  static const _kShortsPosterBg = 'shorts_poster_bg';
  static const _kShortsLikes = 'shorts_likes';
  static const _kSubSize = 'sub_size';
  static const _kSubOutline = 'sub_outline';
  static const _kSubPos = 'sub_pos';
  static const _kSubBg = 'sub_bg';
  static const _kWifiOnly = 'offline_wifi_only';
  static const _kMaxGb = 'offline_max_gb';
  static const _kOfflineTasks = 'offline_tasks_v1';
  static const _kCastCondLast = 'cast_cond_last';

  final FlutterSecureStorage _secure;
  SharedPreferences? _prefs;

  Future<void> init() async {
    _prefs ??= await SharedPreferences.getInstance();
  }

  // --- Secure Credentials (Keystore / Keychain) ---

  Future<String> readToken() async {
    try {
      return (await _secure.read(key: _kToken)) ?? '';
    } catch (_) {
      return '';
    }
  }

  Future<void> writeToken(String token) async {
    try {
      if (token.isEmpty) {
        await _secure.delete(key: _kToken);
      } else {
        await _secure.write(key: _kToken, value: token);
      }
    } catch (_) {}
  }

  Future<String> readUsername() async {
    try {
      return (await _secure.read(key: _kUsername)) ?? '';
    } catch (_) {
      return '';
    }
  }

  Future<String> readRole() async {
    try {
      return (await _secure.read(key: _kRole)) ?? 'viewer';
    } catch (_) {
      return 'viewer';
    }
  }

  Future<void> writeUserMeta(String username, String role) async {
    try {
      await _secure.write(key: _kUsername, value: username);
      await _secure.write(key: _kRole, value: role);
    } catch (_) {}
  }

  Future<void> clearAuth() async {
    try {
      await _secure.delete(key: _kToken);
      await _secure.delete(key: _kUsername);
      await _secure.delete(key: _kRole);
    } catch (_) {}
    await _prefs?.remove(_kLocalScope);
  }

  String get localScope => _prefs?.getString(_kLocalScope) ?? '';
  Future<void> setLocalScope(String v) async {
    await (v.isEmpty ? _prefs?.remove(_kLocalScope) : _prefs?.setString(_kLocalScope, v));
  }

  String _scopedKey(String base, String? scope) => scope == null ? base : '${base}_$scope';

  // --- Connection ---

  String get lanUrl => _prefs?.getString(_kLanUrl) ?? '';
  String get wanUrl => _prefs?.getString(_kWanUrl) ?? '';
  String get netMode => _prefs?.getString(_kNetMode) ?? 'auto';
  String get serverId => _prefs?.getString(_kServerId) ?? '';

  Future<void> setServerId(String id) async => _prefs?.setString(_kServerId, id.trim());

  Future<void> saveConnection({
    required String lanUrl,
    required String wanUrl,
    required String mode,
    String? serverId,
  }) async {
    await _prefs?.setString(_kLanUrl, _trimBase(lanUrl));
    await _prefs?.setString(_kWanUrl, _trimBase(wanUrl));
    await _prefs?.setString(_kNetMode, mode);
    if (serverId != null) {
      await _prefs?.setString(_kServerId, serverId.trim());
    }
  }

  // --- Theme & Layout ---

  String get themeKey => _prefs?.getString(_kTheme) ?? 'rose';
  Future<void> setThemeKey(String v) async => _prefs?.setString(_kTheme, v);

  int get gridColumns => (_prefs?.getInt(_kGridCols) ?? 3).clamp(2, 4);
  Future<void> setGridColumns(int v) async =>
      _prefs?.setInt(_kGridCols, v.clamp(2, 4));

  int get stillColumns => (_prefs?.getInt(_kStillCols) ?? 2).clamp(1, 4);
  Future<void> setStillColumns(int v) async =>
      _prefs?.setInt(_kStillCols, v.clamp(1, 4));

  List<String> get cardTitleFields {
    final list = _prefs?.getStringList(_kTitleFields);
    if (list == null || list.isEmpty) return const ['number', 'title', 'actors'];
    return list;
  }

  Future<void> setCardTitleFields(List<String> v) async =>
      _prefs?.setStringList(_kTitleFields, v);

  String get cardTitleSeparator => _prefs?.getString(_kTitleSep) ?? ' · ';
  Future<void> setCardTitleSeparator(String v) async =>
      _prefs?.setString(_kTitleSep, v);

  List<String> get homeModules {
    final list = _prefs?.getStringList(_kHomeModules);
    if (list == null || list.isEmpty) {
      return const ['hero', 'continue', 'banners', 'libraries', 'recommend'];
    }
    return list;
  }

  Future<void> setHomeModules(List<String> v) async =>
      _prefs?.setStringList(_kHomeModules, v);

  // --- Playback Continuity (DESIGN_CLIENTS_PARITY §4.4: BOTH DEFAULT OFF) ---

  bool get playerPipAuto => _prefs?.getBool(_kPipAuto) ?? false;
  Future<void> setPlayerPipAuto(bool v) async => _prefs?.setBool(_kPipAuto, v);

  bool get playerBgPlay => _prefs?.getBool(_kBgPlay) ?? false;
  Future<void> setPlayerBgPlay(bool v) async => _prefs?.setBool(_kBgPlay, v);

  bool get shortsPosterBg => _prefs?.getBool(_kShortsPosterBg) ?? true;
  Future<void> setShortsPosterBg(bool v) async =>
      _prefs?.setBool(_kShortsPosterBg, v);

  List<String> get shortsLikes => _prefs?.getStringList(_kShortsLikes) ?? const [];
  List<String> readShortsLikes({String? scope}) =>
      scope != null && scope.isEmpty
          ? const []
          : (_prefs?.getStringList(_scopedKey(_kShortsLikes, scope)) ?? const []);

  Future<void> setShortsLikes(List<String> keys, {String? scope}) async {
    if (scope != null && scope.isEmpty) return;
    await _prefs?.setStringList(_scopedKey(_kShortsLikes, scope), keys);
  }

  // --- Subtitle Style (amane-hap SubStyle.ets 1:1) ---

  SubStyleConfig get subStyle => SubStyleConfig(
        sizePercent: (_prefs?.getInt(_kSubSize) ?? 100).clamp(70, 180),
        outline: (_prefs?.getInt(_kSubOutline) ?? 3).clamp(0, 6),
        pos: (_prefs?.getInt(_kSubPos) ?? 100).clamp(8, 100),
        bgMode: (_prefs?.getInt(_kSubBg) ?? 0).clamp(0, 2),
      );

  Future<void> saveSubStyle(SubStyleConfig cfg) async {
    await _prefs?.setInt(_kSubSize, cfg.sizePercent);
    await _prefs?.setInt(_kSubOutline, cfg.outline);
    await _prefs?.setInt(_kSubPos, cfg.pos);
    await _prefs?.setInt(_kSubBg, cfg.bgMode);
  }

  // --- Offline Downloads & Quota ---

  String _offlineProgressKey(String scope, String canonicalKey, String fileKey) =>
      'offline_progress_v1_${base64Url.encode(utf8.encode(jsonEncode([scope, canonicalKey, fileKey])))}';

  Map<String, double>? readOfflineProgress({required String scope, required String canonicalKey, required String fileKey}) {
    if (scope.isEmpty || canonicalKey.isEmpty) return null;
    final raw = _prefs?.getString(_offlineProgressKey(scope, canonicalKey, fileKey));
    if (raw == null) return null;
    try {
      final value = jsonDecode(raw) as Map<String, dynamic>;
      final position = ((value['positionSec'] ?? value['position']) as num).toDouble();
      final duration = ((value['durationSec'] ?? value['duration']) as num).toDouble();
      final updatedAtMs = (value['updatedAtMs'] as num?)?.toDouble() ?? 0;
      if (!position.isFinite || !duration.isFinite || position < 0 || duration <= 0) return null;
      return {'position': position, 'duration': duration, 'updatedAtMs': updatedAtMs};
    } catch (_) { return null; }
  }

  final Map<String, Future<void>> _offlineProgressWrites = {};
  Future<void> saveOfflineProgress({required String scope, required String canonicalKey, required String fileKey, required double position, required double duration}) async {
    if (scope.isEmpty || canonicalKey.isEmpty || !position.isFinite || !duration.isFinite || position < 0 || duration <= 0) return;
    final key = _offlineProgressKey(scope, canonicalKey, fileKey);
    final previous = _offlineProgressWrites[key] ?? Future<void>.value();
    final write = previous.catchError((_) {}).then((_) async {
      await _prefs?.setString(key, jsonEncode({'positionSec': position, 'durationSec': duration, 'updatedAtMs': DateTime.now().millisecondsSinceEpoch}));
    });
    _offlineProgressWrites[key] = write;
    try { await write; } finally { if (identical(_offlineProgressWrites[key], write)) _offlineProgressWrites.remove(key); }
  }

  bool get offlineWifiOnly => _prefs?.getBool(_kWifiOnly) ?? true;
  Future<void> setOfflineWifiOnly(bool v) async => _prefs?.setBool(_kWifiOnly, v);

  int get offlineMaxGb => _prefs?.getInt(_kMaxGb) ?? 8;
  Future<void> setOfflineMaxGb(int v) async => _prefs?.setInt(_kMaxGb, v);

  List<OfflineTask> readOfflineTasks({String? scope}) {
    if (scope != null && scope.isEmpty) return const [];
    final raw = _prefs?.getString(_scopedKey(_kOfflineTasks, scope));
    if (raw == null || raw.isEmpty) return const [];
    try {
      final list = jsonDecode(raw) as List;
      return list.whereType<Map<String, dynamic>>().map(OfflineTask.fromJson).toList();
    } catch (_) {
      return const [];
    }
  }

  Future<void> saveOfflineTasks(List<OfflineTask> tasks, {String? scope}) async {
    if (scope != null && scope.isEmpty) return;
    await _prefs?.setString(
      _scopedKey(_kOfflineTasks, scope),
      jsonEncode(tasks.map((t) => t.toJson()).toList()),
    );
  }

  // --- Saved Advanced Filter Snapshot ---

  Map<String, dynamic>? readLastCastFilter() {
    final raw = _prefs?.getString(_kCastCondLast);
    if (raw == null || raw.isEmpty) return null;
    try {
      final m = jsonDecode(raw);
      return m is Map<String, dynamic> ? m : null;
    } catch (_) {
      return null;
    }
  }

  Future<void> saveLastCastFilter(Map<String, dynamic> m) async {
    await _prefs?.setString(_kCastCondLast, jsonEncode(m));
  }

  static String _trimBase(String raw) {
    var s = raw.trim();
    while (s.endsWith('/')) {
      s = s.substring(0, s.length - 1);
    }
    if (s.isNotEmpty && !s.startsWith('http://') && !s.startsWith('https://')) {
      s = 'http://$s';
    }
    return s;
  }
}
