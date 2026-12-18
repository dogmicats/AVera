import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/models.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/account_workbench_page.dart';
import 'package:avera/pages/actors_page.dart';
import 'package:avera/pages/app_shell.dart';
import 'package:avera/pages/connection_page.dart';
import 'package:avera/pages/detail_page.dart';
import 'package:avera/pages/discover_page.dart';
import 'package:avera/pages/home_page.dart';
import 'package:avera/pages/library_page.dart';
import 'package:avera/pages/profile_page.dart';
import 'package:avera/pages/tools_settings_pages.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/theme/avera_tokens.dart';
import 'package:avera/widgets/glass_kit.dart';
import 'package:avera/widgets/contrast_flip_card.dart';
import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Deterministic mock HTTP client returning rich realistic AVera `/api/v1/*` payloads
/// so all 8+ core pages render real full layouts with zero network flakiness.
MockClient _buildFixtureClient() {
  final sampleItems = [
    {
      'id': 101,
      'canonical_key': 'AVERA-101',
      'number': 'AVERA-101',
      'title': '午夜星海与城市微光',
      'original_title': 'Midnight Starlight',
      'plot': '一段关于城市夜景与胶片记忆的沉浸式记录，展示完整的暗夜玻璃美学与剧情时间线。',
      'actors': ['林初夏', '浅川璃', '白石葵'],
      'tags': ['暗夜氛围', '4K HDR', '剧情向', '经典收藏'],
      'studio': 'AVera Studio',
      'series': '暗夜影院',
      'release_date': '2026-08-18',
      'runtime_sec': 7440,
      'score': 4.8,
      'my_rating': 5,
      'marks': ['无码', '中字'],
      'is_online': true,
      'favorite': true,
      'source_count': 2,
      'history': {
        'position': 620, 'duration': 7440, 'finished': false, 'plays': 3,
        'resume_status': 'matched', 'resume_file_key': 'f1',
        'resume_versions': [
          {'file_key': 'f1', 'position': 620, 'duration': 7440, 'finished': false},
        ],
      },
      'urls': {'thumb_sm': '', 'thumb_md': '', 'thumb_lg': '', 'play_direct': '/api/v1/media/play/1?mode=direct'},
    },
    {
      'id': 102,
      'canonical_key': 'AVERA-204',
      'number': 'AVERA-204',
      'title': '秋日胶片漫步：东京光影实录',
      'original_title': 'Autumn Film Walk',
      'actors': ['白石葵'],
      'tags': ['胶片质感', '中字'],
      'studio': 'Lumen Pictures',
      'series': '光影行记',
      'release_date': '2026-05-02',
      'runtime_sec': 5820,
      'score': 4.5,
      'my_rating': 4,
      'marks': ['破解', '中字'],
      'is_online': false,
      'favorite': false,
      'source_count': 1,
      'history': {'position': 0, 'duration': 5820, 'finished': false, 'plays': 0},
      'urls': {},
    },
    {
      'id': 103,
      'canonical_key': 'AVERA-309',
      'number': 'AVERA-309',
      'title': '霓虹雨夜：双线叙事特别版',
      'actors': ['浅川璃', '星野遥'],
      'tags': ['霓虹夜景', '剧情向'],
      'studio': 'Neon Lab',
      'release_date': '2025-11-11',
      'runtime_sec': 6600,
      'score': 4.6,
      'my_rating': 3,
      'marks': ['流出', '4K'],
      'is_online': true,
      'favorite': true,
      'source_count': 2,
      'history': {'position': 2100, 'duration': 6600, 'finished': false, 'plays': 1},
      'urls': {},
    },
  ];

  return MockClient((req) async {
    final p = req.url.path;
    Map<String, dynamic> body = {'ok': true};
    if (p == '/api/v1/health') {
      body = {'ok': true, 'service': 'AVera', 'version': '0.3.5-m3.5.1'};
    } else if (p == '/api/v1/capabilities') {
      body = {
        'version': '0.3.5-m3.5.1',
        'setup_required': false,
        'features': {'trailers': {'enabled': false}, 'caretaker_sla_watchdog': true, 'ai_experience': true},
      };
    } else if (p == '/api/v1/libraries') {
      body = {
        'items': [
          {'id': 1, 'library_key': 'local_main', 'name': '本地 4K 主库', 'count': 428, 'is_cloud_mount': false},
          {'id': 2, 'library_key': 'nas_archive', 'name': '冷盘归档库', 'count': 1290, 'is_cloud_mount': true},
        ],
      };
    } else if (p == '/api/user/home') {
      body = {
        'daily': sampleItems, 'banners': sampleItems, 'hero': sampleItems,
        'continue_watching': [sampleItems.first, sampleItems.last],
      };
    } else if (p == '/api/v1/banners' || p == '/api/v1/daily' || p == '/api/v1/catalog/items') {
      body = {'items': sampleItems, 'total': sampleItems.length};
    } else if (p.startsWith('/api/v1/catalog/items/') && p.endsWith('/similar')) {
      body = {'items': sampleItems.sublist(1)};
    } else if (p.startsWith('/api/v1/catalog/items/')) {
      body = {
        ...sampleItems.first,
        'publisher': 'AVera Global',
        'stills': <String>[],
        'trailers': <String>[],
        'sources': [
          {
            'id': 1,
            'file_key': 'f1',
            'file_path': '/media/AVERA-101-4K-HEVC10.mkv',
            'library_key': 'local_main',
            'file_size': 8589934592,
            'is_online': true,
            'version_tags': ['4K', '中字'],
            'play_direct': '/api/v1/media/play/1?mode=direct',
          },
          {
            'id': 2,
            'file_key': 'f2',
            'file_path': '/archive/AVERA-101-1080p.mp4',
            'library_key': 'nas_archive',
            'file_size': 3221225472,
            'is_online': false,
            'version_tags': ['1080P'],
            'play_direct': '/api/v1/media/play/2?mode=direct',
          },
        ],
        'comments': [
          {'id': 1, 'body': '画面氛围与字幕排版极佳，动态色卡过渡丝滑。', 'created_at': '2026-12-08', 'mine': true},
        ],
        'annotations': [
          {'id': 1, 't_ms': 620000, 'body': '霓虹雨夜长镜头亮点', 'file_key': 'f1'},
        ],
        'palette': {'dominant': '#D95382', 'secondary': '#F28CB0'},
      };
    } else if (p.startsWith('/api/v1/ai/chapters/')) {
      body = {
        'ok': true,
        'data': {
          'chapters': [
            {'idx': 1, 'kind': 'plot', 'title': '第一幕 · 深夜站台重逢', 'detail': '两人雨中交谈引入故事主线', 'start_ms': 120000, 'end_ms': 960000, 'quote_text': '今晚的雨比去年更安静。'},
            {'idx': 2, 'kind': 'action', 'title': '第二幕 · 天台光影高光', 'detail': '霓虹反射镜头切换', 'start_ms': 960000, 'end_ms': 2400000, 'quote_text': ''},
            {'idx': 3, 'kind': 'plot', 'title': '第三幕 · 黎明告别', 'detail': '收束所有悬念线索', 'start_ms': 2400000, 'end_ms': 3600000, 'quote_text': '天亮前记得把胶片带走。'},
          ],
        },
      };
    } else if (p.startsWith('/api/v1/ai/palette/')) {
      body = {'dominant': '#D95382', 'secondary': '#F28CB0'};
    } else if (p == '/api/v1/ai/contrast-blindbox') {
      body = {
        'ok': true,
        'items': [
          {'id': 101, 'canonical_key': 'AVERA-101', 'number': 'AVERA-101', 'title': '午夜星海', 'actor': '林初夏', 'aspect_ratio': 1.5, 'front': {'kind': 'sfw_photo', 'url': '/audit/front/101'}, 'back': {'kind': 'nsfw_still', 'url': '/audit/back/101'}},
          {'id': 102, 'canonical_key': 'AVERA-204', 'number': 'AVERA-204', 'title': '秋日胶片', 'actor': '白石葵', 'aspect_ratio': 0.72, 'front': {'kind': 'sfw_photo', 'url': '/audit/front/102'}, 'back': {'kind': 'nsfw_still', 'url': '/audit/back/102'}},
          {'id': 103, 'canonical_key': 'AVERA-309', 'number': 'AVERA-309', 'title': '霓虹雨夜', 'actor': '浅川璃', 'aspect_ratio': 1.33, 'front': {'kind': 'sfw_photo', 'url': '/audit/front/103'}, 'back': {'kind': 'nsfw_still', 'url': '/audit/back/103'}},
          {'id': 104, 'canonical_key': 'AVERA-412', 'number': 'AVERA-412', 'title': '清晨海岸', 'actor': '星野遥', 'aspect_ratio': 1.5, 'front': {'kind': 'sfw_photo', 'url': '/audit/front/104'}, 'back': {'kind': 'nsfw_still', 'url': '/audit/back/104'}},
        ],
      };
    } else if (p == '/api/v1/actors') {
      body = {
        'total': 4,
        'items': [
          {'id': 1, 'name': '林初夏', 'count': 42, 'favorite': true, 'gender': 'female'},
          {'id': 2, 'name': '浅川璃', 'count': 31, 'favorite': true, 'gender': 'female'},
          {'id': 3, 'name': '白石葵', 'count': 27, 'favorite': false, 'gender': 'female'},
          {'id': 4, 'name': '星野遥', 'count': 19, 'favorite': false, 'gender': 'female'},
        ],
      };
    } else if (p == '/api/v1/stats') {
      body = {'favorites': 68, 'history': 124, 'finished': 91, 'library_items': 1718};
    } else if (p == '/api/v1/caretaker/digest') {
      body = {
        'ok': true,
        'headline': '今天 · 找到字幕 6 部',
        'jobs': [
          {'job_id': 'sample', 'name': '同步清单', 'category': 'external', 'can_run': false, 'schedule_label': '外部任务', 'last_summary': '已更新清单'},
          {'job_id': 'actor_dedupe', 'name': '查找重复演员', 'can_run': true, 'run_label': '查重', 'schedule_label': '仅手动'},
        ],
      };
    } else if (p == '/api/v1/triage/inbox') {
      body = {'items': []};
    } else if (p == '/api/v1/update/manifest') {
      body = {'changelog_user': '**AVera 移动端初版上线**：120Hz 原生渲染 + libmpv 硬解 + 8 套宝石色同步。'};
    } else if (p == '/api/v1/discover') {
      body = {
        'service': 'AVera',
        'server_id': 'avera-nas-01',
        'server_name': '客厅 4K NAS',
        'version': '0.3.6',
        'port': 8780,
        'advertise_url': 'http://192.168.1.50:8780',
        'wan_url': 'https://media.example.com',
        'setup_required': false,
      };
    } else if (p == '/api/v1/auth/public-users') {
      body = {
        'items': [
          {'id': 1, 'username': 'admin', 'display_name': '家庭管理员', 'avatar_url': ''},
          {'id': 2, 'username': 'livingroom', 'display_name': '客厅副屏', 'avatar_url': ''},
          {'id': 3, 'username': 'cinema', 'display_name': '影音房', 'avatar_url': ''},
        ],
        'hidden_reason': '',
      };
    } else if (p == '/api/v1/auth/me') {
      body = {
        'user_id': 1,
        'username': 'admin',
        'display_name': '家庭管理员',
        'avatar_url': '',
        'role': 'admin',
        'can_download': true,
        'can_use_ai': true,
        'can_cast': true,
        'can_edit_meta': true,
        'max_concurrent_sessions': 0,
      };
    } else if (p == '/api/v1/pool/channels') {
      body = {
        'ok': true,
        'channels': [
          {
            'channel': 'actor_radar',
            'name': '演员雷达',
            'is_builtin': true,
            'enabled': true,
            'dispatch_mode': 'auto_push',
            'pending_count': 4,
            'wanted_count': 2,
          },
          {
            'channel': 'userscript_import',
            'name': '油猴导入',
            'is_builtin': true,
            'enabled': true,
            'dispatch_mode': 'manual_review',
            'pending_count': 3,
            'wanted_count': 1,
          },
          {
            'channel': 'rss_forum',
            'name': 'RSS/社区',
            'is_builtin': true,
            'enabled': true,
            'dispatch_mode': 'manual_review',
            'pending_count': 2,
            'wanted_count': 0,
          },
          {
            'channel': 'quality_upgrade',
            'name': '洗版推荐',
            'is_builtin': true,
            'enabled': true,
            'dispatch_mode': 'manual_review',
            'pending_count': 1,
            'wanted_count': 1,
          },
        ],
        'total': 4,
      };
    } else if (p == '/api/v1/pool/items') {
      body = {
        'items': [
          {
            'id': 501,
            'canonical_key': 'AVERA-501',
            'title': '深夜铁道光影纪实 4K REMUX',
            'source_channel': 'actor_radar',
            'state': 'new',
            'ingest_note': '关注演员 林初夏 新作上架 · 命中高码率 4K 源',
          },
          {
            'id': 502,
            'canonical_key': 'AVERA-502',
            'title': '秋日胶片漫步 杜比视界洗版候选',
            'source_channel': 'quality_upgrade',
            'state': 'upgrade_available',
            'ingest_note': '当前库存 1080P -> 发现 4K HEVC 10bit 精校中字源',
          },
        ],
      };
    } else if (p == '/api/v1/pool/tombstones') {
      body = {
        'items': [
          {'canonical_key': 'OLD-999', 'source_channel': 'rss_forum', 'reason': '合集跳过'},
        ],
      };
    } else if (p == '/api/v1/radar') {
      body = {
        'follows': [
          {'actor_key': '林初夏'},
          {'actor_key': '浅川璃'},
        ],
      };
    } else if (p == '/api/v1/users') {
      body = {
        'items': [
          {
            'id': 1,
            'username': 'admin',
            'display_name': '家庭管理员',
            'role': 'admin',
            'can_download': true,
            'can_use_ai': true,
            'can_cast': true,
            'can_edit_meta': true,
            'active_sessions': 2,
          },
          {
            'id': 2,
            'username': 'livingroom',
            'display_name': '客厅副屏',
            'role': 'viewer',
            'allowed_library_ids': ['local_main'],
            'can_download': false,
            'can_use_ai': true,
            'ai_daily_budget_usd': 2.0,
            'can_cast': true,
            'can_edit_meta': false,
            'max_concurrent_sessions': 2,
            'active_sessions': 1,
          },
          {
            'id': 3,
            'username': 'private_member',
            'display_name': '隐藏测试账号',
            'role': 'viewer',
            'hidden_on_login': true,
            'can_download': false,
            'can_use_ai': false,
            'can_cast': false,
            'can_edit_meta': false,
            'active_sessions': 0,
          },
        ],
      };
    } else if (p == '/api/v1/admin/sessions' || p == '/api/v1/auth/sessions') {
      body = {
        'items': [
          {
            'id': 11,
            'username': 'admin',
            'display_name': '家庭管理员',
            'device_name': 'AVera Flutter (Android)',
            'client_type': 'mobile',
            'ip_address': '192.168.1.102',
            'last_seen_at': '2026-12-10T18:50:00',
            'is_current': true,
          },
          {
            'id': 12,
            'username': 'livingroom',
            'display_name': '客厅副屏',
            'device_name': 'AVera HarmonyOS MatePad',
            'client_type': 'harmony',
            'ip_address': '192.168.1.115',
            'last_seen_at': '2026-12-10T18:45:00',
            'is_current': false,
          },
        ],
      };
    } else if (p == '/api/v1/admin/auth-settings') {
      body = {
        'hide_users_on_wan': true,
        'hide_all_public_users': false,
        'session_limit_policy': 'evict_oldest',
      };
    } else if (p == '/api/v1/network/discovery') {
      body = {
        'udp_active': true,
        'mdns_active': true,
        'server_id': 'avera-nas-01-9f3a2b8c',
        'config': {
          'enabled': true,
          'server_name': '客厅 4K NAS',
          'advertise_url': 'http://192.168.1.50:8780',
          'wan_url': 'https://media.example.com',
          'share_wan_url': true,
        },
      };
    }
    return http.Response(
      jsonEncode(body),
      200,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );
  });
}

