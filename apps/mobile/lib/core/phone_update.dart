import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'api_client.dart';

const _package = 'io.github.dogmicats.avera';
const _endpoint = '/api/v1/update/client/android';
const _limit = 512 * 1024 * 1024;
final _hex = RegExp(r'^[0-9a-f]{64}$');
final _version = RegExp(r'^[0-9][A-Za-z0-9.+_-]{0,79}$');

class _Stop implements Exception {
  const _Stop(this.hint);
  final String hint;
}

/// Only a user action can check or retrieve an update. No external URLs or
/// command routes are accepted from the connected server.
class PhoneUpdateController extends ChangeNotifier {
  PhoneUpdateController({MethodChannel? channel, TargetPlatform? platform})
    : _bridge =
          channel ??
          const MethodChannel('io.github.dogmicats.avera/phone_update'),
      _platform = platform ?? defaultTargetPlatform;

  final MethodChannel _bridge;
  final TargetPlatform _platform;
  AveraApiClient? _api;
  String _session = '';
  String _base = '';
  int _epoch = 0;
  bool _closed = false;
  HttpClient? _http;
  String? _slot;
  Map<String, dynamic>? _local;
  Map<String, dynamic>? _offer;

  String localLabel = '';
  String message = '';
  int total = 0;
  int received = 0;
  bool busy = false;
  bool get visible =>
      _platform == TargetPlatform.android || _platform == TargetPlatform.iOS;
  String get targetLabel =>
      _offer == null ? '' : '可更新至 ${_offer!['version']}（${_offer!['code']}）';
  String get notes => _offer?['notes'] as String? ?? '';
  bool get _sameSession =>
      !_closed && _api?.sessionKey == _session && _api?.activeBase == _base;
  bool get canCheck =>
      _sameSession &&
      !busy &&
      _platform == TargetPlatform.android &&
      _api!.hasAuth &&
      _base.isNotEmpty;
  bool get canSave => canCheck && _offer != null;
  bool get canCancel => busy && _http != null;

  void bind(AveraApiClient api) {
    if (_closed || !visible) return;
    if (identical(api, _api) && _sameSession) return;
    _invalidate();
    _api = api;
    _session = api.sessionKey;
    _base = api.activeBase;
    _local = null;
    _offer = null;
    message = '';
    localLabel = '正在读取本机版本…';
    busy = true;
    unawaited(_readLocal(_epoch));
  }

  Future<void> _readLocal(int epoch) async {
    try {
      final v = await _bridge.invokeMapMethod<String, dynamic>('installed');
      if (!_valid(epoch)) return;
      if (v == null || v['version'] is! String || v['code'] == null) {
        throw const FormatException();
      }
      localLabel = '当前 ${v['version']}（${v['code']}）';
      if (_platform == TargetPlatform.iOS) {
        message = '请使用原来的签名和安装方式更新，保留现有应用和数据。';
      } else if (v['package'] != _package ||
          v['code'] is! int ||
          v['sdk'] is! int ||
          v['abis'] is! List ||
          v['signer'] is! String ||
          !_hex.hasMatch(v['signer'])) {
        message = '无法核对当前安装来源。请使用原来的安装方式更新。';
      } else {
        _local = v;
        if (!_api!.hasAuth || _base.isEmpty) message = '连接服务器并登录后可以检查手机更新。';
      }
    } on Object {
      if (_valid(epoch)) {
        localLabel = '暂时读不到本机版本';
        message = '请重试或使用原来的安装方式。';
      }
    } finally {
      _finish(epoch);
    }
  }

  bool _valid(int epoch) => _sameSession && epoch == _epoch;

  void _ensure(int epoch) {
    if (!_valid(epoch)) throw const _Stop('连接已变化，请重新检查。');
  }

  void _invalidate() {
    _epoch++;
    _http?.close(force: true);
    _http = null;
    final slot = _slot;
    if (slot != null) unawaited(_discard(slot));
    _slot = null;
    busy = false;
    received = total = 0;
  }

  Future<void> _discard(String slot) async {
    try {
      await _bridge.invokeMethod<void>('discard', {'id': slot});
    } on PlatformException {
      // Android also evicts this single scratch file on the next open.
      if (!_closed) debugPrint('手机更新暂存将在再次打开时清理');
    } on MissingPluginException {
      if (!_closed) debugPrint('系统更新组件已关闭');
    }
  }

