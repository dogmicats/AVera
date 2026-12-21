import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/phone_update.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _bridge = MethodChannel('io.github.dogmicats.avera/phone_update');
const _endpoint = '/api/v1/update/client/android';
const _package = 'io.github.dogmicats.avera';

class _LocalIO extends HttpOverrides {}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  HttpOverrides? prior;
  late HttpServer server;
  late Directory scratch;
  late File slot;
  late AveraApiClient api;
  late PhoneUpdateController controller;
  late Map<String, dynamic> data;
  late List<String> reads;
  late List<String> calls;
  late String mode;
  late Completer<void> waitForSignal;
  late Completer<void> observed;
  late int active;

  setUp(() async {
    prior = HttpOverrides.current;
    HttpOverrides.global = _LocalIO();
    scratch = await Directory.systemTemp.createTemp('client-release-');
    slot = File('${scratch.path}/temp.apk');
    mode = '';
    reads = [];
    calls = [];
    active = 0;
    waitForSignal = Completer<void>();
    observed = Completer<void>();
    data = {
      'status': 'available',
      'release': {
        'code': 8,
        'version': '1.0.1',
        'notes': '本次更新' * 200,
        'size': 8,
        'sha256': 'a' * 64,
        'package': _package,
        'signer': 'd' * 64,
        'expires': DateTime.now().millisecondsSinceEpoch ~/ 1000 + 1000,
        'min_sdk': 24,
        'abis': ['x86_64'],
      },
    };
    messenger.setMockMethodCallHandler(_bridge, (call) async {
      calls.add(call.method);
      switch (call.method) {
        case 'installed':
          return {
            'code': 7,
            'version': '1.0.0',
            'signer': 'd' * 64,
            'package': _package,
            'sdk': 34,
            'abis': ['x86_64'],
          };
        case 'prepare':
          return {'id': 'owned', 'path': slot.path};
        case 'verify':
          expect(await slot.length(), 8);
          if (mode == 'bad-package') throw PlatformException(code: 'invalid');
          break;
        case 'choose':
          if (mode == 'save-as-switch') {
            observed.complete();
            await waitForSignal.future;
          }
          if (mode == 'denied') throw PlatformException(code: 'picker');
          return mode != 'cancel';
        case 'publish':
          expect(call.arguments['id'], 'owned');
          break;
        case 'discard':
          if (slot.existsSync()) slot.deleteSync();
          break;
        default:
          fail('unexpected platform operation');
      }
      return null;
    });
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((req) async {
      active++;
      try {
        expect(req.method, 'GET');
        expect(req.headers.value('Authorization'), 'Bearer session-one');
        expect(req.uri.query, isEmpty);
        reads.add(req.uri.path);
        if (mode == 'redirect') {
          await req.response.redirect(Uri.parse('/not-the-endpoint'));
          return;
        }
        if (req.uri.path == _endpoint) {
          if (mode == 'slow') {
            observed.complete();
            await waitForSignal.future;
          }
          if (mode == 'expired') req.response.statusCode = 401;
          req.response.headers.contentType = ContentType.json;
          req.response.write(jsonEncode(data));
        } else {
          expect(req.uri.path, '$_endpoint/${'a' * 64}');
          req.response.headers.contentType = ContentType(
            'application',
            'vnd.android.package-archive',
          );
          req.response.contentLength = mode == 'wrong-size' ? 4 : 8;
          req.response.write('abcd');
          if (mode == 'partial') {
            await req.response.flush();
            observed.complete();
            await waitForSignal.future;
          }
          if (mode != 'wrong-size') req.response.write('efgh');
        }
        await req.response.close();
      } on SocketException {
        expect(['slow', 'partial'], contains(mode));
      } finally {
        active--;
      }
    });
    api = AveraApiClient()
      ..activeBase = 'http://127.0.0.1:${server.port}'
      ..token = 'session-one';
    controller = PhoneUpdateController(platform: TargetPlatform.android);
    controller.bind(api);
    await Future<void>.delayed(Duration.zero);
    expect(controller.localLabel, contains('1.0.0'));
    expect(controller.canCheck, isTrue);
    expect(reads, isEmpty);
  });

  tearDown(() async {
    controller.dispose();
    if (!waitForSignal.isCompleted) waitForSignal.complete();
    await server.close(force: true);
    for (var i = 0; active > 0 && i < 30; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    expect(active, 0);
    messenger.setMockMethodCallHandler(_bridge, null);
    HttpOverrides.global = prior;
    await scratch.delete(recursive: true);
  });

  test('legacy version is never a candidate', () async {
    data = {
      'client': {'version': '99.0.0'},
    };
    await controller.check();
    expect(controller.canSave, isFalse);
    expect(controller.localLabel, contains('1.0.0'));
    data = {'status': 'unpublished'};
    await controller.check();
    expect(controller.message, contains('还没有提供'));
    expect(controller.targetLabel, isEmpty);
  });

  for (final state in [
    'save',
    'cancel',
    'denied',
    'bad-package',
    'wrong-size',
  ]) {
    test('separate installer outcome $state', () async {
      mode = state;
      await controller.check();
      expect(controller.canSave, isTrue);
      expect(controller.notes.length, 800);
      await Future.wait([controller.save(), controller.save()]);
      expect(reads.length, 2);
      expect(
        calls.where((v) => v == 'publish').length,
        state == 'save' ? 1 : 0,
      );
      expect(calls.last, 'discard');
      expect(slot.existsSync(), isFalse);
      expect(controller.localLabel, contains('1.0.0'));
      expect(
        controller.message,
        contains(
          {
            'save': '确认安装',
            'cancel': '已取消保存',
            'denied': '文件选择器',
            'bad-package': '校验未通过',
            'wrong-size': '校验未通过',
          }[state]!,
        ),
      );
    });
  }

  test(
    'a different server cannot inherit a delayed response or an open picker',
    () async {
      mode = 'slow';
      final call = controller.check();
      await observed.future;
      api.activeBase = 'http://localhost:${server.port}';
      controller.bind(api);
      waitForSignal.complete();
      await call;
      expect(controller.canSave, isFalse);
      expect(controller.targetLabel, isEmpty);
      expect(reads, [_endpoint]);
    },
  );

  test('changing account during destination choice never publishes', () async {
    mode = 'save-as-switch';
    await controller.check();
    final call = controller.save();
    await observed.future;
    api.token = 'session-two';
    controller.bind(api);
    waitForSignal.complete();
    await call;
    expect(calls, isNot(contains('publish')));
    expect(controller.targetLabel, isEmpty);
    expect(slot.existsSync(), isFalse);
  });

  test('stop during transfer discards the partial package', () async {
    mode = 'partial';
    await controller.check();
    final call = controller.save();
    await observed.future;
    expect(controller.canCancel, isTrue);
    controller.cancel();
    waitForSignal.complete();
    await call;
    expect(calls, isNot(contains('publish')));
    expect(slot.existsSync(), isFalse);
    expect(controller.message, contains('取消下载'));
    expect(controller.busy, isFalse);
  });

  for (final state in ['redirect', 'expired']) {
    test('no follow or retry $state', () async {
      mode = state;
      await controller.check();
      expect(reads, [_endpoint]);
      expect(controller.canSave, isFalse);
      expect(controller.busy, isFalse);
    });
  }

  test('no download offered for unverified or incompatible releases', () async {
    final fields = data['release'] as Map;
    for (final e in <String, dynamic>{
      'code': 7,
      'signer': 'e' * 64,
      'package': 'other.app',
      'abis': ['arm64-v8a'],
      'min_sdk': 99,
      'expires': 2,
      'size': 1024 * 1024 * 700,
      'sha256': 'bad',
      'version': '../name',
    }.entries) {
      final old = fields[e.key];
      fields[e.key] = e.value;
      await controller.check();
      expect(controller.canSave, isFalse, reason: e.key);
      fields[e.key] = old;
    }
    expect(calls, ['installed']);
  });

  test(
    'iOS shows installed app info without Android or server requests',
    () async {
      final ios = PhoneUpdateController(platform: TargetPlatform.iOS);
      ios.bind(api);
      await Future<void>.delayed(Duration.zero);
      await ios.check();
      expect(reads, isEmpty);
      expect(ios.localLabel, contains('1.0.0'));
      expect(ios.message, contains('签名'));
      expect(ios.canCheck, isFalse);
      ios.dispose();
    },
  );
}
