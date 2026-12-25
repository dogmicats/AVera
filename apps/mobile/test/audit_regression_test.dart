import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:avera/core/api_client.dart';
import 'package:avera/core/models.dart';

void main() {
  test('auto mode fails over from unreachable LAN to configured WAN in one shot', () async {
    final seenHosts = <String>[];
    final mock = MockClient((req) async {
      seenHosts.add(req.url.host);
      if (req.url.host == '192.168.1.99') {
        throw const SocketException('Network is unreachable');
      }
      return http.Response('{"ok": true}', 200, headers: {'content-type': 'application/json'});
    });

    final api = AveraApiClient(httpClient: mock)
      ..mode = 'auto'
      ..lanUrl = 'http://192.168.1.99:8780'
      ..wanUrl = 'https://avera.example.com'
      ..activeBase = 'http://192.168.1.99:8780'
      ..onWan = false;

    final res = await api.getJson('/api/v1/health');
    expect(res['ok'], isTrue);
    expect(api.onWan, isTrue);
    expect(api.activeBase, 'https://avera.example.com');
    expect(seenHosts, ['192.168.1.99', 'avera.example.com']);
  });

  test('HTML 200 proxy error page throws ApiException instead of silent empty map', () async {
    final mock = MockClient((req) async {
      return http.Response('<!DOCTYPE html><html><body>502 Bad Gateway</body></html>', 200);
    });
    final api = AveraApiClient(httpClient: mock)
      ..activeBase = 'http://127.0.0.1:8780';

    expect(() => api.getJson('/api/v1/libraries'), throwsA(isA<ApiException>()));
  });

  test('MediaItem.bestPoster prefers multi-tier WebP thumbnails over raw poster', () {
    final item = MediaItem.fromJson({
      'id': 1,
      'canonical_key': 'ABC-123',
      'number': 'ABC-123',
      'title': 'Sample',
      'poster': '/raw/poster.jpg',
      'urls': {'thumb_md': '/api/v1/media/thumb/1?tier=thumb_md&v=1', 'thumb_sm': '/sm.webp'},
    });
    expect(item.bestPoster, '/api/v1/media/thumb/1?tier=thumb_md&v=1');
  });

  test('CapabilitiesInfo.fromJson tolerates malformed nested payloads safely', () {
    final cap = CapabilitiesInfo.fromJson({
      'version': '0.3.5',
      'features': 'unexpected-string',
      'plugins': ['not-a-map'],
    });
    expect(cap.version, '0.3.5');
    expect(cap.pluginActions, isEmpty);
  });
}