  void _finish(int epoch) {
    if (epoch != _epoch || _closed) return;
    _invalidate();
    if (!_sameSession) {
      _offer = null;
      message = '连接已变化，请重新检查。';
    }
    notifyListeners();
  }

  void cancel() {
    if (!canCancel) return;
    final wasDownload = _offer != null;
    _invalidate();
    message = wasDownload ? '已取消下载，手机应用保持原版本。' : '已取消检查。';
    notifyListeners();
  }

  @override
  void dispose() {
    _closed = true;
    _invalidate();
    super.dispose();
  }

  Uri _url(String path) {
    final base = Uri.parse(_base);
    if (!const {'http', 'https'}.contains(base.scheme) ||
        base.host.isEmpty ||
        base.userInfo.isNotEmpty ||
        base.hasQuery ||
        base.hasFragment) {
      throw const _Stop('当前连接地址无法用于更新，请先检查连接。');
    }
    return base.replace(
      path: base.path.replaceFirst(RegExp(r'/+$'), '') + path,
    );
  }

  Future<HttpClientResponse> _open(int epoch, String path) async {
    _ensure(epoch);
    final client = _http = HttpClient()
      ..connectionTimeout = const Duration(seconds: 12)
      ..autoUncompress = false;
    final request = await client.getUrl(_url(path));
    _ensure(epoch);
    request.followRedirects = false;
    request.headers.set(HttpHeaders.acceptEncodingHeader, 'identity');
    request.headers.set(
      HttpHeaders.authorizationHeader,
      'Bearer ${_api!.token}',
    );
    final response = await request.close().timeout(const Duration(seconds: 25));
    _ensure(epoch);
    switch (response.statusCode) {
      case 200:
        return response;
      case 401:
      case 403:
        throw const _Stop('登录已失效，请重新登录后检查手机更新。');
      case 404:
        throw const _Stop('当前服务器没有提供手机安装包。可沿用原来的安装方式。');
      case 409:
        throw const _Stop('安装包有变化，请重新检查。');
      default:
        throw const _Stop('暂时无法核实安装包，请稍后再检查。');
    }
  }

  String _hint(Object failure) {
    if (failure is _Stop) return failure.hint;
    if (failure is PlatformException && failure.code == 'copy') {
      return '无法核实保存的副本，请勿安装。请检查剩余空间，换个本机文件夹重试。';
    }
    if (failure is SocketException ||
        failure is TimeoutException ||
        failure is HttpException) {
      return '连接中断，手机应用保持原版本。请检查网络后重试。';
    }
    if (failure is FileSystemException ||
        failure is PlatformException && failure.code == 'storage') {
      return '未能保存安装包，请检查手机剩余空间和保存位置。';
    }
    if (failure is PlatformException && failure.code == 'picker') {
      return '无法打开系统文件选择器。请检查文件应用，或使用原来的安装方式。';
    }
    if (failure is PlatformException && failure.code == 'busy') {
      return '另一次保存还在处理，请先完成或取消。';
    }
    return '安装包与本机不匹配或校验未通过，未保存。请重新检查更新。';
  }

  Future<void> check() async {
    if (!canCheck) return;
    final epoch = ++_epoch;
    busy = true;
    _offer = null;
    message = '正在向当前服务器检查手机应用更新…';
    if (_local == null) {
      notifyListeners();
      await _readLocal(epoch);
      return;
    }
    try {
      final future = _open(epoch, _endpoint);
      notifyListeners();
      final response = await future;
      if (response.headers.contentType?.mimeType != 'application/json' ||
          response.contentLength > 16384) {
        throw const FormatException();
      }
      final bytes = <int>[];
      await for (final chunk in response.timeout(const Duration(seconds: 12))) {
        _ensure(epoch);
        if (chunk.length + bytes.length > 16384) throw const FormatException();
        bytes.addAll(chunk);
      }
      _ensure(epoch);
      final body = jsonDecode(utf8.decode(bytes));
      if (body is! Map<String, dynamic>) throw const FormatException();
      _inspect(body);
    } on Object catch (e) {
      if (_valid(epoch)) message = _hint(e);
    } finally {
      _finish(epoch);
    }
  }

