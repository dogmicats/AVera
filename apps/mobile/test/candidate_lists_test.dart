import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/core/models.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/candidate_lists.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final mode in ['selection', 'shadow', 'switch', 'off', 'stale']) {
    testWidgets('Candidate links stay separate from selection and dispatch · $mode', (t) async {
      const refA='1a2b3c4d5e6f78901a2b3c4d5e6f7890';
      const refB='2a2b3c4d5e6f78901a2b3c4d5e6f7890';
      final flow = <String>[];
      final isShadow = mode == 'shadow';
      final client = MockClient((request) async {
        final path = request.url.path;
        Object obj = {};
        var status = 200;
        if (path == '/api/v1/candidate-lists') {
          obj={
            'items': [
              if(mode!='off') {
                'id':'catalogue', 'label':'本周精选', 'owner':1, 'total':1,
                'mode':isShadow?'shadow':'selection','revision':refA,'forward_wanted':false
              },
              {'id':'other','label':'其他人','owner':2,'mode':'shadow','revision':refB,'total':9}
            ]
          };
        } else if(path=='/api/v1/candidate-lists/catalogue') {
          final data=jsonDecode(utf8.decode(request.bodyBytes));
          final payload=data['payload'];
          final op=data['action'];
          expect(data['owner'],1);
          expect(data['revision'],refA);
          flow.add(op);
          if(op=='browse') {
            obj={'ok':true,'result':{'total':1,'items':[
              {'k':'LAB-15','title':'黄昏的列车','rev':2,'state':'review','locked':isShadow,
                'links':[
                  {'ref':refA,'protocol':'磁力','label':'高清'},
                  {'ref':refB,'protocol':'电驴','label':'原版'}
                ]
              }
            ]}};
          } else if(op=='save'){
            expect(payload,{'k':'LAB-15','rev':2,'ref':refB});
            if(mode=='stale') {status=409;} else {
              obj={'ok':true,'result':{'id':refA,'created':true}};
            }
          } else {
            flow.add('unexpected');
          }
        } else {
          flow.add('unexpected');
        }
        return http.Response.bytes(utf8.encode(jsonEncode(obj)),status,headers:{'content-type':'application/json'});
      });
      SharedPreferences.setMockInitialValues({});
      FlutterSecureStorage.setMockInitialValues({});
      final storage = AveraStorage();
      await storage.init();
      final api = AveraApiClient(httpClient:client)
        ..lanUrl='https://demo.invalid'
        ..activeBase='https://demo.invalid'
        ..token='test';
      final theme = AveraThemeController(initialKey:'rose');
      final app = AveraAppState(storage:storage, api:api, theme:theme)
        ..initialized=true
        ..connected=true
        ..role='admin'
        ..currentUser=const UserAccount(id:1,role:'admin',username:'demo')
        ..username='demo';
      t.view.devicePixelRatio=1;
      t.view.physicalSize=const Size(320,790);
      addTearDown(t.view.resetDevicePixelRatio);
      addTearDown(t.view.resetPhysicalSize);
      await t.pumpWidget(AveraAppScope(state:app,
        child:AveraThemeScope(controller:theme, child: MaterialApp(theme:theme.buildThemeData(),
          builder:(ctx,child)=>MediaQuery(data:MediaQuery.of(ctx).copyWith(textScaler:const TextScaler.linear(1.5)),child:child!),
          home: Scaffold(body: CandidateLists(onOpenDownloads:()=>flow.add('send')))))));
      await t.pumpAndSettle();
      expect(find.textContaining('其他人'), findsNothing);
      final card = find.textContaining('本周精选');
      if(mode=='off'){
        expect(card, findsNothing);
        expect(flow, isEmpty);
      } else {
        await t.tap(card);
        await t.pumpAndSettle();
        expect(find.textContaining('黄昏的列车'), findsOneWidget);
        final button=find.text('保存链接到下载中心');
        if(isShadow){
          expect(button, findsNothing);
          expect(flow,['browse']);
        } else {
          await t.ensureVisible(button);
          await t.pumpAndSettle();
          await t.tap(button);
          await t.pumpAndSettle();
          expect(find.text('选择要保存的一条链接'), findsOneWidget);
          await t.tap(find.text('电驴 · 原版'));
          await t.pumpAndSettle();
          if(mode=='switch') {
            api.token='other';
            app.currentUser=const UserAccount(id:2, role:'admin');
            app.notifyListeners();
            await t.pumpAndSettle();
            expect(find.text('保存这条链接'),findsNothing);
            expect(find.text('黄昏的列车'), findsNothing);
            expect(flow,['browse']);
          } else {
            await t.tap(find.text('保存这条链接'));
            await t.pumpAndSettle();
            expect(flow,['browse','save']);
            if(mode=='stale') {
              expect(find.text('查看已存链接'),findsNothing);
              expect(find.textContaining('刷新'),findsWidgets);
            } else {
              expect(find.text('查看已存链接'),findsOneWidget);
              expect(find.text('链接已保存，尚未下载'),findsOneWidget);
            }
          }
        }
      }
      expect(t.takeException(),isNull);
      await t.pumpWidget(const SizedBox.shrink());
    });
  }
}
