import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/app_state.dart';
import 'package:avera/core/storage.dart';
import 'package:avera/theme/avera_theme.dart';
import 'package:avera/widgets/writing_activity.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  for (final mode in ['ready', 'failure', 'switched', 'interrupted']) {
    testWidgets('Writing history reopens one edition only · $mode', (t) async {
      const id = 'a1920eaeddfa44cfa9b3a0997c6b40bd';
      final flow = <String>[];
      var own = true;
      final client = MockClient((request) async {
        final path = request.url.path;
        Object obj = {};
        switch (path) {
          case '/api/user/writing':
            obj = {
              'items': [
                if (own)
                  {
                    'ticket': id,
                    'item_id': 12, 'style': 'ultimate', 'chapter': 2,
                    'state': mode == 'ready' ? 'ready' : 'failed',
                    'title': '青蓝色的水面', 'number': 'LAB-012',
                    'written': 2, 'total': 2, 'seen': false,
                  }
              ]
            };
          case '/api/v1/experience/capabilities':
            obj = {'story': true, 'cached_story_styles': ['ultimate']};
          case '/api/user/story/12':
            flow.add(request.method);
            final q = request.url.queryParameters;
            expect(q['read_only'], '1');
            expect(q['resume_job'], id);
            expect(q.keys, isNot(contains('regen')));
            expect(q.keys, isNot(contains('previous')));
            if (mode == 'failure') {
              obj = {'ok': false, 'error': '这次写作未完成，没有自动重试。'};
            } else {
              obj = {
                'ok': true, 'novelized': true, 'previous': true, 'style': 'ultimate',
                'title': '青蓝色的水面', 'resume_chapter': 2, 'canonical_key':'LAB-012',
                if (mode == 'interrupted') 'warning':'没有自动重试，仍可读原稿。',
                'pages': [
                  for (final i in [1, 2])
                    {'idx': i + 10, 'title': '往事第$i章', 'narration': '这是第$i章。', 'start_ms': i * 2000}
                ]
              };
            }
          case '/api/user/writing/$id/seen':
            flow.add(request.method);
            obj = {'ok': true};
          default:
            flow.add('unexpected');
        }
        return http.Response.bytes(utf8.encode(jsonEncode(obj)),200,headers:{'content-type':'application/json'});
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
        ..username='demo';
      t.view.devicePixelRatio=1;
      t.view.physicalSize=const Size(320,790);
      addTearDown(t.view.resetDevicePixelRatio);
      addTearDown(t.view.resetPhysicalSize);
      await t.pumpWidget(AveraAppScope(state:app,
        child:AveraThemeScope(controller:theme, child: MaterialApp(theme:theme.buildThemeData(),
          builder:(ctx,child)=>MediaQuery(data:MediaQuery.of(ctx).copyWith(textScaler:const TextScaler.linear(1.5)),child:child!),
          home: const WritingActivityPage()))));
      await t.pumpAndSettle();
      final card = find.textContaining('青蓝色');
      expect(card,findsOneWidget);
      if(mode=='switched') {
        own=false;
        api.token='test2';
        app.username='other';
        app.notifyListeners();
        await t.pumpAndSettle();
        expect(card,findsNothing);
        expect(flow,isEmpty);
      } else {
        await t.tap(card);
        await t.pumpAndSettle();
        expect(flow,['GET','POST']);
        if (mode != 'failure') expect(find.textContaining('这是第2章'), findsWidgets);
        await t.binding.handlePopRoute();
        await t.pumpAndSettle();
        expect(flow, ['GET','POST']);
      }
      expect(t.takeException(),isNull);
      await t.pumpWidget(const SizedBox.shrink());
    });
  }
}
