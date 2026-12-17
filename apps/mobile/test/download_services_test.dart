import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/download_center.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';


const _fixture = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABQAAAAUCAIAAAAC64paAAAAE0lEQVR4nGNgGAWjYBSMAoYhCwAExAABw3kGQwAAAABJRU5ErkJggg==";
void main() {
  for (final mode in ['connect','blocked','lock','retarget','redirect','external','account','background','qr','invalid','expired','unauthorized','closed']) {
    testWidgets('download provider binding · $mode', (tester) async {
      const root = '/api/v1/downloads';
      const providerPath = '$root/providers/dock';
      final credential = ['connect','blocked','lock','retarget','redirect'].contains(mode);
      var installed = mode != 'connect';
      final url = credential && mode != 'blocked' ? 'https://fixture.invalid' : 'http://fixture.invalid';
      final qr = ['qr','invalid','expired','closed'].contains(mode);
      final posts = <String>[];
      var connected = false, bound = false;
      var polls = 0;
      Map<String, dynamic> provider() => {
        'id': 'dock', 'name': '海岸', 'authorization': credential ? 'account' : qr ? 'qr' : 'external',
        if (credential) 'account_setup': {'drivers':['Test drive'],'revision':'r2','instructions':'只允许连接本人账号'},
        'state': connected ? 'ready' : 'waiting_login',
        'destinations': [
          {'key': 'manual', 'label': '手动下载', 'name': bound ? '原片' : ''},
        ],
      };
      final c = MockClient((req) async {
        Object reply;
        if (req.method == 'GET') {
          expect(req.url.path,root);
          reply = {
            'items': [], 'total': 0, 'counts': <String,int>{},
            'providers':[if(installed) provider()], 'restricted':!credential,
            if (!installed) 'installable':[{'id':'dock','name':'海岸','description':'可选接收器'}],
            'selection': {'revision': '0123456789abcdef0123456789abcdef',
              'routes':{'magnet':{'provider':'dock','name':'海岸','available':true,'key':'manual'}}},
            'can_download': mode != 'unauthorized', 'dispatch_enabled': false,
          };
        } else if(credential) {
          expect(req.method,'POST');
          if(req.url.path == '$root/receivers/dock/enable'){
            expect(installed,isFalse);
            installed = true;
            posts.add('enable');
            reply = {'ok':true};
          } else {
            expect(req.url.path,'$providerPath/connect');
            expect(req.followRedirects,isFalse);
            expect(req.headers['Cache-Control'],'no-store');
            final body = jsonDecode(req.body);
            expect(body['confirm'],isTrue);
            expect(body['driver'],'Test drive');
            expect(body['revision'],'r2');
            posts.add('connect');
            if(mode=='redirect'){
              return http.Response('',307,headers:{'location':'https://elsewhere.invalid'});
            }
            connected = true;
            reply={'connected':true,'provider':provider()};
          }
        } else {
          final body = jsonDecode(req.body);
          expect(req.method,'POST');
          expect(req.url.path,startsWith('$providerPath/'));
          final op = req.url.path.substring(providerPath.length+1);
          posts.add(op);
          switch(op) {
            case 'login':
              expect(qr,true);
              reply={'state':'waiting_login','login_id':'only-this-check',
                     'qr_data_url':mode=='invalid'?'https://not-an-image.invalid/':_fixture,'expires_in':150};
              break;
            case 'login/poll':
              expect(qr,true);
              polls++;
              expect(body,{'login_id':'only-this-check'});
              reply=mode=='expired'?{'state':'waiting_login','code':'expired'}:{'state':'waiting_login'};
              break;
            case 'status':
              connected=true;
              reply=provider();
              break;
            case 'folders':
              expect(connected,true);
              expect(body,{'parent_id':'0'});
              reply={'items':[{'id':'6','name':'原片'}]};
              break;
            case 'destination':
              expect(body,{'folder_id':'6','key':'manual'});
              expect(bound,false);
              bound=true;
              reply=provider();
              break;
            default:
              fail('Unexpected provider operation');
          }
        }
        return http.Response(jsonEncode(reply), 200, headers: {'content-type':'application/json'});
      });
      SharedPreferences.setMockInitialValues({});
      FlutterSecureStorage.setMockInitialValues({});
      final storage = AveraStorage();
      await storage.init();
      final api =
          AveraApiClient(httpClient: c)
            ..lanUrl = url
            ..activeBase = url
            ..token = 'fixture';
      final theme = AveraThemeController(initialKey: 'rose');
      final app =
          AveraAppState(storage: storage, api: api, theme: theme)
            ..initialized = true
            ..connected = true
            ..role = 'admin'
            ..username = 'test';
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(320, 820);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      Future<void> open() async {
        await tester.pumpWidget(
          AveraAppScope(
            state: app,
            child: AveraThemeScope(
              controller: theme,
              child: MaterialApp(
                theme: theme.buildThemeData(),
                builder:
                    (context, child) => MediaQuery(
                      data: MediaQuery.of(context).copyWith(
                        disableAnimations: true,
                        textScaler: const TextScaler.linear(1.5),
                      ),
                      child: child!,
                    ),
                home: const DownloadCenterPage(),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      Future<void> tap(Finder button) async {
        await tester.ensureVisible(button);
        await tester.pumpAndSettle();
        await tester.tap(button);
        await tester.pumpAndSettle();
      }


      await open();
      expect(posts,isEmpty);
      if(mode=='unauthorized') {
        expect(find.text('下载服务'), findsNothing);
        return;
      }
      if (installed) await tap(find.text('下载服务'));
      expect(posts,isEmpty);
      if(credential) {
        if(!installed) {
          await tap(find.text('启用').last);
          expect(posts,isEmpty);
          await tap(find.text('确认启用'));
          expect(posts,['enable']);
          if (find.text('连接账号').evaluate().isEmpty) await tap(find.text('下载服务'));
        }
        expect(find.text('扫码登录'), findsNothing);
        await tap(find.text('连接账号').last);
        if(mode=='blocked') {
          expect(find.textContaining('请先用 HTTPS'), findsOneWidget);
          expect(find.byType(TextField),findsNothing);
          expect(posts,isEmpty);
        } else {
          await tap(find.text('Test drive'));
          for (var i=0;i<3;i++) {
            final field=find.byType(TextField).at(i);
            await tester.ensureVisible(field);
            await tester.enterText(field,['https://tool.invalid','demo','transient-input'][i]);
            await tester.pumpAndSettle();
          }
          if(mode=='lock') {
            tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
            await tester.pumpAndSettle();
            tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
            await tester.pumpAndSettle();
            for(final field in tester.widgetList<TextField>(find.byType(TextField))) {
              expect(field.controller!.text,isEmpty);
            }
            expect(posts,isEmpty);
          } else if(mode=='retarget') {
            app.username='other';
            api.token='other-test';
            app.notifyListeners();
            await tester.pumpAndSettle();
            expect(find.text('选择驱动'),findsNothing);
            expect(posts,isEmpty);
          } else {
            await tap(find.byType(Checkbox));
            await tap(find.text('确认连接账号'));
            if(mode=='redirect') {
              expect(posts,['connect']);
              expect(find.textContaining('重定向'),findsWidgets);
            } else {
              expect(posts,['enable','connect']);
              expect(find.text('选择目录'),findsWidgets);
            }
          }
        }
      } else if(qr) {
        await tap(find.text('扫码登录'));
        expect(posts,['login']);
        expect(find.textContaining('only-this-check'),findsNothing);
        if (mode == 'invalid') {
          await tester.pump(const Duration(seconds: 5));
          expect(polls,0);
          expect(find.text('关闭二维码'), findsNothing);
          return;
        }
        expect(find.text('关闭二维码'), findsOneWidget);
        if(mode=='expired') {
          await tester.pump(const Duration(seconds: 4));
          await tester.pumpAndSettle();
          expect(polls,1);
          expect(find.textContaining('已过期'), findsWidgets);
        } else if (mode=='closed') {
          await tap(find.text('关闭二维码'));
        } else {
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
          await tester.pumpAndSettle();
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
          await tester.pumpAndSettle();
        }
        expect(find.text('关闭二维码'),findsNothing);
        await tester.pump(const Duration(seconds: 12));
        expect(polls,mode=='expired'?1:0);
      } else {
        expect(find.text('扫码登录'),findsNothing);
        expect(find.textContaining('工具可能已经配好'), findsOneWidget);
        expect(find.textContaining('请先在服务端'), findsNothing);
        await tap(find.text('检查连接'));
        expect(posts,['status']);
        await tap(find.text('选择目录'));
        expect(posts,['status','folders']);
        final next = find.text('下一步确认');
        final button = find.ancestor(of:next,matching:find.byType(FilledButton));
        expect(tester.widget<FilledButton>(button).onPressed,isNull);
        await tap(find.text('原片'));
        await tap(next);
        expect(posts,['status','folders']);
        expect(find.text('确认保存目录'),findsOneWidget);
        if (mode=='account') {
          app.username='other';
          api.token='other-test';
          app.notifyListeners();
          await tester.pumpAndSettle();
        } else if(mode=='background'){
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
          await tester.pumpAndSettle();
          tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
          await tester.pumpAndSettle();
        } else {
          await tap(find.text('确认绑定'));
          expect(posts,['status','folders','destination']);
          expect(find.text('更改目录'),findsOneWidget);
        }
        expect(find.text('确认保存目录'),findsNothing);
        expect(find.text('下一步确认'),findsNothing);
        expect(bound,mode=='external');
      }
      expect(tester.takeException(),isNull);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }
}