Future<void> _capturePage(
  WidgetTester tester,
  GlobalKey boundaryKey,
  String? outDir,
  String filename,
) async {
  if (outDir == null || outDir.isEmpty) return;
  await tester.runAsync(() async {
    final boundary =
        boundaryKey.currentContext?.findRenderObject() as RenderRepaintBoundary?;
    if (boundary == null) return;
    final img = await boundary.toImage(pixelRatio: 2.0);
    final data = await img.toByteData(format: ui.ImageByteFormat.png);
    img.dispose();
    if (data == null) return;
    final dir = Directory(outDir);
    if (!dir.existsSync()) dir.createSync(recursive: true);
    File('${dir.path}/$filename').writeAsBytesSync(data.buffer.asUint8List());
  });
}

Future<String?> _loadAuditFontsIfAvailable(WidgetTester tester, String? outDir) async {
  if (outDir == null || outDir.isEmpty) return null;
  String? loadedFamily;
  await tester.runAsync(() async {
    final iconCandidates = [
      '${Platform.environment['FLUTTER_ROOT'] ?? r'D:\Android\flutter'}/bin/cache/artifacts/material_fonts/materialicons-regular.otf',
    ];
    for (final p in iconCandidates) {
      final f = File(p);
      if (f.existsSync()) {
        final loader = FontLoader('MaterialIcons');
        loader.addFont(Future.value(ByteData.sublistView(f.readAsBytesSync())));
        await loader.load();
        break;
      }
    }
    const cjkCandidates = [
      r'C:\Windows\Fonts\msyh.ttc',
      r'C:\Windows\Fonts\simhei.ttf',
    ];
    for (final p in cjkCandidates) {
      final f = File(p);
      if (f.existsSync()) {
        final loader = FontLoader('AveraAuditCJK');
        loader.addFont(Future.value(ByteData.sublistView(f.readAsBytesSync())));
        await loader.load();
        loadedFamily = 'AveraAuditCJK';
        break;
      }
    }
  });
  return loadedFamily;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('Android button navigation cannot cover the floating dock', () {
    for (final inset in [36.0, 48.0, 64.0]) {
      expect(AveraAppShell.dockGap(TargetPlatform.android, inset), greaterThan(inset));
    }
    expect(AveraAppShell.dockGap(TargetPlatform.android, 0), 14);
    expect(AveraAppShell.dockGap(TargetPlatform.android, 24), 14);
    expect(AveraAppShell.dockGap(TargetPlatform.iOS, 34), 24);
    expect(AveraAppShell.dockGap(TargetPlatform.iOS, 48), 36);
  });

  testWidgets('hero keeps its actions in bounds on phones and tablets with larger type', (tester) async {
    final outDir = Platform.environment['AVERA_SCREENSHOT_DIR'];
    final auditFont = await _loadAuditFontsIfAvailable(tester, outDir);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    SharedPreferences.setMockInitialValues({});
    final storage = AveraStorage();
    await storage.init();
    final api = AveraApiClient(httpClient: _buildFixtureClient())
      ..lanUrl = 'http://fixture.invalid'
      ..activeBase = 'http://fixture.invalid'
      ..token = 'fixture_session_token';
    final theme = AveraThemeController(initialKey: 'rose');
    final app = AveraAppState(storage: storage, api: api, theme: theme)
      ..initialized = true
      ..connected = true
      ..username = 'tester';
    final base = theme.buildThemeData();
    final effective = auditFont == null
        ? base
        : base.copyWith(textTheme: base.textTheme.apply(fontFamily: auditFont));
    app.tonight.sync(api.sessionKey);
    for (var i = 1; i <= 24; i++) {
      expect(app.tonight.add(i), isTrue);
    }
    final topKey = GlobalKey();
    var searched = 0;
    for (final width in [320, 360, 390, 600, 720, 840, 1024]) {
      for (final scale in [1.0, 1.35, 1.8, 2.0]) {
        tester.view.physicalSize = Size(width.toDouble(), 990);
        await tester.pumpWidget(AveraAppScope(
          state: app,
          child: AveraThemeScope(
            controller: theme,
            child: MaterialApp(
              theme: effective,
              home: MediaQuery(
                data: MediaQueryData(
                  size: Size(width.toDouble(), 990),
                  textScaler: TextScaler.linear(scale),
                ),
                child: RepaintBoundary(
                  key: topKey,
                  child: HomePage(onOpenLibrary: (_) {}, onOpenSearch: () => searched++, onOpenShorts: () {}),
                ),
              ),
            ),
          ),
        ));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 600));
        final frame = 'width=$width scale=$scale';
        expect(tester.takeException(), isNull, reason: frame);
        expect(find.byType(PageView), findsWidgets, reason: frame);
        final search = find.bySemanticsLabel('搜索').first;
        final tonight = find.bySemanticsLabel(RegExp('今晚候选，共 24 部')).first;
        expect(app.tonight.count, 24, reason: frame);
        expect(find.bySemanticsLabel(RegExp('今晚候选，共 24 部')), findsWidgets, reason: frame);
        expect(tester.getSize(search).width, greaterThanOrEqualTo(44), reason: frame);
        expect(tester.getSize(tonight).width, greaterThanOrEqualTo(44), reason: frame);
        expect(tester.getRect(search).overlaps(tester.getRect(tonight)), isFalse, reason: frame);
        if (outDir != null && ((width == 320 && scale == 1.8) || (width == 390 && scale == 1))) {
          await tester.runAsync(() => precacheImage(
            const AssetImage('assets/icon/avera-icon-1024.png'),
            topKey.currentContext!,
          ));
          await tester.pump();
          await _capturePage(tester, topKey, outDir, 'n09-header-$width.png');
        }
        final count = searched;
        await tester.tap(search);
        await tester.pump();
        expect(searched, count + 1, reason: frame);
      }
    }
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(milliseconds: 500));
  });

  testWidgets('Render & audit 10 core screens + Amber/Graphite themes + boundary states',
      (tester) async {
    final outDir = Platform.environment['AVERA_SCREENSHOT_DIR'];
    final auditFont = await _loadAuditFontsIfAvailable(tester, outDir);
    tester.view.physicalSize = const Size(780, 1688);
    tester.view.devicePixelRatio = 2.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    SharedPreferences.setMockInitialValues({});
    final storage = AveraStorage();
    await storage.init();
    final api = AveraApiClient(httpClient: _buildFixtureClient())
      ..lanUrl = 'http://127.0.0.1:8780'
      ..activeBase = 'http://127.0.0.1:8780'
      ..token = 'fixture_session_token';
    final theme = AveraThemeController(initialKey: 'rose');
    final app = AveraAppState(storage: storage, api: api, theme: theme)
      ..initialized = true
      ..connected = true
      ..username = 'admin'
      ..role = 'admin'
      ..currentUser = const UserAccount(
        id: 1,
        username: 'admin',
        displayName: '家庭管理员',
        role: 'admin',
        canDownload: true,
        canUseAi: true,
        canCast: true,
        canEditMeta: true,
      )
      ..libraries = const [
        LibraryInfo(id: 1, libraryKey: 'local_main', name: '本地 4K 主库', count: 428),
        LibraryInfo(id: 2, libraryKey: 'nas_archive', name: '冷盘归档库', count: 1290, isCloudMount: true),
      ];

    Future<GlobalKey> pumpScreen(Widget page, String file, {String themeKey = 'rose'}) async {
      theme.setTheme(themeKey);
      final key = GlobalKey();
      final baseTheme = theme.buildThemeData();
      final effectiveTheme = auditFont == null
          ? baseTheme
          : baseTheme.copyWith(
              textTheme: baseTheme.textTheme.apply(fontFamily: auditFont),
            );
      await tester.pumpWidget(
        AveraAppScope(
          state: app,
          child: AveraThemeScope(
            controller: theme,
            child: MaterialApp(
              debugShowCheckedModeBanner: false,
              theme: effectiveTheme,
              home: RepaintBoundary(key: key, child: page),
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 350));
      await tester.pump(const Duration(milliseconds: 350));
      await _capturePage(tester, key, outDir, file);
      return key;
    }

    // 1. Connection, LAN Auto-Discovery & Emby User Avatar Picker
    await pumpScreen(const ConnectionPage(embedded: true), '01_connection_qr_login.png');
    expect(find.text('AVera 私人影音库'), findsOneWidget);
    expect(find.text('局域网自动发现'), findsOneWidget);
    expect(find.text('家庭管理员'), findsOneWidget);

    // 2. Home page with persistent poster, 16:9 preview and separate continue row
    final homeKey = await pumpScreen(
      HomePage(onOpenLibrary: (_) {}, onOpenSearch: () {}, onOpenShorts: () {}),
      '02_home_hero_daily.png',
    );
    expect(find.text('翻牌子'), findsOneWidget);
    expect(find.text('甄选'), findsOneWidget);
    await tester.drag(find.byType(CustomScrollView), const Offset(0, -560));
    await tester.pump(const Duration(milliseconds: 250));
    expect(find.text('每日推荐'), findsOneWidget);
    expect(find.text('每天固定'), findsOneWidget);
    await _capturePage(tester, homeKey, outDir, '02b_home_daily_banner.png');

    // 3. Library Page (Single-row floating Glass top bar + 3 independent pills + 3-col PosterCards)
    await pumpScreen(
      LibraryPage(onOpenAdvancedFilter: () {}, onOpenPlaylists: () {}),
      '03_library_grid_toolbar.png',
    );
    expect(find.text('媒体库'), findsOneWidget);
    expect(find.text('全部'), findsOneWidget);
    expect(find.text('抽卡'), findsOneWidget);
    expect(find.text('离线'), findsOneWidget);

    // 4. Detail Page (Two-line Resume CTA + ⏮ 从头 + Full Chapters Timeline)
    await pumpScreen(
      const DetailPage(canonicalKey: 'AVERA-101'),
      '04_detail_resume_chapters.png',
    );
    expect(find.text('继续播放'), findsOneWidget);
    expect(find.text('10:20 起'), findsOneWidget);
    expect(find.byIcon(Icons.skip_previous_rounded), findsOneWidget);
    expect(find.text('从头'), findsOneWidget);
    await tester.drag(find.byType(ListView).first, const Offset(0, -320));
    await tester.pump(const Duration(milliseconds: 250));
    expect(find.text('完整剧情时间线'), findsOneWidget);

    // Empty URLs represent missing material, not valid flip cards.
    // Use real frames in the image cache, with no network or disk access.
    final cache = PaintingBinding.instance.imageCache;
    for (var k = 101; k <= 104; k++) {
      for (final side in ['front', 'back']) {
        final rec = ui.PictureRecorder();
        final canvas = Canvas(rec);
        canvas.drawColor(AveraTokens.bgRoot, BlendMode.src);
        final fill = Paint()
          ..color = side == 'front' ? AveraTokens.gold : AveraTokens.textDim;
        canvas.drawCircle(Offset(26.0 + (k - 101) * 20, 32), 19, fill);
        final picture = rec.endRecording();
        final frame = picture.toImageSync(112, 64);
        picture.dispose();
        final key = CachedNetworkImageProvider(api.resolveUrl('/audit/$side/$k'));
        cache.putIfAbsent(key, () => OneFrameImageStreamCompleter(
            SynchronousFuture(ImageInfo(image: frame))));
        addTearDown(() { cache.evict(key); });
      }
    }
    // 5. Discover -> Contrast 3D Flip Card Blindbox
    await pumpScreen(
      const DiscoverPage(initialTab: 3),
      '05_discover_3d_contrast_flip.png',
    );
    expect(find.text('整墙波浪翻转'), findsOneWidget);
    expect(find.byType(ContrastFlipCard), findsNWidgets(4));
    await pumpScreen(
      Scaffold(body: ContrastFlipWall(pairs: [
        ContrastPair.fromJson({'id': 42, 'front': {'url': ''}, 'back': {'url': ''}}),
      ], onOpenDetail: (_) {})),
      '05_contrast_no_art.png',
    );
    expect(find.text('暂无可配对的反差翻卡素材'), findsOneWidget);
    expect(find.byType(ContrastFlipCard), findsNothing);

    // 6. Actors Wall
    await pumpScreen(const ActorsPage(), '06_actors_wall.png');
    expect(find.text('林初夏'), findsOneWidget);

    // 7. Profile + Caretaker Digest + Bento Tiles
    await pumpScreen(const ProfilePage(), '07_profile_caretaker_bento.png');
    expect(find.text('片库管家'), findsOneWidget);
    await pumpScreen(const CaretakerDetailPage(), '07b_caretaker.png');
    expect(find.text('查重'), findsOneWidget);
    expect(find.text('已更新清单'), findsOneWidget);
    expect(find.text('运行一次'), findsNothing);

    // 8. Settings in AMBER theme (bright accent -> dark onAccent check!)
    await pumpScreen(
      const SettingsPage(),
      '08_settings_theme_amber.png',
      themeKey: 'amber',
    );
    expect(find.text('8 套受控宝石色系'), findsOneWidget);

    // 9. Settings in GRAPHITE theme (bright silver accent -> dark onAccent check!)
    await pumpScreen(
      const SettingsPage(),
      '09_settings_theme_graphite.png',
      themeKey: 'graphite',
    );
    expect(find.text('片库卡片展示标题模板'), findsOneWidget);

    // 10. Boundary states (Empty / Offline / Unauthorized)
    await pumpScreen(
      const Scaffold(
        backgroundColor: AveraTokens.bgRoot,
        body: AveraEmptyState(
          icon: Icons.cloud_off_rounded,
          title: '当前网络离线或媒体库为空',
          subtitle: '已缓存的离线影片仍可在「离线下载」中本地播放，零白屏、零技术报错裸抛。',
          actionLabel: '前往离线缓存',
        ),
      ),
      '10_boundary_empty_offline.png',
      themeKey: 'teal',
    );
    expect(find.text('当前网络离线或媒体库为空'), findsOneWidget);

    // 11. Discover -> Subscription Pool Buckets & Triage
    await pumpScreen(
      const DiscoverPage(initialTab: 5),
      '11_pool_buckets_triage.png',
    );
    expect(find.textContaining('演员雷达'), findsWidgets);
    expect(find.text('已跳过记录'), findsOneWidget);
    expect(find.text('AVERA-501'), findsOneWidget);

    // 12. Admin Multi-User & LAN Discovery Workbench (Users Tab + Security/Discovery Tab)
    await pumpScreen(
      const AdminWorkbenchPage(initialTab: 0),
      '12_admin_multiuser_workbench.png',
    );
    expect(find.text('Emby 级多用户权限目录'), findsOneWidget);
    expect(find.text('客厅副屏'), findsOneWidget);

    await pumpScreen(
      const AdminWorkbenchPage(initialTab: 2),
      '12b_admin_security_discovery.png',
    );
    expect(find.text('多用户登录隐私与并发策略'), findsOneWidget);
    expect(find.textContaining('UDP :8781 广播在线'), findsOneWidget);

    // Cleanly unmount all animated widgets so periodic Fx timers dispose cleanly.
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(milliseconds: 500));
  });
}
