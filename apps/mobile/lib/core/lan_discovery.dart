import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;
import 'package:http/http.dart' as http;

/// Emby-grade zero-config LAN server discovery (1:1 protocol with `server/network/discovery.py`).
///
/// Channels:
/// 1. UDP 8781 Broadcast & Directed-Subnet Broadcast (`AVERA_DISCOVER_V1` JSON probe)
/// 2. Zero-login HTTP `/api/v1/discover` fallback (checks saved URL, loopback, and optional /24 scan)
/// 3. Permanent `server_id` matching for automatic LAN IP-change self-healing
class DiscoveredServer {
  const DiscoveredServer({
    required this.serverId,
    required this.serverName,
    required this.baseUrl,
    required this.host,
    required this.port,
    required this.version,
    this.sandboxMode = false,
    this.setupRequired = false,
    this.wanUrl = '',
    this.latencyMs = 0,
    this.via = 'udp',
  });

  final String serverId;
  final String serverName;
  final String baseUrl;
  final String host;
  final int port;
  final String version;
  final bool sandboxMode;
  final bool setupRequired;
  final String wanUrl;
  final double latencyMs;
  final String via; // udp | http

  static DiscoveredServer? fromPayload(
    Map<String, dynamic> obj, {
    required String senderIp,
    required double latencyMs,
    required String via,
  }) {
    if ('${obj['service'] ?? ''}' != 'AVera') return null;
    final port = (obj['port'] as num?)?.toInt() ?? 8780;
    final adv = '${obj['advertise_url'] ?? ''}'.trim().replaceAll(RegExp(r'/+$'), '');
    final baseUrl = adv.isNotEmpty ? adv : 'http://$senderIp:$port';
    final uri = Uri.tryParse(baseUrl);
    return DiscoveredServer(
      serverId: '${obj['server_id'] ?? '$senderIp:$port'}',
      serverName: '${obj['server_name'] ?? 'AVera Server'}',
      baseUrl: baseUrl,
      host: uri?.host.isNotEmpty == true ? uri!.host : senderIp,
      port: uri?.hasPort == true ? uri!.port : port,
      version: '${obj['version'] ?? ''}',
      sandboxMode: obj['sandbox_mode'] == true,
      setupRequired: obj['setup_required'] == true,
      wanUrl: '${obj['wan_url'] ?? ''}'.trim().replaceAll(RegExp(r'/+$'), ''),
      latencyMs: latencyMs,
      via: via,
    );
  }
}

class LanDiscoveryScanner {
  static const int udpPort = 8781;
  static const String magic = 'AVERA_DISCOVER_V1';

  // Automatic discovery may suggest only the private endpoint that replied.
  static DiscoveredServer? localReply(Map<String, dynamic> obj,
      String sender, String nonce, double latencyMs) {
    if (obj['nonce'] != nonce || obj['protocol'] != magic ||
        obj['server_id'] is! String || (obj['server_id'] as String).isEmpty) {
      return null;
    }
    final port = obj['port'];
    final bytes = InternetAddress.tryParse(sender)?.rawAddress;
    if (port is! int || port < 1 || port > 65535 || bytes == null ||
        bytes.length != 4 || !(bytes[0] == 10 ||
          (bytes[0] == 172 && bytes[1] >= 16 && bytes[1] <= 31) ||
          (bytes[0] == 192 && bytes[1] == 168))) {
      return null;
    }
    final origin = 'http://$sender:$port';
    final advertised = obj['advertise_url'];
    if (advertised != null && advertised != '' && advertised != origin) {
      return null;
    }
    return DiscoveredServer.fromPayload({...obj, 'wan_url': ''},
        senderIp: sender, latencyMs: latencyMs, via: 'udp');
  }

  /// Run UDP 8781 broadcast + interface directed broadcast + optional HTTP fallback.
  static Future<List<DiscoveredServer>> scan({
    Duration timeout = const Duration(milliseconds: 1400),
    List<String> extraHttpCandidates = const [],
    bool enableSubnetFallback = false,
    bool automatic = false,
    http.Client? httpClient,
  }) async {
    final found = <String, DiscoveredServer>{};

    // 1. UDP 8781 Broadcast + Directed Broadcast + Loopback
    await _scanUdp(found, timeout: timeout, automatic: automatic);
    if (automatic) return found.values.toList();

    // 2. Direct HTTP `/api/v1/discover` probes (saved LAN URL / loopback / emulator host)
    final client = httpClient ?? http.Client();
    final ownedClient = httpClient == null;
    try {
      final directTargets = <String>{
        ...extraHttpCandidates.where((u) => u.trim().isNotEmpty),
        'http://127.0.0.1:8780',
        'http://10.0.2.2:8780',
      };
      await Future.wait(
        directTargets.map((u) => _probeHttpUrl(client, u, found)),
      );

      // 3. Optional /24 subnet HTTP fallback (when UDP broadcast is blocked in Docker bridge mode)
      if (enableSubnetFallback && found.isEmpty) {
        await _scanLocalSubnetsHttp(client, found);
      }
    } finally {
      if (ownedClient) client.close();
    }

    final list = found.values.toList()
      ..sort((a, b) => a.latencyMs.compareTo(b.latencyMs));
    return list;
  }