  void _inspect(Map<String, dynamic> body) {
    if (body['status'] == 'unpublished') {
      message = '当前服务器还没有提供手机安装包。可沿用原来的安装方式。';
      return;
    }
    if (body['status'] == 'incompatible') {
      message = '现有安装包与这台服务器不兼容。请保留当前应用。';
      return;
    }
    final item = body['release'];
    if (body['status'] != 'available' ||
        item is! Map<String, dynamic> ||
        item['package'] != _package ||
        item['code'] is! int ||
        item['code'] < 1 ||
        item['code'] > 2100000000 ||
        item['min_sdk'] is! int ||
        item['min_sdk'] < 1 ||
        item['size'] is! int ||
        item['size'] < 1 ||
        item['size'] > _limit ||
        item['version'] is! String ||
        !_version.hasMatch(item['version']) ||
        item['notes'] is! String ||
        item['notes'].length > 3200 ||
        item['sha256'] is! String ||
        !_hex.hasMatch(item['sha256']) ||
        item['signer'] != _local!['signer'] ||
        item['expires'] is! int ||
        item['abis'] is! List ||
        item['abis'].isEmpty) {
      throw const FormatException();
    }
    if (_expired(item)) throw const _Stop('安装包已过期，请稍后再检查。');
    if (item['code'] <= _local!['code']) {
      message = '这里没有比本机更新的安装包。';
      return;
    }
    final abis = _local!['abis'] as List;
    if (item['min_sdk'] > _local!['sdk'] ||
        !(item['abis'] as List).any(abis.contains)) {
      message = '这个版本与当前手机不兼容，请保留当前应用。';
      return;
    }
    _offer = item;
    message = '本次需下载 ${(item['size'] / 1048576).toStringAsFixed(1)} MB。';
  }

  bool _expired(Map<String, dynamic> item) =>
      item['expires'] <= DateTime.now().millisecondsSinceEpoch ~/ 1000;

  Future<void> save() async {
    final item = _offer;
    if (item == null || !canSave) return;
    final epoch = ++_epoch;
    String? slot;
    busy = true;
    message = '正在准备下载…';
    notifyListeners();
    try {
      if (_expired(item)) throw const _Stop('安装包已过期，请重新检查。');
      final prepared = await _bridge.invokeMapMethod<String, dynamic>(
        'prepare',
        {
          for (final k in [
            'size',
            'sha256',
            'version',
            'code',
            'signer',
            'expires',
          ])
            k: item[k],
        },
      );
      if (prepared == null) throw const FormatException();
      slot = prepared['id'] as String;
      _ensure(epoch);
      _slot = slot;
      final pending = _open(epoch, '$_endpoint/${item['sha256']}');
      message = '正在下载手机安装包…';
      notifyListeners();
      final response = await pending;
      _ensure(epoch);
      if (response.headers.contentType?.mimeType !=
              'application/vnd.android.package-archive' ||
          response.contentLength != item['size'])
        throw const FormatException();
      total = item['size'];
      final file = await File(prepared['path'] as String)
          .open(mode: FileMode.writeOnly);
      try {
        final timer = Stopwatch()..start();
        await for (final chunk in response.timeout(
          const Duration(seconds: 25),
        )) {
          _ensure(epoch);
          if (received + chunk.length > total) throw const FormatException();
          await file.writeFrom(chunk);
          _ensure(epoch);
          received += chunk.length;
          if (timer.elapsedMilliseconds >= 160) {
            timer.reset();
            notifyListeners();
          }
        }
        _ensure(epoch);
        if (received != total) throw const FormatException();
        await file.flush();
      } finally {
        await file.close();
      }
      _ensure(epoch);
      _http?.close(force: true);
      _http = null;
      total = received = 0;
      message = '正在核对安装包和本机签名…';
      notifyListeners();
      final args = {'id': slot};
      await _bridge.invokeMethod<void>('verify', args);
      _ensure(epoch);
      message = '请在系统中选择保存位置，返回即可取消。';
      notifyListeners();
      final chosen = await _bridge.invokeMethod<bool>('choose', args);
      _ensure(epoch);
      if (chosen != true) {
        message = '已取消保存，手机应用保持原版本。';
        return;
      }
      message = '正在保存已验证的安装包…';
      notifyListeners();
      await _bridge.invokeMethod<void>('publish', args);
      _ensure(epoch);
      _offer = null;
      message = '安装包已保存。等播放结束后，在系统「文件」中打开它并确认安装。若系统拦截，请先核实来源。';
    } on Object catch (e) {
      if (_valid(epoch)) {
        message = _hint(e);
        if (e is! SocketException &&
            e is! TimeoutException &&
            e is! HttpException) {
          _offer = null;
        }
      }
    } finally {
      if (slot != null) {
        await _discard(slot);
        if (_slot == slot) _slot = null;
      }
      _finish(epoch);
    }
  }
}
