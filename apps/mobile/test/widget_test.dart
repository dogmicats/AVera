import 'dart:io';
import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/formatters.dart';
import 'package:avera/core/lan_discovery.dart';
import 'package:avera/core/models.dart';
import 'package:avera/core/playback_bridge.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/theme/avera_tokens.dart';
import 'package:avera/widgets/contrast_flip_card.dart';
import 'package:avera/widgets/edge_light.dart';
import 'package:avera/widgets/glass_kit.dart';
import 'package:avera/widgets/mark_badges.dart';
import 'package:avera/widgets/poster_card.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Design Tokens & 8 Gemstone Palettes', () {
    test('avera_tokens.dart matches monorepo generated source byte-for-byte', () {
      final local = File('lib/theme/avera_tokens.dart');
      final mono = File('../../packages/design-tokens/generated/avera_tokens.dart');
      expect(local.existsSync(), isTrue);
      if (mono.existsSync()) {
        expect(local.readAsStringSync(), equals(mono.readAsStringSync()));
      }
    });

    test('all 8 gemstone palettes exist and light-accent themes use dark onAccent', () {
      expect(AveraTokens.palettes.length, equals(8));
      expect(AveraTokens.bgRoot, equals(const Color(0xFF0B0B0F)));
      expect(AveraTokens.defaultThemeKey, equals('rose'));

      // Amber, Graphite, Teal, Mint MUST have dark onAccent (never illegible white)
      for (final key in ['amber', 'graphite', 'teal', 'mint']) {
        final p = AveraTokens.paletteOf(key);
        expect(
          p.onAccent.computeLuminance(),
          lessThan(0.1),
          reason: '$key must use dark onAccent for high contrast',
        );
      }
    });
  });

  group('Unified Display Title Formatter (DESIGN_UI_RULES §2.1)', () {
    test('formats default number + title + truncated actors without orphan separators', () {
      const full = MediaItem(
        id: 1,
        canonicalKey: 'DEMO-101',
        number: 'DEMO-101',
        title: '星海漫游',
        originalTitle: 'Starlight',
        actors: ['林初夏', '浅川璃', '白石葵'],
      );
      expect(
        formatDisplayTitle(full),
        equals('DEMO-101 · 星海漫游 · 林初夏 / 浅川璃 等3人'),
      );

      const missingTitle = MediaItem(
        id: 2,
        canonicalKey: 'DEMO-102',
        number: 'DEMO-102',
        title: '',
        originalTitle: 'Original Title',
        actors: [],
      );
      expect(formatDisplayTitle(missingTitle), equals('DEMO-102 · Original Title'));

      // Empty fields fallback never produces blank card
      expect(formatDisplayTitle(full, fields: const []), equals('DEMO-101'));
    });
  });

  group('Playback Continuity & Frozen MPV Invariants', () {
    test('frozen libmpv baseline parameters match frozen_manifest.json', () {
      expect(FrozenMpvConfig.hwdec, equals('auto-safe'));
      expect(FrozenMpvConfig.pauseWait, equals(1.0));
      expect(FrozenMpvConfig.readaheadSecs, equals(20));
      expect(FrozenMpvConfig.maxBytesMiB, equals(64));
      expect(FrozenMpvConfig.backBytesMiB, equals(32));
      expect(FrozenMpvConfig.hrSeek, equals('no'));
      expect(FrozenMpvConfig.streamBufferSize, equals('4MiB'));
      expect(FrozenMpvConfig.probeSizeBytes, equals(262144));
    });

    test('PiP and background audio default OFF and are strictly mutually exclusive', () async {
      SharedPreferences.setMockInitialValues({});
      final storage = AveraStorage();
      await storage.init();
      final state = AveraAppState(
        storage: storage,
        api: AveraApiClient(),
        theme: AveraThemeController(),
      );

      expect(state.playerPipAuto, isFalse);
      expect(state.playerBgPlay, isFalse);

      state.pipSupported = true;
      await state.setPlayerPipAuto(true);
      expect(state.playerPipAuto, isTrue);
      expect(state.playerBgPlay, isFalse);

      await state.setPlayerBgPlay(true);
      expect(state.playerBgPlay, isTrue);
      expect(state.playerPipAuto, isFalse);
    });

    test('unsupported PiP cannot turn off background audio', () async {
      SharedPreferences.setMockInitialValues({});
      final storage = AveraStorage();
      await storage.init();
      final state = AveraAppState(storage: storage, api: AveraApiClient(), theme: AveraThemeController());
      await state.setPlayerBgPlay(true);
      await state.setPlayerPipAuto(true);
      expect(state.playerPipAuto, isFalse);
      expect(state.playerBgPlay, isTrue);
    });
  });

  group('Core Visual Widgets Across All 8 Themes', () {
    testWidgets('PosterCard, MarkBadges, EdgeLight, GlassPrimaryButton render cleanly across 8 themes',
        (tester) async {
      SharedPreferences.setMockInitialValues({});
      final storage = AveraStorage();
      await storage.init();
      final theme = AveraThemeController();
      final appState = AveraAppState(
        storage: storage,
        api: AveraApiClient(),
        theme: theme,
      );

      const sample = MediaItem(
        id: 7,
        canonicalKey: 'TEST-007',
        number: 'TEST-007',
        title: '暗夜视觉测试片',
        actors: ['测试演员'],
        marks: ['无码', '中字'],
        score: 4.7,
        myRating: 5,
        isOnline: false,
        history: MediaHistory(position: 620, duration: 3600),
      );

      const pair = ContrastPair(
        id: 7,
        canonicalKey: 'TEST-007',
        number: 'TEST-007',
        title: '暗夜视觉测试片',
        actor: '测试演员',
        aspectRatio: 1.5,
        frontUrl: '',
        frontKind: 'sfw_photo',
        backUrl: '',
      );

      for (final pal in AveraTokens.palettes) {
        theme.setTheme(pal.key);
        await tester.pumpWidget(
          AveraAppScope(
            state: appState,
            child: AveraThemeScope(
              controller: theme,
              child: MaterialApp(
                theme: theme.buildThemeData(),
                home: Scaffold(
                  body: SingleChildScrollView(
                    child: Column(
                      children: [
                        EdgeLight(
                          child: GlassPrimaryButton(
                            label: '继续播放',
                            subLabel: '10:20 起',
                            icon: Icons.play_arrow_rounded,
                            onTap: () {},
                          ),
                        ),
                        const MarkBadges(marks: ['无码', '破解', '中字']),
                        const SizedBox(
                          width: 140,
                          child: PosterCard(item: sample, showDate: true),
                        ),
                        SizedBox(
                          width: 180,
                          child: ContrastFlipCard(
                            pair: pair,
                            flipped: false,
                            onTap: () {},
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
        await tester.pump(const Duration(milliseconds: 50));
        expect(find.text('继续播放'), findsOneWidget);
        expect(find.text('10:20 起'), findsOneWidget);
        expect(find.text('离线'), findsOneWidget);
        expect(find.text('无码'), findsWidgets);
      }
    });
  });

  group('LAN Auto-Discovery, Subscription Pool Buckets & Emby Multi-User RBAC', () {
    test('automatic LAN discovery accepts only a correlated local reply', () {
      const ip = '192.168.1.9';
      const base = <String, dynamic>{
        'protocol': LanDiscoveryScanner.magic, 'service': 'AVera',
        'server_id': 'lab', 'port': 8780, 'nonce': 'probe',
        'advertise_url': 'http://192.168.1.9:8780',
        'wan_url': 'https://example.invalid',
      };
      DiscoveredServer? reply(Map<String, dynamic> change) =>
          LanDiscoveryScanner.localReply({...base, ...change}, ip, 'probe', 1);
      expect(reply({})!.baseUrl, base['advertise_url']);
      expect(reply({})!.wanUrl, isEmpty);
      expect(reply({'nonce': 'stale'}), isNull);
      expect(reply({'advertise_url': 'http://192.168.1.10:8780'}), isNull);
      expect(reply({'port': 0}), isNull);
      expect(reply({'server_id': ''}), isNull);
      expect(LanDiscoveryScanner.localReply(
          {...base, 'advertise_url': ''}, '203.0.113.5', 'probe', 1), isNull);
    });

    test('DiscoveredServer parses UDP/HTTP discovery payloads & falls back to sender IP', () {
      final s1 = DiscoveredServer.fromPayload(
        {
          'service': 'AVera',
          'server_id': 'srv-abc-123',
          'server_name': '客厅 NAS',
          'version': '0.3.6',
          'port': 8780,
          'advertise_url': 'http://192.168.1.50:8780',
          'wan_url': 'https://media.example.com',
          'setup_required': false,
        },
        senderIp: '192.168.1.50',
        latencyMs: 4.2,
        via: 'udp',
      );
      expect(s1, isNotNull);
      expect(s1!.serverId, equals('srv-abc-123'));
      expect(s1.serverName, equals('客厅 NAS'));
      expect(s1.baseUrl, equals('http://192.168.1.50:8780'));
      expect(s1.wanUrl, equals('https://media.example.com'));

      final s2 = DiscoveredServer.fromPayload(
        {'service': 'AVera', 'server_id': 'srv-fallback', 'port': 8780},
        senderIp: '10.0.0.8',
        latencyMs: 12.0,
        via: 'http',
      );
      expect(s2, isNotNull);
      expect(s2!.baseUrl, equals('http://10.0.0.8:8780'));
      expect(s2.serverName, equals('AVera Server'));

      final ignored = DiscoveredServer.fromPayload(
        {'service': 'Other', 'port': 8096},
        senderIp: '10.0.0.9',
        latencyMs: 3.0,
        via: 'udp',
      );
      expect(ignored, isNull);
    });

    test('UserAccount parses admin vs restricted viewer RBAC capabilities accurately', () {
      final admin = UserAccount.fromJson({
        'user_id': 1,
        'username': 'owner',
        'display_name': '家庭管理员',
        'role': 'admin',
        'can_download': false,
        'allowed_library_ids': ['local_main'],
      });
      expect(admin.isAdmin, isTrue);
      expect(admin.shownName, equals('家庭管理员'));
      expect(admin.canDownload, isTrue);
      expect(admin.canUseAi, isTrue);
      expect(admin.canEditMeta, isTrue);
      expect(admin.allowedLibraryIds, isNull);

      final viewer = UserAccount.fromJson({
        'id': 3,
        'username': 'guest',
        'display_name': '客厅副屏',
        'role': 'viewer',
        'hidden_on_login': true,
        'allowed_library_ids': ['local_main'],
        'can_download': false,
        'can_use_ai': true,
        'ai_daily_budget_usd': 1.5,
        'can_cast': false,
        'can_edit_meta': false,
        'max_concurrent_sessions': 2,
      });
      expect(viewer.isAdmin, isFalse);
      expect(viewer.hiddenOnLogin, isTrue);
      expect(viewer.allowedLibraryIds, equals(['local_main']));
      expect(viewer.canDownload, isFalse);
      expect(viewer.canUseAi, isTrue);
      expect(viewer.aiDailyBudgetUsd, equals(1.5));
      expect(viewer.canCast, isFalse);
      expect(viewer.canEditMeta, isFalse);
      expect(viewer.maxConcurrentSessions, equals(2));
    });

    test('PoolChannelInfo parses dynamic subscription pool buckets & auto_push mode', () {
      final ch = PoolChannelInfo.fromJson({
        'channel': 'actor_radar',
        'name': '演员追更雷达',
        'is_builtin': true,
        'enabled': true,
        'dispatch_mode': 'auto_push',
        'pending_count': 7,
        'wanted_count': 3,
        'counts': {'new': 7, 'wanted': 3},
        'auto_push_filters': {'skip_compilations': true, 'require_links': true, 'max_per_run': 15},
      });
      expect(ch.channel, equals('actor_radar'));
      expect(ch.isAutoPush, isTrue);
      expect(ch.pendingCount, equals(7));
      expect(ch.wantedCount, equals(3));
      expect(ch.autoPushFilters['max_per_run'], equals(15));
    });
  });
}