  static Future<void> _scanUdp(
    Map<String, DiscoveredServer> found, {
    required Duration timeout,
    required bool automatic,
  }) async {
    RawDatagramSocket? sock;
    try {
      sock = await RawDatagramSocket.bind(InternetAddress.anyIPv4, 0);
      sock.broadcastEnabled = true;

      final rng = math.Random.secure();
      final nonce = List.generate(24, (_) => rng.nextInt(16).toRadixString(16)).join();
      final payload = utf8.encode(jsonEncode({'magic': magic, 'nonce': nonce}));
      final sw = Stopwatch()..start();

      final targets = <InternetAddress>{
        InternetAddress('255.255.255.255'),
        InternetAddress('127.0.0.1'),
      };

      // Also add each active IPv4 interface's /24 directed broadcast address
      try {
        final ifaces = await NetworkInterface.list(type: InternetAddressType.IPv4);
        for (final iface in ifaces) {
          for (final addr in iface.addresses) {
            final parts = addr.address.split('.');
            if (parts.length == 4 && !addr.isLoopback) {
              targets.add(InternetAddress('${parts[0]}.${parts[1]}.${parts[2]}.255'));
            }
          }
        }
      } catch (_) {}

      final done = Completer<void>();
      late final StreamSubscription<RawSocketEvent> sub;
      sub = sock.listen((ev) {
        if (ev != RawSocketEvent.read) return;
        Datagram? dg;
        while ((dg = sock?.receive()) != null) {
          try {
            final text = utf8.decode(dg!.data);
            final decoded = jsonDecode(text);
            if (decoded is Map<String, dynamic>) {
              if (decoded['nonce'] != nonce) continue;
              final srv = automatic
                  ? localReply(decoded, dg.address.address, nonce,
                      sw.elapsedMicroseconds / 1000.0)
                  : DiscoveredServer.fromPayload(
                decoded,
                senderIp: dg.address.address,
                latencyMs: sw.elapsedMicroseconds / 1000.0,
                via: 'udp',
              );
              if (srv != null) {
                found.putIfAbsent(srv.serverId, () => srv);
              }
            }
          } catch (_) {}
        }
      });

      // Send 2 rapid waves (t=0, t=220ms) to guard against single UDP packet drop on Wi-Fi
      for (int wave = 0; wave < 2; wave++) {
        for (final target in targets) {
          try {
            sock.send(payload, target, udpPort);
          } catch (_) {}
        }
        if (wave == 0) {
          await Future.delayed(const Duration(milliseconds: 220));
        }
      }

      Timer(timeout, () {
        if (!done.isCompleted) done.complete();
      });
      await done.future;
      await sub.cancel();
    } catch (_) {
      // UDP socket may be unavailable in restricted sandboxes; fall through to HTTP probe.
    } finally {
      sock?.close();
    }
  }

  static Future<void> _probeHttpUrl(
    http.Client client,
    String rawBase,
    Map<String, DiscoveredServer> found,
  ) async {
    final clean = rawBase.trim().replaceAll(RegExp(r'/+$'), '');
    if (clean.isEmpty) return;
    final uri = Uri.tryParse('$clean/api/v1/discover');
    if (uri == null || !uri.hasScheme) return;
    final sw = Stopwatch()..start();
    try {
      final resp = await client.get(uri).timeout(const Duration(milliseconds: 700));
      if (resp.statusCode != 200) return;
      final decoded = jsonDecode(utf8.decode(resp.bodyBytes));
      if (decoded is Map<String, dynamic>) {
        final srv = DiscoveredServer.fromPayload(
          decoded,
          senderIp: uri.host,
          latencyMs: sw.elapsedMicroseconds / 1000.0,
          via: 'http',
        );
        if (srv != null) {
          found.putIfAbsent(srv.serverId, () => srv);
        }
      }
    } catch (_) {}
  }

  static Future<void> _scanLocalSubnetsHttp(
    http.Client client,
    Map<String, DiscoveredServer> found,
  ) async {
    final prefixes = <String>{};
    try {
      final ifaces = await NetworkInterface.list(type: InternetAddressType.IPv4);
      for (final iface in ifaces) {
        for (final addr in iface.addresses) {
          if (addr.isLoopback) continue;
          final parts = addr.address.split('.');
          if (parts.length == 4) {
            prefixes.add('${parts[0]}.${parts[1]}.${parts[2]}');
          }
        }
      }
    } catch (_) {}
    if (prefixes.isEmpty) return;

    final prefix = prefixes.first;
    final hosts = List.generate(254, (i) => 'http://$prefix.${i + 1}:8780');
    const batchSize = 24;
    for (int i = 0; i < hosts.length && found.isEmpty; i += batchSize) {
      final batch = hosts.skip(i).take(batchSize);
      await Future.wait(batch.map((u) => _probeHttpUrl(client, u, found)));
    }
  }
}
