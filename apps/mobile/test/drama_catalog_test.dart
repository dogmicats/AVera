import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/pages/arrivals_page.dart';
import 'package:avera/pages/my_dramas.dart';
import 'package:avera/pages/short_drama_page.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final (admin, repair) in [
    (false, false),
    (true, false),
    (true, true),
    (false, true),
  ]) {
    testWidgets(
      'Directory, private update, original sources and explicit acknowledgement $admin / repair $repair',
      (tester) async {
        final mutations = <String>[];
        final repaired = <String>[];
        bool following = true;
        bool newEpisode = true;
        bool active = true;
        bool inventory = false;
        final client = MockClient((request) async {
          expect(request.url.host, 'fixture.invalid');
          final path = request.url.path;
          const base = '/api/v1/short-dramas';
          const catalog = '$base/catalog';
          const key = '0123456789abcdef01234567';
          if (request.method == 'POST') {
            final body = jsonDecode(utf8.decode(request.bodyBytes));
            final covers = path == '$catalog/retry' && body['covers_only'] == true;
            if (covers) {
              expect(admin && repair, true);
              final single = body.containsKey('cover_key');
              expect(body, {
                'source': 'recent',
                'covers_only': true,
                if (single) 'cover_key': key,
              });
              repaired.add(single ? 'item' : 'board');
            } else {
              mutations.add(path.substring(catalog.length));
            }
            switch (path) {
              case '$catalog/episodes':
                expect(body['key'], key);
                expect(admin, true);
              case '$catalog/retry':
                expect(admin && repair, true);
                if (!covers) expect(body, {'source': 'net'});
              case '$catalog/repair':
                expect(admin && repair, true);
                expect(body, {'key': key});
              case '$catalog/setting':
                expect(admin, true);
                active = body['enabled'] == true;
              case '$catalog/seen':
                expect(body, {'key': key, 'revision': 72});
                newEpisode = false;
              case '$catalog/follow':
                expect(body['key'], key);
                following = body['enabled'] == true;
              case '$catalog/more':
              case '$catalog/visit':
                expect(admin, true);
              default:
                fail('Unexpected mutation');
            }
          }
          final response =
              path == '/api/v1/discovery/updates'
                  ? {
                    'unread': 0,
                    'today': 0,
                    'drama_unread': newEpisode ? 1 : 0,
                    'items': [],
                  }
                  : path == base
                  ? {
                    'can_fetch': admin,
                    'catalog_available': true,
                    'feeds': [],
                    'items': [],
                  }
                  : {
                    'can_fetch': admin,
                    'active': active,
                    if (repair) 'supports_repair': true,
                    if (repair) 'supports_site_rules': true,
                    'checking': false,
                    'more': !mutations.contains('/more'),
                    'unread': newEpisode ? 1 : 0,
                    'boards': [
                      {
                        'name': '剧场', 'source': 'recent', 'count': 1,
                        if (repair && !repaired.contains('board')) ...{
                          'cover_missing': 1,
                          'cover_issue': '这部分封面暂时连不上。',
                          'cover_retryable': 1,
                        },
                      },
                      {
                        'name': '第二站',
                        'source': 'net',
                        'count': 0,
                        if (repair && !mutations.contains('/retry'))
                          'issue': '目录暂不可用',
                        'warning': mutations.contains('/retry') ? '' : '稍后再试',
                        if (repair)
                          'retry': mutations.contains('/retry') ? '' : 'board',
                        if (mutations.contains('/retry'))
                          'notice': '已重新读到 2 条目录。',
                      },
                    ],
                    'items': [
                      if (repair)
                        for (final safe in [true, false])
                          {
                            'key': safe ? 'same' : 'unsafe',
                            'title': '银河来信',
                            'source': 'net',
                            'source_name': safe ? '另一个站' : '未验证',
                            'page_url':
                                safe
                                    ? 'https://appnetflav.com/vod/detail/id/7.html'
                                    : 'https://other.invalid/vod/detail/id/7.html',
                          },
                      {
                        'key': key,
                        'title': '银河来信',
                        'source': 'recent',
                        'source_name': '剧场',
                        if (repair) ...{
                          'cover_retryable': !repaired.contains('item'),
                          'cover_state': repaired.contains('item') ? 'ready' : 'network',
                          'cover_hint': '暂用剧名，保留追更。https://unseen.invalid/secret',
                        },
                        if (repair) 'site_origin': 'https://moved.example',
                        'following': following,
                        'status': '已列出 2 集',
                        'new_numbers': newEpisode ? [2] : [],
                        'revision': 72,
                        if (mutations.contains('/repair'))
                          'notice': '已更新 1 个分集链接。',
                        if (repair) 'same_title': ['same', 'unsafe'],
                        'page_url':
                            'https://user@hongguopian.com/vod/detail/id/1.html',
                        'episodes': [
                          {
                            'number': 1,
                            'page_url':
                                repair
                                    ? 'https://moved.example/go/1/1/'
                                    : 'https://hongguopian.com/vod/play/id/1/sid/1/nid/1.html',
                          },
                          {
                            'number': 2,
                            'page_url':
                                repair
                                    ? 'https://moved.example/go/1/2/'
                                    : 'https://hongguopian.com/vod/play/id/1/sid/1/nid/2.html',
                          },
                          {'number': 3, 'page_url': 'https://other.invalid/'},
                          {'number': 4, 'page_url': 'javascript:dummy()'},
                          {
                            'number': 6,
                            'page_url': 'https://moved.example/../go/1/6/',
                          },
                          {
                            'number': 7,
                            'page_url':
                                'https://moved.example.other.org/go/1/7/',
                          },
                          {
                            'number': 8,
                            'page_url': 'https://moved.example/play?key=1',
                          },
                          {
                            'number': 5,
                            'page_url':
                                'https://appnetflav.com/vod/play/id/1/sid/1/nid/5.html',
                          },
                        ],
                      },
                      {
                        'key': 'ranking',
                        'title': '雨过天晴',
                        'rank': 3,
                        'source': 'charts',
                        'reference': true,
                        'source_name': '推荐榜',
                        'status': '全 5 集',
                        if (inventory) ...{
                          'poster_url': 'https://other.invalid/image.png',
                          'library': {
                            'state': 'ready',
                            'summary': '本地 1 集',
                            'missing': '本地缺第 2 集',
                            'note': '按已列出的分集核对',
                            'episodes': [
                              {
                                'number': 1,
                                'season': 2,
                                'label': '第 2 季 第 1 集',
                                'listed': true,
                                'versions': [
                                  for (final id in [7, 8, 9])
                                    {
                                      'item_id': 3,
                                      'canonical_key': 'DRAMA-1',
                                      'source_id': id,
                                      'file_key': id == 9 ? 'f3' : 'f$id',
                                      'label':
                                          id == 9
                                              ? '错位版本'
                                              : id == 7
                                              ? '高清版'
                                              : '珍藏版',
                                      'online': id != 8,
                                    },
                                ],
                              },
                              {
                                'number': 2,
                                'season': 2,
                                'listed': true,
                                'versions': [],
                              },
                            ],
                          },
                        },
                      },
                    ],
                  };
          return http.Response.bytes(
            utf8.encode(jsonEncode(response)),
            200,
            headers: {'content-type': 'application/json'},
          );
        });
        SharedPreferences.setMockInitialValues({});
        final storage = AveraStorage();
        await storage.init();
        final api =
            AveraApiClient(httpClient: client)
              ..lanUrl = 'http://fixture.invalid'
              ..activeBase = 'http://fixture.invalid'
              ..token = 'fixture';
        final theme = AveraThemeController(initialKey: 'rose');
        final app =
            AveraAppState(storage: storage, api: api, theme: theme)
              ..initialized = true
              ..connected = true
              ..username = 'sample';
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = const Size(320, 1230);
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        Future<void> build(Widget page) async {
          await tester.pumpWidget(
            AveraAppScope(
              state: app,
              child: AveraThemeScope(
                controller: theme,
                child: MaterialApp(
                  theme: theme.buildThemeData(),
                  home: MediaQuery(
                    data: MediaQueryData(
                      size: tester.view.physicalSize,
                      textScaler: TextScaler.linear(1.5),
                    ),
                    child: page,
                  ),
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();
        }

        Future<void> press(String text) async {
          final finder = find.text(text);
          await tester.ensureVisible(finder);
          await tester.pumpAndSettle();
          await tester.tap(finder);
          await tester.pumpAndSettle();
          expect(tester.takeException(), isNull);
        }

        await build(const ArrivalsPage());
        await press('查看追更');
        // 「离开期间 -> 查看追更」已切换为本地在看短剧页 (MyDramasPage)
        expect(find.byType(MyDramasPage), findsOneWidget);
        expect(mutations, isEmpty);
        // 重置路由栈，单独验证旧版短剧目录页 (ShortDramaPage) 完整交互
        await tester.pumpWidget(const SizedBox.shrink());
        await build(const ShortDramaPage(following: true));
        expect(mutations, isEmpty);
        expect(find.text('银河来信'), findsNWidgets(2)); // 海报上的剧名与卡片标题
        expect(find.text('雨过天晴'), findsNothing);
        await press('查看分集');
        expect(find.text('第 2 集 · 新提醒'), findsOneWidget);
        expect(find.text('已列分集（8 集）'), findsOneWidget);
        expect(repaired, isEmpty);
        expect(find.text('补这一张'), admin && repair ? findsOneWidget : findsNothing);
        expect(find.textContaining('unseen.invalid'), findsNothing);
        if (admin && repair) {
          final target = find.text('补这一张');
          await tester.ensureVisible(target);
          await tester.pumpAndSettle();
          await tester.tap(target);
          await tester.tap(target);
          await tester.pumpAndSettle();
          expect(repaired, ['item']);
          expect(find.text('补这一张'), findsNothing);
          expect(find.text('第 2 集 · 新提醒'), findsOneWidget);
        }
        for (var n = 3; n <= 8; n++) {
          expect(find.text('第 $n 集'), findsOneWidget);
        }
        expect(find.textContaining('http'), findsNothing);
        expect(find.textContaining('javascript:'), findsNothing);
        expect(find.textContaining('↗'), findsNothing);
        expect(find.text('原站 ↗'), findsNothing);
        if (repair) {
          expect(find.text('另一个站 ↗'), findsNothing);
          expect(find.textContaining('其他来源另有同名条目'), findsOneWidget);
          expect(find.text('未验证 ↗'), findsNothing);
          expect(find.text('重新核对'), admin ? findsOneWidget : findsNothing);
          if (admin) {
            await press('重新核对');
            expect(find.text('已更新 1 个分集链接。'), findsOneWidget);
            expect(find.text('第 2 集 · 新提醒'), findsOneWidget);
          }
        } else {
          expect(find.text('重新核对'), admin ? findsOneWidget : findsNothing);
        }
        await press('标记这次已读');
        expect(find.text('第 2 集'), findsOneWidget);
        await press('取消追更');
        await press('黄果榜单');
        expect(find.textContaining('雨过天晴'), findsNWidgets(2));
        expect(find.text('追更'), findsNothing);
        expect(find.text('查看分集'), findsNothing);
        await press('站外新剧');
        if (repair) {
          final summary = find.textContaining('剧场暂缺 1 张封面');
          await tester.ensureVisible(summary);
          await tester.pumpAndSettle();
          await tester.tap(summary);
          await tester.pumpAndSettle();
          expect(find.text('补此来源'), admin ? findsOneWidget : findsNothing);
          if (admin) {
            final sourceButton = find.text('补此来源');
            await tester.ensureVisible(sourceButton);
            await tester.pumpAndSettle();
            await tester.tap(sourceButton);
            await tester.tap(sourceButton);
            await tester.pumpAndSettle();
            expect(repaired, ['item', 'board']);
            expect(find.text('补此来源'), findsNothing);
          } else {
            expect(repaired, isEmpty);
          }
          expect(find.text('第二站 · 目录暂不可用'), findsOneWidget);
          expect(find.text('稍后再试'), findsNothing);
          await press('第二站 · 目录暂不可用');
          expect(find.text('稍后再试'), findsOneWidget);
          expect(find.text('重试此来源'), admin ? findsOneWidget : findsNothing);
          expect(find.text('修复站点'), admin ? findsOneWidget : findsNothing);
          if (admin) {
            await press('重试此来源');
            expect(find.textContaining('已重新读到'), findsOneWidget);
            expect(find.text('重试此来源'), findsNothing);
          }
          await tester.enterText(find.byType(TextField).first, '剧场');
          await tester.pumpAndSettle();
        } else {
          expect(find.textContaining('1 个来源暂未更新'), findsOneWidget);
          expect(find.text('稍后再试'), findsNothing);
        }
        await press('追更');
        if (admin) {
          await press('再找一页较早的剧');
          expect(find.text('再找一页较早的剧'), findsNothing);
          await press('站外设置');
          expect(find.text('站点规则'), repair ? findsOneWidget : findsNothing);
          if (!repair) expect(find.text('稍后再试'), findsOneWidget);
          await press('暂停全服站外更新');
          expect(find.text('恢复全服站外更新'), findsOneWidget);
        }
        await press('我的来源');
        expect(find.textContaining('添加来源'), findsWidgets);
        await tester.pumpWidget(const SizedBox.shrink());
        await build(const ArrivalsPage());
        expect(find.text('查看追更'), findsNothing);
        expect(mutations, [
          if (admin) '/episodes',
          if (admin && repair) '/repair',
          '/seen',
          '/follow',
          if (admin && repair) '/retry',
          '/follow',
          if (admin) '/more',
          if (admin) '/setting',
        ]);
        inventory = true;
        await build(const ShortDramaPage(browse: true));
        expect(mutations.where((e) => e == '/visit').length, admin ? 1 : 0);
        final before = [...mutations];
        await press('黄果榜单');
        expect(find.text('本地 1 集'), findsOneWidget);
        expect(find.textContaining('错位版本'), findsNothing);
        await press('查看本地与分集');
        expect(find.textContaining('第 2 季 第 1 集'), findsOneWidget);
        expect(find.textContaining('本地缺第 2 集'), findsOneWidget);
        expect(find.text('播放 · 高清版'), findsOneWidget);
        expect(find.text('珍藏版 · 离线详情'), findsOneWidget);
        expect(find.textContaining('错位版本'), findsNothing);
        expect(find.textContaining('↗'), findsNothing);
        expect(mutations, before);
      },
    );
  }
}
