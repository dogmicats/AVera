import 'dart:async';
import 'dart:convert';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:avera/core/api_client.dart';
import 'package:avera/core/story_export.dart';

class _FakeHttpClient extends http.BaseClient {
  _FakeHttpClient(this._handler);

  final Future<http.StreamedResponse> Function(http.BaseRequest request)
      _handler;
  final List<http.BaseRequest> requests = <http.BaseRequest>[];

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) {
    requests.add(request);
    return _handler(request);
  }
}

Uint8List _validHtmlBytes({
  String headPrefix = '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
  String body =
      '<main><h1>章节标题</h1><img src="data:image/jpeg;base64,/9j/4AAQSkZJRgABAQ==" alt="配图"></main>',
}) {
  final html =
      '$headPrefix$kStoryExportImagesMeta</head><body>$body</body></html>';
  return Uint8List.fromList(utf8.encode(html));
}

http.StreamedResponse _streamResp(
  int statusCode,
  List<int> bytes, {
  Map<String, String> headers = const {'content-type': 'text/html; charset=utf-8'},
  int? contentLength,
}) {
  return http.StreamedResponse(
    Stream<List<int>>.fromIterable(<List<int>>[bytes]),
    statusCode,
    contentLength: contentLength ?? bytes.length,
    headers: headers,
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('StoryExportRequest query binding', () {
    test('binds current draft revision, voice_revision, and plot_only=0/1', () {
      const currentReq = StoryExportRequest(
        itemId: 42,
        style: 'ultimate',
        plotOnly: false,
        previous: false,
        revision: 'rev-current',
        voiceRevision: 'vr-5',
      );
      expect(currentReq.path, '/api/user/story/42/export');
      expect(currentReq.toQueryParameters(), {
        'format': 'html',
        'illustrated': '1',
        'style': 'ultimate',
        'plot_only': '0',
        'previous': '0',
        'revision': 'rev-current',
        'voice_revision': 'vr-5',
      });

      const plotReq = StoryExportRequest(
        itemId: 42,
        style: 'light_novel',
        plotOnly: true,
        previous: false,
        revision: 'rev-plot',
      );
      expect(plotReq.toQueryParameters()['plot_only'], '1');
      expect(plotReq.toQueryParameters().containsKey('voice_revision'), isFalse);
    });

    test('omits voice_revision when exporting previous draft', () {
      const prevReq = StoryExportRequest(
        itemId: 99,
        style: 'ultimate',
        plotOnly: false,
        previous: true,
        revision: 'rev-prev',
        voiceRevision: 'stale-voice-rev',
      );
      final query = prevReq.toQueryParameters();
      expect(query['previous'], '1');
      expect(query['revision'], 'rev-prev');
      expect(query.containsKey('voice_revision'), isFalse);
    });
  });

  group('validateIllustratedStoryHtml', () {
    test('accepts valid UTF-8 HTML with meta within first 250 bytes and jpeg data URI', () {
      final bytes = _validHtmlBytes();
      final validated = validateIllustratedStoryHtml(
        bytes,
        contentType: 'text/html; charset=utf-8',
      );
      expect(validated, equals(bytes));
    });

    test('handles multibyte UTF-8 character straddling byte 250 boundary', () {
      const prefix = '<!doctype html><head><meta charset="utf-8">';
      final metaEnd = utf8.encode(prefix).length +
          utf8.encode(kStoryExportImagesMeta).length;
      final padCount = (249 - metaEnd) ~/ 3;
      final chinesePad = '中' * (padCount + 4);
      final html =
          '$prefix$kStoryExportImagesMeta<title>$chinesePad</title></head><body><img src="data:image/jpeg;base64,/9j/4AAQ"></body></html>';
      final bytes = Uint8List.fromList(utf8.encode(html));
      expect(validateIllustratedStoryHtml(bytes), equals(bytes));
    });

    test('rejects HTML whose embedded meta appears after first 250 bytes', () {
      final longPadding = 'a' * 220;
      final bytes = _validHtmlBytes(
        headPrefix: '<!doctype html><head><!--$longPadding-->',
      );
      expect(
        () => validateIllustratedStoryHtml(bytes),
        throwsA(
          isA<StoryExportException>().having(
            (e) => e.kind,
            'kind',
            StoryExportErrorKind.unsupportedServer,
          ),
        ),
      );
    });

    test('rejects HTML without embedded JPEG image in body', () {
      final noImageBytes = _validHtmlBytes(body: '<p>纯文字无图</p>');
      expect(
        () => validateIllustratedStoryHtml(noImageBytes),
        throwsA(
          isA<StoryExportException>().having(
            (e) => e.kind,
            'kind',
            StoryExportErrorKind.noEmbeddedImages,
          ),
        ),
      );

      final fakeHeadOnly = Uint8List.fromList(
        utf8.encode(
          '<!doctype html><head>$kStoryExportImagesMeta'
          '<!-- src="data:image/jpeg;base64,/9j/fake" --></head>'
          '<body><p>正文没有图</p></body></html>',
        ),
      );
      expect(
        () => validateIllustratedStoryHtml(fakeHeadOnly),
        throwsA(
          isA<StoryExportException>().having(
            (e) => e.kind,
            'kind',
            StoryExportErrorKind.noEmbeddedImages,
          ),
        ),
      );
    });

    test('rejects malformed UTF-8 and payloads over 12 MiB', () {
      final invalidUtf8 = Uint8List.fromList(<int>[0xC3, 0x28]);
      expect(
        () => validateIllustratedStoryHtml(invalidUtf8),
        throwsA(
          isA<StoryExportException>().having(
            (e) => e.kind,
            'kind',
            StoryExportErrorKind.invalidContent,
          ),
        ),
      );

      final oversized = Uint8List(kStoryExportMaxBytes + 1);
      expect(
        () => validateIllustratedStoryHtml(oversized),
        throwsA(
          isA<StoryExportException>().having(
            (e) => e.kind,
            'kind',
            StoryExportErrorKind.tooLarge,
          ),
        ),
      );
    });
  });

  group('AveraApiClient.exportUserStoryHtml', () {
    test('sends GET with bearer auth only and validates response', () async {
      final htmlBytes = _validHtmlBytes();
      final fakeClient = _FakeHttpClient((req) async {
        expect(req.method, 'GET');
        expect(req.followRedirects, isFalse);
        expect(req.url.path, '/api/user/story/7/export');
        expect(req.url.queryParameters, {
          'format': 'html',
          'illustrated': '1',
          'style': 'ultimate',
          'plot_only': '0',
          'previous': '0',
          'revision': 'r1',
          'voice_revision': 'v2',
        });
        expect(req.url.queryParameters.containsKey('token'), isFalse);
        expect(req.headers['Authorization'], 'Bearer secret-token');
        return _streamResp(200, htmlBytes);
      });

      final api = AveraApiClient(httpClient: fakeClient)
        ..activeBase = 'https://avera.local'
        ..token = 'secret-token';

      final result = await api.exportUserStoryHtml(
        const StoryExportRequest(
          itemId: 7,
          style: 'ultimate',
          plotOnly: false,
          previous: false,
          revision: 'r1',
          voiceRevision: 'v2',
        ),
      );
      expect(result, equals(htmlBytes));
      expect(fakeClient.requests.length, 1);
    });

    test('maps 404, 409, and 422 without falling back to unillustrated export', () async {
      Future<StoryExportErrorKind> runStatus(int status) async {
        final fakeClient = _FakeHttpClient(
          (_) async => _streamResp(
            status,
            utf8.encode('{"detail":"error"}'),
            headers: const {'content-type': 'application/json'},
          ),
        );
        final api = AveraApiClient(httpClient: fakeClient)
          ..activeBase = 'https://avera.local'
          ..token = 'tok';
        try {
          await api.exportUserStoryHtml(
            const StoryExportRequest(
              itemId: 7,
              style: 'ultimate',
              plotOnly: false,
              previous: false,
              revision: 'r1',
            ),
          );
          fail('Expected StoryExportException for HTTP $status');
        } on StoryExportException catch (e) {
          expect(fakeClient.requests.length, 1);
          return e.kind;
        }
      }

      expect(await runStatus(404), StoryExportErrorKind.unsupportedServer);
      expect(await runStatus(409), StoryExportErrorKind.draftChanged);
      expect(await runStatus(422), StoryExportErrorKind.noEmbeddedImages);
    });

    test('aborts streamed response exceeding 12 MiB', () async {
      final chunk = Uint8List(2 * 1024 * 1024);
      final fakeClient = _FakeHttpClient((_) async {
        return http.StreamedResponse(
          Stream<List<int>>.fromIterable(
            List<List<int>>.filled(7, chunk),
          ),
          200,
          headers: const {'content-type': 'text/html; charset=utf-8'},
        );
      });
      final api = AveraApiClient(httpClient: fakeClient)
        ..activeBase = 'https://avera.local'
        ..token = 'tok';

      await expectLater(
        () => api.exportUserStoryHtml(
          const StoryExportRequest(
            itemId: 7,
            style: 'ultimate',
            plotOnly: false,
            previous: false,
            revision: 'r1',
          ),
        ),
        throwsA(
          isA<StoryExportException>().having(
            (e) => e.kind,
            'kind',
            StoryExportErrorKind.tooLarge,
          ),
        ),
      );
    });
  });

  group('File name sanitization and export orchestration', () {
    const channel = MethodChannel(kStoryExportChannelName);

    tearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, null);
    });

    test('sanitizes unsafe paths, control chars, and long names', () {
      expect(
        sanitizeStoryExportFileName('../../etc/passwd'),
        'passwd.html',
      );
      expect(
        sanitizeStoryExportFileName('..\\.hidden:file*name?.html', itemId: 12),
        'hidden file name.html',
      );
      expect(
        sanitizeStoryExportFileName('   ...   ', itemId: 12),
        'avera-story-12.html',
      );
      final longChinese = buildSafeStoryExportFileName(
        title: '雾夜长篇故事' * 20,
        itemId: 8,
        styleLabel: '交织叙事',
        previous: true,
      );
      expect(longChinese.endsWith('.html'), isTrue);
      expect(longChinese.contains('/'), isFalse);
      expect(longChinese.contains('\\'), isFalse);
      expect(longChinese.runes.length <= 69, isTrue);
    });

    test('does not invoke native saver when reading state becomes stale', () async {
      var saverCalls = 0;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (call) async {
        saverCalls++;
        return 'saved';
      });

      var current = true;
      final outcome = await exportIllustratedStoryHtml(
        request: const StoryExportRequest(
          itemId: 7,
          style: 'ultimate',
          plotOnly: false,
          previous: false,
          revision: 'r1',
        ),
        fileName: '测试故事',
        fetchHtml: (_) async {
          current = false;
          return _validHtmlBytes();
        },
        isStillCurrent: () => current,
        saver: const StoryExportSaver(channel: channel),
      );

      expect(outcome, StoryExportOutcome.stale);
      expect(saverCalls, 0);
    });

    test('distinguishes system cancel from saved via dedicated method channel', () async {
      final captured = <MethodCall>[];
      var nextResult = 'cancelled';
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (call) async {
        captured.add(call);
        return nextResult;
      });

      final htmlBytes = _validHtmlBytes();
      final cancelledOutcome = await exportIllustratedStoryHtml(
        request: const StoryExportRequest(
          itemId: 7,
          style: 'ultimate',
          plotOnly: false,
          previous: false,
          revision: 'r1',
        ),
        fileName: '../故事/第一章',
        fetchHtml: (_) async => htmlBytes,
        isStillCurrent: () => true,
        saver: const StoryExportSaver(channel: channel),
      );
      expect(cancelledOutcome, StoryExportOutcome.cancelled);

      nextResult = 'saved';
      final savedOutcome = await exportIllustratedStoryHtml(
        request: const StoryExportRequest(
          itemId: 7,
          style: 'ultimate',
          plotOnly: false,
          previous: false,
          revision: 'r1',
        ),
        fileName: '../故事/第一章',
        fetchHtml: (_) async => htmlBytes,
        isStillCurrent: () => true,
        saver: const StoryExportSaver(channel: channel),
      );
      expect(savedOutcome, StoryExportOutcome.saved);
      expect(captured.length, 2);
      expect(captured.last.method, 'saveHtmlFile');
      final args = Map<Object?, Object?>.from(captured.last.arguments as Map);
      expect(args['fileName'], '第一章.html');
      expect(args['bytes'], equals(htmlBytes));
    });
  });
}
