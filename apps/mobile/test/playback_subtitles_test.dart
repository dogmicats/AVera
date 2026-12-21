import 'dart:async';
import 'dart:convert';

import 'package:avera/core/api_client.dart';
import 'package:avera/core/playback_subtitles.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:media_kit/media_kit.dart';

class _Player extends Fake implements Player {
  final shown = <SubtitleTrack>[];

  @override
  PlatformPlayer? get platform => null;

  @override
  Future<void> setSubtitleTrack(SubtitleTrack track) async => shown.add(track);
}

void main() {
  const name = '长夜 第一版.zh.srt';
  const key = 'local:5:$name';
  const cache = 'authorized_91';
  const local = {'id': key, 'name': name, 'source_id': 5};
  late _Player player;
  late AveraApiClient api;
  late PlaybackSubtitles choices;
  late List<String> notes;
  late List<http.Request> calls;
  late Map<String, dynamic> inventory;
  late bool active;
  late bool denySave;
  late String loadedId;
  Completer<void>? gate;
  late Completer<void> started;
  Map<String, dynamic> saved() => jsonDecode(utf8.decode(calls.last.bodyBytes));
  Future<void> bind({int? src = 5}) => choices.bind(
    api: api,
    player: player,
    itemId: 31,
    sourceId: src,
    canonicalKey: 'SAMPLE-21',
    active: () => active,
    message: notes.add,
  );

  setUp(() {
    player = _Player();
    choices = PlaybackSubtitles();
    notes = [];
    calls = [];
    inventory = {
      'items': [local],
    };
    active = true;
    denySave = false;
    loadedId = cache;
    gate = null;
    started = Completer<void>();
    api =
        AveraApiClient(
            httpClient: MockClient((r) async {
              calls.add(r);
              expect(r.headers.containsKey('Authorization'), isTrue);
              http.Response json(Object o, {int status = 200}) =>
                  http.Response.bytes(
                    utf8.encode(jsonEncode(o)),
                    status,
                    headers: {'content-type': 'application/json'},
                  );
              switch (r.url.path) {
                case '/api/user/subtitles':
                  expect(r.url.queryParameters, {
                    'item_id': '31',
                    'source_id': '5',
                  });
                  return json(inventory);
                case '/api/user/subtitles/local':
                  expect(r.url.queryParameters, {
                    'item_id': '31',
                    'source_id': '5',
                    'name': name,
                  });
                  if (!started.isCompleted) started.complete();
                  if (gate != null) await gate!.future;
                  return json({'id': loadedId});
                case '/api/user/subtitles/choice':
                  expect(r.method, 'PUT');
                  return denySave
                      ? json({'detail': 'restricted'}, status: 403)
                      : json({'ok': true});
                default:
                  fail('unexpected call');
              }
            }),
          )
          ..activeBase = 'http://127.0.0.1:18379'
          ..token = 'synthetic';
  });
  tearDown(() => choices.dispose());

  test('list is read only and exact to this playing version', () async {
    inventory = {
      'items': [
        null,
        local,
        local,
        {'id': 'local:4:$name', 'name': name, 'source_id': 4},
        {'id': 'other', 'analysis_only': true},
        {'id': 'local:5:../x', 'name': '../x', 'source_id': 5},
        {'id': 'https://other.invalid/caption'},
        {'id': 'invalid/track'},
        {'name': 'unknown'},
      ],
    };
    await bind();
    expect(choices.items.single.label, name);
    expect(player.shown, isEmpty);
    expect(calls.single.method, 'GET');
    await choices.select(choices.items.single);
    expect(saved(), {'item_id': 31, 'subtitle_id': cache, 'disabled': false});
    expect(
      player.shown.single.id,
      'http://127.0.0.1:18379/api/v1/subtitle/$cache',
    );
    expect(choices.owns(player.shown.single), isTrue);
    expect(choices.selectedId, key);
    await choices.turnOff();
    expect(saved(), {'item_id': 31, 'subtitle_id': '', 'disabled': true});
    expect(player.shown.last.id, 'no');
    expect(choices.disabled, isTrue);
  });

  test('restore a choice without a write and honor explicit off', () async {
    inventory = {
      'items': [
        {...local, 'selected': true},
      ],
    };
    await bind();
    expect(choices.selectedId, key);
    expect(player.shown.single.uri, isTrue);
    inventory = {
      'items': [],
      'choice': {'subtitle_id': ''},
    };
    await bind();
    expect(choices.disabled, isTrue);
    expect(player.shown.last.id, 'no');
    expect(calls.every((r) => r.method == 'GET'), isTrue);
  });

  test(
    'no verified source preserves built-in controls and makes no requests',
    () async {
      await bind(src: null);
      const native = SubtitleTrack('1', 'Original', 'en');
      await choices.internal(native);
      await choices.turnOff();
      expect(calls, isEmpty);
      expect(player.shown.map((v) => v.id), ['1', 'no']);
    },
  );

  test('double taps cannot duplicate the local read or the save', () async {
    await bind();
    gate = Completer<void>();
    final row = choices.items.single;
    final first = choices.select(row);
    await started.future;
    await choices.select(row);
    expect(choices.busy, isTrue);
    gate!.complete();
    await first;
    expect(choices.busy, isFalse);
    expect(calls.length, 3);
    expect(player.shown.length, 1);
  });

  for (final stale in ['account', 'exit', 'version']) {
    test(
      'delayed local resolution after $stale cannot write or play',
      () async {
        await bind();
        gate = Completer<void>();
        final row = choices.items.single;
        final before = choices.select(row);
        await started.future;
        if (stale == 'account') api.token = 'another-session';
        if (stale == 'exit') active = false;
        if (stale == 'version') await bind(src: null);
        gate!.complete();
        await before;
        await choices.select(row);
        expect(calls.length, 2);
        expect(player.shown, isEmpty);
        expect(notes, isEmpty);
      },
    );
  }

  test(
    'a refused save keeps the previous selection and allows retry',
    () async {
      inventory = {
        'items': [
          {'id': 'previous', 'selected': true, 'url': 'https://other.invalid/'},
          local,
        ],
      };
      await bind();
      expect(
        player.shown.single.id,
        'http://127.0.0.1:18379/api/v1/subtitle/previous',
      );
      denySave = true;
      await choices.select(choices.items.last);
      expect(choices.selectedId, 'previous');
      expect(player.shown.length, 1);
      expect(choices.problem, contains('未保存'));
      denySave = false;
      await choices.select(choices.items.last);
      expect(choices.problem, isEmpty);
      expect(choices.selectedId, key);
    },
  );

  test('malformed local receipt cannot be opened or written', () async {
    loadedId = '../not-a-subtitle';
    await bind();
    await choices.select(choices.items.single);
    expect(player.shown, isEmpty);
    expect(calls.every((r) => r.method == 'GET'), isTrue);
    expect(notes.single, contains('重新选择'));
  });
}
